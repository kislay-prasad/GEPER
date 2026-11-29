# RPT-01 / D-07: final signed PDFs in immutable, versioned object storage, with their hashes in PostgreSQL

**Status (2026-11-28): the founder approved D-07 and this design, and it is IMPLEMENTED and tested against an in-memory test double and against botocore's request model. It has NOT been run
against any real object store, no other provider (MinIO or any S3-compatible or on-premises service) is claimed to work, and the object-lock mode and the staging retention period
are deliberately left unconfigured pending Legal/Privacy input and the founder's approval.** Section 11 says exactly what was built, what is verified, and what is not. Sections 1 to 10 are the
design as written before approval, kept for the reasoning.

## 1. Reconciliation with D-07

**D-07 (as the founder stated it):** the final signed artefacts live in *immutable, versioned object storage with object lock*, and
their *hashes live in PostgreSQL*.

**What exists today:** migration 0019 and `DataAccess.finalise_report` store the final results JSON and both PDFs as `bytea` columns
of `report_final_artifacts`, with their SHA-256 beside them. That is a **different architecture from D-07**. It was built as the first
working form of the RPT-01 decision ("store the exact final PDF and its cryptographic hash"), and it has not been executed on any
hospital database (the migrations 0014 to 0019 are prepared packages only).

**What was wrong with my earlier document:** `RPT01_FINAL_PDF_STORAGE_FINDINGS.md` recommended keeping `bytea` "for now" without
checking it against D-07. That recommendation is **withdrawn**. The repository's decision sheet records D-07 only as "where the signed
artefact of record lives and how it is delivered" and does not contain the storage answer; the answer used here is the founder's
statement in the instruction of this stretch. Where the older document's measurements (272 KB per signed report on a 3-variant
sample) and trade-off table remain useful they are cited, but its recommendation is not.

**Consequence for what is built.** The bytea implementation is an **interim** form. It must not be run on a hospital database as the
final design. Before migration 0019 is executed anywhere, the founder should authorize one of: (a) ship 0019 as it is and migrate
later (cheap now, a data move later); (b) replace 0019 before it is ever executed with the D-07 form below (the cleaner option,
because nothing has been applied); (c) hold 0019 until the object-store target exists. This document does not choose; it removes the
unknowns so the choice can be made.

## 2. What must be preserved, and how the approved architecture preserves it

| Property | Today (bytea) | Under D-07 |
|---|---|---|
| Sign-off atomicity | `approve` is one database transaction; `finalise` is a second step that is idempotent and recoverable | Approval stays one database transaction. Finalise becomes object-first, row-second (section 3). A PostgreSQL row can never point at bytes that were not stored and verified; the reverse (stored bytes with no row) is harmless |
| Immutable PDF storage | DB `CHECK` on `sha256(bytes)`, append-only privileges; a superuser can still alter it | Object-lock retention on each object **version**; in compliance mode not even the account owner can delete or overwrite before the date (AWS) |
| Hash verification | Hash re-checked on every download; tool re-verifies | Unchanged, and stronger: the row carries the hash and the pinned version id; the service hashes what it reads before serving |
| Two distinct integrity records | `document_sha256` (pre-sign-off canonical content) and the three final-file hashes, in one row | Unchanged. They stay as columns in PostgreSQL; only the byte columns move |
| Retention (rulings D0c, D3, D4) | tombstone only; clock starts at release; the application role cannot delete | Same rulings, mirrored in the store (section 5) |
| Legal holds | **Do not exist** anywhere in the code | New, built on the store's legal-hold feature plus a PostgreSQL record (section 6) |

## 3. Atomic sign-off with an object store

An object store and PostgreSQL cannot share a transaction, so "atomic" has to be defined carefully. What the design guarantees:

1. **Approval** is unchanged: one PostgreSQL transaction (two-person rule, document hash check, seal). It contains no bytes.
2. **Finalise** (the step that exists today as `finalise_report`) becomes:
   1. render the three files server-side (unchanged, separate process);
   2. for each file, `PutObject` to a **versioned, object-lock-enabled bucket** under a content-addressed key
      (`final/<org>/<report>/<kind>/<sha256>`), with the SHA-256 supplied as the upload checksum and a retention date set at write;
      keep the returned **version id**;
   3. read each version back (`HeadObject`/`GetObject` by version id) and confirm the size and the SHA-256 equal the rendered bytes;
   4. **only then** one PostgreSQL transaction inserts the single `report_final_artifacts` row with, per file: sha256, size, object key,
      version id, store identity, lock mode, retain-until. Nothing else changes.
