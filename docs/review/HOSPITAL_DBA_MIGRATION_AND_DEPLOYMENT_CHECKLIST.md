# Hospital DBA migration and deployment checklist (migrations 0001 to 0024, cutover to database-authenticated tenancy, then the onboarding migration)

**Prepared 2026-11-28 by GEPER Engineering (verification sprint worker V5), for the hospital DBA and deployment team.**
Sources it was derived from: `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md`, `docs/CLINICAL_DEPLOYMENT.md`, `docs/review/DATA11_APPLICATION_CUTOVER.md`,
`docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`, `docs/DEPLOYMENT_SECURITY_HEADERS.md`, and the files `clinical/migrations/0001..0024_*.sql` and `clinical/migrations_rollback/*.sql`.

> **WARNING. EVERYTHING IN THIS DOCUMENT IS FOR THE HOSPITAL DBA TO RUN, AND ONLY AFTER THE APPROVALS IN SECTION 2. NEVER BY ENGINEERING AGAINST A HOSPITAL DATABASE.**
> **GEPER Engineering has run NONE of these commands against any hospital or production system.** Every output labelled "observed on scratch DB" came from a throwaway PostgreSQL 16.15 cluster
> (127.0.0.1:54375, created for this document, synthetic data only, two throwaway organisations). A scratch result shows that a command runs and what it prints on an empty database; it is not
> evidence about a hospital database, its volumes, its roles, its pooler or its PostgreSQL version. **This document is not an approval to deploy.** Nothing here claims a clinical, legal,
> DBA, hospital or independent-security approval; none has been obtained (see `APPROVAL_TRACKER.md`).
>
> Every command block below is preceded by a reminder line. Every value in `<angle brackets>` is yours to supply. Never paste a password or a token into this document, a ticket or a shell history:
> use `read -rs`, a secret store, or `~/.pgpass`.

> **UPDATE 2026-11-29: MIGRATION 0024 (hospital onboarding) IS NOW PART OF THE SEQUENCE, AND SECTIONS 0 TO 10 ARE EXTENDED ACCORDINGLY. It is NEW AND NOT INDEPENDENTLY ASSESSED, and no hospital DBA has reviewed it.**
> 0024 adds a sixth role (`clinical_platform`), 5 tables, 38 definer functions (69 in the database), and **narrows `clinical_web` / `clinical_worker` on `organisations`**; its rollback **DROPS the new tables and discards every
> operator account, session, backup code and invitation**. It has a **data preflight** (accounts whose e-mail differs only in letter case). Read **section 5.4** (this document, short) and
> `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` (the detail) before the window. **Everything below that says "23", "five roles", "40 organisation-scoped tables" or "observed on scratch DB" describes the state
> at 0023 as it was measured on 2026-11-28; it is historical for that statement, and the 0024 values are given in section 5.4.** The scratch evidence for 0024 is in the notes document, section 7; none of it ran on a hospital system.

**How to read the labels.** "Expected" is what the repository's own documents or migrations say the value must be. "Observed on scratch DB" is what the command printed during the preparation of this
document. If your output differs from "expected", that is a STOP (section 9) until Engineering and you have understood why.

---

## 0. Scope, versions and the files you must hold

* Target: bring a PostgreSQL database from its current clinical schema version up to **version 24** (23 is the DATA-11 cutover; 24 is the onboarding migration, section 5.4) and start the application release that goes with it. The runbook's own prerequisite is that the
  database is **already at version 13 with `--verify` clean**; section 4.0 says what to do if it is not.
* PostgreSQL: **16.15 was the only version used** for 0014 to 0023. PostgreSQL 15 and 17 were NOT run for those migrations (0024 alone was also run on scratch 15.20 and 17.12, notes section 7) (the earlier 0012/0013 package was run on 15.20, 16.15 and 17.12). A managed
  PostgreSQL service, Kubernetes, a pooler other than PgBouncer 1.22.0 and PgCat 1.2.0, and any hospital-size database were NOT tested (tracker rows DB-08, DB-09).
* The five application roles and what they are for (section 3), the migrations (section 5), the cutover order (section 6), the post-deployment checks (section 7), monitoring (section 8), the STOP list (section 9).

**Migration inventory.** Checksums are the SHA-256 recorded by the runner in `schema_migrations.checksum` and equal to `sha256sum` of each file, **as measured on this working tree on 2026-11-28 at about
23:05 UTC**. The tree is uncommitted and other work may change a file before you receive it: the **signed package you were given is authoritative**; recompute and compare (section 5.1).

| Ver | File | SHA-256 observed | What it adds (one line) |
|---|---|---|---|
| 12 | `0012_report_chain_uniqueness.sql` | `4a82f7e997232ea1f3ee6babe87bc5c12a82b674b045d774641a01554d1c492a` | three unique indexes on the report chain |
| 13 | `0013_actor_integrity_and_list_indexes.sql` | `7c05d4e7ce6048b9fe529c83dd4da8be6c70ae1d39fd80e8745731749e22232b` | `test_genes.org_id`, 11 actor foreign keys, 4 indexes (maintenance window; needs the audit index pre-built) |
| 14 | `0014_report_review_workflow.sql` | `9cba23cfba2b21f865889fa4bcad0fbf62de133fa0caff1734a3fb1565b8377b` | tables `claim_resolutions`, `report_returns` |
| 15 | `0015_retraction_notification_worklist.sql` | `b0dfc437b09b7e472cbbcd866dcb331ecd0a7bdeddb3318b31dab93f60c0c88f` | table `retraction_notification_events` |
| 16 | `0016_report_presented_artifacts.sql` | `059c78e3a86c7b5ae97ae8227f31177f242b96e72d284d8327e2ea0f31bdaba5` | table `report_presented_artifacts` |
| 17 | `0017_least_privilege_grants.sql` | `b8f124bac6801a2fae4ed1fe9cc5e5d0d3b30e9adfc6c58c240b5d5f1dd98a49` | narrower grants, 3 trigger functions, 5 triggers (**the only stage before 0022 that can break a running application**) |
| 18 | `0018_retraction_clinical_review.sql` | `566b5faf3984481f19d4f4d1df4f1f6f0a022f14ab41fe1080a51a53310e62e7` | table `retraction_review_events` |
| 19 | `0019_report_final_artifacts.sql` | `335798d95585cf465ab3a1e46ab6e64a1313d79d02209689a6e7e3c72f869d55` | table `report_final_artifacts` (hashes and object-store references, no bytes) |
| 20 | `0020_legal_hold_workflow.sql` | `0137de2ab40a01fbaf13164a7b35738ba77e90673a9b9c002c4e6ee7796370f1` | role `Legal and Privacy`, table `report_legal_hold_events` |
| 21 | `0021_tenant_isolation_and_least_privilege.sql` | `41fc498e6968be5454c180e7730ecde90f8efc4e91aaad836b67bfa87e26fd89` | column-scoped UPDATE; RLS on 4 tables (superseded by 0022/0023 but still applied in order) |
| 22 | `0022_database_authenticated_tenant_isolation.sql` | `b4f4e9266160229ad5bd7c3c44e7d6b3c3fc53e3ec832fdaf05ca2609e10ac2f` | hashed session tokens, private schema, definer functions, deny-by-default RLS on all 40 organisation-scoped tables, the roles `clinical_web`, `clinical_worker`, `clinical_auth` |
| 23 | `0023_application_cutover_legacy_role_retirement.sql` | `c922d8f58f3554698e4abfb7abbdde7838d42aea513855ab9307ea0fb7b9e1fd` | **the cutover**: drops legacy permissive policies, retires `clinical_app` to INSERT-only on four tables, binds `clinical_retention` per organisation |
| 24 | `0024_platform_operators_and_onboarding.sql` (rollback `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165`) | `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` (measured 2026-11-29; **the 2026-11-28 time stamp above does not apply to this row**) | **onboarding**: role `clinical_platform`, 5 tables, 27 `organisations` columns, 38 definer functions, narrowing of the request roles on `organisations`, per-organisation unique e-mail index (data preflight). **Not independently assessed.** Its rollback is destructive (section 5.4) |

---

## 1. Rules of the road (read once)

1. **One approval record per stage.** The runner now has **per-stage control (VF-08)**: `python -m clinical.migrate --migrate --up-to N` applies the pending migrations up to and including N, in order, and stops;
   `--migrate --only N` applies exactly N and refuses while a predecessor is unrecorded (section 5.2, Route 2; package, digests and evidence in `docs/review/B4_STAGED_MIGRATION_PACKAGE.md`). A plain `--migrate`
   still applies **every pending migration**, each in its own transaction, so use it only when the approval covers the whole range. A refusal part-way leaves the **earlier migrations of that run applied**, and the
   runner now says so in its message (`PARTIAL RUN: ...`): observed on scratch DB, `--migrate` applied 12 and then refused 13, leaving the database at version 12 (section 4.0).
