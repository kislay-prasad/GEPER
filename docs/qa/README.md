# GEPER — QA documentation pack

Prepared as a structured QA cycle over the backend (clinical platform, GEPER interpretation engine, Kim pipeline, bridge). One document per requested area, plus the four QA deliverables.

> **QA passing does not mean GEPER is clinically validated.** Clinical accuracy and clinical workflow approval require qualified clinical reviewers (see `docs/review/CLINICAL_VALIDATION_PROTOCOL.md`).

## The four deliverables
| # | Deliverable | File |
|---|---|---|
| 1 | Test Case Document — all scenarios | [`TEST_CASE_DOCUMENT.md`](TEST_CASE_DOCUMENT.md) |
| 2 | Bug Report — every issue, with steps to reproduce | [`BUG_REPORT.md`](BUG_REPORT.md) |
| 3 | Test Execution Report — passed / failed / blocked | [`TEST_EXECUTION_REPORT.md`](TEST_EXECUTION_REPORT.md) |
| 4 | Final QA Sign-off — what is ready, what is not | [`FINAL_QA_SIGNOFF.md`](FINAL_QA_SIGNOFF.md) |

## One document per area
| Area | File |
|---|---|
| 1 API testing | [`01_API_TESTING.md`](01_API_TESTING.md) |
| 2 Authentication & security | [`02_AUTHENTICATION_AND_SECURITY.md`](02_AUTHENTICATION_AND_SECURITY.md) |
| 3 Patient & hospital management | [`03_PATIENT_AND_HOSPITAL_MANAGEMENT.md`](03_PATIENT_AND_HOSPITAL_MANAGEMENT.md) |
| 4 Genomic pipeline | [`04_GENOMIC_PIPELINE_TESTING.md`](04_GENOMIC_PIPELINE_TESTING.md) |
| 5 QC | [`05_QC_TESTING.md`](05_QC_TESTING.md) |
| 6 Variant & clinical interpretation | [`06_VARIANT_AND_CLINICAL_INTERPRETATION.md`](06_VARIANT_AND_CLINICAL_INTERPRETATION.md) |
| 7 Reports | [`07_REPORT_TESTING.md`](07_REPORT_TESTING.md) |
| 8 Clinical review | [`08_CLINICAL_REVIEW_TESTING.md`](08_CLINICAL_REVIEW_TESTING.md) |
| 9 Database | [`09_DATABASE_TESTING.md`](09_DATABASE_TESTING.md) |
| 10 Performance | [`10_PERFORMANCE_TESTING.md`](10_PERFORMANCE_TESTING.md) |
| 11 Audit & logging | [`11_AUDIT_AND_LOGGING_TESTING.md`](11_AUDIT_AND_LOGGING_TESTING.md) |
| 12 Recovery & reliability | [`12_RECOVERY_AND_RELIABILITY_TESTING.md`](12_RECOVERY_AND_RELIABILITY_TESTING.md) |

## Evidence model
Two kinds of evidence, never mixed up in the documents:
1. **New QA tests** written in this cycle — `qa/` (≈ 180 tests, lint-clean under the repo's ruff gate). They are black-box where possible (real FastAPI app, real PostgreSQL) and are the primary evidence for areas 1–3, 5, 9, 10, 11.
2. **The repository's own suites**, re-run in this cycle (≈ 700 test files). Cited by file name; totals in the execution report.

## How to re-run
```bash
# private disposable PostgreSQL (never point at a database with data)
eval "$(scripts/private_test_pg.sh start qa)"          # exports CLINICAL_TEST_DSN + DISPOSABLE/REQUIRE flags
pip install -e .                                       # makes `shared` importable in subprocesses

# new QA tests
python -m pytest qa/clinical_api -rA                   # API / security / tenancy / DB / perf probes
( cd kim_pipeline && PYTHONPATH=. python -m pytest ../qa/pipeline/test_qa_fastq.py )
( cd geper && GEPER_DEV_INSECURE=1 python -m pytest -c pytest.ini ../qa/pipeline/test_qa_interpretation.py ../qa/pipeline/test_qa_report.py ../qa/pipeline/test_qa_recovery.py )   # py3.12 venv
python qa/pipeline/perf_pipeline.py fastq 1000000      # and: (cd geper && python ../qa/pipeline/perf_pipeline.py vcf 1000000)

# repository suites (see docs/TEST_ENVIRONMENT.md)
python -m pytest clinical/tests -rs
( cd kim_pipeline && PYTHONPATH=. python -m pytest tests -rs )
( cd geper && GEPER_DEV_INSECURE=1 python -m pytest -c pytest.ini tests/ api/tests/ ../bridge/tests -rs )
```
Three findings are pinned as `xfail(strict=True)` tests: they stay green while the defect exists and turn red when it is fixed, which is the cue to delete the marker.
