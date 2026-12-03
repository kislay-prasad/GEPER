# Hospital DBA approval and staging package (migrations 0024 and 0025, ONB-41 logging pin, ONB-64 proxy rules)

**Status: BLOCKED BY EXTERNAL APPROVAL. NOTHING IN THIS PACKAGE HAS BEEN EXECUTED ANYWHERE: not on a hospital database, not on a staging environment, not on a managed PostgreSQL service, not on the hospital's proxy. It is a checklist for the hospital DBA and infrastructure team to run, after their own approvals.**
Prepared 2026-12-03 (document only), branch `c3-ps1-assembly-identity`, repository HEAD `cf36e31105196b5c22142ae2a66e31865fc6aaa7`. Hashes in section 5 were computed with `sha256sum` on 2026-12-03T10:42:17Z (and the 0014 to 0023 hashes in the same session). Every other number or claim is quoted from the repository file named beside it. Commands in this file are quoted or adapted from those files and were **not run** by the author.

**Audience:** the hospital DBA (who executes and approves), hospital infrastructure (proxy, pooler, staging), the hospital operations owner (maintenance window). **Engineering never executes any step of this file against a hospital system** (`docs/review/HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` banner).
**Companions (read these; this file does not replace them):** `docs/review/HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` (the full DBA checklist; written for 0001 to 0024, with 0024 in section 5.4), `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` (the runbook; its table now lists 0025), `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md`, `docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md`, `docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md`, `docs/onboarding/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md`, `docs/review/HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md`, `docs/review/HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md`, `docs/review/PGBOUNCER_VERIFICATION.md`.

## 0. Preconditions the repository itself states (none is met today)

1. **0024 must be independently assessed before 0025 is executed against any hospital or production database** (founder's condition; `MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` header; tracker F-37). No assessment exists (`OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md`, header). Assessor packages: `INDEPENDENT_ASSESSMENT_MIGRATIONS_0024_0025.md` and `INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md` in this directory.
2. The hospital may leave 0024 and 0025 out of a window: the approval record must name the highest migration number authorised (23, 24 or 25) (DBA checklist section 2).
3. No DBA review, no hospital authorisation, no maintenance window is recorded anywhere (tracker DB-01, DB-03, DB-05).
4. The founder's decisions this package relies on are recorded as given: ONB-41 Option B, ONB-51 restricted visibility by a definer function (0025), ONB-64 Option B with the documented proxy requirements. They are decisions of the founder, not approvals by the DBA, the assessor or any hospital function.

## 1. PostgreSQL versions: tested 15, 16 and 17 only

**The only major versions with any engineering evidence are PostgreSQL 15, 16 and 17.** Nothing older than 15 and nothing newer than 17 was run. A managed service or fork was not run.

| Evidence | PG 15 | PG 16 | PG 17 | Source |
|---|---|---|---|---|
| Local suite, file set of 0025 / ONB-41 / ONB-51 / ONB-64: default, bound roles, bound roles + MFA | 1523 passed, 1 skipped (each of the 3 modes) | same | same | `docs/review/FINAL_RELEASE_READINESS_2026-12-03.md` |
| 0025 fresh build, upgrade 0024 to 0025 with credential rows, rollback, re-apply | done | done | done | same; `clinical/tests/test_onb41_onb51_upgrade_rollback_with_data.py` |
| ONB-41 parameter-logging leak matrix | measured (15.x) | measured (16.x) | measured (17.x) | `ONB41_PARAMETER_LOGGING_VERIFICATION.md` (2026-12-02, Ubuntu / PGDG packages) |
| 0024 database-level suites | 15.20 | 16.15 | 17.12 | `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 7 (0024-era tree) |
| Compose stack validation under Docker (one host) | 394 PASS, 0 FAIL | 394 PASS, 0 FAIL | 394 PASS, 0 FAIL | same, section 10.4 (0024-era tree) |
| Backup and restore across majors (Docker) | restore 15 to 15, 16, 17 OK | 16 to 16, 17 OK | 17 to 17 OK | same, section 10.5 (0024-era tree); a restore into an **older** major fails (`unsupported version (1.16) in file header`) |
| GitHub Actions clinical job | n/a | `postgres:16@sha256:f1c3376c...` service image (`.github/workflows/pytest.yml` lines 178 to 179); runs 679 and 680: 6634 passed, 1 skipped | n/a | `FINAL_RELEASE_READINESS_2026-12-03.md` |
| ONB-64 reverse proxy | not applicable (proxy, not database) | | | `ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md` |

Honest limits: the Docker and restore rows describe the **0024-era** tree; no repository document I read records a Docker campaign, a restore matrix or a PgBouncer run on the 0025 tree. The 0025 notes (`MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 6 item 4) still say "tested here on 16 only"; the readiness report and the logging verification record 15, 16 and 17 (the readiness report is the later record).