3. **Failure analysis.** Crash before step 2.2 completes: nothing is referenced, retry renders again. Crash between 2.3 and 2.4: orphan
   objects exist, referenced by no row, and are content-addressed, so the retry writes the same keys (a new version of identical
   bytes) and the insert is idempotent as it is today. A row can never be committed before its objects are verified, so **no committed
   row ever references missing or wrong bytes**. A background reconciler lists the prefix and reports objects with no row (orphans) and
   rows whose version no longer verifies (an integrity incident).
4. **What is not atomic, stated plainly:** between approval and finalise the report is approved but has no stored final artifact. That
   window exists today too; it is recoverable (`geper-signoff finalise`), the sign-off tool checks the renderer BEFORE approving, and
   the release step should **refuse to release a report that has no final artifact row** (proposed; today release does not check it).
   That one gate is what makes the window safe, and it is a small behaviour change that needs the founder's yes.
5. **Staging retention.** An object written before the row commits has to be locked at write (the lock can be set per object at
   `PutObject`, overriding the bucket default, per AWS). Orphans from failed finalises therefore stay until their staging date; the
   staging period is a parameter (its value is an operational choice, not recorded anywhere). Retention can be **extended** later in
   both modes and shortened only with the bypass permission in governance mode, never in compliance mode (AWS).

## 4. Reading, verification and delivery

* Download route: look up the row, fetch the object **by version id**, hash while reading, compare with the row's hash **before the
  first byte is sent** (at 0.3 to 1 MB per report the whole file is buffered, as today), return 500 `final_report_integrity_failure`
  on any mismatch, never serve.
* The sign-off tool's own verification, the `report_presented_artifacts` cross-check and the manifest are unchanged (they depend on the
  hashes, which stay in PostgreSQL).
* The store's own checksum is a second, independent check; it does not replace the application's SHA-256 against the database hash.

## 5. Retention (rulings D0c, D3, D4) under object lock

* **D0c: the application cannot delete.** The service's store credentials get put, get-by-version, head and extend-retention, and
  **not** delete-version, **not** bypass-governance-retention, **not** shorten. A separate retention role (the analogue of
  `clinical_retention`) is the only principal that can ever remove anything, and only through store lifecycle once locks have expired.
* **D3: the clock starts at release.** Release happens after finalise, so the retention date is not known at write. Write with the
  staging date, then at release **extend** the retain-until of all three versions to `first_release + retention_days` (extension is
  allowed in both modes). This reuses the per-row `retention_days` the schema already computes. Any later change to a report's retention
  can only extend a lock, never shorten one in compliance mode: an organisation that sets a shorter policy afterwards does not shorten
  stored objects. That must be accepted explicitly.
* **D4: tombstone, not delete.** Tombstoning stays a PostgreSQL flag. Nothing in D4 ordered physical erasure, and under compliance mode
  physical erasure before the date is impossible. Whether anything is ever **erased** after the lock expires, and whether a
  data-subject erasure request can override an unexpired lock, is the open question the register keeps as DBP-18/21 (erasure obligations
  versus retention); it **needs the founder and Legal/Privacy**, and it decides governance versus compliance mode (below).
* **Mode.** D-07 says object lock but not the mode. Compliance mode gives the strongest tamper resistance (no one, including the
  account owner, can delete or shorten; AWS) and makes early erasure impossible. Governance mode lets a holder of the bypass permission
  shorten or delete, which weakens the guarantee against a privileged insider but keeps an erasure route. **The mode is a decision I
  cannot take** and it is the main open item.
* Lifecycle: a locked version cannot be expired by a lifecycle rule; delete markers are not protected (AWS). Lifecycle may therefore be
  used for expiry only after retain-until has passed and no legal hold is on.

## 6. Legal holds

* **Store side:** S3 Object Lock legal hold is independent of retention, has no expiry, blocks permanent deletion of that version, and
  is placed or removed by anyone granted `s3:PutObjectLegalHold` (AWS). Grant it to a separate "legal hold" principal, never to the
  service.
