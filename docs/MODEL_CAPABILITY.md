# Model capability, limitations and the opt-in inference path

This describes what the test suite and the code establish about each sequence model. It makes **no GPU claim**: no GPU validation was run for this closure, and nothing here is clinical validation of any model.

## Behaviour contract

* A model that cannot run reports `cannot run on this host` with a reason. It is **never silently replaced** by another model, and an out-of-memory or inference error is a failure, not a fallback.
* Standard CI downloads **no model weights** and runs no real inference.
* Real inference is a separate, explicit opt-in path (below). It is not part of the default run and is not in the CI skip allow-list.

## Per-model status in this repository

| Model | Default run (CI-equivalent) | Why | Real-inference test |
|---|---|---|---|
| Evo2 | Test runs; skips with an **allow-listed** reason on a host without CUDA | Needs a CUDA GPU; there is no CPU inference path. Reason text: `evo2 cannot run on this host: Evo2 requires a CUDA GPU and none was detected` | None possible on CPU hosts; not run here |
| SpliceBERT | Test runs; skips with an **allow-listed** reason | Deliberately disabled configuration (`GEPER_ENABLE_SPLICEBERT=true` enables it); checkpoint is not downloaded. Reason text: `splicebert cannot run on this host: SpliceBERT is disabled by configuration` | Not run here |
| SpliceFormer | Real-inference test **deselected** (`real_model` marker) | Downloads weights | `test_spliceformer_real_cpu_inference` |
| Enformer | Real-inference test **deselected** | About 6 GB RAM and about 1 minute on CPU; weights | `test_enformer_real_cpu_inference` |
| Borzoi | Real-inference test **deselected** | About 5 GB RAM and about 1.5 minutes on CPU; weights | `test_borzoi_real_cpu_inference` |
| Real FreeBayes/worker end-to-end | Variant-bearing test **deselected** | Loads model weights (minutes) | `test_variant_bearing_sample_real_freebayes_call_...` in `geper/api/tests/test_e2e_real_engine.py` |

Only the two Evo2 / SpliceBERT skip reasons are in `GEPER_ALLOWED_SKIP_PATTERNS` in `.github/workflows/pytest.yml`. Any other skip still fails under `GEPER_REQUIRE_DEPS=1`.

## Running the opt-in path (a model-enabled host)

```bash
cd geper
GEPER_RUN_REAL_MODEL_TESTS=1 python -m pytest -c pytest.ini -m real_model tests/test_model_capability.py -rs
```

```bash
cd geper
E2E_REAL_MODELS=1 CLINICAL_TEST_DSN=<disposable PostgreSQL DSN> python -m pytest -c pytest.ini -m real_model api/tests/test_e2e_real_engine.py -rs
```

Selecting `-m real_model` **without** the flag is deliberately loud: under `GEPER_REQUIRE_DEPS=1` the resulting skips are errors, because a model-enabled run that did not enable the models has not tested anything. The second command also needs real `minimap2`, `samtools`, `bcftools` and `freebayes` on `PATH` and weights cached locally. The clinical fixtures drop the public schema, so use a disposable database only.

## Limitations

* CPU inference results are plumbing and shape checks, not accuracy or clinical-validity evidence.
* Evidence sources are switched off in the end-to-end test, so its interpretation content is not clinically meaningful.
* Dependency advisories on the model stack (`torch`, `transformers`) are an open owner decision (`docs/BACKEND_SECURITY_REVIEW.md`).
