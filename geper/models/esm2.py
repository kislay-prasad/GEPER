"""
ESM-2 wrapper.

facebook/esm2_t33_650M_UR50D embeds the protein sequence translated
from the variant's coding-region context, capturing whether the
resulting amino-acid change lands in a functionally/structurally
important region of the protein.
"""

from typing import Any, Dict

from transformers import AutoTokenizer, EsmModel

from config import CONFIG
from models.base_model import BaseGenomicModel
from pipeline.models import checkpoint_integrity as integrity
from pipeline.provenance import capture_hf_cache_artifact

# Pinned HuggingFace revision (commit SHA) for CONFIG.models.ESM2
# ("facebook/esm2_t33_650M_UR50D"), verified live via
# `git ls-remote https://huggingface.co/facebook/esm2_t33_650M_UR50D HEAD`,
# 2026-08-27. Without a revision pin, `from_pretrained` resolves
# whatever is currently the repo's default-branch tip -- a silent
# upstream change would move every future run's embeddings without any
# GEPER-side signal that anything changed.
_ESM2_REVISION = "08e4846e537177426273712802403f7ba8261b6c"

# PIPE-12 (closure W4): the pinned revision is also the ONLY revision GEPER will fetch, and every file `from_pretrained` reads for this
# model is pinned in pipeline/models/checkpoint_manifest.json (ids `hf:facebook/esm2_t33_650M_UR50D:<file>`, tests keep both equal).
# The HuggingFace repository `facebook/esm2_t33_650M_UR50D` now redirects (307) to `biohub/esm2_t33_650M_UR50D`; the same commit and
# the same digests were observed under both names (see `repo_rename_note` in the manifest). The commit is the identity, not the name.
APPROVED_ESM2_REVISIONS = frozenset({_ESM2_REVISION})
# Everything the tokenizer (vocab.txt + tokenizer_config.json + special_tokens_map.json) and `EsmModel.from_pretrained` (config.json +
# model.safetensors) read. `README.md` is in the repository but never read.
ESM2_PINNED_FILES = (
    "config.json",
    "model.safetensors",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "vocab.txt",
)
_ESM2_IGNORABLE_SNAPSHOT_FILES = ("README.md", ".gitattributes")


class ESM2Model(BaseGenomicModel):
    """Embeds protein sequences using ESM-2 for variant-effect context."""

    def cache_key(self) -> str:
        return "esm2"

    def _load_impl(self):
        model_id = CONFIG.models.ESM2
        # PIPE-12: the revision must be the approved immutable commit, and EVERY file the tokenizer and the model read (config, tokenizer
        # files, the 2.6 GB safetensors weights) is fetched at that revision if absent and verified against the manifest on every load,
        # BEFORE `from_pretrained` runs. An unpinned repo id, a tampered cached byte or a planted extra file in the snapshot refuses the load.
        integrity.require_approved_reference(_ESM2_REVISION, APPROVED_ESM2_REVISIONS, what="ESM-2 HuggingFace revision")
        integrity.verify_hf_files(
            model_id,
            _ESM2_REVISION,
            CONFIG.CACHE_DIR,
            ESM2_PINNED_FILES,
            strict_snapshot=True,
            ignorable_snapshot_files=_ESM2_IGNORABLE_SNAPSHOT_FILES,
        )
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, cache_dir=CONFIG.CACHE_DIR, revision=_ESM2_REVISION)
        self.model = EsmModel.from_pretrained(model_id, cache_dir=CONFIG.CACHE_DIR, revision=_ESM2_REVISION)
        # Record WHICH cache entry served that load, not just which one was
        # asked for. The pin above says what this deployment intends; only
        # this says what it got, and the two can disagree.
        capture_hf_cache_artifact("esm2", model_id, _ESM2_REVISION, CONFIG.CACHE_DIR)
        self.model.to(self.device)
        self.model.eval()

    def reported_max_length(self):
        return self._resolve_safe_max_length(CONFIG.models.ESM2_MAX_SAFE_TOKENS)

    def _infer_impl(self, sequence: str, **kwargs) -> Dict[str, Any]:
        # Strip stop-codon markers ('*') that ProteinTranslator may emit;
        # ESM-2's tokenizer does not expect them mid-sequence.
        protein_sequence = sequence.replace("*", "").strip()

        # Defensive cap: translated ORFs are normally short, but a
        # pathologically long open reading frame (e.g. from a
        # structural-variant-scale sequence window) should never be
        # allowed to overflow ESM-2's trained context and risk a CUDA
        # error the way the untamed Nucleotide Transformer input did.
        max_length = kwargs.get("max_length") or self._resolve_safe_max_length(CONFIG.models.ESM2_MAX_SAFE_TOKENS)
        inputs = self.tokenizer(protein_sequence, return_tensors="pt", truncation=True, max_length=max_length)
        if inputs["input_ids"].shape[1] >= max_length:
            self.logger.warning(
                f"Protein sequence length {len(protein_sequence)} produced "
                f">= {max_length} tokens for ESM-2; truncated to the "
                "model's safe limit."
            )
        inputs = {k: v.to(self.device) for k, v in inputs.items()}

        outputs = self.model(**inputs)
        hidden_states = outputs.last_hidden_state

        pooled = self.mean_pool(hidden_states, inputs["attention_mask"])
        cls_embedding = hidden_states[:, 0, :]

        return {
            "embedding_mean": pooled.squeeze(0).cpu().tolist(),
            "embedding_cls": cls_embedding.squeeze(0).cpu().tolist(),
            "embedding_dim": hidden_states.shape[-1],
            "num_residues": len(protein_sequence),
        }
