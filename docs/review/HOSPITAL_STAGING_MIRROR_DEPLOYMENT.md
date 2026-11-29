# Hospital staging mirror: how to stand up a staging environment that mirrors production

**Status: PREPARED BY ENGINEERING (worker W6, B12). NOT RUN ON ANY HOSPITAL SYSTEM. This is not an approval and not a statement that a staging environment exists.** The steps were
derived from `docker-compose.clinical.yml`, `docs/CLINICAL_DEPLOYMENT.md`, the DBA checklist (`HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`), the proxy and SSO checklist
(`HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md`) and `PGBOUNCER_VERIFICATION.md`; the smoke script was run against a local scratch stack only (section 6). Every step needing hospital
infrastructure, credentials, people or approval is marked **NEEDS HOSPITAL**; what GEPER engineering has already done is **ENGINEERING-DONE**.

## 1. Purpose and the one rule that matters: synthetic data only

A staging mirror exists so the hospital's DBA, security and operations teams can rehearse the deployment, the migrations, the proxy, the pooler, backup and restore, and the smoke tests on
infrastructure shaped like production, **without any real patient**.

**SAMPLE-DATA POLICY (binding).**
1. **Only synthetic data.** Names, dates of birth, identifiers, VCFs and reports are generated, never copied from a real patient, a production database, a backup or a real run. A real person's data in staging is a data-protection incident.
2. **No production restore into staging.** A `pg_dump` of production, a physical backup, a bucket copy or a screenshot of real data may not be used to populate staging. (The disaster-recovery drill is rehearsed with synthetic data, `DISASTER_RECOVERY_RUNBOOK.md`.)
3. **Staging has its own secrets**, its own database passwords, its own TOTP key shares (made by two staging custodians, rehearsing the D-09 ceremony), its own object-store bucket and KMS key; none of production's.
4. **Clearly labelled.** The staging URL, the report footer if configurable, and the console say STAGING. A staging report is never delivered to a clinician, a LIMS or a patient.
5. **Synthetic fixtures already in the repository** (`geper/test_data/`, the fixtures the tests build) are engineering fixtures, not clinical data and not a validation set (`CLINICAL_VALIDATION_PROTOCOL.md`: running them is not validation).
6. The staging database is rebuilt, not accumulated: it is dropped and re-created from the migrations at each release rehearsal.

## 2. What "mirror" means (parity table)

