# Independent assessment package: migrations 0024 and 0025

**Status: BLOCKED BY EXTERNAL APPROVAL. This is an evidence package, not an assessment and not an approval. No independent assessment of 0024 or 0025 has taken place; no hospital DBA has reviewed either.**
Prepared 2026-12-03 (document only), branch `c3-ps1-assembly-identity`, repository HEAD `cf36e31105196b5c22142ae2a66e31865fc6aaa7`. Nothing was run against any hospital or production database. The author ran only `sha256sum`, `grep`, `wc`, `git` and a read-only static parse of the SQL files; every hash and count below comes from such a command, or is attributed to the repository file that records it.

**Audience:** an independent security assessor (commissioned by the founder; tracker S-08 and F-19 in `docs/review/APPROVAL_TRACKER.md`) who did not write the migrations.
**Order the founder fixed:** 0024 is assessed first; 0025 is additive on the frozen 0024 and "cannot be meaningfully assessed or released ahead of it" (`docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md`, header). Companion: `INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md` (the three controls, threat model, tests).

Engineering evidence cited here (scratch PostgreSQL 15, 16, 17; the single Docker host; GitHub Actions runs 678 to 681) was produced by the authors of the code. It is **engineering evidence, not independent evidence**.

## 1. Hashes, computed now

Computed with `sha256sum` at 2026-12-03T10:42:17Z (HEAD `cf36e31`). The working tree held unrelated uncommitted edits (`clinical/admin_endpoints.py`, `clinical/data_access.py`, two tests, `.gitleaksignore`, a few docs); **none touches the files below** (`git status --short clinical/migrations clinical/migrations_rollback clinical/schema.sql` printed nothing).

| File | Lines | sha256 |
|---|---:|---|
| `clinical/migrations/0024_platform_operators_and_onboarding.sql` | 1718 | `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` |
| `clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql` | 136 | `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` |
| `clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql` | 303 | `162fb77c4de5474e92bf0e82751fe718756ea52f409c8e47a882b996b280c629` |
| `clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql` | 33 | `d8cf98709902fe80c055d3c91a43fc2cc6fedba29189e6d47f5ef6014933f878` |
| `clinical/schema.sql` | 6503 | `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88` |

Cross-checks (all by `grep` on 2026-12-03):
* The four migration and rollback hashes and the `schema.sql` hash equal lines 69, 70, 81, 82 and 103 of `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`.
* `clinical/schema.sql` stamp rows (lines 6502 and 6503): `(24, 'platform_operators_and_onboarding', '9b72fbb9...d242')` and `(25, 'platform_credential_verifier_and_onboarding_audit', '162fb77c...c629')`. The runner's checksum is SHA-256 over the file bytes with line endings normalised to LF (`docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 1, citing `clinical/migrate.py:602`), equal to `sha256sum` for an LF file.
* **Stale hash in a repository document:** `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 1 lists `clinical/schema.sql` as `dc105eef4d2beda108c4f033e747d132cdec033555186b178bfa9705bbfd752c`. That was true before 0025 changed `schema.sql`; the value above supersedes it. The 0024 migration and rollback hashes in that document equal the values above.
* Migrations 0001 to 0023 and their rollbacks were recorded as byte-identical across the 0024 work (`MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 1: "33 of 33 OK"); the hashes of 0014 to 0023 and their rollbacks are listed in `HOSPITAL_DBA_STAGING_PACKAGE.md` section 5 for the DBA. **Not re-checked against the 33-file baseline by this package's author.**
* The 0024 file was edited in place once after its first version (first hash `4729fc1c9190aa532ca16f2bab0fd63bccb22bcac9882804901bb25f94fc8ffb`, recorded in the notes section 1) because it had not been applied outside scratch; any package quoting that hash is stale.

Recompute on the frozen copy the assessor receives; that copy is authoritative:

```bash
sha256sum -c <<'EOF'
9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242  clinical/migrations/0024_platform_operators_and_onboarding.sql
790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165  clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql
162fb77c4de5474e92bf0e82751fe718756ea52f409c8e47a882b996b280c629  clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql
d8cf98709902fe80c055d3c91a43fc2cc6fedba29189e6d47f5ef6014933f878  clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql
81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88  clinical/schema.sql
EOF
```

## 2. What each migration adds

### 2.1 Migration 0024 (hospital onboarding: the operator plane, organisation profile, staff invitations)

