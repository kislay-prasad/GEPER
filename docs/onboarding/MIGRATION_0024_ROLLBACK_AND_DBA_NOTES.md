# Migration 0024: what it adds, order of operations, rollback and DBA notes

`clinical/migrations/0024_platform_operators_and_onboarding.sql` (hospital onboarding: the operator plane, the organisation profile, staff invitations). Companion to section 7f of `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md`, which remains the DBA runbook
entry; this adds detail and the recorded results. Design: `docs/review/ONBOARDING_DESIGN.md` sections 2b, 7, 8 and "WP1b amendments".

## 0. Status: what does NOT exist

* **No hospital DBA has reviewed migration 0024 or its rollback, and none has approved running them.** The file header says so itself: "GEPER prepares, tests and signs this package; the HOSPITAL DBA executes it and its rollback after hospital approval and after the independent security assessment."
* **No independent security assessment of 0024 or of the platform plane has taken place.** It is not part of the frozen DATA-11 package that was prepared for assessment; the DATA-11 documents (`docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`, the B4 staged package, `DEPLOYMENT_PACKAGE_SHA256.txt`) **do not mention 0024 yet** and are regenerated at the final freeze.
* **No hospital approval** of 0024 or the platform plane is recorded anywhere.
* It was run on scratch PostgreSQL clusters (section 7) and, since the WP6b run, by `clinical-init` in a container from empty volumes on ONE Docker host (PostgreSQL 16.15 bundled; on the final tree the stack validation gave 394 PASS, 0 FAIL); never on a hospital database, and never under Docker on PostgreSQL 15 or 17.
* **No PgBouncer run of 0024**: `docs/review/PGBOUNCER_VERIFICATION.md` was done before 0024 existed (PgBouncer 1.22.0 and 1.26.1) and does not cover it. The binding functions are transaction-scoped by design, which is the property that made the earlier runs possible; that is a design argument, not a result.
* **No managed-PostgreSQL variant** (a cloud service withholding `CREATEROLE`, superuser or ownership) was tried.

---

## 1. Hashes (current, taken by `sha256sum` on the working tree when this document was written)

| File | sha256 |
|---|---|
| `clinical/migrations/0024_platform_operators_and_onboarding.sql` (1,718 lines) | `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` |
| `clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql` (136 lines) | `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` |
| `clinical/schema.sql` | `dc105eef4d2beda108c4f033e747d132cdec033555186b178bfa9705bbfd752c` |

