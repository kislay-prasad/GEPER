# GEPER master engineering closure mission: final engineering report (2026-11-29)

**Read this first.** Everything below is engineering evidence from a sandbox: scratch PostgreSQL clusters (15.20, 16.15, 17.12), a Docker daemon the mission started itself (Docker 29.10, Compose v5.7.1, bundled PostgreSQL 16.15), an emulator (moto) for S3, a real nginx and a real PgBouncer as STAND-INS, and limited network access. **No independent security assessment, hospital DBA approval, Legal/Privacy decision, Clinical decision, GitHub Actions run, real S3/Object Lock run, hospital proxy/SSO/staging or clinical validation has occurred. None is claimed.** Nothing was staged, committed, pushed, merged or branch-changed; no CI was triggered; no hospital or production system or data was touched; the eight protected C3 files are byte-identical to the baseline. The founder reviews this package and controls Git.

Companion documents (all in `docs/review/` unless stated): `FINAL_RELEASE_READINESS_ASSESSMENT.md`, `FINAL_VERIFICATION_REPORT.md`, `ENGINEERING_HANDOFF_PACKAGE_v1.md` + `.sha256` (the integrity manifest, verified independently), `ONBOARDING_DESIGN.md`, `docs/onboarding/*` (13 documents), `B1_RPT10_DECISION_PACKAGE.md`, `C3_REPLACEMENT_HARNESS.md`, `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, `CI_READINESS_PACKAGE.md`, `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`, `B4_STAGED_MIGRATION_PACKAGE.md`, `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`, `B5_LEGAL_PRIVACY_DECISION_REGISTER.md`, `B6_CLINICAL_DECISION_REGISTER.md`, `APPROVAL_TRACKER.md`, the register `GEPER_BACKEND_MASTER_REGISTER.md`, `GEPER_DECISION_RECONCILIATION.md` (sections 18 to 20) and `GEPER_BACKEND_STABILIZATION_REPORT.md` (sections 30 and 31).

## Decisions applied

* **B1: Option 1a + 3b (founder, 2026-11-29)**: the RPT-10 sample-identity gate is UNCHANGED; the eight protected C3 files are byte-identical and their tests are neither retired nor hidden; a new non-protected replacement harness supplies a platform-controlled sample identity and signs through the production sign-off path; unlinked runs are refused. The earlier "missing Option A record" in this report's previous version is superseded by this decision.
* **D1 to D12 of the onboarding design: all CONFIRMED by the founder (2026-11-29)** (D4 as implemented: one operator suspends, a different operator reactivates; D9 confirmed as a design decision, but the hospital's own privacy position on invitee e-mail retention is a separate external item, register ONB-75).
* **Final freeze decisions (2026-11-29)**: fresh MFA for Administrator grants and revocations; fresh MFA and audit for password-reset invitation resends; bootstrap-code recovery approved as HOSPITAL AUTHORISATION + INDEPENDENT GEPER SECURITY VERIFICATION + AUDITED RECOVERY, enforced as exactly one authorised hospital representative and one independent GEPER Security verifier; the 18 protected C3 tests preserved and excluded in CI by explicit test id with tracking for resolution; the seven torch-environment failures stay NOT VERIFIED; no CI authorisation; handoff without staging, committing or pushing.
* Earlier decisions D-01..D-21, Q1..Q80, AUTH-14, RPT-13, RPT-22, VF-16, D-09 (all Option A): unchanged and applied.
* **One engineering addition awaiting the founder's confirmation (register ONB-74)**: the resend of a pending invitation that proposes the Administrator role also needs the fresh code (otherwise a stolen session could rotate that token and obtain a usable credential for an Administrator grant). One condition in `resend_invitation`; removing it gives the narrower reading.
* **Assumption stated, not hidden:** the founder did not dictate the mechanism of the bootstrap-code recovery; engineering implemented the most conservative one consistent with the design (break-glass subcommand `reissue-code` of the bootstrap CLI, owner credential, two role-named attestations, audit, limit of 3, no HTTP surface, no migration change). Tell engineering if a different mechanism was meant.

## A. B1-B12

### B1: RPT-10 gate versus the protected C3 driver: FIXED AND VERIFIED (engineering); CI resolution tracked OPEN (founder); Clinical statement on unlinked runs NOT OBTAINED
* **Problem:** the RPT-10 completeness gate refuses a run with no sample identity (`sample_identity_missing`); the protected C3 driver signs a sites-only VCF, so the 17 protected full-engine tests ERROR (and 1 fails without torch) and the `geper` CI job could not be green.
* **Implementation:** gate unchanged; new non-protected replacement harness `geper/tests/c3_platform_identity_driver.py` (sample identity from the real clinical `DataAccess.receive_sample`, VCF with a sample column, sign-off through production `approve`), 35 replacement tests in `geper/api/tests/` (one same-named replacement per protected id, enforced by a pairing test), 43 regression tests (`test_b1_rpt10_platform_identity_regression.py`: linked and unlinked cases, hostile environment-variable attempts, AST pins) on top of the 14 characterisation tests; unlinked runs are refused and the output directory stays byte-identical. CI: the `geper-tests` job deselects the 18 protected ids by explicit `--deselect` (no `-k`, no `--ignore`); id list `geper/tests/c3_ci_deselected_ids.txt`; guard test `geper/tests/test_c3_ci_exclusion_guard.py` (12 tests, with negative controls); tracking `docs/review/C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` (status OPEN, owner founder, resolution conditions).
* **Files:** see `C3_REPLACEMENT_HARNESS.md`, `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, `.github/workflows/pytest.yml`.
* **Tests / evidence:** replacement harness 35 passed with real torch 2.7.1+cpu (final campaign F2); protected harness with real torch 32 passed + 17 errors (as designed); `geper/tests` with the 18 deselected: 4987 passed, 82 skipped, 49 deselected, 0 failed, 0 errors; without the deselects the failing set equals the 18 ids exactly (empty difference both ways); `test_b1_rpt10_*` + guard 69 passed; `actionlint` 1.7.12 clean on the workflow.
* **Remaining defects / limits:** the 18 protected tests still fail/error by design when run (they are NOT validated by CI; the replacement harness is the CI coverage); id 18 passes with real torch, so with torch CI deselects one passing test (narrowing is the founder's call); protected test `test_sign_off_content_hash_and_determinism` pins content-hash v2 while approvals write v3 (register VF-26, OPEN, protected file); what an unlinked sites-only run may ever be signed as is Clinical's (C-15, NOT OBTAINED); nothing has run on GitHub.

### B2: first real GitHub Actions run: BLOCKED BY EXTERNAL APPROVAL (the founder has NOT authorised it); preparation FIXED, NOT VERIFIED
gitleaks release checksum-verified, workflow image pinned by digest, full-history and working-tree scans classified every finding synthetic or public (nothing to rotate), reviewed `.gitleaksignore` (9 entries, reviewer line BLANK for the founder), actionlint clean, every CI job reproduced locally in a container; the CI database host was fixed with an exact allow-list (otherwise 762 database errors on GitHub); the `geper` job now carries the 18 explicit deselects. Not run, not committed, not pushed.

### B3: independent security assessment of 0022/0023 (and now 0024): engineering preparation COMPLETE; BLOCKED BY EXTERNAL APPROVAL (the assessment itself)
V1's 9-area verification, the B11 bound-role run, defects F-1, F-2, F-3 (HIGH), F-6 (HIGH), F-7, F-8, F-9, `worker_job_bind` race, `ping()` fixed; 31 definer functions in 0022/0023; **0024 adds 38 definer functions (69 in the database), a sixth role `clinical_platform`, 4 tables, triggers, RLS policies and narrows `clinical_web`/`clinical_worker` on `organisations`: NEW, NOT independently assessed**; `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` was re-measured at the final freeze (inventory, section 17 for 0024, section 17.11 for the final-freeze changes, questions added for the assessor). **Independent assessment: PENDING; none has occurred.**

### B4: hospital DBA review and execution approval: BLOCKED BY EXTERNAL APPROVAL; preparation FIXED AND VERIFIED on scratch
Per-stage control in the runner (`--up-to`, `--only`), staged 0014..0023 twice on scratch; **the staged package now covers 0014..0024 (11 stages, the generator's default range and its test pins moved together; `--verify` clean)**; 0024 has its own stage, rollback (destructive for the new tables: stated), case-only duplicate e-mail preflight and post-stage checks; 0024 was NOT run stage-by-stage by an operator on a hospital-like copy. Checklist and runbook cover 0024. **DBA approval: NOT OBTAINED.**

### B5 (Legal/Privacy) and B6 (Clinical): decision packages PREPARED; BLOCKED BY EXTERNAL APPROVAL
Unchanged since the previous version of this report (`B5_LEGAL_PRIVACY_DECISION_REGISTER.md`, `B6_CLINICAL_DECISION_REGISTER.md`, PIPE-08 measured with no default-OFF feature enabled; PIPE-18 and CL-19 reported, not changed). One addition: the hospital's privacy position on invitee e-mail retention (D9) is a new external item (ONB-75).

### B7: real S3 / Object Lock and disaster recovery: engineering FIXED AND VERIFIED on an EMULATOR; real infrastructure BLOCKED BY INFRASTRUCTURE
As before (VF-11 fix, least-privilege IAM policy, 91 + 48 moto tests, DB + bucket DR, bulk seal verification). **New at the final freeze:** a restore of a dump taken after 0024 failed on a fresh cluster because `clinical.bootstrap` does not create the sixth role; the step `CREATE ROLE clinical_platform NOLOGIN;` is now in `DISASTER_RECOVERY_RUNBOOK.md` and `CLINICAL_DEPLOYMENT.md`, and the documented sequence (bootstrap, create role, `pg_restore --exit-on-error`, `migrate --verify`) was run end to end (F2); truncated and corrupt dumps are refused; physical base backup + WAL point-in-time recovery passed with its negative control. Real bucket and Object Lock: not run.

### B8: hospital reverse proxy: engineering FIXED AND VERIFIED on a stand-in; hospital proxy BLOCKED BY INFRASTRUCTURE
As before; `DEPLOYMENT_SECURITY_HEADERS.md` now states the exact set of responses on which the application itself sets `Cache-Control: no-store` (every `/platform/*` response, the token routes, invitation issue/resend routes, the 409 login answer and the malformed-request 422 of the no-echo routers).

### B9: the five founder security decisions: FIXED AND VERIFIED (named residuals)
AUTH-14, RPT-13, RPT-22, VF-16 and D-09 as in the previous version of this report. **D-09 is now also applied to the platform operator plane** (two-custodian operator MFA recovery) **and to the bootstrap-code recovery** (two named roles); that the custodians/attesters are really different, authorised people cannot be enforced by software (BLOCKED BY EXTERNAL APPROVAL: hospital procedure).

### B10: PIPE-12 / OPS-N04: engineering closed as far as evidence allows; FIXED, NOT VERIFIED overall
Unchanged: 62 artefacts, 0 publisher-authenticated, 22 independently cross-checked, 22 same-origin, 18 trust-on-first-use; second-party re-derivation on the same machine; open: publisher authenticity (external), Evo 2 GPU load, SPiP/R end to end, image rebuild with the hashed lock, licence review.

### B11: the whole clinical suite under bound roles: FIXED AND VERIFIED (exact residuals stated)
`pytest clinical/tests` (6,459 tests) gave **6457 passed, 2 skipped, 0 failed** with `CLINICAL_TEST_BOUND_ROLES=1` on PostgreSQL 17.12, and with `CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_MFA=1` on 15.20 (and in default mode on 16.15, after two flaky first runs: section C). Residuals: the documented exempt list (`B11_BOUND_ROLE_SUITE_COVERAGE.md`) remains and was measured before the onboarding tests existed; each mode ran on one PostgreSQL version (the DB-level files ran in all 9 version x mode combinations); one order-dependent harness item remains OPEN (VF-25); no real PgBouncer inside the suite, no TLS/`pg_hba`, no hospital database.

### B12: hospital-side dependencies: preparation done; BLOCKED BY INFRASTRUCTURE / EXTERNAL APPROVAL
Unchanged (managed-PostgreSQL preflight, PgBouncer 1.22/1.26 runs, SSO requirements, staging-mirror procedure, clinical validation protocol, consolidated hospital checklist).

## B. Hospital onboarding backend (separate section; backend only: UI is out of engineering scope by founder instruction)

| Capability | Where | Evidence |
|---|---|---|
| Migration 0024: 4 tables, 38 definer functions, 6th role `clinical_platform`, triggers, binding-tied RLS, `create_organisation` fenced | `clinical/migrations/0024_*.sql` + rollback + `schema.sql` | WP1/WP1b: PG15/16/17 fresh, repeat refused, upgrade from 0023 with data, rollback + reapply, catalogue = schema.sql; 1401 DB-level tests x 9 runs |
| GEPER platform-operator identity (own namespace, session kind, cookie, DB role; no tenant data access; two-person bootstrap; two-custodian MFA recovery) | `platform_access.py`, `platform_endpoints.py`, `platform_app.py`, `platform_bootstrap.py` | WP2, 167+ tests; role refused on every tenant table/function; plane separation both ways; fail closed on unbound transaction |
| Hospital organisation lifecycle (register, profile, status, contacts, config metadata, history; suspend one operator, reactivate a different one) | platform routes; `tenant_organisation_update_profile` | Docker scenario A/G; audit rows |
| Initial Administrator invitation, activation, expiry, revocation, resend; first password policy; mandatory MFA | platform + `auth_*` functions + `/auth/activate/*` | scenarios B, C (298/299 HTTP checks under Docker) |
| Staff management: invite, activate, roles, deactivate/reactivate, password-reset invitation, activity view | `onboarding_endpoints.py`, `admin_endpoints.py` | scenarios D, E; 93 HTTP + 316 DAO tests |
| Separation of duties: no self-approval, no self-grant, no cross-org assignment; fresh MFA for Approver and Administrator grants, Administrator revocation, reset invitations and resends (new) | `data_access.py` `*_confirmed`, tickets bound to actor/org/act/target, 120 s, single use; audit `admin_step_up_verified/refused` | WP9: 68 new tests, 8 negative controls; Docker E |
| Organisation-aware login (org from the verified account; uniform 401; 409 only after password proof; constant bcrypt budget 3; status/MFA/reset enforced) | `login_resolving`, `/auth/login` | scenario login checks; timing tests |
| Tenant isolation across users, organisations, invitations, patients, samples, orders, runs, exceptions, interpretations, reports, audit, config | RLS + bound roles + definer functions + HTTP | scenario F under Docker: 462 + 396 cross-organisation requests refused (403/404; three review routes answer 200 identically for foreign and invented ids: no leak, ONB-49); B's rows in all 41 organisation tables byte-identical |
| Clinical backend in Docker Compose; org context propagation | `docker-compose.clinical.yml` | scenario H; stack 95 checks; containers uid 10001, read-only rootfs, caps dropped, loopback ports only |
| Break-glass bootstrap-code recovery (new) | `platform_bootstrap.py reissue-code`, job `clinical-platform-recovery` | WP10 53 tests, 8 negative controls; Docker drill 57/57 |
| Documentation (13 documents) | `docs/onboarding/` | listed in the handoff package |

Requirement texts that name screens are reported as: **UI: out of engineering scope by founder instruction** (register ONB-38, NOT APPLICABLE). Findings still open in this area are in the register (ONB-41, 42, 49, 51, 52, 53, 55, 64).

## C. Verification results (commands, environments, results)

Environment: Linux VM 6.18, Python 3.12.3 (`venv_s4`), PostgreSQL 15.20 (`/tmp/v3_pg15`), 16.15 (`/usr/lib/postgresql/16`), 17.12 (`/tmp/v3_pg17`), one fresh scratch cluster per run, ruff 0.16.9, mypy 2.3.1, Docker 29.10.0 / Compose v5.7.1. Database tests use `CLINICAL_TEST_DSN=postgresql://postgres:<pw>@127.0.0.1:<port>/<db> CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER`, flags `-p no:cacheprovider -q --tb=short -W ignore::DeprecationWarning`. Full reports: `verify2/F1.md` and `verify2/F2.md` (scratchpad; copies in the handoff backup), logs and junit files under `verify2/campaign_evidence/{F1,F2}/`. The 2 skips in every clinical run are the root-only `pg_server_log` tests (PostgreSQL refuses to run as root).

| # | Suite | Command (abridged) | Environment | Passed | Failed | Skipped / other |
|---|---|---|---|---|---|---|
| 1 | Clinical, default | `pytest clinical/tests` | PG 16.15 | **6457** (third run) | 0 | 2 skipped; the first two runs each had 1 failure (below) |
| 2 | Clinical, restricted roles | same + `CLINICAL_TEST_BOUND_ROLES=1` | PG 17.12 | 6457 | 0 | 2 skipped |
| 3 | Clinical, restricted roles + MFA | same + `CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_MFA=1` | PG 15.20 | 6457 | 0 | 2 skipped |
| 4 | API (`geper/api/tests`) | shared env, DB on PG 16.15 | shared env (no torch) | 1082 | 0 outside the torch-only module | 3 skipped, 1 deselected; the replacement module gives 1 failed + 27 errors = `No module named 'torch'` (loud, not skipped) |
| 5 | API under restricted roles | same + `CLINICAL_TEST_BOUND_ROLES=1` | PG 16.15 | 1082 | 0 (same torch-only module) | 399 of 1110 tests made a routed call |
| 5b | Replacement harness, real torch | `HF_HUB_OFFLINE=1`, torch 2.7.1+cpu | scratch venv | 35 | 0 | protected harness: 32 passed + 17 errors by design |
| 6 | `geper/tests` (core) with the CI's 18 deselects | job command | shared env | 4987 | 0 | 82 skipped, 49 deselected, 0 errors; without deselects: 1 failed + 17 errors = exactly the 18 ids |
| 7 | kim_pipeline | CI command | shared env | 1417 | 0 | 27 skipped (the CI toolchain job is not reproduced: bwa/minimap2/freebayes absent) |
| 8 | bridge | CI command | shared env | 30 | 0 | |
| 9 | shared | CI command | shared env | 43 | 0 | |
| 10 | ruff | `ruff check --no-cache .` | ruff 0.16.9 | clean | | |
| 11 | mypy (2 configs) | `mypy --config-file mypy.ini` / `mypy-wide.ini` | mypy 2.3.1 | 0 issues in 14 / 187 files | | |
| 12 | Migration chain 0001-0024 on every supported version | 48 DB-level files, fresh / repeat refused / upgrade from 0023 / rollback + reapply / catalogue = schema | PG 15.20, 16.15, 17.12 x default, bound, bound+MFA = 9 runs | 1401 each | 0 | 1 skipped each |
| 13 | Cross-tenant negatives (8 files) | union run, default, PG16 | | 169 | 0 | Docker scenario F: 858 requests refused |
| 14 | Auth/authz (38 files) | | | 824 | 0 | |
| 15 | MFA recovery + D-09 key custody (7 files) | | | 271 | 0 | |
| 16 | Report signing and retraction | clinical (27 files) + geper/shared signing and manifest set | | 513 + 484 | 0 | |
| 17 | Manifest signature / tamper (RPT-22) | in 16 (geper/shared set) | shared env | included in 484 | 0 | |
| 18 | Model/resource integrity | checkpoint / manifest / model-stack tests | shared env / torch env | 565 | 0 (torch env: 564 + 1 known failing mmsplice `[None]` test) | no downloads |
| 19 | Container security (5 files) + Docker facts | `docker inspect` in the stack run | | 225 | 0 | uid 10001, read-only rootfs, caps dropped, no-new-privileges, loopback only: 34/34 |
| 20 | Compose startup / health | `scripts/compose_validation/validate_onboarding_compose.sh` + `validate_onboarding_stack.py` | Docker, PG 16.15 | 394 | 0 | stack 95 + HTTP 299; log leak check 176 secret values in no container log; no-platform deployment keeps `clinical_platform` NOLOGIN; demo seed ran once |
| 21 | Onboarding scenarios A-H | in 20, and DAO/HTTP/platform level (32 files) | | 725 (+68 step-up, +53 recovery) | 0 | |
| 22 | Backup/restore | logical dump/restore round trip, truncated/corrupt refusal, physical base backup + WAL PITR (+ negative control), `run_emulated_s3_checks.sh`, `dr_drill.py` | scratch clusters, current schema incl. 0024 | passed | | corrupt custom dump crashed `pg_restore` (SIGSEGV) instead of a message: info |
| 23 | Break-glass recovery drill (new) | throwaway script quoted in F2.md | Docker stack | 57 | 0 | |
| 24 | CI exclusion guard | `geper/tests/test_c3_ci_exclusion_guard.py` | shared env | 12 | 0 | |

**Failures that occurred during the campaign (not hidden):**
* Run 1 (default, PG16, first run, load average 6-12): `test_stab_auth12_connection_bound_and_readyz::...burst...` peak 4 vs bound 3. Not reproduced afterwards (alone x1, x15, x20, whole file, 12 runs under 8 CPU burners, every other full run). Cause NOT established; recorded OPEN (ONB-70), not claimed as fixed.
* Run 2 (default, PG16, idle machine): `test_onb_dao_login::...second_factor_is_enforced...` `DID NOT RAISE`. Root cause found: the test computed two TOTP codes from the real clock and straddled a 30-second boundary (4 failures in about 126 isolated runs). The test was changed to replay the same code; 0 failures in 60 isolated runs afterwards. That is evidence, not proof (ONB-69, FIXED). The third default run (on the tree before this one-test change) was clean, and the changed file passed 29/29.
* Torch/model-stack environment (a CI-style run in the previous campaign, not repeated, to avoid a 1 GB download): 7 failures outside the 18 (1 mmsplice `[None]` test, 4 Enformer/Borzoi/SpliceFormer integration/plugin tests, 2 never-crashes tests): **NOT VERIFIED** (ONB-67); whether CI's image runs them is unknown. A real-torch run also downloaded a 1 GB Enformer checkpoint into the git-ignored `geper/plugin_model_cache/` (nothing tracked changed; the files the run created were removed).
* An earlier Docker re-run was ABORTED by the coordinator (250 PASS / 0 FAIL, did not reach the final checks) and is **not counted**; the Docker result above is the complete later run.

## D. Complete issue reconciliation (exact counts; no entry renamed, grouped or removed)

Statuses: FIXED AND VERIFIED / FIXED (not yet verified) / FIXED BUT NOT VERIFIED / NOT VERIFIED / BLOCKED BY EXTERNAL APPROVAL / BLOCKED BY INFRASTRUCTURE / OPEN / NOT APPLICABLE. Counts recomputed by script over the register tables.

| Table | Rows | FIXED AND VERIFIED | FIXED | FIXED BUT NOT VERIFIED | NOT VERIFIED | BLOCKED BY EXTERNAL APPROVAL | BLOCKED BY INFRASTRUCTURE | OPEN | NOT APPLICABLE |
|---|---|---|---|---|---|---|---|---|---|
| Original entries | 114 | 102 | 0 | 2 | 0 | 8 | 2 | 0 | 0 |
| Additional findings (verification sprint + closure) | 41 | 25 | 0 | 2 | 0 | 9 | 3 | 2 | 0 |
| Onboarding workstream (ONB-01..ONB-76) | 76 | 51 | 2 | 0 | 4 | 3 | 1 | 11 | 4 |
| **All three tables** | **231** | **178** | **2** | **4** | **4** | **20** | **6** | **13** | **4** |

Named items: VF-04 FIXED AND VERIFIED (section A, B11); VF-07, VF-08, VF-11, VF-12, VF-16, AUTH-14, RPT-22, PIPE-08 FIXED AND VERIFIED; OPS-N04 and PIPE-12 FIXED BUT NOT VERIFIED; DATA-11 BLOCKED BY EXTERNAL APPROVAL; RPT-13 BLOCKED BY INFRASTRUCTURE (notification delivery); VF-05 FIXED AND VERIFIED with the stated residuals; VF-25 and VF-26 OPEN. OPEN rows: VF-25, VF-26, ONB-41, 42, 49, 51, 52, 53, 55, 63(superseded by 70 in part), 64, 70, 72 (see the register for each). The approval tracker has 146 rows (123 approval/decision rows, 99 NOT OBTAINED, plus 23 engineering follow-ups). `GEPER_DECISION_RECONCILIATION.md` sections 19 and 20 list D1-D12 and the final freeze decisions, all CONFIRMED.

## E. Integrity and working-tree status

**Branch / HEAD:** `c3-ps1-assembly-identity` at `903cade77dd67eace49a7312b5221d84c4715025` (unchanged: no commit was made).

**Uncommitted changes:** 574 paths in `git status --short` (232 modified tracked files, 342 untracked paths), all preserved; **nothing is staged**. The campaign workers' test runs left no tracked or untracked file behind (F1/F2: listing and content hashes identical before and after).

**Protected C3 files (8): byte-identical to the baseline** (`sha256sum -c` against the baseline list: 8 OK at the freeze):

| sha256 | file |
|---|---|
| `877e865581d0c54665698f0ef1397e3845a964ae7c5cfbe345f292b65f2a1915` | `geper/tests/test_c3_grch37_full_engine.py` |
| `0bd7de87ff920d2cb04eac60dbfd892cb0cf175006bb5a9bd79dea280bc69f87` | `geper/tests/c3_grch37_replay.py` |
| `9d35edcd7a83f1c649c41025f2c21f3f6136c6f541136bb88c9f7d5dd57ed0bf` | `geper/tests/c3_grch37_full_engine_driver.py` |
| `d062a01e89a613c62fd480b0b1c68e641778e1a7666b3c566949c91b0f01ffcf` | `geper/PS1_PM5_ASSEMBLY_IDENTITY.md` |
| `2a9fbce2d8719401354b336d6e2680ab067d0c4df80a36284d199b05172fd97d` | `geper/tests/fixtures/c3_grch37_brca1_capture/PROVENANCE.md` |
| `36228def7612fa19458f6262c66832708b0c4aa79a0b9a7280da44453a82e506` | `geper/tests/fixtures/c3_grch37_brca1_capture/capture_minimized.jsonl.gz` |
| `873d903e189d2b13b147d904f90f3c316a61d784e0b6f82687b53df73d39e2d0` | `geper/tests/fixtures/c3_grch37_brca1_capture/minimize_capture.py` |
| `24470024b2b1e26ad6c06c2348dfefbdf71e6db3eead238e02eca3ade4cdda5e` | `geper/tests/fixtures/c3_grch37_brca1_capture/provenance.json` |

**Migration hashes** (measured 2026-11-29T22:52Z; 0001-0011 equal their content at `HEAD`, 0012-0023 equal the values recorded in the assessor package (WP13: 22 of 22 and 11 of 11 checked), 0024 is new; the full list of all 24 migrations, 11 rollbacks and `schema.sql` is in the handoff manifest, part A):

| sha256 | file |
|---|---|
| `b4f4e9266160229ad5bd7c3c44e7d6b3c3fc53e3ec832fdaf05ca2609e10ac2f` | `0022_database_authenticated_tenant_isolation.sql` |
| `534bb8530e4b7a09f51f9f7044def36f483bb6976091140a09d15def0f76062c` | `0022_database_authenticated_tenant_isolation.rollback.sql` |
| `c922d8f58f3554698e4abfb7abbdde7838d42aea513855ab9307ea0fb7b9e1fd` | `0023_application_cutover_legacy_role_retirement.sql` |
| `004de8ab6b210fb3c089e28367c91ce7db506d149a1f0dc17c673c449efd35de` | `0023_application_cutover_legacy_role_retirement.rollback.sql` |
| `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` | `0024_platform_operators_and_onboarding.sql` |
| `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` | `0024_platform_operators_and_onboarding.rollback.sql` |
| `dc105eef4d2beda108c4f033e747d132cdec033555186b178bfa9705bbfd752c` | `clinical/schema.sql` |

**Deployment package hash list:** `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` regenerated at the final freeze, **155 files, manifest body sha256 `3ce04e26dee80e2a081679bc2845700ea1976b0e54da2c75103099cb70cdb053`** (file sha256 `fc3d64e166a3db4bd4e207c286b6721210aadefeeaa48d31fc49da22612f0b60`); `python3 scripts/deployment_package_manifest.py verify --manifest docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` printed `VERIFY OK: 155 files match`.

**B4 staged-migration package:** regenerated for 0014..0024 (11 stages, 23 files hashed), `--verify` clean, `sha256sum -c SHA256SUMS` all OK (WP13). **Assessor package** (`DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`): every hash in sections 8, 8a, 8b and 16 re-measured by script at the final freeze (WP13: 157 rows cross-checked with `sha256sum -c`, 0 mismatches).

**Final integrity manifest:** `docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256` (generated after the last edit, by `scripts/build_handoff_manifest.py`, verified immediately and then independently by a separate worker that recomputed every hash without that script). Its file count, its `MANIFEST-BODY-SHA256` and the manifest file's own sha256 are recorded in `docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.md` (not in this report: this report is itself listed in the manifest, so its content cannot contain the manifest's hash). A locally computed hash proves that the tree equals the tree the manifest was produced from; it is **not** publisher authentication or a signed release.

**Explicit confirmation:** no file was staged; no commit, push, merge or branch operation was made; no branch was created or deleted; **no CI was triggered** (the founder has not authorised any); no hospital or production system or data was accessed (scratch PostgreSQL clusters, synthetic Docker stacks and an S3 emulator only); no frontend or UI file was created or changed; every change is in the uncommitted tree for the founder's review. A point-in-time backup of the whole uncommitted workspace was delivered to the founder outside the VM; its checksum is given in the delivery message, not in this package (a backup that contains the package cannot carry its own hash). The six empty directories left by an aborted UI worker (`e2e/`, `frontend/tests/`) were removed; no UI file was ever written to the repository.

## F. Final verdicts and completion percentage

| Question | Verdict |
|---|---|
| 1. Backend engineering closure | **Substantially complete, not total.** Of the 231 register rows, 178 are FIXED AND VERIFIED. What remains is either gated outside engineering (20 external approvals, 6 infrastructure, 4 not applicable) or a named engineering item (17: OPS-N04, PIPE-12, VF-25, ONB-37, 42, 49, 51, 52, 53, 55, 57, 58, 59, 63, 67, 69, 70). |
| 2. Hospital onboarding backend | **Built and verified at API level on one Docker platform** (PG 16.15 bundled; PG 15/17 at database level only): scenarios A-H pass (394 Docker checks), the platform plane, tenant data layer and HTTP surface exist with tests in default, restricted-role and restricted+MFA modes. **Not independently assessed; not hospital-DBA reviewed; D9 privacy position external; no UI by instruction.** |
| 3. Database and migration engineering | **Complete for the engineering scope**: 24 migrations apply on PG 15/16/17 (fresh, repeat refused, upgrade, rollback + reapply), staged package covers 0014..0024, restore sequence verified. **0024 is new and unassessed; hospital DBA approval NOT OBTAINED; no run against a hospital-like copy; a pre-0024 application image against a 0024 database was never run (NOT VERIFIED).** |
| 4. Authentication and tenant isolation | **Engineering-verified, not independently assessed**: RLS + bound roles + definer functions + HTTP, scenario F, 858 cross-organisation requests refused, MFA mandatory, AUTH-14, fresh MFA for privileged acts. Accepted residuals R-1..R-12 plus the operator-credential-table residual (ONB-41) and the owner-credential break-glass (ONB-50) are stated, not passed. |
| 5. Clinical backend integration | **Verified in Docker Compose on one platform** (org context propagation, restricted roles, health/readiness, restart/recovery); the processing/worker Compose project, TLS proxy, PgBouncer and managed PostgreSQL were not exercised there. |
| 6. Model integrity and provenance | **FIXED BUT NOT VERIFIED overall** (PIPE-12/OPS-N04): 62 artefacts pinned, none publisher-authenticated; the second-party re-derivation was on the same machine; the seven torch failures are NOT VERIFIED. No revision, hash or licence permission was invented. |
| 7. Regression-test completion | **Complete for what can run here**: the whole clinical suite 6457 passed in three modes, the DB-level chain 9 runs, API/geper/kim/bridge/shared green except the 18 protected ids (deselected in CI by id; they fail by design) and the torch-only module in the shared environment; one flaky test fixed, one flaky test open (ONB-70). Not run: real GitHub Actions, real S3/Object Lock, hospital systems. |
| 8. Final package readiness | **READY FOR REVIEW by the founder** as an engineering handoff: manifests generated after the last edit and verified independently (section E). **Not ready for hospital deployment or clinical use**: needs the independent assessment, DBA review/approval of 0014..0024, Legal/Privacy, Clinical and infrastructure items, a real CI run (not authorised), and clinical validation. |

### Evidence-based completion percentage

* **Population:** the 231 rows of the register (114 original + 41 additional + 76 onboarding), no row removed or merged.
* **Excluded from the target** (founder: external approvals and infrastructure verification are outside the engineering target): BLOCKED BY EXTERNAL APPROVAL 20, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 4 = 30. Also excluded as not engineering-solvable: rows that wait for the founder, a hospital DBA or a CI run: VF-26, ONB-41, ONB-64, ONB-72 (decisions) and VF-06, VF-24 (need a push/CI) = 6.
* **Denominator** = 231 − 30 − 6 = **195** engineering-addressable rows.
* **Numerator** (status FIXED AND VERIFIED, counted only on the strength of an executed test or run) = **178**.
* **Completion = 178 / 195 = 91.3 %.** Strict variant (denominator 201, i.e. without removing the six founder/CI-dependent rows): 178 / 201 = 88.6 %. Counting FIXED and FIXED BUT NOT VERIFIED rows as done but not verified: (178 + 2 + 2) / 195 = 93.3 % fixed, 91.3 % verified.
* **Caveats:** every row weighs the same (a one-line finding counts as much as DATA-11); some FIXED AND VERIFIED rows carry a stated residual; the percentage measures the register, not clinical or deployment readiness (which are NOT READY). The 17 remaining engineering rows are listed in verdict 1.

## G. Known limitations and outstanding external verification

* **Not done by anyone:** independent security assessment (0022/0023/0024); hospital DBA review and execution approval of 0014..0024; Legal/Privacy decisions (Object Lock mode, retention, erasure, patient identifier, D9 invitee e-mail position); Clinical decisions (PIPE-08, Platform Sample ID, unlinked sites-only run signability, PIPE-18, CL-19, model-update revalidation); real S3 with Object Lock; hospital proxy/SSO/staging/managed PostgreSQL; a notification channel; a first real GitHub Actions run (**not authorised**); clinical validation; model publisher signatures; a second person on a second network for the model digests; real-person verification of the bootstrap-recovery attesters.
* **Limitations of what was run:** one Docker platform; PG 15/17 not under Docker; processing/worker Compose project not exercised; no HTTP route creates runs/VCFs/interpretations/reports, so the Docker scenario planted those with owner SQL (stated in the documents); invitation expiry planted by owner SQL (minimum lifetime one hour).
* **Residual design points:** operator credential tables readable without a binding (ONB-41, founder/DBA decision to move the credential check into the database); whoever holds the database owner credential is the root of trust (provisioning CLI, break-glass recovery); enrolment with an optional `org_id` and the retention-policy routes were not built; the tenant app has no Origin check (SameSite=Strict, unchanged); the platform audit route cannot show the hospital-side `invitation_accepted` row.
* **No UI** (founder instruction); the HTTP contracts in `docs/onboarding/` are the hand-off to the founder's UI work.
