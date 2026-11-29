# DATA-11 application cutover (migrations 0022 + 0023)

> **Status note (2026-11-29, after migration 0024).** This document describes the state **at migrations 0022 and 0023 (frozen)**; the counts it quotes ("five roles", "40 organisation-scoped tables", "29 / 31 definer functions") are
> **historical for that state**. After 0024 the database has **six** roles (`clinical_platform` added), **41** organisation-scoped tables (`staff_invitations`) and **69** `SECURITY DEFINER` functions (38 added by 0024).
> 0001 to 0023 are byte-identical; 0024 is **new and NOT independently assessed**: see `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 17.

**Status.** Implemented and tested on scratch PostgreSQL 16 only. **Not deployed anywhere. No hospital or production database was
touched. The hospital DBA has not approved it, and the independent security assessment
(`DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`) has not been done. This document is not an approval to deploy.** It describes what the
application now does, what the database now enforces, how a deployment is wired, and what is still not claimed.

Founder decision: **Option A, approved** — implement the complete application-side cutover for migration 0022.

## 1. What changed in one paragraph

Before the cutover, one login role (`clinical_app`) served every request and told the database which hospital it was acting for through a
setting it could change itself. After it, the database decides. A login mints a 256-bit random token through a separate, minimal role
(`clinical_auth`); only the token's SHA-256 is stored. Every request connects as `clinical_web`, and in every transaction the database looks
the token up in the live session table and binds **the organisation stored with that session**. The organisation is never read from a
request, a cookie, a body or an argument. Row-level security on all 40 organisation-scoped tables compares each row with that binding, so a
transaction that is not bound sees nothing and writes nothing. Background workers connect as `clinical_worker` and bind one organisation per
transaction through a function only they may call. `clinical_app` is retired to operator provisioning (INSERT-only on four tables) and
`clinical_retention` is bound to one organisation per transaction.

## 2. The roles after migration 0023

| Role | Used by | Can | Cannot |
|---|---|---|---|
| `clinical_auth` | the API's two login routes and the credential routes | **VF-14 (least privilege):** column-level SELECT / UPDATE on the credential, lockout and enrolment columns of `users` and `patient_logins` (and `totp_backup_codes`, `organisations.org_id/name/disabled`), INSERT on `audit_log`, **mint** a session (`mint_session`, `mint_patient_session`), read one user's roles (`auth_role_assignments`) and one recorded MFA-recovery attestation (`auth_recovery_request_details`) | read or write `sessions`; bind a tenant; read `patients`, `role_assignments` or `audit_log`; change `email`, `org_id`, `disabled`, `is_system_account`; read any clinical table (samples, reports, vcfs, orders…) |
| `clinical_web` | every other API route | `bind_tenant(token)`; read/write its **bound** organisation's rows under the column grants it already had; end sessions only through tenant-bound administrator functions | see any row when unbound; read `sessions`, `patient_sessions`, `totp_backup_codes`; read a password hash or TOTP secret; mint a session; bind a system tenant; read the binding table |
| `clinical_worker` | the two processing workers | `bind_system_tenant(org)` (the only role that may), the same row access as web **for the organisation it binds**, `worker_active_organisations()` | everything in the web "cannot" column, and it cannot bind a second organisation in the same transaction |
| `clinical_retention` | the retention purge (library; no scheduler is shipped) | `bind_retention_tenant(org)` (only it), `retention_policy_schedule()`; tombstone-column UPDATEs on the retention tables for **one** organisation per transaction | read or write any other organisation; call any other binder; mint |
| `clinical_app` (legacy) | operator provisioning CLI only | INSERT on `organisations`, `users`, `role_assignments`, `audit_log` (users and role assignments only for an organisation that has none yet: it creates a NEW organisation with its first Administrator, it cannot enter an existing one; it can write audit rows for any organisation); SELECT on `schema_migrations` | SELECT, UPDATE or DELETE any tenant table; call any binding function; forge the old `clinical.org_id` setting into anything |

The tenant binding table is in a private schema (`clinical_private`) that no application role can open. A binding is keyed by
`(backend pid, transaction id)` and one transaction binds one organisation, so it cannot leak through a pooled connection and cannot be
switched mid-transaction (a second `bind_tenant` to another organisation is refused, including from a savepoint).

## 3. What the application does

**Authentication (`clinical/session_tokens.py`, `DataAccess.login` / `patient_login` in `auth` mode).** The authenticator checks the
password and second factor exactly as before, then calls `mint_session` with a freshly generated 32-byte token's SHA-256, a 24-hour
absolute lifetime, a 30-minute idle timeout, the client address and user agent. The browser receives the token (43 characters of URL-safe
base64) in the existing `HttpOnly; Secure; SameSite=Strict` cookie. The row's `session_id` stays an internal key and authenticates
nothing: presenting it (or a UUID cookie from the old scheme) is the same generic 401 as any other bad credential.
Parsing is strict and canonical before any database round trip.

**Validation (`session_valid`, `patient_session_valid` in `web` mode).** `bind_tenant(token)` looks the token up (not terminated, not past
its absolute limit, not idle past its timeout), binds the organisation, and returns the principal; `session_touch` refreshes the idle
window. A patient token presented to a staff route (or the reverse) is refused. Failure of any kind — malformed, unknown, expired, revoked,
wrong kind — is the single `SessionExpired` / 401 response.

**Per-transaction binding (`data_access._bind_database_tenant`).** The first `Session`/`PatientSession` in every call's arguments is only a
carrier for its token. The data-access layer passes the token to `bind_tenant` at the start of each transaction and requires that the
organisation, principal and session the database returns equal what the object claims. A session object assembled by hand around another
tenant's token, a session with no token, a system marker given to the request role: all refused, the transaction rolled back, nothing
served. The refusal and error audit rows written after a rollback are bound again from the same session before they are written.

**Logout and revocation.** Logout ends the session identified by the caller's own token (`session_end`); an administrator ends another
session, disables a user, disables a patient login, or disables the organisation through tenant-bound functions that take the organisation
**and the acting principal from the binding**, require a live Administrator assignment, and refuse a patient-bound or unbound call. A
second-factor enrolment (`tenant_totp_enrol`) replaces the secret and all backup codes atomically for the bound organisation only.

**Workers.** `DataAccess(..., tenant_mode="worker")`; `_create_system_session(org)` binds that organisation with `bind_system_tenant` and
returns a marker object, **not a `sessions` row** — so the worker's principal is no longer a bearer credential anyone could present.

**Retention.** `RetentionPrincipal` binds the organisation it is purging with `bind_retention_tenant` before every purge.

## 4. Deployment wiring

The default is bound. A process that sets nothing connects as the role for its job and **refuses to start without that role's DSN**; it never
falls back to the shared `CLINICAL_DSN`.

| Process | Variable | Role |
|---|---|---|
| API (all routes except login) | `CLINICAL_WEB_DSN` | `clinical_web` |
| API (`/auth/login`, `/portal/login`) | `CLINICAL_AUTH_DSN` | `clinical_auth` |
| `submission_worker`, `exception_retry_worker` | `CLINICAL_WORKER_DSN` | `clinical_worker` |
| `python -m clinical.provision` | `CLINICAL_DSN` | `clinical_app` (INSERT-only) |
| bootstrap / migrate (operator) | `CLINICAL_BOOTSTRAP_DSN` | administrative |

`CLINICAL_TENANT_MODE=legacy` selects the old single-DSN arrangement. It exists for the test suite and for a rollback to the pre-cutover
application; after migration 0023 it cannot serve requests (the legacy role no longer has the privileges), so it also fails by itself.
`/readyz` connects as `clinical_web`, verifies the migration history there, and in bound mode also proves the authenticator DSN is configured
and answers.

Order of operations for the DBA (after hospital approval and the independent assessment — see `MIGRATION_0014_0017_DBA_RUNBOOK.md`):
1. back up; 2. `python -m clinical.bootstrap` with the three new password variables (creates the roles with LOGIN; all three or none);
3. apply 0022 then 0023 with `python -m clinical.migrate --migrate`; 4. start the application release that carries this change;
5. verify `/readyz`, log in, and run the checks in section 6 of this document against the real roles. The rollback of 0023 restores the legacy
roles exactly (from a snapshot taken inside the migration) — it re-opens their tenant bypass, so it is only for restoring the pre-cutover
application.

## 5. Corrections made to earlier packages before any execution

* **0022 post-condition read `information_schema`**, which is privilege-filtered: as `clinical_web` (which, by design, cannot see three
  credential tables) it counted 37 tables instead of 40 and `/readyz` reported drift. It now reads `pg_catalog`. 0022 had not been applied
  anywhere, so its checksum changed with this correction (the `schema.sql` stamp was regenerated).
* **0017 and 0021 post-conditions named `clinical_app` privileges** that 0023 deliberately removes. Their files are frozen, so the runner
  gained an explicit, exact-expression table of *superseded* post-conditions (`clinical/migrate.py`), effective only once 0023 is recorded as
  applied. Nothing else about those migrations changed.

* **Independent-verification round (V1, 2026-11-28; `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 3), fixed in place because 0022 and 0023
  had been applied nowhere.** (a) 0022: `clinical_web` / `clinical_worker` inherited a table-wide UPDATE on `patient_logins` that covered the new single-use
  mark `auth_verified_at`; it is now a column-level UPDATE on every other column (the checksum of 0022 changed). (b) 0023: the INSERT-only provisioning role
  could add a user, an Administrator assignment and an enrolment-code hash to ANY EXISTING organisation and then enrol and log in as that Administrator
  (measured end to end): its `users` and `role_assignments` policies now admit a row only for an organisation that has none yet, through the new definer
  function `provisioning_may_insert` (the checksum of 0023 changed; 29 definer functions). (c) Application code: three retraction routes locked
  append-only rows with `SELECT ... FOR UPDATE`, which needs the UPDATE privilege the request role does not hold, so they answered 500 under the bound roles;
  they now take a transaction advisory lock. The sentence in section 7 about the provisioning role is corrected below.

