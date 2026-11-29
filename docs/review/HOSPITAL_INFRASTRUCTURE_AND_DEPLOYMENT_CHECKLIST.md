# Hospital infrastructure and deployment checklist (consolidated)

**Prepared by GEPER Engineering (worker W6, B12), 2026-11-29. Nothing here has been done on a hospital system, and nothing touches one.** The checklist consolidates what GEPER can prepare
(managed PostgreSQL, PgBouncer, identity provider, staging mirror, clinical validation) and marks **every step that needs hospital infrastructure, credentials, data, personnel or approval**.
It is not an approval to deploy and not a statement that any hospital step has been taken. For the DBA migration steps themselves the authority is
`HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`; for the proxy `HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md`.

Legend. **ENGINEERING-DONE**: the artefact exists and was exercised on scratch infrastructure by engineering (how: the cited document). **NEEDS HOSPITAL**: only the hospital can do it (what it needs is in the last column).
Many rows are both: the tool is engineering-done, running it on the hospital's system needs the hospital.

## A. Decisions and approvals that gate everything (none has been given)

| # | Step | State | Needs |
|---|---|---|---|
| A1 | Founder: Object Lock mode (GOVERNANCE or COMPLIANCE) and staging retention, with Legal/Privacy | **NEEDS HOSPITAL** (decision) | `RPT01_D07_LOCK_MODE_COMPARISON.md`, `RPT01_D07_STAGING_RETENTION_PROPOSAL.md` |
| A2 | Founder: RPO/RTO targets, backup schedule, replica/Region and KMS multi-Region | **NEEDS HOSPITAL** (decision) | `DISASTER_RECOVERY_RUNBOOK.md` sections 2 and 4 |
| A3 | Founder: SSO yes/no, MFA ownership, offboarding, role mapping (S-1 to S-6) | **NEEDS HOSPITAL** (decision) | `HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` part 2 |
| A4 | Clinical leadership: every validation threshold except the zero-tolerance P/LP<->B/LB rule; scope; sign-offs | **NEEDS HOSPITAL** (clinical) | `CLINICAL_VALIDATION_PROTOCOL.md` |
| A5 | Hospital DBA approval; independent security assessment of the tenant isolation | **NEEDS HOSPITAL**; none has occurred | `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` |
| A6 | The two MFA key custodians named (two different people) | **NEEDS HOSPITAL** (cannot be enforced by software) | `docs/CLINICAL_DEPLOYMENT.md` |
| A7 | Legal-hold personnel and whether a separate legal-hold store identity is wanted | **NEEDS HOSPITAL** (decision) | `docs/review/s3/README.md` |

## B. Managed PostgreSQL (no superuser)