From the migration file and `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 2 and 3:
* The sixth login role `clinical_platform` (created `NOLOGIN` if absent; `GRANT USAGE ON SCHEMA public`). A deployment gives it LOGIN and a password only if the operator plane is deployed.
* Tables: `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations`, `clinical_private.operator_binding` (five).
* 27 added columns on `organisations` (counted: the `ALTER TABLE organisations ADD COLUMN` lines 187 to 213 of the file).
* 40 `CREATE FUNCTION` statements, of which **38 are `SECURITY DEFINER`** and two are non-definer trigger functions (`organisations_maintain`, `role_assignments_no_self_approver`) (static parse; the census test says "38 from 0024 (22 platform [21 + the WP1b read-policy predicate], 5 tenant, 3 authenticator, 8 internal)").
* Triggers (named in the rollback): `trg_organisations_maintain`, `trg_sessions_org_active`, `trg_patient_sessions_org_active`, `trg_role_assignments_no_self_approver`.
* The unique index `users_org_lower_email_unique` (data preflight: `python -m clinical.migrate --preflight`; the migration refuses with 23505 if any organisation holds two accounts whose e-mail differs only in case).
* Narrowing of `clinical_web` and `clinical_worker` on `organisations` (section 5.2 below).

### 2.2 Migration 0025 (ONB-41 part B and ONB-51 part A)

From the file: 11 `CREATE FUNCTION`, all `SECURITY DEFINER` (nine granted to `clinical_platform`: `platform_initial_admin_acceptances` and the eight `platform_cred_*`; two internal helpers, `_platform_bcrypt_matches` and `_platform_equalise`, granted to nobody); one generated column `platform_operators.activation_code_set`; the revokes of section 5.3 below; the `MIGRATION-ASSERT` lines. No row is rewritten. The `audit_log` row policy is not changed.

## 3. Every definer function: 69 to 80

The census (`clinical/tests/test_verify_data11_privileges_and_bypass.py`, `EXPECTED_EXECUTE`, test `test_there_are_exactly_these_definer_functions_and_the_count_is_80`) pins the exact set and the exact `EXECUTE` grants. Its own comment gives the arithmetic: "12 from 0022, 18 from 0023 ... 1 earlier trigger function = 31; + 38 from 0024 ... = 69; + 11 from 0025 (9 platform, 2 internal) = 80".

Independent checks run for this package (read-only, on the files):
* Static parse of `clinical/schema.sql` (a script that matches `CREATE [OR REPLACE] FUNCTION ... SECURITY DEFINER`): **103 functions, 80 `SECURITY DEFINER`**.
* Static parse of `0024`: 40 functions, 38 definer. Of `0025`: 11 functions, 11 definer.
* Counts in the table below, derived from `EXPECTED_EXECUTE` with a script: 31 earlier (0021 to 0023 and before), 38 from 0024, 11 from 0025 = **80**.
* The database-side check an assessor runs: `SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosecdef;` must return 80 after 0025 (69 after 0024; the DBA runbook's stage-0024 check says 69).

Role abbreviations in the last column are the full role names (`clinical_web`, `clinical_worker`, `clinical_auth`, `clinical_app`, `clinical_retention`, `clinical_platform`). PUBLIC holds `EXECUTE` on none (the census asserts that `proacl` is non-NULL and carries no `=X` entry for each). The 38 of 0024 pin `SET search_path = pg_catalog, public, pg_temp` (DATA11 package 17.3) and the 11 of 0025 carry the same `SET` clause in the migration text (read by the author); for the earlier 31 see the DATA11 package. The census "cannot prove a body correct".

| # | Introduced by | Signature | `EXECUTE` granted to |
|---:|---|---|---|
| 1 | 0021-0023 / earlier | `_tenant_admin()` | nobody (internal / trigger) |
| 2 | 0021-0023 / earlier | `_tenant_bind(uuid,text,uuid)` | nobody (internal / trigger) |
| 3 | 0021-0023 / earlier | `auth_patient_sessions_end_login(uuid,uuid,uuid)` | clinical_auth |
| 4 | 0021-0023 / earlier | `auth_recovery_request_details(uuid,uuid,uuid)` | clinical_auth |
| 5 | 0021-0023 / earlier | `auth_role_assignments(uuid,uuid)` | clinical_auth |
| 6 | 0021-0023 / earlier | `auth_sessions_end_user(uuid,uuid,uuid)` | clinical_auth |
| 7 | 0021-0023 / earlier | `bind_retention_tenant(uuid)` | clinical_retention |
| 8 | 0021-0023 / earlier | `bind_system_tenant(uuid)` | nobody (internal / trigger) |
| 9 | 0021-0023 / earlier | `bind_tenant(bytea)` | clinical_web, clinical_worker |
| 10 | 0021-0023 / earlier | `bind_tenant_by_hash(bytea)` | clinical_web, clinical_worker |
| 11 | 0021-0023 / earlier | `bound_principal()` | clinical_web, clinical_worker |
| 12 | 0021-0023 / earlier | `bound_tenant()` | clinical_web, clinical_worker, clinical_retention |
| 13 | 0021-0023 / earlier | `call_sets_require_redaction_audit()` | nobody (internal / trigger) |
| 14 | 0021-0023 / earlier | `mint_patient_session(uuid,uuid,bytea,interval,integer,inet,text)` | clinical_auth |
| 15 | 0021-0023 / earlier | `mint_session(uuid,uuid,bytea,interval,integer,inet,text)` | clinical_auth |
| 16 | 0021-0023 / earlier | `provisioning_may_insert(uuid,text)` | clinical_app |
| 17 | 0021-0023 / earlier | `purge_tenant_binding()` | nobody (internal / trigger) |
| 18 | 0021-0023 / earlier | `retention_policy_schedule()` | clinical_retention |
| 19 | 0021-0023 / earlier | `session_end(bytea)` | clinical_web, clinical_worker |
| 20 | 0021-0023 / earlier | `session_end_by_hash(bytea)` | clinical_web, clinical_worker |
| 21 | 0021-0023 / earlier | `session_patient_by_hash(bytea)` | clinical_web, clinical_worker |
| 22 | 0021-0023 / earlier | `session_touch(bytea)` | clinical_web, clinical_worker |
| 23 | 0021-0023 / earlier | `session_touch_by_hash(bytea)` | clinical_web, clinical_worker |
| 24 | 0021-0023 / earlier | `tenant_patient_sessions_terminate_login(uuid)` | clinical_web, clinical_worker |
| 25 | 0021-0023 / earlier | `tenant_session_terminate(uuid)` | clinical_web, clinical_worker |
| 26 | 0021-0023 / earlier | `tenant_sessions_terminate_all()` | clinical_web, clinical_worker |
| 27 | 0021-0023 / earlier | `tenant_sessions_terminate_user(uuid)` | clinical_web, clinical_worker |
| 28 | 0021-0023 / earlier | `tenant_totp_enrol(uuid,text,timestamp with time zone,text[])` | clinical_web, clinical_worker |
| 29 | 0021-0023 / earlier | `worker_active_organisations()` | clinical_worker |
| 30 | 0021-0023 / earlier | `worker_job_bind(text,uuid)` | clinical_worker |
| 31 | 0021-0023 / earlier | `worker_job_end(text)` | clinical_worker |
| 32 | 0024 | `_invitation_expire_stale(uuid,text)` | nobody (internal / trigger) |
| 33 | 0024 | `_operator_bind(uuid,uuid)` | nobody (internal / trigger) |
| 34 | 0024 | `_organisation_apply_patch(uuid,jsonb,text[],text,uuid,timestamp with time zone)` | nobody (internal / trigger) |
| 35 | 0024 | `_platform_audit(uuid,uuid,text,text,text,text,text,jsonb,inet)` | nobody (internal / trigger) |
| 36 | 0024 | `_platform_operator()` | nobody (internal / trigger) |
| 37 | 0024 | `_platform_operator_admin()` | nobody (internal / trigger) |
| 38 | 0024 | `auth_invitation_activate(bytea,text,text,bigint,text[],text,inet)` | clinical_auth |
| 39 | 0024 | `auth_invitation_lookup(bytea)` | clinical_auth |
| 40 | 0024 | `auth_password_reset_complete(bytea,text,inet)` | clinical_auth |
| 41 | 0024 | `platform_audit_login_failure(uuid,text,inet)` | clinical_platform |
| 42 | 0024 | `platform_bind_session(bytea)` | clinical_platform |
| 43 | 0024 | `platform_bootstrap_create_operator(text,text,text,timestamp with time zone,text)` | clinical_platform |
| 44 | 0024 | `platform_invite_initial_administrator(uuid,text,bytea,timestamp with time zone)` | clinical_platform |
| 45 | 0024 | `platform_mint_session(uuid,bytea,interval,integer,inet,text)` | clinical_platform |
| 46 | 0024 | `platform_operator_activate(uuid,text,text,bigint,text[],inet)` | clinical_platform |
| 47 | 0024 | `platform_operator_approve(uuid)` | clinical_platform |
| 48 | 0024 | `platform_operator_change_password(text,uuid)` | clinical_platform |
| 49 | 0024 | `platform_operator_is_bound()` | clinical_platform |
| 50 | 0024 | `platform_operator_issue_activation(uuid,text,timestamp with time zone)` | clinical_platform |
| 51 | 0024 | `platform_operator_propose(text,text,text,text,timestamp with time zone)` | clinical_platform |
| 52 | 0024 | `platform_operator_recovery_approve(uuid,text,text,text,text,timestamp with time zone)` | clinical_platform |
| 53 | 0024 | `platform_operator_recovery_request(uuid,text,text,text)` | clinical_platform |
| 54 | 0024 | `platform_operator_set_disabled(uuid,boolean,text)` | clinical_platform |
| 55 | 0024 | `platform_organisation_request_reactivation(uuid,text)` | clinical_platform |
| 56 | 0024 | `platform_register_organisation(text,text,jsonb)` | clinical_platform |
| 57 | 0024 | `platform_revoke_invitation(uuid)` | clinical_platform |
| 58 | 0024 | `platform_rotate_invitation(uuid,bytea,timestamp with time zone)` | clinical_platform |
| 59 | 0024 | `platform_session_end(bytea)` | clinical_platform |
| 60 | 0024 | `platform_session_touch(bytea)` | clinical_platform |
| 61 | 0024 | `platform_set_organisation_status(uuid,text,text)` | clinical_platform |
| 62 | 0024 | `platform_update_organisation(uuid,jsonb,timestamp with time zone)` | clinical_platform |
| 63 | 0024 | `purge_operator_binding()` | nobody (internal / trigger) |
| 64 | 0024 | `sessions_require_active_organisation()` | nobody (internal / trigger) |
| 65 | 0024 | `tenant_invitation_create(text,bytea,text[],text,interval)` | clinical_web |
| 66 | 0024 | `tenant_invitation_revoke(uuid)` | clinical_web |
| 67 | 0024 | `tenant_invitation_rotate(uuid,bytea,interval)` | clinical_web |
| 68 | 0024 | `tenant_organisation_update_profile(jsonb)` | clinical_web |
| 69 | 0024 | `tenant_password_reset_invite(uuid,bytea,interval)` | clinical_web |
| 70 | 0025 | `_platform_bcrypt_matches(text,text)` | nobody (internal / trigger) |
| 71 | 0025 | `_platform_equalise(text)` | nobody (internal / trigger) |
| 72 | 0025 | `platform_cred_activation_check(text,text,timestamp with time zone)` | clinical_platform |
| 73 | 0025 | `platform_cred_bump_failure(uuid,integer,timestamp with time zone)` | clinical_platform |
| 74 | 0025 | `platform_cred_consume_backup_code(uuid,text)` | clinical_platform |
| 75 | 0025 | `platform_cred_current_password_ok(text)` | clinical_platform |
| 76 | 0025 | `platform_cred_mark_verified(uuid)` | clinical_platform |
| 77 | 0025 | `platform_cred_password_check(text,text,timestamp with time zone)` | clinical_platform |
| 78 | 0025 | `platform_cred_spend_totp_step(uuid,bigint)` | clinical_platform |
| 79 | 0025 | `platform_cred_step_up_secret(timestamp with time zone)` | clinical_platform |
| 80 | 0025 | `platform_initial_admin_acceptances(uuid,bigint,integer)` | clinical_platform |

The functions that write across tenants by design, and the reading of each, are in `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 17.3 (engineering reading, not an assessment): `platform_register_organisation`, `platform_set_organisation_status`, `platform_invite_initial_administrator`, `auth_invitation_activate`. 0025 adds none that writes across tenants; its functions read or update `platform_operators`, `platform_operator_backup_codes` or read `audit_log` / `staff_invitations` (one function).