## 6. What is tested (scratch PostgreSQL, real logins for all five roles)

`clinical/tests/test_stab_data11_application_cutover.py`: login / logout / expiry / revocation; forged, stolen, malformed, replayed, expired,
wrong-kind and legacy-UUID tokens; hand-assembled session objects; cross-tenant read and write on **all 40 organisation-scoped tables** as
web and as worker (and unbound); connection reuse and rollback; web vs worker vs authenticator vs retention vs legacy permissions; attempts to
change the tenant identity (forged setting, second bind, binding-table writes, search-path override, role switching, policy removal,
injection-shaped text); the real HTTP application on the bound default; structural pins on the wiring; and negative controls showing each
control is the reason its check passes. Migration rollback and replay of 0022/0023 are asserted in
`test_stab_data11_database_authenticated_isolation.py`.

## 7. What is still NOT claimed

* **Independent security assessment: not done.** Mandatory before clinical deployment. **Hospital DBA approval: not given.** Mandatory.
* A compromised **`clinical_auth`** can mint a session for any active user (it must be a small, separate, monitored process). It also holds
  `UPDATE` on `users` and `patient_logins`, which it needs for lockout counters; org_id is immutable by trigger.
* A compromised **`clinical_web`** can use any session token that passes through it while bound (blast radius: live traffic, not every
  tenant). It cannot mint, cannot read hashes or secrets, cannot bind another tenant.
