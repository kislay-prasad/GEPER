# What ONLY external parties can close: the final list (2026-11-30)

**Prepared 2026-11-30 by GEPER Engineering (WP15, closure day 2) at the founder's instruction: "prepare the final list of external-only requirements".** Evidence base: `GEPER_BACKEND_MASTER_REGISTER.md` (240 rows at this date), `docs/review/APPROVAL_TRACKER.md` (152 rows), `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` (addendum of 2026-11-30), `GEPER_DECISION_RECONCILIATION.md` sections 19 to 21. **This document approves nothing, assesses nothing and decides nothing for any party named in it. No party named here has approved, assessed or decided any item: every item below is OPEN on the external side.** Engineering evidence cited in the register (scratch PostgreSQL 15/16/17, Docker on one host, emulators, ONE GitHub Actions run) is not a substitute for any item below.

## How to read it

* **Class** uses the register's vocabulary: **BLOCKED BY EXTERNAL APPROVAL** (a person or body outside engineering must decide, review, approve or sign) and **BLOCKED BY INFRASTRUCTURE** (a real system or service outside engineering's reach must exist and be exercised). A few founder items are neither: they are **FOUNDER ACTION** (the founder alone can do or decide them; engineering never pushes, signs or authorises).
* Each item names **who**, **what exactly they must do**, **what engineering has prepared** (repository paths), **what evidence closes it**, the **register and tracker ids**, and **what stays blocked until then**.
* Engineering has run none of the items on any hospital or production system. Where a row of the register is FIXED AND VERIFIED, that means scratch or emulator evidence only, as the register says.
* Parties: **DBA** hospital DBA; **Assessor** independent security assessor (a person outside engineering who did not write the migrations); **Clinical** laboratory director, clinical genomics lead, the clinical-expert role; **Legal/Privacy** hospital counsel and privacy officer; **Infra** hospital infrastructure and IT; **Publishers** the authors and hosts of model weights; **Founder** the repository owner; **Reviewer2** a second person on a second network.

## Summary

| # | Item | Party | Class | Register | Tracker |
|---|---|---|---|---|---|
| X-01 | Review and execution approval of migrations 0014 to 0024 | DBA (and the hospital) | BLOCKED BY EXTERNAL APPROVAL | ONB-61, DATA-11 | DB-01, DB-05, DB-20 and the DB rows |
| X-02 | Independent security assessment of 0022, 0023, 0024 and the platform plane | Assessor (commissioned by the Founder) | BLOCKED BY EXTERNAL APPROVAL | ONB-60, DATA-11 | S-01 to S-05, S-08, F-07, F-19 |
| X-03 | Clinical acceptance and validation | Clinical (with Quality) | BLOCKED BY EXTERNAL APPROVAL | VF-17, RPT-02, VF-13b, PIPE-18, CL-19 | C-01 to C-19, Q-01 to Q-04, F-14 |
| X-04 | Legal/Privacy decisions | Legal/Privacy | BLOCKED BY EXTERNAL APPROVAL | VF-15, VF-18, RPT-01, ONB-75 | L-01 to L-12, F-15, F-16 |
| X-05 | A real S3 bucket with Object Lock, KMS and replication | Infra | BLOCKED BY INFRASTRUCTURE | VF-10b | I-01, I-05, I-14, DB-15, F-23 |
| X-06 | Hospital reverse proxy, SSO, staging, managed PostgreSQL, PgBouncer, native host, capacity | Infra (with the DBA) | BLOCKED BY INFRASTRUCTURE | AUTH-11, ONB-59 (part) | I-04, I-08, I-09, I-11, I-12, I-13, DB-09, F-22 |
| X-07 | A notification delivery channel (retraction notices, password reset, invitation delivery) | Infra / hospital | BLOCKED BY INFRASTRUCTURE | RPT-13, RPT-13b, AUTH-14b, ONB-56 | I-15, F-01, F-05, C-17 |
| X-08 | Model publisher authenticity and a second person on a second network | Publishers; Reviewer2 | BLOCKED BY EXTERNAL APPROVAL | VF-09, PIPE-12, OPS-N04 | V-01 to V-04, L-10 |
| X-09 | Real-person verification of the custodians and of the bootstrap-recovery attesters | Hospital and GEPER Security | BLOCKED BY EXTERNAL APPROVAL | D-09b, ONB-50, ONB-42 | DB-16, F-26, F-08, I-16 |
| X-10 | Founder items (decisions, a reviewer line, authorisations) | Founder | FOUNDER ACTION | VF-06, VF-24, VF-26, ONB-41, ONB-57, ONB-64, ONB-72, ONB-74, OPS-N07, TST-N05, TST-N11, ONB-77, ONB-79, ONB-84, ONB-85 | S-07, F-17, F-18, F-37, F-38, F-39, F-40 |
| X-11 | Verification that needs a hospital-like platform or the real processing image | Infra (with Engineering) | BLOCKED BY INFRASTRUCTURE | ONB-57, ONB-59 | I-17, F-40 |
| X-12 | The registry/regulatory positions and the local-LIMS export design | Legal/Privacy; Founder | BLOCKED BY EXTERNAL APPROVAL | VF-21, VF-15 | L-09, F-21 |

