# Backend gaps closure -- evidence (branch `backend-gaps-closure`, local, not pushed)

Scope: the six remaining backend gaps after PR #53/#54. Backend only. No clinical-validity claim is made by any test below.

| WS | Gap | What changed | Evidence / doc |
|---|---|---|---|
| 1 | mtDNA interpretation | gnomAD-mt population evidence (separate from nuclear gnomAD); McCormick 2020 PM2_Supporting/BA1/BS1; heteroplasmy context; integrity-checked snapshot (never committed) | `docs/MTDNA_EVIDENCE.md`, `geper/tests/test_mtdna_population_evidence.py` (40) |
| 2 | Model execution | `pipeline/models/capability.py`: hardware/dependency detection with real reasons; no silent substitution; OOM reported as failed (attempted); CPU opt-in for Enformer/Borzoi (**behaviour change**) | `geper/MODEL_HARDWARE_REQUIREMENTS.md`, `geper/tests/test_model_capability.py` |
| 3 | Negative results | `report/negative_result.py`; four distinct outcomes; opt-in via `GeperPipeline(negative_result_report=True, variant_caller_completed=...)`; default stays fail-closed | `docs/NEGATIVE_RESULT_REPORTS.md`, 23 + 4 tests |
| 4 | Checkpoint integrity | Kim hashes paired FASTQ/reference/config; resume refused on any change; R1/R2 identity/order validated | `docs/BACKEND_FINAL_ACCEPTANCE.md` 4.4, `kim_pipeline/tests/test_checkpoint_input_integrity.py` (17) |
| 5 | Audit semantics | cross-tenant by-id lookups returning nothing and failed logins are `denied` (was `success`); HTTP answers unchanged; no migration (outcome is free text) | `clinical/tests/test_audit_outcome_refused_lookups.py` |
| 6 | QC + E2E | QC contract chain test; non-finite `found` QC value now refused; automated FASTQ->report E2E on simulated data | `docs/E2E_VALIDATION.md`, `bridge/tests/test_qc_contract_chain.py`, `bridge/tests/test_e2e_fastq_to_vcf_bridge.py`, `geper/api/tests/test_e2e_fastq_to_report.py` |

Also fixed: the slim clinical image did not copy `geper/pipeline/mtdna/` (final-report renderer would fail to import); caught by `test_stab_slim_image_renderer.py`.

## Results (final run on the merged tree, commit 944aee2 and ancestors; sandbox CPU only, no GPU, no Docker image build)

Every suite ran alone against its own private PostgreSQL cluster (`scripts/private_test_pg.sh`), with no agent worktrees present. Environment: `docs/TEST_ENVIRONMENT.md`.

| Suite | passed | failed | skipped | errors |
|---|---|---|---|---|
| GEPER CI-equivalent (`tests/ api/tests/ ../bridge/tests`, 18 pinned C3 `--deselect`s kept; full model stack, torch 2.7.1+cpu) | 6,524 | 0 | 11 | 0 |
| Kim pipeline (`kim_pipeline/`, `PYTHONPATH=kim_pipeline:<repo root>`) | 1,464 | 0 | 8 | 0 |
| Clinical (`clinical/tests`, PostgreSQL 16, `CLINICAL_REQUIRE_DB=1`) | 6,759 | 4 | 2 | 0 |
| Clinical re-run of the 4 failures after the fix | 14 (whole file) | 0 | 0 | 0 |
| ruff (whole repo, 0.17.6; CI pins 0.16.1) | clean | | | |
| mypy (`mypy.ini`) | clean | | | |

Skips (all stated, none hidden): real-model CPU inference (opt-in `GEPER_RUN_REAL_MODEL_TESTS=1`), Evo2 (CUDA only), SpliceBERT disabled/not downloaded, mypy canary (mypy absent in that venv), Windows-only path tests, Kim: blastn / minimap2 / samtools / freebayes / `build` not installed, clinical: 2.

The 4 clinical failures were real and are fixed: the final-report renderer now imports `geper/report/negative_result.py` and the slim image did not copy it (`test_stab_slim_image_renderer.py`). `clinical/Dockerfile.slim` and its `.dockerignore` now list it; the guard passes. The clinical suite was not re-run end to end after this one-line packaging fix (80 minutes); the slim-image file and the image-pin tests were.