2. **Migrations are forward-only.** The runner has no down command. The recovery path for anything not covered in section 5.4 is **the backup**.
3. **Never edit an applied migration file** (checksum mismatch makes `--verify` fail with `schema_migration_checksum_mismatch`); never edit `schema_migrations` except as the rollback steps below say.
4. **Never run GEPER's test suite against a hospital database.** It resets schemas and changes roles. Tests run only against disposable scratch databases.
5. **Do not use `docker compose up -d` to upgrade a running stack** (Compose removes the serving API container before the init job succeeds; `docs/CLINICAL_DEPLOYMENT.md` "Upgrading a running stack"). Run the
   init steps as separate commands as below. Compose-based variants of these commands were **not run** by this author.
6. Leave `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` and `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` **unset** (OFF) unless the named approvals in the tracker exist (rows C-01 to C-03, F-14).
7. Every command below assumes your shell is in the root of the **signed release package** (the directory containing `clinical/`) and uses the Python environment of the release image.

---

## 2. Prerequisites and sign-offs required BEFORE ANY STEP

Tick each box yourself. **Do not proceed past a blank box.** Tracker row IDs are in `APPROVAL_TRACKER.md`.

| Done | Required before any command in sections 3 to 7 | Who signs | Tracker |
|---|---|---|---|
| [ ] | Hospital authorisation for a preflight or migration against the database that holds patient data | hospital representative | DB-01 |
| [ ] | Independent technical review of 0012 and 0013 completed by a person who did not write them (if the database is below version 13); operations owner has ratified the acceptance criteria and the maintenance window | independent reviewer; operations owner | DB-02, DB-03 |
| [ ] | The migrations 0014 to 0024 and rollback scripts reviewed by you (**0024 has had no review by anyone outside engineering**); the **approval record names the highest migration number authorised in this window** | hospital DBA; hospital representative | DB-05 |
| [ ] | The independent security assessment of the 0022/0023 architecture is complete **or** the hospital has recorded its decision to proceed without it (the repository records that none has taken place; its own documents call it mandatory before clinical deployment) | independent assessor; founder; hospital | S-01, F-07 |
| [ ] | **For 0024:** the hospital has decided whether to apply the onboarding migration in this window (it can be left out: the approval record names the highest migration number authorised, 23 or 24), has recorded that **0024 and the platform plane are not independently assessed** (the assessment package's section 17 is engineering evidence only), and has read the destructive rollback statement (section 5.4) | hospital DBA; hospital representative; founder | DB-05, S-01 |
| [ ] | Confirmation that no shared environment ever applied the earlier `bytea` form of 0019 (if one did, STOP: a different forward migration is needed and does not exist) | founder holds this knowledge; DBA records it | DB-06 |
| [ ] | A **verified backup** taken immediately before the window and a **restore rehearsed** on a scratch copy (section 7.7 shows the exact steps and what they print) | hospital DBA | DB-12 |
| [ ] | Maintenance window approved; the API and the workers can be stopped for it | operations owner | DB-03 |
| [ ] | PostgreSQL major version recorded; you accept that 0014-0023 were tested on 16.15 only (15/17: not run); 0024 was run on scratch 15.20, 16.15 and 17.12 (not on yours) | hospital DBA | DB-08 |
| [ ] | Two named custodians for the TOTP key file, each holding an independently stored copy (never with a database backup) | hospital | F-08, DB-16 |
| [ ] | At least two people who will be Administrators (recovery of a lost second factor needs two different Administrators) | hospital | DB-16 |
| [ ] | A TLS-terminating reverse proxy exists; its owner has the header and forwarded-address requirements (section 7.10); the API is not published directly | hospital IT | I-04 |
| [ ] | The object-store decisions (lock mode, staging retention, store, bucket, credentials) are **made** or you accept that **no report can be finalised or released** until they are (fail closed) | founder; Legal/Privacy | F-15, F-16, L-04 |
| [ ] | The application release that matches 0014-0024 (the build that connects as `clinical_web`, `clinical_auth`, `clinical_worker`) is available as a signed image or package | engineering hand-over | DB-07 |
| [ ] | A rollback owner and an on-call contact at GEPER Engineering for the window | hospital; engineering | |

---

## 3. Roles, credentials, secrets and key custody

### 3.1 The five roles (after migration 0023; 0024 adds a sixth, `clinical_platform`, below the table)

| Role | Used by | DSN variable (secret file) | Can | Cannot |
|---|---|---|---|---|
| `clinical_web` | every API route except the two login routes | `CLINICAL_WEB_DSN` (`clinical_web_dsn`) | `bind_tenant(token)` per transaction; read and write its **bound** organisation's rows | see any row unbound; read `sessions`, password hashes, TOTP secrets; mint a session |
| `clinical_auth` | the API's `/auth/login` and `/portal/login` routes only | `CLINICAL_AUTH_DSN` (`clinical_auth_dsn`) | read credentials, record failed logins, **mint** sessions | read or write `sessions`; bind a tenant; read clinical tables |
| `clinical_worker` | the two processing workers | `CLINICAL_WORKER_DSN` (`clinical_worker_dsn`) | `worker_job_bind(job, org)`; bound-organisation rows | `bind_system_tenant`; mint; read secrets |
| `clinical_retention` | the retention library (nothing schedules it today) | `CLINICAL_RETENTION_PASSWORD` for the role; no shipped service uses a DSN | `bind_retention_tenant(org)`; tombstone columns for one organisation per transaction | read or write other organisations |
| `clinical_app` | operator provisioning only (`python -m clinical.provision`) | `CLINICAL_DSN` (`clinical_dsn`) | INSERT on `organisations`, `users`, `role_assignments`, `audit_log` | SELECT, UPDATE, DELETE anything else; call any definer function |
| (administrative) | migrations, bootstrap, maintenance | `CLINICAL_BOOTSTRAP_DSN` (`clinical_bootstrap_dsn`) | owner / superuser actions | (it is yours: never give it to an application process) |

**Sixth role, from 0024: `clinical_platform`** (the GEPER operator plane). Created `NOLOGIN` by the migration; it holds **no privilege on any clinical table**, executes 22 `platform_*` definer functions and reads
`organisations`, `audit_log` (operator rows) and `staff_invitations` (initial-administrator rows) **only while an active operator is bound to the transaction**. Give it LOGIN and a password **only if the operator plane is deployed**
(`CLINICAL_PLATFORM_PASSWORD`; notes document section 5, step 3); otherwise leave it `NOLOGIN`. Six distinct passwords, then, if all are used.

**Break-glass job that holds the administrative credential (final freeze).** The Compose file `docker-compose.clinical.yml` has a one-shot job `clinical-platform-recovery` (profile `ops`, `restart: "no"`) whose entrypoint is `python -m clinical.platform_bootstrap reissue-code`. It mounts **only** the secret `clinical_bootstrap_dsn` (**your administrative / owner DSN**), is on the `db` network only and publishes no port. It re-issues the activation code of a bootstrap platform operator who never activated, needs one hospital authoriser and one independent GEPER Security verifier named with references, is audited in `audit_log`, and refuses the five application roles and `clinical_platform` by name. Procedure and residuals: `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` section 4.4 and `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` 17.11 (b). **It is new, not independently assessed, and not reviewed by any hospital DBA: whether the hospital keeps this job available, or runs the command only from the DBA's own host, is the DBA's decision (`NEEDS HOSPITAL`).** It is not part of any migration stage.

The three bound DSNs have **no fallback** to a shared DSN: a process refuses to start without its own, and `/readyz` names the missing variable (observed on scratch DB, section 7.2). Five distinct strong
passwords are required; never reuse one across roles.

### 3.2 Create the secret files (Compose deployments) or the equivalent in your secret store

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
# creates 13 files, mode 600, never overwrites, never prints a value; use a directory OUTSIDE the repository checkout
sh scripts/clinical-secrets.sh --dir /secure/path/clinical-secrets --db-host <database-host> --db-name <database-name>
sh scripts/clinical-secrets.sh --dir /secure/path/clinical-secrets --check
```
Observed on scratch DB (against a scratch directory): 13 files created (`postgres_password`, `clinical_app_password`, `clinical_retention_password`, `clinical_web_password`, `clinical_worker_password`,
`clinical_auth_password`, `clinical_first_admin_password`, `clinical_totp_secret_keys`, `clinical_dsn`, `clinical_web_dsn`, `clinical_auth_dsn`, `clinical_worker_dsn`, `clinical_bootstrap_dsn`), directory
mode 700, `--check` ended `result: no problems found`. **For an externally managed PostgreSQL replace `clinical_bootstrap_dsn` and `clinical_dsn` with the real strings before first use**; the script
writes DSNs that name `postgres` as the administrative user, which is only right for the bundled database. Percent-encode any reserved character in a password you choose yourself.

### 3.3 TOTP key custody (two custodians)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
# one Fernet key (the list is comma-separated; the FIRST key encrypts new secrets, EVERY key decrypts)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > /secure/path/clinical_totp_secret_keys
chmod 600 /secure/path/clinical_totp_secret_keys
```
(`cryptography` import verified on the scratch host.) Rules from `docs/CLINICAL_DEPLOYMENT.md` "Multi-factor authentication key": two named custodians, each with an independent copy, **never stored with a
database backup**; rotation is `NEW,OLD` (keep every old key indefinitely: nothing re-encrypts existing secrets); a missing or empty key stops the container (exit 66) and, without it, **every staff login
fails closed**; losing the only key locks every enrolled user out of the second factor (backup codes, then two-Administrator recovery). A missing OLD key is invisible to `/readyz`: affected users find out at login.

### 3.4 Create the roles with their passwords (bootstrap)

The bootstrap needs `CLINICAL_BOOTSTRAP_DSN` (administrative) and **all five** passwords (the three bound roles are all-or-none). It is idempotent: an existing role is altered to the supplied password with LOGIN.
It computes a SCRAM-SHA-256 verifier on the client, so the server log never holds a cleartext password.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
export CLINICAL_BOOTSTRAP_DSN='postgresql://<admin_role>@<host>:5432/<database>'    # password via ~/.pgpass or PGPASSWORD, not in the string
read -rs CLINICAL_APP_PASSWORD;       export CLINICAL_APP_PASSWORD
read -rs CLINICAL_RETENTION_PASSWORD; export CLINICAL_RETENTION_PASSWORD
read -rs CLINICAL_WEB_PASSWORD;       export CLINICAL_WEB_PASSWORD
read -rs CLINICAL_WORKER_PASSWORD;    export CLINICAL_WORKER_PASSWORD
read -rs CLINICAL_AUTH_PASSWORD;      export CLINICAL_AUTH_PASSWORD
python -m clinical.bootstrap            # roles only; do NOT add --apply-schema on a database that already has a schema
echo "exit=$?"
```
Observed on scratch DB (empty cluster, no `clinical_*` roles before):
```text
clinical_app: created (LOGIN, password set)
clinical_auth: created (LOGIN, password set)
clinical_retention: created (LOGIN, password set)
clinical_web: created (LOGIN, password set)
clinical_worker: created (LOGIN, password set)
schema.sql: not applied (--apply-schema not given)
exit=0
```
Exit codes: 1 = missing variable or no connection; **2 = privilege shortfall, NOTHING was changed** (it prints the exact fix); 4 = database error, nothing committed. Privilege model: a superuser is never
required; the administrative role needs CREATEROLE and, on PostgreSQL 16+, `ADMIN OPTION` on roles that already exist; or use `--roles-managed-externally` (an administrator creates the two legacy roles with
LOGIN and passwords, bootstrap only verifies them). **With `--roles-managed-externally` the three bound roles are not verified by bootstrap**: migration 0022 creates them if it can; if your executing role cannot
`CREATE ROLE`, create them yourself before 0022:

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
CREATE ROLE clinical_web    NOLOGIN;
CREATE ROLE clinical_worker NOLOGIN;
CREATE ROLE clinical_auth   NOLOGIN;
-- then, in psql, give each its own password WITHOUT putting it in a statement (psql hashes it on the client):
--   \password clinical_web
--   ALTER ROLE clinical_web LOGIN;      (and the same for clinical_worker and clinical_auth)
```
(This `--roles-managed-externally` variant and the `\password` form were **not run**.) From 0024 the same applies to the sixth role: migration 0024 creates `clinical_platform` (`NOLOGIN`) if it can; if your executing role cannot `CREATE ROLE`, run `CREATE ROLE clinical_platform NOLOGIN;` yourself before 0024.

### 3.5 Check the executing role's privileges and the context (read-only)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT current_user, r.rolsuper AS is_superuser, r.rolcreaterole AS has_createrole,
       pg_get_userbyid(d.datdba) = current_user AS owns_database,
       has_schema_privilege(current_user, 'public', 'CREATE') AS can_create_in_public
  FROM pg_roles r, pg_database d WHERE r.rolname = current_user AND d.datname = current_database();
SELECT current_database(), current_user, current_schemas(false), to_regclass('consents');
SHOW server_version; SHOW log_statement; SHOW log_parameter_max_length;
```
Expected: at least one of `is_superuser` / `owns_database` is true (migration 0010 refuses otherwise); `can_create_in_public` true; `log_statement` is **not `all`** (a statement log with parameters would write
session-token hashes; the application sends only hashes, but keep database logs access-controlled regardless: `DATA11_APPLICATION_CUTOVER.md` section 8.3).
Observed on scratch DB: `postgres | t | t | t | t`; `v5_dba | postgres | {public} | consents`; `16.15`; `none`; `-1`.

### 3.6 Enrolment-code hand-over (first Administrator)

The provisioning command prints a **one-time enrolment code once** (valid 24 hours, stored only as a hash). Hand it to the first Administrator **out of band, not in the same message as the password**.
The Administrator's password is the content of `clinical_first_admin_password`: read it once, store it in a password manager, **delete the file**. Section 6 shows the command and its observed output.

---

## 4. Preflight (read-only), in order

### 4.0 Where is the database now?

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
export CLINICAL_BOOTSTRAP_DSN='postgresql://<admin_role>@<host>:5432/<database>'
python -m clinical.migrate --status
python -m clinical.migrate --preflight        # READ ONLY. exit 5 = at least one blocker, nothing changed
echo "preflight exit=$?"
```
Expected before this window: `version : 13`, `verdict : OK` and `pending : 14..23`. **If the version is below 13, STOP this checklist** and follow `docs/CLINICAL_DEPLOYMENT.md` sections "Upgrading to migration 0011"
(build `consents_patient_scope_latest` first if `consents` holds rows) and "Upgrading to migrations 0012 and 0013" (maintenance window, audit index). The audit index step was exercised on scratch:

Observed on scratch DB (a database at version 11 with one audit row): `--preflight` exited **5**:
```text
prerequisite 0013: ACTION REQUIRED: table audit_log holds rows and index audit_org_timestamp has not been built; 0013 refuses until the operator builds it without blocking writers. Remedy: CREATE INDEX CONCURRENTLY audit_org_timestamp ON audit_log (org_id, "timestamp", log_id);
STOP (operator): complete or resolve the prerequisites above before --migrate; none of them involves editing rows.   [exit 5]
```
and `--migrate` **applied 12, then refused 13 and changed nothing of 13** (exit 2: `database state after the failure ... applied 1..12; pending 13`). After building the index
(`CREATE INDEX CONCURRENTLY audit_org_timestamp ON audit_log (org_id, "timestamp", log_id);`, autocommit, outside a transaction, as the table owner; observed `CREATE INDEX`, `indisvalid = t`) the preflight
exited 0 and `--migrate` then applied 13 and `--verify` was `OK`.

### 4.1 Data preflight for pending migrations (identifiers only; no names, dates of birth or free text)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
python -m clinical.migration_preflight --details 12
python -m clinical.migration_preflight --details 13
python -m clinical.migration_preflight --details 24     # before stage 0024: organisations holding accounts whose e-mail differs only in letter case (identifiers and counts, never an address)
```
`--details VERSION` is the only option (`python -m clinical.migration_preflight --help`). Both are READ ONLY. A non-zero count is a **STOP**: give the list to the authorised data owner; nothing in the repository
repairs a row. Observed on scratch DB (empty tables): every line ended `0 group(s)`. For 0014 to 0023 the migrations change no existing row and the runbook says no data preflight is needed (**0024 is the exception: it has one, see above and section 5.4**: a non-zero count makes 0024 refuse, nothing changed)
(`--preflight` still prints `NOT EVALUATED` data checks where tables are absent: that is **not a pass**; read the line "data checks ... could not be evaluated").

### 4.2 Environment facts to record in the change ticket

`SELECT version();`, `max_connections`, the pooler in use, the size of `sessions`, `users`, `audit_log` (`SELECT pg_size_pretty(pg_total_relation_size('sessions'))`, etc.), open transactions older than 30 s
(`--preflight` prints the count by pid, role, state and age, never SQL text).

---

## 5. The ordered migration sequence, with verification and rollback after each stage

### 5.1 Take the backup, then verify the package

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
pg_dump -Fc -f clinical-$(date +%F-%H%M).dump -d '<database-connection-string>'   # administrative role; keep encrypted, treat as patient data
ls -l clinical-*.dump
# compare the package files with the signed checksums (section 0); the runner records the same value:
sha256sum clinical/migrations/00{14..23}_*.sql
```
Observed on scratch DB: `pg_dump -Fc` exit 0 (371,483 bytes on the scratch database). After migrating, `SELECT version, name, checksum FROM schema_migrations WHERE version >= 12 ORDER BY 1` returned the
checksums listed in section 0, equal to `sha256sum` of the files.

### 5.2 Route 1 (one window, all of 0014 to 0024 approved) and Route 2 (staged approvals)

**Route 1.** Only if the approval record covers 0014 to 0023 (or 0024) together (0022 and 0023 are the cutover and must be applied with the new application release, section 6).

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
python -m clinical.migrate --preflight
python -m clinical.migrate --migrate        # one transaction per migration, in order; prints "applied: ..."
python -m clinical.migrate --verify         # exit 0 and "verdict : OK", or STOP
python -m clinical.migrate --status
```

**Route 2 (staged approvals), preferred since VF-08: `--up-to`.** One stage at a time, a backup before each, each followed by its own checks and sign-off. `N` is the stage being taken (14 to 24).

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
N=14
pg_dump -Fc "$CLINICAL_BOOTSTRAP_DSN" > backup_before_$N.dump
python -m clinical.migrate --preflight
python -m clinical.migrate --migrate --up-to $N       # exit 0 and "stage: reached version N" = the stage holds (history, checksums and post-conditions of 1..N)
python -m clinical.migrate --migrate --up-to $N       # no-op: "applied: (nothing pending)"
```
`--verify` (and a plain `--migrate`) exit 3 while later stages are pending: expected until the last stage. `--only N` refuses to run while a lower version is unrecorded. Observed on scratch PostgreSQL 16.15:
stages 14 to 23 one at a time (checksums equal the package table, re-runs no-ops), rollback of each stage in reverse with the schema identical to the recorded one, replay, a lock held by another session
(refused after the wait, nothing applied), two simultaneous runners (one applies), a deliberately broken copy of 0016 (clean refusal, no half-applied state, `PARTIAL RUN` message): `docs/review/B4_STAGED_MIGRATION_PACKAGE.md`.

**Route 2 (older alternative, needs no new runner): a package copy that holds only the approved migration files** (tested on scratch for cut points 13, 16, 17, 20, 21, 22 and 23). `CUT` is the highest authorised number.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
CUT=17                                  # for example: authorise up to and including 0017
STAGE=/tmp/geper-stage-$CUT && rm -rf "$STAGE" && mkdir -p "$STAGE/clinical/migrations"
cp clinical/*.py "$STAGE/clinical/"
for f in clinical/migrations/*.sql; do n=$(basename "$f" | cut -c1-4); [ $((10#$n)) -le $CUT ] && cp "$f" "$STAGE/clinical/migrations/"; done
ls "$STAGE/clinical/migrations" | tail -3            # the last file must be the authorised one
( cd "$STAGE" && PYTHONPATH="$STAGE" python -m clinical.migrate --preflight && \
                 PYTHONPATH="$STAGE" python -m clinical.migrate --migrate && \
                 PYTHONPATH="$STAGE" python -m clinical.migrate --verify )
```
Observed on scratch DB: stage 13: `applied: 1..13`; stage 16: `applied: 14, 15, 16`; stage 17: `applied: 17`; stage 20: `applied: 18, 19, 20`; stage 21: `applied: 21`; stage 23: `applied: 22, 23`; each followed by
`--verify` exit 0, `verdict : OK` at that stage's version. (With the **full** package, `--verify` at an intermediate stage reports `schema_migrations_pending` and exit 3: that is expected and is why the stage
package is used.)

### 5.3 Per-stage verification queries (read-only) and rollback

Run the queries of a stage **after** that stage applied. All were run on the scratch database; the printed values are the expected ones.

#### Stage A: 0014, 0015, 0016 (additive tables; an older application ignores them)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT version, name FROM schema_migrations ORDER BY version;          -- ends 14, 15, 16
SELECT to_regclass('claim_resolutions') AS claim_resolutions, to_regclass('report_returns') AS report_returns,
       to_regclass('retraction_notification_events') AS retraction_notification_events,
       to_regclass('report_presented_artifacts') AS report_presented_artifacts;   -- four names, none NULL
```
Observed: `schema_migrations` listed versions 1 to 16 (after stage 16); the four relation names returned, none NULL.

#### Stage B: 0017 (**can break an older running application**; stop the application first)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT has_table_privilege('clinical_retention','reports','UPDATE')                         AS retention_table_update_expect_f,
       has_column_privilege('clinical_retention','reports','tombstoned_at','UPDATE')        AS retention_tombstone_col_expect_t,
       has_table_privilege('clinical_app','exception_events','UPDATE')                      AS app_exception_events_update_expect_f,
       has_column_privilege('clinical_app','consents','withdrawn_at','UPDATE')              AS app_withdrawn_at_expect_t;
```
Observed: `f | t | f | t`. After 0017, any hand-written script or older build that updates other columns of `consents`, `orders` or `exception_events`, or `vcfs`/`interpretations`/`reports` beyond the two tombstone columns,
**fails with `permission denied` by design**; a trigger refuses rewriting `retention_days`, removing a tombstone, changing a consent's identity columns, undoing a withdrawal, moving an order backwards.
Do not widen a grant to make a script pass.

#### Stage C: 0018, 0019, 0020 (additive; 0019 stores hashes and object references only)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT to_regclass('retraction_review_events') AS r0018, to_regclass('report_final_artifacts') AS r0019, to_regclass('report_legal_hold_events') AS r0020;
SELECT column_name FROM information_schema.columns WHERE table_name='report_final_artifacts' AND data_type='bytea';       -- expect ZERO rows (no bytes in PostgreSQL)
SELECT count(*) AS legal_privacy_role_in_check FROM pg_constraint
 WHERE conrelid='role_assignments'::regclass AND contype='c' AND pg_get_constraintdef(oid) LIKE '%Legal and Privacy%';       -- expect 1
SELECT has_table_privilege('clinical_app','report_legal_hold_events','INSERT') AS ins_expect_t,
       has_table_privilege('clinical_app','report_legal_hold_events','UPDATE') AS upd_expect_f,
       has_table_privilege('clinical_app','report_legal_hold_events','DELETE') AS del_expect_f,
       has_table_privilege('clinical_app','report_final_artifacts','UPDATE')   AS fa_upd_expect_f;
```
Observed: three relation names; zero `bytea` columns; `1`; `t | f | f | f`.
**Before any report can be finalised or released** (fail closed until then): the object store with versioning **and** Object Lock enabled, the six `CLINICAL_ARTIFACT_*` settings, a service identity without delete or bypass rights
(`MIGRATION_0014_0017_DBA_RUNBOOK.md` section 7b; tracker DB-15). The two `Legal and Privacy` role holders are designated by the hospital and granted by an Administrator.

#### Stage D: 0021 (column-scoped UPDATE; row-level security on four tables; superseded by 0022/0023)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class
 WHERE relname IN ('users','samples','exceptions','audit_log') AND relnamespace='public'::regnamespace ORDER BY 1;     -- all relrowsecurity = t
```
Observed: four rows, `relrowsecurity = t`, `relforcerowsecurity = f` (enabled, not forced: the owner and migration role are unaffected).

#### Stage E: 0022 and 0023 (the cutover; see section 6 for the order)

The full post-cutover verification (role census, RLS census, definer functions, EXECUTE matrix, legacy privileges) is **section 7**; run all of it after 0023.

### 5.4 Stage F: 0024 (onboarding; operator plane, organisation profile, staff invitations): NEW, NOT INDEPENDENTLY ASSESSED

Detail and recorded results: `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md`; runbook entry: `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` section 7f; package digests: `docs/review/B4_STAGED_MIGRATION_PACKAGE.md`.
Take it only after 0023 holds and `--verify` at 23 is `OK`, and **only if the approval record authorises 24**.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
python -m clinical.migration_preflight --details 24          # MUST report 0 groups: case-only duplicate e-mails inside one organisation. Non-zero = STOP; the data owner decides which account stands
pg_dump -Fc "$CLINICAL_BOOTSTRAP_DSN" > backup_before_24.dump   # BACKUP BEFORE; restore rehearsed first (section 7.7)
python -m clinical.migrate --preflight                       # exit 5 = a blocker, nothing changed
python -m clinical.migrate --migrate --up-to 24              # exit 0 and "stage: reached version 24"
psql "$CLINICAL_BOOTSTRAP_DSN" -Atc "select checksum from schema_migrations where version=24"   # = 9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242
python -m clinical.migrate --verify                          # exit 0, verdict OK, history 1..24
```
Expected after 0024 (read-only; SQL in notes document section 5, step 5): highest version 24; **69** `SECURITY DEFINER` functions (31 after 0023); **41** organisation-scoped tables, each with RLS and a `tenant_bound` policy;
`has_table_privilege('clinical_platform','patients','SELECT')` `f`; `has_table_privilege('clinical_web','organisations','INSERT')` `f`; as `clinical_platform` with no bound operator `SELECT count(*) FROM organisations` is 0.
The operator tables (`platform_operators`, `platform_operator_backup_codes`) stay readable by `clinical_platform` without a binding: a **documented residual** (notes section 9), not an error.

**What changes for a running application.** `clinical_web` and `clinical_worker` lose table-wide SELECT, INSERT and UPDATE on `organisations` (column-level SELECT remains; `clinical_web` keeps `UPDATE (disabled)`): a statement such
as `SELECT * FROM organisations` as either now fails `42501`. **A pre-0024 application image was not run against a 0024 database**; deploy the matching release (section 6).

**Rollback of 0024 is DESTRUCTIVE.** It DROPS `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and `clinical_private.operator_binding`: every operator account, operator session, backup code
and invitation (accepted, pending, revoked) is permanently discarded; audit rows stay but the operator ids they carry then name nothing; the profile columns of `organisations` (including `org_code` and status provenance) are dropped. Export first,
take the backup first. **Run 0024's rollback before 0023's** (the loop below starts at 24). The role `clinical_platform` stays (every privilege revoked). Clinical data is untouched. After a rollback `--migrate` applies 0024 again; the structure
returns, the discarded data does not.

#### Rollback of a stage (hospital DBA with GEPER Engineering on call)

Use **only** when no later migration is applied and no data you must keep was written; otherwise **restore the backup**. First export what the rollback would destroy: **0024 drops five tables with all operator and invitation data (section 5.4)**; 0014-0016 and 0018-0020 each drop tables
(`\copy (SELECT * FROM <table>) TO '<table>.csv' CSV HEADER`; `pg_dump -t report_final_artifacts -t report_legal_hold_events` for 0019/0020, which hold the object keys and legal-hold history needed to find the stored
artefacts; **objects in the object store are never deleted by a rollback**). Stop the application first. Then, **in reverse order, one stage at a time, each rollback script followed by deleting its history row**.
`DELETE FROM schema_migrations` is **required after every rollback script, including 0022 and 0021**: the runbook's section-4 listing omits those two `DELETE` lines (tracker E-02); the scripts do not delete
the history row themselves (only 0014's header says so).

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
for V in 24 23 22 21 20 19 18 17 16 15 14; do                   # stop at the version you are returning to (24 FIRST if it was applied; skip the 24 iteration if it was not)
  F=$(ls clinical/migrations_rollback/00${V}_*.rollback.sql)
  psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f "$F" || { echo "ROLLBACK $V FAILED: STOP"; break; }
  psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -c "DELETE FROM schema_migrations WHERE version = $V"
  # verify against the package for the version you returned to (section 5.2 Route 2 builds it with CUT=$((V-1)))
done
```
Observed on scratch DB (a restored copy at version 23): the loop rolled back 23, 22, 21, 20, 19, 18, 17, 16, 15 and 14, each `psql` exit 0, each `DELETE 1`; after each step `--verify` run from the package for the version below
returned `verdict : OK` at that version (22, 21, 20, 19, 18, 17, 16, 15, 14, 13). **The rollback of 0023 re-opens the legacy roles' tenant bypass (it restores `clinical_app` and `clinical_retention` exactly from
`clinical_private.legacy_app_grants`): use it only to put the pre-cutover application back.** Run it before 0022's rollback (which drops that schema). The five roles are cluster objects and are **not** dropped
by a rollback. After any rollback, **redeploy the previous application build** (the new code needs the new tables).

---

## 6. The cutover order (database first, then application)

The cutover is **0022 + 0023 together with the application release that connects as `clinical_web`, `clinical_auth` and `clinical_worker`**. After 0023 the legacy single-DSN application cannot serve requests.

1. **Announce** to users: all sessions end at the cutover (see step 6). Nothing is lost; everyone logs in again, and **every staff member must have a second factor enrolled** (mandatory, no grace period).
2. **Stop** the API and both workers (`submission_worker`, `exception_retry_worker`). Confirm no application connection remains:
   > DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

   ```sql
   SELECT usename, count(*) FROM pg_stat_activity WHERE datname = current_database() AND usename LIKE 'clinical\_%' GROUP BY 1;     -- expect zero rows
   ```
3. **Backup** (section 5.1) and note its name in the ticket.
4. **Roles and passwords** (section 3.4) if not already done. Verify the five logins can connect from the application hosts (`psql 'postgresql://clinical_web@<host>/<db>' -c 'select 1'`, and the same for `clinical_auth`, `clinical_worker`) and
   that the secrets are mounted/readable by the service user.
5. **Apply the database stages** (section 5.2): 0022, then 0023 (`applied: 22, 23`), then `--verify` (exit 0, `verdict : OK`).
6. **Existing sessions end.** Sessions created before the cutover carry no token hash and cannot bind. Read-only check (expected zero rows on a database with no live pre-cutover sessions; any rows are inert and must not be deleted):

   > DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

   ```sql
   SELECT count(*) AS inert_legacy_sessions FROM sessions WHERE token_hash IS NULL AND terminated_at IS NULL;
   ```
   (Observed on the fresh scratch DB: `0`. A hospital database that had live sessions will show a positive number; the runbook says they cannot bind. The `UPDATE ... SET terminated_at` suggested in
   `docs/CLINICAL_DEPLOYMENT.md` was not run here.)
7. **Start the application release** with the three DSNs (`CLINICAL_WEB_DSN`, `CLINICAL_AUTH_DSN` for the API; `CLINICAL_WORKER_DSN` for the workers) and the TOTP key. Do **not** set `CLINICAL_DSN` for these processes (not a fallback).
   Start the API from the signed image (Compose users: the staged sequence of `docs/CLINICAL_DEPLOYMENT.md` "Upgrading a running stack", not `up -d`; **not run here**). The command the image runs is
   `python -m uvicorn clinical.app:app --host 0.0.0.0 --port 8000 --workers 1 --no-server-header --log-config clinical/log_config.json`; on the scratch host the API was started with the same module on
   127.0.0.1:18475.
8. **`/readyz` and `/healthz`** (section 7.2).
9. **Provision the first Administrator** (new organisation) as the INSERT-only `clinical_app`, and enrol:

   > DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

   ```bash
   export CLINICAL_DSN='postgresql://clinical_app@<host>:5432/<database>'        # password via ~/.pgpass or PGPASSWORD
   read -rs CLINICAL_FIRST_ADMIN_PASSWORD; export CLINICAL_FIRST_ADMIN_PASSWORD   # store it in the password manager, then delete its secret file
   python -m clinical.provision --org-name "<Hospital name>" --admin-email <admin@hospital.example> \
       --operating-context "<ticket id, your name, why>" --yes
   ```
   Output (observed on scratch DB; values redacted here, **the real run prints the real `org_id` and a real one-time code**):
   ```text
   org_id=<uuid>
   enrolment_code=<one-time code>  (shown once; valid 24 hours; hand it to the administrator out of band)
   ```
   `--operating-context` is the only real record of who ran it (the process user inside a container is generic): put your name and the reason in it. Each run creates a new organisation; it cannot add an
   Administrator to an existing one. Before enrolment a login is refused (observed: `POST /auth/login` -> `403 {"detail":"second_factor_enrolment_required"}`, no cookie). The Administrator then:

   > DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

   ```bash
   curl -sS -X POST https://<service>/auth/enrol-second-factor/begin -H 'Content-Type: application/json' \
     -d '{"email":"<admin@hospital.example>","org_id":"<org_id>","password":"<first admin password>","enrolment_code":"<one-time code>"}'
   # -> {"secret": ..., "provisioning_uri": ..., "backup_codes": [8 codes], "ticket": ...}   shown ONCE: scan the secret into an authenticator, store the backup codes safely
   curl -sS -i -X POST https://<service>/auth/enrol-second-factor/complete -H 'Content-Type: application/json' \
     -d '{"email":"<admin@hospital.example>","org_id":"<org_id>","password":"<first admin password>","enrolment_code":"<one-time code>","ticket":"<ticket>","totp_code":"<first code from the authenticator>"}'
   # -> 204 and Set-Cookie: clinical_session=<43-character token>; HttpOnly; Secure; SameSite=strict
   ```
   Observed on scratch DB (HTTP via httpx and, for `begin`, via curl): `begin` -> 200 with exactly the keys `backup_codes` (8), `provisioning_uri`, `secret`, `ticket`; `complete` -> 204 with cookie flags
   `HttpOnly`, `Secure`, `SameSite=strict`; `GET /auth/me` with that cookie -> 200 with keys `org_id`, `user_id`. The audit trail then held `organisation_provisioned`, `second_factor_enrolment_begun`,
   `second_factor_enrolled`, `session_minted`. **At least two Administrators must be created** so that a lost second factor can be recovered by a different Administrator; with one, recovery is a
   break-glass act by you under the hospital's own procedure (not implemented).
10. **Remove the first-admin password file** and, if used, the one-time code from any message.
11. **Run section 7 in full**, then release the window.

---

## 7. Post-deployment checks (all read-only; expected values from the repository's own documents; all executed on the scratch DB)

Connect as the **administrative** role for the SQL below (`psql "$CLINICAL_BOOTSTRAP_DSN"`).

### 7.1 Migration state

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
python -m clinical.migrate --verify ; echo "exit=$?"
python -m clinical.migrate --status
```
Expected: `applied : 1..23`, `pending : (none)`, `version : 23`, `verdict : OK`, exit 0. Observed on scratch DB: exactly that. **If 0024 is authorised and applied: `applied : 1..24`, `version : 24`.**

### 7.2 `/readyz`, `/healthz`, and the failure behaviour

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
curl -sS -i https://<service>/readyz | sed -n '1p;$p'      # expect 200 and {"status":"ready","database":"ok","schema":"ok"}
curl -sS -i https://<service>/healthz | sed -n '1p'        # liveness only (no database); 200
```
Observed on scratch DB: `HTTP/1.1 200 OK` / `{"status":"ready","database":"ok","schema":"ok"}`. With `CLINICAL_AUTH_DSN` unset: `HTTP/1.1 503` / `{"status":"not_ready","reason":"dsn_not_configured","detail":"CLINICAL_AUTH_DSN is not set."}`;
with `CLINICAL_WEB_DSN` unset the same naming `CLINICAL_WEB_DSN`. `/readyz` answers 503 with `schema_drift` if the migration history does not match the database (restore case, section 7.7). `/readyz` is cached
`CLINICAL_READYZ_CACHE_SECONDS` (default 5) and names the failure to any caller who can reach it: set `CLINICAL_READYZ_MINIMAL=1` or keep it off the public listener at the proxy.

### 7.3 Role privileges

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT rolname, rolcanlogin AS can_login, rolsuper AS superuser, rolcreaterole AS createrole, rolcreatedb AS createdb,
       rolbypassrls AS bypassrls, rolreplication AS replication
  FROM pg_roles WHERE rolname IN ('clinical_app','clinical_retention','clinical_web','clinical_worker','clinical_auth') ORDER BY 1;
SELECT pg_get_userbyid(relowner) AS owner, count(*) AS objects FROM pg_class
 WHERE pg_get_userbyid(relowner) IN ('clinical_app','clinical_retention','clinical_web','clinical_worker','clinical_auth') GROUP BY 1;          -- expect ZERO rows
SELECT r.rolname AS role, m.rolname AS member_of FROM pg_auth_members am JOIN pg_roles r ON r.oid = am.member JOIN pg_roles m ON m.oid = am.roleid
 WHERE r.rolname LIKE 'clinical\_%' OR m.rolname LIKE 'clinical\_%';                                                                              -- expect ZERO rows
SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) AS privileges FROM information_schema.role_table_grants
 WHERE grantee='clinical_app' AND table_schema='public' GROUP BY 1 ORDER BY 1;
SELECT has_table_privilege('clinical_app','samples','SELECT')            AS app_select_samples_expect_f,
       has_table_privilege('clinical_app','sessions','SELECT')           AS app_select_sessions_expect_f,
       has_table_privilege('clinical_web','sessions','SELECT')           AS web_select_sessions_expect_f,
       has_table_privilege('clinical_worker','sessions','SELECT')        AS worker_select_sessions_expect_f,
       has_table_privilege('clinical_auth','sessions','SELECT')          AS auth_select_sessions_expect_f,
       has_column_privilege('clinical_web','users','password_hash','SELECT')  AS web_reads_password_hash_expect_f,
       has_column_privilege('clinical_auth','users','password_hash','SELECT') AS auth_reads_password_hash_expect_t,
       has_schema_privilege('clinical_web','clinical_private','USAGE')   AS web_private_schema_expect_f;
```
Observed on scratch DB: five rows, all `can_login = t`, `superuser`, `createrole`, `createdb`, `bypassrls`, `replication` all `f`; zero objects owned; zero memberships; `clinical_app` privileges
`audit_log INSERT; organisations INSERT; role_assignments INSERT; users INSERT; schema_migrations SELECT`; and the final row `f | f | f | f | f | f | t | f`.

### 7.4 Row-level-security census (40 organisation-scoped tables at 0023; **41 after 0024**, the extra one is `staff_invitations`)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT count(*) AS org_scoped_tables,
       count(*) FILTER (WHERE c.relrowsecurity) AS rls_enabled,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname='public' AND p.tablename=c.relname AND p.policyname='tenant_bound')) AS with_tenant_bound,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname='public' AND p.tablename=c.relname AND p.policyname='tenant_bound_retention')) AS with_tenant_bound_retention
  FROM pg_class c WHERE c.relkind='r' AND c.relnamespace='public'::regnamespace
   AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attname='org_id' AND NOT a.attisdropped);
SELECT c.relname FROM pg_class c WHERE c.relkind='r' AND c.relnamespace='public'::regnamespace            -- MUST return ZERO rows
   AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attname='org_id' AND NOT a.attisdropped)
   AND (NOT c.relrowsecurity OR NOT EXISTS (SELECT 1 FROM pg_policies p WHERE p.schemaname='public' AND p.tablename=c.relname AND p.policyname='tenant_bound')) ORDER BY 1;
SELECT count(*) AS legacy_policies_expect_0 FROM pg_policies
 WHERE policyname IN ('legacy_app','legacy_retention','org_isolation','org_isolation_read','org_isolation_insert','retention_read','retention_insert');
SELECT DISTINCT qual FROM pg_policies WHERE policyname='tenant_bound';       -- expect only: (org_id = ( SELECT bound_tenant() AS bound_tenant))
```
Expected: `40 | 40 | 40 | 40`; zero rows; `0`; one policy text referencing only `bound_tenant()`. Observed on scratch DB: exactly those. **If a table was added by a later migration, the count changes: compare with the migration set of your release, do not edit the policies.**

### 7.5 SECURITY DEFINER functions and the EXECUTE matrix

(The count in the first query is **69 after 0024**; the `expect_28` alias is a historical label. The matrix below covers five roles; after 0024 add `clinical_platform`, which may execute exactly its 22 `platform_*` functions and nothing else, and
`clinical_auth` has three further EXECUTEs (`auth_invitation_lookup`, `auth_invitation_activate`, `auth_password_reset_complete`).)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT count(*) AS definer_functions_expect_28 FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosecdef;
SELECT p.proname, pg_get_userbyid(p.proowner) AS owner,
       COALESCE((SELECT string_agg(s,',') FROM unnest(p.proconfig) s WHERE s LIKE 'search_path=%'),'<<NONE>>') AS search_path,
       (p.proacl IS NULL OR EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee=0 AND a.privilege_type='EXECUTE')) AS public_can_execute
  FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.prosecdef ORDER BY 1;                  -- every search_path pinned; public_can_execute = f
SELECT p.proname,
       has_function_privilege('clinical_web',       p.oid, 'EXECUTE') AS web,
       has_function_privilege('clinical_worker',    p.oid, 'EXECUTE') AS worker,
       has_function_privilege('clinical_auth',      p.oid, 'EXECUTE') AS auth,
       has_function_privilege('clinical_retention', p.oid, 'EXECUTE') AS retention,
       has_function_privilege('clinical_app',       p.oid, 'EXECUTE') AS app
  FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.prosecdef ORDER BY 1;
SELECT r.role, f.fn AS must_not_execute                                                                       -- MUST return ZERO rows (checklist items 15, 16, 30, J, 36)
  FROM (VALUES ('clinical_web'),('clinical_worker'),('clinical_app'),('clinical_retention')) AS r(role)
  JOIN (VALUES ('mint_session'),('mint_patient_session'),('_tenant_bind'),('purge_tenant_binding')) AS f(fn) ON true
  JOIN pg_proc p ON p.proname = f.fn AND p.pronamespace='public'::regnamespace WHERE has_function_privilege(r.role, p.oid, 'EXECUTE')
UNION ALL
SELECT r.role, 'bind_system_tenant' FROM (VALUES ('clinical_web'),('clinical_worker'),('clinical_app'),('clinical_auth'),('clinical_retention')) AS r(role)
  JOIN pg_proc p ON p.proname='bind_system_tenant' AND p.pronamespace='public'::regnamespace WHERE has_function_privilege(r.role, p.oid, 'EXECUTE')
UNION ALL
SELECT 'clinical_auth', p.proname FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.proname IN ('bind_tenant','bind_tenant_by_hash') AND has_function_privilege('clinical_auth', p.oid, 'EXECUTE')
UNION ALL
SELECT 'clinical_web', p.proname FROM pg_proc p WHERE p.pronamespace='public'::regnamespace AND p.proname IN ('worker_job_bind','bind_retention_tenant') AND has_function_privilege('clinical_web', p.oid, 'EXECUTE');
```
Observed on scratch DB: `28`; every function owned by the migration role (`postgres` on scratch; **on yours it is whatever role applied the migrations: it should be the migration role, not a superuser used for anything else**),
every `search_path=pg_catalog, public, pg_temp`, `public_can_execute = f` for all 28; the prohibitions query returned **zero rows**. The observed matrix (`t` = may execute; this is the baseline to compare with, and any difference is a STOP):

```text
 proname                                 | web | worker | auth | retention | app
 _tenant_admin, _tenant_bind, bind_system_tenant, call_sets_require_redaction_audit, purge_tenant_binding | f | f | f | f | f
 auth_patient_sessions_end_login, auth_sessions_end_user, mint_patient_session, mint_session        | f | f | t | f | f
 bind_tenant, bind_tenant_by_hash, bound_principal, session_end, session_end_by_hash,
 session_patient_by_hash, session_touch, session_touch_by_hash, tenant_patient_sessions_terminate_login,
 tenant_session_terminate, tenant_sessions_terminate_all, tenant_sessions_terminate_user, tenant_totp_enrol  | t | t | f | f | f
 bound_tenant                                                                                         | t | t | f | t | f
 bind_retention_tenant, retention_policy_schedule                                                     | f | f | f | t | f
 worker_active_organisations, worker_job_bind, worker_job_end                                         | f | t | f | f | f
```
(Rows of the real output are one per function; they are grouped here by identical privilege pattern.)

### 7.6 `purge_tenant_binding` schedule and the tenant-binding bookkeeping

Owner: **the database administrator**. No application role can run it. The binder removes its own backend's finished rows in-band; the purge removes rows of dead backends (or older than a day). A missed run is housekeeping debt, not a security hole.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
python -m clinical.maintenance status                 # exit 1 when more than 5000 rows or the oldest row is over 48 hours old (--max-rows, --max-age-hours change the limits)
python -m clinical.maintenance purge-bindings         # run DAILY by your scheduler
```
Observed on scratch DB: `binding rows: 0; oldest: none; worker jobs: 0` / `purged 0; 0 binding row(s) remain; 0 worker job(s) recorded`. Schedule it from your platform scheduler (cron, a Kubernetes CronJob, pg_cron
calling `SELECT purge_tenant_binding();`), with `CLINICAL_BOOTSTRAP_DSN` in its environment. **The scheduler entry itself was not created or run here**; a crontab line is the shape, nothing more:
`17 3 * * *  cd <release> && CLINICAL_BOOTSTRAP_DSN=... python -m clinical.maintenance purge-bindings >> /var/log/geper-maintenance.log 2>&1`. Alert when `status` exits non-zero.

### 7.7 Backup and restore test (do this before go-live; repeat on a schedule)

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
pg_dump -Fc -f clinical.dump -d '<database-connection-string>'
psql "<admin-connection-to-postgres-db>" -c 'CREATE DATABASE clinical_restore_test'
pg_restore --exit-on-error -d '<connection-string-for-clinical_restore_test>' clinical.dump
CLINICAL_BOOTSTRAP_DSN='<connection-string-for-clinical_restore_test>' python -m clinical.migrate --verify ; echo "exit=$?"
# a plain dump does NOT carry the database-level TEMPORARY revoke of migration 0010; re-apply it, then verify again:
psql '<connection-string-for-clinical_restore_test>' -v ON_ERROR_STOP=1 <<'SQL'
SELECT format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC, clinical_app, clinical_retention', current_database()) \gexec
SQL
CLINICAL_BOOTSTRAP_DSN='<connection-string-for-clinical_restore_test>' python -m clinical.migrate --verify ; echo "exit=$?"
```
Observed on scratch DB (version 23): the first `--verify` on the restored copy returned **exit 3, `verdict : schema_drift`, "migration 10 (call_sets) is recorded as applied, but the database does not satisfy it"** (the TEMPORARY grants came
back); after the `REVOKE`, `--verify` returned exit 0 and `verdict : OK`; an API pointed at the restored database answered `/readyz` `ready`. Roles are cluster objects: **recreate them on a new cluster with bootstrap first**
(same passwords) **and, for a dump taken after 0024, create the sixth role by hand before `pg_restore --exit-on-error`: `CREATE ROLE clinical_platform NOLOGIN;`** (`clinical.bootstrap` creates five roles, not this one; without it the restore stops at the first grant to it and `--verify` reports `schema_drift`; with it the documented restore worked end to end on a scratch cluster in the final campaign, `DISASTER_RECOVERY_RUNBOOK.md` procedure step 2), and restore the secrets directory separately (the dump contains neither roles, secrets nor the TOTP key). Also restore any `GRANT TEMPORARY` you gave deliberately to a separate role after migration 0010.
Drop the test database when finished (`DROP DATABASE` of an **empty, just-created test database only**; it is irreversible).

### 7.8 Session-minted audit monitoring (the detection for a compromised authenticator)

The database writes one `session_minted` audit row per minted session; the caller cannot skip it. A fresh single-use 60-second verification mark, per-user caps (50 staff, 20 patient) and a **global 600 per minute**
limit apply.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT date_trunc('minute', "timestamp") AS minute, count(*) AS minted
  FROM audit_log WHERE action = 'session_minted' AND "timestamp" > now() - interval '24 hours' GROUP BY 1 ORDER BY 2 DESC LIMIT 5;
SELECT date_trunc('hour', "timestamp") AS hour, count(*) AS failed_logins
  FROM audit_log WHERE action = 'login_failed' AND "timestamp" > now() - interval '24 hours' GROUP BY 1 ORDER BY 1;
```
Observed on scratch DB: one `session_minted` row for the one enrolment login (`minted = 1`); `login_failed = 1` (the refused pre-enrolment login). Set alerts as in section 8.

### 7.9 A login, end to end, and the cookie

After the first Administrator's enrolment (section 6 step 9) log in with the authenticator and check: `Set-Cookie` is `HttpOnly; Secure; SameSite=Strict` and its value is 43 characters; the `sessions` row holds a 32-byte
`token_hash` and `sessions.session_id` is **not** what the browser holds; the token text does not appear in `audit_log`, application logs or the PostgreSQL log.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```sql
SELECT length(token_hash) AS token_hash_bytes, terminated_at IS NULL AS live FROM sessions;                      -- 32 | t
SELECT count(*) AS sessions_without_hash_expect_0 FROM sessions WHERE token_hash IS NULL AND terminated_at IS NULL;   -- 0 on a database with no pre-cutover sessions
SELECT count(*) AS binding_rows FROM clinical_private.tenant_binding;                                           -- about one row per live connection
```
Observed on scratch DB: `32 | t`; `0`; `1`.

### 7.10 Reverse proxy, headers, trusted addresses (hospital IT)

Requirements (from `docs/DEPLOYMENT_SECURITY_HEADERS.md` and `docs/CLINICAL_DEPLOYMENT.md` "HTTPS and reverse proxy"): TLS termination; HTTP redirect; on **every response including errors**:
`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`, `X-Frame-Options: DENY`; restrict the accepted `Host`; **overwrite**
`X-Forwarded-For` and `X-Forwarded-Proto`; the proxy is the only thing that can reach the API (port 8000 is not published); the proxy's own access log is redacted the same way as the service's.

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
curl -sI https://<service>/healthz | grep -iE 'cache-control|x-content-type-options|strict-transport-security|x-frame-options'
curl -sI https://<service>/does-not-exist | grep -iE 'cache-control|x-content-type-options|strict-transport-security|x-frame-options'
```
(Not run: no proxy exists on the scratch host. The repository's document uses `/health` in its example; the liveness route is `/healthz`; any path answers for the header check.) **Known configuration gap, reported
by this author and not fixed:** the application reads `CLINICAL_TRUSTED_PROXIES` for its login throttle and audit address (`clinical/auth_endpoints.py:278`; `DEPLOYMENT_SECURITY_HEADERS.md` tells you to set it), but
`docker-compose.clinical.yml` passes only `CLINICAL_FORWARDED_ALLOW_IPS` (uvicorn's `FORWARDED_ALLOW_IPS`) to the API container. With the shipped Compose file use `CLINICAL_FORWARDED_ALLOW_IPS` set to the proxy's explicit
address or subnet (**never `*`**); setting `CLINICAL_TRUSTED_PROXIES` requires adding it to the service's `environment:` yourself. Verify the effect: a login attempt behind the proxy must record the **client's** address, not the proxy's, in
`audit_log.ip_address` and `sessions.ip_address`, and twelve failed logins from one client must give 429 on the 11th while a second client is unaffected.

### 7.11 Final-artefact store, legal holds and the two OFF flags

> DBA-ONLY: run only after the section-2 approvals; engineering has run none of this against a hospital system.

```bash
# with the six CLINICAL_ARTIFACT_* variables set by the hospital's decisions; do NOT set them to make a check pass
python - <<'PY'
from clinical import artifact_store as a
print(a.settings_from_environment())      # None = not configured (releases fail closed); an exception names what is missing
PY
```
Observed on scratch DB (emulated environments): unset -> `None`; store only -> `ArtifactStoreNotConfigured ... needs explicit settings with no default: CLINICAL_ARTIFACT_S3_BUCKET, CLINICAL_ARTIFACT_LOCK_MODE, CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS`.
With a real store configured: run `scripts/run_artifact_store_contract.py` against a **disposable** bucket (not run to date), then `GET /review/final-artifacts/reconciliation` as an Administrator or Auditor: nothing missing, corrupt or short.
Confirm both default-OFF flags are unset in every environment: `env | grep -E 'CLINICAL_REPORT_PLATFORM_SAMPLE_ID|GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH'` (expect no output).

---

## 8. Monitoring and alerts

All SQL below was executed on the scratch DB (administrative role). Thresholds are **starting points proposed by Engineering**, not approved values: the operations owner sets them.

| Signal | How | Alert when | Notes |
|---|---|---|---|
| Schema drift or pending migration | `python -m clinical.migrate --verify` (cron), `/readyz` | exit non-zero (3 = not at the expected version; 2 = refused) | `/readyz` re-checks on every call (5 s cache) |
| Service readiness | `GET /readyz` | non-200 for more than 2 probes | the body names `dsn_not_configured`, `schema_drift`, `worker_not_beating`, `queue_stalled`, `disk_low:<volume>` (`geper/api/service_health.py:409-425`) |
| Tenant-binding bookkeeping | `python -m clinical.maintenance status` | exit 1 (more than 5000 rows or a row older than 48 h) | `purge-bindings` daily (section 7.6) |
| Session minting rate | section 7.8 query M1 | any minute above 300 (half the 600/minute cap) or any row at the cap | a compromised authenticator can mint one session per call, audited, at most 600 a minute |
| Failed logins | section 7.8 query M2 | sudden multiples of the daily baseline | five wrong passwords lock the account for 30 minutes; 10 login attempts per source per 60 s then 429 (per process, resets on restart) |
| Live sessions, bindings, worker jobs | `SELECT count(*) FROM sessions WHERE terminated_at IS NULL;` `SELECT count(*) FROM clinical_private.tenant_binding;` `SELECT count(*) FROM clinical_private.worker_jobs;` | binding rows growing without bound | observed `1 / 0 / 1 / 0` on scratch |
| Long transactions | `SELECT pid, usename, state, now()-xact_start AS open_for FROM pg_stat_activity WHERE datname = current_database() AND xact_start IS NOT NULL AND now()-xact_start > interval '30 seconds' AND pid <> pg_backend_pid();` | any row for a login role | they stall migrations and hold tenant bindings |
| Workers | `python -m api.service_health queue-status` (numbers as JSON), `python -m api.service_health heartbeat submission_worker` (and `retry_worker`, `api`) | heartbeat exit 1; oldest queued age above `GEPER_QUEUE_MAX_AGE_SECONDS` (default 4 h) | run from the `geper` directory of the processing image; `--help` verified, not run against a queue |
| Worker bind audit | `SELECT count(*) FROM audit_log WHERE action = 'worker_job_started' AND "timestamp" > now() - interval '24 hours';` | an organisation with no submissions showing job starts | first bind of a job is audited |
| Staff who cannot log in | `SELECT count(*) FROM users WHERE totp_secret IS NULL AND NOT disabled AND NOT is_system_account;` | unexpected growth (a new account has no factor until the person enrols) | expected 1 on scratch (the second scratch Administrator, not yet enrolled) |
| Audit log size | `SELECT pg_size_pretty(pg_total_relation_size('audit_log')), count(*) FROM audit_log;` | growth rate against disk | the table is append-only for the application; no pruning exists |
| Database logging | `SHOW log_statement;` | value `all` or any parameter logging enabled | do not enable `log_statement = 'all'` with unlimited parameter logging on this database |
| Backups | your scheduler; section 7.7 restore test | last good backup older than your RPO; a failed restore test | none of this is automated by the repository |
| Object store | `GET /review/final-artifacts/reconciliation`; store-side access logs | any missing, corrupt, hold-mismatch or short-retention object | release fails closed with 409 `final_artifact_not_ready` or 503 `final_artifact_store_unavailable` |
| Disk and memory | host monitoring; `docker stats` | the limits in `docker-compose.clinical.yml` are **unmeasured starting values** | `CLINICAL_DB_MEM_LIMIT`, `CLINICAL_API_MEM_LIMIT`; bundled DB `/dev/shm` is 256 MB (a `VACUUM` failed at 64 MB on a large synthetic table) |
| Proxy | proxy access log (redacted), TLS expiry, header probe (section 7.10) | missing header, certificate within 14 days of expiry | hospital IT |
| Key custody | calendar and the two custodians' attestations | the key file unreadable (container exit 66) or one custodian copy lost | an unreadable key stops every staff login |

---

## 9. STOP list (do not continue; get GEPER Engineering and the approver on the line)

1. **Any box in section 2 is blank**, or the approval record does not name the highest migration number you are about to apply.
2. The backup is missing, unverified, or its restore was not rehearsed (section 7.7).
3. The database is **below version 13**, or `--verify` is not clean before you start, or `--status` shows a history you do not recognise (`--adopt-existing` is a deliberate one-off, never routine).
4. `--preflight` exits **5**, prints `STOP (operator)`, or any data check is non-zero. Nothing in the repository repairs a row; the clinical-governance owner decides.
5. `--migrate` exits 2, 3 or 4: **read the message and the printed database state; do not repeat blindly.** Earlier migrations of the same run stay applied (observed 12 applied, 13 refused). Exit 2 with "refused ... changed nothing" is
   safe to repeat after the stated cause is fixed; a lock-contention refusal means a long transaction is in the way (`--preflight` names it).
6. `--verify` is not `OK` after a migration (exit 3, `schema_drift`, `schema_migration_checksum_mismatch`): a file differs from the signed package, or the restore revoke is missing.
7. **Any observed value in section 5.3, 5.4 or 7 differs from the expected one**, in particular: a bound role that is superuser, BYPASSRLS, CREATEROLE or CREATEDB; a role that owns an object or is a member of another application role; fewer
   than 40 organisation-scoped tables with RLS and a `tenant_bound` policy; any legacy policy remaining; any row from the prohibitions query; a definer function with no pinned `search_path` or executable by `PUBLIC`; `clinical_web` able to read `sessions` or a password hash.
8. `/readyz` is not 200 after the cutover, or it names a missing DSN, `schema_drift` or `worker_not_beating`.
9. Any pre-cutover session can still be used, or the token text appears in any log, audit row or response.
10. `log_statement = 'all'` (or any parameter logging) is on for the database.
11. The TOTP key file is missing, empty, or has fewer than two custodians; fewer than two Administrators exist for the organisation.
12. You are about to **roll back** with a later migration applied or with data you must keep written: restore the backup instead. Never run a rollback script on a database that no longer matches the stage it expects.
13. You are about to set `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` or `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` without the approvals in the tracker, or to set the object-store variables to values nobody decided, **to "make a report release"**. A refusal there is the system working.
14. Anything would **edit an applied migration file, edit `schema_migrations` outside the rollback steps, widen a grant, or disable row-level security** to make something pass.
15. Anyone proposes to run GEPER's tests, the migration rehearsal tooling or a `clinical.migrate` test command against this database.
16. You are using `docker compose up -d` to upgrade; or the object store's service credential carries delete-version or bypass-governance rights; or an application process holds the administrative DSN.
17. A hand-written operational script that updates `consents`, `orders`, `exception_events` or the retention tables beyond the allowed columns exists and nobody has reviewed it (it will fail by design after 0017).
18. The window overruns the maintenance allowance, or an open transaction older than your threshold blocks a migration for more than the runner's bounded retries.
19. **0024:** `migration_preflight --details 24` is non-zero, or the migration refuses with SQLSTATE 23505; or the highest migration number in the approval record is 23 and someone is about to apply 24; or `clinical_platform` has LOGIN in a deployment that does not use the operator plane; or you are about to run 0024's rollback without the export and backup of operator and invitation data (it is destructive).

---

## 10. What was NOT done or verified (so you do not assume it was)

* No command in this document was run on a hospital system, a managed PostgreSQL service, PostgreSQL 15 or 17, a pooler, Kubernetes, or a database with real volumes or roles.
* No Docker or Compose command in sections 3 to 7 was run by this author (the Compose forms are described from `docs/CLINICAL_DEPLOYMENT.md`).
* No reverse proxy, TLS, header probe, cron entry, real object store or authenticator device was used. TOTP codes on the scratch host were produced by a script, not by a person's device.
* Not verified: the `--roles-managed-externally` path and the `\password` variant of role creation (section 3.4); the `UPDATE sessions ... terminated_at` of the deployment guide; `python -m api.service_health` against a live queue.
* **0024 (section 5.4):** not run by the author of this document at all; its scratch evidence is the notes document's section 7 (PostgreSQL 15.20, 16.15, 17.12; Docker run of 2026-11-29 by another worker). No PgBouncer run, no managed PostgreSQL, no pre-0024 application image against a 0024 database, no production-size lock timing, no hospital DBA review, no independent assessment.
* The independent security assessment of this architecture has **not** taken place; the hospital DBA approval has **not** been given; these are tracker rows S-01 and DB-05.

## 11. Appendix: what the scratch run looked like (for your own comparison)

Cluster: PostgreSQL 16.15 (Ubuntu package), a fresh `initdb` on 127.0.0.1:54375, database `v5_dba`; roles created by section 3.4; stages applied with Route 2 at cut points 13, 16, 17, 20, 21, 23;
API started with `python -m uvicorn clinical.app:app --host 127.0.0.1 --port 18475` and the three DSNs; two scratch organisations provisioned; a `pg_dump -Fc` of 371,483 bytes restored into a second database; a restored copy
rolled back from 23 to 13; a separate database built to version 11 to exercise the audit-index prerequisite. Raw outputs are in the scratchpad directory
`/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify/v5/out/` (not part of the repository). The scratch cluster is not part of any deliverable and can be discarded.