## 4. Roles, grants, privileges, row policies (as the SQL states them)

### 4.1 Roles
Six login roles after 0024: `clinical_web`, `clinical_worker`, `clinical_auth`, `clinical_app` (INSERT-only provisioning, after 0023), `clinical_retention`, `clinical_platform` (new). `clinical_platform` holds no privilege on any clinical table (`has_table_privilege('clinical_platform','patients','SELECT')` is expected `f`, DBA runbook stage-0024 check). `python -m clinical.bootstrap` creates five of the six; **the migration creates `clinical_platform`**, and a restore from a dump does not run the migration chain, so the DBA must `CREATE ROLE clinical_platform NOLOGIN;` before `pg_restore` (notes section 5a).

### 4.2 Table and column grants of `clinical_platform` after 0024 (section 11 of the 0024 file)
* `organisations`: SELECT on every column (31 named columns including the operator-only ones).
* `audit_log`: SELECT on `log_id, org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details, ip_address` (all columns; row access is limited by policy, 4.4).
* `staff_invitations`: SELECT on a column list that omits the token hash (`token_hash` is absent from the list).
* `platform_operators`: **table-wide SELECT** and `UPDATE (failed_login_attempts, locked_until, auth_verified_at, totp_last_used_step, updated_at)`.
* `platform_operator_backup_codes`: `SELECT (code_id, operator_id, code_hash, created_at, used_at)` and `UPDATE (used_at)`.
* `schema_migrations`: SELECT (readiness).
* `EXECUTE` on the 22 `platform_*` functions of 0024.