| # | Step | State | Needs |
|---|---|---|---|
| B1 | Provision PostgreSQL 15, 16 or 17 (managed), UTF8, TLS enforced by the service | **NEEDS HOSPITAL** | the service, the DBA |
| B2 | Run `scripts/managed_pg_preflight.py` as the migration role (read-only): version, role creation, database ownership, `pg_has_role`, RLS, pgcrypto, `idle_in_transaction_session_timeout`, `statement_timeout`, `max_connections` vs the connection budget, TLS, logging (parameter capture), clock | script **ENGINEERING-DONE** (validated on PostgreSQL 14, 15, 16, 17 scratch servers including a limited non-superuser role and the old-version failure; 25 tests) ; the run **NEEDS HOSPITAL** | a DSN for the migration role |
| B3 | Read each WARN/FAIL and settle it with the provider (e.g. set `log_statement = none/ddl`, `log_parameter_max_length = 0`, `idle_in_transaction_session_timeout = 30s-60s` per role) | **NEEDS HOSPITAL** | provider console |
| B4 | Optional active probe on a disposable database: `scripts/managed_pg_compat/check_managed_pg.py` (creates and drops a scratch schema) | script **ENGINEERING-DONE** (earlier work); the run **NEEDS HOSPITAL** | a disposable database |
| B5 | Create the five roles: `python -m clinical.bootstrap`, or the DBA creates them and runs `--roles-managed-externally` (PostgreSQL 16 needs ADMIN OPTION on existing roles). The sixth role `clinical_platform` (from 0024, `NOLOGIN`) is created by the migration, **not** by bootstrap; if the executing role cannot `CREATE ROLE`, the DBA runs `CREATE ROLE clinical_platform NOLOGIN;` first | **ENGINEERING-DONE** (bootstrap) ; run **NEEDS HOSPITAL** | the DBA |
| B6 | Migrate and verify: `python -m clinical.migrate --preflight`, `--migrate`, `--verify` (must print `verdict : OK`) with the signed package checksum | **ENGINEERING-DONE** on scratch 15/16/17 (V3); the hospital run **NEEDS HOSPITAL** | `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` |
| B7 | Connection budget: `workers x (CLINICAL_MAX_WEB_CONNECTIONS 32 + CLINICAL_MAX_AUTH_CONNECTIONS 16) + others` below `max_connections`, or a pooler (section C) | script computes it; the sizing **NEEDS HOSPITAL** | the provider's limits |
| B8 | Backups, PITR retention, restore rehearsal. **A restore into a new cluster needs `CREATE ROLE clinical_platform NOLOGIN;` before `pg_restore`** (a dump carries no roles; bootstrap does not create this one) | tooling and runbook **ENGINEERING-DONE** (emulated; the documented sequence with that step worked on a scratch cluster in the final campaign); the schedule and a hospital rehearsal **NEEDS HOSPITAL** | `DISASTER_RECOVERY_RUNBOOK.md` (procedure A, step 2) |

## C. PgBouncer (optional but recommended in front of the database)

| # | Step | State | Needs |
|---|---|---|---|
| C1 | Obtain PgBouncer (hospital package repository) | **NEEDS HOSPITAL**; engineering obtained 1.22.0 (Ubuntu) and 1.26.1 (PGDG, SHA-256 checked) by `dpkg-deb -x` for scratch use | the hospital's approved package |
| C2 | Configuration from `docs/review/pgbouncer/pgbouncer.ini` with the hospital's host, TLS files, SCRAM verifiers in `userlist.txt` (never plaintext) | file **ENGINEERING-DONE**; values **NEEDS HOSPITAL** | `PGBOUNCER_VERIFICATION.md` |
| C3 | Point `CLINICAL_WEB_DSN` and `CLINICAL_AUTH_DSN` (and the worker DSN) at the pooler; the migration runner connects directly (or through it as measured) | **NEEDS HOSPITAL** | secrets |
| C4 | Repeat the checks of `PGBOUNCER_VERIFICATION.md` section 6 on the hospital's pooler and version | harness **ENGINEERING-DONE**; the run **NEEDS HOSPITAL** | `clinical/tests/w6_pgbouncer_checks.py` |
| C5 | Monitoring of `SHOW POOLS` (client wait), `query_wait_timeout` errors, server connections vs `max_connections` | **NEEDS HOSPITAL** | monitoring |

## D. Object storage, keys and disaster recovery

| # | Step | State | Needs |
|---|---|---|---|
| D1 | Create the bucket with Object Lock and versioning, Block Public Access, ownership enforced, SSE-KMS, logging, no lifecycle expiry; attach `docs/review/s3/*.json` (placeholders filled in) | files **ENGINEERING-DONE** (validated locally and in the emulator); creation **NEEDS HOSPITAL** | I-1 to I-5 of `S3_OBJECT_LOCK_VERIFICATION_PLAN.md` |
| D2 | `scripts/run_artifact_store_contract.py doctor` (read-only) on the bucket | **ENGINEERING-DONE** (emulated); run **NEEDS HOSPITAL** | the auditor role |
| D3 | `contract` + probes on a throw-away test bucket in an approved window | **ENGINEERING-DONE** (emulated); run **NEEDS HOSPITAL; BLOCKED BY INFRASTRUCTURE today** | test bucket, window, application role |
| D4 | KMS key, key policy, deletion protection | policy **ENGINEERING-DONE**; creation **NEEDS HOSPITAL** | the key administrators |
| D5 | MFA key ceremony (two custodians), shares mounted, `clinical-secrets.sh --check` | **ENGINEERING-DONE** (W1) ; run **NEEDS HOSPITAL** | two people |
| D6 | DR rehearsal on staging (synthetic data) with measured RPO/RTO | **ENGINEERING-DONE** on scratch; **NEEDS HOSPITAL** | staging |
| D7 | Whether replication/backup preserves object **version ids**; if not, `dr_verify_artifacts.py remap-*` | tool **ENGINEERING-DONE**; the fact **BLOCKED BY INFRASTRUCTURE** | a replica |