**DBA action:** record the hospital's PostgreSQL major version; if it is not 15, 16 or 17, STOP and ask engineering and the assessor. Section 9 (staging) must be run on that exact major.

## 2. Roles, passwords and DSNs

From `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` section 3 and `docs/onboarding/ENVIRONMENT_VARIABLES_AND_SECRETS.md`:

| Role | Purpose | Secret / variable | Notes |
|---|---|---|---|
| administrative (database owner or superuser) | migrations, bootstrap, maintenance, break-glass recovery | `CLINICAL_BOOTSTRAP_DSN` (`clinical_bootstrap_dsn`) | yours; never given to an application process; the break-glass job `clinical-platform-recovery` (profile `ops`) is the only service that mounts it |
| `clinical_web` | every tenant route except login | `CLINICAL_WEB_DSN` | no fallback to a shared DSN |
| `clinical_auth` | login routes | `CLINICAL_AUTH_DSN` | |
| `clinical_worker` | background workers | `CLINICAL_WORKER_DSN` | mounted by the processing Compose file only |
| `clinical_retention` | retention library (nothing schedules it) | `CLINICAL_RETENTION_PASSWORD` for the role | |
| `clinical_app` | provisioning, INSERT-only | `CLINICAL_DSN` | break-glass provisioning only |
| `clinical_platform` (from 0024) | the GEPER operator plane | `CLINICAL_PLATFORM_PASSWORD` (gives LOGIN, on the profile-gated `clinical-platform-init`), `CLINICAL_PLATFORM_DSN` (platform service only) | created `NOLOGIN` by 0024; give LOGIN and a password **only if the operator plane is deployed**; "six distinct passwords, then, if all are used" |

Rules: `python -m clinical.bootstrap` creates five roles, **not** `clinical_platform` (the migration creates it; a restore does not run the migration chain). Never reuse a password across roles. A password is never pasted into a ticket or shell history (use `read -rs`, a secret store, or `~/.pgpass`). The platform service reads `CLINICAL_PLATFORM_DSN` per request, so it needs a restart to see a rotated value (`ENVIRONMENT_VARIABLES_AND_SECRETS.md` line 36).

After 0025: `clinical_platform` can no longer read `password_hash`, `totp_secret`, `activation_code_hash`, the backup-code table, and cannot update the five counter columns; it executes nine new definer functions (`INDEPENDENT_ASSESSMENT_MIGRATIONS_0024_0025.md` sections 3 and 4). The platform password the DBA sets is for the login of the role; **the plaintext operator password reaches the database as a bind parameter** (section 6 below).

## 3. Pooler notes (PgBouncer)

Measured by engineering on scratch only (`docs/review/PGBOUNCER_VERIFICATION.md`): PgBouncer 1.22.0 and 1.26.1; scratch PostgreSQL **16.15**; database at **migration 23**; roles `clinical_web`, `clinical_worker`, `clinical_auth`; 113 tests passed. **It predates 0024 and 0025 and does not cover `clinical_platform`, the operator binding (`purge_operator_binding`), or the 0025 functions.** PostgreSQL 15 and 17 behind PgBouncer were not run.

Recommended configuration (`docs/review/pgbouncer/pgbouncer.ini`; values are the hospital's) and why: `pool_mode = transaction`; `server_reset_query = DISCARD ALL` with `server_reset_query_always = 1` (a session-level `SET` otherwise leaks to the next client); `max_prepared_statements = 200` (PgBouncer 1.21 or later; the driver's server-side prepared statements fail behind a transaction pool otherwise); SCRAM verifiers, never a plaintext userlist; `client_tls_sslmode = require`, `server_tls_sslmode = verify-full` (not tested: loopback); `query_wait_timeout = 15`; `idle_transaction_timeout = 60`; `log_connections`/`log_disconnections` on, `verbose = 0`; listen on the private interface only. Run PgBouncer with stdout/stderr drained (a pooler whose output is an undrained pipe freezes).

