# GEPER QA — Test Case Document

All test scenarios of this QA cycle, consolidated from the twelve area documents (each area document holds the detail, evidence and findings). IDs are stable: `API` `SEC` `PAT/ISO/ONB/REL` `PIPE` `QC` `INT` `REP` `REV` `DB` `PERF` `AUD` `REC`.

**Result key:** PASS · FAIL (defect, see Bug Report) · FINDING (hardening observation) · NOT RUN (blocked by environment — see Execution Report) · N/A.

**Total scenarios documented: 143** (several scenarios expand into many automated cases — e.g. API-01 is 96 parametrised cases, SEC-12 is 24).

**Test types:** *New* = written in this cycle (`qa/`); *Existing* = repository suite re-run; *Both*.

## 01 · API Testing  
*Source: [01_API_TESTING.md](01_API_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| API-01 | Every protected route (96 of 108 operations) called with no session, empty body | 401 or 403, never 200/500 | **PASS** (96/96) |
| API-02 | Correct status codes: login 204, logout 2xx then session dead (401), registration 201, forbidden role 403, unknown id 404/422 | as stated | **PASS** |
| API-03 | Missing fields, wrong types, `extra` fields, empty strings on patient / sample / QC / login bodies | 400/422, never 500, never silent accept | **PASS** (one exception, QA-BUG-001) |
| API-04 | Malformed JSON, non-JSON content-type, 100 000-char fields, NUL byte | 4xx, no 500 | **PASS** (login answers a generic 401 for a non-JSON body instead of 415/422: acceptable, no information leak) |
| API-05 | Pagination bounds (`limit` −1 / 0 / 10⁹ / "abc", negative `offset`) | 200 clamped or 4xx | **PASS** (limit clamped ≤ 1000) |
| API-06 | Unknown / malformed ids on review, lab, order routes (`/review/reports/{uuid}/*`, `/lab/samples/{uuid}/qc`) | 404/403/422, never 500 | **PASS** |
| API-07 | Error body shape: generic `{"detail": ...}`, no stack trace, no SQL text | yes | **PASS** |
| API-08 | Authorisation per route (anonymous / wrong role / wrong tenant) | refused | **PASS** — see 02 and 08 |

*8 scenarios*

## 02 · Authentication & Security  
*Source: [02_AUTHENTICATION_AND_SECURITY.md](02_AUTHENTICATION_AND_SECURITY.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| SEC-01 | Login + logout; session invalid after logout | 204, then `/auth/me` = 401 | **PASS** |
| SEC-02 | Wrong password vs unknown user | **identical** 401 body (no user enumeration) | **PASS** (byte-identical) |
| SEC-03 | Missing / wrong TOTP second factor | 401 | **PASS** |
| SEC-04 | 12 consecutive wrong passwords, then the right one | account locked / throttled (right password refused) | **PASS** |
| SEC-05 | Expired session (expiry moved into the past in DB) | 401 | **PASS** |
| SEC-06 | Forged / empty / oversized / SQL-ish session cookie | 401 | **PASS** (6 variants) |
| SEC-07 | Malformed login bodies (type confusion, 100k email, bad org id) | 400/401/422, no 500 | **PASS** |
| SEC-08 | Anonymous access to all 96 protected routes | 401/403 | **PASS** |
| SEC-09 | Role gating: patient registration by each of 7 roles | only Orderer → 201; the other 6 → 403 | **PASS** |
| SEC-10 | Cross-hospital: user of hospital A logs in naming hospital B | 401 | **PASS** |
| SEC-11 | Hospital-to-hospital isolation (see 03 §ISO) | no leakage | **PASS** |
| SEC-12 | SQL injection / XSS / traversal strings (`' OR '1'='1`, `'; DROP TABLE patients;--`, `pg_sleep`, `<script>`, `../../etc/passwd`, 1 500-char) in body, query and path | stored verbatim or rejected, tables intact, no 500, no delay | **PASS** (8 payloads × 3 vectors) |
| SEC-13 | Patient name / DOB / password / TOTP secret in server logs (DEBUG) | absent | **PASS** (server loggers; HTTP-client logger excluded) |
| SEC-14 | Passwords / TOTP secret in audit table | absent | **PASS** |
| SEC-15 | App DB roles cannot UPDATE / DELETE / TRUNCATE `audit_log` | no privilege | **PASS** (5 roles) |
| SEC-16 | Table owner / superuser cannot rewrite `audit_log` | refused | **FINDING** QA-FINDING-003 (no trigger; owner can) |

*16 scenarios*

## 03 · Patient & Hospital Management  
*Source: [03_PATIENT_AND_HOSPITAL_MANAGEMENT.md](03_PATIENT_AND_HOSPITAL_MANAGEMENT.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| PAT-01 | Orderer registers a patient | 201 + `patient_id` | **PASS** |
| PAT-02 | Retrieve one patient / list patients (paged) | 200, only own hospital | **PASS** |
| PAT-03 | Update patient | *no update route exists* (patients are create/read only; `disabled` flag only) | **N/A — recorded** |
| PAT-04 | Bad sex code, bad / impossible date (`1990-02-30`), empty name, NUL byte, 100k name, `org_id` smuggled in body | 400/422 | **PASS** |
| PAT-05 | Date of birth in the future | 422 | **FAIL — QA-BUG-001** |
| PAT-06 | Duplicate record: same name + dob + sex registered twice | 409 / warning | **FAIL — QA-BUG-002** (two rows, both 201; no unique constraint or fuzzy match) |
| ISO-01 | Hospital B reads hospital A's patient by id | 403/404, no data | **PASS** |
| ISO-02 | B reads A's consents / genome map / chromosomes | 403/404 | **PASS** |
| ISO-03 | B records a consent on A's patient | 403/404 | **PASS** |
| ISO-04 | B lists patients | only B's (A's absent) | **PASS** |
| ISO-05 | B places an order naming A's patient + consent | refused | **PASS** |
| ISO-06 | Tenant switching via `org_id` in body / query / `X-Org-Id` header | ignored / refused | **PASS** |
| ISO-07 | Administrator reads clinical data | 403 (administering staff ≠ clinical access) | **PASS** |
| ONB-01 | Organisation onboarding, invitations, activation, suspension, step-up | per design | **PASS** via existing suites `test_onb_http_*`, `test_onb_db_*` (WP1–WP9) |
| REL-01 | Patient ↔ consent ↔ order ↔ sample relationships | FK-enforced, same-org | **PASS** via existing `test_clinical_domain`, `test_consent_*`, migration `0007_order_test_same_org` tests; FK/CHECK/NOT NULL violations reproduced in DB-01 |

*15 scenarios*

## 04 · Genomic Pipeline Testing  
*Source: [04_GENOMIC_PIPELINE_TESTING.md](04_GENOMIC_PIPELINE_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| PIPE-01 | Valid FASTQ and FASTQ.gz (single) | accepted, stats | **PASS** |
| PIPE-02 | Valid paired-end | accepted | **PASS** |
| PIPE-03 | Invalid / corrupt single FASTQ: empty, no `@`, seq/qual length mismatch, bad `+` line, truncated record, non-ACGT bases, out-of-range quality, binary garbage, header only, blank lines | `FastqValidationError` (clean) | **PASS** (10/10) |
| PIPE-04 | Truncated (half) gzip | clean error | **PASS** |
| PIPE-05 | Missing file | clean error | **PASS** |
| PIPE-06 | Paired: different read counts / mismatched read names / same file twice / both mates R1 / mates swapped | rejected | **PASS** (5/5) |
| PIPE-07 | Late corruption (record 550 000 of 600 000, beyond the 500 000 full-check limit) | detected | **PASS** (structure still checked in count-only mode) |
| PIPE-08 | VCF: valid SNV; empty body; header-less file; missing file; truncated gzip | parsed / clean error | **PASS** |
| PIPE-09 | VCF malformed rows (non-numeric POS, too few columns, trailing comma ALT, negative POS, empty REF, no tabs, extra columns) | error or skipped, never a crash or bogus record | **PASS** (7/7) |
| PIPE-10 | VCF symbolic (`<DEL>`) and `*` alleles | counted as *not analysed* (not silently dropped) | **PASS** (`unanalysed_summary().total == 2`) |
| PIPE-11 | Alignment (minimap2/bwa) and variant calling (freebayes) end-to-end | BAM + VCF | **NOT RUN** — freebayes absent; `kim_pipeline/tests/test_freebayes_real.py`, `bridge/tests/test_e2e_real_components.py` skip with reason |
| PIPE-12 | Annotation, AI models, evidence collection (ClinVar, gnomAD, ClinGen, UniProt…) with real weights / live services | evidence attached | **NOT RUN** live; replayed-fixture tests pass (see 06) |
| PIPE-13 | Pipeline failure and recovery | no misleading report | see 12 |
| PIPE-14 | Results linked to the correct patient | sample identity bound | existing tests `test_stab_rpt02_platform_sample_id`, `test_rpt02_platform_sample_id_on_the_final_report`; sign-off refuses a run with no sample identity (`sample_identity_missing`) |
| PIPE-15 | Full real-engine GRCh37/38 drive (C3, protected) | completes and signs off | **FAIL (carried)** QA-BUG-005 |

*15 scenarios*

## 05 · QC Testing  
*Source: [05_QC_TESTING.md](05_QC_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| QC-01 | All three metrics found and ≥ threshold, LIMS passed | `resolved` | **PASS** |
| QC-02 | Mean coverage 5× (< 30) | `blocked` | **PASS** |
| QC-03 | `bases_at_20x` = 50 % (< 90) | `blocked` | **PASS** |
| QC-04 | LIMS says *passed* but measurement fails | `blocked` + reason `lims_passed_contradicted_by_measurement` (measurement wins) | **PASS** |
| QC-05 | Measurements good but LIMS *not* passed | not `resolved` | **PASS** |
| QC-06 | Missing QC: `None`, `{}`, metric `None`, all `not_run`, one `not_run` | `unresolved` or `blocked`, never `resolved` | **PASS** (5/5) |
| QC-07 | Garbage values: NaN, ±inf, −1, `"high"`, `None`, `True` | never `resolved` | **PASS** (6/6) |
| QC-08 | No thresholds configured (even with perfect numbers) | `unresolved` (never invent a threshold) | **PASS** |
| QC-09 | `bases_at_20x` producer | Kim never computes it (`not_run`) → a Kim-only run can never reach a clean negative until a producer exists or the owner decides | **Confirmed (by design, documented)** — flag for product owner |
| QC-10 | Failed QC cannot proceed to a report | `qc_failed` outranks everything; `qc_failed` / `analysis_incomplete` documents are written as audit trail but are not recordable (`run_complete=false`) | **PASS** (`test_qc_fail_never_negative`; existing orchestrator tests) |
| QC-11 | Failed-QC sample at the HTTP layer | QC verdict `passed`/`failed` only (`pending`/`maybe` → 4xx); only Lab technician may record | **PASS** |

*11 scenarios*

## 06 · Variant & Clinical Interpretation Testing  
*Source: [06_VARIANT_AND_CLINICAL_INTERPRETATION.md](06_VARIANT_AND_CLINICAL_INTERPRETATION.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| INT-01 | PVS1 + PS1 | Pathogenic | **PASS** |
| INT-02 | PVS1 + PM2 | Likely Pathogenic (or Pathogenic) | **PASS** |
| INT-03 | BA1 stand-alone | Benign | **PASS** |
| INT-04 | BA1 together with a strong pathogenic criterion | Uncertain Significance + review (contradiction, never auto-Benign) | **PASS** |
| INT-05 | PS1 vs BS1 (conflict) | Uncertain Significance (no over-call) | **PASS** |
| INT-06 | No criteria triggered | Uncertain Significance | **PASS** |
| INT-07 | Criterion `not_evaluated` (no data) | does not count towards a class | **PASS** |
| INT-08 | Single supporting-strength pathogenic (PP3) | Uncertain Significance | **PASS** |
| INT-09 | **VUS-only result is never labelled negative:** `reportable_variant_count` counts VUS as reportable, and `classify_outcome` *raises* if asked for a negative with reportable variants | yes | **PASS** |
| INT-10 | Benign / Likely Benign only | `no_reportable_variants` (not a clean negative; variants remain in the JSON) | **PASS** |
| INT-11 | Variant with *no usable class* | counted as reportable (fail-safe) | **PASS** |
| INT-12 | Unrecognised class string (`"garbage"`) | counted as **not** reportable | **OBSERVATION** QA-OBS-009: only `None` is fail-safe; an unexpected string is silently non-reportable. Low risk (class comes from a closed vocabulary) but a defensive `else → reportable` would be safer |
| INT-13 | Missing ClinVar / gnomAD evidence | "not evaluated"/failed lookup is *not* treated as "absent" | **PASS** via existing `test_gnomad_lookup_failure_not_absent`, `test_clinvar_failed_lookup_wording`, `test_clinvar_c2_remediation` |
| INT-14 | ACMG/AMP output completeness and point system | recorded `net_points`, trace, per-criterion rationale | **PASS** via `test_acmg_net_points` and `ACMG_CRITERIA_COVERAGE.md` |
| INT-15 | Real-model scores (AlphaMissense, ESM2, MMSplice …) | stable | **NOT RUN** with weights; recorded-fixture and `real_model`-marked tests are deselected by default |

*15 scenarios*

## 07 · Report Testing  
*Source: [07_REPORT_TESTING.md](07_REPORT_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| REP-01 | Report generation (JSON / markdown / PDF renderer) | produced from the results document | **PASS** via existing `test_report_generated_vs_pdf_rendered`, `test_report_consistency`, `test_report_prints_recorded_values_only`, `test_stab_rpt01_final_report` |
| REP-02 | Patient and sample information correct and bound to the right patient | sample id on the final report; patient metadata hashed into content | **PASS** via `test_rpt02_platform_sample_id_on_the_final_report`, `test_stab_rpt02_platform_sample_id`, `patient_binding` tests |
| REP-03 | Variant details and evidence present | per-variant ACMG trace, evidence, references | **PASS** via `test_report_references`, `test_protein_stage_evidence_and_report` |
| REP-04 | **Negative result** report | states validated scope, QC table, reference build, version and an explicit *not-a-clearance* statement; `run_complete = true` only for the two established outcomes | **PASS** |
| REP-05 | **Incomplete analysis** (failed QC, missing QC, caller not attested, no thresholds configured, degraded run, unanalysed VCF records) | never a recordable negative (`run_complete = false`) | **PASS** (6/6) |
| REP-06 | Report download | permitted roles only; kind-specific (`full`/`short`/results); retracted reports served only through the retraction route | **PASS** — anonymous 401/403 on every `final-report/{kind}` route; wrong-role gates via existing `test_stab_rpt01_rpt04_routes` |
| REP-07 | Content integrity hash | deterministic; changes on any clinical-content change (classification, candidate classification, variant coordinate); ignores workflow-only fields (`review_status`, timestamps) | **PASS** |
| REP-08 | Wrong / missing / unknown-version hash | never verifies (fail closed) | **PASS** (5 bad values + version 99) |
| REP-09 | Report versioning | revisions chained, one chain head per report (migration `0012_report_chain_uniqueness`); presented-artefact digests verified at release | **PASS** via `test_dbp11_migration_0012_report_chain_uniqueness`, `test_stab_rpt07_release_verifies_integrity`, `report_revision_shape` |
| REP-10 | Report text must not overstate | "no variants detected" only with established QC + attested caller | **PASS** |

*10 scenarios*

## 08 · Clinical Review Testing  
*Source: [08_CLINICAL_REVIEW_TESTING.md](08_CLINICAL_REVIEW_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| REV-01 | Report approval | Approver only; records approver, document hash, time | **PASS** (existing) |
| REV-02 | Rejection / return | Approver; requires reason **and** required corrections (`ReturnRequest`) | **PASS** (existing) + body validation |
| REV-03 | Correction request → resubmission | return puts report back to preparer; revision chain preserved | **PASS** (existing `test_phase_6_review_methods`) |
| REV-04 | **Reviewer permissions** — 6 non-approver roles (Orderer, Lab technician, Interpreter, Administrator, Auditor, Legal & Privacy) × `approval`, `return`, `release`, `final-report`, `concurrence` | never 200 (403/404/422) | **PASS** (30/30) |
| REV-05 | Unauthorised users cannot approve | anonymous → 401/403; wrong tenant → refused | **PASS** |
| REV-06 | Separation of duties: preparer (or any claim author) cannot approve own report; Administrator cannot grant themselves `Approver`; granting Approver needs basis + fresh MFA code | enforced | **PASS** via existing suites and the role matrix; **no database-level backstop for "preparer ≠ approver"** (documented in `TENANT_PLANE_KNOWN_LIMITATIONS.md`) |
| REV-07 | **Approved report cannot be silently modified** | content hash mismatch detected; content-immutability trigger; retraction is a new, audited, reviewable act | **PASS** — `test_content_immutability_trigger`, REP-07/08 |
| REV-08 | Concurrent approvals of one report | exactly one wins | **PASS** (existing `test_w175_concurrent_approval`) |
| REV-09 | Unknown report ids | 404/403/422, never 500 (as Approver) | **PASS** |
| REV-10 | Sign-off of a run with no sample identity or incomplete result | refused (`SignoffError`) | **PASS** (`structural_completeness_problems`) |
| REV-11 | Retraction: propagation to portal, legal hold, two-person release of a hold | per design | **PASS** via existing suites; the `Legal and Privacy` two-person path is "not exercised over HTTP" per the project's own limitations |

*11 scenarios*

## 09 · Database Testing  
*Source: [09_DATABASE_TESTING.md](09_DATABASE_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| DB-01 | Create / update / delete through the application | rows written; actors and orgs recorded | **PASS** |
| DB-02 | Constraints: FK (unknown org), CHECK (sex `Q`), NOT NULL (name) | SQLSTATE 23503 / 23514 / 23502 | **PASS** (3/3) |
| DB-03 | Duplicate user e-mail inside one org (case-insensitive) | refused | **PASS** |
| DB-04 | Same e-mail in two orgs | allowed (tenants independent) | **PASS** |
| DB-05 | Transaction rollback: two inserts, second violates CHECK | neither persisted | **PASS** |
| DB-06 | Application roles cannot UPDATE/DELETE/TRUNCATE `audit_log` | no privilege (5 roles) | **PASS** |
| DB-07 | Owner cannot rewrite audit rows | refused | **FINDING** QA-FINDING-003 |
| DB-08 | Duplicate patient rows | prevented | **FAIL** QA-BUG-002 (no constraint) |
| DB-09 | **Backup and recovery:** `pg_dump -Fc` → `pg_restore` into a fresh database; row counts and md5 content digests of `organisations`, `users`, `patients`, `audit_log`, `role_assignments` | identical | **PASS** (9 / 13 / 25 / 29 / 10 rows, digests equal) |
| DB-10 | Migrations 0001–0025 apply on an empty database; upgrade with data; rollback; checkpointed preflight; role-bound mode | clean | **PASS** via existing `test_bootstrap_empty_database`, `test_dbp11/32_*`, `test_onb41_onb51_upgrade_rollback_with_data`, `test_callset_migration`, `test_w147_migration_0003_retraction`, and the full clinical run (see execution report) |
| DB-11 | Tenant isolation in the database (RLS-style bound roles) | cross-tenant census = 0 | **PASS** via `test_b11_dao_cross_tenant_census`, `test_stab_data11_isolation_review` |

*11 scenarios*

## 10 · Performance Testing  
*Source: [10_PERFORMANCE_TESTING.md](10_PERFORMANCE_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| PERF-01 | Single user, `GET /clinic/patients?limit=50` on a 200-patient org, n = 100 | — | p50 **18 ms**, p95 **27 ms**, max 48 ms |
| PERF-02 | Single user, `POST /clinic/patients`, n = 50 | — | p50 **15 ms**, p95 **20 ms** |
| PERF-03 | **20 concurrent users × 15 requests** (300 GETs) | — | **0 errors**, 76–79 req/s, p50 **≈ 250 ms**, p95 **≈ 360 ms**, p99 ≈ 420 ms (latency rises ~13× vs. single user: the service is CPU/DB-bound at this size) |
| PERF-04 | **10 concurrent logins** (bcrypt + TOTP) | — | all 204; p50 **≈ 1.6 s**, max 1.7 s (QA-OBS-006: login is CPU-heavy by design; a morning log-on rush will queue) |
| PERF-05 | Kim FASTQ validate, paired, 100 000 pairs × 150 bp (gz 12 MB) | — | 2.1 s, peak RSS 19 MB |
| PERF-06 | Kim FASTQ validate, paired, **1 000 000 pairs × 150 bp** (gz 119 MB) | — | 13.9 s, peak RSS **19 MB** (streams; count-only after 500 k records, structure still checked) |
| PERF-07 | VCF parse, 100 000 records | — | 0.4 s, 81 MB |
| PERF-08 | VCF parse, **1 000 000 records** (25 MB) | — | 4.1 s (≈ 244 k rec/s), peak RSS **540 MB** (QA-OBS-007) |
| PERF-09 | RAM / GPU of the AI models (HyenaDNA, ESM2, AlphaMissense, Evo 2, …) | — | **NOT MEASURED** — no weights, no GPU, offline. Evo 2 needs CUDA (`docs/MODEL_HARDWARE_REQUIREMENTS.md`, `EVO2_T4_HARDWARE_FINDINGS.md`) |
| PERF-10 | Large FASTQ through real alignment + calling; long-running jobs; behaviour under high server load with workers | — | **NOT RUN** (aligner/caller chain incomplete; no load-generator against a deployed stack) |

*10 scenarios*

## 11 · Audit & Logging Testing  
*Source: [11_AUDIT_AND_LOGGING_TESTING.md](11_AUDIT_AND_LOGGING_TESTING.md)*

| ID | Scenario | Expected | Result |
|---|---|---|---|
| AUD-01 | Every **report read** recorded | audit row per read (portal and staff) | **PASS** via existing `test_fc_d5_portal_read_audit`; **not re-proved by a new black-box probe** because no public route creates a report |
| AUD-02 | **Failed login** audited | `login_failed` / `denied` with reason (unknown user, wrong password, lock-out, …) | **PASS** |
| AUD-03 | Successful login audited with source IP | `login_succeeded` / `success` + IP | **PASS** |
| AUD-04 | **Unauthorised access** audited | forbidden `GET /admin/staff` by an Orderer → `staff_directory_with_invitations_list` / `denied` | **PASS** |
| AUD-05 | Organisation and user identifiers on every row | `org_id`, `user_id`, `actor_role` present and correct | **PASS** |
| AUD-06 | Business actions audited (`patient_created`, `user_created`, `organisation_created`) | yes | **PASS** |
| AUD-07 | **Genetic / patient content not exposed in logs**: unique patient name, DOB, wrong password, TOTP secret absent from every server logger at DEBUG; passwords and secrets absent from audit rows | absent | **PASS** |
| AUD-08 | Audit rows immutable | app roles: yes; owner: no | **PASS / FINDING** QA-FINDING-003 |
| AUD-09 | Query-string logging of identifiers by the access log | guard exists (`parameter_logging_guard`, ONB-41) | **PASS** via existing suite; not re-tested against a real Uvicorn access log |

*9 scenarios*

## 12 · Recovery & Reliability Testing  
*Source: [12_RECOVERY_AND_RELIABILITY_TESTING.md](12_RECOVERY_AND_RELIABILITY_TESTING.md)*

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

*12 scenarios*

