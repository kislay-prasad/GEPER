# Migration 0025: platform credential verifier (ONB-41) and initial-administrator audit visibility (ONB-51)

**Status: PREPARED AND TESTED ON SCRATCH POSTGRESQL ONLY. NOT APPROVED, NOT INDEPENDENTLY ASSESSED, NEVER RUN AGAINST A HOSPITAL OR PRODUCTION DATABASE.**
Founder decisions of 2026-12-02: ONB-41 Option B (full database-level credential verifier, existing bcrypt hashes preserved), ONB-51 (narrow visibility of
`invitation_accepted` for initial-administrator invitations), one coordinated migration. The founder's condition stands: **migration 0024 must be
independently assessed before 0025 is executed against any hospital or production database** (0025 is additive on the frozen 0024 and cannot be
meaningfully assessed or released ahead of it).

Files: `clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql`,
`clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql`, mirrored in `clinical/schema.sql` (stamp 25).
Application: `clinical/platform_access.py` (the 0025-era platform service). Tests: `clinical/tests/test_onb41_onb51_migration_0025.py` and the updated
`test_onb_db_*`, `test_onb_platform_*`, `test_verify_data11_migrations_and_rollback.py`.

## 1. Dependency order and what each part does

| Order | Part | Change | Depends on |
|---|---|---|---|
| 1 | A (ONB-51) | `platform_read` on `audit_log` is replaced: operator-origin rows as before, plus rows with `actor_role IS NULL`, `action = 'invitation_accepted'`, `resource_type = 'staff_invitation'` whose `resource_id` names a `staff_invitations` row of the SAME organisation with `purpose = 'initial_administrator'`; always only inside a transaction bound to an active operator | 0024 policy and `platform_operator_is_bound()` |
| 2 | B (ONB-41) | pgcrypto (already required since 0002); generated column `platform_operators.activation_code_set`; internal helpers `_platform_bcrypt_matches`, `_platform_equalise`; eight granted functions `platform_cred_*` | 0024 tables and `_platform_operator()` |
| 3 | B | LAST: the revokes (table-wide SELECT on `platform_operators` becomes a column list without `password_hash`, `totp_secret`, `activation_code_hash`; SELECT and UPDATE on `platform_operator_backup_codes`; UPDATE of the five counter columns) | every replacement function above exists (MIGRATION-ASSERT lines fail the migration otherwise) |

Parts A and B read nothing from each other. They are one migration because the founder decided one migration; the SQL keeps them in separate, labelled sections.

## 2. Least-privilege result (clinical_platform)

* Can no longer: SELECT `password_hash`, `totp_secret`, `activation_code_hash`, anything of `platform_operator_backup_codes`; UPDATE any `platform_operators` or backup-code column.
* Still can: SELECT every other `platform_operators` column (including the boolean `activation_code_set`), EXECUTE the eight `platform_cred_*` functions, and everything 0024 granted elsewhere.
* No other role executes the new functions; PUBLIC holds none (tested). The break-glass CLI runs as the database owner and is unaffected (`bootstrap_recovery` tests).

## 3. How verification works now, and what it does NOT do

* The service sends the candidate password (or activation code, or backup code) as a **bind parameter** to a definer function; bcrypt runs in the database (`crypt`).
  Exactly one bcrypt operation runs on every path (an unknown address, a locked or password-less operator, no unused backup code: `_platform_equalise` spends one operation at the cost of the stored hashes).
* The authenticator (TOTP) secret is encrypted with a key the APPLICATION holds, so the database cannot verify authenticator codes. `platform_cred_password_check` releases the **encrypted** secret only when the password verified, the operator is active and the account is not locked at the caller's clock. A stolen `clinical_platform` connection can no longer dump hashes or encrypted secrets; it can still submit guesses, which are counted toward the lockout exactly as the service's own are. This is a reduction of exposure, not its elimination.
* **The plaintext password is now a parameter of a statement the DATABASE executes.** It must never reach a log. The hospital DBA must confirm before go-live that `log_statement`, `log_min_duration_statement`, `log_min_error_statement`, `auto_explain` and `pg_stat_statements` (with parameters) do not record parameters of statements from the `clinical_platform` role.

## 4. Data preservation

No row is rewritten. One generated column (`activation_code_set`) is added to `platform_operators` (a small table). Existing hashes keep verifying (tests): `$2b$` (Python bcrypt), `$2a$`, `$2y$`, the AUTH-14 long-password form `$gs256$` (bcrypt of base64(HMAC-SHA256) under the public domain key), non-ASCII passwords, any cost (4 and 12 tested), 72-byte and over-72-byte passwords (never matched by truncation). A malformed stored value is "no match", never an error.

## 5. Rollback

`clinical/migrations_rollback/0025_...rollback.sql` restores the 0024 grants and the 0024 `platform_read` policy exactly, drops the ten functions it created (eight granted, two internal) and the generated column, and touches no other row. A test applies it on top of a fully migrated database and compares the catalogue to the state after 0024. **Roll the application back to the 0024-era platform service at the same time**, and roll 0025 back before 0024 (the reverse order). Rolling back 0025 reinstates the 0024 residual (the platform role can read the credential columns again).

**Lock-out prevention:** the runner applies 0025 in one transaction; the revokes come last; MIGRATION-ASSERT lines abort and roll back the migration if a replacement function is missing or a privilege survived. The 0025-era service needs 0025 and the 0024-era service needs 0024 only: deploy the database change and the service together, and keep the owner-run break-glass CLI available.

## 6. External approvals and checks NOT given by this work

1. Independent security assessment of 0024 (founder's pre-condition for executing 0025 anywhere real) and of 0025 itself.
2. Hospital DBA: review and execution approval of 0025 and its rollback; the parameter-logging check in section 3; pgcrypto available to the owner on the hospital's PostgreSQL (already required by 0002).
3. Hospital approval of the maintenance window and the matching application rollout (service and database change together).
4. Infrastructure: a staging run on the hospital's PostgreSQL major version (tested here on 16 only).