Notes specific to this package:
* The migration runner should connect **directly** to the database; it holds its own transaction-scoped lock and was also measured through the pooler (`PGBOUNCER_VERIFICATION.md` P-7).
* The ONB-41 settings of section 6 are applied with `ALTER ROLE ... SET`, which PostgreSQL applies when a **new session** starts. A pooled server connection opened before the change keeps its old settings until it is closed. **After setting them, restart or drain the pool, then verify through the pooler** (check query in section 6). This is a statement about PostgreSQL's per-session behaviour, not a measurement in the repository.
* The application guard (`clinical/parameter_logging_guard.py`) reads `current_setting` for the connection it is on and caches the answer for 5 minutes; behind a pooler the connection can change between calls, so verify the setting on the pooler path, not only directly.
* Repeat on the hospital's pooler: `scripts/managed_pg_preflight.py` **through** the pooler (its `connections.pooler_in_front` line), `scripts/pooler_checks/run_pgbouncer_checks.sh` on a scratch database with the same PgBouncer version and ini, `python -m clinical.migrate --migrate` and `--verify` directly and once through the pooler, `SHOW CONFIG` for `max_prepared_statements` and the reset query (`PGBOUNCER_VERIFICATION.md` section 4). Only PgBouncer 1.22.0 and 1.26.1 were measured; PgCat, pgpool and managed poolers (RDS Proxy, Cloud SQL, Azure built-in) are **not verified**.
* Run `scripts/managed_pg_preflight.py` (needs `GEPER_PREFLIGHT_DSN` or `--dsn`; the migration role's DSN against the target database) and keep the output: every FAIL resolved, every WARN given a written disposition (`HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md` A2). A managed PostgreSQL may withhold `CREATEROLE`, superuser or ownership; `scripts/managed_pg_compat/check_managed_pg.py` exists for that (not run on any provider: `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 0).

## 4. Backup and restore

From `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` sections 5.1 and 7.7, `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 5a, `docs/review/DISASTER_RECOVERY_RUNBOOK.md`:

1. **A verified backup immediately before every stage**, and a **restore rehearsed on a scratch copy** before the window. Forward-only is the runner's rule: the backup is the recovery path for anything the rollback files do not cover.
2. `pg_dump -Fc -f clinical.dump -d '<database-connection-string>'`.
3. Roles are cluster objects: recreate them on a new cluster with `python -m clinical.bootstrap` first (same passwords), **then `CREATE ROLE clinical_platform NOLOGIN;` by hand** for a dump taken after 0024 (without it `pg_restore --exit-on-error` stops at the first grant to that role, and `--verify` reports `schema_drift`).
4. `pg_restore --exit-on-error -d '<restore-test-database>' clinical.dump`, then `CLINICAL_BOOTSTRAP_DSN='<restore-test-dsn>' python -m clinical.migrate --verify` (expect exit 0 and `verdict : OK`). A plain dump does not carry the database-level `REVOKE TEMPORARY` of migration 0010: the checklist shows the exact `REVOKE` and the expectation that the first `--verify` reports `schema_drift` until it is applied.
5. Restore the secrets directory separately (TOTP key shares are held by two custodians; never stored with a database backup).
6. Restore only into the **same or a newer** PostgreSQL major than the dump (a restore into an older major fails with `unsupported version in file header`: `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 10.5, 0024-era).
7. Before the 0025 stage in particular, **export what each rollback would destroy**: 0025's rollback destroys no row (it drops only functions and the generated column, and restores grants), but the 0024 rollback **drops five tables and discards every operator, operator session, backup code and invitation** (`MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 6).
8. Drop the restore-test database when finished (an empty, just-created test database only).

## 5. Migration order and rollback

The stage-by-stage method (one migration per stage, backup before each, approval and verification after each) is `docs/review/B4_STAGED_MIGRATION_PACKAGE.md` and `MIGRATION_0014_0017_DBA_RUNBOOK.md` sections 2 to 4. **The B4 package does not mention 0025** (`grep -c 0025 docs/review/B4_STAGED_MIGRATION_PACKAGE.md` returned 0 on 2026-12-03); the runbook's table does (line 20). Use `--up-to 25` / `--only 25` yourself and record the checksum from the table below.

```bash
export CLINICAL_BOOTSTRAP_DSN='postgresql://<admin>@<host>:5432/<database>'
N=25                                                   # the stage being taken; never skipped, never out of order
pg_dump -Fc "$CLINICAL_BOOTSTRAP_DSN" > backup_before_$N.dump
python -m clinical.migrate --preflight                # read-only; exit 5 = a blocker, nothing changed
python -m clinical.migrate --migrate --up-to $N       # each migration in ONE transaction; exit 0 and "stage: reached version N"
psql "$CLINICAL_BOOTSTRAP_DSN" -Atc "select checksum from schema_migrations where version=$N"   # must equal the table below
python -m clinical.migrate --migrate --up-to $N       # a no-op: proves idempotence
python -m clinical.migrate --verify                   # after the last stage
python -m clinical.migrate --status
```
(`python -m clinical.migration_preflight --details 24` gives the identifiers behind the 0024 data check; stage 0024 refuses with 23505 if any organisation holds two accounts whose e-mail differs only in letter case; GEPER never repairs a row.)

Order: 0014, 0015, 0016, 0017, 0018, 0019, 0020, 0021, 0022, 0023 (the application cutover; apply with the matching application release), 0024, 0025. Prerequisite: the database is at version 13 with `--verify` clean. 0024 and 0025 can be left out of a window; the approval record names the highest number.