* A compromised **`clinical_worker`** can bind any organisation, by design (it processes every organisation's queue); one per transaction.
* The session token travels to the database as a bind parameter. `log_statement = 'all'` with parameter logging would write it to the server
  log: do not enable it on this database.
* `clinical_private.tenant_binding` rows accumulate (one per bound transaction); `purge_tenant_binding()` exists for the DBA to run on a
  schedule (not granted to any application role).
* A bound web connection that issues a statement outside a DataAccess call is still limited to the bound organisation, but the application
  decides which statements run: this is tenant isolation, not least-privilege per request.
* Session timestamps for bound sessions come from the database clock, not the application's injected clock.
* `clinical_retention` is a library with no scheduler; its per-organisation binding is tested but nothing runs it in the shipped stack.

## 8. Final closure of the four residual risks (2026-11-29)

Scratch PostgreSQL only; nothing here is an independent assessment or a deployment approval. Tests: `clinical/tests/test_closure_data11_residual_risks.py`.

**8.1 `clinical_auth` session-minting authorisation: RESOLVED where the database can enforce it, DOCUMENTED where it cannot.**
`mint_session` / `mint_patient_session` now refuse unless (a) the user (or patient login) exists in that organisation, is active, is **not a system account**
and is **not locked**; (b) the authenticator recorded a **fresh verification of exactly that user**: `users.auth_verified_at` (patient: `patient_logins.auth_verified_at`),
written by the authenticator's own UPDATE after the password and second factor were checked, valid for **60 seconds** and **consumed by the mint** (one verification, one
session; a mark for user A cannot mint for user B; a stale or future mark is refused; web and worker cannot read or write the column); (c) the user has fewer than
50 live sessions (patients 20) and fewer than 600 sessions were minted in the last minute overall; (d) the database itself writes a `session_minted` audit row that
the caller cannot skip. The login path writes the mark only after the credentials check, so a failed login leaves no mark and no session (negative controls in the tests).
**What cannot be done, stated plainly:** the database does not hold the password, so a *compromised* authenticator can still mark and mint for any active, unlocked,
non-system user, one session at a time, audited by the database, at most 600 a minute. Removing that would mean the database verifying the credential itself
(the `pgcrypto` extension or a SCRAM-style proof), which needs a founder/DBA decision on an extension and a change to how passwords are stored. Until then the
authenticator must be deployed as a small, separate, monitored process, and the `session_minted` audit rows are the detection.