### 4.3 What 0025 changes (the revokes, run last, after every replacement function exists)
* `REVOKE SELECT ON platform_operators FROM clinical_platform;` then `GRANT SELECT (<every column except password_hash, totp_secret, activation_code_hash>) ON platform_operators TO clinical_platform;` (the column list is built from the catalogue at run time by a `DO` block).
* `REVOKE UPDATE (failed_login_attempts, locked_until, auth_verified_at, totp_last_used_step, updated_at) ON platform_operators FROM clinical_platform;`
* `REVOKE SELECT (code_id, operator_id, code_hash, created_at, used_at) ON platform_operator_backup_codes FROM clinical_platform;` and `REVOKE UPDATE (used_at) ... FROM clinical_platform;`
* `EXECUTE` on nine new functions, `clinical_platform` only.
* Resulting `MIGRATION-ASSERT` post-conditions (top of the file): `NOT has_column_privilege('clinical_platform','platform_operators','password_hash'|'totp_secret'|'activation_code_hash','SELECT')`; `NOT has_table_privilege('clinical_platform','platform_operator_backup_codes','SELECT')`; `NOT has_column_privilege(... 'failed_login_attempts','UPDATE')`; `has_column_privilege(... 'email','SELECT')`; `EXECUTE` on the new functions.

