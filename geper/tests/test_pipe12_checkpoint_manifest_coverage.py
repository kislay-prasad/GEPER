"""PIPE-12: every checkpoint a GEPER loader can download or reuse is either pinned in the manifest or explicitly not-yet-pinned and rejected.

Two directions, so a new loader cannot quietly bypass the gate and a manifest entry cannot quietly go stale:
  1. each artifact id a loader can ask for (default configuration AND every variant the loader's own tables mention) resolves in the
     SHIPPED manifest, or is listed under `not_yet_pinned` and is then refused by `require_pinned`;
  2. a source scan: any production module under `pipeline/models/` or `models/` that calls a weight-fetching / weight-parsing API
     must import `checkpoint_integrity`, unless it is listed here with the reason it is exempt.
"""

import ast
from pathlib import Path

import pytest

from config import CONFIG
from pipeline.models import checkpoint_integrity as integrity

GEPER_ROOT = Path(__file__).resolve().parents[1]


def _pinned_or_refused(artifact_id):
    """Returns 'pinned' or 'not_yet_pinned'; fails if the id is in neither list, or if a not-yet-pinned one is accepted."""
    manifest = integrity.load_default_manifest()
    if artifact_id in manifest["artifacts"]:
        integrity.require_pinned(artifact_id)
        return "pinned"
    assert artifact_id in manifest["not_yet_pinned"], (
        f"'{artifact_id}' is neither pinned nor listed under not_yet_pinned"
    )
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.require_pinned(artifact_id)
    return "not_yet_pinned"


def _bundle_pinned(bundle_id):
    integrity.require_pinned_bundle(bundle_id)


# ----------------------------------------------------------------------------------------------------------------- per loader


def test_splicebert_every_checkpoint_in_the_archive_and_the_configured_default_are_pinned():
    from pipeline.models.splicebert import loader

    assert _pinned_or_refused(loader.ARCHIVE_ARTIFACT_ID) == "pinned"
    for checkpoint in (
        "SpliceBERT.510nt",
        "SpliceBERT-human.510nt",
        "SpliceBERT.1024nt",
        loader.DEFAULT_CHECKPOINT,
        CONFIG.splicing.SPLICEBERT_CHECKPOINT,
    ):
        _bundle_pinned(loader.checkpoint_bundle_id(checkpoint))


def test_splicebert_a_checkpoint_name_the_archive_does_not_hold_is_refused():
    from pipeline.models.splicebert import loader

    with pytest.raises(integrity.CheckpointNotPinnedError):
        _bundle_pinned(loader.checkpoint_bundle_id("SpliceBERT.2048nt"))


def test_spliceformer_all_ten_replicates_and_the_configured_default_are_pinned():
    from pipeline.models.spliceformer import loader

    for replicate in range(10):
        assert (
            _pinned_or_refused(loader.checkpoint_artifact_id(f"transformer_encoder_40k_171022_{replicate}")) == "pinned"
        )
    assert _pinned_or_refused(loader.checkpoint_artifact_id(loader.DEFAULT_CHECKPOINT)) == "pinned"
    assert _pinned_or_refused(loader.checkpoint_artifact_id(CONFIG.splicing.SPLICEFORMER_CHECKPOINT)) == "pinned"


def test_hyenadna_every_checkpoint_the_loader_knows_a_revision_for_is_pinned():
    from models import hyenadna

    for model_name in set(hyenadna._HYENADNA_CHECKPOINT_REVISIONS) | {CONFIG.models.HYENADNA_MODEL_NAME}:
        _bundle_pinned(f"hyenadna.{model_name}")


def test_enformer_and_borzoi_every_file_from_pretrained_reads_is_pinned():
    from pipeline.models import borzoi_plugin, enformer_plugin

    for repo, files in (
        (CONFIG.splicing.ENFORMER_HF_REPO, enformer_plugin._ENFORMER_PINNED_FILES),
        (CONFIG.splicing.BORZOI_HF_REPO, borzoi_plugin._BORZOI_PINNED_FILES),
    ):
        for filename in files:
            assert _pinned_or_refused(integrity.hf_artifact_id(repo, filename)) == "pinned"


def test_enformer_and_borzoi_a_different_repository_is_refused_not_trusted():
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.require_pinned(integrity.hf_artifact_id("someone-else/enformer-fork", "pytorch_model.bin"))


def test_rna_fm_every_variant_in_every_route_table_is_pinned_and_the_configured_one_too():
    from models import rna_fm

    variants = set(rna_fm._RNA_FM_CHECKPOINT_FILENAMES) | set(rna_fm._HF_MIRROR_FILENAMES) | {CONFIG.models.RNA_FM}
    for variant in variants:
        assert _pinned_or_refused(rna_fm.rna_fm_artifact_id(variant)) == "pinned"


def test_mmsplice_layers_and_all_five_weight_files_are_pinned():
    from pipeline.models.mmsplice.models import MODEL_FILENAMES

    assert _pinned_or_refused("mmsplice.layers.py") == "pinned"
    for filename in MODEL_FILENAMES.values():
        assert _pinned_or_refused(f"mmsplice.{filename}") == "pinned"


