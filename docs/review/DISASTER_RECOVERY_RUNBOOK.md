# Disaster recovery runbook: PostgreSQL + the final-artefact bucket + keys (VF-10)

**Status: PREPARED AND REHEARSED ON SCRATCH BY ENGINEERING (worker W6, 2026-11-29). NOT REHEARSED ON ANY HOSPITAL SYSTEM. NOT APPROVED by the hospital, a DBA, security, Legal or the founder.**
Everything measured below ran on scratch PostgreSQL 16.15 with an **EMULATED** object store (moto 5.2.6, not S3), synthetic objects and a small database: the times are not production
estimates. Real-S3 behaviour that matters here (whether a replica or backup preserves object version ids, KMS key behaviour, Object Lock under restore) is **BLOCKED BY INFRASTRUCTURE**
(`S3_OBJECT_LOCK_VERIFICATION_PLAN.md`, items R-5 and R-7). This is not an independent assessment.

Related: `STORAGE_BACKUP_COMPATIBILITY_VERIFICATION.md` (V3: logical and physical backup, PITR, and the gap this document closes), `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`,
`RPT01_D07_OBJECT_STORAGE_DESIGN.md`, `docs/CLINICAL_DEPLOYMENT.md` (key custody, secrets), `docs/review/s3/README.md`.

## 1. What must be recoverable, and who holds it

| Asset | Where it lives | Lost means | Recovery source |
|---|---|---|---|
| Clinical database (reports, audit, roles, session and consent state) | PostgreSQL | everything but the signed files | logical dump or physical backup + WAL (section 4) |
| Signed final artefacts (results JSON, full and short PDF) | Object-Lock bucket; the database holds key, **version id**, SHA-256, size | the signed bytes (the database cannot regenerate identical bytes) | the bucket itself (versioned, locked), its replica/backup |
| **Object version ids** | `report_final_artifacts.*_version_id` | every report fails closed (`FinalReportIntegrityError`) if the bytes are present under other ids | `scripts/dr_verify_artifacts.py remap-*` (section 6) |
| SSE-KMS key of the bucket | KMS | **every locked object unreadable**; Object Lock does not help | the key itself: never delete; deletion window 30 days; multi-Region key or a documented re-encryption plan (decision) |
| MFA secret-encryption key | two custodian share files (D-09, W1 `clinical/key_custody.py`) | every enrolled user's TOTP undecryptable | section 8 |
| Database passwords and DSNs | the secret store / `secrets/*` | the services cannot connect | rotate; `scripts/clinical-secrets.sh`, bootstrap resets role passwords |
| Application image, compose file, `.env.clinical`, proxy and pooler config | the hospital's release store | no service | the signed package |
| Audit trail | `audit_log` (in the database) | the legal record of who did what | the database backup; **there is no second copy**: decide whether to ship it (open item) |

## 2. Objectives: RPO and RTO

**TO BE SET BY THE FOUNDER WITH THE HOSPITAL (no value exists in the repository).** Candidate wording: "After the loss of the database host, service is restored within `<RTO>` hours with at most `<RPO>` minutes of
committed data lost; after the loss of the bucket's region, within `<RTO2>` hours with no signed artefact lost." The measured components below are what those numbers have to be built from.

