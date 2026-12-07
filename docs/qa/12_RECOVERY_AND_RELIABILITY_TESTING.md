# 12 · Recovery & Reliability Testing

**Method:** `qa/pipeline/test_qa_recovery.py` (19 tests on the resume guard) plus the existing suites listed below. **Live kill-and-resume of a real multi-hour pipeline run was not performed** (no complete real pipeline in this environment).
**Verdict:** PASS at logic / unit level; end-to-end chaos testing is an open item.

| ID | Scenario | Expected | Result |
|---|---|---|---|
| REC-01 | Resume with the **same** input | `reuse` | **PASS** |
| REC-02 | Resume after **input VCF changed** (added record, one-byte change, different assembly, different sample) | `supersede` (old document moved aside, never deleted, never reused) | **PASS** (4 variants + `supersede` keeps bytes) |
| REC-03 | Resume against an already **reviewed** report (`in_review`, `approved`, `final`, `released`, `returned`) | `refuse_reviewed` — never overwritten silently | **PASS** (5/5) |
| REC-04 | **Corrupted / foreign checkpoint** (None, list, string, int, `{}`, no fingerprint, fingerprint not a dict) | never reused | **PASS** (7/7) |
| REC-05 | Prior results for variants not in the new run | left behind, not merged | **PASS** |
| REC-06 | Checkpoint bound to BAM/VCF digests and tool versions | reused artefacts verified | **PASS** via `kim_pipeline/tests/test_checkpoint_artifact_binding`, `test_checkpoint_input_integrity`, `test_stab_job01_checkpoint_input_binding` (latest commit `7384dec`) |
| REC-07 | Model checkpoint integrity / provenance (`PIPE-12`) | tampered weights refused | **PASS** via `geper/tests/test_pipe12_checkpoint_*` |
| REC-08 | **Missing model dependencies** | explicit degraded / not-evaluated state, run marked incomplete | **PASS** via `test_model_capability`, `test_negative_result_orchestrator` (degraded run → `analysis_incomplete`, REP-05) |
| REC-09 | **Server restart during analysis**; worker crash; job re-binding | jobs recovered, no double processing | **PASS** via `geper/api/tests/test_wrk07_recovery.py`, `test_closure_worker_job_bind_race`, `test_signoff_publication_crash` (the DB-dependent subset ran in the second geper pass — see execution report) |
| REC-10 | **Failed job must not yield a misleading report** | no recordable report; audit-only document | **PASS** (REP-05; `test_report_generated_vs_resume_moment`) |
| REC-11 | Interrupt (SIGTERM/SIGKILL) of a real pipeline run mid-stage and resume from checkpoint | clean resume | **NOT RUN** live |
| REC-12 | Database failover / disk full during write | clean error, no partial report | **NOT RUN** (rollback semantics proven in DB-05) |

## Recommendation
Schedule a staged chaos drill (kill worker mid-alignment, mid-annotation, mid-report; corrupt a checkpoint byte; swap the input VCF) on a deployed staging stack with real tools, using the existing runbooks.