Checksums (`sha256sum`, 2026-12-03; equal to `schema_migrations.checksum` for LF files):

| Ver | Migration sha256 | Rollback sha256 |
|---|---|---|
| 14 | `9cba23cfba2b21f865889fa4bcad0fbf62de133fa0caff1734a3fb1565b8377b` | `cf37ce1c6a4ee06de14951c39d627eb3f09a76dba0e48b2cb4b855765a31e96d` |
| 15 | `b0dfc437b09b7e472cbbcd866dcb331ecd0a7bdeddb3318b31dab93f60c0c88f` | `7624e0956848a8b63e94420415689b0fabb097521365075cae5b38c0e2f7eb21` |
| 16 | `059c78e3a86c7b5ae97ae8227f31177f242b96e72d284d8327e2ea0f31bdaba5` | `5245117bfa1302f72b013c2ca60c014abfec453a69fe7c8c22706119e26f59f5` |
| 17 | `b8f124bac6801a2fae4ed1fe9cc5e5d0d3b30e9adfc6c58c240b5d5f1dd98a49` | `5c73180b102dc3f7eea7b8d0b83bd943c634d3d7855540f77b257b6b2a692b5b` |
| 18 | `566b5faf3984481f19d4f4d1df4f1f6f0a022f14ab41fe1080a51a53310e62e7` | `a0a098acb72221f29351bb5e8515b20312f8637f84d86bbbecf722d9f241f385` |
| 19 | `335798d95585cf465ab3a1e46ab6e64a1313d79d02209689a6e7e3c72f869d55` | `915cb55db7ceadff46f0d6fbea04e5a582acf3666097d8b6d0dbd060de9c2a77` |
| 20 | `0137de2ab40a01fbaf13164a7b35738ba77e90673a9b9c002c4e6ee7796370f1` | `639833579cafb30c60e4e21aa4f858878fc62a4fe58b247ad8047acae3d0b093` |
| 21 | `41fc498e6968be5454c180e7730ecde90f8efc4e91aaad836b67bfa87e26fd89` | `dcebf16de85ee10039e69a0b7a46a856095d5908284550fd4e971312d914c1a8` |
| 22 | `b4f4e9266160229ad5bd7c3c44e7d6b3c3fc53e3ec832fdaf05ca2609e10ac2f` | `534bb8530e4b7a09f51f9f7044def36f483bb6976091140a09d15def0f76062c` |
| 23 | `c922d8f58f3554698e4abfb7abbdde7838d42aea513855ab9307ea0fb7b9e1fd` | `004de8ab6b210fb3c089e28367c91ce7db506d149a1f0dc17c673c449efd35de` |
| 24 | `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` | `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` |
| 25 | `162fb77c4de5474e92bf0e82751fe718756ea52f409c8e47a882b996b280c629` | `d8cf98709902fe80c055d3c91a43fc2cc6fedba29189e6d47f5ef6014933f878` |

`clinical/schema.sql`: `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88`. The signed package the DBA is given is authoritative over this table: recompute and compare.

**Rollback order (reverse; only if no later migration is applied and no data you must keep was written; otherwise restore the backup):** **0025 first**, then 0024 (destructive), then 0023 and below. For 0025: stop or drain the application, roll the **application** back to the 0024-era platform service first or at the same time, then run `clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql` in one transaction (`psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f ...`), then `DELETE FROM schema_migrations WHERE version = 25`, then `python -m clinical.migrate --verify` and `--status` (expect the previous version). Rolling back 0025 reinstates the 0024 residual (the platform role can read credential columns again). **The runbook's section 4 rollback chain begins with 0024 and has no 0025 step: follow this order, not that list, when 0025 is applied** (`MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 5). Never run a rollback on a database that no longer matches the stage it expects.

Rollout order stated in the repository: **migrate first, then the new application**; an older application against a newer database as a rolling deployment is not supported and not verified (`MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 10.3; ONB-57). Deploy the 0025 database change and the 0025-era platform service **together**, and keep the owner-run break-glass CLI available (`MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 5).

## 6. ONB-41: PostgreSQL logging settings the DBA must enforce

**Why.** After 0025 the platform service sends the candidate operator password, activation code and backup code as a **bind parameter** of `platform_cred_*` function calls. The value is not in statement text, `pg_stat_activity.query` or `pg_stat_statements.query`, but the **server log** can hold parameters next to a statement.