| Component | Measured (scratch, EMULATED bucket) | Notes |
|---|---|---|
| Logical backup `pg_dump -Fc --create` | 0.1 s, 0.44 MB (200 final records, 640 audit rows, 41 tables); V3: 12 MB database 0.10 s | scales with data; measure on the hospital's volume |
| Restore `pg_restore --create --exit-on-error` | 0.2 s | V3: the same, 0.44 to 0.57 s |
| `python -m clinical.migrate --verify` after restore | 0.2 s, `verdict : OK` | hard step, section 5 |
| `scripts/dr_verify_artifacts.py verify`, 600 objects (read and re-hash each) | 5.6 s (about 107 objects/s over loopback to moto) | real S3 latency will dominate: allow roughly (objects x 40 ms) / concurrency; the tool is sequential |
| `remap-plan` (dry run), 200 reports / 600 objects | 10.6 s | one listing, then hash only what is missing |
| `remap-apply`, 200 reports, one transaction, 200 audit rows | 6.5 s | includes re-verification of every object |
| Copy of the bucket (the manual way, 660 objects) | 6.2 s emulated | the real copy time is the replication/backup tool's: unmeasured |
| Physical base backup + WAL archive PITR (V3) | 0.3 s base backup (51 MB), recovery 0.3 s to the target time, rows exactly up to it, twice; a missing archive fails loudly | the shipped compose stack configures none of this; a managed service provides it |
| **RTO of the scripted part, logical path, database loss only** | restore + `--verify` + verify against the intact bucket = **6.1 s** (200 reports) | excludes: detecting the incident, provisioning, secret retrieval, DNS/proxy, human approvals |
| **RTO of the scripted part with a bucket COPY (version ids differ)** | + verify vs copy 3.8 s + remap-plan 10.6 s + remap-apply 6.5 s + verify 6.7 s = **33.7 s** | the same exclusions |
| **RPO, logical backups** | the interval between dumps. In the drill the 20 reports written after the dump were lost by the restore; their 60 objects remained in the bucket and were reported as orphans | |
| **RPO, WAL archiving / managed PITR** | the archive lag (seconds to minutes) | needs `archive_mode`/managed PITR; V3 verified PostgreSQL's mechanism on this schema |
| Bucket RPO | **zero for objects written before the failure** if the bucket itself survives (versioned, locked); for a replica: the replication lag (S3 RTC: minutes), unmeasured | |

Reproduce: `scripts/dr_drill.py` (section 10).

## 3. Failure scenarios

| # | Scenario | Database | Bucket | Procedure |
|---|---|---|---|---|
| A | Database lost or corrupted; bucket intact | restore | untouched | section 5 |
| B | Database restored to an EARLIER point than the bucket (normal after a PITR or an old dump) | restored | has newer objects | section 5, step 6: orphans, never delete |
| C | Bucket lost (account/region/mistake); database intact | untouched | restore from a replica/backup, version ids differ | section 6 |
| D | Both lost | restore | restore | section 7 |
| E | KMS key disabled or scheduled for deletion | fine | **unreadable** | cancel the deletion within the window; enable the key; if deleted, objects are gone (section 8) |
| F | A custodian's MFA key share lost | fine | fine | section 8 |
| G | Ransomware / malicious admin | restore from an offline copy | locked versions survive (COMPLIANCE even against the account owner; GOVERNANCE not against a bypass-holder) | A or D, plus the incident process |
| H | Wrong restore (partial, truncated) | `--verify` fails | fine | restore again into a scratch database and swap; V3 showed a truncated plain-SQL dump can exit 0 and leave a database **with no tenant isolation**: `migrate --verify` is mandatory |

## 4. Backups to have (decisions for the hospital; none is configured by GEPER)

1. **Database:** managed-service automated backups with point-in-time recovery (preferred; confirm the retention window and that the roles and parameter settings are restored), plus an independent logical dump `pg_dump -Fc --create` (carries the database ACL and per-database settings; V3 measured that a plain `pg_restore -d` loses them) stored outside the service's failure domain, and the cluster roles (`pg_dumpall --globals-only` contains **password verifiers**: treat as a secret; or re-run `python -m clinical.bootstrap`).
2. **Bucket:** versioning and Object Lock stay on; a replica or AWS Backup copy in another account/Region if the objects must survive loss of the account (decision; whether **version ids survive** is item R-7, unverified).
3. **KMS:** key policy as `docs/review/s3/kms_key_policy.json`; no scheduled deletion; a documented copy strategy (multi-Region key).
4. **Keys and secrets:** the two MFA key shares in two custodians' separate stores, each in two places; the DSN and role passwords in the secret store with its own backup.
5. **Configuration:** the signed package, `.env.clinical`, the proxy and PgBouncer files in version control or the hospital's release store.
6. **Test:** a restore drill per quarter (section 10). A backup nobody has restored is a hope.

## 5. Procedure A and B: restore the database (bucket intact)

