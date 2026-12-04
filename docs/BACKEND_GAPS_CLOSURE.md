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

## Results (this sandbox: CPU only, no torch, no GPU, Docker image absent)

| Suite | Result |
|---|---|
| clinical/tests (PostgreSQL 16, throwaway) | Full run: 6,642 passed, 2 skipped, 30 failed, 56 errors (all in 15 files; see artefacts below). Re-run of those files in isolation: 606 passed, 20 failed; after removing the agent worktrees: 404 passed, 4 failed (slim image, real, since fixed): `test_stab_slim_image_renderer.py` 14 passed. No full clean single run was repeated after the fixes (~50 min). |
| geper/api/tests + bridge/tests | 1,204 passed, 6 skipped, 1 failed + 27 errors, all in `test_c3_grch37_full_engine_platform_identity.py`: they run the real engine, which needs torch (not installed here); environment limit, not a code regression |
| kim_pipeline integrity tests | 17 passed |
| geper light tests (mtDNA, negative result, model capability, ACMG) | 165 passed, 7 skipped, 2 failed (`test_model_capability` plugin-integration tests need `huggingface_hub`, absent on this host) |
| ruff (whole repo, 0.17.6; CI pins 0.16.1) | clean |
| mypy (`mypy.ini`) | clean |

Artefacts seen and resolved, stated for honesty: (a) the first full clinical run overlapped with another session using the same test database (fixtures drop the schema) -> 56 errors, all pass in isolation; (b) agent worktrees under `.claude/worktrees/` made source-scanning guard tests count duplicate files -> 16 failures, all pass once the worktrees were removed; (c) 4 real failures (slim image) fixed.

## Not verified here (must run in the full container / CI)

* The CI `geper` job (full model stack, 18 pinned `--deselect`s) was not run.
* `geper/tests/test_negative_result_orchestrator.py` (4 tests, `GeperPipeline.run()` wiring) skipped on this host.
* Real GPU inference: none (no GPU). Evo2 has no CPU path. Enformer/Borzoi/SpliceFormer/SpliceBERT ran on CPU in the WS2 agent's environment only (see requirements doc).
* `test_wrk07_recovery.py` / `test_s4_worker_and_retry.py` not re-run for the E2E agent's checks (they ran in the full clinical run).

## Decisions needed from clinical / product owners

1. Is gnomAD-mt alone an acceptable "reliable mitochondrial database"? MITOMAP (Cloudflare-blocked) and HelixMTdb (404) could not be integrated; pathogenic mtDNA variants stay VUS (no segregation/functional/phenotype evidence path).
2. Reportable classes for negative reports; QC thresholds are still placeholders; Kim never computes `bases_at_20x`, so Kim-produced runs can only reach `analysis_incomplete`, never a clean negative.
3. ~~Route zero-variant orders to the negative-result report instead of the `vcf_no_variants` exception?~~ **Decided and implemented** (owner decision): yes, when QC and completion are established; see `docs/NEGATIVE_RESULT_REPORTS.md`.
4. Should a platform gate on submitted run-level QC values when LIMS QC says passed (currently carried as a WARNING for the reviewer)?
5. Report reads (`report_read`, `report_status_read`) are not audited, so a cross-tenant probe of a report id leaves no `denied` row. Auditing them is a policy/volume decision.
6. CPU-opt-in change for Enformer/Borzoi (`GEPER_ALLOW_CPU_LARGE_MODELS=1`) alters previous behaviour (tried CPU whenever installed).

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