## E. Identity provider and reverse proxy

| # | Step | State | Needs |
|---|---|---|---|
| E1 | Reverse proxy with the four headers, TLS, `CLINICAL_TRUSTED_PROXIES` / `CLINICAL_FORWARDED_ALLOW_IPS`, only the proxy reaches the API | documents and stand-in verification **ENGINEERING-DONE** (W3); on the hospital proxy **NEEDS HOSPITAL** | the proxy |
| E2 | SSO: today there is **none**: local password + mandatory TOTP only (AUTH-14, AUTH-15, D-09) | current state **ENGINEERING-DONE** | |
| E3 | If SSO is wanted: decisions S-1..S-6, the IdP's details, then an implementation satisfying R1..R10, then an independent review | requirements **ENGINEERING-DONE** (document); everything else **NEEDS HOSPITAL**; implementation **NOT STARTED** | `HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` part 2 |
| E4 | Break-glass accounts and their rehearsal | **NEEDS HOSPITAL** | two custodians |
| E5 | Operator-plane break-glass job `clinical-platform-recovery` (Compose profile `ops`; mounts the administrative DSN secret only; re-issues a lapsed bootstrap activation code with one hospital authoriser and one independent GEPER Security verifier named with references; audited). Decide whether it stays available or is run only from the DBA's host, and who may run it | job and Docker drill **ENGINEERING-DONE** (scratch stack); **new, not independently assessed**; the decision **NEEDS HOSPITAL** | `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` section 4.4 |

## F. Staging mirror

| # | Step | State | Needs |
|---|---|---|---|
| F1 | Stand up staging per `HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md`, **synthetic data only** | procedure **ENGINEERING-DONE**; **NEEDS HOSPITAL** to execute | infrastructure, secrets, people |
| F2 | `scripts/staging_smoke_checks.py` (read-only) through the real proxy, with `--dsn` | script **ENGINEERING-DONE** (6 tests; run against a local app); run **NEEDS HOSPITAL** | the staging URL |
| F3 | Acceptance criteria A1..A10 of that document, signed | **NEEDS HOSPITAL** | the named roles |

## G. Clinical validation

| # | Step | State | Needs |
|---|---|---|---|
| G1 | Approve the protocol; fix every blank threshold; name the roles | protocol **ENGINEERING-DONE**; approval **NEEDS HOSPITAL** | `CLINICAL_VALIDATION_PROTOCOL.md` |
| G2 | Pin code tag, genome build, PIPE-12 manifest, ClinVar release; run the feasibility pre-count | **NEEDS HOSPITAL / the study team** | |
| G3 | If a hospital cohort is used: ethics, consent basis, de-identification, DPIA, data-use agreement | **NEEDS HOSPITAL** | |
| G4 | The runs, the report and its signature | **NEEDS HOSPITAL**; **no validation has been performed; a synthetic or test run is not clinical validation** | |

## H. Hand-over: what the hospital receives from engineering

`scripts/managed_pg_preflight.py`, `scripts/run_artifact_store_contract.py`, `scripts/dr_verify_artifacts.py`, `scripts/staging_smoke_checks.py`, `scripts/run_emulated_s3_checks.sh`,
`scripts/dr_drill.py`, `docs/review/pgbouncer/pgbouncer.ini`, `docs/review/s3/*`, and the documents named above. None of them has been run on a hospital system. None changes a hospital system unless
its documented write step is invoked deliberately (`contract`, `remap-apply`, the DBA's migration), each of which refuses to run without an explicit confirmation.