### 4.4 Row policies (0024 section 11; 0025 changes none)
| Table | Policy | Applies to | Condition |
|---|---|---|---|
| `staff_invitations` | `tenant_bound` | `clinical_web`, `clinical_worker` | `org_id = bound_tenant()` |
| `staff_invitations` | `auth_all` | `clinical_auth` | true |
| `staff_invitations` | `tenant_bound_retention` | `clinical_retention` | `org_id = bound_tenant()` |
| `staff_invitations` | `platform_initial_administrator` | `clinical_platform`, SELECT | `purpose = 'initial_administrator'` and `platform_operator_is_bound()` |
| `organisations` | `platform_read` | `clinical_platform`, SELECT | `platform_operator_is_bound()` |
| `audit_log` | `platform_read` | `clinical_platform`, SELECT | `actor_role IN ('PlatformOperator','PlatformBootstrap')` and bound |
| `platform_operators` | `platform_all` | `clinical_platform`, ALL | `true` (kept deliberately in 0024; after 0025 the column privileges, not the policy, narrow it) |
| `platform_operator_backup_codes` | `platform_all` | `clinical_platform`, ALL | `true` (same) |
| `platform_sessions` | RLS enabled, no policy, no privilege for any role | nobody | only definer functions touch it |

### 4.5 Narrowing on `organisations` (a tightening that can break a pre-0024 application)
`REVOKE ALL ON organisations FROM clinical_web, clinical_worker`, then column-level SELECT on the non-operator columns; `clinical_web` keeps `UPDATE (disabled)`; `clinical_auth` gains `SELECT (status)`; the rollback restores table-wide SELECT, INSERT, UPDATE for the two roles (notes section 3, 6). `SELECT * FROM organisations` as `clinical_web` or `clinical_worker` fails with 42501 after 0024 (notes section 10.1; ONB-57).

## 5. Rollback and data-upgrade evidence

