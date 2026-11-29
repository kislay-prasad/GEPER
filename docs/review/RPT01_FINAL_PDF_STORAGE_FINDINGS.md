# RPT-01: where the final signed PDFs live (PostgreSQL bytea vs immutable object storage)

> **SUPERSEDED (recommendation withdrawn).** Founder decision D-07 specifies immutable, versioned object storage with object lock and
> the hashes in PostgreSQL. This document's recommendation to keep `bytea` was written without checking it against D-07 and is
> **withdrawn**. The measurements and the trade-off table below are kept as evidence. The governing document is
> `RPT01_D07_OBJECT_STORAGE_DESIGN.md`.

Status: **findings only. Nothing was changed.** The storage architecture stays as built (migration 0019, `report_final_artifacts`, `bytea` in
PostgreSQL) until the founder decides. This document is the report the founder asked for before any change.

What this is based on: the migration and DAO code in this repository, the project's own retention code, and a measured render on this
machine. What it is not based on: any hospital database, any production volume, any benchmark at scale, or any object-store product
trial. Where a statement is general PostgreSQL or object-storage knowledge rather than something measured here, it says so.

## 1. What exists today

* One row per signed report in `report_final_artifacts` holding the signed results JSON, the full PDF and the short PDF as `bytea`,
  each next to its own SHA-256, plus the canonical pre-sign-off `document_sha256` (a separate record).
* The database refuses a row whose bytes do not hash to the stated hash (CHECK on `sha256(bytes)`), allows one row per report, and
  gives the application role `SELECT, INSERT` only (no `UPDATE`, no `DELETE`). The retention role can only set a tombstone flag.
* The hash is re-checked on every download, and the sign-off tool verifies each download. So **integrity is anchored by the stored
  hash, not by where the bytes sit**: with either storage the same check works, and a swapped or damaged file is detected.
* Retention in this codebase is **tombstone, not physical purge** (see `clinical/retention.py`): a tombstoned report's bytes stay in
  the database and are simply not served. Nothing in the repository physically erases clinical rows today.

## 2. Measured size

A real render (separate process, real reportlab) of the 3-variant sample run document used by the tests:

| File | Bytes | zlib level 6 / original |
|---|---|---|
| signed results JSON | 22,360 | 0.15 |
| full PDF | 134,659 | 0.79 |
| short PDF | 115,086 | 0.81 |
| **total per signed report** | **272,105** | |

Two things follow. (1) The PDFs barely compress (about 80 percent), so PostgreSQL's default TOAST compression (`pglz` here) spends CPU on
the PDF columns for almost no space gain. (2) Size grows with the number of reported variants; a report with many variants will be larger
than this 3-variant sample. Treat 0.3 to 1 MB per signed report as the planning range (an estimate, not a measurement of real reports).

Growth: 1,000 signed reports a year is roughly 0.3 to 1 GB a year; 10,000 a year roughly 3 to 10 GB. Each report is stored once (the
row is written once and never updated), so there is no write amplification from edits. Amended or re-analysed reports are new reports
and add their own rows. The "current copies" the tool may regenerate (`refresh_revision`) are separate local files and are not stored.

## 3. Comparison

| Concern | PostgreSQL `bytea` (today) | Immutable object storage (S3-style, object lock) |
|---|---|---|
| Atomicity with the sign-off | The bytes, the hashes and the approval record commit or roll back together, in one transaction | Two systems. Needs an ordering rule (write object first, then the row) plus orphan clean-up; a crash can leave an object with no row, or a row pointing at nothing |
| Integrity | DB CHECK on sha256(bytes); append-only privileges; hash re-verified on every read | Same hash check works unchanged; object lock (compliance mode) adds tamper-resistance against an operator with storage credentials |
| Tamper-resistance against a DBA / superuser | **Weaker.** A superuser can alter rows or the constraint. The hash check still detects a changed file only if the stored hash was not changed too | **Stronger** when object lock is used: not even the account owner can overwrite before the lock expires. This is the real advantage of object storage |
| Backup and restore | One consistent backup/PITR covers the report, the approval, the audit log and the bytes | Backups must be coordinated: a point-in-time database restore does not restore objects to the same instant; versioning and lifecycle rules must match |
| Retention and erasure | Tombstone today (bytes stay). Physical erasure, if ever required, is a controlled DELETE by a privileged role | Compliance-mode object lock **prevents early deletion** by design. If a legal or privacy rule ever requires erasure before the lock ends, it cannot be done. Governance mode can, but then it is not immutable against the account owner |
| Operations | Nothing new: it is the database the service already needs | A new component with its own credentials, network path, availability, key management, monitoring and cost; the compose stack and the hospital deployment have none today |
| Database size, backup time, replication | The table grows the database, base backups and WAL; PDFs are incompressible, so every signed report adds about 0.3 to 1 MB to each backup and to each replica | Keeps the database small and backups fast; object storage scales cheaply |
| Query and memory cost | psycopg reads a `bytea` fully into memory; at 0.3 to 1 MB per report this is harmless | Streamed from the store; irrelevant at this size |
| Reach beyond the service | Only through the service | Can be shared with other systems, which is also an extra exposure surface for patient data |

## 4. Assessment

* **At the sizes measured here, PostgreSQL `bytea` is adequate**, and it is the only option that keeps the sign-off atomic with its
  bytes and keeps restore consistent without new infrastructure. Reaching tens of gigabytes would take on the order of tens of
  thousands of signed reports.
* **The one thing object storage would give that the current design lacks is protection against a database superuser** (and a way to
  keep very large volumes out of the backups). Whether that matters depends on the hospital's threat model for its own DBAs, which is
  a governance question, not a code one. The current design already detects tampering by anyone who cannot also rewrite the stored
  hash; a determined superuser who rewrites both is the case it does not cover.
* **Object lock and erasure pull in opposite directions.** If the hospital's retention or privacy rules may require deleting a signed
  report before a fixed lock period ends, compliance-mode immutability is the wrong tool.
* The decision is **reversible later at low cost** because the integrity anchor (the hashes) is independent of storage: bytes could be
  moved to an object store and the row keep only the key and the hashes, with the same verification on read. That is a future
  migration, not something to build speculatively.

## 5. Recommendation (not implemented)

1. Keep PostgreSQL `bytea` for now. No change to the storage architecture.
2. Cheap tuning to consider, as a small future migration if you agree (it is not part of 0019 and was not applied): set the three
   `bytea` columns to `STORAGE EXTERNAL` so PostgreSQL stops spending CPU trying to compress incompressible PDFs. This is general
   PostgreSQL behaviour and has not been benchmarked here.
3. Decide the two governance questions that actually determine the answer: (a) must the design resist a database superuser; (b) may a
   signed report ever have to be erased before its retention ends.
4. Revisit if any of these happen: volume reaches tens of gigabytes of reports, backup windows or replica lag become a problem, or the
   hospital requires write-once storage for signed records. If so, the likely design is: object written first with a content-addressed key
   and object lock, then the row with key and hashes in one transaction, a reconciler for orphans, and the same hash check on read.

## 6. Not established

No benchmark of read or write latency under load; no measurement of real hospital report sizes; no trial of any object store; no
confirmation of the hospital's retention, erasure or DBA-trust requirements; no cost model. The figures in section 2 come from one
3-variant sample report and the growth lines are arithmetic on it.