**Order, and why.** The application writes OBJECT FIRST, ROW SECOND (`finalise_report`): at every moment the bucket holds every object the database references. So **the bucket may be newer than the
database, never older**. Restore the database to any point you like; do **not** restore or replace the bucket with an earlier state than the database's restore point (rows would then point at objects that
do not exist: every affected report fails closed). If the bucket must be replaced, use section 6 and prove it is at least as new as the database.

1. **Stop** the API and workers (`docker compose ... stop clinical-api`); keep the old database volume or instance untouched until the end (a restore never overwrites the live one: restore into a NEW database/instance and swap).
2. **Create roles first** (a dump does not carry them): `python -m clinical.bootstrap` with the administrative DSN (or the DBA creates the five roles and bootstrap runs with `--roles-managed-externally`), or restore `pg_dumpall --globals-only`. **Since migration 0024 there is a sixth role, `clinical_platform`, which `clinical.bootstrap` does NOT create (the migration does, on a normal chain run): before `pg_restore --exit-on-error` of a dump taken after 0024, create it by hand as `CREATE ROLE clinical_platform NOLOGIN;` (verified on scratch in the final-tree campaign, C2: without it the restore stops at the first grant to the role and `migrate --verify` reports `schema_drift`; with it the restore passes `--verify`). Give it LOGIN and a password only if the platform plane is deployed here (`docs/onboarding/COMPOSE_DEPLOYMENT_INSTRUCTIONS.md`).**
3. **Restore:** `pg_restore --create --exit-on-error -d postgres <dump>` (carries the database ACL and settings; no manual TEMPORARY step). Restoring without `--create`: afterwards `REVOKE TEMPORARY ON DATABASE <db> FROM PUBLIC` (V3 section 4.2). A physical/PITR restore: set the recovery target, promote, then step 4. A cross-major restore needs `pg_restore` of the target's major or newer; an older `pg_restore` refuses a newer archive (observed under Docker, 2026-11-30: archives of 15, 16 and 17 restored into fresh 15, 16 and 17 by the documented sequence, including 15 to 16, 16 to 17 and 15 to 17, each `--verify` OK; `pg_restore` 15 of a 16 archive and `pg_restore` 16 of a 17 archive exit 1 with `unsupported version (1.15|1.16) in file header`). **Any non-zero exit of `pg_restore` or `psql`, including exit 139 (SIGSEGV: a corrupted custom-format archive can crash `pg_restore`, reproduced on 15.20, 16.15, 16.16 and 17.12), means the restore FAILED: discard the target and restore again from a good archive. A zero exit does not prove the archive was intact, so step 4 (`migrate --verify`) and a row-count comparison with the source are mandatory, never optional.**
4. **THE HARD STEP:** `CLINICAL_BOOTSTRAP_DSN=... python -m clinical.migrate --verify`. It must print `verdict : OK` and exit 0. **Any other verdict is a stop**: `schema_drift` (a truncated restore leaves data without constraints, indexes or RLS), `schema_migration_checksum_mismatch` (migration files edited after they ran), `schema_migrations_pending` (a backup older than the package: run `--migrate` as the DBA). A database that fails `--verify` is not put into service.
5. **Prove the pair:** `python scripts/dr_verify_artifacts.py verify --dsn "$CLINICAL_BOOTSTRAP_DSN" --bucket BUCKET [--prefix P] [--region R] --json-out verify.json` with the **table-owner or administrative DSN** (row-level security would hide rows from any other role; the tool refuses such a connection). It reads and re-hashes every referenced object, checks lock, retention (first release + retention days, whole seconds) and legal-hold state against the database, and lists **orphans in both directions**. Exit 0 = consistent. Then `python scripts/dr_verify_artifacts.py chain --dsn ...` (database chain: seal, document hash, presented-artefact hashes). **Then the seal recomputation for every report (VF-23, read-only):** `CLINICAL_BOOTSTRAP_DSN=... python -m clinical.maintenance verify-reports [--org ORG_UUID] --json-out seals.json` with the same table-owner or administrative DSN. It recomputes each report's approval hash over the stored run document and reviewer claims with the application's own code, re-checks the presented-artefact records, writes nothing (read-only transaction, no audit row) and prints identifiers and counts only, never report content. Exit 0 = every report verified (an empty database passes); **exit 1 = at least one report does not verify: stop, keep the output, and treat it as a possible bad restore or tampering to be investigated (`no_match` means "does not verify", not proof of tampering)**; exit 2 = refused (no DSN, a role restricted by row-level security, an unknown `--org`).
6. **Objects newer than the restore point (orphans).** Expected after any restore to an earlier point. They are **locked, harmless and never to be deleted by this procedure** (the application principal and the bucket policy forbid deleting; do not give anyone the bypass to "tidy"). The tool classifies each:
   * `report_unknown_to_restored_database`: the report itself (patient, order, run, sign-off) is **not in the restored database**. Its signed artefacts may have been delivered to a clinician, a LIMS or a patient before the failure. **Give the list (organisation id, report id, kind, hash) to the clinical lead and to Legal/Privacy the same day**: a delivered result for a case the system no longer holds is a patient-safety and records issue. GEPER has **no tool that re-creates the report from its objects**; the decision (re-enter, re-adopt, notify) is theirs.
   * `report_known_without_final_row_or_other_version`: the report exists but its final record row is missing or points at other versions (a restore that lost the finalise). Do **not** re-run finalise for a report whose artefacts were already delivered unless the clinical lead decides: it renders again and writes **new** objects with different bytes; the delivered ones stay as locked orphans. **OPEN (engineering):** a DBA-run "re-adopt" step that inserts the missing row for existing verified objects does not exist; it would need a database role allowed to INSERT into `report_final_artifacts` (the application role can, but only through `finalise_report`).
