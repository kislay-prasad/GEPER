# Model hardware requirements and capability detection

Scope: the five heavy AI models GEPER can route to -- Evo2, Enformer, Borzoi, SpliceBERT, SpliceFormer. Everything
below is either **measured** (by this repository, on the host named in section 2), **documented** (quoted from the
model's own repository/card, URL given), or an **estimate** (derived, unverified). Each figure says which.
No weights or datasets are stored in git; every weight file is fetched at run time from the pinned source.

Code: `geper/pipeline/models/capability.py`. Diagnostic: `python -m pipeline.models.capability` (run from `geper/`) prints
the detected hardware and every model's structured verdict as JSON.

## 1. Requirements per model

| Model | GPU needed? | VRAM | RAM (CPU run) | Disk (weights) | CPU path | Basis |
|---|---|---|---|---|---|---|
| **Evo2** `evo2_7b_base` | **Yes**, NVIDIA, compute capability >= 8.0 (Ampere/Ada/Hopper) | ~24 GB planning figure | ~32 GB planning figure | 13.0 GB (`evo2_7b_base.pt`) | **None** | cc >= 8.0 and "no FP8 needed for 7B": documented. VRAM/RAM: **estimate** (Arc Institute states none; weights alone are 13 GB) |
| **Enformer** (`EleutherAI/enformer-official-rough`) | No | not measured (no GPU here) | **8 GB** (measured peak 5.6 GB) | 1.0 GB (`pytorch_model.bin`) | Works, **opt-in** | RAM/time: **measured** |
| **Borzoi** (`johahi/borzoi-replicate-0`) | No | not measured | **6 GB** (measured peak 4.3 GB) | 0.74 GB (`model.safetensors`) | Works, **opt-in** | RAM/time: **measured** |
| **SpliceBERT** (`SpliceBERT.1024nt`, Zenodo 7995778) | No | not measured | 2 GB (measured peak 0.55 GB) | small (archive downloaded once; ~44 s here) | Works, default | **measured** |
| **SpliceFormer** (`transformer_encoder_40k_171022_0`) | No | not measured | 2 GB (measured peak 0.50 GB) | < 0.1 GB | Works, default | **measured** |

Evo2 notes (source: <https://github.com/ArcInstitute/evo2#requirements>): the 7B models run in bfloat16 without Transformer
Engine; the 40B/20B/1B models need FP8 and a Hopper GPU (GEPER pins only `evo2_7b_base`). The package depends on
FlashAttention-2, whose CUDA backend supports Ampere/Ada/Hopper only (<https://github.com/Dao-AILab/flash-attention>), so a
Tesla T4 (Turing, 7.5) cannot run it -- see `EVO2_T4_HARDWARE_FINDINGS.md`. The 24 GB / 32 GB figures are planning numbers,
not enforced: a smaller GPU is allowed to try and an out-of-memory error is reported as such.

Borzoi note: GEPER uses `johahi/borzoi-replicate-0` (plain Borzoi). The repository's *Flashzoi* variants require FlashAttention-2
and "a modern Nvidia GPU" (<https://github.com/johahi/borzoi-pytorch>); GEPER does not use them.

## 2. Measurements (CPU, this repository, 2026-12-03)

Host: 4 vCPU, 15.7 GB RAM, **no GPU**, torch `2.7.1+cpu`, transformers `4.56.2`, enformer-pytorch `0.8.12`, borzoi-pytorch
`0.5.1`. Real plugin classes (`pipeline/models/*_plugin.py`), real pinned weights, one reference/alternate pair of a
**synthetic, non-clinical** random sequence (single-base substitution in the middle), peak resident memory from `ru_maxrss`.

| Model | Input window | Load | One ref/alt pair | Peak RSS | Outcome |
|---|---|---|---|---|---|
| Enformer | 196,608 bp | 12.7 s | 57.9 s | 5.6 GB | executed on CPU, result returned |
| Borzoi | 524,288 bp | 9.3 s | 74.9 s | 4.3 GB | executed on CPU, result returned |
| SpliceFormer | 10 kb | 1.5 s | 3.4 s | 0.50 GB | executed on CPU, result returned |
| SpliceBERT | 1,000 nt | 48.7 s (incl. 1st archive download) | 7.7 s | 0.55 GB | executed on CPU, result returned |
| Evo2 | -- | -- | -- | -- | **not executed**: no CUDA GPU, `evo2` package absent |

The scores of these synthetic inputs are meaningless biologically and must not be quoted as predictions. One CPU variant
costs 1-2 minutes for Enformer or Borzoi on 4 cores; a 1,000-variant panel is therefore ~17-33 CPU-hours per model.
That is why CPU inference for those two is opt-in. Timings are for this 4-core host only; they are not GPU numbers.

## 3. What GEPER does with this

`pipeline/models/capability.py` returns, per model, a `ModelCapability`:
`{model, supported, device, reason, min_vram_gb, min_ram_gb, requires_gpu, missing_dependency, missing_weights, status_hint,
blocker, cpu_policy, hardware_source, notes}`. Decision order (first failure wins): disabled by config, missing package,
GPU required but absent / below compute capability 8.0, CPU inference not opted in, too little available RAM (container-limit
aware), too little free disk if weights must be downloaded. An unreadable quantity is never counted as a failure; it is
recorded in `notes` as unverified.

* **Evo2** -- never run without a suitable GPU; there is no CPU path and none is simulated.
* **Enformer / Borzoi** -- on a CUDA GPU they run as before. **On CPU they are now disabled unless
  `GEPER_ALLOW_CPU_LARGE_MODELS=1`** (behaviour change: previously they were attempted on CPU whenever enabled and installed).
  With the opt-in they also require the RAM above; `GEPER_SKIP_RAM_PREFLIGHT=1` disables only that RAM check (for hosts whose
  readable memory figure is wrong). Setting the opt-in is the operator's statement that the per-variant CPU cost is acceptable.
* **SpliceBERT / SpliceFormer** -- CPU is their normal path. SpliceBERT additionally stays off unless
  `GEPER_ENABLE_SPLICEBERT=true` (it is disabled by default in `config.py` because of a transformers 5.x load timeout; it loaded
  and ran fine under transformers 4.56.2 in the measurement above).
* No model is ever substituted for another. An unsupported model is reported as `disabled` with the real cause in
  `model_checkpoints[*].reason`, for example: *"Not available in this environment: no CUDA GPU detected and CPU inference for
  Enformer is not enabled: ... Set GEPER_ALLOW_CPU_LARGE_MODELS=1 to run it on CPU anyway."*
* Out-of-memory during inference (CUDA or host) is translated to *"Inference not executed ...: out of memory while running X"*,
  frees the CUDA cache, keeps other models/variants running, and is recorded as `failed` (it was attempted), not as `used`.
* The generic *"No result produced for this variant."* is gone; the reason now says whether no sequence window could be built, the
  stage did not run, or the model returned nothing without recording an error.

Status semantics are unchanged: `used` = ran and returned a result; `skipped` = available but not applicable to the variant;
`disabled` = not available in this environment/configuration for any variant; `failed` = attempted and errored.

## 4. Tests

`tests/test_model_capability.py` has three groups, labelled in its docstring: (1) decision-logic tests on **hand-built
(mocked) hardware** -- they prove the decision table, not that a model ran; (2) smoke tests on the real host; (3) genuine
inference tests on real weights, which are **skipped with an explicit reason** unless the host can run the model and
`GEPER_RUN_REAL_MODEL_TESTS=1` is set. `conftest.py` sets `GEPER_ALLOW_CPU_LARGE_MODELS=1` and `GEPER_SKIP_RAM_PREFLIGHT=1` for the
existing mocked-weight suite only.

## 5. Licences (verify before any redistribution)

GEPER downloads weights at run time and does not redistribute them. Recorded from each source's own metadata (checked
2026-12-03 via the Hugging Face model API / repository files); the fuller audit is in `LICENSE_AUDIT.md` and each plugin's
`metadata().license_notes`.

| Model | Code | Weights | Source |
|---|---|---|---|
| Evo2 | Apache-2.0 | Apache-2.0 (HF tag on `arcinstitute/evo2_7b_base`) | <https://huggingface.co/arcinstitute/evo2_7b_base> |
| Enformer | MIT (`enformer-pytorch`) | CC-BY-4.0 (`EleutherAI/enformer-official-rough`) | <https://huggingface.co/EleutherAI/enformer-official-rough> |
| Borzoi | Apache-2.0 (`borzoi-pytorch`) | CC-BY-4.0 (`johahi/borzoi-replicate-0`) | <https://huggingface.co/johahi/borzoi-replicate-0> |
| SpliceBERT | BSD-3-Clause | CC-BY-4.0 (Zenodo 7995778) | <https://github.com/biomed-AI/SpliceBERT> |
| SpliceFormer | MIT | vendored checkpoint from the pinned upstream commit | <https://github.com/benniatli/Spliceformer> |

CC-BY-4.0 requires attribution wherever the weights or outputs derived from them are redistributed. This table is a record
of metadata, not legal advice.

## 6. Limitations

* **No GPU was available**, so no GPU number (VRAM, GPU latency) was measured, and **Evo2 was never executed** here. Its VRAM/RAM
  figures are estimates; its compute-capability floor is from the FlashAttention-2 documentation.
* CPU timings are for 4 vCPU and one pair at a time; other CPUs will differ.
* Enformer/Borzoi RAM was measured at their fixed input lengths; peak RSS includes the Python/torch baseline (~0.7 GB).
* A GPU's real VRAM need for Enformer/Borzoi was not measured; `min_vram_gb` is `None` for them rather than a guess.

## 7. Technical execution capability is not clinical-use eligibility (owner decision, 2026-12-04)

* Enformer and Borzoi CPU execution is accepted **only as a research/testing capability**, behind the existing explicit opt-in (`GEPER_ALLOW_CPU_LARGE_MODELS=1`) and the RAM
  preflight. Without the opt-in a CPU-only host does not run them: the model status is `disabled` with the reason `cpu_opt_in`.
* `assess_model()` reports `execution_class` (`gpu` | `cpu_research_testing` | `None`) as a *technical* fact, and reports `clinical_use_eligible = False` and
  `gpu_validated = False` for every model on every hardware profile: nothing in this repository validates any model clinically, and no GPU measurement or GPU validation exists here.
  A CPU run is never represented as GPU validation. (`TestCpuIsResearchTestingOnlyMockedHardware`, mocked hardware: proves the labelling and the gate, not that a model ran.)
* No model is silently substituted: a model that cannot run is reported `disabled`/`failed` with its own reason; Evo2 has no CPU path and is never replaced by another model.
* Clinical-use eligibility of any AI model is a separate decision that needs validation evidence (analytical validity on the intended use, GPU/CPU numeric equivalence if both are to be
  used, version pinning) that this repository does not contain.
* Resource requirements and measured limits are in sections 1-2; CPU timings are for 4 vCPU only (about 1 to 1.5 minutes per variant for Enformer/Borzoi).
