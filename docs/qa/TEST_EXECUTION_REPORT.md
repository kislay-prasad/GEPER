# GEPER QA — Test Execution Report

**Base commit:** `29eac0c` · **Branch:** `claude/sweet-goodall-y470nm` · **Date:** 2026-12-07
**Environment:** Linux container, 4 vCPU, 15 GB RAM, **no GPU, no outbound network to data sources (`GEPER_BLOCK_NETWORK=1`), no model weights**. Python 3.13 (clinical, Kim) and 3.12 + CPU torch 2.7.1 (GEPER, as the repo requires 3.11–3.12). PostgreSQL 16, private disposable clusters (one per runner; the clinical fixtures drop schemas). Installed: minimap2, samtools, bcftools, bwa, nginx. **Not installed:** freebayes, blastn, huggingface weights.

## 1. Summary
| Suite | Passed | Failed | Blocked / skipped | Notes |
|---|---:|---:|---:|---|
| **New QA tests** `qa/clinical_api` (real app + DB) | 140 | 0 | 0 (+3 `xfail` = confirmed open defects) | |
| **New QA tests** `qa/pipeline` (FASTQ 19, QC/ACMG/VCF 55, report 17, recovery 19) | 110 | 0 | 0 | run in the correct interpreter per file (see README) |
| **Repo** `clinical/tests` (261 files, 6 793 tests) | 6 793 | 0 | 2 skipped | 9 initially errored only because `nginx` was missing; after installing it the 9 pass (`test_onb64_reverse_proxy_real`). 2 skips: PostgreSQL server log probe refuses to run as root |
| **Repo** `geper/tests` + `geper/api/tests` + `bridge/tests` (with DB) | 6 589 | 0 | 38 skipped, 84 deselected | `test_c3_grch37_full_engine.py` deselected (see below) |
| **Repo** `test_c3_grch37_full_engine.py` (protected) | — | **17 errors** | — | QA-BUG-005, known baseline |
| **Repo** `kim_pipeline/tests` | 1 483 | 0 | 7 skipped | needs `pip install -e .` |
| **Repo** `shared/tests` | 43 | 0 | 0 | repo ruff gate is clean with the new `qa/` files |
| **Total** | **≈ 15 150** | **0 product-test failures + 17 known C3 errors** | **≈ 50 skipped** | plus 3 pinned defects |

## 2. Failed
* **17 × `test_c3_grch37_full_engine`** — QA-BUG-005 (stale protected fixture; sign-off guard is right).
* **3 pinned defects** (assertions that currently fail by design, as `xfail strict`): QA-BUG-001 future DOB, QA-BUG-002 duplicate patient, QA-FINDING-003 audit log owner-rewritable.

## 3. Blocked / not run (and why)
| Item | Blocker |
|---|---|
| Real alignment → variant calling end-to-end (`test_freebayes_real`, `bridge/test_e2e_real_components`) | freebayes not buildable/installed here |
| Real-model inference (AlphaMissense, ESM2, Enformer, Borzoi, SpliceBERT, Evo 2, MMSplice weights) | no weights, no network; Evo 2 needs CUDA GPU |
| Live ClinVar / gnomAD / dbSNP / UniProt / Ensembl queries | network blocked on purpose; replayed fixtures only |
| RAM/GPU of AI models, large real-pipeline load, high-load / soak testing | no GPU, no deployed multi-worker stack |
| Live kill-and-resume of a real pipeline; server restart mid-analysis in a real deployment | no complete real pipeline; unit/logic level done |
| Docker image build, compose deployment, TLS/proxy headers on the real stack | not attempted (docs/DEPLOYMENT_*); nginx proxy test file passes |
| PostgreSQL log probe (2 tests) | server cannot run as root |
| 38 GEPER skips: optional model plugins not installed, tabix/bgzip, mypy, Windows-path tests | environment |

## 4. Per-area result
| Area | New tests | Existing suites | Verdict |
|---|---|---|---|
| 1 API | 96 route-auth + 10 | HTTP suites | PASS (2 defects) |
| 2 Auth & security | 40+ | auth / tenancy / MFA | PASS (1 hardening finding) |
| 3 Patient & hospital | 20+ | onboarding, consent | PASS with 2 defects |
| 4 Pipeline | 29 | Kim, bridge | PASS for FASTQ/VCF; alignment/calling NOT RUN; C3 red |
| 5 QC | 20 | negative-result | PASS |
| 6 Interpretation | 15 | ACMG/ClinVar/gnomAD | PASS (logic only) |
| 7 Report | 17 | report suites | PASS (no human PDF review) |
| 8 Clinical review | 36 | review/sign-off/retraction | PASS (DAO-level workflow) |
| 9 Database | 8 | 22 migration files | PASS (1 finding) |
| 10 Performance | 4 + 4 timings | idn08 harness (not run) | Baseline only; models/GPU/load NOT RUN |
| 11 Audit & logging | 6 | audit suites | PASS (2 observations) |
| 12 Recovery | 19 | checkpoint / wrk07 | PASS at logic level; live chaos NOT RUN |

## 5. Process notes (for honesty)
* A first full clinical run was cut off at 91 % by my own 50-minute `timeout`; it was re-run in three database shards with no timeout and these are the numbers above.
* One QA run briefly shared a scratch database with another suite, which produced spurious failures; that run was discarded and repeated alone (all clean).
* Timings are in-process on one 4-vCPU box — baselines, not capacity.


## Addendum: end-to-end pass

| Run | Result |
|---|---|
| HTTP clinical workflow (`qa/clinical_api/test_qa_e2e_workflow.py`): admin test, patient, consent, order, sample, QC, role and cross-hospital refusals | passed; found **QA-BUG-010** (failed QC flipped to passed, 204, audited) |
| Real engine, `nuclear_test.vcf`, `--ai-only --max-variants 5`, network blocked, CPU | exit 0, status complete, 5 variants, 36-page draft PDF; BRCA1/TP53 Pathogenic and Likely Benign, PRNP VUS; QC UNRESOLVED; model plugins skipped |
| Repo e2e tests (bridge, geper/api) | 70 passed |
| geper.in / `site/` | static marketing site, no upload or app; no FASTQ/VCF website test possible |

Not done: FASTQ alignment and variant calling (no freebayes), model weights/GPU, live ClinVar/gnomAD, human review of the PDF.