7. Start the API and workers. Check `/readyz` (200 ready), `GET /review/final-artifacts/reconciliation` as an Administrator or Auditor (the application's own check: every list empty), and the staging-style smoke test (`scripts/staging_smoke_checks.py`).
8. **Evidence of the restore** (retained with the incident): the dump or recovery target time, the `--verify` output, `verify.json`, the orphan classification and who was told, `seals.json` from `verify-reports`, the reconciliation response, the times for the RTO record.

## 6. Procedure C: the bucket was replaced by a COPY (version ids differ)

V3 showed that a manual copy of the objects keeps keys and bytes but **changes every version id**, and the database pins version ids, so every report fails closed with no tool to re-point the rows.
This is that tool. It never adopts an object whose bytes differ and never writes without re-verifying.

**Prerequisites:** the copy has **Object Lock enabled, with each copied version locked** (mode and retain-until equal to or longer than the source: copy with the lock parameters; an unlocked copy is refused by the tool), the same keys, the KMS key is usable, and the database is restored and `--verify` OK.

1. **Dry run** (changes nothing): `python scripts/dr_verify_artifacts.py remap-plan --dsn ... --bucket SOURCE --copy-bucket COPY [--copy-prefix P] [--extend-retention] --plan-out plan.json`. Read it: how many reports would be remapped, how many are **skipped and why** (no version in the copy hashes to the recorded SHA-256; no Object Lock; retention shorter than required unless `--extend-retention`, which only lengthens). The plan carries a **fingerprint**.
2. **Back up the database** (a fresh `pg_dump -Fc --create`).
3. **Apply** (the only writer): `python scripts/dr_verify_artifacts.py remap-apply --dsn ... --plan plan.json --confirm-plan-sha256 <fingerprint> --operator "<name>" --i-have-a-database-backup --copy-bucket COPY [--mirror-legal-holds] --json-out applied.json`.
   It re-reads every proposed object and re-checks hash, size and lock immediately before writing; then, in **one transaction**, per report: a compare-and-set `UPDATE` of the three `*_version_id` columns and `store_id` (only if the row still holds the old ids), and one `audit_log` row `dr_final_artifact_version_remap` with old and new ids, hashes, operator and plan fingerprint. Any mismatch aborts the whole transaction with nothing changed (exit 3).
4. **Verify:** `verify --bucket COPY` must report CONSISTENT; `GET /review/final-artifacts/reconciliation` empty; spot-download `GET /review/reports/{id}/final-report/full-pdf` and compare with the recorded hash.
5. **Point the application at the copy:** `CLINICAL_ARTIFACT_S3_BUCKET` / prefix to the copy, restart; `/readyz` stays ready only without `AWS_ENDPOINT_URL*` (refused by design).

**What was chosen and why (the append-only question).** `report_final_artifacts` has `UNIQUE (org_id, report_id)`, so a corrected row cannot be appended, and the application role holds only SELECT and INSERT on it (no UPDATE, no DELETE): **only the table owner / DBA can re-point a version id**, which is the intended authority. A new "remap table" would need a migration; **none is required**: the history is kept in the existing append-only `audit_log` (old and new version ids, one row per report, in the same transaction as the update), plus the applied JSON record and the retained plan. `MIGRATION_REQUESTS.md` was not used. A DBA who prefers a database-enforced trail may ask W5/the migration owner for a `report_final_artifact_remaps` table later; the tool would not change materially.

## 7. Procedure D: both lost

1. Bucket first (replica/backup into a new Object-Lock bucket, locks preserved), KMS key confirmed enabled, then the database (section 5 steps 1 to 4), then **section 6 if version ids differ**, then verify. Because the invariant is "bucket at least as new as the database", restoring the bucket first and the database second can never leave a row without its object.
2. If the bucket cannot be restored at all, the database's rows point at nothing: every report fails closed and the signed artefacts are **lost**. The hashes remain (proof of what existed), the results can be regenerated only by re-running sign-off (new artefacts, new hashes) with the clinical lead's decision on each report.

## 8. Key recovery

* **MFA key (D-09, W1):** two shares, two custodians (`clinical/key_custody.py`; ceremony, rotation and "losing a share" are in `docs/CLINICAL_DEPLOYMENT.md`, section "Multi-factor authentication key: two custodians"; this document does not change them). After a host loss the service needs **both** share files mounted again; each custodian restores their own file from their own two stores; `python -m clinical.key_custody verify --share-a A --share-b B` checks they combine; `/readyz` reports `totp_key_custody_misconfigured` otherwise. **If one custodian loses both copies, the key is lost**: every enrolled user falls back to backup codes, then to the two-custodian MFA recovery (D-09), which itself needs working administrator logins; plan the first-administrator re-provisioning with the provisioning job before it is needed. The software cannot enforce that the two custodians are two people.
* **Rotating after a recovery:** `key_custody rotate` (both custodians present) puts a new key first and keeps the old; there is no tool that re-encrypts existing secrets, so keep the old key until users re-enrol.
* **S3 KMS key:** never allow the application, the bucket administrators or the DR reader to schedule deletion (`kms_key_policy.json`). If deletion is scheduled by mistake, cancel it inside the window (`kms:CancelKeyDeletion`, key administrators only). **A deleted key makes every locked object permanently unreadable**: that is data loss that Object Lock cannot prevent. Whether to use a multi-Region key is a decision; its behaviour with Object Lock and replication is unverified (R-5).
* **Database passwords and DSNs:** after restoring to new infrastructure, re-run `python -m clinical.bootstrap` (it sets the role passwords from the secret files with a client-side SCRAM verifier) and rotate the DSN secrets; never copy production passwords into a drill.
* **AWS credentials for the DR reader:** a separate read-only role (`s3:GetObjectVersion`, `GetObjectRetention`, `GetObjectLegalHold`, `ListBucketVersions`, `kms:Decrypt`, plus the auditor read actions); the remap needs `PutObjectRetention`/`PutObjectLegalHold` on the copy only if `--extend-retention` / `--mirror-legal-holds` are used. Held by the DR custodians, not the application.

## 9. What the tools check, and what they do not

| Tool | Checks | Does not |
|---|---|---|
| `clinical.migrate --verify` | schema, ledger, checksums, post-conditions (privileges, RLS) | clinical data correctness |
| `dr_verify_artifacts.py verify` | every referenced object exists by key+version, hashes and sizes match, lock/retention/hold agree, orphans both ways, store identity | the approval seal recomputation; whether the bytes are *clinically* right |
| `dr_verify_artifacts.py chain` | seal equals `reports.content_hash`; `document_sha256` equals the canonical hash of the stored run document; presented-artefact hashes equal the final record's | recompute the seal over the claim rows (`verify-reports`, next row; the application's own `verify_report_integrity` runs at finalise and release, has no HTTP route and writes an audit row) |
| `clinical.maintenance verify-reports` (VF-23) | for every report (or one `--org`): the approval hash is reproduced from the stored run document and reviewer claims (UTC form, or the previous time-zone form, as the application does); an approved or released report without a hash is a failure; each non-tombstoned presented-artefact record still equals the canonical hash of the stored run document and the final record; read-only, no audit row, no content printed; `--json` / `--json-out` | the bytes of the artefacts (`verify`), the final-record chain (`chain`), who was authorised (the audit trail), whether the content is *clinically* right; a `no_match` is "does not verify", not proof of tampering |
| `reconciliation` route | the application's own re-hash, orphans, hold and retention check for one organisation | other organisations |
| `remap-apply` | hash and size equality before any write, compare-and-set, audit row | anything about legal holds beyond mirroring them if asked |