### 5.1 Rollback of 0025 (`...0025...rollback.sql`, 33 lines)
Order within the file: clear the per-column SELECT entries on `platform_operators` for `clinical_platform`; `GRANT SELECT ON platform_operators` (table-wide, as 0024); re-grant the five UPDATE columns and the backup-code column grants; drop the ten helper and `platform_cred_*` functions; drop the generated column `activation_code_set`; drop `platform_initial_admin_acceptances`. It touches no row. **Run it BEFORE any rollback of 0024, and roll the application back to the 0024-era platform service first or at the same time** (the 0025-era service calls functions the rollback drops; the 0024-era service reads columns the rollback restores). Rolling it back reinstates the 0024 residual (the platform role can read credential columns again). Then `DELETE FROM schema_migrations WHERE version = 25` as the runbook pattern shows.

**Defect found by the authors' own test and fixed:** the first rollback left per-column SELECT entries, so the catalogue differed from the state after 0024; the rollback now clears them first (register row ONB-41, update 2026-12-03 (2); `FINAL_RELEASE_READINESS_2026-12-03.md`, finding 3).

### 5.2 Rollback of 0024 (136 lines): DESTRUCTIVE
It drops `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and `clinical_private.operator_binding`; every operator, operator session, backup code and invitation is discarded; audit rows stay; added `organisations` columns are dropped; users and role assignments created by invitation stay; `clinical_platform` stays with privileges revoked; `clinical_web`/`clinical_worker` regain table-wide privileges on `organisations` (notes section 6, including the "what survives" table). The runbook's section 4 rollback chain lists 0024 first and **does not list a 0025 step** (the 0025 rollback must run before it; stated in the 0025 notes section 5). Take backups and exports first.

### 5.3 Tests and recorded results
| Evidence | Where | Result as recorded |
|---|---|---|
| 0025 on PG 15, 16, 17: fresh build, upgrade 0024 to 0025 with existing credential rows, rollback equals the state after 0024, re-apply reproducible | `clinical/tests/test_onb41_onb51_upgrade_rollback_with_data.py` (1 test, collected 2026-12-03); `FINAL_RELEASE_READINESS_2026-12-03.md` | `$2b$`, `$2a$`, `$2y$`, `$gs256$`, cost 12, non-ASCII keep verifying; rows byte-identical; credential rows untouched by rollback |
| 0025 behaviour and privileges | `clinical/tests/test_onb41_onb51_migration_0025.py` (55 collected 2026-12-03) | passed in the 1523-test sets below |
| Census, EXECUTE matrix, 6 roles x 80 functions | `test_verify_data11_privileges_and_bypass.py` (the file computes `6 * 80 - grants - 6 * trigger_functions` refused calls) | passed in the sets below |
| Chain and rollback for every migration, including 0024 and 0025 | `test_verify_data11_migrations_and_rollback.py` | passed in the sets below |
| Local runs, three modes x PG 15, 16, 17 | `FINAL_RELEASE_READINESS_2026-12-03.md` | 1523 passed, 1 skipped in each of the nine cells (default, bound roles, bound roles + MFA); file set named there; **not** the complete clinical suite |
| GitHub Actions | `FINAL_RELEASE_READINESS_2026-12-03.md`; `VF06_INDEPENDENT_REVIEW_PACKAGE.md` | run 678 (id 47001934361, `8ea7c27`): clinical job failed with 5 census pins that 0025 moved (6629 passed, 1 skipped); run 679 (id 47046401487, `ce2b206`): 9 of 9 green, clinical 6634 passed, 1 skipped; run 680 (id 47058835771, `22e66fd`): 9 of 9 green, same counts; run 681 (id 47072439977, `cf36e31`): gitleaks job failed on two false positives in `docs/review/evidence/onb59/publisher_metadata/facebook_esm2.json` (fixed at HEAD); **other job results of 681 are not recorded in the repository files read** |
| 0024-era records (older tree) | `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` sections 7, 10.4, 10.5 | PG 15.20/16.15/17.12 database-level runs; Docker stack validation 394 PASS, 0 FAIL on each of PG 15.20, 16.15, 17.12; backup and restore matrix across 15, 16, 17 (restore into an older major fails with `unsupported version in file header`). **These records describe the 0024-era tree. No repository document I read records a Docker campaign, restore matrix or PgBouncer run on the 0025 tree.** |

All of the above is scratch evidence from the authors. The local-run and CI figures are not re-run for this package.

## 6. How to rebuild the database (scratch, for the assessor)

Do this only on a disposable PostgreSQL. Role creation and `CLINICAL_BOOTSTRAP_DSN` rules are in `docs/review/HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` section 3.4 and `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 5.