## X-01. Hospital DBA review and execution approval of migrations 0014 to 0024 (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** the hospital DBA and the hospital's operations owner; the technical reviewer of migrations 0012 and 0013 must be someone who did not write them.
* **What exactly:** (1) give approval for any preflight or migration against a database holding patient data; (2) review migrations 0014 to 0024 and run them stage by stage by the runbook, 0024 included, on a rehearsal at the hospital's real table sizes first; (3) run `python -m clinical.migrate --preflight` and decide any repair of existing invalid rows; (4) confirm that no shared environment ever applied the earlier `bytea` form of 0019; (5) sign the 0012/0013 review checklist; (6) ratify the rehearsal acceptance criteria and set the maintenance window; (7) confirm the rollout order the engineering notes state (migrate first, then the new application) on the hospital's own server and PostgreSQL version; (8) take the decision on 0024's DESTRUCTIVE rollback for the four new tables.
* **What engineering has prepared:** `docs/review/HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`; the staged package `docs/review/B4_STAGED_MIGRATION_PACKAGE.md` (0014..0024, 11 stages, per-stage control `--up-to`/`--only`, generator `scripts/build_staged_migration_package.py`); `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` (sections 4, 7, 7e, 7f); `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` (section 10: compatibility and rollout order, PostgreSQL 15/16/17, restore matrix); `docs/review/MIGRATION_0012_0013_REVIEW_PACKAGE.md` and `MIGRATION_0012_0013_REVIEW_CHECKLIST.md`; `scripts/migration_rehearsal/`; `scripts/managed_pg_compat/` (provider compatibility).
* **Evidence that closes it:** the signed checklist and review checklist; the DBA's rehearsal record at real table sizes; the executed stage log of each migration on the hospital database with `python -m clinical.migrate --verify` reading OK; the DBA's written approval of 0014..0024, 0024 as a separate item.
* **Ids:** register ONB-61 (0024), DATA-11; tracker DB-01, DB-02, DB-03, DB-04, DB-05, DB-06, DB-07, DB-08 (the DBA's own confirmation on PostgreSQL 15/17), DB-10, DB-11, DB-13, DB-18, DB-20.
* **Blocked until then:** every deployment to a hospital system (HD), the use of the new tenant isolation and onboarding backend with real data, and the independent assessor's execution items that need an approved database (S-02).

## X-02. Independent security assessment of 0022, 0023, 0024 and the platform plane (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** an independent security assessor, commissioned by the Founder (F-19), who did not write the migrations and re-derives rather than trusts.
* **What exactly:** assess the bound-tenancy architecture (migrations 0022 and 0023 and the application cutover) and, separately, **0024 and the platform plane** (the sixth role `clinical_platform`, the 38 definer functions of which several write across tenants by design, the narrowing of `clinical_web`/`clinical_worker` on `organisations`, operator sessions as a second session kind, the invitation lifecycle, the operator credential-table residual, the step-up and break-glass recovery additions); answer the questions added for the assessor (the package's section 17.10, and 17.11 for the final-freeze changes); confirm or reject the accepted residuals R-1 to R-12 and ONB-41; run the items engineering could not (Compose stack with real secrets, load test on production-sized tables, TLS and network controls).
* **What engineering has prepared:** `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` (re-measured at the final freeze; section 17 for 0024) with the hash lists, `docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`, `DATA11_APPLICATION_CUTOVER.md`, `DATA11_ISOLATION_REVIEW.md`, `docs/review/ONBOARDING_DESIGN.md`, `docs/onboarding/TENANT_ISOLATION_EVIDENCE.md`, `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md`, `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` and the handoff manifest (the coordinator regenerates both after the 2026-11-30 documents).
* **Evidence that closes it:** the assessor's signed report with findings and their disposition; the founder's acceptance or rejection of each residual (F-07).
* **Ids:** register ONB-60, DATA-11; tracker S-01, S-02, S-03 (Kim deployment gate), S-04, S-05, S-08, F-07, F-19, F-37.
* **Blocked until then:** hospital deployment, clinical use, and any claim that tenant isolation or 0024 is independently assessed.

## X-03. Clinical acceptance and validation (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** Clinical (laboratory director, clinical genomics lead, the clinical-expert role, which is an unfilled hard gate) with the Quality manager.
* **What exactly:** (1) **PIPE-08**: review the GRCh37 dbSNP rule (confidence +6.25, priority up to +0.55; 0 ACMG criterion changes in the measured cells) and decide whether it may be enabled (the flag stays OFF); (2) **Platform Sample ID** and the patient-identifier format (RPT-02; with Legal/Privacy) and the default-output layout (VF-13b); (3) the **unlinked-run policy C-15**: may a sites-only run with no sample identity ever be signed, and as what; (4) **PIPE-18** (AlphaMissense hg19 class vocabulary) and **CL-19** (BRCA1 c.5266dup selects a different transcript and classification per build); (5) **model-update and reference-update revalidation policy**, who approves, and the trigger list; (6) the clinical meaning of a tombstone, the consent-withdrawal and age-policy items, the review vocabularies, the retraction service-level target, the intended-use statement; (7) the validation studies S1 (ACMG concordance against ground truth), S2 (GIAB), S3 (external QA scheme) and reproducibility, with acceptance criteria set by the expert role, and the remaining 25 `EXPERT-JUDGEMENT-REQUIRED` decisions; (8) the decision whether enabling a default-OFF flag is a change needing revalidation.
* **What engineering has prepared:** `docs/review/B6_CLINICAL_DECISION_REGISTER.md`, `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, `docs/review/CLINICAL_VALIDATION_PROTOCOL.md` (a protocol, not a result), `docs/review/PIPE08_GRCH37_DBSNP_PROPOSAL.md`, `docs/review/B1_RPT10_DECISION_PACKAGE.md`, `docs/review/C3_REPLACEMENT_HARNESS.md`, the engineering measurements (PIPE-08 measured with no default-OFF feature enabled; PIPE-18 and CL-19 reported, not changed).
* **Evidence that closes it:** the signed decision blocks of the B6 register and the approval packages; the validation report signed by the named roles; the written revalidation policy.
* **Ids:** register VF-17 (PIPE-08), RPT-02, VF-13b, PIPE-18, CL-19; tracker C-01 to C-19, Q-01 to Q-04, F-04, F-14.
* **Blocked until then:** any report reaching a patient or clinician in production (CU), the enabling of the default-OFF features, independent clinical validation.

## X-04. Legal/Privacy decisions (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** hospital counsel and privacy officer (the `Legal and Privacy` role holders must be designated).
* **What exactly:** (1) **Object Lock mode** (Governance or Compliance) after the four questions of the comparison are answered, with the **retention schedule and numbers** and a position on retention versus erasure; (2) **erasure**: a written position on deletion requests per record class and the acknowledgement that the application as shipped cannot erase a signed report or a signed artefact (VF-18); (3) the **patient-identifier format**, the DOB/initials treatment on reports, the audit-log identifier policy and the local unlinked path that can print name, date of birth and gender (VF-15, with Clinical); (4) the **staging-retention** ceiling for never-released artefacts (the founder sets the value, bounded by counsel, F-15); (5) the **hospital's privacy position on the retention of unaccepted or expired invitee e-mail addresses (D9)**: the design default is 90 days then an operator purge, and no purge job is built; (6) the ruling on existing append-only audit rows that hold names, dates of birth or portal e-mail; (7) the policy on logs; (8) the regulatory and compliance positions (DPDP, NABL, CDSCO, others): no claim of compliance, accreditation or regulatory approval is made anywhere; (9) licence review of the model artefacts and datasets.
* **What engineering has prepared:** `docs/review/B5_LEGAL_PRIVACY_DECISION_REGISTER.md`, `docs/review/RPT01_D07_LOCK_MODE_COMPARISON.md`, `RPT01_D07_STAGING_RETENTION_PROPOSAL.md`, `RPT01_D07_OBJECT_STORAGE_DESIGN.md`, `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, `docs/review/MODEL_LICENCE_REVIEW_FOR_LEGAL.md`, `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` (R10, D9), `docs/CONSENT_DECISION_BRIEF.md`.
* **Evidence that closes it:** the signed decision blocks of the B5 register; the written D9 position (then a purge job if one is wanted); the licence review sign-off.
* **Ids:** register VF-15, VF-18, RPT-01, ONB-75; tracker L-01 to L-12, F-15, F-16, DB-14, DB-17, DB-19.
* **Blocked until then:** no report can be finalised or released until the staging retention is set (F-15); the artefact store cannot be configured for production; erasure requests cannot be answered; the D9 purge cannot be built.

## X-05. A real S3 with Object Lock (BLOCKED BY INFRASTRUCTURE)

* **Who:** Infra, with the founder choosing the object store (only Amazon S3 is implemented) after Legal/Privacy has been heard.
* **What exactly:** create the bucket with versioning and Object Lock enabled before the first sign-off; give the service identity the least-privilege policy (put, get-by-version, head, list-versions, put-object-retention, put-object-legal-hold, and not delete-version); run the contract tool against a disposable bucket in the chosen lock mode; verify that real replication and backup preserve S3 version ids and the behaviour of real KMS and Object Lock; set RPO and RTO and rehearse database-plus-bucket recovery on hospital infrastructure.
* **What engineering has prepared:** `scripts/run_artifact_store_contract.py` (`doctor`, then `contract`), `docs/review/S3_OBJECT_LOCK_VERIFICATION_PLAN.md`, `docs/review/RPT01_D07_OBJECT_STORAGE_DESIGN.md`, `docs/review/DISASTER_RECOVERY_RUNBOOK.md`, `scripts/dr_drill.py`, `scripts/dr_verify_artifacts.py`, `scripts/run_emulated_s3_checks.sh` (emulated: moto, on PostgreSQL 15/16/17 the suites pass, see register ONB-81).
* **Evidence that closes it:** the contract-run output against the real store in the chosen mode; the recorded version-id and KMS behaviour; a performed DR rehearsal with its RTO and RPO.
* **Ids:** register VF-10b; tracker I-01, I-05, I-14, DB-12, DB-15, F-16, F-23.
* **Blocked until then:** production sign-off storage, and any claim about Object Lock behaviour on real infrastructure.

## X-06. Hospital proxy, SSO, staging, managed PostgreSQL, PgBouncer and the native host (BLOCKED BY INFRASTRUCTURE)

* **Who:** hospital Infra and the identity team, with the DBA for the database items.
* **What exactly:** (1) **reverse proxy**: TLS termination, the four security headers on every response (`Cache-Control: no-store`, `X-Content-Type-Options`, `Strict-Transport-Security`, `X-Frame-Options`), `Host` restriction, overwrite of `X-Forwarded-For`, and the trusted-proxy configuration; (2) **SSO**, if the hospital requires it (none is implemented; protocol, role mapping, MFA interplay, break-glass are founder-and-hospital decisions); (3) a **staging environment that mirrors production** (managed PostgreSQL, a real PgBouncer, the hospital proxy) for the rehearsals; (4) the **managed PostgreSQL** provider's restrictions (CREATEROLE/ADMIN OPTION, `CREATE INDEX CONCURRENTLY`, statement timeouts, poolers): run the compatibility check against the provider's disposable database; (5) **PgBouncer** in the hospital's pooling mode; (6) a **native Linux host**: secret-file ownership, Compose behaviour, HTTPS end to end, more than one worker, behaviour under load; (7) **capacity measurement** (engine memory and run time, API under load, throttle per process); (8) egress and network policy.
* **What engineering has prepared:** `docs/review/HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md`, `docs/DEPLOYMENT_SECURITY_HEADERS.md` (the exact set of responses on which the application sets `no-store`), `docs/review/HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md`, `docs/review/HOSPITAL_INFRASTRUCTURE_AND_DEPLOYMENT_CHECKLIST.md`, `docs/review/PGBOUNCER_VERIFICATION.md` (1.22 and 1.26 stand-in runs), `scripts/managed_pg_compat/check_managed_pg.py`, `scripts/managed_pg_preflight.py`, `scripts/pooler_checks/`, `scripts/staging_smoke_checks.py`, the nginx stand-in evidence.
* **Evidence that closes it:** the completed checklists with the hospital's observed outputs; the staging smoke-check output; the capacity measurements; the SSO decision record.
* **Ids:** register AUTH-11, VF-07 (stand-in verified); tracker I-04, I-08, I-09, I-10, I-11, I-12, I-13, DB-09, F-12, F-22.
* **Blocked until then:** the proxy-dependent headers (AUTH-11) on a real deployment, SSO, any statement about behaviour on the hospital's platform or under load.

## X-07. A notification delivery channel (BLOCKED BY INFRASTRUCTURE)

* **Who:** Infra / the hospital, with Clinical for the recipients and the service-level target (C-17).
* **What exactly:** provide an outbound channel (an SMTP relay or e-mail API for staff and consumers, an SMS gateway or portal notification for patients, or a named human process that records `delivered`) and the recipient contact data of record; with it: **RPT-13** retraction notices, the **user-initiated password reset** (AUTH-14b), the **e-mail delivery of invitation and activation tokens** (ONB-56; today the token is handed over out of band by design D2).
* **What engineering has prepared:** the tracked notification obligations and the controlled retraction propagation (implemented and verified: the server refuses every artefact read and release of a retracted report on the next request), the hand-over invitation flow (`docs/onboarding/`), the 24-hour `overdue` operating default.
* **Evidence that closes it:** a working channel exercised end to end with the hospital's recipients; the recorded service-level target and the accountable role.
* **Ids:** register RPT-13, RPT-13b, AUTH-14b, ONB-56; tracker I-15, F-01, F-05, C-17.
* **Blocked until then:** notification DELIVERY (the debt is tracked but no message is sent), self-service password reset, e-mailed invitations.

## X-08. Model publisher authenticity and a second person on a second network (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** the model publishers (authors and hosts of the weights) and a second human reviewer on a different network (Reviewer2).
* **What exactly:** (1) publisher authentication of model weights: none of the 62 manifest artefacts is publisher-authenticated today (22 independently cross-checked, 22 same-origin checksum, 18 trust-on-first-use); the authors do not sign releases; (2) an **independent second person, on a second network**, re-derives the digests by the protocol (the separate agent reviewer's 62-of-62 MATCH ran on the same machine, proxy and egress and does not satisfy the protocol's independence rules); (3) functional-equivalence tests of the Enformer and Borzoi community ports against the originals (GPU and TensorFlow environments), the Evo 2 GPU load, SPiP/R end to end, and the image rebuild with the hashed lock; (4) the licence review (X-04).
* **What engineering has prepared:** `geper/pipeline/models/checkpoint_manifest.json` and `checkpoint_integrity.py`, `docs/MODEL_CHECKPOINT_INTEGRITY.md`, `docs/review/PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md`, `PIPE12_SECOND_REVIEWER_PROTOCOL.md`, `PIPE12_AUTHENTICITY_ASSESSMENT.md`, `scripts/pipe12_rederive_manifest.py`, `scripts/pipe12_lock_survey.py`, `scripts/verify_offline_models.py`.
* **Evidence that closes it:** the second reviewer's signed re-derivation record from a different network; publisher signatures or an accepted GEPER-controlled trust anchor; the GPU/R/TensorFlow run records.
* **Ids:** register VF-09, PIPE-12 and OPS-N04 (both FIXED BUT NOT VERIFIED); tracker V-01, V-02, V-03, V-04, L-10.
* **Blocked until then:** the status FIXED AND VERIFIED for PIPE-12 and OPS-N04; clinical use of any model whose weights are unauthenticated.

## X-09. Real-person verification of custodians and bootstrap-recovery attesters (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** the hospital (names the two TOTP-key custodians, the hospital authoriser) and GEPER Security (names the independent verifier); the signing-key custodian (I-16).
* **What exactly:** designate the two operator custodians and the two MFA-recovery custodians; hold the ceremony and the evidence that the attestations refer to; **name the authorised hospital representative and the independent GEPER Security verifier** for the break-glass `reissue-code` recovery and accept the human procedure; verify that they are really different, authorised people (software cannot enforce or verify identities); propose and approve a THIRD `operator_admin` right after the bootstrap (ONB-42); name the signing operator and key custody for `SIGNOFF_SIGNING_KEY_DIR`.
* **What engineering has prepared:** `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` (section 4.4), `docs/onboarding/HOSPITAL_ONBOARDING_RUNBOOK.md`, `docs/CLINICAL_DEPLOYMENT.md` ("Multi-factor authentication key: two custodians"), the Compose job `clinical-platform-recovery` (verified under Docker: 57 PASS, 0 FAIL), the 2-of-2 key split tooling.
* **Evidence that closes it:** the named custodians and attesters on record, the ceremony records, the accepted human procedure.
* **Ids:** register D-09b, ONB-50 (FIXED AND VERIFIED with this residual), ONB-42; tracker DB-16, F-26, F-08, I-16.
* **Blocked until then:** that the two custodians are two different people; the recovery process is a documented procedure, not a verified control.

## X-10. Founder items (FOUNDER ACTION)

* **Who:** the Founder (repository owner). Engineering never pushes, signs, authorises or confirms for the founder.
* **What exactly:**
  1. **Reviewer line of `.gitleaksignore`** (10 entries; the reviewer line is blank): a named human reviews each entry, including the entry added on 2026-11-30 for the synthetic passphrase literal (register VF-06, ONB-79; tracker S-07).
  2. **Confirm or revert the engineering addition ONB-74** (the resend of a pending invitation that proposes Administrator also needs a fresh second-factor code; tracker F-38). The founder has not commented.
  3. **Decide ONB-41** (move the operator credential check into the database, or accept the residual that the unbound platform process can read operator credential material; tracker F-37).
  4. **VF-26** (the protected test `test_sign_off_content_hash_and_determinism` pins content-hash version 2; the file is protected and byte-identical by founder rule).
  5. **Resolve the 18 deselected protected C3 tests** (ONB-72; tracking `docs/review/C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, status OPEN): a founder-approved change of the protected harness, a retirement decision in favour of the replacement harness, or a Clinical unlinked-run policy (C-15) with a changed gate; also whether id 18, which passes with real torch, stays in the list.
  6. **Authorise ONE further CI run** (tracker F-39) to confirm on GitHub the fixes of the three jobs that failed in the first run (the kim upload sweep ONB-78, the gitleaks literal ONB-79, the clinical-job harness defects ONB-84 and ONB-85), to see the clinical suite pass, and to read the kim job's toolchain-test log (TST-N05); the head commit's message must not contain the text of the skip marker (ONB-83). Until then OPS-N07, TST-N05, TST-N11, VF-06, VF-24, ONB-77 and ONB-79 stay FIXED BUT NOT VERIFIED and ONB-84 and ONB-85 stay FIXED.
  7. **The previous release's application image** (the image deployed at migration 0023) so that ONB-57 can be run against a 0024 scratch database, or the decision that ONB-57 stays NOT VERIFIED with the written rollout order (migrate first, then the new application) (tracker F-40).
  8. The other founder-only decisions of the tracker's section 1 that are still NOT OBTAINED: for example F-02, F-03, F-09 to F-13, F-21 (local-export recording, VF-21), F-23, and ONB-64 (an Origin or CSRF check on the tenant app, "not asked").
* **What engineering has prepared:** each decision has a package or statement in the tracker row named; `docs/review/CI_READINESS_PACKAGE.md` section 10 (the first run and the pitfalls); `docs/review/C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`; `docs/review/C3_REPLACEMENT_HARNESS.md`.
* **Evidence that closes it:** the founder's recorded decision or the signed reviewer line; for item 6, a confirming run on GitHub with all nine jobs green.
* **Ids:** see the summary row and the tracker rows above.
* **Blocked until then:** the rows named in each item; the completion percentage of the final report treats these rows as excluded from the engineering denominator and says so.

## X-11. Verification that needs a hospital-like platform or the real processing image (BLOCKED BY INFRASTRUCTURE)

* **Who:** Infra (a platform with a TLS proxy, managed PostgreSQL, PgBouncer, a browser, native Linux or Docker Desktop), with Engineering to run it; the owner of the 4 GB processing image and the model weights.
* **What exactly:** run the Compose validation and the onboarding scenarios on a hospital-like platform (it has been run on ONE Docker host with the bundled PostgreSQL 15.20, 16.15 and 17.12: 394 PASS, 0 FAIL on each); build and run the real 4 GB processing image with the real engine and models through the worker queue path, the processing API over HTTP and the retry worker (the clinical link was verified with a test-only stand-in engine: 26 PASS); run the previous release's image against 0024 (X-10 item 7); upgrade a database holding real data under Docker.
* **What engineering has prepared:** `scripts/compose_validation/validate_onboarding_compose.sh` and `validate_onboarding_stack.py` (unmodified across the three majors), `docs/onboarding/COMPOSE_DEPLOYMENT_INSTRUCTIONS.md` (sections 0, 9, 10), `docs/PROCESSING_DEPLOYMENT.md`, `docker-compose.processing.yml`.
* **Evidence that closes it:** the validation output on the hospital-like platform; the real-engine worker run records.
* **Ids:** register ONB-57, ONB-59, ONB-58 (FIXED AND VERIFIED on the one host); tracker I-17, I-02, I-07, F-40.
* **Blocked until then:** FIXED AND VERIFIED for ONB-57 and ONB-59; any claim about the real engine through the queue, or about a hospital-like deployment.

## X-12. Positions that only Legal/Privacy and the Founder can take about exports and regulation (BLOCKED BY EXTERNAL APPROVAL)

* **Who:** Legal/Privacy for the regulatory positions; the Founder (with a migration request, not made) for the local-export design.
* **What exactly:** decide whether exports made by the LOCAL LIMS tool must be recorded server-side so that a retraction debt exists for those recipients (VF-21; it needs a schema decision and likely a migration); take the regulatory and compliance positions (L-09); decide the local unlinked sign-off path's handling of name, date of birth and gender and the unsalted `patient_meta_sha256` (VF-15).
* **What engineering has prepared:** `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, the register entries and tracker rows named.
* **Evidence that closes it:** the signed positions and, for VF-21, an approved design and migration request.
* **Ids:** register VF-21, VF-15; tracker F-21, L-09, L-01.
* **Blocked until then:** a retraction notice cannot reach recipients of local-tool exports; no compliance claim can be made.

## What this list does not contain

Items that engineering can still do without any external party are not here; they are the remaining engineering rows named in the final report's section F (ONB-37, the runbook text of ONB-42 (the third operator itself is X-09), ONB-49, ONB-51, ONB-52, ONB-53, ONB-55, ONB-63, ONB-69, ONB-82, VF-25) and the optional follow-ups of the tracker (E-24 and others). The nine rows that need only a founder-authorised confirming CI run (OPS-N07, TST-N05, TST-N11, VF-06, VF-24, ONB-77, ONB-79, ONB-84, ONB-85) are in X-10 item 6.
