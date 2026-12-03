# DATA-11 package for an independent security assessor (migrations 0022 and 0023, and the application cutover)

> **UPDATE 2026-11-29 (migration 0024).** This package was frozen for **0022 and 0023** and they stay frozen: **0001 to 0023 are byte-identical** (section 8c). **Migration 0024 (hospital onboarding: a sixth role, the platform plane, staff invitations) came after
> the assessment package was prepared. It is NEW and has NOT been independently assessed; no hospital DBA has reviewed it.** Everything in sections 1 to 16 describes the state at 0023 and is **historical for its counts** ("five roles", "40 organisation-scoped tables",
> "31 definer functions", "23 migrations": after 0024 they are **six, 41, 69 and 24**). What 0024 adds, which pins moved and why, and the evidence limits are in the clearly delimited **section 17** at the end; the hashes of the 0024 files are in sections 8 and 8b.
> Nothing in section 17 is an assessment: it is the engineering side's own reading and scratch-database results, to be re-derived, not trusted.
>
> **FINAL FREEZE UPDATE 2026-11-29 (section 17.11).** After the first 0024 write-up the engineering side changed application code, Compose and CI (not the database): an application-level step-up for Administrator grants and password-reset invitation resends, a **new break-glass bootstrap-code recovery that uses the owner credential**, response-header and no-echo hardening, and an explicit-id CI exclusion. **Migrations 0001 to 0024, all rollbacks and `clinical/schema.sql` are byte-identical to what section 17 describes (0024 `9b72fbb9...d242`, section 8 and 8c).** The hash tables of sections 8, 8a, 8b and 16 were re-measured after those changes; the final verification numbers are in 17.11 (e). **The break-glass recovery is new privileged surface that no assessor has seen** (question 19 of 17.10).