**8.2 `clinical_worker` tenant binding: RESOLVED against mistakes, replays and arbitrary selection inside a job; DOCUMENTED for a fully compromised worker.**
The worker can no longer call `bind_system_tenant`. It binds through `worker_job_bind(job_key, org)`: the first organisation a job key is bound to is recorded in
`clinical_private.worker_jobs` and every later attempt to bind that key to another organisation is refused; an ended job is refused; a disabled organisation is refused;
the first bind of a job writes an audit row (`worker_job_started`). Job keys come from the job: `submission:<submission id>` (the submission's organisation comes from the
API key that created it) and `org:<org>:<UTC date>` for the periodic loops; a test pins that every submission-worker call site names its job after its submission.
**What cannot be done:** a worker process that is fully compromised can start a new job for any organisation. Stopping that needs the job registered by a *different*
credential than the worker's (for example an intake role at the API that the worker cannot use); that adds a database credential to the API service, which the current
design deliberately avoids, so it is recorded as an open architecture decision, not implemented.

**8.3 Parameter logging: RESOLVED (the raw token no longer reaches the database).** The application sends `sha256(token)` (`bind_tenant_by_hash`, `session_touch_by_hash`,
`session_end_by_hash`, `session_patient_by_hash`, and the minting functions already took the hash); the raw-token functions remain for tools and tests that hold the token.
A value in a statement log, parameter log, error context or `pg_stat_statements` is therefore the stored hash and is not usable as a cookie. Verified three ways:
every statement and parameter the request, authenticator and portal paths send is recorded and searched for the token in every encoding; the scratch server was run with
`log_statement = 'all'`, `log_parameter_max_length = -1` and `log_parameter_max_length_on_error = -1` and its log read back (the hash is there, the token is not; that
test needs `CLINICAL_TEST_PG_LOG` and is skipped without it); application log records, exception texts with chained tracebacks and HTTP responses and headers are searched; and a source
scan forbids logging or printing a token attribute. **Residual:** the hash in a log is usable by someone who can already call the database as the web role (same as reading the sessions
table); keep database logs access-controlled regardless.