```bash
export CLINICAL_BOOTSTRAP_DSN='postgresql://<admin>@<scratch-host>:5432/<scratch-database>'   # administrative / owner DSN, scratch only
python -m clinical.bootstrap                 # creates five of the six roles (needs the role password variables; see ENVIRONMENT_VARIABLES_AND_SECRETS.md)
psql "$CLINICAL_BOOTSTRAP_DSN" -c "CREATE ROLE clinical_platform NOLOGIN" 2>/dev/null || true   # the migration also creates it when it can
python -m clinical.migrate --status
python -m clinical.migrate --preflight      # read-only; exit 5 means a pending migration would refuse
python -m clinical.migrate --migrate        # every pending migration, each in ONE transaction; --up-to N and --only N exist for stages
python -m clinical.migrate --verify         # non-zero unless the database matches the whole set, MIGRATION-ASSERT lines included
```

Two independent routes should agree: (a) the chain 0001 to 0025 applied by the runner, and (b) a database built directly from `clinical/schema.sql`. The repository's equivalence test is `clinical/tests/test_w126m_schema_equivalence.py` (named in the readiness report's file list; `docs/CLINICAL_DEPLOYMENT.md` lines ~231 and 300 state the equivalence). A `pg_dump --schema-only` comparison of the two builds is how ONB-57's reconstruction doc checked equivalence (`docs/review/ONB57_0023_LEVEL_RECONSTRUCTION.md` section 5: it found 28 diff lines at 0023, the column position of `users.totp_last_used_step` and the order of one column-ACL block, and the same kind of difference exists at 35b0c31's own chain-versus-schema pair); expect the assessor to examine any difference at 0025 the same way. **That check was not re-run at 0025 by this package's author.**

Staged application to a database that holds data follows `docs/review/B4_STAGED_MIGRATION_PACKAGE.md` (the package covers 0014 to 0024; it does not mention 0025: `grep -n 0025 docs/review/B4_STAGED_MIGRATION_PACKAGE.md` printed nothing on 2026-12-03) and `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` (whose table does list 0025).

## 7. The 0023-level limitation (ONB-57): what cannot be claimed

* **What is unverified:** that a pre-0024 (0023-level) application image keeps working against a 0024 database (a rolling deployment or an application rollback across 0024). Register row ONB-57: NOT VERIFIED.
* **Why:** no original 0023-level application artifact exists. Migrations 0012 to 0023 and their code appear together with 0024 for the first time in commit `35b0c31`; the parent `903cade` holds migrations 0001 to 0011 only; no commit holds migrations 0012 to 0023 without 0024; no image, tarball or tree equal to the 0023-level hashes recorded on 2026-11-29 was found (`docs/review/ONB57_0023_LEVEL_RECONSTRUCTION.md` section 2, 3955 blobs, 1013 commits, 63 archives searched).
* **What exists instead:** a **derived reconstruction** (`35b0c31` with 0024 removed and its dependent edits reverted): 1366 files, manifest SHA-256 `567b739e9ba3570b3d4f3d0ac306390294db5461129f788a341aa9755ee34190` (`docs/review/evidence/onb57/MANIFEST_0023_derived.sha256`). 13 files are byte-identical to hashes recorded at 2026-11-29T05:34:49Z; **42 modified files (36 of them tests or test support) cannot be verified against any recorded hash.** It is not the original and must never be described as a release.
* **Result on the reconstruction (scratch PostgreSQL 16.15 only, no Docker):** full clinical suite 5341 passed, 2 skipped, 0 failed; against a database built from the 0024 `schema.sql`, after closing one harness gap, 711 passed, 42 failed (all catalogue, census or version pins of the 0023 state), 1 skipped; direct probes: `SELECT * FROM organisations` as `clinical_web`/`clinical_worker` allowed at 0023 and `permission denied` at 0024.
* **The reconstruction predates 0025** (base `35b0c31`; HEAD then `22e66fd`; section 7 item 7 of that file). It says nothing about a 0024-era application against a 0025 database. **For 0025 the same question applies in the other direction: the 0025 rollback section requires the 0024-era platform service to be restored at the same time. That pairing (0024-era service against a 0025 database before rollback, or the reverse) has not been exercised in any record I read.**
* **Supported rollout order stated in the repository:** migrate first, then the new application; an older application against a newer database as a rolling deployment is not supported and not verified (notes section 10.3).
* **What closes it:** the previous release's real image run against a 0024 scratch database (tracker F-40), or the founder's decision that ONB-57 stays NOT VERIFIED with the written rollout order.