* The stamp row in `clinical/schema.sql` is `(24, 'platform_operators_and_onboarding', '9b72fbb9...d242')`, the migration's own hash; the runner's checksum is the SHA-256 over the file's bytes with line endings normalised to LF (`clinical/migrate.py:602`), which equals `sha256sum` for an LF file such as this one.
* The migration was **edited in place once** after the first version (`4729fc1c9190aa532ca16f2bab0fd63bccb22bcac9882804901bb25f94fc8ffb`, rollback `e0181909eb19b43040e156f96649c785a0df045a56050fc63c1ccd0200308039`) because it had never been applied outside scratch databases (WP1b: the `country` length refusal and the binding of the platform role's reads). Any
  record, ticket or package that quotes the first hash is stale.
* **These hashes must be re-stated after the final freeze.** Other work in this workstream may still edit the schema block or the migration; nothing here freezes it. The deployment package manifest (`docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`) and the B4 package have not yet been regenerated.
* Migrations 0001 to 0023 and their rollbacks (33 files) are **byte-identical** to the hashes recorded before and after the WP1 work (`scratchpad/verify2/wp1_hashes_after_excluding_0024.txt`); re-checked with `sha256sum -c` when this document was written: 33 of 33 OK.

---

## 2. What 0024 adds

| Kind | Content |
|---|---|
| **Role** | `clinical_platform`, created `NOLOGIN` if absent (a `DO` block that raises a clear message if the executing role cannot create it); `GRANT USAGE ON SCHEMA public`. It holds **no privilege on any clinical table**. |
| **Tables (5)** | `platform_operators`, `platform_operator_backup_codes`, `platform_sessions` (no `org_id`; operator namespace), `clinical_private.operator_binding` (the `(backend pid, transaction id) -> operator` binding, twin of `tenant_binding`; no application role can open it), `staff_invitations` (`org_id`, hashed one-time token, purpose `initial_administrator`/`staff_member`/`password_reset`, status `pending`/`accepted`/`revoked`/`expired`, at most one open invitation per organisation and address, expiry at most 14 days) |
| **Columns** | 27 on `organisations`: `org_code`, `status`, the profile (`address_line1/2`, `city`, `region`, `postal_code`, `country` char(2), `phone`, `general_email`, `authorised_contact_name/email/phone`, `external_reference`, `deployment_label`, `deployment_notes`) and provenance (`registration_channel`, `created_by_operator`, `updated_at`, `updated_by_kind`, `updated_by`, `status_changed_at`, `status_changed_by_operator`, `status_reason`, `reactivation_requested_by/at`, `reactivation_reason`); 10 CHECK constraints; unique indexes on `lower(org_code)` and on `lower(btrim(name))` for platform-registered organisations only. Every existing INSERT stays valid (defaults). Existing rows: `status = 'active'`, or `'suspended'` where `disabled`; `updated_at = created_at`. |
| **Functions** | 40 `CREATE FUNCTION` statements: **38 new `SECURITY DEFINER` functions** as recorded by WP1/WP1b (30 granted to a role: 22 `platform_*` to `clinical_platform`, 5 `tenant_*` to `clinical_web`, 3 `auth_*` to `clinical_auth`; 8 internal that no role may execute), plus two trigger functions that are not definers. **69 `SECURITY DEFINER` functions exist in the database after 0024** (31 after 0023). Each pins `SET search_path = pg_catalog, public, pg_temp`; EXECUTE is revoked from PUBLIC and granted per role. |
| **Triggers (4, on 3 functions)** | `trg_organisations_maintain` (status and `disabled` kept in step, `org_code` immutable, a tenant role cannot take a non-active organisation to `active`), `trg_sessions_org_active` and `trg_patient_sessions_org_active` (no new session for an organisation whose status is not `active`; the function is a definer), `trg_role_assignments_no_self_approver` (an application role cannot insert an `Approver` assignment whose assigner is the assignee) |
| **Indexes on `users`** | `users_lower_email` (`lower(email)` where not a system account) and the **unique** `users_org_lower_email_unique` (`org_id, lower(email)`) |
| **RLS** | `staff_invitations` gets the same four policies as every organisation table plus `platform_initial_administrator`; `organisations` and `audit_log` gain the SELECT-only `platform_read`; the three read policies for the platform role require `platform_operator_is_bound()` (a transaction bound to an **active** operator), so an unbound read returns zero rows. The operator tables keep `platform_all` (true), see section 5. 41 organisation-scoped tables after 0024 (40 before). |
| **Post-conditions** | 29 `MIGRATION-ASSERT:` lines (function present and privileged; every privilege that must NOT exist, e.g. `clinical_platform` on `patients`, `clinical_web` INSERT on `organisations`, `token_hash` readable; policy counts). `python -m clinical.migrate --migrate` fails and `--verify` / `/readyz` report drift if any does not hold. |
| **Not changed** | no clinical row, no existing column, no 0001 to 0023 object, no existing grant other than the narrowing in section 3 |

---

## 3. The narrowing of `clinical_web` and `clinical_worker` on `organisations`

This is a **tightening that changes what a running pre-0024 application could do**, so read it before the window.

* Before (0022/0023): `clinical_web` and `clinical_worker` held table-wide SELECT, INSERT, UPDATE on `organisations`. Without a change every new column would have been writable by the request role (the same class of finding as V1 at 0022).
* After: `REVOKE ALL ON organisations FROM clinical_web, clinical_worker;` then **column-level SELECT** on the non-operator columns only (`org_id, name, created_at, disabled, org_code, status`, the address, phone, general e-mail, authorised-contact and `external_reference` columns, `registration_channel`, `updated_at`, `updated_by_kind`, `updated_by`, `status_changed_at`); **not** `deployment_label`, `deployment_notes`, `created_by_operator`,
  `status_changed_by_operator`, `status_reason`, `reactivation_*`. `clinical_web` keeps **`UPDATE (disabled)`** (the one write `disable_organisation` makes); the worker keeps no write. Neither has INSERT. `clinical_auth` gains `SELECT (status)`. `clinical_app` (the provisioning role) keeps its INSERT-only grant.
* A statement such as `SELECT * FROM organisations` run as `clinical_web` or `clinical_worker` now fails with `42501` (permission denied for a column). The current application was run bound after 0024 by the engineering suites (section 6). **A pre-0024 application image was not run against a 0024 database in this workstream**: that combination is unverified.
* The rollback restores table-wide SELECT, INSERT, UPDATE for both roles.

---

## 4. The case-insensitive e-mail preflight

0024 creates the unique index `users_org_lower_email_unique` (so organisation-aware login can resolve an address unambiguously within an organisation). If **any** organisation already holds two accounts whose e-mail differs only in letter case, the migration **refuses** (SQLSTATE `23505`, the whole transaction rolls back, nothing changed).

```sh
python -m clinical.migrate --preflight                    # read-only; version 24's data check is "organisations holding accounts whose e-mail differs only in letter case"; exit 5 if a pending migration would refuse
python -m clinical.migration_preflight --details 24       # identifiers and counts only (never an address)
```

(`CLINICAL_BOOTSTRAP_DSN` must be exported for both; see `ENVIRONMENT_VARIABLES_AND_SECRETS.md`.) The data owner decides which account stands; **GEPER never repairs a row.** Scratch and new hospital databases are empty. The check is `clinical/migration_preflight.py` (version 24); the data-check count moved from 14 to 15 in `clinical/tests/test_rem_data_preflight.py`.

---

## 5. Order of operations

1. **Back up** the database and the secrets directory; confirm a restore. Do not continue without a dump you could restore from (`docs/CLINICAL_DEPLOYMENT.md`, "Backup and restore").
2. **Preflight** (section 4) to zero. Check the administrative role as the existing runbook describes (database owner or superuser, `CREATE` on `public`).
3. **The role.** The migration creates `clinical_platform` `NOLOGIN` (or finds it existing). In the shipped Compose file the one-shot `clinical-platform-init` job (profile `platform` only) runs `python -m clinical.bootstrap` with `CLINICAL_PLATFORM_PASSWORD` and gives it LOGIN; a DBA may do the same by hand (`ALTER ROLE clinical_platform LOGIN PASSWORD ...`) or create the role first (`CREATE ROLE clinical_platform NOLOGIN;`) if the executing role cannot. If the operator plane is **not** deployed, nothing sets a password and the role stays NOLOGIN (verified under Docker; `COMPOSE_DEPLOYMENT_INSTRUCTIONS.md` section 6).
4. **Apply** as the administrative role (the **table owner**; the function owner becomes that role): `python -m clinical.migrate --migrate`. For a staged upgrade `--up-to 24` / `--only 24` exist.
5. **Verify (read-only)** with the queries of runbook 7f: `has_table_privilege('clinical_platform','patients','SELECT')` is `f`; `has_table_privilege('clinical_web','organisations','INSERT')` is `f`; the count of `tenant_bound` policies for `clinical_web` equals the number of organisation-scoped tables (41); `SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace AND prosecdef;` is 69; the highest `schema_migrations.version` is 24; connected as `clinical_platform` with no bound operator, `SELECT count(*) FROM organisations;` is 0. Then `python -m clinical.migrate --verify`.
6. **Schedule** `SELECT purge_operator_binding();` (owner only) or `python -m clinical.maintenance purge-bindings` (which now also calls it) next to `purge_tenant_binding()`; it removes operator-binding rows of dead backends and rows older than a day. Only if the operator plane is deployed.
7. **Then** replace the application containers (the staged sequence in `docs/CLINICAL_DEPLOYMENT.md`: init on its own, then `up -d --no-deps clinical-api`, then the platform service). Give `clinical_platform` LOGIN and a password only if the operator plane is deployed.

**A failure** leaves the database as it was (each migration is one transaction). Rolling the **image** back does not roll the database back.

### 5a. Restoring a backup taken AFTER 0024 (a restore does not run the migration chain)

`python -m clinical.bootstrap` creates five of the six application roles; **it does not create `clinical_platform`** (the migration does, on a chain run, and a restore does not run the chain). A `pg_restore` into a fresh cluster whose roles were made only by `bootstrap` therefore stops at the first object that names `clinical_platform` (for example `CREATE POLICY platform_all ... TO clinical_platform`) and `migrate --verify` reports `schema_drift`. **Create the role first, as `NOLOGIN`, before the restore:**

```sql
CREATE ROLE clinical_platform NOLOGIN;
```

then `pg_restore --exit-on-error` (or the runbook's `--create` sequence) and the mandatory `python -m clinical.migrate --verify`; give the role LOGIN and a password only if the platform plane is deployed. The step is in `docs/review/DISASTER_RECOVERY_RUNBOOK.md` (step 2) and `docs/CLINICAL_DEPLOYMENT.md` (restore procedure). **Verified end to end** on the final schema (campaign worker F2, `verify2/F2.md` section 4: a dump of the Compose stack's database restored on a scratch PostgreSQL 16.15 cluster by the documented procedure: restore exit 0 and `--verify` OK after the documented `REVOKE TEMPORARY` step; without the role step the restore stops, as found by the earlier campaign). A restore under Docker, real S3 or KMS, and a cross-major restore were not run.

---

## 6. Rollback (DESTRUCTIVE for the new tables)

`clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql`. **The runner never applies a rollback** (it is forward-only by design; `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` section 4 and `clinical/migrate.py:36-50`). The hospital DBA runs it by hand, in one transaction, **before** any rollback of 0023:

```sh
psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -1 -f clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql
psql "$CLINICAL_BOOTSTRAP_DSN" -v ON_ERROR_STOP=1 -c "DELETE FROM schema_migrations WHERE version = 24"
```

(The pattern is that of runbook section 4. That section's chain starts at 0023 and does not list 0024: **roll 0024 back first** when going below it.)

**DATA-LOSS STATEMENT.** The rollback **DROPs** `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations` and `clinical_private.operator_binding`. **Every operator account, operator session, backup code and every invitation (accepted, pending, revoked) is permanently discarded.** The `audit_log` rows stay (the log is
append-only and the rollback never rewrites it), but the operator ids they carry then name nothing. Columns added to `organisations` are dropped: a hospital's profile, `org_code`, status reason and provenance are lost. Take a backup first; export what you need (for example the invitations, the operator list and the operator audit rows) **before** running it.

What survives:

| Survives | Detail |
|---|---|
| Organisations registered through the platform | their rows stay, minus the added columns; a `pending` or `suspended` hospital keeps `disabled = true` and stays disabled until the DBA decides otherwise |
| Users, role assignments and sessions created by invitation activation | ordinary rows |
| All clinical data | the rollback touches no clinical row |
| The role `clinical_platform` | stays, with every privilege revoked (`DROP ROLE` it, or revoke LOGIN, if unwanted) |
| `clinical_web` / `clinical_worker` | regain the table-wide SELECT, INSERT, UPDATE on `organisations` |

**Reapply.** After the rollback and the `DELETE`, `python -m clinical.migrate --migrate` applies 0024 again. The structure returns; **the discarded data does not**. On scratch databases the catalogue after "apply, roll back, re-apply" equalled the catalogue after the first apply and the data digest was unchanged
(`clinical/tests/test_onb_db_migration.py`, `test_verify_data11_migrations_and_rollback.py`, WP1.md).

---

## 7. Results as recorded (scratch PostgreSQL only; engineering evidence, not assessment)

All figures are from the engineering records `scratchpad/verify2/WP1.md`, `WP1b.md`, `WP2.md`, `WP3.md`, quoted, not re-run for this document. The migration hash changed during the work: WP1, WP2 and WP3 ran against `4729fc1c...`; WP1b amended it to the current `9b72fbb9...` and **re-ran a set on all three versions**. Treat the WP1b rows as the ones that describe the file as it is now.

| Run | PostgreSQL | Result | Record |
|---|---|---|---|
| **Current migration (WP1b)**: 43 DB-level pin files + every `test_onb_db_*` + `test_onb_platform_*` | 15.20 | 1,910 passed, 2 skipped, **1 failed** (a pin owned by the tenant-HTTP work, `test_stab_data11_application_cutover.py::...test_the_login_routes_use_the_authenticator_dependency_and_nothing_else_does`, unrelated to 0024, red when run) | WP1b.md |
| same | 17.12 | 1,910 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| same + `test_onb_dao_*` | 16.15 | 2,226 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| bound-roles harness (`CLINICAL_TEST_BOUND_ROLES=1`), 56 files | 17.12 | 1,769 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| bound-roles + MFA harness, same files | 15.20 | 1,769 passed, 2 skipped, 1 failed (same one) | WP1b.md |
| First migration (`4729fc1c...`), DATA-11 set + 8 new `test_onb_db_*` + 13 pin files | 15.20 / 17.12 | 1,646 passed, 2 skipped, 0 failed (each) | WP1.md |
| same + w147, w149 | 16.15 | 1,711 passed, 2 skipped, 0 failed | WP1.md |
| full default clinical suite, once (5,714 collected) | 16.15 | 5,702 passed, 4 failed, 6 errors, 2 skipped; every failure analysed in WP1.md and re-derived (3 pins moved by 0024), one open (`test_identity.py`, owned by the data layer, since fixed per WP3.md), the 6 errors environmental | WP1.md |
| migration chain run by a **non-superuser owner** (`CREATEROLE`, owns the database): apply 0001 to 0024, `inspect_state` ok, rollback 0024, re-apply | 17.12 | all ok | WP1.md |
| platform and tenant-data tests against the first migration | 15.20, 16.15 (WP2); 16.15, 17.12 (WP3) | 636 passed, 1 skipped (WP2 set, both versions); 2,058 passed in each of three modes (WP3) | WP2.md, WP3.md |
| negative controls (break a control on a copy, see red) | 15 to 17 | WP1: 7 controls; WP1b: 10 controls; WP2: 9; WP3: 10 (none touched a tracked file) | WP files |

The two skips are `pg_server_log.py` (LOCAL-ONLY: PostgreSQL refuses to run as root in that environment). `ruff` and `mypy` were clean in the WP1b run. **The 1,910/2,226/1,769 runs predate the last edits by other workers; the Docker run of 2026-11-29 (`COMPOSE_DEPLOYMENT_INSTRUCTIONS.md` section 0; applying migrations 1 to 24 from empty volumes on PostgreSQL 16.15 through the shipped init job, verified `OK`) is the only run of the final state of the tree through the deployment path, and the full-suite runs of the final tree are not part of it.**

---

## 8. What is NOT verified (summary)

* A hospital DBA review, execution rehearsal on the hospital's PostgreSQL version and extensions, or a hospital-approved change window.
* An independent assessment of the migration, the platform role, or the platform plane; the DATA-11 package does not cover 0024.
* PgBouncer with 0024; a managed PostgreSQL (RDS, Cloud SQL, Azure and similar); PostgreSQL versions other than 15.20, 16.15 and 17.12.
* A pre-0024 application image against a 0024 database; a database with production volume; lock timing of the `users` index build and of the `organisations` rewrite on a large table (the DDL lock retry behaviour is the runner's, `docs/CLINICAL_DEPLOYMENT.md` "How the migration runner takes locks").
* Docker: PostgreSQL 15 and 17 under Docker; an upgrade of a database that already holds data under Docker (the one Docker run applied 0024 from empty volumes on PostgreSQL 16.15, final tree: 394 PASS, 0 FAIL); a restore under Docker.
* The accepted residual of section 9 below.

## 9. One residual the DBA should read

`platform_operators` and `platform_operator_backup_codes` (and `schema_migrations`) stay readable by `clinical_platform` **without** an operator binding (policy `platform_all`, true), because the platform service verifies operator passwords and authenticator codes itself, before any session exists. A compromised platform process
can therefore read every operator's password hash, encrypted second-factor secret and backup-code hashes, and (holding the key shares) verify codes. It still cannot read any hospital clinical table and cannot write without a bound active operator. Closing this means moving the credential check inside the database (pgcrypto or SCRAM), which is a founder and DBA decision, not made here (WP1b amendment A3).