**8.4 `purge_tenant_binding()`: lifecycle assigned.** *Owner: the database administrator* (the role that applies the migrations). The binder now removes its own backend's finished rows
in-band, so the table holds about one row per live connection and needs no routine cleaning; what remains are rows of backends that died mid-transaction, which the function removes
(`backend not running`, or older than a day; no application role can execute it). Command: `python -m clinical.maintenance purge-bindings` (administrative DSN in `CLINICAL_BOOTSTRAP_DSN`),
**daily** from cron or the platform scheduler or pg_cron; monitor with `python -m clinical.maintenance status` (exit 1 when more than 5000 rows or the oldest row is over 48 hours old).
A stale row can never bind anything (its key is a backend pid and a transaction id, and transaction ids are not reused), so a missed run is housekeeping debt, not a security hole.
The measured effect: before the in-band clean-up, the shared scratch database held 3,248 orphan rows from earlier test runs; they are removed by one purge.


## 9. B11 and VF-14 (2026-11-29): the whole suite under the bound roles, and the authenticator's privileges minimised

Scratch PostgreSQL only; no independent assessment, no hospital approval. Full numbers, commands and the per-module classification:
`docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md`.

**Four application defects found by running the existing clinical suite as the restricted roles** (invisible to the owner-connection suite, which has no row-level security), each fixed minimally with a regression test and a negative control
(`clinical/tests/test_b11_bound_role_regressions.py`):

1. *A role gate that committed dropped the tenant binding.* `_require_role` and its siblings read the roles through the public, `@transactional` `get_user_roles`, which COMMITS when it is the outermost transactional call, as it is inside the gate-and-delegate wrappers
   (`approve_report`, `release_report`, `record_disagreement_claim`). The commit ended the bound transaction, the rest of the call ran unbound and a legitimate Approver was refused (HTTP 403 on `/review/reports/{id}/approval` and `/release`, 404 on `/disagreement`). Fix: the gates read through `_user_roles_rows` (same query, no transaction boundary), and the audit decorator binds at the start of every transaction it opens.
2. *Non-audited read methods never bound.* `@auditable(auditable=False)` returned the function without binding, so `get_patient`, `get_order`, `get_consent`, `get_sample`, `check_order_data`, `list_legal_holds`, `get_final_report_record`, `list_retraction_notifications`, ... reached the database unbound as the outermost call and answered "nothing" (fail closed, never a leak). Fix: the decorator binds when it is the outermost call and nothing inside will, and a bound read ends its own transaction.
3. *A worker could be refused for its second organisation.* `_create_system_session` left the organisation binding in an open transaction, so the NEXT organisation on the same connection was refused (`already bound to another organisation`) whenever the pass for the first ended without a committing call. It now commits its idempotent provisioning step.
4. *The authenticator held more than any flow needs* (VF-14, below).

**VF-14.** The authenticator could read `patients` and `audit_log` of every organisation (it is not tenant-bound). The statements it actually sends were collected from the whole suite and the grants reduced to them: no privilege on `patients` or `role_assignments`, no SELECT on `audit_log`, column-level privileges only, never `email`, `org_id`, `disabled`, `is_system_account` writable. Two narrow definer functions replace the two cross-tenant reads it still needed
(`auth_role_assignments(user, org)`, `auth_recovery_request_details(org, requester, target)`). 0022 and 0023 were edited in place (applied nowhere); the exact remaining matrix is asserted in `test_verify_data11_tenant_matrix.py`.