* **PostgreSQL side (new, needs a migration):** an append-only `report_legal_holds` event table (placed / released, org, report,
  actor, authority or case reference, reason, timestamps), so the database is the system of record for **who placed a hold and why**,
  and the store flag is its mirror. A report with an unreleased hold is **never eligible for retention purge or tombstoning**
  (`RetentionPrincipal` refuses), and the hold survives re-analysis and amendment.
* **Not decided:** who may place or release a hold, and the authority or case reference required. That is a governance rule (Legal),
  not code.

## 7. Where the code changes (when authorized)

| Seam | Change |
|---|---|
| `clinical/final_report.py` | none: still returns bytes, still a separate process |
| New `clinical/artifact_store.py` | a `FinalArtifactStore` protocol: `put(kind, sha256, bytes) -> ObjectRef`, `get(ref) -> bytes`, `extend_retention(ref, date)`, `placeholder for legal hold`; an in-memory implementation for tests and the S3 implementation (boto3 or a thin client) |
| `DataAccess.finalise_report` | render, store, verify, then insert the row with references (today: insert bytes) |
| `DataAccess.get_final_report_artifact` | resolve the reference, read by version, verify, return |
| Release path | require a final artifact row; extend retention at first release |
| Migration | `report_final_artifacts`: byte columns replaced by `*_object_key`, `*_version_id`, `*_size`, `store_id`, `lock_mode`, `retain_until`; the hash CHECKs on `sha256(bytes)` can no longer exist in the database (the database never sees the bytes), so the hash becomes a verified-on-write and verified-on-read application invariant plus the reconciler; plus `report_legal_holds` |
| Routes, sign-off tool, manifest, tests of hash logic | unchanged |
| Deployment | an object store with versioning and object lock on (a new component with credentials, network path, monitoring and backups); the clinical compose stack has none today |

**One real loss to state:** moving off `bytea` removes the database's own `CHECK (sha256(bytes) = hash)` guarantee, because PostgreSQL
no longer holds the bytes. The replacement is verification at write (step 2.3), at read, and by a scheduled reconciler.

## 8. Verification plan (not run)

Tests that would be written: an in-memory store with fault injection (crash between put and insert, wrong bytes returned, version
missing); a contract test that runs the same suite against a real S3-compatible store with object lock (MinIO in the compose stack)
including retention extension, refusal to shorten in compliance mode, legal hold blocking deletion, and by-version reads; a negative
control for each guard. **Nothing in this section has been run**: there is no object store available here, and MinIO's own object-lock
behaviour was not verified against its documentation (see section 9).

## 9. Verified and not verified

Verified from the official Amazon S3 documentation (object-lock.html, object-lock-managing.html): object lock requires versioning and
protects a version rather than a key; compliance mode cannot be shortened or removed by anyone, including the root user, and only
closing the account deletes early; governance mode can be overridden with `s3:BypassGovernanceRetention`; retention can be extended
in both modes; legal hold is independent of retention, blocks permanent deletion and needs `s3:PutObjectLegalHold`; per-object lock
settings override bucket defaults; a locked version cannot be removed by a lifecycle expiration rule, while delete markers are not
protected.

**Not verified:** that the store accepts and returns a SHA-256 checksum on upload and read (the page read did not say so; it says an
upload with a retention period requires a Content-MD5 or SDK checksum header); whether object lock can be enabled on an existing
bucket; **all MinIO behaviour** (the MinIO documentation URL redirected to a restructured AIStor page that was not read). Which store
the hospital will actually run is not known from the repository.

## 10. What I need decided before any implementation

1. Authorization to implement D-07 and which of (a), (b), (c) in section 1 to follow for migration 0019.
2. Governance or compliance lock mode (depends on the erasure question, DBP-18/21, Legal/Privacy).
3. The staging retention period for objects written before the row commits.
4. Who may place and release a legal hold, and what reference it needs.
5. Whether release should refuse a report with no final artifact (section 3.4).
6. Which object store the hospital deployment will use.

## 11. As built (2026-11-28)

**Founder decisions applied.** Immutable versioned object storage with object lock; SHA-256 hashes in PostgreSQL; verification on write and on read; reconciliation checks; no
application-level delete; atomic sign-off preserved; provider-independent interface with Amazon S3 as the first implementation and no claim for others; fail-closed release; migration 0019
revised in place (history inspected, see the DBA runbook section 7c); lock mode and staging retention not finalised (comparison and proposal written); auditable legal-hold workflow.