| Aspect | Production | Staging must match | ENGINEERING-DONE / NEEDS HOSPITAL |
|---|---|---|---|
| Image | the signed package: image digest, `clinical/requirements.lock` | the same image **digest** | build and signing: **NEEDS HOSPITAL** (no image has been built for a hospital; W3 verified the build on a scratch host) |
| PostgreSQL | managed service (version 15, 16 or 17) | the **same major and the same provider type** (managed, no superuser), the same parameter group (idle_in_transaction_session_timeout, log settings, max_connections) | **NEEDS HOSPITAL**; run `scripts/managed_pg_preflight.py` and keep the output (ENGINEERING-DONE: the script) |
| Roles | the five roles created by `python -m clinical.bootstrap` (or by the DBA with `--roles-managed-externally`) | the same procedure | ENGINEERING-DONE (bootstrap); executing it: **NEEDS HOSPITAL** |
| Migrations | 0001..0023 applied by the runner as the hospital DBA | the **same runner and the same package checksum**, run as the DBA | ENGINEERING-DONE (runner, rehearsal on scratch); the hospital run: **NEEDS HOSPITAL** |
| Pooler | PgBouncer (if used) with `docs/review/pgbouncer/pgbouncer.ini` | the same pooler, mode and pool sizes | ENGINEERING-DONE (measured on scratch); the hospital's pooler: **NEEDS HOSPITAL** |
| Reverse proxy | the hospital proxy with the four headers and the trusted-proxy lists | the same proxy product and config | ENGINEERING-DONE (stand-in verified by W3); hospital proxy: **NEEDS HOSPITAL** |
| Object store | a bucket with Object Lock, SSE-KMS and the policies of `docs/review/s3/` | a separate staging bucket, same configuration, `scripts/run_artifact_store_contract.py doctor` clean | ENGINEERING-DONE (files, doctor, emulated runs); real bucket: **NEEDS HOSPITAL** (`S3_OBJECT_LOCK_VERIFICATION_PLAN.md`) |
| MFA key custody | two custodians, two share files | two staging custodians, a rehearsal of the ceremony | ENGINEERING-DONE (W1's 2-of-2 split, `clinical/key_custody.py`); the people: **NEEDS HOSPITAL** |
| Identity provider | local password + TOTP (no SSO exists) | the same | ENGINEERING-DONE (current state); SSO is a future decision, `HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` part 2 |
| Clock | NTP-synchronised | the same | **NEEDS HOSPITAL** (the preflight reports skew) |
| Monitoring and log shipping | the hospital's | the same, with staging labels | **NEEDS HOSPITAL** |

## 3. Procedure

Every command is for the hospital's operations team on the staging hosts. Nothing is to be run against production. Never paste a secret into a shell history or a ticket.

1. **Prepare the host** (**NEEDS HOSPITAL**): Docker with Compose v2.20+, the signed package unpacked, the staging network (database network, proxy, optional pooler).
2. **Preflight the database** (read-only; ENGINEERING-DONE script, run by the DBA): `GEPER_PREFLIGHT_DSN=... python scripts/managed_pg_preflight.py --workers 1`. Every FAIL is resolved or explained; every WARN is read. Keep the output with the staging record.
3. **Secrets:** `scripts/clinical-secrets.sh` (creates the files, never prints), then the two staging custodians make the two MFA key shares (`python -m clinical.key_custody split ...`, each custodian keeping their own file; `scripts/clinical-secrets.sh --check`). **NEEDS HOSPITAL** (two people).
4. **Configuration:** `cp .env.clinical.example .env.clinical`; set `CLINICAL_TRUSTED_PROXIES` / `CLINICAL_FORWARDED_ALLOW_IPS` to the proxy only (an invalid value refuses to start the service), `CLINICAL_ARTIFACT_STORE=s3` with the **staging** bucket, region, lock mode and staging retention (**TEST values, not the production decisions**), and **never** `AWS_ENDPOINT_URL*` (the service refuses to start with it).
5. **Database:** with the bundled database only for a stand-alone rehearsal (`--profile with-db`); for a mirror use the managed service: `python -m clinical.bootstrap` (or the DBA creates the roles and runs it with `--roles-managed-externally`), then `python -m clinical.migrate --preflight`, `--migrate`, **`--verify`** (the hard step: a restore or migration is not accepted until it prints `verdict : OK`). Follow the DBA checklist, section 5 to 7.
6. **Pooler (optional but recommended to mirror production):** `docs/review/pgbouncer/pgbouncer.ini` with the hospital values; point `CLINICAL_WEB_DSN` and `CLINICAL_AUTH_DSN` at it; the migration runner connects **directly** to the database (or through a pooler as measured, `PGBOUNCER_VERIFICATION.md`).
7. **Start:** `docker compose -f docker-compose.clinical.yml --env-file .env.clinical up -d` (the init job runs bootstrap, migrate and verify and blocks the API if they fail). Create the first administrator with the provisioning job.
8. **Proxy:** the hospital proxy in front, the four headers (`docs/DEPLOYMENT_SECURITY_HEADERS.md`), only the proxy can reach the API port (P6 of the proxy checklist).
9. **Object store:** run `scripts/run_artifact_store_contract.py doctor --bucket STAGING_BUCKET ...` (read-only), then, in an approved window, the `contract` command on a **throw-away** staging bucket (`S3_OBJECT_LOCK_VERIFICATION_PLAN.md`).
10. **Load synthetic data only** through the application's own routes (a synthetic organisation, patient, order, VCF, interpretation; the engineering fixtures show the shapes). Rehearse one full report: sign-off by two people, finalise, release, reconciliation (`GET /review/final-artifacts/reconciliation`).
11. **Backup and restore rehearsal** (synthetic data): `DISASTER_RECOVERY_RUNBOOK.md` sections 5 to 7, measuring the staging RPO/RTO; record the results.

## 4. Smoke tests (read-only): `scripts/staging_smoke_checks.py`

```
python scripts/staging_smoke_checks.py --base-url https://STAGING_HOST [--dsn 'postgresql://READER@DB/clinical?sslmode=verify-full'] [--json]
```
It sends only GET requests with no credential and no body, and, with `--dsn`, reads the database in a READ ONLY transaction. It checks: `/healthz` and `/readyz` (a 503 prints its reason class);
the four proxy headers; an unauthenticated `/auth/me` is 401 without detail; `/docs`, `/redoc`, `/openapi.json` are not mounted; no version in the `Server` header; https; the migration verdict is OK and
every file applied; row-level security on every organisation-scoped table; `PUBLIC` does not hold `TEMPORARY`; no application role is a superuser, `BYPASSRLS`, `CREATEROLE`, `CREATEDB` or owns a table.
Exit 0 passed, 1 failed, 2 unreachable. Alongside it: `scripts/managed_pg_preflight.py` (database), `scripts/run_artifact_store_contract.py doctor` (bucket), and the DBA checklist's post-deployment checks.

## 5. Acceptance criteria for "the staging mirror is ready" (all must hold; none has been checked on a hospital system)

| # | Criterion | Evidence kept |
|---|---|---|
| A1 | Only synthetic data present; a statement signed by the data-protection officer | the statement |
| A2 | `managed_pg_preflight.py` has no FAIL and every WARN has a written disposition | the output |
| A3 | `clinical.migrate --verify` prints `verdict : OK` on the staging database after the migration run by the DBA with the signed package checksum | the output and the package hash |
| A4 | `staging_smoke_checks.py` exits 0 through the real proxy, with `--dsn` | the output |
| A5 | The doctor against the staging bucket has no FAIL | the evidence file |
| A6 | A synthetic report is signed by two different approvers, finalised, released, and `reconciliation` returns empty lists | the audit rows |
| A7 | A restore rehearsal (database and bucket, `DISASTER_RECOVERY_RUNBOOK.md`) ends with `--verify` OK and the artefact chain verifying, with the measured RPO and RTO recorded | the drill record |
| A8 | The two custodians rehearsed the key ceremony; a single share cannot start the service | the ceremony log |
| A9 | The proxy checklist part 1 is ticked by the hospital network team on this proxy | the signed checklist |
| A10 | If a pooler is used: the PgBouncer checks of `PGBOUNCER_VERIFICATION.md` section 6 repeated on it | the output |

## 6. What engineering has run (and what it has not)

`scripts/staging_smoke_checks.py` was run against a local uvicorn instance of the real application (scratch PostgreSQL 15.20, no proxy, no TLS): the database part passed (migration verdict OK, 40 tables with RLS,
no privileged role) and the HTTP part failed exactly where it should (the four proxy headers absent because no proxy was in front; `/readyz` 503 `totp_key_custody_misconfigured` because the run used the retired single-key
variable, not the two shares). That shows the script discriminates; it is **not** a staging result. `clinical/tests/test_w6_staging_smoke_checks.py` (6 tests) pins its behaviour. No staging environment exists.