Defects found by running the suites and fixed (all mine, from this work): (1) `mtdna_population_result` was passed to `_build_ai_model_status` instead of `interpret()`: every variant would have raised `TypeError`, and chrM population evidence never reached the engine. Regression tests added (AST, mutation-checked). (2) stale line anchors in `ACMG_CRITERIA_COVERAGE.md`; (3) `mtdna_population` missing from `provider_roles.py`; (4) slim image packaging (above).

Earlier-run artefacts, stated for honesty: concurrent sessions on one test database (fixtures drop the schema) gave spurious errors; agent worktrees under `.claude/worktrees/` make source-scanning guard tests count duplicate files. Both are avoided by the isolation rules in `docs/TEST_ENVIRONMENT.md`.

## Stand-ins and what is not verified here

* The E2E tests (`geper/api/tests/test_e2e_fastq_to_report.py`, `bridge/tests/test_e2e_fastq_to_vcf_bridge.py`) use a **simulated aligner, simulated variant caller and an engine stand-in** (which uses the real `negative_result` builder and the real `main.py` flag parser). The negative path has never run inside the worker with the real `geper/main.py` as a subprocess; `GeperPipeline` and the CLI are covered in-process (`test_negative_result_orchestrator.py`, `test_negative_result_cli.py`).
* No real aligner/caller (minimap2, samtools, freebayes absent), no real LIMS, no live external databases, no model weights, no GPU, no Docker image build.
* Real Enformer/Borzoi CPU inference tests are opt-in and were not run in the final run.
* Nothing here is clinical validation.

## Open decisions for the clinical / product owners

1. **QC thresholds** (`GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN`, `GEPER_QC_BASES_AT_20X_PASS_MIN`, `GEPER_QC_Q30_SCORE_PASS_MIN`): placeholders 30 / 90 / 85 are display-only and never gate; until all three are explicitly configured and approved, no negative report can be produced and variant runs show "QC unresolved".
2. How Kim-produced runs satisfy `bases_at_20x` (Kim reports `not_run`, so a Kim-only run exits 4 / `analysis_incomplete`).
3. Whether the submitter's `variant_caller_completed` attestation suffices or a caller log/manifest is required.
4. Reportable classes (P, LP, VUS) and whether a VUS-only run counts as negative; the limitations/scope wording of the negative report is clinical text.
5. Scope of the contradiction rule (a measurement below a configured threshold blocks both pathways even if LIMS says passed): confirm intended.
6. Report-read auditing: **implemented** (see section below). Open: patient-portal report reads are still unaudited (pending the patient-access ruling); `final_report_read` marks an own-org report without a stored final record as `denied`; row volume (one narrow row per read, `audit_log` is append-only and retention-exempt; partitioning would be a migration).
7. Is gnomAD-mt alone sufficient population evidence? MITOMAP (Cloudflare-blocked) and HelixMTdb (404) remain blockers needing external data access; mtDNA pathogenic classification stays VUS without further evidence.
8. CPU opt-in for Enformer/Borzoi is research/testing only (never GPU validation, never clinical eligibility); GPU validation and hospital testing remain required before any clinical use.

## Migrations

None added.

## Report-read auditing

Owner decision (binding): report reads are audited, both the successful ones and the denied cross-tenant attempts. This resolves open question 5 above ("report reads are not audited"; left as written in that list to keep this edit confined to this section) and the observation in `docs/BACKEND_FINAL_ACCEPTANCE.md` 5.3 / 6.1.

**What is audited (`clinical/data_access.py`)**

| Route (`/review/...`) | DAO method | action | own-org report | foreign / absent id |
|---|---|---|---|---|
| `GET /reports/{id}` | `read_report_status` | `report_status_read` | `success` | `denied` |
| `GET /reports/{id}/revision` | `read_report_revision` | `report_revision_read` | `success` | `denied` |
| `GET /reports/{id}/signoff-state` | `read_signoff_state` | `signoff_state_read` | `success` | `denied` |
| `GET /reports/{id}/disagreements` | `list_open_disagreements` | `disagreements_listed` | `success` | `denied` |
| `GET /reports/{id}/review-history` | `get_report_review_history` | `review_history_read` | `success` | `denied` |
| `GET /reports/{id}/final-report-record` | `get_final_report_record` | `final_report_read` | `success` (record returned) | `denied` (nothing returned) |
| `GET /reports/{id}/final-report/{kind}` | `get_final_report_artifact` | `final_report_downloaded` (already audited) | `success` | now `denied` (was `error` with id `<error>`) |
| `GET /reports/{id}/retracted-final-report/{kind}` | `get_retracted_final_report_for_audit` | `retracted_final_report_audit_read` (already audited) | `success` | now `denied` |