| Piece | Where | State |
|---|---|---|
| Storage interface, no delete or overwrite method | `clinical/artifact_store.py` (`FinalArtifactStore`) | built; contract in `clinical/tests/artifact_store_contract.py` |
| In-memory provider (tests only) | same | built; passes the contract |
| Amazon S3 provider (no endpoint override on purpose) | same (`S3ObjectStore`) | built; request shapes validated against botocore's model with its stubber; **never run against a real bucket**; `scripts/run_artifact_store_contract.py` exists and **has not been run** |
| Write-time verification | `verified_put`: write with lock, read back by version id, re-hash | built, tested incl. a store that returns other bytes |
| Read-time verification | `verified_read` on every download and before every release | built, tested incl. tamper and missing version |
| Row holds references and hashes, no bytes | migration 0019 (revised), `report_final_artifacts` | built; applied, rolled back and compared with a fresh build on scratch PostgreSQL 16 |
| Object first, row second | `DataAccess.finalise_report` | built; a store fault leaves no row, orphans are reported by reconciliation |
| **Fail-closed release for every consumer** | `DataAccess._release_report` (the single delivery point: portal, LIMS, external) | built; refuses with `FinalArtifactNotReadyError` (HTTP 409 `final_artifact_not_ready`) when the row is absent, belongs to different content, any object is missing or corrupt, the store is unreachable or unconfigured, or retention cannot be extended |
| Retention extended at first release | `_extend_final_artifact_retention` (ruling D3) | built; only ever extends; a report with no recorded retention period is not released |
| Reconciliation | `DataAccess.reconcile_final_artifacts`, `GET /review/final-artifacts/reconciliation` (Administrator, Auditor) | built; finds missing, corrupt, unavailable, orphan, hold-mismatch and short-retention objects |
| Legal-hold workflow | migration 0020, `report_legal_hold_events`, role `Legal and Privacy`, DAO methods and four routes | built (below) |
| Lock-mode comparison | `RPT01_D07_LOCK_MODE_COMPARISON.md` | written; **not a decision** |
| Staging-retention proposal | `RPT01_D07_STAGING_RETENTION_PROPOSAL.md` | written; **no number set** |

**The legal-hold workflow as built.** A hold is placed on one report (and so on its three final artefacts) by a person holding the new `Legal and Privacy` role, with a mandatory **reason** and
**scope** and an optional matter **reference**; the actor and time are recorded. Release is two steps by two different people: a `Legal and Privacy` person requests release with a reason, and a
**different** `Legal and Privacy` person authorises or declines it with their own reason (the database guard trigger refuses the same person, a person without the role, a missing request and an out-of-order
event; the application checks first and gives the clearer message). A decline leaves the hold in force. The full history (placed, requested, declined, authorised, who, when, why) is an append-only event
table, with the status derived and never stored; the application role has insert and select only. While a hold is in force: retention will not tombstone the report; the store's legal-hold flag is set on all three
object versions (also for objects created after the hold, at finalise); it is cleared only when the last hold on the report is released. **My reading, easy to change:** "release should require authorised review" is implemented as
"a different authorised person must review". **Limits stated:** scope is one report (a patient-wide hold is one hold per report with a shared reference); nothing here decides who the hospital designates as `Legal and Privacy`, and no
Legal or Privacy approval is claimed.

**Atomic sign-off, restated for what is built.** Approval is one transaction and contains no bytes. Finalise writes and verifies the objects, then inserts one row; the release transaction re-verifies the objects and extends their
retention before it writes the release event, so a failure at any point raises with nothing recorded as released. The remaining window (approved, not yet finalised) exists as before and is now closed by the release gate.

**Verified by tests that ran (scratch PostgreSQL 16, in-memory store):** 36 tests in `test_stab_d07_final_artifact_gate.py`, 32 in `test_stab_d07_artifact_store.py`, the updated RPT-01 tests (14 and the routes), and the migration sequence tests; six
negative controls (gate removed, read-back removed, write verification removed, retention extension removed, hold-aware purge removed, store mirror removed) each fail the intended tests.

**Not verified:** any real S3 bucket; MinIO or any other provider; that S3 accepts the SHA-256 checksum and returns the version id as the code expects (botocore's model accepts the request; the service's behaviour is not tested); object-lock behaviour of any
provider; a Docker build of the image with the S3 client; throughput under load.