**NO INDEPENDENT ASSESSMENT HAS OCCURRED, AND NOTHING IN THIS DOCUMENT IS ONE.** This package was written by the engineering side
(an automated verification worker on the same repository) to give an assessor everything needed to repeat, challenge and extend the
engineering evidence. Every result of sections 1 to 16 was produced on a **scratch PostgreSQL 16.15 cluster with real login roles** (the verification set also on 15.20 and 17.12); nothing was run on a
hospital or production database, no hospital DBA has approved anything, and a real
transaction pooler, TLS and the network path were **not** exercised. (When sections 1 to 16 were written the Docker Compose stack had also not been exercised; it **has** since been run for the final tree, on scratch data only, 17.9 and 17.11 (e): that does not change the statement about the hospital's own network, proxy, TLS and pooler.) Test passes are the author-side evidence an assessor should
re-derive, not trust. Hospital-DBA matters (backup, execution, rollback windows, roles, passwords, scheduling) are **not** repeated here:
see `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` and the DBA checklist written alongside it.

Date of the measurements: 2026-11-28 (first writing) and **2026-11-29 (second round, section 12: B11 whole-suite run under the bound roles, VF-14 authenticator minimisation, PostgreSQL 15 / 16 / 17 runs)**. Branch `c3-ps1-assembly-identity`, working tree with uncommitted migrations 0012 to 0024 (0024 is section 17). The package was revised by the engineering side (worker W5); it is still **not** an independent assessment and the lead re-computes the SHA-256 table of section 8 at the freeze. (Third round, **final freeze**, 2026-11-29: section 17.11; the hash tables were re-measured by script after the last code and Compose changes.)

---------------------------------------------------------------------------------------------------------------------------------------

## 1. Scope

In scope: the tenant-isolation architecture added by migration **0022** (database-authenticated sessions, per-transaction tenant binding, row
level security on every organisation-scoped table, three new roles) and **0023** (application cutover: tenant-bound session administration,
retirement of `clinical_app`, per-organisation binding of `clinical_retention`, worker job registry), plus the application code that uses
them (`clinical/session_tokens.py`, `clinical/tenancy.py`, `clinical/data_access.py` binding and authentication paths,
`clinical/auth_endpoints.py`, `clinical/credential_endpoints.py`, `clinical/endpoints.py`, `clinical/maintenance.py`,
`clinical/provision.py`).

Also covered by the same evidence set: the credential lifecycle (register AUTH-14: change, reset, unlock, staff creation, session ending) and
the response-header question (register AUTH-11).

Out of scope for the engineering evidence (listed in section 10): network and TLS, backups, the PostgreSQL superuser and the migration
(owner) role, application-level role gates beyond what the HTTP census touches, model-artefact integrity, clinical correctness.

## 2. Architecture in one page

*(State at 0022/0023. After 0024: six roles, 41 organisation-scoped tables, 69 definer functions, 24 migrations; section 17.)*

**Roles** (cluster-level, created `NOLOGIN` by the migrations, given `LOGIN` and a password by the DBA / `python -m clinical.bootstrap`):

| Role | Used by | Reach after 0023 |
|---|---|---|
| `clinical_web` | every API route except login | EXECUTE `bind_tenant*`, session touch/end, tenant-bound administrator functions; table privileges of the old application role minus the credential tables and secret columns; row access only for the bound organisation |
| `clinical_worker` | the two background workers | same table reach as web; binds an organisation only through `worker_job_bind(job, org)` and lists organisations through `worker_active_organisations()` |
| `clinical_auth` | the two login routes and the credential routes | **after VF-14:** column-level SELECT (16 columns) and UPDATE (14) on `users`, SELECT (9) / UPDATE (7) on `patient_logins`, SELECT/INSERT/UPDATE on named `totp_backup_codes` columns, SELECT `org_id, name, disabled` on `organisations`, INSERT only on `audit_log`; **no** privilege on `patients` or `role_assignments`, no SELECT on `audit_log`; EXECUTE `mint_session`, `mint_patient_session`, `auth_sessions_end_user`, `auth_patient_sessions_end_login`, `auth_role_assignments`, `auth_recovery_request_details`; not tenant-bound (policy `auth_all`: its reach is exactly these grants) |
| `clinical_retention` | the retention purge library (no scheduler shipped) | tombstone-column UPDATE; one organisation per transaction through `bind_retention_tenant` |
| `clinical_app` (legacy) | operator provisioning CLI only | INSERT on `organisations`, `users`, `role_assignments`, `audit_log` (users and role assignments only for an organisation that has none yet); SELECT on `schema_migrations` (measured, not in the earlier prose of the cutover document) |

**Tables**: 40 base tables in schema `public` carry an `org_id` column (derived from the catalogue, not a list), every one with row-level
security enabled and exactly these policies: `tenant_bound` (web, worker), `tenant_bound_retention` (retention), `auth_all` (authenticator,
`USING (true)`: its reach is its table privileges), plus `provision_insert` (INSERT, `WITH CHECK (true)`) on `organisations`, `users`,
`role_assignments`, `audit_log` for `clinical_app`. The tenant policies read only `(SELECT public.bound_tenant())`. Private schema
`clinical_private` (no application role has USAGE): `tenant_binding`, `worker_jobs`, `legacy_app_grants`. One further public table without
`org_id`: `schema_migrations`.

**Functions**: 31 `SECURITY DEFINER` functions (12 from 0022, 18 from 0023 including `provisioning_may_insert` (R-7 fix) and the two VF-14 functions `auth_role_assignments` and `auth_recovery_request_details`, 1 earlier trigger function). Each pins `search_path = pg_catalog, public, pg_temp`, builds no dynamic SQL, and qualifies what it touches. The exact
EXECUTE matrix is asserted in `test_verify_data11_privileges_and_bypass.py::TestTheExecuteMatrixIsExact`; PUBLIC holds none. They are owned
by the migration role (a superuser in the scratch cluster), which bypasses row-level security: that is by design and is the assessor's
largest trust assumption (section 4).

**Token flow** (login). The authenticator (`clinical_auth`) verifies the password and second factor in the application; it writes the
single-use mark `users.auth_verified_at = now()`; it calls `mint_session(user, org, sha256(token), lifetime, idle, ip, ua)`. The function
refuses unless the user exists in that organisation, is not disabled, locked or a system account, the mark is 60 seconds old at most (and not
in the future), fewer than 50 live sessions exist for the user and fewer than 600 sessions were minted in the last minute; it consumes the
mark, inserts the `sessions` row (hash only), and writes the `session_minted` audit row itself. The browser receives the 43-character
URL-safe token in an `HttpOnly; Secure; SameSite=Strict` cookie. Only `sha256(token)` is stored and only the hash is sent to the database
afterwards.

**Binding flow** (every request). In each transaction the data-access layer calls `bind_tenant_by_hash(sha256(token))`. The function finds a
live session (not terminated, inside absolute and idle limits, on the database clock), writes `(pg_backend_pid(), pg_current_xact_id()) ->
(org, kind, principal)` to `clinical_private.tenant_binding` (a binding is therefore transaction-scoped and backend-scoped; the binder
removes its own backend's finished rows in-band; `purge_tenant_binding()` is the DBA's housekeeping for dead backends) and returns the
organisation, principal and session id, which the application compares with what its session object claims, failing closed. Row-level
security compares `org_id` with `bound_tenant()`. A second bind to another organisation in the same transaction is refused. Workers bind
through `worker_job_bind(job_key, org)` (a job belongs to one organisation forever; ended jobs and disabled organisations are refused; first
bind audited as `worker_job_started`); retention through `bind_retention_tenant(org)`.

## 3. Findings of this verification round (fixed, and fixed-in-place because 0022/0023 are applied nowhere)

| # | Severity | Finding | Fix | Evidence |
|---|---|---|---|---|
| F-1 | Low (invariant violated; no demonstrated escalation by itself) | `clinical_web` and `clinical_worker` could **write** `patient_logins.auth_verified_at`, the authenticator's single-use mark. They inherited a table-wide UPDATE on `patient_logins`, which silently covers a column added later. (On `users` the UPDATE was column-scoped by 0021, so it was closed.) The cutover document said web and worker cannot read or write the mark. They cannot mint, so the mark alone opens nothing. | 0022 replaces the table-wide UPDATE by a column-level UPDATE on every column except the mark; two post-conditions added. Checksum of 0022 changed (new value in section 8); 0022 was applied nowhere. | `test_verify_data11_sessions_and_authenticator.py::TestTheMarkAndTheMintingGate::test_web_and_worker_cannot_mint_set_or_read_the_mark...` and `test_verify_data11_privileges_and_bypass.py::...secret_columns...` failed before the change and pass after; one existing test updated with a comment (`test_stab_data11_application_cutover.py::TestTheNewRolesHoldWhatTheLegacyRoleHeld`) |
| F-2 | Medium (availability of a clinical workflow under the production roles; fails closed) | `SELECT ... FOR UPDATE` needs UPDATE privilege. `report_retractions` and `retraction_notifications` are append-only for the request role, yet three routes (retraction review assignment, review completion, notification events) locked those rows with `FOR UPDATE`: **every such request answered HTTP 500** under the bound roles. All earlier tests ran as the database owner. | the three sites take a transaction advisory lock keyed on the row (no table privilege) and then read it | `test_verify_data11_bound_role_functional.py` (static census of every locking clause against the roles' privileges; dynamic proof as `clinical_web`; serialisation test); the 500 was observed from the real HTTP census before the change |
| F-3 | **High (privilege escalation by a retired credential)** | the INSERT-only provisioning credential could become an Administrator of any existing organisation (section 4a). The cutover document said it "cannot read or change any tenant's data". | 0023: `users` and `role_assignments` INSERT policies for `clinical_app` admit a row only for an organisation that has no users / no assignments yet, through the definer function `provisioning_may_insert(uuid, text)` (executable by `clinical_app` only; rollback drops it); the checksum of 0023 changed; the function pin list (29 then, 31 now), the runbook, the cutover document and checklist item 36 updated | `test_verify_data11_provisioning_reach.py` (attack refused; negative control with the check removed succeeds; legitimate provisioning works; the second user of a new organisation is refused) |
| F-4 | Informational | Rollback of 0022 leaves an explicit owner entry (`postgres=rwU/postgres`) as the ACL of three identity sequences instead of a NULL ACL. Same privilege set. | none; the catalogue comparison treats NULL as the default ACL | `test_verify_data11_migrations_and_rollback.py` |
| F-5 | Informational | `clinical_app` keeps `SELECT` on `schema_migrations` (versions, names, checksums), which the cutover prose omits. | none | `TestTheLegacyRoleAfter0023` |

**Round 2 (2026-11-29, B11 / VF-14): found by running the existing clinical suite under the restricted roles.** All fail closed (no cross-tenant disclosure); all were invisible to the owner-connection suite.

| # | Severity | Finding | Fix | Evidence |
|---|---|---|---|---|
| F-6 | **High (a core clinical workflow refused under the production roles)** | The role gates read roles through the public `@transactional` `get_user_roles`, which COMMITS when it is the outermost transactional call, as it is inside the gate-and-delegate wrappers `approve_report`, `release_report`, `record_disagreement_claim`. The commit ended the tenant-bound transaction; the rest of the call ran unbound, row-level security hid the report and the roles, and a legitimate Approver was refused: HTTP **403** on `/review/reports/{id}/approval` and `/release`, **404** on `/disagreement`. Seen as 33 + ~100 failures in the bound-role run. | `_user_roles_rows` (same query, no transaction boundary) used by every internal gate; the audit decorator binds at the start of every transaction it opens | `test_b11_bound_role_regressions.py::TestAGateThatCommitsMustNotDropTheTenantBinding` (a connection wrapper asks `bound_tenant()` before every statement: none unbound; negative control with the old gate shows an unbound `release_events` read) |
| F-7 | Medium (reads answer "nothing"; fail closed) | `@auditable(auditable=False)` returned the function without binding the tenant: `get_patient`, `get_order`, `get_consent`, `get_sample`, `check_order_data`, `list_legal_holds`, `get_final_report_record`, `list_retraction_notifications`, `get_report_review_history`, `verify_presented_artifacts`, ... (26 public methods) reached the database unbound as the outermost call. Routes that call them (`/review/legal-holds`, `/final-report-record`, `/retraction-notifications`, review history) therefore answered empty / 404 for every caller. | the decorator binds when it is the outermost call and nothing nested will; a bound read ends its own transaction | same file, `TestNonAuditedReadsBindTheirOwnTenant`; HTTP census: 88 of 93 operations answered 2xx under the bound roles in the suite run |
| F-8 | Medium (availability of the background worker) | `_create_system_session` left the organisation binding in an open transaction; the NEXT organisation on the same worker connection was refused (`this transaction is already bound to another organisation`) whenever the pass for the first ended without a committing call. | the provisioning step commits | `test_b11_worker_and_compromised_credentials.py::TestTheRealWorkerLoopServesBothOrganisations`; `test_clinical_domain.py::test_system_principal_one_per_org` under the option |
| F-9 | Medium (blast radius of the authenticator) | The authenticator could read `patients` and `audit_log` and write `disabled`, `is_system_account` of every organisation (VF-14, V1 trial revoke). | grants reduced to the statements the flows send (column-level); two narrow definer functions for the two cross-tenant reads that remained; migrations 0022 / 0023 edited in place (applied nowhere), `schema.sql` stamps regenerated | exact privilege matrix in `test_verify_data11_tenant_matrix.py`; every authentication flow of the suite re-run under the bound roles |

## 4. Trust boundaries, and the residual / accepted risks (explicit; none of these is a pass)

Trust assumed and **not** defended by this design: the PostgreSQL superuser; the migration/owner role (it owns the definer functions and
bypasses RLS, and can read `clinical_private`); the host and the backup path; the application image; TLS termination.

| # | Residual risk | What a holder of the credential can do (measured) | Detection / mitigation today | Decision needed |
|---|---|---|---|---|
| R-1 | **Compromised authenticator (`clinical_auth`)** | Mark and mint a session for **any active, unlocked, non-system user of any organisation**, one at a time, up to 50 live sessions per user and 600 mints a minute overall; then use it through `clinical_web` as that user. The database holds no password and cannot verify one or a TOTP code. It can also read every organisation's credential columns of `users` and `patient_logins` (hashes; encrypted TOTP secrets) and update the credential / lockout / enrolment columns (password hashes, `locked_until`, the factor, the enrolment code). **After VF-14 (2026-11-29) it can NOT** read `patients`, `audit_log` or `role_assignments` (it asks `auth_role_assignments` about one named user and `auth_recovery_request_details` for one recorded attestation), and cannot write `email`, `org_id`, `disabled`, `is_system_account`, `full_name`, `registration_number`, `hospital`. What remains is the accepted risk: it verifies every organisation's passwords, so it reads their hashes. It cannot read clinical tables, `sessions`, `patient_sessions`, the binding table; cannot bind a tenant; cannot insert a session directly; cannot change an `org_id` (trigger on `users`, composite foreign key on `patient_logins`). Its audit INSERT is not tenant-checked. **After migration 0024 (2026-11-29; NOT assessed, section 17.4):** it gained EXECUTE on three further definer functions, `auth_invitation_lookup`, `auth_invitation_activate` and `auth_password_reset_complete`. It can now, if it supplies the SHA-256 of a **valid, pending, unexpired invitation token**, activate that invitation: create the invited account in the invitation's organisation with the invitation's roles (for an initial-administrator invitation: the first Administrator of an organisation that has none), or complete a password reset for the one account the reset invitation names. It cannot enumerate invitations (no table privilege on `staff_invitations`; `auth_invitation_lookup` answers only for one valid hash), cannot create or re-send one, cannot choose the organisation or the roles (they come from the invitation row), and `auth_invitation_activate` refuses an initial-administrator invitation for an organisation that already has an active Administrator. So R-1 grows by "a holder of a valid invitation hash can complete its activation", a bearer property comparable to R-3, not by any new read. It also gained `SELECT (status)` on `organisations`. | the database-written `session_minted` audit rows (unskippable); the 600/min cap bounds the rate | Accept, or fund a database-side credential check (pgcrypto/SCRAM) and/or a separate small monitored authenticator process |
| R-2 | **Compromised worker (`clinical_worker`)** | Start a **new** job for any active organisation and read/write that organisation's rows while bound (one organisation per transaction); end any job (`worker_job_end` has no ownership check). The registry stops mistakes and replays, not a malicious worker. | `worker_job_started` audit rows | Accept, or add an intake role that registers jobs (architecture change) |
| R-3 | **Token hash is a bearer at SQL level** | `bind_tenant_by_hash` binds for whoever supplies a stored hash: a hash in `sessions`, a log, `pg_stat_statements` or a backup is a usable credential **for someone who can already call the database as web/worker**. Over HTTP a hash presented as a cookie fails (tested). With `log_statement='all'` the server log also contains the bcrypt password hashes and encrypted TOTP secrets of every credential write (measured). | keep database logs access-controlled; never enable `log_statement='all'` or parameter logging in production | Accept |
| R-4 | **Minting does not verify the second factor** | follows from R-1 | AUTH-15 flows are application-side | same as R-1 |
| R-5 | **Administrator-issued enrolment code** | An Administrator who issues a first-factor enrolment code for a new account could enrol their own authenticator before the person does; a hand-over password must be replaced at enrolment, and the audit trail records issuer and enrolment | audit; two-custodian recovery for enrolled accounts is application-enforced | Founder confirmation of the AUTH-15 design |
| R-6 | **The older test suite pins the staff second-factor policy and the tenant mode off** | about 4,900 earlier tests ran as the owner in legacy mode. **Reduced by B11 (section 12): the whole clinical suite now also runs with every data-access call under the restricted roles (opt-in `CLINICAL_TEST_BOUND_ROLES=1`)**; what that run still does not do (SET ROLE on one connection instead of a login per role in the DAO-level mechanism; MFA pinned off in the mass run; exemptions with reasons) is in `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md`. The production state with real logins and a real second factor is exercised by `test_b11_http_real_login_bound_roles.py` and the cutover/verify suites | structural tests pin where the pin lives; the coverage document pins the classification | Assessor to judge |
| R-7 | **Provisioning credential reach (`clinical_app`)** | **Fixed in this round (finding F-3 below); what remains:** it can create organisations of its own and write audit rows for ANY organisation (it cannot read, alter or delete anything). Before the fix it could add a user, an Administrator assignment and a one-time enrolment-code hash to any EXISTING organisation and become its Administrator (section 4a). | the CLI records an operating context; the database does not enforce who runs it | Founder/DBA: whether a credential that can forge audit rows for any organisation is acceptable, or provisioning becomes one definer function |
| R-8 | **Bound web is tenant isolation, not least privilege per request** | a compromised `clinical_web` bound to organisation A can read/write all of A's rows it has grants on, including `role_assignments` (grant itself roles in A) and `organisations` (UPDATE, table-wide) | nothing at database level | Accept; application gates are outside this package |
| R-9 | **Binding table housekeeping** | rows of dead backends accumulate until `purge_tenant_binding()` runs (DBA, daily); a stale row cannot bind anything | `python -m clinical.maintenance status` | DBA scheduling |
| R-10 | **Password policy and reset flow (AUTH-14)** | any non-empty password up to 72 bytes is accepted, including one character and "password"; `password_reset_required` is recorded but not enforced; no user-initiated e-mail reset; reset is two transactions (password first, then sessions) so a failure between them leaves old sessions alive with the new password in force | route performs both steps; repeat is safe | Founder decisions D-08/D-09 |
| R-11 | **Response headers (AUTH-11)** | the application sets none of `Cache-Control`, `X-Content-Type-Options`, `Strict-Transport-Security`, `X-Frame-Options` on any response measured (every operation, errors included, and the responses that carry the one-time enrolment code, TOTP secret and backup codes), except `Cache-Control: no-store` on the final-report download (RPT-01); by founder decision the hospital reverse proxy must set them. **Final-freeze update (17.11 (c)): the application now also sets `Cache-Control: no-store` (only that header) on the tenant routes that take or return a one-time token, on every platform-plane response including its error answers, and on the 422 of the routers that use the no-echo route class; the other three headers stay the proxy's job** | `docs/DEPLOYMENT_SECURITY_HEADERS.md`; nginx was not available here, so the proxy recipe is unexecuted | Hospital runs the document's `curl` check |
| R-12 | **Timing and side channels** | not measured | single generic 401 body for every refusal (tested) | Assessor |

### 4a. Measured end-to-end result for R-7

The attack was run with only `clinical_app`'s own login and the application's public HTTP routes, on the production state (bound roles, mandatory
second factor): (1) `INSERT INTO users` (explicit id, a bcrypt hash of a password the attacker chose, a bcrypt hash of an enrolment code the attacker
chose, expiry tomorrow) into an existing organisation; (2) `INSERT INTO role_assignments ... 'Administrator'` for that user; (3) `POST
/auth/enrol-second-factor/begin` with the password and the code answered 200; (4) `.../complete` with a valid TOTP code answered 204 and set a session
cookie; (5) `GET /admin/users` answered 200 with the whole organisation's staff, and the intruder, now an Administrator, could assign themselves any
other role (`POST /admin/users/{id}/roles`) and so reach clinical data. (`GET /admin/audit` answered 403 only because the Auditor role had not yet been
assigned.) Measured result before the fix: `{'insert user': 'ok', 'insert Administrator assignment': 'ok', 'enrolment begin': 200, 'enrolment
complete': 204, 'GET /admin/users as the intruder': 200}`. After the fix the first INSERT is refused by the row policy (SQLSTATE 42501, "new row
violates row-level security policy for table users") and nothing is created; the same test re-runs the attack with the check removed (negative control)
and it succeeds again. The fix is in `0023` section 4 (new definer function `provisioning_may_insert`; 29 definer functions at that point, 31 after VF-14); the sentence in the
cutover prose and checklist item 36 were corrected. Legitimate provisioning of a NEW organisation with its first Administrator is unchanged and tested.

## 5. Threat model table

| # | Threat | Control | Evidence (test) | Status |
|---|---|---|---|---|
| T-1 | Cross-tenant READ through web, worker or retention (e.g. SQL injection into the application) | row policy `org_id = bound_tenant()` on all 40 tables | `test_verify_data11_tenant_matrix.py::TestCrossTenantMatrix` (3 roles x 2 directions x 40 tables, 1,000+ statements each); existing `test_stab_data11_application_cutover.py::TestEveryOrganisationScopedTable` | verified on scratch (engineering evidence) |
| T-2 | Cross-tenant WRITE: INSERT with the other organisation, forged NULL, A's id under B's binding; UPDATE/DELETE of the other's rows; moving a row between organisations | policy `WITH CHECK`, column privileges, immutability triggers | same; `TestTheMatrixIsDiscriminating` shows the matrix fails with a permissive policy on every readable table | verified on scratch |
| T-3 | Unbound connection reads or writes | policy yields no rows, no writes | `unbound_matrix`; `TestCrossTenantMatrix::test_an_unbound_connection_sees_and_writes_nothing_anywhere` | verified on scratch |
| T-4 | New organisation-scoped table shipped without RLS | derived census with negative controls | `TestTheCensus` (new table, dropped policy, disabled RLS, altered policy text each caught) | verified on scratch |
| T-5 | Retired legacy role used as a bypass | INSERT-only privileges; policies dropped | `TestTheLegacyRoleAfter0023` (every table x 8 statements; forging the old setting) | verified on scratch; reach in R-7 |
| T-6 | Forged tenant context (`set_config('clinical.org_id')`, `row_security = off`, `SET ROLE`, `SET SESSION AUTHORIZATION`, `session_replication_role`) | policies ignore the setting; roles are not members of anything; non-superuser | `TestRoleSwitchingDdlAndRlsRemovalAreRefused`, `TestTheConnectionStateTricksDoNothing` | verified on scratch |
| T-7 | Forged, malformed, truncated, oversized, wrong-kind tokens; a hash as a token | strict canonical parse before any round trip; hash lookup; kind check | `TestForgedAndMalformedTokens` (21 variants, one generic refusal) | verified on scratch; R-3 at SQL level |
| T-8 | Replay after logout, password change, administrator reset, disable, recovery-style ending | revocation by terminated_at; tenant-bound administrator functions; `auth_sessions_end_user` | `TestReplayAfterTheSessionEnds` | verified on scratch (reset = two transactions, R-10) |
| T-9 | Expiry (idle 30 min, absolute 24 h) | decided by the database clock; refused attempts do not refresh | `TestExpiryIsDecidedByTheDatabaseClock` (boundaries, application clock +/-10 years irrelevant) | verified on scratch |
| T-10 | Concurrent use; double mint from one verification | row lock + single-use mark | `TestConcurrentUse` (10 racing authenticators mint exactly one) | verified on scratch |
| T-11 | Web or worker mints, or writes/reads the authentication mark | EXECUTE and column privileges | `TestTheMarkAndTheMintingGate`, EXECUTE matrix (F-1 found and fixed here) | verified on scratch |
| T-12 | Compromised authenticator | caps, audit, fresh single-use mark | `TestWhatACompromisedAuthenticatorCanAndCannotDo` (characterises what it CAN do) | **ACCEPTED RISK R-1, not a pass** |
| T-13 | Compromised worker | job registry | `TestTheWorkerJobBinding` (characterises what it CAN do) | **ACCEPTED RISK R-2, not a pass** |
| T-14 | Binding leaks through a reused or pooled connection, savepoint rollback, error, autocommit, prepared plan | key = (pid, transaction id); in-band clean-up | `test_verify_data11_pooling_and_transactions.py` (24 tests; transaction-pooler simulated in process) | verified on scratch; real PgBouncer not run |
| T-15 | search_path / object shadowing against definer functions | pinned path, qualified names, no CREATE/TEMP anywhere | `TestSearchPathAttacksAgainstTheDefinerFunctions`, `TestTheDefinerFunctionsAreHardened` | verified on scratch |
| T-16 | DDL, RLS removal, TRUNCATE, COPY, files, programs, large objects by an application role | privileges | `TestRoleSwitchingDdlAndRlsRemovalAreRefused` (x5 roles) | verified on scratch |
| T-17 | SQL injection and organisation-context manipulation through the HTTP surface | parameterised SQL; organisation never read from a request | `test_verify_data11_http_surface.py::TestEveryOperationAgainstHostileInput` (92 operations, 3,400+ requests, 2 principals, 7 hostile strings, foreign ids, org/user ids in query/body/headers) | verified on scratch |
| T-18 | Secrets in audit rows, application logs, responses, server log | hash-only transport; audit payload bounds; one-shot responses | `TestSensitiveValuesAreWhereTheyShouldBeAndNowhereElse` (server run with `log_statement=all`, full parameter logging) | verified on scratch; R-3 |
| T-19 | Audit tampering | no UPDATE/DELETE/TRUNCATE for any role; database-written mint/job rows | `TestTheAuditTrailIsAppendOnlyAndComplete` | verified on scratch (owner can still alter) |
| T-20 | Drift between schema.sql and migrations; unsafe rollback; data change by migration | catalogue snapshot equality; rollback restores catalogue; data digest | `test_verify_data11_migrations_and_rollback.py` | verified on scratch (PostgreSQL 16.15 only) |
| T-21 | Application SQL the production role cannot run | static census of locking clauses (F-2) AND of every SQL literal against each role's privileges (B11); the whole clinical suite run as the restricted roles | `test_verify_data11_bound_role_functional.py`; `test_b11_catalogue_conformance.py`; `CLINICAL_TEST_BOUND_ROLES=1` run (section 12) | verified on scratch; literals assembled from fragments are covered by the dynamic run only; statements on rows no suite creates remain unproved |
| T-22 | Credential lifecycle abuse (change, reset, unlock, create, cross-tenant) | lockout discipline, single generic 401, org-bound administrator functions | `TestAuth14OnTheBoundRoles` + `test_stab_auth14_credential_lifecycle.py` | verified on scratch for the decision-independent scope; policy items open (R-10) |
| T-23 | PHI or one-time secrets cached by a browser or intermediary | headers at the proxy | `TestResponseHeaders` (characterises that the application sets none, except the `no-store` routes of R-11's update and 17.11 (c)) | **not verifiable here (R-11)** |
| T-24 | Provisioning credential used to enter an existing organisation | row policy + `provisioning_may_insert` (added in this round, F-3) | `test_verify_data11_provisioning_reach.py` (attack refused; negative control reproduces the takeover) | verified on scratch; remaining reach (organisations, forged audit rows) is R-7 |
| T-25 | A legitimate caller refused or answered "nothing" because a data-access call ran with no tenant bound (gate commits mid-call; read method never binds; worker left bound to the previous organisation) | bind at the start of every transaction the decorator opens; role gates read roles without a transaction boundary; bound reads end their own transaction; the worker's provisioning step commits | `test_b11_bound_role_regressions.py` (a watching connection asks `bound_tenant()` before every statement; negative control reproduces the unbound statement) | verified on scratch (F-6 to F-8) |
| T-26 | Authenticator reads or writes more than the login flows need | column-level grants, two narrow definer functions | `test_verify_data11_tenant_matrix.py::TestTheAuthenticatorReachIsExactlyWhatTheMigrationGave` (exact privilege matrix); the suite run under the bound roles; `test_b11_worker_and_compromised_credentials.py` | verified on scratch; residual = R-1 |
| T-27 | Another organisation's identifiers passed to any id-taking data-access method under the REAL request role | row policy and the method's own predicate | `test_b11_dao_cross_tenant_census.py` (88 methods called with organisation B's ids by an organisation-A principal holding every role; nothing returned, B's rows unchanged, no raw database error) | verified on scratch |
| T-28 | Session obtained any way other than the real login; stolen / forged / revoked / wrong-kind tokens; hand-assembled session object | real `POST /auth/login` with an enrolled second factor; hash-only storage | `test_b11_http_real_login_bound_roles.py` (login, enrolment flow, workflow, tenant, logout, disable, stolen token) | verified on scratch |

## 6. How to reproduce every result

Prerequisites: PostgreSQL 16 scratch cluster whose superuser the tests may use (they `DROP SCHEMA public CASCADE` in the named database and
create scratch databases beside it), the repository virtualenv, no other process using the same database.

```bash
cd /home/user/GEPER
export PY=/path/to/venv/bin/python
export CLINICAL_TEST_DSN="postgresql://postgres:<pw>@127.0.0.1:<port>/agent_db" CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 \
       PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1
export CLINICAL_TEST_PG_LOG=/path/to/the/scratch/server/log.txt     # only for the server-log test (the server logs to a file you can read)
$PY -m pytest -p no:cacheprovider -q --no-header -W ignore --tb=short <file>
```

Run files one at a time on a database (they rebuild schema `public`). Pass counts measured on **2026-11-29** (second round; the first round's 31-file table of 2026-11-28 totalled 997 on PostgreSQL 16.15, before VF-14 and the B11 files), one scratch cluster per major version (15.20 and 17.12: PGDG `.deb` packages extracted under `/tmp` without installation, the PGDG signature NOT verified; 16.15: Ubuntu package):

| test file (`clinical/tests/`) | PG 15.20 passed | PG 16.15 passed | PG 17.12 passed |
|---|---:|---:|---:|
| `test_callset_migration.py` | 17 | 17 | 17 |
| `test_w126m_schema_equivalence.py` | 4 | 4 | 4 |
| `test_w126m_migration_mechanism.py` | 31 | 31 | 31 |
| `test_w126m_readiness_reports_schema_state.py` | 6 | 6 | 6 |
| `test_w151_migration_declaration_guards.py` | 23 | 23 | 23 |
| `test_w167_catalogue_integrity_migrations.py` | 23 | 23 | 23 |
| `test_stab_migrations_0014_0017.py` | 34 | 34 | 34 |
| `test_w153_first_administrator_bootstrap.py` | 25 | 25 | 25 |
| `test_w165_provision_cli.py` | 26 | 26 | 26 |
| `test_w154_role_revocation.py` | 50 | 50 | 50 |
| `test_w171_compose_and_secrets.py` | 86 | 86 | 86 |
| `test_stab_data11_tenant_isolation.py` | 58 | 58 | 58 |
| `test_stab_data11_isolation_review.py` | 20 | 20 | 20 |
| `test_stab_data11_database_authenticated_isolation.py` | 52 | 52 | 52 |
| `test_stab_data11_application_cutover.py` | 164 | 164 | 164 |
| `test_closure_data11_residual_risks.py` | 49 | 49 | 49 |
| `test_closure_auth15_mandatory_mfa.py` | 66 | 66 | 66 |
| `test_stab_auth14_credential_lifecycle.py` | 54 | 54 | 54 |
| `test_stab_data09_data11_as_the_roles.py` | 5 | 5 | 5 |
| `test_stab_founder_batch3_perimeter_and_privacy.py` | 25 | 25 | 25 |
| `test_stab_rpt04_post_retraction_review.py` | 10 | 10 | 10 |
| `test_stab_auth09_route_census_hostile_inputs.py` | 7 | 7 | 7 |
| `test_stab_tst_n09_tenant_isolation_route_census.py` | 1 | 1 | 1 |
| `test_verify_data11_tenant_matrix.py` | 31 | 31 | 31 |
| `test_verify_data11_privileges_and_bypass.py` | 44 | 44 | 44 |
| `test_verify_data11_sessions_and_authenticator.py` | 36 | 36 | 36 |
| `test_verify_data11_pooling_and_transactions.py` | 24 | 24 | 24 |
| `test_verify_data11_bound_role_functional.py` | 6 | 6 | 6 |
| `test_verify_data11_provisioning_reach.py` | 4 | 4 | 4 |
| `test_verify_data11_migrations_and_rollback.py` | 5 | 5 | 5 |
| `test_verify_data11_http_surface.py` | 16 | 16 | 16 |
| `test_b11_catalogue_conformance.py` | 8 | 8 | 8 |
| `test_b11_bound_role_regressions.py` | 5 | 5 | 5 |
| `test_b11_http_real_login_bound_roles.py` | 17 | 17 | 17 |
| `test_b11_dao_cross_tenant_census.py` | 4 | 4 | 4 |
| `test_b11_worker_and_compromised_credentials.py` | 24 | 24 | 24 |
| **total (36 files)** | **1060** | **1060** | **1060** |

No failure, error or skip in any file on any of the three versions (`CLINICAL_REQUIRE_DB=1`; `CLINICAL_TEST_PG_LOG` pointed at each scratch server's own log, so the two server-log tests RAN on all three). Server start/end: PG15 2026-11-29T05:04:15Z .. 2026-11-29T05:10:45Z; PG16 2026-11-29T05:25:28Z .. 2026-11-29T05:31:49Z; PG17 2026-11-29T05:14:40Z .. 2026-11-29T05:21:20Z. The whole clinical suite under the bound roles (section 12 and `B11_BOUND_ROLE_SUITE_COVERAGE.md`) was run on PostgreSQL 16.15 only.

Mutation / negative controls an assessor can repeat: (1) set `USING (true)` on `tenant_bound` for all tables: the matrix reports violations on every
readable table (built into `TestTheMatrixIsDiscriminating`); (2) revert F-1 (remove the REVOKE/GRANT block of 0022 and its stamp): the mark tests
and the secret-column test fail; (3) revert F-2 (restore `FOR UPDATE` on the two tables): the dynamic functional test and the census fail;
(4) add `CREATE TABLE t (org_id uuid)`: the census fails; (5) VF-14: give the authenticator back `SELECT ON patients`, `SELECT ON audit_log`, `SELECT ON role_assignments` or `UPDATE (disabled) ON users`: the exact privilege matrix fails (`test_negative_control_a_privilege_given_back_is_a_finding`); (6) F-6: restore the old gate that reads roles through the public `get_user_roles`: the watching connection records an unbound `release_events` read (`test_negative_control_the_old_gate_...`); (7) F-7: make the decorator skip the binding: `get_patient` answers `None` for a real patient (`test_negative_control_without_the_binding_...`).

## 7. Catalogue snapshot queries an assessor can run

The comparison helper is `catalogue_snapshot()` in `clinical/tests/test_verify_data11_migrations_and_rollback.py`; the essential queries:

```sql
-- the 40 organisation-scoped tables and their RLS state
SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c
  JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id' AND NOT a.attisdropped
 WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r','p') ORDER BY 1;
-- every policy (expect tenant_bound, tenant_bound_retention, auth_all; provision_insert on four tables)
SELECT tablename, policyname, permissive, roles, cmd, qual, with_check FROM pg_policies ORDER BY 1, 2;
-- every definer function: owner, pinned path, ACL
SELECT p.oid::regprocedure, p.proowner::regrole, p.proconfig, p.proacl FROM pg_proc p
 WHERE p.prosecdef AND p.pronamespace NOT IN ('pg_catalog'::regnamespace, 'information_schema'::regnamespace) ORDER BY 1;
-- EXECUTE matrix
SELECT p.oid::regprocedure, r.rolname, has_function_privilege(r.rolname, p.oid, 'EXECUTE')
  FROM pg_proc p CROSS JOIN pg_roles r WHERE p.prosecdef AND p.pronamespace = 'public'::regnamespace
   AND r.rolname IN ('clinical_web','clinical_worker','clinical_auth','clinical_app','clinical_retention');
-- column privileges that matter
SELECT grantee, table_name, column_name, privilege_type FROM information_schema.column_privileges
 WHERE grantee IN ('clinical_web','clinical_worker','clinical_auth','clinical_app','clinical_retention') AND table_schema = 'public';
-- role attributes and memberships
SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcanlogin FROM pg_roles WHERE rolname LIKE 'clinical\_%';
SELECT r.rolname, g.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member JOIN pg_roles g ON g.oid = m.roleid;
-- the private schema must be unreachable
SELECT has_schema_privilege(r, 'clinical_private', 'USAGE') FROM unnest(ARRAY['clinical_web','clinical_worker','clinical_auth','clinical_app','clinical_retention']) r;
```

## 8. File inventory (SHA-256)

**The hashes in the tables below were RE-MEASURED at 2026-12-03T06:44Z (WP13, final package refresh, after the final freeze changes of 17.11; a script computed SHA-256 over the file bytes and wrote the values, nothing was typed by hand; the previous measurement was WP7's at 2026-11-29T16:37Z); the values W5 measured at 2026-11-29T05:34:49Z are kept in section 8a for every file whose hash differs from them.** Re-compute at the final freeze. A locally computed hash is an integrity check of what was measured, not authentication of the publisher. `clinical/schema.sql`, `clinical/data_access.py` and the other shared files are edited by other workers: re-hash before relying on a value.

**Migrations**

| SHA-256 | file |
|---|---|
| `4a82f7e997232ea1f3ee6babe87bc5c12a82b674b045d774641a01554d1c492a` | `clinical/migrations/0012_report_chain_uniqueness.sql` |
| `7c05d4e7ce6048b9fe529c83dd4da8be6c70ae1d39fd80e8745731749e22232b` | `clinical/migrations/0013_actor_integrity_and_list_indexes.sql` |
| `9cba23cfba2b21f865889fa4bcad0fbf62de133fa0caff1734a3fb1565b8377b` | `clinical/migrations/0014_report_review_workflow.sql` |
| `b0dfc437b09b7e472cbbcd866dcb331ecd0a7bdeddb3318b31dab93f60c0c88f` | `clinical/migrations/0015_retraction_notification_worklist.sql` |
| `059c78e3a86c7b5ae97ae8227f31177f242b96e72d284d8327e2ea0f31bdaba5` | `clinical/migrations/0016_report_presented_artifacts.sql` |
| `b8f124bac6801a2fae4ed1fe9cc5e5d0d3b30e9adfc6c58c240b5d5f1dd98a49` | `clinical/migrations/0017_least_privilege_grants.sql` |
| `566b5faf3984481f19d4f4d1df4f1f6f0a022f14ab41fe1080a51a53310e62e7` | `clinical/migrations/0018_retraction_clinical_review.sql` |
| `335798d95585cf465ab3a1e46ab6e64a1313d79d02209689a6e7e3c72f869d55` | `clinical/migrations/0019_report_final_artifacts.sql` |
| `0137de2ab40a01fbaf13164a7b35738ba77e90673a9b9c002c4e6ee7796370f1` | `clinical/migrations/0020_legal_hold_workflow.sql` |
| `41fc498e6968be5454c180e7730ecde90f8efc4e91aaad836b67bfa87e26fd89` | `clinical/migrations/0021_tenant_isolation_and_least_privilege.sql` |
| `b4f4e9266160229ad5bd7c3c44e7d6b3c3fc53e3ec832fdaf05ca2609e10ac2f` | `clinical/migrations/0022_database_authenticated_tenant_isolation.sql` |
| `c922d8f58f3554698e4abfb7abbdde7838d42aea513855ab9307ea0fb7b9e1fd` | `clinical/migrations/0023_application_cutover_legacy_role_retirement.sql` |
| `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` | `clinical/migrations/0024_platform_operators_and_onboarding.sql` **NEW 2026-11-29; NOT part of the frozen package; NOT independently assessed (section 17)** |

**Rollbacks**

| SHA-256 | file |
|---|---|
| `cf37ce1c6a4ee06de14951c39d627eb3f09a76dba0e48b2cb4b855765a31e96d` | `clinical/migrations_rollback/0014_report_review_workflow.rollback.sql` |
| `7624e0956848a8b63e94420415689b0fabb097521365075cae5b38c0e2f7eb21` | `clinical/migrations_rollback/0015_retraction_notification_worklist.rollback.sql` |
| `5245117bfa1302f72b013c2ca60c014abfec453a69fe7c8c22706119e26f59f5` | `clinical/migrations_rollback/0016_report_presented_artifacts.rollback.sql` |
| `5c73180b102dc3f7eea7b8d0b83bd943c634d3d7855540f77b257b6b2a692b5b` | `clinical/migrations_rollback/0017_least_privilege_grants.rollback.sql` |
| `a0a098acb72221f29351bb5e8515b20312f8637f84d86bbbecf722d9f241f385` | `clinical/migrations_rollback/0018_retraction_clinical_review.rollback.sql` |
| `915cb55db7ceadff46f0d6fbea04e5a582acf3666097d8b6d0dbd060de9c2a77` | `clinical/migrations_rollback/0019_report_final_artifacts.rollback.sql` |
| `639833579cafb30c60e4e21aa4f858878fc62a4fe58b247ad8047acae3d0b093` | `clinical/migrations_rollback/0020_legal_hold_workflow.rollback.sql` |
| `dcebf16de85ee10039e69a0b7a46a856095d5908284550fd4e971312d914c1a8` | `clinical/migrations_rollback/0021_tenant_isolation_and_least_privilege.rollback.sql` |
| `534bb8530e4b7a09f51f9f7044def36f483bb6976091140a09d15def0f76062c` | `clinical/migrations_rollback/0022_database_authenticated_tenant_isolation.rollback.sql` |
| `004de8ab6b210fb3c089e28367c91ce7db506d149a1f0dc17c673c449efd35de` | `clinical/migrations_rollback/0023_application_cutover_legacy_role_retirement.rollback.sql` |
| `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` | `clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql` **NEW; destructive for the new tables (section 17.8)** |

**Schema** (a shared file: it now also carries the 0024 block and the version-24 stamp; section 8a)

| SHA-256 | file |
|---|---|
| `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88` | `clinical/schema.sql` |

**Security-relevant source**

| SHA-256 | file |
|---|---|
| `3089c9de6511a0d5d0e44a7510ef4856bef176e66458f90e1b9f990de9fec34d` | `clinical/session_tokens.py` |
| `35ab33bad7b4f6c697a128f8121f843c2d77cd74d2107e1b54f5fae4dac47c8d` | `clinical/tenancy.py` |
| `b1143f28e628570c7ef21920b0fd38b9565326fb6c48aa8a563d55385c2a6f3b` | `clinical/data_access.py` |
| `7a0c8c2ce18f673c37a68680e96bbc25e03df1397037eba8c28ec5ce8e627cbd` | `clinical/auth_endpoints.py` |
| `e53d29bd83cc6220baef83f26e20d9b2a4bc5fd166f00dc3a5cc47fa76d2adc1` | `clinical/credential_endpoints.py` |
| `3f69021310584255ac0a4d5ae658c251a502d3432599adfc7d5a1aff9e00bec4` | `clinical/endpoints.py` |
| `77d6a80d4ea753e0513e44ea18436f167a5ed481ef26d00d272305f5557fe581` | `clinical/admin_endpoints.py` |
| `bdd408012a87ee31d253cc69b3399c9925185efc2ec4f3ddf154b15e036e40e2` | `clinical/portal_endpoints.py` |
| `2da9a483ebdffe1940167430f303b81d609c80f1f4066af64f66fe057b5d5dcb` | `clinical/app.py` |
| `958c0d79ef91b6b4d95a47f49ef3ec5b6ca4ad8eabb15425695a6fc67f912a6d` | `clinical/provision.py` |
| `69782c77c2f9f2a336edabd1313a232958e49cea017b26dd1d3f48c4cba93ff0` | `clinical/maintenance.py` |
| `345cb07df8559d00178011644ede4cfca6537bde1347b0cad8db5beeaf2e1638` | `clinical/migrate.py` |
| `e0255d9e61746b9a1ee2a6f795adfb4e9bb7efa4b9559c7583fc033efb9d6b24` | `clinical/bootstrap.py` |
| `1eba6214a00e089613e288a436e9cdcdc57a950a138bd57e28cb1481b984e81f` | `clinical/retention.py` |
| `567a7f8384ae81346b53728c3b13664cad4daa3ad8752a90318066fd04854526` | `clinical/log_redaction.py` |

**Verification tests and the bound-role harness (new or changed in round 2)**

| SHA-256 | file |
|---|---|
| `d5e26c45711cf4778d8b35c292a019aa4c2ce42114ee15e6ae8092ed83931c0c` | `clinical/tests/bound_roles.py` |
| `39b16a7fc1579627168e15cc6b8fb2a03773201a656e5d78fedc694f1b47660d` | `clinical/tests/bound_roles_classification.py` |
| `c132e7af9667164ef92546aa009d78dc32c01cdf57fd6e3ccfbcc8eb0f7a4d1a` | `clinical/tests/bound_roles_report.py` |
| `991ffd6dcd3d87ac7d9f3b9c13535830f21daa31378d025612f132406513ba4c` | `clinical/tests/pg_server_log.py` |
| `ebadea061d1ea354c5c19c466c938bad9dd9bc1c61cfa462558b03543003ed7c` | `clinical/tests/conftest.py` |
| `aa3d89c8a7ba4c4f35e37bb1476528cc8b7e32cb3c4c6be659f5db47514a00e5` | `clinical/tests/test_b11_http_real_login_bound_roles.py` |
| `8c24156b1431803f8e25e84df4d197ac987d85834695cc3ebdef884ed0980228` | `clinical/tests/test_b11_bound_role_regressions.py` |
| `d4388e7c0f024d6077edff828d1185fdfb7f4055eaeaf2239c295040af66095b` | `clinical/tests/test_b11_dao_cross_tenant_census.py` |
| `d5458375b6a0e17445d3ed08352d950062c055c91e2f7e7300b4bb25a94e0251` | `clinical/tests/test_b11_worker_and_compromised_credentials.py` |
| `747eb21a67766965329ed8efd6e82cbb017bbf46b78543ef1f2449ea70897dd1` | `clinical/tests/test_b11_catalogue_conformance.py` |

**Existing DATA-11 / AUTH-14 / AUTH-15 evidence**

| SHA-256 | file |
|---|---|
| `beb01d9b1785ffefc697092eaae38701755d461db655bb71f62b9f46bcb2b040` | `clinical/tests/test_verify_data11_bound_role_functional.py` |
| `d5671e0f7ab9ef4cb404976b4606a4546f6ffb8bd07c6efd074935a69d053e98` | `clinical/tests/test_verify_data11_http_surface.py` |
| `0f330bcfc78f7b73d7962b6eafb1b261f910be0fc8715484b2a99e8bec6248ce` | `clinical/tests/test_verify_data11_migrations_and_rollback.py` |
| `8964dbf6c4b11eac296f4abb6016b8e243e52795e6fa4b887dc798ee6ff63bb2` | `clinical/tests/test_verify_data11_pooling_and_transactions.py` |
| `bfab6864546d549f7d58d71436838d307f697d161918f910bfc7f7b083d41976` | `clinical/tests/test_verify_data11_privileges_and_bypass.py` |
| `8a31a53ebca1b7c9ac67473e45ffcfd216fbf2a3d377d2e8cd415fdefb12680e` | `clinical/tests/test_verify_data11_provisioning_reach.py` |
| `e8d66035e39831c217af3c83f84a7bdb499136547a16d2a4b54ad10ab6fb73ac` | `clinical/tests/test_verify_data11_sessions_and_authenticator.py` |
| `8fb99c378c79f1e8850b62b90e8d4b38c65c760ae542c947897889a49e2cb219` | `clinical/tests/test_verify_data11_tenant_matrix.py` |
| `59fede4733ff8e1bdb92806898084b0d7221b3550d0579718a44e0b1afe5a3c8` | `clinical/tests/verify_data11_support.py` |
| `ae77faad8cf7f67026b6b368136e50c76dcc7b00c31ec56dfa25e26299c7e06e` | `clinical/tests/test_stab_data11_tenant_isolation.py` |
| `e4a1c5d7021b278bb59a9e676aeeb3b3f147535859241dbea6a85b1abe3179cc` | `clinical/tests/test_stab_data11_isolation_review.py` |
| `b01457e1e956788672b1af302eebbc8736cdfe798624345a4d855740870f7957` | `clinical/tests/test_stab_data11_database_authenticated_isolation.py` |
| `ff58ac648110a763cbbc7fb58304f5577eb80be35a9b258439ef0760d328e3ba` | `clinical/tests/test_stab_data11_application_cutover.py` |
| `e8a5da93b5de5623b3e36702414972b0f44c7bba4c679333a0de7fd61869c17a` | `clinical/tests/test_closure_data11_residual_risks.py` |
| `e85c9a55306f37756bd5defcb0e26a8e7031fd9548e289bd762b07723acfaa00` | `clinical/tests/test_closure_auth15_mandatory_mfa.py` |
| `a180a13dda50b0440d44ce3351058b5906fd71d4b4377a4b2757f6d7741d6e30` | `clinical/tests/test_stab_auth14_credential_lifecycle.py` |
| `4fef7fae71b98a8076096652291030fa7e3363d6b6c0db8bc94574481c0652c6` | `clinical/tests/test_stab_data09_data11_as_the_roles.py` |
| `8183c2b483d170ee4377223d0ad6f30b10419e0ca13250c6f47464ef82bec4c5` | `clinical/tests/test_stab_founder_batch3_perimeter_and_privacy.py` |
| `d5a99845d021d175a87d0c728b588680929afe48eb538e75ceccdd3b865d8b56` | `clinical/tests/test_callset_migration.py` |
| `54a8b2df1421d111d5a718c986c37cc661f652759441b70c63d0c80c55a85fee` | `clinical/tests/test_w154_role_revocation.py` |

**Documents**

| SHA-256 | file |
|---|---|
| `81c226bb7b621e07fe90e9a39523fa529974f959add66a87429921ebfc6b4085` | `docs/review/DATA11_APPLICATION_CUTOVER.md` |
| `ad4c4e984d21751af1f7d4e1a19e24077e7a5feb5a5d76179a6c722d525f9031` | `docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md` |
| `50df8e634d270cb222b382978ee3d88863d1a87cec41c031f862ebe6667a9b87` | `docs/review/DATA11_ISOLATION_REVIEW.md` |
| `da8a4bcea8acc727f39a8a95f0e71d03b11fc6a5baa700ee726102543f0a44be` | `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` |
| `f56e181572f2dc65a9b9418bfaae51382d90c3b5de56dd9d54f49cd4b47febe2` | `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md` |
| `42d9c6e5027c779d9822137af4fd2aa82e03c86f0f9c745c2054cc0617bd2f09` | `docs/DEPLOYMENT_SECURITY_HEADERS.md` |

### 8a. Files whose hash differs from the W5 measurement of 2026-11-29T05:34:49Z

30 of the 76 hashed files of section 8 differ from the W5 measurement of 2026-11-29T05:34:49Z (re-measured at 2026-12-03T06:44Z). **No migration or rollback of 0012 to 0023 is among them; neither are the 0024 migration and rollback (they did not exist at W5), which are listed in section 8 only.** Causes, as far as they are established: `clinical/schema.sql` gained the 0024 block and stamp; the test files carry the **pins moved by 0024** (section 17.7) and other closure edits; the application sources (`tenancy.py`, `data_access.py`, `auth_endpoints.py`, `credential_endpoints.py`, `admin_endpoints.py`, `app.py`, `maintenance.py`, `bootstrap.py`) were edited by the onboarding work (organisation-aware login, invitations, the platform plane, the maintenance call for `purge_operator_binding`), **since the first 0024 write-up also by the final-freeze work of 17.11** (`data_access.py` and `admin_endpoints.py`: the Administrator-grant and reset-resend step-up; `test_w154_role_revocation.py`: its Administrator grants now send a real fresh code), and by other closure work; the documents were edited by the 0024 documentation pass (status notes; the DBA runbook's section 7f). **Each difference was NOT individually diffed against the W5 version here** (that version is not kept in the repository); an assessor who relies on a W5-era statement about `data_access.py` or another source must re-read the current file.

| File | SHA-256 at W5's measurement (2026-11-29T05:34:49Z) | SHA-256 now (2026-12-03T06:44Z) |
|---|---|---|
| `clinical/schema.sql` | `3a10a9338a6a6ffbe19f0524b69d4a47aba6c1220afe6f91a8c0eda91aa93b7c` | `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88` |
| `clinical/tenancy.py` | `27068473a69bce5945e985fb36b7c363e4acc64480a0d8b71b28235e3596b146` | `35ab33bad7b4f6c697a128f8121f843c2d77cd74d2107e1b54f5fae4dac47c8d` |
| `clinical/data_access.py` | `5024a72a5b15c86efeb00afc3e4c291644951b67b7513d05264304632d1f3638` | `b1143f28e628570c7ef21920b0fd38b9565326fb6c48aa8a563d55385c2a6f3b` |
| `clinical/auth_endpoints.py` | `5252efa3100a78b003071afd4dfa7175c3e8345a88778adaa06a2d03f13a7376` | `7a0c8c2ce18f673c37a68680e96bbc25e03df1397037eba8c28ec5ce8e627cbd` |
| `clinical/credential_endpoints.py` | `0b4bbf5b80b9f16a81083fc40add8ecae6c7ec1f0bedd95fed2d9293284e9580` | `e53d29bd83cc6220baef83f26e20d9b2a4bc5fd166f00dc3a5cc47fa76d2adc1` |
| `clinical/admin_endpoints.py` | `5f576befec7a72f59b721b17dca89d7e0eba99c7a350959eb087719ad2782240` | `77d6a80d4ea753e0513e44ea18436f167a5ed481ef26d00d272305f5557fe581` |
| `clinical/app.py` | `f0caf94ddfd16bb36f66e23a3b9e87de74c3b30003804f2bb0af71b463c83fc4` | `2da9a483ebdffe1940167430f303b81d609c80f1f4066af64f66fe057b5d5dcb` |
| `clinical/maintenance.py` | `71f1802035111057a6dbb18fcdb945ece8f0982422e1f57e8ea11126a4a0be7b` | `69782c77c2f9f2a336edabd1313a232958e49cea017b26dd1d3f48c4cba93ff0` |
| `clinical/bootstrap.py` | `39dd4a35c62c514052fb94da7f901fcbda094b7d632d8f47a5b2bf99424770ae` | `e0255d9e61746b9a1ee2a6f795adfb4e9bb7efa4b9559c7583fc033efb9d6b24` |
| `clinical/tests/bound_roles.py` | `2b256c951ef22be35de5f55ebde573a0be40ded97af474637617d5a7658f3c6b` | `d5e26c45711cf4778d8b35c292a019aa4c2ce42114ee15e6ae8092ed83931c0c` |
| `clinical/tests/bound_roles_classification.py` | `e6cfae6cdfa00808720eee50ef5b39957f9e62746cbe09cbf75f4925f47d6e0d` | `39b16a7fc1579627168e15cc6b8fb2a03773201a656e5d78fedc694f1b47660d` |
| `clinical/tests/conftest.py` | `bc3d0b3b71657b3d590c35a50a82f10e2c38057acc345e998e19e6e572608e35` | `ebadea061d1ea354c5c19c466c938bad9dd9bc1c61cfa462558b03543003ed7c` |
| `clinical/tests/test_b11_dao_cross_tenant_census.py` | `b5515ebe7657a06c30e9822278e41c1d856b946487f3ce653d64ee5d2254edf9` | `d4388e7c0f024d6077edff828d1185fdfb7f4055eaeaf2239c295040af66095b` |
| `clinical/tests/test_b11_catalogue_conformance.py` | `56c162216acc7c549c041e23edd851d5cd2aa4db5356eae52cde8d441e539ff7` | `747eb21a67766965329ed8efd6e82cbb017bbf46b78543ef1f2449ea70897dd1` |
| `clinical/tests/test_verify_data11_http_surface.py` | `ef868d4fcf684f4dfd6fc976f0b815e0cfb2ee31a6be525d0bcef070f700a5af` | `d5671e0f7ab9ef4cb404976b4606a4546f6ffb8bd07c6efd074935a69d053e98` |
| `clinical/tests/test_verify_data11_migrations_and_rollback.py` | `d43b17b89bb071860f899d0602c5e248f1bb787ef8d0161f180e93696677d7e9` | `0f330bcfc78f7b73d7962b6eafb1b261f910be0fc8715484b2a99e8bec6248ce` |
| `clinical/tests/test_verify_data11_privileges_and_bypass.py` | `0d95c81eda4c2bb9f91bc4c7e351a09661832a362cf0212f087549173e297297` | `bfab6864546d549f7d58d71436838d307f697d161918f910bfc7f7b083d41976` |
| `clinical/tests/test_verify_data11_tenant_matrix.py` | `bbdc0217e8bea21047c0ef5c19a7054561defa859c7205f6aaa8fdb669fb96a4` | `8fb99c378c79f1e8850b62b90e8d4b38c65c760ae542c947897889a49e2cb219` |
| `clinical/tests/verify_data11_support.py` | `3fabccd84cc372b4c9bfad5ab3f1bdad4b5171b63fb31c933776e83ac4473e72` | `59fede4733ff8e1bdb92806898084b0d7221b3550d0579718a44e0b1afe5a3c8` |
| `clinical/tests/test_stab_data11_database_authenticated_isolation.py` | `dcb99e2c6e4a6404ac94af715ccdc732003ba7bfb267c677ed3b53f0de1906f1` | `b01457e1e956788672b1af302eebbc8736cdfe798624345a4d855740870f7957` |
| `clinical/tests/test_stab_data11_application_cutover.py` | `77920d5d0dbd313789736b9f3eaca996b82c471013e0d7fe599ca4b14394faf7` | `ff58ac648110a763cbbc7fb58304f5577eb80be35a9b258439ef0760d328e3ba` |
| `clinical/tests/test_stab_auth14_credential_lifecycle.py` | `342ce1c6063f7a360497f4f3c11596f876e81ddc8c9d7fd569fca0e978f6dc85` | `a180a13dda50b0440d44ce3351058b5906fd71d4b4377a4b2757f6d7741d6e30` |
| `clinical/tests/test_callset_migration.py` | `b8c9756974df6453cf795690e1125e5b8b3dda6b8f0c6f4ff0f24f9b45e6c8de` | `d5a99845d021d175a87d0c728b588680929afe48eb538e75ceccdd3b865d8b56` |
| `clinical/tests/test_w154_role_revocation.py` | `258885c807dde83e4774a79b5b34e8bb2fd4223bbfca286c1b335a936895f2cf` | `54a8b2df1421d111d5a718c986c37cc661f652759441b70c63d0c80c55a85fee` |
| `docs/review/DATA11_APPLICATION_CUTOVER.md` | `f172e2d95531f911c99e0d6c30503d77532cde1c05c36dd04a4f06167d67960e` | `81c226bb7b621e07fe90e9a39523fa529974f959add66a87429921ebfc6b4085` |
| `docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md` | `6fb54c41779e0c285080fed276360d144edeb749684d3c259160b0d59d98fa90` | `ad4c4e984d21751af1f7d4e1a19e24077e7a5feb5a5d76179a6c722d525f9031` |
| `docs/review/DATA11_ISOLATION_REVIEW.md` | `8ff993892295e1996adeac87c16be293a3ade0c612eb42f4bb59dd87ffa75329` | `50df8e634d270cb222b382978ee3d88863d1a87cec41c031f862ebe6667a9b87` |
| `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` | `e0110b0cdda5c98620fe3911f40f75e06d720eae72adb186811965f82eef2edf` | `da8a4bcea8acc727f39a8a95f0e71d03b11fc6a5baa700ee726102543f0a44be` |
| `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md` | `8e326d44c8c4caf49a2348f132e6c510e6c15f1614b53fc4e3fe64d573192470` | `f56e181572f2dc65a9b9418bfaae51382d90c3b5de56dd9d54f49cd4b47febe2` |
| `docs/DEPLOYMENT_SECURITY_HEADERS.md` | `689ad8f692c9fae4bb4eb461fabb02fbad79ea0c7611eda66218ca69e281231f` | `42d9c6e5027c779d9822137af4fd2aa82e03c86f0f9c745c2054cc0617bd2f09` |

### 8b. Files added for 0024 and the final freeze (not part of the frozen package; hashes measured with `sha256sum`-equivalent SHA-256 over the file bytes at 2026-12-03T06:44Z)

The files below are those that are **not** in the section 8 inventory and were added or re-created after the W5 measurement of 2026-11-29T05:34:49Z (taken from `git status --short --untracked-files=all` and the file creation time), grouped by purpose. It is not a hash of the whole repository: the other untracked files of `clinical/tests/` (older closure and stabilisation tests) are not listed and are not DATA-11 evidence.

**Clinical sources added for 0024 and the final freeze (untracked)**

| SHA-256 | file |
|---|---|
| `16d61368e5119bf249dbac5d2e39a7527f717ddbeeb002d801bccca7aa9cb610` | `clinical/platform_access.py` |
| `7ecf2494c4e921d75d155b53ac8f6aa7f3c44053832f7cf0a4df5c71b48f89e7` | `clinical/platform_app.py` |
| `79d590bd0c6d7832692e8cf79804450afb6ce9e426dc50252679dd3ce8c7602b` | `clinical/platform_bootstrap.py` |
| `a17ba7e0e9d43093222ab8a762e32ffd9ae5203260ccd476c6c400cafb21d8b1` | `clinical/platform_endpoints.py` |
| `e15ced7e075694a1e3f5c1320a3c77372322b8e1d9d23f9e2dd1d4c3c99824bf` | `clinical/onboarding_endpoints.py` |
| `962c79ad62b191294084ab8a71f9c166127613265abd86ad7ab58a76dc86fc6e` | `clinical/route_classes.py` |
| `6883bda8269c57edbdca240db877214abdacf2c801853065a4879b04bb20a4d8` | `clinical/migration_preflight.py` |

**Tests and test support added for 0024 and the final freeze (untracked; `test_onb_db_*` are database-level, `test_onb_dao_*` data layer, `test_onb_http_*` tenant HTTP, `test_onb_platform_*` operator plane, `test_onb_stepup_admin_grant_*` the Administrator-grant step-up, `test_onb_platform_bootstrap_recovery.py` the break-glass recovery; `test_w9_*`, `test_closure_worker_job_bind_race.py` and `test_dbp31_transaction_guard.py` are older-numbered files created or re-created after W5 that concern the binding, the MFA harness and the transaction guard)**

| SHA-256 | file |
|---|---|
| `0b9bfed557481c0d268246c696fb7c389cdec83e2f5ac402d26f3836fdf8fe27` | `clinical/tests/onb_dao_support.py` |
| `27f47dd7d36b0186b797acf0b2d8ad037649bdedc5ca78f3860baaee25bcd1b5` | `clinical/tests/onb_db_support.py` |
| `3251eecba8bbadaa853e8f3b0f33d82987a7d5bee3ab428a2cf1546a56b041cf` | `clinical/tests/onb_http_support.py` |
| `69db8311c3ce33a58fc230fe9b0bdbc15e4e3381e81f0a93e4d599df8bfc42d8` | `clinical/tests/onb_stepup_support.py` |
| `e9a67f76ed9a54d855cac1d27f0bbf7721e788fed82247f681893aa2b25fa493` | `clinical/tests/platform_support.py` |
| `ca9148dbb421dac3b98a9af9966a221faa99774247c9ea992f4a40d76d12350f` | `clinical/tests/test_closure_worker_job_bind_race.py` |
| `fc0dd5c6874106bc396155d05464e373dccdcb34faf4e70e9eeaec7501158519` | `clinical/tests/test_dbp31_transaction_guard.py` |
| `ed89fea2b72b67735f1654146c54ed745e3c25689e2deff9827f8aa3cea5595d` | `clinical/tests/test_onb_dao_activation.py` |
| `e2efc435cfcf063381f0d095879d1f40d7ebae8f86be0b12925b05117caea116` | `clinical/tests/test_onb_dao_cross_tenant.py` |
| `0cbbc61224b9d21e0e3e2222c316db4dd271c7c2b49f96f054873eb83a890381` | `clinical/tests/test_onb_dao_invitations.py` |
| `b802ce1a4ff43f763844bb0f9149306b5dd4a195bc2cb8701e8f6e9fe2545dd8` | `clinical/tests/test_onb_dao_lifecycle.py` |
| `6f1b39865371eb22171e3b3d0e3498ff341441c4cbc29bb786a41d33f7971049` | `clinical/tests/test_onb_dao_login.py` |
| `b03e9f513b1d1d6a3064ab496f7f764d5fb09afa4fe2aeb4f320c8b2f55f65a9` | `clinical/tests/test_onb_dao_profile.py` |
| `4cec943cfe357b698575607c508e4737bdbadecc580a5afdc1ba4bb5010e8c9f` | `clinical/tests/test_onb_dao_roles.py` |
| `1d6ce542656abcbc0c21337f0d14632a956a17f4a84b51024dfc83b9fb90748f` | `clinical/tests/test_onb_dao_structural.py` |
| `d71460e190d7116c2e8eed9a0ddc942b132552d6c0107a244072194e9f114a31` | `clinical/tests/test_onb_dao_two_person.py` |
| `e3533a655d149eba6ac7c28f772f70e6fbc1fa65dfab03f56cb038dbdbc224da` | `clinical/tests/test_onb_db_audit.py` |
| `0c3c97c80cdf7eedfa27a2fa4f078c407758a9323fad00985cc3765ae0cdcf7c` | `clinical/tests/test_onb_db_bootstrap.py` |
| `05ed94e05c98bf7b63573c0f8092077222696cd30165cff383bc8d3cdfac30ff` | `clinical/tests/test_onb_db_bound_reads.py` |
| `e78489a409b3513e074404b29cd11b67fa11a05dfc4ed563f9f6ae0d617aadfe` | `clinical/tests/test_onb_db_invitations.py` |
| `8dee113edaa826d992b3bb8d1778531fa61382fa14014e936adadf17e840266a` | `clinical/tests/test_onb_db_migration.py` |
| `2ac482bc5703f6bd071e51361f637b7649f51754cb6c29027ac589d3347a3c53` | `clinical/tests/test_onb_db_organisations.py` |
| `7629a86aadd07f828a64d4d74d31b0d4e4b11551f62f73f452eb0450e4a67173` | `clinical/tests/test_onb_db_platform_functions.py` |
| `822791a0ac08683f19d8f1f7d0a0afed35c9c2a0943a9c5184d272d5e40eef9a` | `clinical/tests/test_onb_db_privileges.py` |
| `6376a992a1cade6cd2a5a75b997b3435936df9f098addce39c62184892eae26d` | `clinical/tests/test_onb_db_roles.py` |
| `cc9af16a4745633325cc8f5be9075f419689166254dd43b597dd9db40265a0ee` | `clinical/tests/test_onb_http_activation.py` |
| `32b23287ca31c10452e2d0a522ecd261cf0b15d006996831618463caf2cc98c4` | `clinical/tests/test_onb_http_cross_tenant.py` |
| `c220ab8f98b24cd996e70b0e417b7db2ff12fddea57a0ac12834536fe87dcec1` | `clinical/tests/test_onb_http_lifecycle.py` |
| `bb7ee126bdbd686dc8d3fd8630be691fa38e043a37a91a607b77de7e84d97516` | `clinical/tests/test_onb_http_login.py` |
| `cfa42e3eca79f9dec0fd213e510a0ef67c07e7510c51e009c6f11c04f84402f2` | `clinical/tests/test_onb_http_separation.py` |
| `a0f43445daf42c388848e7c58a34b768e0047ee239795987a231ce0f4329798d` | `clinical/tests/test_onb_http_staff_admin.py` |
| `0c4cf7a1dadd503a0c49656900306359023fdb7580e65d632f0feaee163da21b` | `clinical/tests/test_onb_http_structural.py` |
| `8ed6b2ac6f95d2ac721428efb6b9bd69f694877570a6808da9b83424e8802d6c` | `clinical/tests/test_onb_platform_bootstrap_recovery.py` |
| `ff8051d09d154ce29b14dd91f06bedf0a3b717de40f7a8c85246b3b083ce10cb` | `clinical/tests/test_onb_platform_compose.py` |
| `61ef009aad449496497653f6090c3e46cef94a18a1098d68ff86d7407ebd54cd` | `clinical/tests/test_onb_platform_failclosed.py` |
| `6138623290e68a0d0cc3b22304968056bd779b070753d4108fb4bb79ab98bc9d` | `clinical/tests/test_onb_platform_hostile_inputs.py` |
| `833fde463731842b92939b4468516cd6323decb979ea6c34d6ed971fbda7ef45` | `clinical/tests/test_onb_platform_no_store.py` |
| `1c97fa81ca3a91c0dada4af6934175c9ef1229ecf0e31ab493db060ccbc42473` | `clinical/tests/test_onb_platform_operator_auth.py` |
| `6b6393757826926ce1008512c824428244de757930d23a2e7b44d74861154a78` | `clinical/tests/test_onb_platform_operators.py` |
| `911e0f98cd6e10ed381318e87d78461566a57a69c65d01d3c71a9836041bf92b` | `clinical/tests/test_onb_platform_organisations.py` |
| `76e89ef046a686821d033bed47b2315c7f4ee8e8ea6bb2734b81f8c2a4664645` | `clinical/tests/test_onb_platform_privileges.py` |
| `eb59f8f0cd7eb0f7e0674a36293079a3d93351c8c884ee74f3792b49a5f2ac64` | `clinical/tests/test_onb_platform_scenario_a.py` |
| `42dc71cfd970b5018c3eb36d9bca735bce7f99e0a0f40370e840859d5a0c1c82` | `clinical/tests/test_onb_platform_separation.py` |
| `9a5d00c998f82446bf863575349ab084242fbbfc68cd83ef3d1d0f2e92467d4f` | `clinical/tests/test_onb_platform_structural.py` |
| `24d7e0bc5ca51e86b50e76e2df6d7f629d515c8ca0cf91b4340405c5345fd50b` | `clinical/tests/test_onb_platform_unit.py` |
| `42919492d48cc35d2bc440ffe8ff6397dc3097ad63e807e71ba5b9a58901a1d5` | `clinical/tests/test_onb_stepup_admin_grant_dao.py` |
| `51d67007e99f428d8bcdca46c5b63e474d1d757bb58c1e1c20f450abb769717c` | `clinical/tests/test_onb_stepup_admin_grant_http.py` |
| `85517d8bac1d87bf3e0f281d788a706844cedc2fae20b19b479a7fde17ba28d9` | `clinical/tests/test_w9_bound_roles_mfa_harness.py` |

**Deployment and CI files changed in the final freeze (tracked, modified in the working tree, except where noted; there is no W5 value for them)**

| SHA-256 | file |
|---|---|
| `a1635d231d24687718d89823fd2e856182f70bf83c7d3ccf597e3daaa5cb2e61` | `docker-compose.clinical.yml` |
| `b8a4cbeeb320e70cb319b7e0be0a6fca2b67e61570cac10166f234f4ae031dcb` | `clinical/docker-entrypoint.sh` |
| `0d414014f38ee5b125c18566d1864f43726a0ccae4e6aeafa7877a6529cd064e` | `clinical/Dockerfile.slim` |
| `5992dbbc32d7a89f9fbfabbe8cfb3bc1a4433369b3df8179712e123cc339702d` | `scripts/clinical-secrets.sh` |
| `4702e4f5589b1f5b390009b6e1c8dc98fcd263b8bcd2c221e0098ca0c2e88cc6` | `.github/workflows/pytest.yml` |

**Compose validation scripts (untracked)**

| SHA-256 | file |
|---|---|
| `ac9e116ff37d67b50c9f74e1c6fff238ec68f596f3aeb2c8453d07cd184db65c` | `scripts/compose_validation/generate_role_permission_matrix.py` |
| `bee959195936d5303d8b5021c192a0e8e234cc165a50cdce9aa540380bbaa3c0` | `scripts/compose_validation/validate_compose_clinical.sh` |
| `be66c7c7524b4dafc0c4e30ef9a818f14f022c761b5e10c8ae28bcea7c09341e` | `scripts/compose_validation/validate_onboarding_compose.sh` |
| `12ff777a6c85b9e9316c0649361b6da72a7f5f6a91152d7bcbed340fde577244` | `scripts/compose_validation/validate_onboarding_stack.py` |

**`geper/tests`: the CI exclusion of the 18 protected C3 ids (untracked; the eight protected C3 files themselves are not touched and not listed)**

| SHA-256 | file |
|---|---|
| `dfee0cb1a54077006e22207b0d0702cee1cf2ac9adf52666e2803a2dde24004d` | `geper/tests/c3_ci_deselected_ids.txt` |
| `d53388af0c85d642b10afee7413e545709473967793265411fb51a066a03c5a7` | `geper/tests/test_c3_ci_exclusion_guard.py` |

**Documents added or rewritten for 0024 and the final freeze (untracked)**

| SHA-256 | file |
|---|---|
| `ca5c2c571a1df74f783920a4f607e96337013b367799c6bb590de2f351338f28` | `docs/onboarding/AUTHENTICATION_AND_ORGANISATION_RESOLUTION_FLOW.md` |
| `938b535bd9001559542b0eb62e61a1e17c77c3b4bdeacb37f2cf98aa9f5a5a2a` | `docs/onboarding/COMPOSE_DEPLOYMENT_INSTRUCTIONS.md` |
| `9324c225fd0febea4b7850af158c1be743c735af85280006647e7fb4297b6ef5` | `docs/onboarding/ENVIRONMENT_VARIABLES_AND_SECRETS.md` |
| `a746f3106428a0dabeffd33255d0e416ca8719d3fa8d885b62640d2eab597400` | `docs/onboarding/HOSPITAL_ADMINISTRATOR_GUIDE.md` |
| `4080b35d492167e6b4406e3b9a6e12a74ae3ccc3a48b1d77f623f6cee1e6b580` | `docs/onboarding/HOSPITAL_ONBOARDING_RUNBOOK.md` |
| `02349a13b7ca41fe037118f3e1119a4fcbda0f7fe9c3223e25a9602a62f0f127` | `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` |
| `6da46efb615acc246a51ad66eb1294ee45fe1ce651380c30373a10bfeaa14241` | `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` |
| `6981aad081864c107319a1141c9dde35da2a0474a46a9479fe264832cba23de8` | `docs/onboarding/ORGANISATION_MANAGEMENT_API.md` |
| `47dbbf7c056bae916d10a3744d737ea7660eaf59407fa25c1e77702ef9010f1a` | `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` |
| `648ecf3a7dcb547224dab4cd8db1b054d6216101f149a1be8688a72b8f5b8fa9` | `docs/onboarding/ROLE_AND_PERMISSION_MATRIX.md` |
| `fdae88652313cd09a6421e1cc5abbb195b51b9e1f70fd1555e5efae6abb3a2c4` | `docs/onboarding/STAFF_ADMINISTRATION_API.md` |
| `4a967ea72fae794088bd3d2a286d07e89687d1cf1f04903cbb013ac2667c75e6` | `docs/onboarding/TENANT_ISOLATION_EVIDENCE.md` |
| `c88f67dfce579fbc59fc7bf28f01018eb9718465b088ce4a97862d32ebac1e0f` | `docs/onboarding/TENANT_PLANE_KNOWN_LIMITATIONS.md` |
| `5b088544dae8946bfefcbf1905c9602115ce4ed25b6a03429cd334256555f555` | `docs/review/ONBOARDING_DESIGN.md` |
| `551fb128abd23cecebf634172172ffb1376a65788fabc99f6b1c35c933436616` | `docs/review/C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` |

(`clinical/migration_preflight.py` carries the version-24 data check; `ONBOARDING_DESIGN.md` is the design and the SQL contract with the WP1b amendments and the WP9 / WP10 appendices. Several of these files were edited by other workers after the first writing of this table: re-hash before relying on a value. 81 files are listed in this section.)

### 8c. 0001 to 0023 are byte-identical (how this was checked, 2026-11-29, read-only; re-checked by WP13 at the final freeze)

**Re-check at the final freeze (WP13, 2026-11-29, after the final-freeze changes of 17.11):** the 36 files `clinical/migrations/00*.sql`, `clinical/migrations_rollback/*.sql` and `clinical/schema.sql` have **the same SHA-256 as in WP7's list of the same day** (`sha256sum` of the three groups, `diff` of the two lists empty), and the 33 files of 0001 to 0023 and their rollbacks equal `wp1_hashes_before.txt` (33 of 33 `OK`). 0024 is `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` (1,718 lines), its rollback `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` (136 lines), `clinical/schema.sql` `dc105eef4d2beda108c4f033e747d132cdec033555186b178bfa9705bbfd752c`: **none of the three changed after WP1b** (also F1's before/after comparison in the final campaign: byte-identical). The final-freeze code, Compose and CI changes of 17.11 contain no migration, rollback or schema change.

* **0012 to 0023 (12 migrations and 10 rollbacks, 22 files):** `sha256sum` of each file on the working tree equals the value this package recorded at W5's measurement (and the value the re-measured section 8 now carries): **22 of 22 equal**, re-computed at the final freeze.
* **0001 to 0011** are tracked in git: `git show HEAD:<file> | sha256sum` equals `sha256sum <file>` for all 11 migration files (**11 of 11 equal**, re-computed at the final freeze; they have no rollbacks).
* **0012 to 0021 are untracked files** (`git status` shows `??`; `git ls-tree HEAD clinical/migrations/` ends at 0011), so for them there is **no HEAD content to compare**; the comparison is with the hashes recorded in this package and with the list taken before the 0024 work (`scratchpad/verify2/wp1_hashes_before.txt`: the 33 files of 0001 to 0023 and their rollbacks, equal before and after, WP1 and WP1b). The migration and rollback directories are not in any commit.
* The stamps for versions 1 to 23 in `clinical/schema.sql` are unchanged by 0024 (WP1).


## 9. Register position (for the founder; not an approval)

**0024 and the platform plane have no register position of their own: they are unassessed engineering work (section 17).** The statements below concern DATA-11 as frozen at 0022/0023.

DATA-11 stays **FIXED BUT NOT VERIFIED**: the independent assessment and the hospital DBA approval are missing, and this package is neither.
B11 (the suite run as the restricted roles) is **engineering evidence with stated coverage** (`B11_BOUND_ROLE_SUITE_COVERAGE.md`), not a closure.
AUTH-14 stays **FIXED BUT NOT VERIFIED**: the decision-independent scope is verified on bound roles, the policy items are founder decisions.
AUTH-11 stays **FIXED BUT NOT VERIFIED**: the application sets none of the four security headers by decision (it sets only `Cache-Control: no-store` on one-time-secret and platform responses, 17.11 (c)); only the hospital proxy can be checked.

## 10. Known limitations: what was NOT tested

*(Update at the final freeze, 2026-11-29: since this list was written, the whole clinical suite was run on PostgreSQL 16.15 (default), 17.12 (restricted roles) and 15.20 (restricted roles with the second-factor harness), and the Docker Compose stack, image, secrets script and entrypoint were run on scratch data (17.11 (e)); the first bullet and the Docker part of the fourth below are therefore **historical**. Still NOT done, and still true: a real PgBouncer, TLS, the network policy and reverse proxy of a hospital, a managed PostgreSQL, a hospital database, production-size data, replication and failover.)*

* PostgreSQL 15.20 and 17.12 were run for the verification set only (36 files, section 6), not for the whole clinical suite under the bound roles; any server other than these three on Ubuntu / PGDG; replication, hot standby, failover; `pg_stat_statements` and other extensions
  (none installed in the scratch cluster; pgcrypto is present in schema `public`).
* A **real** PgBouncer (not installed and not downloadable through the sandbox proxy): the pooler is simulated in process (one server
  connection serving sequential logical clients, with and without `DISCARD ALL`). Session-mode and statement-mode pooling not simulated.
* The Docker Compose stack, image build, secrets script and entrypoint; TLS; network policy; the reverse proxy and its headers.
* Performance and the cost of the policy initplan on production-sized tables; behaviour under long transactions and load.
* Timing side channels of `bind_tenant*` and of login; brute force against the throttle behind NAT.
* The migration owner / superuser threat; backups; privilege of the OS users that run the application; log shipping.
* Application authorisation (role gates) beyond the HTTP census; clinical correctness; the second-factor cryptography.
* Statements the application issues that only fail under the production roles on rows the test fixtures never create. Round 2 added the whole-suite run
  as the restricted roles (2,517 tests with a routed call, 22,453 request-role and 11,145 authenticator calls) and a static census of every SQL literal against every
  role's privileges; what remains uncovered is listed in `B11_BOUND_ROLE_SUITE_COVERAGE.md` section 8 (DAO-level routing is `SET LOCAL ROLE` on one connection, not a login per
  role; the mass run keeps the MFA pin; four HTTP operations and the geper/api workers have no routed success-path test; statements on rows no suite creates).
* The two server-log tests need the PostgreSQL server binaries as an unprivileged user (or `CLINICAL_TEST_PG_LOG`); without either they skip with the `LOCAL-ONLY:` marker the CI guard tolerates, and the property is then verified on the assessor's machine only.
* Hosted or cloud PostgreSQL variants that restrict `SECURITY DEFINER` owners, `pg_catalog` access or `ALTER ROLE`.

## 11. Questions the assessor must answer

1. Is the owner/migration role, which owns every definer function and bypasses row-level security, kept apart from every application credential
   in the hospital's deployment, and who can read the PostgreSQL log, `pg_stat_activity` and backups?
2. Is the R-1 residual (authenticator can mint for any user) acceptable for the hospital, given the controls (caps, audit) and the absence of a
   database-side password check? If not, is pgcrypto/SCRAM verification inside `mint_session` required?
3. Is the R-2 residual (a compromised worker can start a job for any organisation) acceptable, or is an intake role required?
4. Is the R-7 residual acceptable (the INSERT-only provisioning credential can enrol an Administrator in an existing organisation), or must
   provisioning become a single definer function that only creates new organisations?
5. Do the 31 definer functions of 0022/0023 (69 in the database after 0024; the 38 added by 0024 are not covered by this package, section 17.3), read in full, contain any path that lets a caller choose the organisation, the actor, an identifier or a
   dynamic statement? (The tests assert pinned paths, no dynamic SQL and the privilege matrix; they cannot prove the bodies correct.)
6. Does the binding keyed on (backend pid, transaction id) hold under the hospital's pooler mode, `statement_timeout`, replication and
   prepared-transaction settings (`max_prepared_transactions` was 0 here)?
7. Is a hash in a log or backup (R-3) acceptable given who can reach the database as `clinical_web`/`clinical_worker`?
8. F-1 and F-2 were a class: round 2 found F-6 to F-9 by running the whole suite as the restricted roles. Is the remaining uncovered area (section 10) acceptable, or must a login-per-role run of the whole suite and a real-MFA mass run be required before deployment?
9. Are the proxy header requirements (R-11) enforced on every response class including errors, and is `/healthz` or `/readyz` exempt?
10. Are the password and reset policies (R-10) acceptable for the hospital's own policy, and is `password_reset_required` to be enforced?
11. Does the retirement of `clinical_app` leave any operational job (reporting, support, scripts) that still needs a tenant-wide read, and
    through what audited path will it run?
12. Is the application of 0022 and 0023 in a single maintenance window with the application release acceptable, given that all users must
    log in again and the legacy role stops serving requests (DBA runbook section 7e)?

## 12. Changes since the package was first written (2026-11-28 -> 2026-11-29)

*(The counts in this section, e.g. "31 definer functions now", are as of the second round and before 0024; 0024 is section 17.)*

1. **VF-14, the authenticator's privileges minimised** (migrations 0022 and 0023 edited in place: both are applied nowhere; `schema.sql` stamps regenerated; the two
   checksums changed). Before: table-wide SELECT / UPDATE on `users` and `patient_logins`, SELECT on `organisations`, `role_assignments`, `patients`, `audit_log`.
   After: the exact matrix of `test_verify_data11_tenant_matrix.py::TestTheAuthenticatorReachIsExactlyWhatTheMigrationGave` (column-level; no `patients`,
   `role_assignments`, no SELECT on `audit_log`; cannot write `email`, `org_id`, `disabled`, `is_system_account`). Two new narrow definer functions replace the two
   cross-tenant reads that remained: `auth_role_assignments(user, org)` and `auth_recovery_request_details(org, requester, target)` (31 definer functions now). Every
   authentication flow of the suite (login, patient login, MFA enrolment and recovery, password change and reset, session ending) was re-run under the bound roles.
2. **B11 findings F-6 to F-9** (section 3, round 2): application code changes in `clinical/data_access.py` (`_user_roles_rows`, binding at the start of every
   transaction the audit decorator opens, binding of non-audited reads and ending their transaction, `_create_system_session` commits) and the authenticator's two
   definer reads. No change to any clinical rule, ACMG/AMP criterion or threshold.
3. **New tests**: `test_b11_http_real_login_bound_roles.py`, `test_b11_bound_role_regressions.py`, `test_b11_dao_cross_tenant_census.py`,
   `test_b11_worker_and_compromised_credentials.py`, `test_b11_catalogue_conformance.py`; V1's two "authenticator can read audit_log / patients" tests re-authored with a
   comment (the reach they characterised was removed by VF-14); the migration pin lists (31 definer functions) and the readers census of `role_assignments` updated.
4. **The harness**: `CLINICAL_TEST_BOUND_ROLES=1` (section 6, `B11_BOUND_ROLE_SUITE_COVERAGE.md`).
5. **CI-safe server-log tests** (`clinical/tests/pg_server_log.py`, coverage document section 7).
6. **PostgreSQL 15.20 and 17.12** runs of the verification set (section 6).
7. Corrections to statements of the first writing: R-1 (the authenticator no longer reads `patients` / `audit_log`), R-6 (the owner-connection suite is no longer the only
   large evidence base), T-21, Q8, "29 definer functions" (now 31).

## 13. Architecture and threat model: current state

Sections 2 (roles, tables, functions, token flow, binding flow) and 5 (threat model T-1 to T-28) are current as of this section's date; the changes are the rows and
cells marked VF-14 / B11 in them. The trust boundary list of section 4 is unchanged (superuser, migration owner, host, image, TLS are trusted and NOT defended).

**The remaining accepted risks, restated for the assessor** (none is a pass): R-1 (compromised authenticator can mint a session for any active unlocked non-system user,
and reads every organisation's credential columns because it verifies every organisation's passwords: VF-14 removed everything else it could read, it did not and cannot
remove this); R-2 (worker binds any organisation, one per transaction); R-3 (a token hash is a bearer at SQL level for a caller that can already reach the database as web /
worker); R-7 (the INSERT-only provisioning credential can create organisations and write audit rows for any organisation); R-8 (bound web is tenant isolation, not least
privilege per request); R-10 and R-11 (founder decisions / the hospital proxy). The harness limits are in `B11_BOUND_ROLE_SUITE_COVERAGE.md` section 8.

## 14. Rollback instructions (hospital DBA; scratch-verified only)

Order is the reverse of application. Nothing here is executed by the migration runner; `schema_migrations` is deleted by the administrative account after each.

**If 0024 was applied it is rolled back FIRST, and that rollback is destructive for the new tables** (it drops `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and `clinical_private.operator_binding`; every operator account, operator session, backup code and invitation is discarded; section 17.8, `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 6):

```bash
psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql   # ONLY if 0024 is applied; first
psql "$CLINICAL_BOOTSTRAP_DSN" -c "DELETE FROM schema_migrations WHERE version = 24"
psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f clinical/migrations_rollback/0023_application_cutover_legacy_role_retirement.rollback.sql
psql "$CLINICAL_BOOTSTRAP_DSN" -c "DELETE FROM schema_migrations WHERE version = 23"
psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f clinical/migrations_rollback/0022_database_authenticated_tenant_isolation.rollback.sql
psql "$CLINICAL_BOOTSTRAP_DSN" -c "DELETE FROM schema_migrations WHERE version = 22"
```

* 0023's rollback restores `clinical_app` and `clinical_retention` exactly (from the snapshot taken inside the migration) and **re-opens their tenant bypass**: use it only to
  put the pre-cutover application back. It also drops the 18 functions 0023 created, including `auth_role_assignments` and `auth_recovery_request_details`.
* 0022's rollback removes the policies, the binders, the token-hash columns (sessions minted with a hash lose it), `clinical_private` and the new roles' privileges
  (a table-level REVOKE also removes the column-level grants VF-14 introduced). The three roles are cluster objects and are left in place: revoke LOGIN or `DROP ROLE` them
  per the runbook. Take `pg_dump` of the affected tables first (runbook section 4).
* Verified on scratch: `test_verify_data11_migrations_and_rollback.py` (catalogue after rollback equals the catalogue before the migration; the data digest is unchanged;
  the migration applies again), on PostgreSQL 15.20, 16.15 and 17.12. Not verified: a rollback on a database with production-size data or under load.

## 15. Known limitations (summary; the detailed list is section 10)

*(Historical for the Docker part and the PostgreSQL 15 / 17 part: see the update at the head of section 10 and 17.11 (e). The rest stands.)*

Single-server scratch evidence; no real PgBouncer, TLS, network policy, hospital database, backup or failover; the DAO-level role routing is `SET LOCAL ROLE`, not a login
per role; the mass run keeps the MFA pin; four HTTP operations and the geper/api workers have no routed success-path test; statements on rows no suite creates are unproved;
no independent assessment and no hospital DBA approval exist.

## 16. File integrity table

*(Updated 2026-11-29: the table of section 8 was first re-measured at 16:37Z (WP7) and **again by script at the final freeze, at the time stated in section 8 (WP13)**, after the Administrator-grant step-up, the break-glass recovery, the hardening and the CI exclusion of 17.11 had landed; 0024 and its rollback were added. Section 8a lists the files whose hash differs from W5's measurement, section 8b the files added since, section 8c how 0001 to 0023 were shown byte-identical. The hashes are still the engineering side's own measurement; `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` and the handoff manifest are generated by the coordinator after this refresh and are not part of this table.)*

**To be re-computed by the lead at the freeze.** The table in section 8 is the engineering side's own measurement at the time of the last edit by worker W5 (a
locally computed SHA-256 is an integrity check of what was measured, NOT authentication of the publisher). `clinical/schema.sql` and `clinical/data_access.py` are shared files
that other workers edit: re-hash before relying on a value.

---------------------------------------------------------------------------------------------------------------------------------------

## 17. Migration 0024 and the platform plane: what changed since the frozen 0022/0023 package

**Delimiter.** Sections 1 to 16 are the package as frozen for 0022 and 0023. **This section is new (2026-11-29) and is the only part of this document that speaks about 0024.** It was written by the engineering side from the migration file, the engineering records
`scratchpad/verify2/WP1.md`, `WP1b.md`, `WP2.md`, `WP3.md`, `WP6b.md` and `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md`; the counts were re-derived by reading `clinical/migrations/0024_platform_operators_and_onboarding.sql` and `clinical/schema.sql` (section 17.3). The measured results
quoted in 17.1 to 17.10 were **not re-run for this document** (they are the records of the named workers); the final verification numbers of 17.11 (e) are the records of workers F1 and F2, also not re-run for this document. **0022 and 0023 remain frozen. 0024 is new, NOT independently assessed, NOT reviewed by any hospital DBA, and never run on a hospital database.** Nothing here is an approval, a pass or an assessment.

Migration 0024 `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` (1,718 lines), rollback `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` (136 lines), `clinical/schema.sql` `dc105eef4d2beda108c4f033e747d132cdec033555186b178bfa9705bbfd752c`
(the schema block for version 24 is regenerated from the migration; the stamp is `(24, 'platform_operators_and_onboarding', '9b72fbb9...d242')`). The migration was edited in place **once** after its first version (`4729fc1c9190aa532ca16f2bab0fd63bccb22bcac9882804901bb25f94fc8ffb`, rollback `e0181909eb19b43040e156f96649c785a0df045a56050fc63c1ccd0200308039`),
because it had never left scratch databases: WP1b's two defects (the `country` length refusal; the platform role's reads not tied to the operator binding). Any record quoting the first hashes is stale.

### 17.1 What changed, in numbers (every number is stated as of 2026-11-29; the 0023 value is what sections 1 to 16 say)

| | At 0023 (frozen package) | After 0024 | Where the number comes from |
|---|---|---|---|
| Migrations | 23 | **24** | `clinical/migrations/` |
| Application / platform roles | 5 (`clinical_web`, `_worker`, `_auth`, `_retention`, `_app`) | **6** (+ `clinical_platform`) | 0024 section 1; `schema.sql` |
| `SECURITY DEFINER` functions in schema `public` | 31 | **69** (+38) | counted in the migration (38 definer headers) and in `schema.sql` (69 definer headers); WP1b; WP6b read 69 from the Docker stack's catalogue |
| of the 38: executable by a role | - | **30**: 22 `platform_*` to `clinical_platform`, 5 `tenant_*` to `clinical_web`, 3 `auth_*` to `clinical_auth` | `GRANT EXECUTE` lines of the migration (30) |
| of the 38: internal, executable by no role | - | **8** (`_invitation_expire_stale`, `_operator_bind`, `_organisation_apply_patch`, `_platform_audit`, `_platform_operator`, `_platform_operator_admin`, `sessions_require_active_organisation`, `purge_operator_binding` (owner only)) | 38 - 30 |
| `CREATE FUNCTION` statements | - | 40 (the 38 definers + 2 trigger functions that are **not** definers: `organisations_maintain`, `role_assignments_no_self_approver`) | the migration |
| Organisation-scoped tables (`org_id`, RLS, `tenant_bound`) | 40 | **41** (+ `staff_invitations`) | WP1; WP6b: "41 tables with `org_id`" |
| New tables without `org_id` | - | 3 operator tables in `public` (`platform_operators`, `platform_operator_backup_codes`, `platform_sessions`) + `clinical_private.operator_binding` | the migration |
| Columns added to `organisations` | - | 27, with 10 CHECK constraints and 2 partial unique indexes | the migration |
| `MIGRATION-ASSERT:` post-conditions in the migration | 18 in 0023 | **29** | `grep -c` |
| Triggers added | - | 4 on 3 functions | the migration |

### 17.2 The sixth role, `clinical_platform`

Created `NOLOGIN` by the migration if absent (a `DO` block with a clear message if the executing role cannot create it); LOGIN and a password are given only if the operator plane is deployed (`clinical-platform-init` in the shipped Compose file, `python -m clinical.bootstrap`). It holds **no privilege on any clinical table**
(asserted by post-conditions: not `patients`, `users`, `sessions`, `reports`, `totp_backup_codes`; not `token_hash` of `staff_invitations`; no USAGE on `clinical_private`; it cannot execute `bind_tenant_by_hash`, `mint_session`, `auth_invitation_activate`). It may execute exactly its 22 `platform_*` functions. Its table reach is the three read policies and the
operator tables of 17.6. It is the sixth role in every bypass and privilege-matrix parametrisation of the verification suite (17.7).

### 17.3 The 38 definer functions, and the four that write across tenants (reviewed with the R-7 questions: engineering reading, NOT an assessment)

All 38 pin `SET search_path = pg_catalog, public, pg_temp`, have EXECUTE revoked from PUBLIC and granted per role, and are held by the same structural census as the earlier 31 (`test_verify_data11_privileges_and_bypass.py`: no dynamic SQL, no unqualified relation, the exact EXECUTE matrix; the census also caught two of the author's own messages, which were reworded).
**The census cannot prove a body correct** (question 5 of section 11 applies to all 69).

The migration author's own design note (`ONBOARDING_DESIGN.md` section 5, point 2b) says that four of them **write across tenants by design** and are "the same kind of reach as the provisioning credential (R-7)", to be reviewed with the same question: *can a caller of this function reach an existing tenant's data or take over an existing administrator?* The engineering reading
of the function bodies as they are now (an assessor must read them in full):

| Function (caller) | Who chooses the organisation, the actor, identifiers | What it writes | Existing tenant's data / existing administrator? |
|---|---|---|---|
| `platform_register_organisation` (bound operator) | the actor is read from the operator binding (`_platform_operator()`), never an argument; the new `org_id` is generated inside (`gen_random_uuid()`); the caller supplies only name, code and profile data, validated (key allow-list, length and country CHECKs) | **one new `organisations` row** (`status = 'pending'`) and one audit row | writes no existing tenant row and reads no clinical data; a duplicate name or code is refused by the unique indexes |
| `platform_set_organisation_status` (bound operator) | the operator names the target organisation (by design: the platform acts on hospitals); the actor is the bound operator | `organisations.status` and provenance; **terminates every live staff and patient session of that organisation** on suspension; reactivation needs a request by a **different** operator within 72 hours (two-person rule); a `pending` organisation cannot be activated here | no clinical row is read or written; **a compromised, bound operator session can suspend any hospital (availability, not confidentiality)** |
| `platform_invite_initial_administrator` (bound operator) | the operator names the organisation; the token hash comes from the platform service (32 bytes, expiry at most 14 days) | one `staff_invitations` row (purpose `initial_administrator`, role `Administrator`) | **refused when the organisation already has an active Administrator**, when it is suspended, when the address is already a user of it (case-insensitively) or holds a pending invitation: this route cannot add an Administrator to a hospital that has one. It can create the **first** one (including after every administrator was disabled, which is the intended recovery); the operator side knows the plaintext token (the first-administrator handover residual of `ONBOARDING_DESIGN.md` 2d), and the operator chooses the e-mail address |
| `auth_invitation_activate` (`clinical_auth`, with the token hash) | the organisation, the e-mail, the roles and the assigner come **from the invitation row found by the hash**, not from an argument; the new user id is generated inside | one `users` row (with the supplied password hash and second-factor secret), backup-code hashes, the invited `role_assignments` (an `Approver` row carries the invitation's recorded basis; the assigner is the invitee for an initial administrator, the inviting Administrator otherwise, re-checked still active), the invitation marked `accepted`, a `pending` organisation set `active`, audit rows | refuses an expired, revoked or used invitation, a non-`pending`/`active` organisation, an initial-administrator invitation for an organisation that already has an active Administrator, a staff invitation whose creating Administrator is no longer an active Administrator, and an address already in use in that organisation: the same generic 28000 for every refusal |

The other four writing/reading groups are narrower: the operator-account functions (`platform_operator_propose`, `_approve`, `_activate`, `_set_disabled`, `_issue_activation`, `_recovery_request`, `_recovery_approve`, `_change_password`, `platform_bootstrap_create_operator`) touch only the operator tables (a two-person approval; no tenant row);
`platform_session_*`, `platform_bind_session`, `platform_mint_session` are the operator session pair of 17.6; the five `tenant_*` functions (`clinical_web` only; the actor and organisation come from the tenant binding) create, revoke and re-send **the bound organisation's own** invitations, update its profile (`tenant_organisation_update_profile`) and issue a password-reset invitation; `platform_update_organisation`
edits the operator-editable profile fields with optimistic concurrency. **The assessor must read each of the 38 in full**; the test files `test_onb_db_*.py` (8b) are the author's evidence, including a negative-control break of each load-bearing control.

### 17.4 Effect on risk R-1, and `clinical_auth`'s other new reach

`clinical_auth` gains **three EXECUTEs**: `auth_invitation_lookup(hash)` (read-only: for **one valid pending hash** it returns that invitation's id, organisation id and name, address, purpose, proposed roles, expiry and target user, and zero rows for anything else; it cannot enumerate and returns no token), `auth_invitation_activate(...)` and `auth_password_reset_complete(hash, password_hash, ip)`; and `SELECT (status)` on `organisations` (to refuse a login into a non-active organisation).
Effect on R-1 (the R-1 row above carries the same text): a compromised authenticator **cannot enumerate, create or re-send invitations** (it has no table privilege on `staff_invitations`; it can look one up only by presenting its token hash); what it gains is the ability to complete the activation of an invitation **whose token hash it holds**, which is a bearer property of the token hash comparable to R-3, not a new read. It still cannot read clinical tables, `staff_invitations`,
`sessions`, or bind a tenant. The existing R-1 residual is unchanged: it still reads every organisation's credential columns and can mint a session for any active unlocked user, up to the caps. Two further 0024 facts that touch the authenticator: the organisation-aware login resolves an address inside one organisation
through the unique index of 17.6, and the mint path refuses a non-active organisation (trigger of 17.6).

### 17.5 Narrowing of `clinical_web` and `clinical_worker` on `organisations` (a tightening, stated, not silent)

Before (0022/0023): table-wide SELECT, INSERT, UPDATE on `organisations` for both roles (the **R-8** row above says so: "`organisations` (UPDATE, table-wide)"). After 0024: `REVOKE ALL ON organisations FROM clinical_web, clinical_worker`, then **column-level SELECT** on the non-operator columns only (not `deployment_label`, `deployment_notes`, `created_by_operator`,
`status_changed_by_operator`, `status_reason`, `reactivation_*`); `clinical_web` keeps `UPDATE (disabled)` (the one write `disable_organisation` makes); the worker keeps no write; **neither has INSERT**. `clinical_app` keeps its INSERT-only grant. **Read together with R-8: the "table-wide UPDATE on `organisations`" it names no longer exists after 0024.**
Post-conditions assert each of these. Consequence for a deployment: `SELECT * FROM organisations` as either role now fails `42501`; **a pre-0024 application image against a 0024 database was not run** (unverified). The rollback restores the table-wide grants.

### 17.6 Triggers, RLS policies, operator sessions, the unbound residual, and the case-insensitive e-mail index

* **Triggers (4, on 3 functions).** `trg_organisations_maintain` (status and `disabled` kept in step; `org_code` immutable; a tenant role cannot take a non-active organisation to `active`); `trg_sessions_org_active` and `trg_patient_sessions_org_active` (no new session for an organisation whose status is not `active`; the function is a definer);
  `trg_role_assignments_no_self_approver` (an application role cannot insert an `Approver` assignment whose assigner is the assignee).
* **RLS.** `staff_invitations` is the 41st organisation-scoped table: `tenant_bound` (web, worker), `tenant_bound_retention`, `auth_all` (the authenticator; it holds no table privilege on it, so the policy grants nothing), and `platform_initial_administrator`. `organisations` and `audit_log` gain the SELECT-only `platform_read`.
  **The three platform read policies (`organisations`, `audit_log` operator rows, `staff_invitations` initial-administrator rows) require `platform_operator_is_bound()`** (SQL, STABLE, definer, EXECUTE for `clinical_platform` only): true only when `clinical_private.operator_binding` holds a row for (this backend pid, **this transaction id**) whose operator is still `active`; it never raises,
  so an **unbound read returns zero rows**, the shape of the tenant policies with `bound_tenant()`. (This was WP1b's second defect: the first version of 0024 left these reads at `USING (true)` and the application's bind was the only gate. Negative controls: predicate constant true: 14 tests red; policy back to `true` on `organisations`: 15 red; on `audit_log`: 11; on `staff_invitations`: 9.)
* **Operator sessions are a second session kind.** `platform_sessions` (hash only; no `org_id`; no privilege and no policy for any role, read and written only by the definer functions) and `clinical_private.operator_binding` (the `(backend pid, transaction id) -> operator` binding, twin of `tenant_binding`; no application role can open it). An operator token is not a tenant token: the platform role cannot call `bind_tenant_by_hash`, and no tenant role can call `platform_bind_session`.
  A janitor, `purge_operator_binding()` (owner only), is scheduled next to `purge_tenant_binding()` (`python -m clinical.maintenance purge-bindings` calls it).
* **THE DOCUMENTED RESIDUAL (decided, not forgotten; WP1b amendment A3).** `platform_operators`, `platform_operator_backup_codes` (policy `platform_all`, true) and `schema_migrations` stay **readable by `clinical_platform` without an operator binding**, because the platform service verifies operator passwords and second-factor codes itself, before any session exists, so nothing can be bound yet; `/readyz` reads `schema_migrations` with no session.
  A compromised platform process can therefore read every operator's password hash, encrypted second-factor secret and backup-code hashes and (holding the key shares) verify codes, and can lock operator accounts (five wrong passwords). It still cannot read any hospital clinical table and cannot write without a bound active operator. Closing it means moving the credential check into the database (pgcrypto or SCRAM): a founder and DBA decision, **not made**.
  The residual is pinned by `TestWhatStaysReadableWithoutABindingAndWhy` (`test_onb_db_bound_reads.py`).
* **The case-insensitive e-mail unique index.** `users_lower_email` (`lower(email)`, not for system accounts) and the **unique** `users_org_lower_email_unique (org_id, lower(email))`. The migration **refuses** (SQLSTATE 23505, nothing changed) if one organisation already holds two accounts whose addresses differ only in letter case. `python -m clinical.migrate --preflight` and
  `python -m clinical.migration_preflight --details 24` report it (identifiers and counts only, never an address; the data-check count moved from 14 to 15). The data owner decides which account stands; **GEPER never repairs a row.** Scratch and new databases are empty; no hospital database was inspected.

### 17.7 Pins that moved, and why (each carries a comment naming 0024 or WP1b; none relaxed; the platform-policy pin and the unbound-read pin were made stricter)

| File | What the pin said at 0023 | What it says now | Why |
|---|---|---|---|
| `verify_data11_support.py` | 5 roles | 6 (`PLATFORM`); seed overrides for `staff_invitations` | a sixth role; the invitation CHECKs cannot be guessed by catalogue-derived seeding |
| `test_privilege_boundary.py`, `precutover.py` | 5 roles; pre-cutover = rollback 0023; `UPDATE organisations` probed as table-wide | 6; rollback 0024 then 0023; `UPDATE (disabled)` probed + a companion test that every other column is refused | reverse order; column-level `UPDATE` |
| `test_verify_data11_migrations_and_rollback.py` | 23 migrations, `range(1, 24)`, history 23, replay `(22, 23)`, data test staged 21 -> 22 -> 23 | 24, `range(1, 25)`, 24, `(22, 23, 24)`, staged to 24 with 0024's own rollback proof | chain length |
| `test_verify_data11_privileges_and_bypass.py` | 31 definer functions; `5 * 31 - ...`; 1 trigger function; 5 roles in every bypass | **69** (68 after WP1, +`platform_operator_is_bound` in WP1b); `6 * 69 - ...`; 2 trigger functions; 6 roles; `EXPECTED_EXECUTE` +38 entries | 38 functions, a sixth role, a second definer trigger function |
| `test_verify_data11_tenant_matrix.py` | 40 tables; "only `schema_migrations` has no `org_id`"; 5 roles; authenticator `organisations` | 41; + the 3 operator tables; 6; + `staff_invitations` for the worker; `SELECT (status)`; **+ the three platform policies, each must contain `platform_operator_is_bound` (stricter than the earlier literal `true`)** | `staff_invitations`, platform plane, grants |
| `test_b11_catalogue_conformance.py` | partition of refusals | + organisation writes closed to web/worker (INSERT both; UPDATE worker only), + 3 authenticator functions, + `platform_*` = operator plane | grant narrowing, new functions |
| `test_stab_data11_application_cutover.py` | 40 tables; readable 37; "web/worker hold what clinical_app held" | 41; 38 (web) / 37 (worker); `organisations` column-level replacements asserted exactly | same |
| `test_stab_data11_database_authenticated_isolation.py` | `migrate()` to latest | to 23 explicitly | the test is about 0022/0023 |
| `test_stab_migrations_0014_0017.py` | row digest | per-table exclusion of the 27 added `organisations` columns | added columns |
| `test_callset_migration.py` | definer function list (31) | 69, sorted, each new name commented | pin by name |
| `test_rem_data_preflight.py` | 14 data checks | 15 | version-24 check |
| `test_w147_*`, `test_w149_*` | 41 tables seen / 3 hidden from web; 7 tables without a composite key | 45 / 6 hidden; 8 (`staff_invitations`) | 4 new tables |
| `test_onb_platform_failclosed.py` (WP1b) | **an unbound `GET /platform/organisations` was 200 with rows (the documented residual then)** | **the opposite**: unbound list is 200 with `items == []`, the single organisation and invitation list are the one 401 | reads tied to the binding |
| `test_onb_platform_privileges.py`, `test_onb_db_privileges.py` (WP1b) | unbound `count(organisations) >= 1`; 21 platform functions | `== 0` + a bound control test; 22 | policies; one more function |
| `test_onb_db_organisations.py` (WP1b) | `country: "FRA"` raised 22001 | 23514 `organisations_country_code` (+3 cases) | defect 1 |
| `MIGRATION_0014_0017_DBA_RUNBOOK.md` | no 0024 | section 7f (counts 69 / 38 / 30 role-facing) | a test requires every migration to be named |

**Open and not mine (state at WP1b, updated at the final freeze):** `test_stab_data11_application_cutover.py::TestTheWiringIsPinned::test_the_login_routes_use_the_authenticator_dependency_and_nothing_else_does` was **red** in every WP1b run (`Depends(_get_auth_data_access)` counted 8 vs 4 in `auth_endpoints.py`), a pin owned by the tenant-HTTP work and unrelated to 0024. **It was not among the failures of the final full runs (17.11 (e): 6,457 passed in each of the three configurations, the only failures being the two timing flakes named there); it was not re-run here (no database).** The file was edited after WP1b (section 8a).

### 17.8 Rollback of 0024 is destructive for the new tables

The runner is forward-only; the DBA runs `clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql` by hand, in one transaction, **before** any rollback of 0023, then `DELETE FROM schema_migrations WHERE version = 24`. It **DROPs** `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and `clinical_private.operator_binding`:
**every operator account, operator session, backup code and every invitation (accepted, pending, revoked) is permanently discarded**; `audit_log` rows stay (append-only) but the operator ids they carry then name nothing; the 27 added `organisations` columns are dropped (a hospital's profile, `org_code`, status reason and provenance are lost; a `pending` or `suspended` hospital keeps `disabled = true`).
Clinical data is untouched. `clinical_platform` stays with every privilege revoked. `clinical_web`/`clinical_worker` regain the table-wide SELECT, INSERT, UPDATE on `organisations`. **Take a backup and export first.** Reapplying restores the structure, not the data. Detail: `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 6; section 14 above has the command order.

### 17.9 Evidence for 0024 and its limits (scratch PostgreSQL only; nothing here is an assessment)

| Run | PostgreSQL | Result | Record |
|---|---|---|---|
| **Current migration (`9b72fbb9...`, WP1b):** 43 DB-level pin files + every `test_onb_db_*` + `test_onb_platform_*` | 15.20 | 1,910 passed, 2 skipped, **1 failed** (the unrelated wiring pin of 17.7) | WP1b.md |
| same | 17.12 | 1,910 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| same + `test_onb_dao_*` | 16.15 | 2,226 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| bound-roles harness `CLINICAL_TEST_BOUND_ROLES=1`, 56 files | 17.12 | 1,769 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| bound-roles + MFA harness, same files | 15.20 | 1,769 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| First migration (`4729fc1c...`): DATA-11 set + new `test_onb_db_*` + pin files | 15.20, 17.12 / 16.15 | 1,646 passed, 2 skipped, 0 failed each / 1,711 passed, 2 skipped, 0 failed | WP1.md |
| full default clinical suite, once, **against the first migration** (5,714 collected) | 16.15 | 5,702 passed, 4 failed, 6 errors, 2 skipped; each failure analysed (3 pins moved by 0024, re-derived and green afterwards; 1 owned by the data layer, since fixed per WP3.md; the 6 errors environmental) | WP1.md |
| migration chain by a **non-superuser owner** (`CREATEROLE`): apply 1 to 24, `inspect_state` ok, rollback 0024, reapply | 17.12 | all ok | WP1.md |
| fresh chain; **upgrade from 0023 with data** (every pre-existing value unchanged; a disabled organisation becomes `suspended`); repeat refused; rollback and reapply (catalogue and data digest equal); `schema.sql` equivalence | 15.20, 16.15, 17.12 | green | `test_onb_db_migration.py`, `test_verify_data11_migrations_and_rollback.py` |
| negative controls (break a control on a copy, see red) | 15 to 17 | WP1: 7; WP1b: 10; WP2: 9; WP3: 10; none touched a tracked file | WP files |
| **Docker** (shipped Compose, a scratch Dockerfile copy of `Dockerfile.slim` for the proxy CA): `clinical-init` applied migrations 1 to 24 from empty volumes (verdict OK, `/readyz` 200 on both services); stack checks 95/95; HTTP scenarios 298/298 (1,262 requests); total 393 PASS, 0 FAIL; read from the stack: 41 `org_id` tables, 132 policies, 69 definer functions | 16.15 | one run, by worker WP6b | WP6b.md |

`ruff` and `mypy` were clean in the WP1b run. The two skips are `pg_server_log.py` (LOCAL-ONLY: PostgreSQL refuses to run as root there).

**What was NOT done, so nobody assumes it was:**

* **No independent assessment** of 0024, the platform role, the platform plane or the new application code. **No hospital DBA has reviewed or approved the migration or its rollback**, and no hospital approval of the platform plane is recorded anywhere.
* **Section 6's counts are the 0022/0023 results on the frozen files; they were not re-measured on the files as they now are by this document.** The 0024-era counts are the table above. The 1,910 / 2,226 / 1,769 runs **predate the last edits by other workers**; when this table was written no full-suite run of the final tree was claimed. **Full-suite runs of the final tree were made afterwards (17.11 (e): 6,457 passed, 2 skipped in each of three configurations), except that the last correction to a test (the TOTP-boundary flake) came after them.**
* Not run: PgBouncer with 0024 (the binding functions are transaction-scoped by design, which is an argument, not a result); a managed PostgreSQL; PostgreSQL versions other than 15.20, 16.15 and 17.12; a **pre-0024 application image against a 0024 database**; a database with production volume; lock timing of the `users` index build and of the `organisations` rewrite on a large table; a real reverse proxy and TLS.
* Docker: one run (WP6b) of migrations 1 to 24 **together**, not stage by stage (the staged sequence of the B4 package, section 7a of that document, was run for 0014 to 0023 only); the processing workers were not run in that stack (the worker role was exercised at database level only). **A second, complete Docker run of the final tree was made afterwards (17.11 (e)); the same two limits stand.**
* Open findings recorded by WP6b at the time of writing, none a database finding: the platform service's validation 422 echoed the request body (open then); granting `Administrator` by invitation needs no fresh authenticator code (a founder decision, D5). **Both were addressed after this table was written: the no-echo route class and the step-up of 17.11 (a) and (c); the final Docker run checked the first (Z.5 to Z.8), the DAO and HTTP tests of 17.11 (a) check the second.** Neither is an assessment.
* The documented residual (17.6) is accepted by the design, not removed.

### 17.10 Questions added for the assessor (for 0024 and the final freeze; the questions of section 11 still apply; 19 and 20 were added by 17.11)

13. Do the four cross-tenant-writing functions of 17.3, and the other 34 definer functions of 0024, read in full, let a caller choose the organisation, the actor, an identifier or a statement beyond what 17.3 says? In particular, can any role other than a bound active operator reach `platform_set_organisation_status` or `platform_invite_initial_administrator`, and can a bound operator reach tenant clinical data by any path?
14. Is the R-1 growth of 17.4 (a holder of a valid invitation hash can complete its activation through `clinical_auth`) acceptable, and is the first-administrator handover (the operator side knows the plaintext token) acceptable for a hospital?
15. Is the documented residual of 17.6 (operator credential tables readable by the platform role without a binding) acceptable, or must the credential check move into the database?
16. Does the binding keyed on (backend pid, transaction id) for operators hold under the hospital's pooler mode (not run with 0024), and is `purge_operator_binding()` scheduled?
17. Is a compromised operator session able to cause more than an availability loss (suspending a hospital, terminating its sessions)? Is the two-person rule for reactivation and operator approval sufficient?
18. Is the destructive rollback of 17.8 acceptable to the hospital, given what is discarded?
19. **(NEW at the final freeze, 17.11 (b); privileged surface the assessor has not seen.)** Is the break-glass bootstrap-code recovery acceptable as a control? Its gate is the owner / administrative credential plus two typed names (one hospital authoriser, one independent GEPER Security verifier) with a reference each, which **no software can verify as real people or real records**. Is the **audit-derived limit** (at most 3 re-issues per operator, counted from the append-only `audit_log` rows `platform_bootstrap_code_reissued`, which the same owner credential could in principle alter) sufficient, or must the limit and the recovery itself be enforced by something the owner credential cannot rewrite? Is it acceptable that a Compose job (`clinical-platform-recovery`) exists that mounts the owner DSN secret, or must the command be run only from a DBA's own host?
20. **(NEW at the final freeze, 17.11 (a).)** The Administrator-grant and reset-resend step-up is an **application-level** control (tickets checked in `clinical/data_access.py`; no database function enforces it, no migration changed). Is that sufficient given that a caller who already holds `clinical_web`'s database credential is not constrained by it (risk R-8), or must an Administrator grant be a single definer function that checks the factor itself?

### 17.11 Changes after the first 0024 write-up (final freeze)

Written 2026-11-29 by the engineering side (WP13) from the work packages' own records (`scratchpad/verify2/WP9.md`, `WP10.md`, `WP11.md`, `F1.md`, `F2.md`) and from reading the files named below. **Nothing in this subsection is an assessment, an approval or a pass.** None of these changes touches a migration, a rollback or `clinical/schema.sql` (section 8c; 0024 is still `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242`). The hashes of the changed files are in sections 8, 8a and 8b.

**(a) Application-level step-up for Administrator grants / revocations and password-reset invitation resends** (`clinical/data_access.py`, `clinical/admin_endpoints.py`, `clinical/onboarding_endpoints.py`; tests `clinical/tests/test_onb_stepup_admin_grant_dao.py` (54) and `test_onb_stepup_admin_grant_http.py` (14)).

* Every **grant of the Administrator role** (the role route, and a staff invitation whose proposed roles include Administrator, which also covers an Approver proposed in the same invitation), the **revocation of an Administrator**, and the **resend of a password-reset invitation** (and of a pending invitation that proposes Administrator) require a fresh second-factor confirmation that yields a **ticket**. (The earlier D5 step-up already covered `approver_grant`, `administrator_revoke`, `password_reset_invite` and `contact_change`; the two purposes appended now are `administrator_grant` and `privileged_invitation_resend`, `STEP_UP_PURPOSES` in `data_access.py`.)
* The ticket is authenticated encryption under the deployment's TOTP key, never reaches a client, and is **bound to the acting user, the organisation, the act and the target** (the target user id, the lower-cased invitee address, or the invitation id), is valid **120 seconds** (`STEP_UP_TICKET_SECONDS`) and **once**: the act records the ticket's random reference in its own `admin_step_up_verified` audit row (same transaction, after the act succeeded) and a ticket whose reference is already in a committed row is refused, with a per-reference advisory lock so two racing requests cannot both pass. No new table, no migration.
* Audited: `admin_step_up_verified` (written by the act, so it exists iff the act committed; also written by the four older gated acts) and `admin_step_up_refused` (a code that was not accepted at ticket issue, or a ticket that was missing, invalid, for another user, organisation, act or target, expired or already spent: a fixed reason word, committed before the refusal is raised). The HTTP answer is the same 403 `step_up_failed` for every failure. Both actions are in the activity allow-list with fixed detail keys; the `step_up_ref` is never shown.
* **The plain `assign_role` refuses `Administrator`** (it needs a private single-use mark that only `assign_role_confirmed` sets for exactly that actor, organisation and target), so a code path that forgets the ticket fails closed. The HTTP layer holds no list of sensitive acts (a structural test pins that).
* Not changed, stated so nobody assumes otherwise: the provisioning CLI (break-glass by design), the platform operator's initial-Administrator invitation (17.3), and the MFA-recovery step-up (its own rows). **This is an application control: it does not constrain a caller that holds `clinical_web`'s database credential (R-8) and no database function enforces it** (question 20). One decision of the package is flagged for the founder in `WP9.md`: the resend of a pending invitation that proposes Administrator is also gated (one condition in `resend_invitation`).

**(b) Break-glass bootstrap-code recovery (`reissue-code`; NEW privileged surface: no assessor has seen it)** (`clinical/platform_bootstrap.py`; Compose job `clinical-platform-recovery` in `docker-compose.clinical.yml`; test file `clinical/tests/test_onb_platform_bootstrap_recovery.py`, 53 tests; procedure in `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` section 4.4; residual R5a in `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md`).

* **What it is.** A command-line path, `python -m clinical.platform_bootstrap reissue-code --email ... --operating-context ... --hospital-authoriser ... --hospital-authorisation-reference ... --geper-security-verifier ... --geper-security-verification-reference ... --yes`, that re-issues the activation code of a **bootstrap custodian who never activated** (status `pending_activation`, no password or authenticator, no platform session) when the first codes lapsed and **no `operator_admin` is active**. It is not a route; it does not exist over HTTP.
* **Credential.** It reads `CLINICAL_BOOTSTRAP_DSN`, the **administrative / owner DSN** of `clinical.bootstrap`, `clinical.migrate` and `clinical.maintenance` (not `CLINICAL_PLATFORM_DSN`), and **refuses the application roles by name** (`clinical_platform` and the five others). It also requires EXECUTE on `_platform_audit`, UPDATE on `platform_operators`, SELECT on `audit_log` and `platform_sessions`, **and exemption from row security** (superuser, `BYPASSRLS`, or the owner of the tables with RLS not forced; without that a non-owner role would see no rows and the "no active admin" and limit checks would fail open); a non-superuser owner is accepted.
* **Two attestations, two roles.** Exactly one **hospital authoriser** and one **independent GEPER Security verifier**, each with a mandatory **reference**; the two names must differ and the two references must differ (case and whitespace insensitive). Missing or blank roles, over-long values, a missing operating context and a malformed e-mail are refused (audited). **No software can verify that a typed name is a real, authorised hospital representative or an independent GEPER Security person, or that a reference is a real record.**
* **The code.** `secrets.token_urlsafe(32)` (256 bits, 43 characters), **bcrypt-hashed** (cost 12) before storage, valid **24 hours** (database clock), printed **once on stderr** (stdout carries only the operator id), never written to an audit row, a log or a dump; the previous code stops working at once. A failed-login lock-out is not cleared by it.
* **Limits.** At most **3 re-issues per operator**, **counted from the audit trail** (successful `platform_bootstrap_code_reissued` rows for that operator id); the command locks `platform_operators` (`SHARE ROW EXCLUSIVE`, 15 s lock timeout) so nobody can activate or appear as admin between decision and update; with an active `operator_admin` the command refuses and names the normal authenticated route `POST /platform/operators/{id}/activation-code`.
* **Audit.** The UPDATE and its audit row (`platform_bootstrap_code_reissued`: both attestation roles and references, operating context, expiry, `reissue_number`, OS user, host) are written **in one transaction** through the internal `_platform_audit`; every refusal writes `platform_bootstrap_reissue_refused` (a fixed reason word, operator id when known, OS user, host) in its own committed transaction, and a refusal that cannot be recorded is exit 1. Exit codes: 0 re-issued; 1 database error, nothing changed; 2 refused before any change or audit (no DSN, no `--yes`, wrong role or privilege); 3 refused by a rule (audited); 4 invalid input (audited).
* **Compose job `clinical-platform-recovery`** (profile `ops`, one-shot, `restart: "no"`): its entrypoint is that command; it holds **only** the secret `clinical_bootstrap_dsn` (environment `CLINICAL_BOOTSTRAP_DSN_FILE`), only the `db` network, no published port, the shared hardening (read-only root filesystem, all capabilities dropped, `no-new-privileges`, uid 10001), 256 MB, 0.5 CPU, 64 pids. It is a **separate job on purpose**: the routine custodian job `clinical-platform-bootstrap` holds only the platform DSN and a test pins that it never holds the owner secret. (The Docker drill of 17.11 (e) inspected this configuration on a running stack.)
* **Residuals, stated.** (1) **The owner credential is the root of trust** (the same position as D8 and the owner threat of section 4): whoever holds it can already do what this command does; the command is audited, not preventable, and its limit is only as strong as an audit table that credential could alter. (2) The two names and references cannot be verified by software (above). (3) The code appears on the terminal of whoever runs the job; a hospital-side process for who may run it is the hospital's, and none is recorded. (4) Operator accounts, codes and audit rows of the break-glass are not covered by any assessment; the existing bootstrap code is `token_urlsafe(24)` (192 bits), only the recovery code is 256-bit. **Question 19 of 17.10 is about exactly this.**

**(c) `Cache-Control` and no-echo hardening** (`clinical/route_classes.py`, `clinical/platform_endpoints.py`, `clinical/platform_app.py`; tests `test_onb_platform_no_store.py`, `test_verify_data11_http_surface.py`). The route class `NoEchoRoute` answers a malformed request on the token routes, the Administrator routes that issue tokens and the platform routes with a 422 that carries only `loc`, `msg` and `type` (clipped, at most 20 entries) and **never pydantic's `input` echo** (for a missing field the default echoes the whole body, which could contain a real token and a password); that 422 carries `Cache-Control: no-store`. **Every platform-plane response carries `Cache-Control: no-store`, error answers included** (a router dependency for the success path, exception handlers in `platform_app.py` for the rest). The tenant routes that take or return a one-time token already carried `no-store` (R-11 above). The other security headers remain the hospital proxy's job. This closes the WP6b observation of 17.9 (the 422 echo) as far as the Docker run `Z.5` to `Z.8` measured it (17.11 (e)); it is not an assessment.

**(d) CI exclusion.** `.github/workflows/pytest.yml` excludes the 18 protected C3 test ids by explicit `--deselect` and `geper/tests/test_c3_ci_exclusion_guard.py` pins that list; this is not security relevant for DATA-11.

**(e) Final verification evidence** (workers F1 and F2, 2026-11-29, scratch PostgreSQL and scratch Docker on the final tree before the documents of this refresh; **engineering evidence, not re-run for this document**; per-run logs are in `scratchpad/verify2/campaign_evidence/F1/` and `F2/`).

| Run | Result |
|---|---|
| Full clinical suite `pytest clinical/tests`, **default mode, PostgreSQL 16.15** | **6457 passed, 2 skipped** (third run; the first two runs each had one failure, a timing flake: below) |
| Same, **bound roles, PostgreSQL 17.12** | **6457 passed, 2 skipped** |
| Same, **bound roles + MFA harness, PostgreSQL 15.20** | **6457 passed, 2 skipped** |
| Migration / database-level grid (48 files; chain 0001-0024 fresh, repeat refused, upgrade from 0023 with data, rollback and reapply, catalogue equal to `schema.sql`): 3 modes x PG 15.20 / 16.15 / 17.12 | **1401 passed, 1 skipped, in each of the 9 runs** (the previous 1348 plus the 53 of the new recovery test file) |
| Targeted groups (103 files, default, PG 16.15) | 2286 passed, 0 failed (cross-tenant negatives 169, auth/authz 824, onboarding scenarios 725, container security 225, ...) |
| `geper/` and `shared/` side (no database) | 484 passed (includes the 12 of the CI exclusion guard); `geper/tests` with the 18 deselects 4987 passed, 82 skipped, 49 deselected, 0 failed |
| `geper/api/tests` (shared environment and restricted roles) | 1082 passed, 3 skipped, 1 deselected, and 28 failures that are all `No module named 'torch'` in one test file (environment; 35 passed with real torch) |
| `ruff`, `mypy` narrow (14 files) and wide (187 files) | clean |
| **Docker, final tree, complete stack** (shipped Compose, image built from a scratch copy of `Dockerfile.slim` for the proxy CA; PostgreSQL 16.15 image) | `validate_onboarding_compose.sh`: **394 PASS, 0 FAIL** (stack-level 95; HTTP scenarios 299 over 1,262 requests); migrations 1 to 24 applied from empty volumes; 71 non-bytecode files of the image equal to the tree; `Z.5` to `Z.8` PASS (no-store allow-list, 176 secret values in no container log, no `token=` or `password=` in an access-log line); no-platform stack: `clinical_platform` exists and is `NOLOGIN` |
| **Break-glass drill in the stack (`clinical-platform-recovery`)** | **57 PASS, 0 FAIL** (49 shell checks, 8 HTTP checks): the job's rendered and running configuration, refusals before any change, audited refusals, the real run (new code activates the custodian over HTTP, the original code and a replay are 401), refusals with an active admin, the audit rows, the new code in no log, no dump and no evidence file |
| Backup / restore on the final schema | the documented restore sequence **including `CREATE ROLE clinical_platform NOLOGIN;`** (a dump carries no roles and `python -m clinical.bootstrap` does not create that one) works end to end: restore exit 0, `migrate --verify` OK; corrupt and truncated dumps refused; physical backup plus WAL archive point-in-time recovery drill passed, including its negative control |

**The two flakes, honestly.** (1) `test_onb_dao_login.py::...test_the_second_factor_is_enforced_wrong_missing_and_replayed_codes_are_the_generic_refusal` failed once in a full run: the test computed the TOTP code twice, and when the real clock crossed a 30-second step between the two, the second code was a new code, not a replay (about 4 failures in 126 isolated runs; the three failures with recorded timestamps all straddled a half-minute boundary, which is strong indication, not proof). **A test defect, not shown to be a product defect; the test was corrected afterwards (the code is computed once, and the replay guard cleared first), and the corrected version (file changed at 22:26Z, after F1's last run) was not part of F1's runs and was not re-run here (no database).** (2) `test_stab_auth12_connection_bound_and_readyz.py::...test_a_burst_of_anonymous_requests_never_holds_more_connections_than_the_bound` failed once (`peak clinical_web connections 4, bound 3`) in a full run at a load average of 6 to 12; it passed alone in about 50 isolated runs and in the other full runs, and **was not reproduced, its cause is not established, and it is OPEN** (the assertion samples `pg_stat_activity` every 10 ms and so also measures backend teardown timing; that is a hypothesis).

**What this evidence is not.** F1 and F2 did not run PostgreSQL 15 or 17 under Docker, a real PgBouncer, a managed PostgreSQL, a pre-0024 image against a 0024 database, a stage-by-stage run of 0024, a hospital database, TLS or a real reverse proxy; the Docker run used one PostgreSQL major (16.15) and scratch synthetic data; the processing workers were not run in the stack. Real S3, KMS and cross-major restores were not run. The deployment manifest was stale at the time of F2 (it is regenerated after this refresh).

**(f) Nothing in this package is an assessment.** Not sections 1 to 16, not section 17, not this subsection: the independent assessment of DATA-11 (0022, 0023) and of 0024, and the hospital DBA's review, have **not** happened. The numbers above are the author side's, to be re-derived.
