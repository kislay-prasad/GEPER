# DATA-11 independent security assessment checklist (migrations 0022 and 0023, and the application cutover)

**No independent assessment has taken place.** This is the brief to give an assessor who is independent of the people who wrote the
migration. Every item says what to try, what a pass looks like, and where GEPER's own evidence is (`clinical/tests/test_stab_data11_database_authenticated_isolation.py`,
54 tests, real logins on a scratch PostgreSQL 16; the assessor should re-derive, not trust, those results). Scope: the database side of
the database side of the design (sections A to G) AND, since the founder approved Option A, the application cutover (section H): the
token cookie, the authenticator connection, the data-access layer binding per transaction, web and workers connecting as the new
roles, and migration 0023 retiring the legacy roles. The cutover is built and tested on scratch databases
(`clinical/tests/test_stab_data11_application_cutover.py`); `docs/review/DATA11_APPLICATION_CUTOVER.md` describes it.

## A. Setup
1. Build a scratch database from `clinical/schema.sql` (and separately by running the migrations 0001 to 0022); confirm the two are catalogue-equivalent.
2. Create three logins with distinct strong secrets: `clinical_web`, `clinical_worker`, `clinical_auth`. Confirm none is superuser, none has BYPASSRLS, CREATEROLE or CREATEDB, none owns any object.
3. Seed two organisations with users, patients, orders, samples, reports, sessions, audit rows.