## 10. Rehearsal (scratch only) and the drill record

`scripts/dr_drill.py --reports 200 --newer 20 --source-db agent_db --json-out drill.json` (needs a scratch PostgreSQL seeded by `clinical/tests/w6_dr_checks.py::test_seed_for_drill`, a loopback moto server,
`CLINICAL_TEST_DB_DISPOSABLE=1`; it DROPS and restores the source database). Result of the run of 2026-11-29 (emulated): the dump restored in 0.23 s; `--verify` verdict OK; verify against the intact bucket: 600 of 600 objects OK
with **60 orphan objects, all `report_unknown_to_restored_database`** (the 20 reports written after the backup); the bucket copy made every report fail (600 MISSING); `remap-plan` proposed 200 reports with none skipped; `remap-apply` re-pointed 200
and wrote 200 audit rows; the final verify was clean (600 OK). Tests: `clinical/tests/w6_dr_checks.py` (19 tests, one of them the seeding step: consistent pair, corrupt/missing/unlocked/short-retention/hold-mismatch objects, orphan classification and non-deletion,
a copy whose bytes differ is never adopted, an unlocked copy is refused, tampered plan / wrong target / changed row / object removed after the plan / a SELF-CONSISTENT forged plan naming a version with other bytes or no lock are refused with nothing changed (negative controls: removing the apply-time hash re-verification, the lock check, the compare-and-set, the fingerprint check, or the plan's hash filter each fails a test), the application serves the bytes after the
remap, the application role cannot do the remap, the chain checks). Run them with `scripts/run_emulated_s3_checks.sh`. A hospital rehearsal with synthetic data belongs in the staging mirror (`HOSPITAL_STAGING_MIRROR_DEPLOYMENT.md`, criterion A7), quarterly.

## 11. State of every item

| Item | State |
|---|---|
| Procedures, tool, tests, drill on scratch | ENGINEERING-DONE (emulated) |
| Real S3: version ids under replication/backup, KMS behaviour, Object Lock under restore, replica lag | **BLOCKED BY INFRASTRUCTURE** (R-5, R-7) |
| RPO/RTO targets, backup schedule, replica/Region decision, KMS multi-Region decision | **NEEDS DECISION / NEEDS HOSPITAL** |
| A rehearsal on the hospital's infrastructure | **NEEDS HOSPITAL; none has occurred** |
| Re-adopt orphan objects (insert a missing row for verified objects); a second copy of the audit trail | **OPEN (engineering), not authorised** |
| Bulk post-restore seal verification (`python -m clinical.maintenance verify-reports`, VF-23) | ENGINEERING-DONE; tested on a scratch PostgreSQL (`clinical/tests/test_vf23_verify_reports_cli.py`); NOT run against a restored hospital database |
| Custodians' separate stores and the people | **NEEDS HOSPITAL** (cannot be enforced by software) |
