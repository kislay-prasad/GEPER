# 10 · Performance Testing

**Environment (important):** 4 vCPU / 15 GB RAM container, **no GPU**, PostgreSQL on the same host, in-process ASGI client (no network hop, no TLS, one Uvicorn worker equivalent). Numbers are a *baseline for comparison*, not a capacity statement for production.
**Method:** `qa/clinical_api/test_qa_perf.py`, `qa/pipeline/perf_pipeline.py`.

## API
| ID | Test | Result |
|---|---|---|
| PERF-01 | Single user, `GET /clinic/patients?limit=50` on a 200-patient org, n = 100 | p50 **17–18 ms**, p95 **20–27 ms**, max ≤ 48 ms (3 runs) |
| PERF-02 | Single user, `POST /clinic/patients`, n = 50 | p50 **15–17 ms**, p95 **20 ms** |
| PERF-03 | **20 concurrent users × 15 requests** (300 GETs) | **0 errors** in every run, 76–83 req/s, p50 **230–255 ms**, p95 **320–360 ms**, p99 ≈ 350–420 ms (latency rises ~13× vs. single user: the service is CPU/DB-bound at this size) |
| PERF-04 | **10 concurrent logins** (bcrypt + TOTP) | all 204; p50 **1.2–1.6 s**, max 1.5–1.7 s (QA-OBS-006: login is CPU-heavy by design; a morning log-on rush will queue) |

## Pipeline
| ID | Test | Result |
|---|---|---|
| PERF-05 | Kim FASTQ validate, paired, 100 000 pairs × 150 bp (gz 12 MB) | 2.1 s, peak RSS 19 MB |
| PERF-06 | Kim FASTQ validate, paired, **1 000 000 pairs × 150 bp** (gz 119 MB) | 13.9 s, peak RSS **19 MB** (streams; count-only after 500 k records, structure still checked) |
| PERF-07 | VCF parse, 100 000 records | 0.4 s, 81 MB |
| PERF-08 | VCF parse, **1 000 000 records** (25 MB) | 4.1 s (≈ 244 k rec/s), peak RSS **540 MB** (QA-OBS-007) |
| PERF-09 | RAM / GPU of the AI models (HyenaDNA, ESM2, AlphaMissense, Evo 2, …) | **NOT MEASURED** — no weights, no GPU, offline. Evo 2 needs CUDA (`docs/MODEL_HARDWARE_REQUIREMENTS.md`, `EVO2_T4_HARDWARE_FINDINGS.md`) |
| PERF-10 | Large FASTQ through real alignment + calling; long-running jobs; behaviour under high server load with workers | **NOT RUN** (aligner/caller chain incomplete; no load-generator against a deployed stack) |

## Observations
* **QA-OBS-006** login p50 1.2–1.6 s at 10 simultaneous logins on 4 vCPU.
* **QA-OBS-007** `VCFParser.parse()` is O(n) memory (~0.54 KB/record).
* Existing load assets to run in staging: `clinical/tests/idn08_load_harness.py`, `test_idn08_handlers_run_off_the_event_loop`, `geper/PERFORMANCE_REPORT.md`, `docs/review/PGBOUNCER_VERIFICATION.md`.
