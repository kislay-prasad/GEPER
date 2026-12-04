# Final targeted backend gap audit

Local only; nothing pushed, PR #55 untouched. Built on 0366fa4. This audit looked for **genuinely missing backend implementation** in eight areas and did not add features. It is an engineering read-through plus tests, not a clinical validation or a penetration test.

## Gaps found and closed

### G1. Checkpoint resume trusted reused BAM / VCF by existence only (closed)

* **Where:** `kim_pipeline/pipeline/orchestration/runner.py`, `PipelineRunner.run`, the "SKIPPED (checkpoint)" branches of the alignment and variant-calling stages.
* **Missing behaviour:** the checkpoint bound a resume to R1/R2, reference, configuration and pipeline version, but a reused `sorted_bam_path` or `filtered_vcf_path` was only checked with `.exists()`. A truncated, replaced or hand-edited intermediate fed every later stage. The brief asked for binding to prior stages; that part was missing.
* **Fix:** `_record_artifact_digest` stores path, size and SHA-256 when a stage completes; `_verify_artifact_digest` refuses (`FastqPipelineError`) if the file changed, moved, or if a completed stage has no recorded digest (a checkpoint from before this binding is refused, not trusted, like the existing no-manifest rule; no override).
* **Tests:** `kim_pipeline/tests/test_checkpoint_artifact_binding.py` (11): unchanged accepted; same-size replacement, truncation, path change, missing digest and per-stage digest refused, and two run-level tests that resume through `PipelineRunner.run` with a tampered BAM and with no digest. Mutation check: removing the verification call made both run-level tests fail.

### G2. Tool versions were not part of the compared checkpoint manifest (closed)

* **Where:** same file, `_build_input_manifest`, `_MANIFEST_COMPARED`.
* **Missing behaviour:** the brief listed tool versions among the things a resume must find unchanged. Only the pipeline version was compared, so a samtools or FreeBayes upgrade between a first run and its resume mixed stage outputs silently.
* **Fix:** the manifest (schema 2) records `tool_versions` (samtools via the existing reader, FreeBayes via `installed_version`, each `NOT READ: ...` when unreadable, never assumed) and `tool_versions` is compared on resume; a manifest without it is refused when completed stages would be reused. The aligner version is not compared separately; it is recorded in the BAM `@PG` header, which G1's digest binds.
* **Tests:** same file: recorded, changed tool refused, missing key refused, nothing refused when nothing is reused, the real reader never raises.

## Areas audited with no code gap

| # | Area | Finding |
|---|---|---|
| 1 | API endpoints and frontend contracts | No frontend code in the repository calls the backend (`frontend/chromosome-explorer` renders fixtures; `site/` is static pages), so there is no in-repo contract to compare against. No endpoint was invented. |
| 2 | Patient clinical trends API | `GET /portal/me/trends` exists (`clinical/portal_endpoints.py`, `list_my_trends`; DAO `list_my_report_trend`): the authenticated patient's own released reports as a series with the amendment edge and retraction flag, tested in `test_w136_trends_retraction.py` and `test_w138_patient_portal_api.py`. The staff `GET /patients/{patient_id}/variant-trends` (a series of ACMG classifications) was deliberately never merged: the portal design records two reasons and a decision on whether to serve classifications to patients. Implementing it would be a new product feature and a clinical-content decision, so it is **not** implemented here. |
| 3 | Checkpoint / resume | G1 and G2 above. Covered already: R1/R2 swap and mis-pairing, reference change, config change, pipeline version, legacy checkpoint, interrupted and valid resume. A truncated checkpoint JSON is read as "nothing completed", which re-runs every stage (safe, redundant). The checkpoint write is not atomic; the failure mode is lost resume progress, not wrong reuse, so it was left alone. |
| 4 | Review workflow transitions and authorization | Verified requirement by requirement in `docs/REVIEW_WORKFLOW_VERIFICATION.md` (roles, two-person rule, open-disagreement block, immutability triggers, append-only history). `create_interpretation` has no HTTP route (DAO only, Interpreter-gated). Known limit unchanged: the approval completeness gate acts on explicit incompleteness signals; ingestion (`validate_engine_output`) is the primary line. Tightening it to require `run_complete` would break every fixture that inserts minimal documents and is a policy change, so it is documented, not changed. |
| 5 | QC / report / pipeline state | QC gate, D1, D4, D3 and the worker's refusals are covered by the suites below. |
| 6 | Evidence integration and error handling | Unavailable or disabled sources yield `not_evaluated` / per-source health, never absence (existing EVD tests; `docs/MTDNA_EVIDENCE.md`). Not re-probed live this round. |
| 7 | Database constraints, migrations, tenant isolation | No migration added in the closure (schema version 25). The tenant-isolation route census and the D5 cross-organisation tests ran in the clinical suite. |
| 8 | End-to-end integration | Real-component bridge tests and the opt-in real-engine worker test passed earlier; the bridge suite was re-run after G1/G2. |

## Files changed

* `kim_pipeline/pipeline/orchestration/runner.py`
* `kim_pipeline/tests/test_checkpoint_artifact_binding.py` (new)
* `docs/BACKEND_FINAL_GAP_AUDIT.md` (new)

## Tests executed (this round, exact)

| Run | Result |
|---|---|
| `test_checkpoint_artifact_binding.py` + `test_checkpoint_input_integrity.py` + `test_stab_job01_checkpoint_input_binding.py` | 38 passed |
| Mutation: alignment verification call removed | 2 failed, 9 passed (the two run-level tests), then restored |
| Kim suite (`kim_pipeline/tests`, real tools on PATH) | 1,518 passed, 3 skipped (blastn absent twice, `build` package absent once); was 1,507 before the 11 new tests |
| `bridge/tests` (real tools on PATH, `GEPER_REQUIRE_DEPS=1`) | 123 passed |
| `ruff` on changed files; `mypy --config-file mypy.ini` (14 files) | clean |

Not re-run, because nothing they cover changed: the GEPER CI-equivalent suite (6,660 passed at 0366fa4) and the clinical suite (6,791 passed). `clinical/` and `geper/` were not touched.

## Compatibility note

A checkpoint written before this change cannot be resumed: it has no artifact digests and no `tool_versions`, and is refused with a message naming what is missing. The remedy is the existing one (restart without `--resume`). No deployed submitter is known to hold such a checkpoint; confirm before rollout.

## Remaining coding gaps

None that the existing architecture clearly requires. Open items are decisions or environments, not code: the staff variant-trends route (product and clinical decision), a stricter approval completeness gate (policy change with fixture impact), non-atomic checkpoint writes (robustness only), the full Docker image build (disk), and the governance approvals listed in `docs/BACKEND_FINAL_ACCEPTANCE.md` section 14.

## Verdict

**Backend coding is complete for the stated scope after G1 and G2.** Feature development can be frozen. This is not clinical readiness: thresholds, wording, reviewer roles and validation on real data remain with their owners.