**Mechanism (reused, one small extension).** Methods that answer `None` use the WS5 `denied_when_none=True` option of `@auditable` (commit 6ea6176). The methods that raise `NotFoundError` for a foreign or unknown id use a new, additive `denied_on=(NotFoundError,)` option: it writes the same `denied` row (caller's org, caller-supplied id, no details) and re-raises unchanged, so the HTTP layer is untouched. It requires `resource_id_param`. `get_report` (`report_read`) stays unaudited on purpose: it is the internal helper that sign-off, approval and the revision-status adapter call many times per act; the audited HTTP-facing readers wrap it, so every external read is recorded exactly once and internal workflow calls do not multiply rows. No migration: `audit_log.outcome` is free text and the table, its indexes, triggers, grants and RLS are untouched (`INSERT`-only for the application role).

**What a row carries.** actor (`user_id`, `actor_role`), `org_id` (always the caller's), action, resource type `report`, `resource_id` (the id the caller supplied; for a success it is the own-org report id), outcome, timestamp, and empty details. Never report JSON, patient identifiers, variants, VCF text, hashes or any field of the foreign row (the DAO never reads it). A refusal by role is the existing `denied` row with the placeholder id `<denied>` (the id is not recorded, so a role-refused probe does not even store what was asked). A malformed id is rejected as 404 before any DAO call and writes no row (nothing the caller typed is stored). No session (401) binds no tenant, so no row is written, as for the staff lookups.

**HTTP behaviour is unchanged.** Foreign id, invented id: the same 404 with byte-identical bodies; wrong role: the unchanged 403; unauthenticated or patient session on the staff routes: the unchanged 401.

**Failure semantics.** The success row is written inside the read's own transaction (the decorator's atomic default). If the audit insert fails, the read fails and nothing is returned: no report information is served unrecorded (fail closed, same as every other audited act). Tested.

**Patient portal.** `GET /portal/me/reports[/{id}]` (own released reports) is a different principal and is unchanged: its existing `portal_withdrawn_report_read` rows stay, successful patient reads are still not audited. Auditing them is part of the open patient-access ruling that those methods already cite (see `get_my_patient_record`); not changed here, needs an owner decision.

**Volume and performance.** Every poll writes one narrow row (no details, one INSERT, same transaction as the read). Batch status polling by the human tools (sign-off, revision refresh, LIMS export) therefore grows `audit_log` by one row per poll per report; at e.g. 100 reports polled every 10 s that is ~860,000 rows/day, ~300 bytes each including the four existing indexes' share, a few hundred MB/day. Rows are not de-duplicated or sampled (a compliance trail must not drop reads). Mitigations in place or available without a migration: the existing indexes `audit_org_timestamp (org_id, timestamp, log_id)` and `audit_action_timestamp` serve `read_audit` and per-action queries; pollers should poll on change (state transitions), not on a timer; if volume proves a problem the operator can range-partition `audit_log` by `timestamp` (a migration, not done here). Retention: `audit_log` is exempt from the retention purge (`clinical/retention.py`, D7) and append-only by grant (`REVOKE UPDATE, DELETE`), so there is no redaction or deletion route: this is why only the id and the actor may be written. Writes pass through `audit_details_for_write` (patient-identity keys dropped, bounded size); read rows write no details at all.

**Tests.** `clinical/tests/test_report_read_auditing.py` (success rows per role and route, repeated reads, every report state, denied cross-tenant with identical 404 bodies and no foreign data, role refusal, 401, patient session, malformed id, no content in any row, audit-write failure fails the read, portal unchanged). Updated to the new behaviour: `geper/api/tests/test_e2e_fastq_to_report.py` (the E2E agent's tenant test asserted that a cross-tenant report probe leaves no audit row; it now asserts `denied` rows under the caller's org), `clinical/tests/test_w176_signoff_state.py` and `test_w174_human_tool_read_api.py` (they asserted "a read writes no audit row"; they now assert exactly the read's own row and no other write).