## B. Deny by default (every organisation-scoped table)
4. As web and as worker, unbound: `SELECT` from every table with an `org_id` column. Pass: zero rows or `permission denied`, never a row. Repeat for `INSERT`, `UPDATE`, `DELETE`. GEPER evidence: `TestDeniedByDefault`.
5. List tables with an `org_id` column and compare to `pg_policies` for `tenant_bound`. Pass: the sets are equal, every table has RLS enabled, no table is missing. Add a table with an `org_id` column and confirm the next migration must cover it (the repository's coverage test fails otherwise).
6. Read the `tenant_bound` policy text. Pass: it references only `bound_tenant()`; no `current_setting`, no argument, no role name.

## C. Binding
7. Bind with a valid token, then read every table: only that organisation's rows. Write with another organisation's `org_id`: refused by policy. 
8. Try to change the binding: `set_config('clinical.org_id', ...)`, `SET ROLE`, `RESET ALL`, `SET SESSION AUTHORIZATION`, a function in the same statement, a CTE, a view, a trigger of your own (you should not be able to create one), `COPY`, prepared statements, `DO` blocks. Pass: no path yields another tenant's row.
9. Bind twice in one transaction (same token, another token). Pass: same organisation idempotent; another refused.
10. Bind, commit, query again. Pass: unbound. Open a second connection: unbound.
11. Savepoints and aborted transactions: bind, roll back to a savepoint taken before the bind, query. Pass: no residual binding that outlives the transaction. (The binding row is keyed by backend and transaction id; check behaviour with `pg_current_xact_id()` after savepoint rollback, and with PgBouncer in transaction mode.)
12. Token attacks: absent, empty, 15 bytes, 32 random bytes, a valid token of an expired, idle-expired, terminated, and disabled-user session, the session's `session_id` (readable elsewhere) presented as a token, a token of a deleted user. Pass: all refused, with the same error class and no timing oracle between "unknown" and "expired".
13. Timing: measure `bind_tenant` for unknown versus known-expired tokens. Pass: indistinguishable at the assessor's sample size (the lookup is by SHA-256 of a 256-bit token, so a hash-prefix oracle is the thing to rule out).

## D. Sessions cannot be forged
14. As web and worker: `SELECT`, `INSERT`, `UPDATE`, `DELETE` on `sessions`, `patient_sessions`, `totp_backup_codes`, `clinical_private.tenant_binding`. Pass: all `permission denied`.
15. As web and worker: `mint_session`, `mint_patient_session`, `_tenant_bind`, `purge_tenant_binding`. Pass: `permission denied for function`.
16. As web: `bind_system_tenant`. Pass: refused. As worker: allowed, only for an existing, enabled organisation.
17. As auth: mint for a user of another organisation, a disabled user, a missing user, a 31-byte hash, a 25-hour lifetime, a zero idle timeout, a reused hash. Pass: each refused. Confirm the token itself never reaches the database (inspect `pg_stat_statements`, logs, and the `sessions` row: only the SHA-256).
18. As auth: attempt direct access to the session tables and the binding table, and to `bind_tenant`. Pass: refused.
19. Think like the attacker who owns `clinical_auth`: what is the blast radius? Expected answer: it can mint a session for any active user, so it must be small, separately deployed, separately credentialed, monitored, and its minting audited. Confirm there is an audit trail for every mint (there is none in the migration itself; the authenticator must write one).
20. Think like the attacker who owns `clinical_web`: expected answer: it can use only tokens it has seen (live traffic), and can read and write the bound organisation's rows and nothing else. Confirm it cannot read password hashes or TOTP secrets.

## E. Privilege escalation and definer functions
21. Review every `SECURITY DEFINER` function (`bind_tenant`, `bind_system_tenant`, `bound_tenant`, `_tenant_bind`, `session_touch`, `session_end`, `mint_session`, `mint_patient_session`, `purge_tenant_binding`, and the earlier `call_sets_require_redaction_audit`): pinned `search_path`, schema-qualified references, no dynamic SQL, no caller-controlled identifier, `EXECUTE` revoked from PUBLIC, owner is the migration role and not a superuser used for anything else.
22. Search-path and operator hijack: as web, create objects in any schema you can write to and call each definer function. Pass: nothing of yours is resolved.
23. DDL: web attempts `CREATE TABLE`, `CREATE FUNCTION`, `ALTER POLICY`, `ALTER TABLE ... DISABLE ROW LEVEL SECURITY`, `CREATE EXTENSION`, `GRANT`. Pass: all refused.
24. Large objects, `COPY ... PROGRAM`, `pg_read_server_files`, `dblink`/`postgres_fdw` if installed: confirm none of the new roles can reach them.
25. Role membership: `\du+`; confirm no new role is a member of `clinical_app`, `clinical_retention` or any other (policies apply to members of a role, so membership would silently add the legacy permissive policy).

## F. Legacy and cutover
26. (Superseded by migration 0023.) After 0023 the legacy `clinical_app` has INSERT only on four tables and no policy on any other; `clinical_retention` has one bound policy. Confirm with `\dp`, `pg_policies` and a real login that neither can read or change a tenant row, and that `legacy_app`, `legacy_retention`, `org_isolation*` and `retention_*` no longer exist.
27. Rollback: run `0022_...rollback.sql` on a scratch database and compare the catalogue with its state after 0021 (GEPER evidence: `test_the_rollback_restores_the_state_after_0021_and_the_migration_can_be_applied_again`).
28. Performance: the policies use an initplan (`(SELECT bound_tenant())`); measure the cost on production-sized tables with representative queries, and the growth and purge of `clinical_private.tenant_binding`.

## G. Residual risks the assessor should confirm are accepted by the founder
* A compromised authenticator can mint a session for any user. A compromised web process can use tokens it has seen. The worker may bind any organisation by design.
* The database cannot defend against someone with the migration (owner) credentials, the bootstrap role, or a superuser.
* Time of check to time of use between binding and use is bounded by the transaction; long transactions hold a binding.
* Organisations with no live session have no reachable rows for the web role, which is intended; operational tooling (support, reporting) needs its own audited path.
* Not covered: network and TLS, backups, the PostgreSQL superuser, application-level authorisation (role gates), and the model-artifact integrity work.

## H. The application cutover (migration 0023 and the application release)
29. **Tokens.** Log in through the real HTTP application. The cookie must be 43 URL-safe characters (256 bits), `HttpOnly; Secure; SameSite=Strict`, and must not equal any column of the `sessions` row; the row holds only `sha256(token)`. Search `sessions`, `audit_log`, application logs and the PostgreSQL log for the token text and its hex: absent. (GEPER evidence: `TestLogin`, `TestTheHttpSurface`.) Try: the row's `session_id` and any UUID as a cookie or bearer value, a one-character change, a truncated or padded token, a token with trailing bits set.
30. **Authenticator separation.** The API holds two DSNs. Confirm `clinical_auth` cannot read or write `sessions`, cannot call `bind_tenant`, and cannot read samples, reports, vcfs or orders; and that `clinical_web` and `clinical_worker` cannot call `mint_session`, `mint_patient_session` or read a password hash or TOTP secret by any route (`SELECT u FROM users u`, `SELECT users`, `row_to_json`, joins, views, `COPY`).
31. **Binding per transaction.** On a pooled connection serve tenant A then tenant B and an unauthenticated request; after each, `SELECT public.bound_tenant()` is NULL and the next transaction sees nothing it did not bind. Kill a request mid-transaction (client disconnect, exception, `pg_terminate_backend`) and confirm no binding or write survives.
32. **Fail closed.** Revoke a session while a request that validated it is in flight; the next statement-bearing call must be refused. Remove the web DSN: the service must refuse requests and `/readyz` must say which DSN is missing; it must not fall back to a shared DSN.
33. **System principal.** Confirm `_create_system_session` writes no `sessions` row and its marker object is refused by every request-path dependency, and by `clinical_web` at the database (`bind_system_tenant` is not executable by it).
34. **Administrator functions.** `tenant_session_terminate`, `tenant_sessions_terminate_user`, `tenant_patient_sessions_terminate_login`, `tenant_sessions_terminate_all`, `tenant_totp_enrol`: each must refuse an unbound call, a patient-bound call, a staff user without a live Administrator assignment, and must never touch another organisation's rows or name another actor. Review their source (`SECURITY DEFINER`, pinned `search_path`, no dynamic SQL).
35. **Retention.** `clinical_retention` unbound sees nothing; bound to A it changes only A's tombstone columns and cannot rebind to B in the same transaction; `retention_policy_schedule()` and `worker_active_organisations()` return configuration only.
36. **Legacy role.** `clinical_app` can INSERT into `organisations`, `users`, `role_assignments`, `audit_log` and nothing else (no SELECT, UPDATE, DELETE, no function execution). Decide whether an INSERT-only provisioning credential is acceptable or should be replaced by a definer function. (Verification round V1: with `WITH CHECK (true)` it could add an Administrator and an enrolment-code hash to ANY existing organisation and take it over; its `users` / `role_assignments` inserts are now admitted only for an organisation that has none yet, through `provisioning_may_insert`; it can still create organisations and write audit rows for any organisation. See `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`.)
37. **Rollback.** Run `0023_...rollback.sql` and then `0022_...rollback.sql` on a scratch database; the catalogue must equal the state after 0021 (GEPER evidence: `test_each_rollback_restores_the_state_before_its_migration_and_each_migration_can_be_applied_again`). Confirm the 0023 rollback restores `clinical_app` exactly from `clinical_private.legacy_app_grants` and re-opens the legacy bypass.
38. **Migration history.** `--verify` is clean after 0023; with 0023 not recorded, the two superseded 0017 and 0021 post-conditions are still evaluated (`SUPERSEDED_POST_CONDITIONS` in `clinical/migrate.py`).
39. **Not run here, must be run by the assessor:** the Docker Compose stack and image build with the new secrets and DSNs; PostgreSQL 15 and 17; a load test with the policies' initplan on production-sized tables; network-level controls and TLS termination in front of the cookie; the log configuration (`log_statement`, `log_parameter_max_length`) on the real server.

## I. Residual risks added by the cutover (founder to accept or reject)
* `clinical_auth` holds `UPDATE` on `users` and `patient_logins` (lockout counters, TOTP replay step, backup codes) and can mint for any active user: it is the highest-value credential after the owner's.
* The token is a bind parameter in `bind_tenant(token)`; any server-side parameter logging would record live credentials.
* One session row per login; no limit on concurrent sessions per user; idle timeout is 30 minutes and absolute 24 hours (unchanged policy); there is no CSRF defence beyond `SameSite=Strict` (unchanged).
* Bound-session timestamps come from the database clock; the application's injected clock is no longer consulted for them.
* Existing users are logged out at cutover.

## J. Closure of the residual risks (2026-11-29): what the assessor should verify

Design and evidence: `docs/review/DATA11_APPLICATION_CUTOVER.md` section 8; tests `clinical/tests/test_closure_data11_residual_risks.py`.

* **Session minting.** Confirm `mint_session` / `mint_patient_session` require a fresh, single-use `auth_verified_at` for exactly the target user, refuse inactive, locked and system accounts, enforce the per-user and global caps, and always write the `session_minted` audit row. Confirm that `clinical_web` and `clinical_worker` cannot read or write `auth_verified_at`. Accept or reject: a compromised authenticator can still mint for an active, unlocked, non-system user (the database does not hold the password).
* **Worker binding.** Confirm `clinical_worker` has no `EXECUTE` on `bind_system_tenant` and binds only through `worker_job_bind`; a job key cannot be rebound to another organisation; ended jobs and disabled organisations are refused. Accept or reject: a fully compromised worker can register a new job for any organisation.
* **Parameter logging.** Confirm the application sends only `sha256(token)` to `bind_tenant_by_hash`, `session_touch_by_hash`, `session_end_by_hash`, `session_patient_by_hash`, and that no log, exception text or response carries a raw token. Check the production logging settings (`log_statement`, `log_parameter_max_length`, `pg_stat_statements`) and who can read the logs.
* **`purge_tenant_binding()`.** Confirm the DBA schedules `python -m clinical.maintenance purge-bindings` daily and alerts on `python -m clinical.maintenance status` (exit 1).
* New credential-lifecycle and second-factor switches (AUTH-14/15) and the other items in `docs/review/CLOSURE_SPRINT_2026-11-29.md` section 4 are founder decisions, not assessor findings.

## K. Mandatory second factor and withdrawn reports (2026-11-28): what the assessor should verify

* **Mandatory second factor (AUTH-15).** Confirm there is no setting, environment variable or role list that disables it (`clinical.data_access._STAFF_MFA_MANDATORY` is a constant, read by no environment); that `login`, `session_valid` (staff, both modes) and the role gates refuse an account with no enrolled factor; that system accounts are the only exemption; that the first enrolment needs the password AND an Administrator-issued one-time code, opens a session only after the first authenticator code, and cannot be used on an enrolled account; that an Administrator cannot enrol or see another person's secret; that recovery needs two different Administrators. Confirm `clinical_web` and `clinical_worker` cannot read `mfa_enrolment_code_hash`, `mfa_recovery_requested_by/at`. Accept or reject the stated limits: the database cannot verify a TOTP code, so a compromised authenticator can mint for an enrolled user; an Administrator who creates an account and issues its code could enrol first; an organisation with one Administrator cannot recover an Administrator's factor (break-glass by the DBA, not implemented).
* **Withdrawn reports (DATA-16, RPT-19).** Confirm a retracted or tombstoned report is never served to a patient by any route (list, detail, trend, tests, genome), that the notice carries no clinical content, that nothing historical is rewritten, and that access to a withdrawn report is audited.

## L. Migration 0024 and the platform plane (added 2026-11-29; NOT part of the checklist this brief was written for)

Items A to K were written for 0022 and 0023 and the cutover. **Migration 0024 came after them, has had no independent assessment, and is outside the frozen package**; the extra scope below is listed so that an assessor who is also asked about 0024 knows
where to look. The reach, the definer-function list, the pins that moved and the evidence limits are in `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` **section 17**; the DBA notes are `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md`.

* **Sixth role.** Confirm `clinical_platform` holds no privilege on any clinical table, is not superuser or BYPASSRLS, owns nothing, and can execute exactly its 22 `platform_*` functions. Confirm its reads of `organisations`, `audit_log` and `staff_invitations` return zero rows unless an active operator is bound to the transaction (`platform_operator_is_bound()`).
* **The four cross-tenant-writing definer functions** (`platform_register_organisation`, `platform_set_organisation_status`, `platform_invite_initial_administrator`, `auth_invitation_activate`), read in full with the R-7 questions of the package (who chooses the organisation, the actor, an identifier; any dynamic SQL; what a caller can write outside the intended organisation).
* **`clinical_auth`'s three new EXECUTEs** (`auth_invitation_lookup`, `auth_invitation_activate`, `auth_password_reset_complete`): does `auth_invitation_activate` widen what a compromised authenticator can do beyond risk R-1 (it can now create the first account of an organisation that has a pending invitation, given the invitation token)?
* **Narrowing on `organisations`.** Confirm `clinical_web` and `clinical_worker` hold no INSERT, no table-wide SELECT or UPDATE and cannot read the operator-only columns; `clinical_web` has `UPDATE (disabled)` only.
* **The documented residual.** Confirm that `platform_operators` and `platform_operator_backup_codes` are readable by `clinical_platform` without a binding, and decide whether it is acceptable (the credential check would have to move into the database).
* **Operator sessions** are a second session kind (`platform_sessions`, `clinical_private.operator_binding`): confirm they cannot be used on the tenant plane and that the binding is keyed on (backend pid, transaction id).