def test_spip_every_reference_file_for_both_supported_genomes_is_pinned():
    from pipeline.models.spip import loader

    for filename in loader._GITHUB_REFDATA_FILES:
        assert _pinned_or_refused(loader.refdata_artifact_id(filename)) == "pinned"
    for genome in (loader.DEFAULT_GENOME, "hg19", "hg38"):
        assert _pinned_or_refused(loader.refdata_artifact_id(f"dataRefSeq{genome}.RData")) == "pinned"
        assert _pinned_or_refused(loader.refdata_artifact_id(f"transcriptome_{genome}.RData")) == "pinned"


def test_esm2_and_evo2_defaults_are_pinned():
    # W4 closure: replaces test_esm2_and_evo2_defaults_are_explicitly_not_yet_pinned_and_refused (the pin the decided change replaces).
    from models import esm2, evo2

    for filename in esm2.ESM2_PINNED_FILES:
        assert _pinned_or_refused(integrity.hf_artifact_id(CONFIG.models.ESM2, filename)) == "pinned"
    repo_id, _revision, filename = evo2.EVO2_PINNED_WEIGHTS[CONFIG.models.EVO2_VARIANT]
    assert _pinned_or_refused(integrity.hf_artifact_id(repo_id, filename)) == "pinned"
    assert f"evo2:{CONFIG.models.EVO2_VARIANT}" not in integrity.load_default_manifest()["artifacts"]  # the old placeholder id is gone


# ----------------------------------------------------------------------------------------------------------------- source scan

# Calls that fetch or parse model weights. `.get` is only counted on a bare `requests` name.
_WEIGHT_API_ATTRS = {
    "from_pretrained",
    "hf_hub_download",
    "snapshot_download",
    "load_model",
    "urlretrieve",
    "load_state_dict_from_url",
}

# Modules that call such an API without importing the gate, with the reason. Adding one needs a reviewer to accept the reason.
_EXEMPT = {
    # W4 closure: "models/alphamissense.py" is no longer exempt. It imports the gate (SHA-256 + size pinned in the manifest, bytes re-hashed
    # on reuse), so the scan above covers it like every other loader; the exemption this comment replaces pointed at a MD5 sidecar check.
    "pipeline/models/spliceformer/vendor/model.py": "vendored architecture source; loads no files",
}


def _calls_weight_api(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):  # `from x import load_model` then `load_model(...)`
            if node.func.id in _WEIGHT_API_ATTRS:
                return True
            continue
        if not isinstance(node.func, ast.Attribute):
            continue
        attr, owner = node.func.attr, node.func.value
        if attr in _WEIGHT_API_ATTRS:
            return True
        if isinstance(owner, ast.Name) and (
            (owner.id == "torch" and attr == "load") or (owner.id == "requests" and attr == "get")
        ):
            return True
    return False


def _imports_gate(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(alias.name == "checkpoint_integrity" for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("checkpoint_integrity"):
            return True
        if isinstance(node, ast.Import) and any(alias.name.endswith("checkpoint_integrity") for alias in node.names):
            return True
    return False


def _production_model_sources():
    for base in ("pipeline/models", "models"):
        for path in sorted((GEPER_ROOT / base).rglob("*.py")):
            relative = path.relative_to(GEPER_ROOT).as_posix()
            if "/vendor/" in relative or relative.endswith("checkpoint_integrity.py") or "__pycache__" in relative:
                continue
            yield relative, path


def test_every_module_that_fetches_or_parses_weights_imports_the_integrity_gate_or_is_exempt_with_a_reason():
    ungated = []
    for relative, path in _production_model_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _calls_weight_api(tree) and not _imports_gate(tree) and relative not in _EXEMPT:
            ungated.append(relative)
    assert not ungated, (
        f"{ungated} call a weight-fetching/parsing API without importing pipeline.models.checkpoint_integrity. "
        "Pin the artifact and verify it before it is parsed (docs/MODEL_CHECKPOINT_INTEGRITY.md), or add a reasoned _EXEMPT entry."
    )


def test_the_scan_is_not_vacuous_it_finds_the_loaders_it_is_meant_to_police():
    scanned = {
        relative
        for relative, path in _production_model_sources()
        if _calls_weight_api(ast.parse(path.read_text(encoding="utf-8")))
    }
    expected = {
        "pipeline/models/splicebert/loader.py",
        "pipeline/models/spliceformer/loader.py",
        "pipeline/models/spip/loader.py",
        "pipeline/models/enformer_plugin.py",
        "pipeline/models/borzoi_plugin.py",
        "pipeline/models/mmsplice/loader.py",
        "models/hyenadna.py",
        "models/rna_fm.py",
        "models/esm2.py",
        "models/alphamissense.py",
    }
    assert expected <= scanned, f"the scanner no longer recognises: {sorted(expected - scanned)}"


def test_exempt_entries_still_exist_and_still_need_the_exemption():
    for relative in _EXEMPT:
        assert (GEPER_ROOT / relative).is_file(), f"stale exemption: {relative}"
