# ONB-59: real-model validation of GEPER's genomic model execution path (genuine published weights, CPU only)

**Status: MEASURED on one scratch machine (4 CPU cores, 15 GB RAM, no GPU) on 2026-12-03, branch `c3-ps1-assembly-identity`, repository HEAD `22e66fd`.** Six model classes were run with the genuine published weights through their real GEPER classes. Two items could not be run and are **not** claimed. This document proves that the execution path loads real weights and produces finite, bit-for-bit repeatable output on this CPU. It does **not** prove scientific accuracy, clinical validity, the router/orchestrator end to end, or anything about a GPU.

## 1. Verdicts

| Model (GEPER class) | Verdict |
|---|---|
| HyenaDNA medium-450k (`models.hyenadna.HyenaDNAModel`) | **VERIFIED: real weights run** |
| RNA-FM `rna_fm_t12` (`models.rna_fm.RNAFMModel`, official `rna-fm` 0.2.2 package) | **VERIFIED: real weights run** |
| ESM2 650M `esm2_t33_650M_UR50D` (`models.esm2.ESM2Model`) | **VERIFIED: real weights run** |
| SpliceBERT `SpliceBERT.1024nt` (`pipeline.models.splicebert_plugin.SpliceBERTPlugin`) | **VERIFIED: real weights run** (the plugin is disabled by default in config; enabled here with `GEPER_ENABLE_SPLICEBERT=true`) |
| SpliceFormer replicate 0 of 10 (`pipeline.models.spliceformer_plugin.SpliceFormerPlugin`) | **VERIFIED: real weights run**, for the single configured replicate only |
| MMSplice 2.4.0 five submodels (`pipeline.models.mmsplice.loader.MMSpliceModel`, TensorFlow) | **VERIFIED: real weights run**, for the model class's modular scoring only (not the `service.py` exon-annotation path) |
| Evo2 7B (`models.evo2.Evo2Model`, default variant `evo2_7b_base`) | **NOT RUN.** See section 5. |
| AlphaMissense (`models.alphamissense.AlphaMissenseModel`) | **NOT RUN.** It is a 643 MB precomputed score table queried with `tabix`, not model weights; no run was attempted. |
| Enformer, Borzoi, SPiP | **NOT RUN** (outside the task's model list; their weights are in the manifest but were not downloaded). |

"VERIFIED" means exactly this: the real class's `load()` and `predict()` (so the real `_load_impl` and `_infer_impl`, the real download code and the real PIPE-12 integrity checks) ran to completion on the genuine published bytes; the output was finite; and three separate processes (each calling `predict` twice) gave bit-identical output. No stub, replay file, mock or `GEPER_ALLOW_STANDIN_ENGINE` was used.

## 2. Provenance

"Publisher states" is what the hosting platform's own metadata says (HuggingFace LFS `sha256` from the model API, Zenodo `md5`, PyPI `sha256`). "Computed" is `sha256sum` run in this session on the bytes on disk. "Manifest" is `geper/pipeline/models/checkpoint_manifest.json`. For every file below, computed equals manifest (script output: `docs/review/evidence/onb59/computed_vs_manifest_vs_publisher.txt`, last line `ALL EQUAL: True`). Authors themselves publish no SHA-256 for any of these files; the digests are platform-published, so a match proves "these are the pinned bytes the platform serves", not "authored by the paper's authors".

| Model | Publisher / source | Exact revision | Licence (as stated by source; not a legal review) | Files, size, SHA-256 computed | Publisher-stated digest |
|---|---|---|---|---|---|
| HyenaDNA medium-450k | `LongSafari/hyenadna-medium-450k-seqlen` on HuggingFace (HazyResearch / Stanford group) | HF commit `820fe013ec58c0f87f8caba21af0c48fdc8d0ddd` (equals GEPER pin; confirmed `git rev-parse HEAD` of the clone and the API `sha`). Source code: vendored `geper/hyena-dna`, git HEAD `d553021b483b82980aa4b868b37ec2d4332e198a` (equals GEPER pin), clean tree. | HF tag `bsd-3-clause` (weights); the vendored code repo ships `LICENSE` = Apache 2.0 | `config.json` 536 B `bd0e2fe6…d7d6fa`; `weights.ckpt` 165,322,737 B `3e315ab560f99e26db939267ed40224f3be771791833475c0794928a4cdbca1b` | weights.ckpt: HF LFS sha256 identical. config.json: none (not LFS). |
| RNA-FM `rna_fm_t12` | Official `rna-fm` 0.2.2 (PyPI, ml4bio/RNA-FM); weight file mirrored on HF `cuhkaih/rnafm` | HF commit `91d4a46d28d8054a7b429955e8fc0c253ba0afd6` (GEPER pin; API `sha` equal). The run log does not say whether the file came from the HF mirror or the official CUHK host, so I cannot state which was used; the bytes equal the pinned file either way. | PyPI package: MIT. HF mirror card: `apache-2.0` (the two differ; unresolved, flagging only) | `RNA-FM_pretrained.pth` 1,194,424,423 B `5b5d7d87b37c291ef42c140ef9edf7aea29f255fa2a4fd435f776c52e93d5e99` | HF LFS sha256 identical. PyPI wheel `rna_fm-0.2.2` sha256 `4fff7289…5e0b4` (published; wheel file not hash-checked here, installed by `pip`). |
| ESM2 650M | `facebook/esm2_t33_650M_UR50D` (HF now redirects to `biohub/esm2_t33_650M_UR50D`) | HF commit `08e4846e537177426273712802403f7ba8261b6c` (GEPER pin; API `sha` equal under the new name) | HF tag `mit` | `model.safetensors` 2,609,506,392 B `a08adabb949fa67ad3c14b509d04fd60368b35007b0095e3358f81200c4f4db0`; `config.json` 724 B; `vocab.txt` 93 B; `tokenizer_config.json` 95 B; `special_tokens_map.json` 125 B (all five in the evidence file) | model.safetensors: HF LFS sha256 identical. Small files: none. |
| SpliceBERT `SpliceBERT.1024nt` | Chen et al. 2023, Zenodo record 7995778 (`models.tar.gz`) | Zenodo record 7995778 (immutable deposit; published 2023-06-02, DOI 10.5281/zenodo.7995778) | Zenodo record-level licence `cc-by-4.0` (archive-level metadata only) | Archive 217,605,407 B, sha256 `2d07fb041c3784a538559c368805ae84ca3daeb888772aa3bbe82f48dd576662`. Extracted `pytorch_model.bin` 78,883,755 B `2ad91428c318e6c49233154073ca7a35f5f7899c9f4be3444775bae3dba0149d`, plus config/tokenizer files (all in evidence). | Zenodo `md5:a51911d7d59fa6f0b07db4abaa820d84`; my re-download of the archive gave the identical md5. No publisher sha256. |
| SpliceFormer replicate 0 (`transformer_encoder_40k_171022_0`) | `benniatli/Spliceformer` on GitHub, raw file | Git commit `2c225dc23794007d7fc0db6b710b5addf2330303` (GEPER pin) | **Not independently confirmed.** My fetch of `LICENSE`, `LICENSE.md`, `LICENSE.txt` at that commit returned 404 and its `README.md` states no licence. GEPER's own plugin text says MIT, citing a README badge I could not find at this commit. | 4,677,821 B `ca3f4f4388838255a110b06491152db5bad2f7d6e14a601e99db41ee654455b1` | None published (raw GitHub file). |
| MMSplice five submodels | `mmsplice` 2.4.0 wheel on PyPI (Gagneur lab), installed `--no-deps --require-hashes` exactly as `geper/requirements.txt` specifies | PyPI release 2.4.0 | PyPI metadata: MIT | `Acceptor.h5` 104,208 B `e696c29e…aa44`; `Donor.h5` 268,760 B `d1e17b9f…5c6`; `Exon.h5` 45,248 B `aea7f0af…c94`; `Intron3.h5` 70,484 B `f52a1100…9363`; `Intron5.h5` 70,436 B `84738869…65f6`; `layers.py` 15,173 B `11baa6b2…da71` (full digests in evidence) | The wheel's sha256 `d70a3a28…b60a` is PyPI-published and was enforced by `pip --require-hashes` (install succeeded). No per-`.h5` publisher digest. |
| Evo2 7B base (not downloaded) | `arcinstitute/evo2_7b_base` on HuggingFace | HF commit `074097e9dc788e8bfe045d6495b9f6153a7c6bfc` (API `sha` equal to GEPER pin) | HF tag `apache-2.0` | Not downloaded. API lists `evo2_7b_base.pt` as 13,006,429,947 B, LFS sha256 `d8a0e775a5d849921b8725837c6a3cbc71fa15e712f4189a2ed52ef955aad29b`, equal to the manifest value. This is metadata only, not a verification of any file. | n/a |

Raw publisher API responses: `docs/review/evidence/onb59/publisher_metadata/` (in `facebook_esm2.json` the 100-entry list of public Space names was omitted because it triggered a gitleaks generic-api-key false positive in CI run 681 (those names are public repository names, not credentials); the model sha, file list and LFS digests are unchanged).

## 3. Resource table

All numbers are from `docs/review/evidence/onb59/raw/<model>_<A|B|C>.json`. Environment (identical for all): CPU count 4, torch threads 4, Linux 6.18.44 x86_64 glibc 2.39, Python 3.12.3, `torch 2.7.1+cpu`, CUDA not available. Models other than MMSplice: `transformers 4.56.2`, `numpy 2.5.4`, `einops 0.8.1`, `rna-fm 0.2.2`, `omegaconf 2.3.1` (venv `pip freeze` in evidence). MMSplice used a second venv: `tensorflow 2.22.0`, `keras 3.15.1`, `numpy 2.1.3`, `scipy 1.18.1`, `mmsplice 2.4.0`. Peak RSS is the process `ru_maxrss` (includes the interpreter and the libraries). Process A is the cold run and includes the weight download in its load time (download time was not measured separately); B and C use the cached weights. Two `predict` calls per process.

| Model | Parameters | Input (synthetic) | Load s A / B / C | Predict s (B: call 1 / call 2) | Peak RSS MB A / B / C |
|---|---|---|---|---|---|
| HyenaDNA medium | 6,550,528 | random 4,096 nt DNA | 5.5 / 0.8 / 0.7 | 0.38 / 0.38 | 806 / 808 / 809 |
| RNA-FM | 99,521,546 | random 240 nt RNA | 14.5 / 3.1 / 3.2 | 0.14 / 0.14 | 2218 / 2026 / 2026 |
| ESM2 650M | 651,040,661 | 238-aa protein | 12.5 / 3.2 / 3.2 | 0.87 / 0.78 | 3505 / 3070 / 3070 |
| SpliceBERT 1024nt | 19,710,474 | 1,000 nt ref/alt, SNV at centre | 100.5 / 3.1 / 3.2 | 0.23 / 0.15 | 674 / 673 / 677 |
| SpliceFormer rep. 0 | 1,132,689 | 10,000 nt ref/alt, SNV at centre | 4.8 / 1.4 / 1.1 | 1.00 / 0.81 | 550 / 533 / 549 |
| MMSplice (5 Keras models) | 57,445 | 400 nt window, overhang 100/100 | 0.4 / 0.3 / 0.5 | 0.49 / 0.28 | 1058 / 1056 / 1056 |

Disk used by downloaded weights and caches in the scratchpad: 2.9 GB (HF/plugin cache) plus 1.2 GB (torch hub). No weights are in the repository.

## 4. Reproducibility

Method: for each model, three fresh Python processes (A, B, C), each loading the weights and calling `predict` twice on the identical fixed input; every numeric value in the result (excluding the `meta` timing block) was flattened to a float64 vector and hashed with SHA-256 (`docs/review/evidence/onb59/reproducibility_summary.json`, produced by `onb59_compare.py`). The flattened vector includes integer counters present in some outputs (for example `num_tokens`), so the vectors are not pure embeddings.

| Model | Floats compared | Distinct output hashes across the 6 calls | Max abs diff over all 15 pairs | Result hash (first 16 hex) |
|---|---|---|---|---|
| HyenaDNA | 258 | 1 | 0.0 | `0c813e8ae71464f4` |
| RNA-FM | 642 | 1 | 0.0 | `0249828384666607` |
| ESM2 650M | 2,562 | 1 | 0.0 | `973b00e7ff8b19c3` |
| SpliceBERT | 5 | 1 | 0.0 | `140a671ecc265507` |
| SpliceFormer | 7 | 1 | 0.0 | `450d45cb4eeb4eb6` |
| MMSplice | 5 | 1 | 0.0 | `227d5d64c29a285b` |

All outputs were finite. Sanity values: HyenaDNA and ESM2/RNA-FM `embedding_dim` 256 / 1280 / 640; SpliceBERT classified the synthetic SNV `no_significant_effect` (score 0.0861); SpliceFormer likewise (score 0.00029). These scores are on random sequence and carry no biological meaning.

Bit-identical output was observed with 4 threads on this CPU only. It is not a guarantee across CPU models, thread counts, torch builds or GPUs.

## 5. Not run, with reasons

* **Evo2 7B.** `Evo2Model.is_available()` was called for real in this environment and returned false with the class's own reason: "no CUDA GPU detected (Evo 2 has no practical CPU path)" (`evo2_availability_probe.json`). GEPER's own code and pin comments state the default checkpoint needs `flash-attn` (no practical CPU build) and larger variants need Transformer Engine with FP8. The checkpoint is 13.0 GB; the machine has 15 GB RAM and about 17 GB free disk, so even a hypothetical CPU load would not leave a usable margin. The `evo2` package was not installed and no Evo2 byte was downloaded. **No claim of validation is made.** The Evo2 digest in section 2 is registry metadata only.
* **AlphaMissense.** Precomputed score table (hg38 643 MB, needs the `tabix` binary), not weights; not attempted.
* **Enformer, Borzoi, SPiP.** Not requested; not run.

## 6. Limitations (read before citing this document)

1. Inputs are synthetic (seeded random sequences; the protein is an arbitrary valid amino-acid string typed from memory and not checked against UniProt). The run shows execution, not predictive accuracy. No output was compared with any author-published reference value, so I cannot say the outputs equal what the authors' own code gives.
2. The router (`pipeline/router.py`) and orchestrator were not exercised. The classes were called directly through `load()` and `predict()`.
3. Only the configured defaults were tested: SpliceBERT `SpliceBERT.1024nt` (not the 510nt or human variants), SpliceFormer replicate 0 (not the other nine), RNA-FM `rna_fm_t12` (not `mrna_fm_t12`).
4. MMSplice was tested through `MMSpliceModel` (five submodels, modular scores). The `service.py` path (Ensembl exon lookup, variant windows, caching) was not run; no network exon annotation was used.
5. The `HyenaDNAModel` class also needs `git`, `git-lfs` and the vendored source; all were present. It cloned the checkpoint with git-lfs from huggingface.co at the pinned commit.
6. The ESM2 load logged that `pooler.dense.weight/bias` were newly initialised. GEPER reads only `last_hidden_state`, so the pooler is not used.
7. MMSplice needed `scipy` and the first three MMSplice attempts failed with `ModuleNotFoundError: No module named 'scipy'` in a venv built from the requirements' TensorFlow line plus torch/transformers. `scipy` was not listed in `geper/requirements.txt` when this was written (now pinned `scipy==1.18.1`, see the findings document) (grep finds no line); in the other venv it was installed transitively by something in the set (not determined which). After `pip install scipy` all three runs passed. This is an observation about dependency declaration, not a conclusion; nothing was changed.
8. Python 3.12.3 was used (the default `python3` on the machine is 3.13, which `requirements.txt` rules out). The `venv141` environment named in the task had no torch, so none of it was used; two new venvs under the scratchpad were created.
9. Licences are quoted from platform metadata. SpliceFormer's licence could not be confirmed; RNA-FM's package and mirror card disagree (MIT vs Apache-2.0). Both points are now investigated in `docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md` (SpliceFormer: UNCONFIRMED at the pin, MIT only at upstream `main`; RNA-FM: code MIT, weights licence CONFLICT between sources, both permissive). Counsel, not this document, decides redistribution.
10. SpliceBERT cold-run load (100.5 s) includes downloading 217 MB from Zenodo; other cold-run loads include their downloads too. Download time was not isolated. RNA-FM's download source is not logged.

## 7. Exact commands

Scratchpad root `S=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/onb59`. All scripts are copied under `docs/review/evidence/onb59/`.

```bash
# environment 1 (torch models)
/usr/bin/python3.12 -m venv $S/v312
$S/v312/bin/pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cpu
$S/v312/bin/pip install transformers==4.56.2 einops==0.8.1 rna-fm==0.2.2 omegaconf==2.3.1 'numpy>=1.26,<3' 'pandas>=2.2' pyyaml requests tqdm biopython safetensors 'pydantic>=2,<3' psutil 'accelerate>=1.14,<2' huggingface_hub
# environment 2 (MMSplice)
/usr/bin/python3.12 -m venv $S/vtf
$S/vtf/bin/pip install 'tensorflow>=2.16,<3' 'numpy<2.2'
$S/vtf/bin/pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cpu
$S/vtf/bin/pip install transformers==4.56.2 pyyaml requests tqdm pydantic psutil biopython pandas safetensors huggingface_hub 'numpy<2.2' scipy
echo 'mmsplice==2.4.0 --hash=sha256:d70a3a281b9433b89e6a8612cc2ca2611f54c35b90f46e16772b2868ec94b60a' > $S/mmsplice-req.txt
$S/vtf/bin/pip install --no-deps --require-hashes --only-binary=:all: -r $S/mmsplice-req.txt

# one measurement process (run1.sh sets GEPER_CACHE_DIR=$S/cache TORCH_HOME=$S/torch_home GEPER_PLUGIN_CACHE_DIR=$S/cache/plugin_model_cache,
# PYTHONPATH=geper:geper/hyena-dna, runs python -I from the scratchpad, never from inside a downloaded directory)
./run1.sh <hyenadna|rna_fm|esm2|splicebert|spliceformer> <A|B|C>      # all.sh loops A,B,C over the five torch models
VENV=vtf ./run1.sh mmsplice <A|B|C>                                    # the evidence copy of run1.sh honours $VENV
python3 docs/review/evidence/onb59/onb59_compare.py $S/raw docs/review/evidence/onb59/reproducibility_summary.json
```

(`run1.sh` as shipped in evidence is the `VENV`-aware copy; the original five-model runs used the same script with `v312` fixed. The harness for the first five models was later extended with the `mmsplice` branch only; the other branches were unchanged.)

## 8. Evidence files (`docs/review/evidence/onb59/`)

`onb59_harness.py`, `onb59_compare.py`, `run1.sh`, `all.sh`; `raw/*.json` (per-process records: input hashes, timings, RSS, output hashes, first values); `reproducibility_summary.json`; `computed_vs_manifest_vs_publisher.txt`; `downloaded_files_sha256_and_size.txt`; `publisher_metadata/` (HF/Zenodo/PyPI API responses, SpliceFormer README at the pinned commit); `evo2_availability_probe.json`; `pip_freeze_venv312.txt`, `pip_freeze_venv_tf_mmsplice.txt`; `run_logs/` (copied from the scratchpad `run_logs/` the scripts write to) (stdout/stderr of every run, including the three failed MMSplice attempts' replacements; the failed attempts' logs were overwritten by the passing reruns). Output vectors (`.npy`) and all weights stay in the scratchpad and are not committed.