## 8. Questions for the assessor

1. Reading all 80 definer function bodies (at minimum the 38 of 0024 and the 11 of 0025) in full: can any caller choose an organisation, an actor, an identifier or a statement beyond what DATA11 package 17.3 says? Can any role other than `clinical_platform` reach a `platform_*` or `platform_cred_*` function; can PUBLIC reach any?
2. Does the `EXECUTE` matrix of section 3 match `pg_proc.proacl` on a database you built, for all six roles? Is anything granted that the census does not name?
3. Are the row policies of 4.4 and the column grants of 4.2 and 4.3 the complete reach of `clinical_platform`? Can a bound operator reach tenant clinical data by any path? Can an unbound `clinical_platform` connection read anything beyond the non-secret `platform_operators` columns?
4. After 0025, can a holder of the `clinical_platform` database credential still obtain a password hash, an encrypted TOTP secret or a backup-code hash by any route (a view, a function result, an error message, a log)?
5. Is leaving `platform_all` (`USING (true)`) on `platform_operators` and `platform_operator_backup_codes` acceptable now that column privileges carry the restriction?
6. Is the destructive rollback of 0024 acceptable to the hospital given what it discards (5.2), and is a rollback of 0025 that reinstates the 0024 residual acceptable?
7. Does the binding keyed on (backend pid, transaction id) hold under the hospital's pooler mode? (PgBouncer evidence, `docs/review/PGBOUNCER_VERIFICATION.md`, predates 0024 and 0025: 1.22.0 and 1.26.1 on a database at migration 23.) Is `purge_operator_binding()` scheduled?
8. Do the 0024 narrowing of `clinical_web` and `clinical_worker` on `organisations` and the case-insensitive e-mail index have effects an assessor must test against a real 0023-level application, which this repository cannot supply (section 7)?
9. Is the application-only ONB-55 rule (proposer cannot issue the activation code) sufficient, given the frozen database function still accepts the proposer and the refusal is not audited? (Founder decision: Option A, keep.)
10. Is the use of `SECURITY DEFINER` functions owned by the migration executor (a table owner, not necessarily a superuser; notes section 5 item 4) acceptable on the hospital's database, and do ownership and `search_path` pinning hold under a managed PostgreSQL provider (not tested: notes section 0, "No managed-PostgreSQL variant")?
11. Questions 13 to 20 of `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 17.10 still apply (cross-tenant writers, R-1 growth, operator credential residual, pooler binding, compromised operator session, destructive rollback, break-glass recovery, application-level step-up). Which of them does 0025 answer, change or leave open?
12. Does the evidence suffice, or must the assessor run the Compose campaign, the restore matrix and a pooler run against the 0025 tree on their own infrastructure?

## 9. Acceptance criteria (proposed by engineering for the assessor to amend or replace; nothing here is an acceptance)

1. A signed assessment report from the named assessor covering 0024 first and then 0025, with each finding and its disposition.
2. The assessor reproduced the five hashes of section 1 on the frozen copy and recorded any difference.
3. The assessor built the database by at least one of the two routes of section 6 and confirmed 80 definer functions and the grants of section 3 from the catalogue, or recorded why not.
4. The assessor recorded their own pass counts per PostgreSQL major version for the files of section 5.3, or declined to run them.
5. For each residual (R1 as narrowed, R3, R8, ONB-55, ONB-57) the founder's recorded acceptance or rejection.
6. If changes are required, a new frozen copy with new hashes, with the changed parts re-assessed.
7. Until 1 to 5 exist, the register rows (ONB-41, ONB-51, ONB-57, ONB-60, ONB-61) are not moved by this package; status changes are the coordinator's.

## 10. Sign-off (blank; to be completed by the named role in their own hand)

| Field | Independent assessor | Founder |
|---|---|---|
| Name and role | to be completed by the independent assessor | to be completed by the founder |
| Statement of independence (did not write 0024, 0025 or the code under assessment) | to be completed by the independent assessor | n/a |
| Hashes received and recomputed | to be completed by the independent assessor | n/a |
| Report reference | to be completed by the independent assessor | n/a |
| Disposition of each residual | n/a | to be completed by the founder |
| Signature | to be completed by the independent assessor | to be completed by the founder |
| Date | to be completed by the independent assessor | to be completed by the founder |