**The measured leak matrix** (`docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md`; probe: a function called with a marker password, ten calls, one failing, one slow; the log searched for the marker; PostgreSQL 15.x, 16.x, 17.x, 2026-12-02; **not measured on the hospital's server**):

| Setting in force for the session | PG 15 | PG 16 | PG 17 |
|---|---|---|---|
| PostgreSQL defaults | no leak | no leak | no leak |
| `log_statement = 'all'` | **LEAK** | **LEAK** | **LEAK** |
| `log_min_duration_statement = 0` | **LEAK** | **LEAK** | **LEAK** |
| `log_min_duration_statement = 10` (only calls slower than that) | **LEAK** (the slow call) | **LEAK** | **LEAK** |
| `log_parameter_max_length_on_error = -1`, a failing call | **LEAK** | **LEAK** | **LEAK** |
| `auto_explain.log_min_duration = 0` with `log_nested_statements` | no leak (PG 15 does not log parameters; the GUC does not exist) | **LEAK** | **LEAK** |
| `log_statement = 'all'` + `log_parameter_max_length = 0` | no leak | no leak | no leak |
| `log_min_duration_statement = 0` + `log_parameter_max_length = 0` | no leak | no leak | no leak |
| `log_parameter_max_length_on_error = 0` (the default) | no leak | no leak | no leak |
| `auto_explain` + `auto_explain.log_parameter_max_length = 0` | n/a | no leak | no leak |
| `log_statement = 'all'` + both length settings = 0 | no leak | no leak | no leak |
| `pg_stat_statements` and `pg_stat_activity`, any setting | no value | no value | no value |

Also from that file: `ERROR: invalid input syntax ...` echoes the offending value when a cast fails (PostgreSQL behaviour); the platform functions never cast a candidate secret.

**Mandatory settings** (the application cannot guarantee them; items 1 to 5 are the file's own list):
1. `ALTER ROLE clinical_platform SET log_parameter_max_length = 0;` and `ALTER ROLE clinical_platform SET log_parameter_max_length_on_error = 0;` (the second is the default). Superuser-only settings, so the role cannot undo them. On a managed service that does not allow `ALTER ROLE ... SET` for these, use the provider's parameter group at database level and record that.
2. If `auto_explain` is loaded (PostgreSQL 16 and later): `ALTER ROLE clinical_platform SET auto_explain.log_parameter_max_length = 0;` (or do not log nested statements for that role).
3. Never enable `log_statement = 'all'`, `log_min_duration_statement`, or statement-level audit extensions (pgaudit with `pgaudit.log_parameter = on`) for that role without (1). **pgaudit was not tested** by the engineering measurement.
4. Protect the log destination as a place where other secrets may appear; rotate logs under the hospital's retention rules (see the Legal/Privacy item on logs in `CLINICAL_AND_LEGAL_PRIVACY_APPROVALS_PACKAGE.md`).
5. Confirm on the hospital's PostgreSQL major version by running the probe procedure or `clinical/tests/test_onb41_parameter_logging_guard.py` against a **staging** database.

**What the application adds, and its limits.** `clinical/parameter_logging_guard.py` refuses (503 `service_unavailable`, a CRITICAL log naming only the settings) every secret-carrying call (`login`, `activation_begin`, `activation_complete`, `change_password`) when the platform connection's own settings would log parameters: `log_parameter_max_length_on_error <> 0`; or `log_parameter_max_length <> 0` with (`log_statement = 'all'` or `log_min_duration_statement >= 0`); or `auto_explain.log_min_duration >= 0` with a non-zero `auto_explain.log_parameter_max_length` (16 and later). Cached 5 minutes. `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING=1` disables the refusal (development only; **it must not be set in staging or production**). Limits stated in the file: it sees only settings visible to its connection; it cannot see the log destination, a log shipper or a network tap; a change after the cache window is seen at the next refresh.

**Check queries (standard PostgreSQL; not run by the author).** Run as an administrator, and again as `clinical_platform` **through the pooler path**:
```sql
SELECT r.rolname, s.setdatabase, s.setconfig FROM pg_db_role_setting s LEFT JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = 'clinical_platform' OR s.setrole = 0;
SELECT name, setting, source FROM pg_settings WHERE name IN ('log_statement','log_min_duration_statement','log_parameter_max_length','log_parameter_max_length_on_error','log_min_duration_sample','log_statement_sample_rate') OR name LIKE 'auto_explain.%' OR name LIKE 'pgaudit.%';
```
Expected for the platform role: `log_parameter_max_length = 0`, `log_parameter_max_length_on_error = 0`, no `log_statement = 'all'`, no `log_min_duration_statement >= 0` without the zero length setting.

## 7. ONB-64: proxy requirements for the tenant Origin guard

Source: `clinical/origin_guard.py`, `docs/onboarding/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md`, `docs/onboarding/ENVIRONMENT_VARIABLES_AND_SECRETS.md` line 55. Verified only against uvicorn behind nginx 1.24 on a scratch host; **the hospital's proxy product, TLS chain and SSO headers are not verified.**

The rule: every `POST`, `PUT`, `PATCH`, `DELETE` that carries an `Origin` must carry the request's own `Host` (host and port; the scheme is not compared) or an entry of the additive `CLINICAL_ALLOWED_ORIGINS`; `Sec-Fetch-Site: cross-site` or `same-site` is refused (403 `forbidden_origin`) unless the `Origin` is allow-listed; requests with neither header pass; `X-Forwarded-Host` and `Forwarded` are never trusted; `Origin: null` and a mismatched port are refused.

Requirements for the hospital proxy:
1. **Preserve `Host` including the port**: nginx `proxy_set_header Host $http_host;` (**not** `$host`, which drops the port and gives 403 on a non-default port), Apache `ProxyPreserveHost On`, HAProxy default. **Or** list the public origin(s) in `CLINICAL_ALLOWED_ORIGINS` (comma-separated exact origins, for example `https://clinic.example.org`; never `*`; it can only add).
2. A TLS-terminating proxy that preserves `Host` needs no configuration (the rule compares host and port, not scheme).
3. A proxy that rewrites `Host` to an internal name makes **every browser write a 403 on day one** until the public origin is listed (and then it is allowed even if labelled `same-site`). This is the main operational risk of the control (brief ONB-64).
4. A proxy that strips `Origin` and `Sec-Fetch-Site` makes browsers look like non-browser clients: the guard then allows the request and only the session cookie (`SameSite=Strict`, `__Host-`) governs. Do not strip them.
5. The four security headers on every response including errors, `Host` restriction, overwrite of `X-Forwarded-For`/`X-Forwarded-Proto`, the API port unreachable except via the proxy (`HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` 1.2 and 1.3; `DBA checklist` 7.10). With the shipped Compose file use `CLINICAL_FORWARDED_ALLOW_IPS` set to the proxy's explicit address (never `*`); the DBA checklist 7.10 records a known gap between `CLINICAL_TRUSTED_PROXIES` and the Compose file.
6. Every allow-list entry trusts that whole origin (an origin listed is accepted even when the browser labels the request cross-site).

## 8. Staging acceptance tests to run (a list; none has been run on a hospital system)

Staging rules (`HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md` section 1): **synthetic data only**, no production restore into staging, own secrets, clearly labelled, rebuilt not accumulated. The same PostgreSQL major, provider type, parameter group (log settings, `idle_in_transaction_session_timeout`, `max_connections`), pooler mode, proxy product and image digest as production (its section 2).

| # | Test | Command or action | Expected (source) | Result (to be completed by the DBA) |
|---|---|---|---|---|
| S1 | PostgreSQL version recorded; is 15, 16 or 17 | `SHOW server_version;` | 15.x, 16.x or 17.x (section 1) | to be completed by the hospital DBA |
| S2 | Package checksums match | `sha256sum -c` of section 5 against the signed package | all OK | to be completed by the hospital DBA |
| S3 | Preflight | `python scripts/managed_pg_preflight.py --workers 1` (with `GEPER_PREFLIGHT_DSN`), also through the pooler | no FAIL; every WARN has a written disposition (staging doc A2) | to be completed by the hospital DBA |
| S4 | Data preflight | `python -m clinical.migrate --preflight` | exit 0 (exit 5 = STOP) | to be completed by the hospital DBA |
| S5 | Migrate to the authorised stage | section 5 commands, as the DBA | each stage `reached version N`, checksum equals the table | to be completed by the hospital DBA |
| S6 | `--verify` | `python -m clinical.migrate --verify` | `verdict : OK` (staging doc A3) | to be completed by the hospital DBA |
| S7 | Definer function count | `SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosecdef;` | 69 at stage 0024; **80 at stage 0025** (`test_there_are_exactly_these_definer_functions_and_the_count_is_80`) | to be completed by the hospital DBA |
| S8 | Platform role has no clinical reach | `SELECT has_table_privilege('clinical_platform','patients','SELECT');` | `f` (runbook stage-0024 check) | to be completed by the hospital DBA |
| S9 | 0025 credential privileges | `SELECT has_column_privilege('clinical_platform','platform_operators','password_hash','SELECT'), has_column_privilege('clinical_platform','platform_operators','totp_secret','SELECT'), has_column_privilege('clinical_platform','platform_operators','activation_code_hash','SELECT'), has_table_privilege('clinical_platform','platform_operator_backup_codes','SELECT'), has_column_privilege('clinical_platform','platform_operators','failed_login_attempts','UPDATE');` | all `f` (0025 `MIGRATION-ASSERT` lines); `has_column_privilege(...,'email','SELECT')` is `t` | to be completed by the hospital DBA |
| S10 | EXECUTE on the new functions | `SELECT has_function_privilege('clinical_platform','platform_cred_password_check(text,text,timestamptz)','EXECUTE'), has_function_privilege('clinical_platform','platform_initial_admin_acceptances(uuid,bigint,integer)','EXECUTE'), has_function_privilege('clinical_web','platform_cred_password_check(text,text,timestamptz)','EXECUTE');` | `t`, `t`, `f` (0025 asserts; census) | to be completed by the hospital DBA |
| S11 | Other DBA-checklist post-deployment checks | `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` sections 7.1 to 7.9 (role privileges, RLS census 41 organisation-scoped tables after 0024, definer matrix, `purge_tenant_binding` schedule, session-minted audit monitoring, login end to end) | the checklist's expected values | to be completed by the hospital DBA |
| S12 | `purge_operator_binding()` scheduled | `python -m clinical.maintenance purge-bindings` (calls it) next to `purge_tenant_binding()` (0024 notes section 5 item 6; only if the operator plane is deployed) | scheduled; rows of dead backends removed | to be completed by the hospital DBA |
| S13 | ONB-41 logging pin in force | section 6 check queries as `clinical_platform`, through the pooler | `log_parameter_max_length = 0` etc. | to be completed by the hospital DBA |
| S14 | ONB-41 guard behaves | with the pin in force, one operator login works; **in staging only**, temporarily set a dangerous setting for the role (for example `log_statement='all'` without the length pin) and confirm the login answers 503 `service_unavailable` and a CRITICAL log line names the setting; then restore the pin and confirm login works again | 503 then success (guard behaviour per `ONB41_PARAMETER_LOGGING_VERIFICATION.md`) | to be completed by the hospital DBA |
| S15 | ONB-41 leak probe on this PostgreSQL | the probe procedure of `ONB41_PARAMETER_LOGGING_VERIFICATION.md` (marker password, ten calls, one failing, one slow; search the server log for the marker), with the pin in force and, once, without it in staging | no marker in the log with the pin; the matrix row reproduced without it | to be completed by the hospital DBA |
| S16 | Operator plane end to end (synthetic) | bootstrap two custodians, activate, log in with password and TOTP, register a synthetic organisation, invite its initial administrator, activate | as `PLATFORM_OPERATOR_GUIDE.md` and `HOSPITAL_ONBOARDING_RUNBOOK.md` describe | to be completed by the hospital DBA |
| S17 | ONB-51 route | after S16, `GET /platform/audit/initial-administrator-acceptances` as the bound operator | one row with only `log_id`, `org_id`, `timestamp`, `invitation_id`, `outcome`; no user id, address or details (`test_onb51_platform_audit_visibility.py`); the general `/platform/audit` route still hides it | to be completed by the hospital DBA |
| S18 | ONB-64: hostile Origin refused | `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<staging-host>/auth/login -H 'Content-Type: application/json' -H 'Origin: https://evil.example' -d '{}'` | `403` (detail `forbidden_origin`) | to be completed by the hospital DBA |
| S19 | ONB-64: cross-site label refused | same with `-H 'Origin: https://<staging-host>' -H 'Sec-Fetch-Site: cross-site'` | `403` | to be completed by the hospital DBA |
| S20 | ONB-64: legitimate browser write passes the guard | same with `-H 'Origin: https://<staging-host>[:port]' -H 'Sec-Fetch-Site: same-origin'` (the port the browser uses) | **not 403** (the request reaches the route and is answered by it, for example 401 or 422) | to be completed by the hospital DBA |
| S21 | ONB-64: real browser write through the real proxy | in a browser, log in and perform one write (for example register a synthetic patient) | succeeds; if 403, the proxy rewrites `Host` or drops the port (section 7) | to be completed by the hospital DBA |
| S22 | Proxy headers and smoke | `python scripts/staging_smoke_checks.py --base-url https://<staging-host> --dsn '<read-only dsn>'`; `curl -sI` on `/healthz` and a missing path | exit 0; the four headers on every response (staging doc A4; DBA checklist 7.10) | to be completed by the hospital DBA |
| S23 | Rollback rehearsal of 0025 with data | after S16, roll the application back to the 0024-era platform service, run the 0025 rollback, `--verify` at 24, then re-apply 0025 and the 0025-era service | catalogue equals the state after 0024; credential rows untouched; re-apply reproducible (`test_onb41_onb51_upgrade_rollback_with_data.py` for the scratch result) | to be completed by the hospital DBA |
| S24 | Restore rehearsal | section 4, at the target major | `pg_restore` exit 0; `--verify` OK; `/readyz` ready (staging doc A7) | to be completed by the hospital DBA |
| S25 | Pooler checks | section 3 | as `PGBOUNCER_VERIFICATION.md` section 4 | to be completed by the hospital DBA |
| S26 | Two-approver synthetic report; object store doctor; key ceremony | staging doc A5, A6, A8 | as that document | to be completed by the hospital DBA |
| S27 | Capacity of operator logins | a controlled burst of synthetic operator logins against staging while watching database CPU | **no expected value exists**: the repository records capacity as unmeasured (limitation R8); bcrypt now runs in the database (0025) | to be completed by the hospital DBA |

## 9. Go / no-go criteria (proposed by engineering for the DBA to ratify; none is a decision)

**NO-GO (any one):**
* Any blank box in section 2 of the DBA checklist, or the approval record does not name the highest migration number to be applied (DBA checklist STOP 1).
* 0024 has not been independently assessed and the plan is to run 0025 (founder's condition).
* No verified backup and no rehearsed restore (STOP 2), or the PostgreSQL major is not 15, 16 or 17 and no one has run section 8 on it.
* Any of the DBA checklist's STOP-list items 3 to 19 (including: `--verify` not `OK`; `log_statement = 'all'` or parameter logging on for the database (STOP 10); `clinical_platform` with LOGIN in a deployment that does not use the operator plane).
* S13 to S15 not passed on this PostgreSQL major (the logging pin), or `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING` set.
* S18 to S21 not passed through the real proxy (the first write after go-live would otherwise be a 403).
* S23 and S24 not rehearsed (no tested way back).
* Any observed value in S7 to S10 differs from the expected one.

**GO (all):** every row of section 8 completed with its expected value or a written, DBA-accepted deviation; the DBA's written approval of 0024 as its own item and 0025 as its own item; a named rollback owner and an on-call contact at GEPER Engineering for the window; the hospital's maintenance window approved; the matching application release (the 0025-era platform service) available as a signed image.

## 10. What has NOT been executed or verified, anywhere (so nobody assumes it was)

* No migration, rollback, preflight or verification of this package was run on a hospital, staging or production database.
* No PostgreSQL version other than 15, 16 and 17; no managed PostgreSQL; no hospital PostgreSQL parameter group; no pgaudit; no `auto_explain` on the hospital's server.
* No PgBouncer, PgCat, pgpool or managed pooler run with 0024 or 0025 (the PgBouncer measurement is at migration 23).
* No hospital proxy, TLS chain, SSO header or browser run for ONB-64; only nginx 1.24 on a scratch host.
* No Docker campaign, restore matrix or compose validation on the 0025 tree (records exist for the 0024-era tree only).
* No 0023-level application image against 0024 or 0025 (ONB-57: NOT VERIFIED; no original artifact exists).
* No capacity measurement of operator logins now that bcrypt runs in the database.
* No independent assessment of 0024 or 0025; no DBA approval; no hospital authorisation.

## 11. Documents that are stale for this package (so the DBA is not misled)

* `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`: written for 0001 to 0024; its function counts say 69 (it predates 0025: 80 after it), and its 0024 text says the operator credential tables remain readable; it does not mention 0025.
* `MIGRATION_0014_0017_DBA_RUNBOOK.md`: table row 0025 exists; sections 3 and 4 (verify and rollback) still describe stage 0024 as the last and list no 0025 rollback step.
* `B4_STAGED_MIGRATION_PACKAGE.md`: no mention of 0025.
* `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 1: lists a `schema.sql` hash (`dc105eef...`) that 0025 superseded; the current value is in section 5.
* `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` R1 and R3 describe the pre-0025 operator-credential and audit-visibility state.
* `MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 6 item 4: "tested here on 16 only" (the readiness report records 15, 16, 17).
The register rows and the 0025 notes are the current statements; the coordinator updates documents, not this package.

## 12. Sign-off (all fields blank; to be completed by the named role in their own hand)

| Field | Hospital DBA | Hospital infrastructure / operations owner | Hospital representative |
|---|---|---|---|
| Name and role | to be completed by the hospital DBA | to be completed by the hospital operations owner | to be completed by the hospital representative |
| PostgreSQL version and provider recorded | to be completed by the hospital DBA | n/a | n/a |
| Highest migration number authorised (23, 24 or 25) | to be completed by the hospital DBA | n/a | to be completed by the hospital representative |
| ONB-41 logging pin confirmed in force (settings output attached) | to be completed by the hospital DBA | n/a | n/a |
| Proxy requirements of section 7 confirmed on the real proxy | n/a | to be completed by the hospital infrastructure owner | n/a |
| Section 8 results attached | to be completed by the hospital DBA | to be completed by the hospital infrastructure owner | n/a |
| Go / no-go decision | to be completed by the hospital DBA | to be completed by the hospital operations owner | to be completed by the hospital representative |
| Signature | to be completed by the hospital DBA | to be completed by the hospital operations owner | to be completed by the hospital representative |
| Date | to be completed by the hospital DBA | to be completed by the hospital operations owner | to be completed by the hospital representative |
