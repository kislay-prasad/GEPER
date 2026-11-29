"""
clinical/migrate.py
───────────────────
THE MIGRATION MECHANISM. Ordered migration identity, an authoritative
applied-state history that lives IN the database, no silent re-application,
serialised concurrent execution, and a verdict `/readyz` can act on.

WHY A RUNNER IN THIS REPOSITORY AND NOT A LIBRARY -- justified from what is
actually here, not from habit:

  * There is no ORM. `clinical/schema.sql` is raw DDL and the only `.sql`
    file in the tree; `clinical/data_access.py` writes SQL strings through
    psycopg directly. Alembic -- the obvious candidate -- is an extension of
    SQLAlchemy and carries SQLAlchemy with it. Adopting it would add a large
    dependency to `clinical/requirements.txt` (which `.github/workflows/
    pytest.yml` installs wholesale for the clinical job) to gain autogenerate,
    a feature that needs a `MetaData` this repository does not have and will
    not have. Every migration would be `op.execute("<raw sql>")`. The
    dependency buys the version table and the runner and nothing else.
  * And its version table is the wrong shape for what was asked. Alembic's
    `alembic_version` holds ONE row -- the current revision string. The
    requirement here is an authoritative applied-state HISTORY: which
    versions ran, when, as whom, over which bytes. That is a table alembic
    does not keep, so a library adoption would still need this one.
  * `clinical/bootstrap.py` already is the deployment entry point: an
    argparse CLI, an administrative DSN read from `CLINICAL_BOOTSTRAP_DSN`,
    psycopg with `autocommit=False`, one transaction. This module reuses all
    four rather than inventing a second database abstraction beside it.

NO NEW DEPENDENCY IS ADDED BY THIS MODULE. It imports psycopg, which
`clinical/requirements.txt` already declares, and nothing else outside the
standard library.

FORWARD-ONLY, AND THAT IS A DECISION RATHER THAN AN OMISSION. Nothing in this
deployment model asks for reversal: there is no blue-green manifest, no
replica count, no orchestrator config and no deploy script anywhere in the
tree, so there is no automated roll-back to unwind a migration for. Against
that, the schema's governing ruling is append-only and no-delete -- twelve
REVOKE statements and the D0b ruling "NOTHING DELETES" -- and a mechanism
that can run DROP COLUMN and DROP TABLE on a clinical database is a mechanism
that can be pointed at the wrong one. Roll FORWARD: a mistake becomes a new
migration with a higher number, which leaves a history row where an undo
would leave nothing. If a deployment model that requires rollback ever turns
up, this decision is the thing to revisit, and it is written down here so it
can be.

THE ONE THING THAT MAKES THIS SAFE RATHER THAN MERELY CONVENIENT. A fresh
database is created from `clinical/schema.sql` (which stamps the history in
the same transaction); an existing database is upgraded by the migrations.
Two paths to one state, and nothing in a migration runner compares them --
so they drift apart silently and every test still passes. The comparison is
`clinical/tests/test_w126m_schema_equivalence.py`, which builds one database
each way and diffs the CATALOGS. It is the centrepiece of this mechanism and
it is not optional: adding a migration without the matching edit to
`schema.sql` fails it.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import os
import pathlib
import random
import re
import sys
import time
from typing import Dict, Optional, Sequence, Tuple

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parent / "migrations"

HISTORY_TABLE = "schema_migrations"

# The version at which `clinical/migrations/0002_baseline.sql` sits -- a frozen
# byte copy of `clinical/schema.sql` as it stood at 86522c4, before this
# mechanism existed. It is the ONLY migration that may be stamped without
# being executed, and only by `adopt_existing`, and only on a database that
# demonstrably already holds it. See adopt_existing's docstring.
BASELINE_VERSION = 2

# The table whose presence separates "Postgres is up" from "this is the
# clinical database" -- the same probe `clinical/app.py` has used since it was
# written. It is RESTATED here rather than imported from there, deliberately:
# app.py imports THIS module for its readiness verdict, so importing back
# would be a cycle, and a migration CLI that has to construct a FastAPI
# application and mount four routers before it can read a table name is a
# worse trade than one duplicated string. The duplication is pinned by
# test_w126m_migration_mechanism.py::test_the_sentinel_table_matches_the_service,
# which fails if the two ever disagree.
SENTINEL_TABLE = "sessions"

# Only ONE process may apply migrations to a database at a time. The image
# ships `ENTRYPOINT ["python", "-m", "uvicorn"]` with an overridable CMD whose
# own comment names `--workers`, so more than one process against one database
# is an expected deployment, not a hypothetical.
#
# A Postgres ADVISORY lock, not a row lock and not a table. Since 2026-11 it is taken as a TRANSACTION-scoped lock
# (`pg_advisory_xact_lock`) inside each migration's own transaction (see `_take_xact_lock` for why: a session lock
# is not safe behind a transaction pooler). The legacy session-level helpers `_acquire`/`_release` remain, used by
# tests as a lock holder; the two kinds conflict on this key. Derived rather than
# picked so the derivation is checkable -- the first 8 bytes of
# SHA-256("clinical.schema_migrations") read as a signed 64-bit integer, which
# is what pg_advisory_lock takes. Pinned by
# test_w126m_migration_mechanism.py::test_the_advisory_lock_key_is_pinned so a
# rename of that string cannot silently move the lock and let two runners
# through.
ADVISORY_LOCK_KEY = int.from_bytes(hashlib.sha256(b"clinical.schema_migrations").digest()[:8], "big", signed=True)

# How long a second runner waits for the first before giving up. It bounds the
# wait; it does not shorten it to a race. MEASURED, not assumed (PostgreSQL 16,
# 2026-09-17): `lock_timeout` DOES apply to advisory-lock waits -- a blocked
# `pg_advisory_lock` raises psycopg.errors.LockNotAvailable, SQLSTATE 55P03,
# at the timeout. Without the timeout a runner queued behind a forgotten open
# transaction waits for ever with nothing in its output saying so.
DEFAULT_LOCK_TIMEOUT = "30s"

# REMEDIATION OF THE LOCK-QUEUE CONVOY (2026-11, found by measurement, not by reading).
#
# `DEFAULT_LOCK_TIMEOUT` above also used to be the wait for every TABLE lock a migration's DDL needs, because the
# session setting made by `_acquire` applied to them too. An `ALTER TABLE ... ADD CONSTRAINT` needs a lock that
# conflicts with an open write transaction, and while it WAITS, every NEW writer queues behind it (PostgreSQL grants
# locks in queue order). MEASURED on PostgreSQL 16.15: with one uncommitted writer on `orders`, three new writers each
# stalled for the whole of the migration's wait. At 30 s that is a 30 s write outage on a hot table, and raising or
# lowering the number only changes how long the stall is, not that it exists.
#
# THE STRATEGY, which keeps the exposure short and bounded instead of long and hopeful:
#   * each migration's TABLE locks get their own short timeout, set LOCAL to that migration's transaction
#     (`ddl_lock_timeout`, 5 s). Writers queued behind a waiting migration are released after at most that long;
#   * a migration that times out on a lock (SQLSTATE 55P03) has rolled back COMPLETELY (one migration, one
#     transaction, history row inside it), so retrying it is exactly as safe as running it the first time. It is retried
#     up to `ddl_lock_attempts` times with a jittered, growing pause between attempts, during which NOTHING is queued;
#   * when every attempt fails the runner raises `MigrationLockContention` naming the cause (open transactions: pid,
#     role, state and AGE, never their query text, which can carry patient data), and states that nothing was applied by
#     that migration and that repeating the command is safe;
#   * the advisory-lock wait (another RUNNER) keeps its own, longer `lock_timeout`.
# Only 55P03 is retried. Every other error, including a migration's own RAISE, propagates on the first attempt.
# SQLSTATEs that mean "this attempt rolled back COMPLETELY because of lock contention, nothing was applied": lock_not_available
# (the table-lock wait expired) and deadlock_detected (PostgreSQL chose this transaction as the victim). Both are safe to retry
# for the same reason: one migration is one transaction, so a victim leaves nothing behind.
RETRYABLE_SQLSTATES = frozenset({"55P03", "40P01"})
DEFAULT_DDL_LOCK_TIMEOUT = "5s"
DEFAULT_DDL_LOCK_ATTEMPTS = 5

_FILENAME = re.compile(r"^(\d{4})_([a-z0-9][a-z0-9_]*)\.sql$")

# EVERY MIGRATION MUST STATE AT LEAST ONE CHECKABLE POST-CONDITION -- what
# must be TRUE OF THE CATALOG once it has run. A migration states it in its own
# header:
#
#     -- MIGRATION-ASSERT: to_regclass('schema_migrations') IS NOT NULL
#
# or in `_GENERATION_INVARIANTS` below, keyed by (version, name), for a
# migration whose bytes are frozen. EITHER CHANNEL SATISFIES THE RULE, and
# `post_conditions()` is the single place that reads both: today
# `0001_schema_migrations` declares only in its header and holds no map entry,
# which is correct and must stay legal, while `0002_baseline`'s strongest
# post-conditions can only live in the map because its bytes are frozen by the
# `schema.sql` stamp. A rule keyed on either channel ALONE would reject one of
# those two legitimate migrations.
#
# A MIGRATION THAT DECLARES NOTHING IN EITHER CHANNEL IS REFUSED. That is a
# HUMAN RULING (2026-09-19) and it reverses what this block used to say -- it
# said "a migration MAY state", and w151 recorded the contradiction rather than
# guessing past it.
#
# WHY THE RULING IS THE RIGHT SHAPE FOR THIS MECHANISM. Post-conditions are the
# answer to the sharpest failure this module can have: the history says a
# version is applied and the database does not have the thing that version was
# for. A history row is a CLAIM; the post-condition is the MEASUREMENT, read
# from pg_catalog, and `inspect_state` re-evaluates every applied migration's
# post-conditions on every call -- so `/readyz` reports a database whose
# history lies as NOT ready rather than as ready. A migration that declares
# nothing has nothing to re-evaluate, so for that version "ok" degrades to
# "a row exists", which is the precise failure this mechanism was built to end.
# MEASURED, not argued: a fifth migration declaring nothing was applied to a
# scratch database, its table was dropped, and `inspect_state` still answered
# ok=True at current_version=5. The same vandalism against the same migration
# carrying ONE header line is caught as `schema_drift` naming the object.
_ASSERT = re.compile(r"^--\s*MIGRATION-ASSERT:\s*(.+?)\s*$", re.MULTILINE)


# ─── GENERATION INVARIANTS ──────────────────────────────────────────────────
#
# WHY THESE EXIST AT ALL, AND WHY THEY ARE NOT IN THE MIGRATION FILE.
#
# Every `MIGRATION-ASSERT` line in `migrations/0002_baseline.sql` is a bare
# `to_regclass('<table>') IS NOT NULL` probe, and that vocabulary is
# STRUCTURALLY INCAPABLE of separating this schema generation from the one
# before it: every security change in this stack is a COLUMN ADDED TO A TABLE
# THAT ALREADY EXISTED. `exception_events` exists in both generations; only
# `exception_events.org_id` -- the tenant-isolation column -- does not.
# Measured, not assumed: a database built from `7b034e5:clinical/schema.sql`
# (blob da97f847), the real pre-security schema, satisfies all five of the
# baseline's own post-conditions, so `adopt_existing` stamped it as the
# baseline and `/readyz` then answered 200 ready on a database with no
# tenant-isolation column and no patient credential table.
#
# THE INVARIANTS LIVE HERE AND NOT IN THE MIGRATION FILE, DELIBERATELY.
# `0002_baseline.sql` is frozen and `checksum_of` hashes the WHOLE file,
# comments included; its checksum is the value `clinical/schema.sql`'s
# stamping INSERT records. Adding assertion comments to it would change that
# checksum, break the stamp, force a `schema.sql` edit, and make every
# already-adopted database raise MigrationChecksumMismatch. The cost of
# keeping them here instead is that the post-conditions of a migration are no
# longer all in one file: a migration whose post-conditions must be stronger
# than its own header can carry adds them to this table as well. That cost is
# paid knowingly and the non-vacuity test below pins it.
#
# WHAT IS NOT OPTIONAL IS DECLARING SOMEWHERE. Since the 2026-09-19 ruling a
# migration must declare at least one post-condition in ONE of the two
# channels, and `_refuse_undeclared` enforces it. This table is one of the two,
# not the mandatory one: a migration whose header carries a MIGRATION-ASSERT
# line and which needs nothing stronger has no business here, and
# `0001_schema_migrations` is exactly that migration.
#
# KEYED BY (version, name), NOT BY VERSION ALONE: the test suite discovers
# throwaway migration sets from tmp_path that also number their files 0001 and
# 0002, and those must not inherit the real baseline's invariants.


@dataclasses.dataclass(frozen=True)
class CatalogInvariant:
    """
    ONE FACT ABOUT THE CATALOG, with the words to say what it was.

    `expression` is a boolean SQL expression evaluated exactly the way a
    `MIGRATION-ASSERT` line is -- same `_failed_assertions` loop, same
    inside-the-transaction timing, same refuse-and-roll-back path. What is new
    is the VOCABULARY: `kind` is "column" or "constraint" or "table", and
    only the first two can see the change this stack actually makes.

    Read from `pg_catalog`, NOT from `information_schema`.
    `information_schema.columns` is privilege-filtered -- it shows a role only
    the columns of relations that role has some privilege on -- and `/readyz`
    evaluates these as `clinical_app`, which is deliberately denied privileges
    on parts of this schema. A privilege-filtered answer would report a
    present column as absent and fail readiness for the wrong reason.
    `pg_attribute`/`pg_constraint` are readable by every role.
    """

    kind: str
    description: str
    expression: str


def _table_invariant(table: str) -> CatalogInvariant:
    """A relation exists AND is an ordinary table. Weakest of the three: use
    it only alongside a column or constraint invariant."""
    return CatalogInvariant(
        kind="table",
        description=f"table {table!r} exists",
        expression=(f"EXISTS (SELECT 1 FROM pg_class WHERE oid = to_regclass('{table}') AND relkind = 'r')"),
    )


def _column_invariant(table: str, column: str) -> CatalogInvariant:
    """
    A COLUMN exists on a table. `to_regclass` rather than a literal schema
    name so this follows the same `search_path` every other probe in this
    module follows; an absent table makes `attrelid = NULL`, which matches no
    row, so the invariant is false rather than an error.
    """
    return CatalogInvariant(
        kind="column",
        description=f"column {table}.{column} exists",
        expression=(
            "EXISTS (SELECT 1 FROM pg_attribute "
            f"WHERE attrelid = to_regclass('{table}') AND attname = '{column}' "
            "AND attnum > 0 AND NOT attisdropped)"
        ),
    )


def _constraint_invariant(table: str, constraint: str, contype: str = "f") -> CatalogInvariant:
    """A named CONSTRAINT of a given type exists on a table. Stronger than a
    column probe: a column can be added back by hand, a composite foreign key
    cannot be satisfied by a database whose rows do not support it."""
    return CatalogInvariant(
        kind="constraint",
        description=f"constraint {constraint!r} on {table} exists",
        expression=(
            "EXISTS (SELECT 1 FROM pg_constraint "
            f"WHERE conrelid = to_regclass('{table}') AND conname = '{constraint}' "
            f"AND contype = '{contype}')"
        ),
    )


# What separates the baseline generation from every earlier one. Each line is
# a real change made by a real wave, chosen because a database of the earlier
# generation DEMONSTRABLY lacks it -- verified by building both schemas and
# diffing pg_catalog, not by reading a changelog:
#
#   exception_events.org_id + the composite FK  -- w129b tenant isolation
#   reviewer_claims.report_id + fk_claim_report -- a claim belongs to a report
#   users.registration_number                   -- clinician identity
#   patient_logins / patient_sessions           -- w130 patient credentials
#
# NOTE WHAT IS DELIBERATELY ABSENT: `exception_events.amends_event_id`. It
# belongs to w126, which is HELD and NOT merged, so it is not in this
# baseline. Asserting it -- as one audit proposed -- would reject a genuinely
# current database, which is the opposite defect.
BASELINE_GENERATION_INVARIANTS: Tuple[CatalogInvariant, ...] = (
    _column_invariant("exception_events", "org_id"),
    _constraint_invariant("exception_events", "exception_events_org_exception_fk"),
    _column_invariant("reviewer_claims", "report_id"),
    _constraint_invariant("reviewer_claims", "fk_claim_report"),
    _column_invariant("users", "registration_number"),
    _table_invariant("patient_logins"),
    _column_invariant("patient_logins", "password_hash"),
    _table_invariant("patient_sessions"),
    _column_invariant("patient_sessions", "patient_id"),
)

# What separates the RETRACTION generation (migration 0003) from the baseline
# one. Same rule as above and the same evidence: MEASURED by building a
# database each way and diffing pg_catalog, not by reading the migration file.
#
# THE MEASURED DIFF, before -> after. Two real databases on PostgreSQL 16, one
# with `0002_baseline.sql` applied and one with `0002` then `0003`, diffed row
# by row across pg_class, pg_attribute, pg_constraint, pg_trigger, pg_proc and
# the two privilege views (2026-09-18):
#
#   +2  pg_class relkind 'r'   report_retractions, retraction_notifications
#                              (28 -> 30)
#   +7  pg_class relkind 'i'   the two named indexes --
#                              idx_retraction_org_report and
#                              idx_retraction_notification_org_retraction --
#                              plus the five Postgres builds for the two
#                              primary keys and the three UNIQUE constraints
#                              (84 -> 91)
#   +20 pg_attribute rows      the two tables' own columns, 10 each
#                              (273 -> 293)
#   +17 pg_constraint rows     report_retractions: 4 FK, 3 CHECK, 1 PK,
#                              1 UNIQUE. retraction_notifications: 3 FK,
#                              2 CHECK, 1 PK, 2 UNIQUE. (137 -> 154)
#   +6  role_table_grants      clinical_app SELECT/INSERT on both tables,
#       rows for the two        clinical_retention SELECT on both -- from the
#       granted roles           six privilege statements. (+72 column_privilege
#                               rows, of which 4 are the column-scoped
#                               tombstone UPDATE ruling E8 asks for.)
#    0 pg_trigger rows         (3 -> 3)
#    0 pg_proc rows            (37 -> 37)
#    0 rows REMOVED in any section, and no definition changed -- which is the
#      measurement "additive" actually means here.
#
# WHAT IS CHOSEN OUT OF THAT DIFF, AND WHY NOT ALL OF IT. A generation
# invariant is evaluated on EVERY `/readyz`, so it is a cost per request and
# the list is a sample, not a census. Three probes per table, one of each
# strength, in the order that makes the next meaningful:
#
#   * the TABLE probe alone is the one a pre-security database defeated in
#     w143 -- a name can exist in an older generation. It is here only to make
#     the two below readable when they fail.
#   * a COLUMN that a hand-rebuilt table would have to know about:
#     `report_retractions.retracted_from_state` (human ruling E1, the stored
#     rather than inferred state) and `retraction_notifications.status`
#     (ruling E6's one-value debt vocabulary).
#   * a named COMPOSITE FOREIGN KEY, which is the strongest of the three: it
#     cannot exist unless `reports (org_id, id)` and
#     `report_retractions (org_id, id)` carry the composite unique keys the
#     tenant-isolation generation introduced. A database that merely has two
#     tables of the right names cannot satisfy it.
#
# DELIBERATELY ABSENT: anything from the rest of the held stack. `w122`'s
# `retract_report` verb, `w123`'s reader matcher and `w124`'s report-builder
# changes are NOT in this repository, and an invariant asserting a column they
# would add would reject a database that is correctly at this generation --
# the same defect, in the other direction, that the baseline list avoids by
# not asserting `exception_events.amends_event_id`.
RETRACTION_GENERATION_INVARIANTS: Tuple[CatalogInvariant, ...] = (
    _table_invariant("report_retractions"),
    _column_invariant("report_retractions", "retracted_from_state"),
    _constraint_invariant("report_retractions", "fk_retraction_report"),
    _table_invariant("retraction_notifications"),
    _column_invariant("retraction_notifications", "status"),
    _constraint_invariant("retraction_notifications", "fk_retraction_notification_retraction"),
)

# What separates the AMENDMENT generation (migration 0004) from the retraction
# one. Same rule and the same evidence: MEASURED by building a database each
# way and diffing pg_catalog, not by reading the migration file.
#
# THE MEASURED DIFF, before -> after. Two real databases on PostgreSQL 16.15,
# one with 0001+0002+0003 applied and one with 0001+0002+0003+0004, diffed row
# by row across pg_class, pg_attribute, pg_constraint, pg_trigger, pg_proc and
# the two privilege views (2026-09-18):
#
#    0 pg_class relkind 'r'   no new table (31 -> 31). 0004 alters one.
#   +1 pg_class relkind 'i'   exception_events_org_event_unique, the index
#                             PostgreSQL builds for the UNIQUE constraint
#                             (92 -> 93)
#   +1 pg_attribute row       exception_events.amends_event_id, uuid,
#                             attnotnull = false (298 -> 299)
#   +2 pg_constraint rows     exception_events_org_event_unique (contype 'u',
#                             UNIQUE (org_id, id)) and
#                             exception_events_amends_event_fk (contype 'f',
#                             FOREIGN KEY (amends_event_id, org_id) REFERENCES
#                             exception_events(id, org_id))  (155 -> 157)
#    0 pg_trigger rows        (3 -> 3)
#    0 pg_proc rows           (37 -> 37)
#    0 role_table_grants      (95 -> 95) -- 0004 contains NO privilege
#                             statement at all.
#   +3 column_privileges      clinical_app SELECT/INSERT/UPDATE on the new
#                             column (948 -> 951). NOT a grant this file makes:
#                             PostgreSQL expands the PRE-EXISTING table-level
#                             `GRANT SELECT, INSERT, UPDATE ... ON ...
#                             exception_events ... TO clinical_app` to every
#                             column of the table. Recorded because it is a
#                             surprise, not because it is new: that table-level
#                             UPDATE predates this wave and is unchanged by it.
#    0 rows REMOVED in any section, and no definition changed -- which is the
#      measurement "additive" actually means here.
#
# WHAT IS CHOSEN OUT OF THAT DIFF. Two probes, and NOT a table probe: unlike
# 0003, this migration creates no table, so `exception_events` existing says
# nothing -- it exists in every generation back to the pre-security one, which
# is exactly the trap w143 measured. The column is the weaker of the two and
# the composite foreign key is the strong one:
#
#   * the COLUMN `exception_events.amends_event_id` -- a fact a database at the
#     retraction generation demonstrably lacks.
#   * the named COMPOSITE SELF-FOREIGN KEY
#     `exception_events_amends_event_fk`, which is the point of the whole
#     migration and cannot exist unless `exception_events` ALSO carries
#     `exception_events_org_event_unique UNIQUE (org_id, id)`. That is why the
#     unique key is not separately probed here and its absence is still caught:
#     PostgreSQL refuses to create the foreign key without it (SQLSTATE 42830),
#     so the constraint invariant covers both objects. The wrong version that
#     adds the unique key and leaves the FK single-column -- where the
#     catalogue LOOKS right -- is caught because a single-column self-FK on
#     `(amends_event_id)` is a DIFFERENT constraint definition under the same
#     name, and `test_w149_migration_0004_amendment.py` asserts the definition,
#     not just the name.
#
# DELIBERATELY ABSENT: `'amend_resolution'` in the action CHECK, and the CHECK
# tying the action to the column. Those are the held branch's VOCABULARY, they
# are not in migration 0004 (widening an inline CHECK is DROP-then-ADD, which
# is destructive), and an invariant asserting them would reject a database that
# is correctly at this generation -- the same defect, in the other direction,
# that the baseline list avoids by not asserting `amends_event_id` itself.
#
# STILL ABSENT AFTER w161, AND FOR THE SAME REASON RATHER THAN BY OVERSIGHT.
# Migration 0005 (`exception_amendment_vocabulary`) has since widened the CHECK
# to admit `'amend_resolution'`. That does NOT belong in 0004's list: a
# database stopped at version 4 is CORRECTLY at version 4 and has the
# three-verb vocabulary, and an invariant here would report it as drifted.
# 0005 carries its own post-condition, in its own header, where it reads the
# constraint DEFINITION out of `pg_constraint` -- which is why this table gains
# no `(5, ...)` entry: a migration whose header can state its strongest
# post-condition has no business here, exactly as the block above says.
AMENDMENT_GENERATION_INVARIANTS: Tuple[CatalogInvariant, ...] = (
    _column_invariant("exception_events", "amends_event_id"),
    _constraint_invariant("exception_events", "exception_events_amends_event_fk"),
)

_GENERATION_INVARIANTS: Dict[Tuple[int, str], Tuple[CatalogInvariant, ...]] = {
    (BASELINE_VERSION, "baseline"): BASELINE_GENERATION_INVARIANTS,
    (3, "report_retraction"): RETRACTION_GENERATION_INVARIANTS,
    (4, "exception_amendment"): AMENDMENT_GENERATION_INVARIANTS,
}


def generation_invariants(migration: "Migration") -> Tuple[CatalogInvariant, ...]:
    """The invariants that apply to this migration, or none."""
    return _GENERATION_INVARIANTS.get((migration.version, migration.name), ())


# The `kind` a MIGRATION-ASSERT header line gets once it is lifted into a
# `CatalogInvariant`. It is deliberately NOT "table"/"column"/"constraint":
# those three say what a probe can SEE, and a header line is an arbitrary
# boolean expression whose strength this module cannot know.
ASSERT_KIND = "assert"


def post_conditions(migration: "Migration") -> Tuple[CatalogInvariant, ...]:
    """
    EVERY checkable post-condition this migration declares, BOTH CHANNELS, as
    ONE tuple -- and it is the same tuple `_failed_assertions` evaluates and
    `_refuse_undeclared` counts.

    THAT SHARING IS THE POINT AND NOT A TIDY-UP. The refusal and the evaluation
    must not be able to disagree about what "declared" means. Two independent
    readers is how a migration ends up with a post-condition that is
    syntactically present and never evaluated: the counter sees one, the
    evaluator iterates a different list and sees none, the migration passes the
    refusal, and readiness measures nothing -- the original defect wearing a
    declaration. Counting exactly what the evaluator will iterate makes that
    state unrepresentable rather than merely untested.

    A header line becomes a `CatalogInvariant` whose `description` IS its
    expression, which is how `_failed_assertions` has always reported these --
    so the detail text of `schema_drift` is unchanged by the unification.
    """
    from_header = tuple(
        CatalogInvariant(kind=ASSERT_KIND, description=expression, expression=expression)
        for expression in migration.assertions
    )
    return from_header + generation_invariants(migration)


def undeclared(migrations: Sequence["Migration"]) -> Tuple[str, ...]:
    """Which of these migrations declare no post-condition in EITHER channel."""
    return tuple(f"{m.version:04d}_{m.name}" for m in migrations if not post_conditions(m))


def _undeclared_detail(names: Sequence[str]) -> str:
    return (
        "migration(s) "
        + ", ".join(names)
        + " declare no catalog post-condition: no `-- MIGRATION-ASSERT:` line in the file "
        "and no entry in clinical/migrate.py's generation-invariant table. There is "
        "nothing for this runner to measure against the database for them, so a history "
        "row claiming they are applied cannot be checked and readiness would report "
        "'ok' on the strength of that row alone. EVERY migration must declare at least "
        "one checkable post-condition."
    )


def _refuse_undeclared(migrations: Sequence["Migration"]) -> None:
    """
    THE RULING, AS A REFUSAL. Raised by `migrate` and `adopt_existing` BEFORE
    the advisory lock is taken and before any DDL runs, so a set containing an
    undeclared migration applies nothing at all rather than applying part of
    itself and failing verification afterwards.
    """
    names = undeclared(migrations)
    if names:
        raise MigrationNotVerifiable(_undeclared_detail(names) + " Nothing was applied.")


class MigrationError(Exception):
    """Base for every refusal this module makes."""


class MigrationSetError(MigrationError):
    """The migration files on disk are not a usable ordered set."""


class MigrationStateError(MigrationError):
    """The database is not in a state this operation can act on."""


class MigrationLockUnavailable(MigrationError):
    """Another process is migrating this database."""


class MigrationLockContention(MigrationError):
    """A migration could not get its table locks within the bounded wait, on every attempt. It applied nothing."""


class MigrationChecksumMismatch(MigrationError):
    """An already-applied migration file has been edited since it ran."""


class MigrationNotVerifiable(MigrationError):
    """
    A migration cannot be checked against a database: it declares no
    post-condition at all, or it declares one this database cannot evaluate.

    HUMAN RULING, 2026-09-19 -- "every migration must declare at least one
    checkable post-condition; a migration declaring zero is not allowed". It is
    its own class rather than a `MigrationSetError` because the set may be
    perfectly well formed -- correctly named, correctly ordered, no duplicate
    version -- and still be unverifiable, and an operator has to be able to
    tell "your filenames are wrong" from "your migration cannot be checked".
    """


@dataclasses.dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: pathlib.Path
    sql: str
    checksum: str
    assertions: Tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class AppliedMigration:
    version: int
    name: str
    checksum: str


@dataclasses.dataclass(frozen=True)
class MigrationState:
    """The verdict. `ok` is the only field a caller should branch on."""

    ok: bool
    reason: Optional[str]
    detail: Optional[str]
    applied: Tuple[int, ...]
    pending: Tuple[int, ...]
    current_version: Optional[int]


def checksum_of(data: bytes) -> str:
    """
    SHA-256 over the file's bytes with line endings NORMALISED to LF first.

    The normalisation is not cosmetic and it is measured, not assumed: this
    repository sets `core.autocrlf=true` and `.gitattributes` pins `eol=lf`
    for `*.sh` ONLY, so the same committed `.sql` blob is checked out with
    CRLF on Windows (108381 bytes for the baseline) and LF on the Linux CI
    container (106386 bytes). A checksum over raw bytes would therefore be a
    different number on the two machines, and the stamp `schema.sql` carries
    would match on exactly one of them -- a failure that cannot reproduce
    locally, which is the worst kind.
    """
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def discover(directory: Optional[pathlib.Path] = None) -> Tuple[Migration, ...]:
    """
    The ordered migration set, read off the filenames.

    ORDER COMES FROM THE INTEGER, NOT FROM THE STRING. `sorted()` on filenames
    puts `0010_x.sql` before `0009_x.sql` the day the set passes nine, and the
    resulting wrong order is silent -- every file still runs, every history
    row still appears, and the schema is wrong. The version is parsed out of
    the name and sorted as a number.

    A FILE THAT DOES NOT MATCH THE PATTERN IS A REFUSAL, NOT A SKIP. A runner
    that ignores what it does not recognise turns a typo (`002_thing.sql`,
    `0003-thing.sql`, an editor's `.sql.bak`) into a migration that never runs
    and never says so. Two files claiming one version is likewise refused
    rather than resolved: there is no correct way to pick.
    """
    directory = pathlib.Path(directory) if directory is not None else MIGRATIONS_DIR
    if not directory.is_dir():
        raise MigrationSetError(f"migration directory does not exist: {directory}")

    seen: Dict[int, pathlib.Path] = {}
    found = []
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        match = _FILENAME.match(path.name)
        if match is None:
            raise MigrationSetError(
                f"{path.name!r} is in {directory} but is not a migration: a migration is "
                "named NNNN_lower_snake_name.sql (four digits). Refusing to guess -- a "
                "runner that skips what it does not recognise turns a typo into a "
                "migration that never runs."
            )
        version = int(match.group(1))
        if version in seen:
            raise MigrationSetError(
                f"two files claim migration version {version}: {seen[version].name} and "
                f"{path.name}. There is no correct order for these; fix the names."
            )
        seen[version] = path
        raw = path.read_bytes()
        # read_text, NOT raw.decode(): text mode applies universal-newline
        # translation, so a CRLF checkout sends LF -- which is exactly what
        # `clinical/bootstrap.py::apply_schema` and every test fixture have
        # always done with schema.sql. It matters far more than it looks, and
        # it was MEASURED by the equivalence proof rather than reasoned:
        # Postgres stores a PL/pgSQL function's SOURCE TEXT verbatim, so the
        # same CREATE FUNCTION sent with CRLF and with LF yields two
        # `pg_get_functiondef` outputs that differ on every line. A database
        # built from schema.sql and one built from these migrations would then
        # hold literally different `enforce_content_immutability` functions --
        # on Windows only, invisibly, with every other test still green.
        # `checksum_of` hashes the RAW bytes and normalises separately, so
        # identity and content never disagree.
        text = path.read_text(encoding="utf-8")
        found.append(
            Migration(
                version=version,
                name=match.group(2),
                path=path,
                sql=text,
                checksum=checksum_of(raw),
                assertions=tuple(_ASSERT.findall(text)),
            )
        )
    if not found:
        raise MigrationSetError(f"no migrations found in {directory}")
    return tuple(sorted(found, key=lambda m: m.version))


def history_table_exists(connection) -> bool:
    with connection.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (HISTORY_TABLE,))
        row = cur.fetchone()
    return row is not None and row[0] is not None


def schema_is_present(connection) -> bool:
    """Does this database already hold the clinical schema? Same probe
    `/readyz` has always used, for the same reason."""
    with connection.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (SENTINEL_TABLE,))
        row = cur.fetchone()
    return row is not None and row[0] is not None


def read_history(connection) -> Tuple[AppliedMigration, ...]:
    """Every applied migration, in version order, READ FROM THE DATABASE."""
    with connection.cursor() as cur:
        cur.execute(f"SELECT version, name, checksum FROM {HISTORY_TABLE} ORDER BY version")
        rows = cur.fetchall()
    return tuple(AppliedMigration(version=r[0], name=r[1], checksum=r[2]) for r in rows)


# The savepoint `_evaluate` evaluates each post-condition inside. One constant
# name, re-used: RELEASE and ROLLBACK TO both act on the most recent savepoint
# of that name, and the evaluations are strictly sequential.
_ASSERT_SAVEPOINT = "clinical_migrate_post_condition"


def _evaluate(connection, expression: str) -> bool:
    """
    Evaluate ONE post-condition, and never let a bad one poison the caller's
    transaction.

    A DECLARED POST-CONDITION CAN ITSELF BE WRONG -- a typo, a function that
    does not exist, a catalog view renamed between major versions. Without the
    savepoint that error aborts the whole transaction, and the damage lands
    somewhere other than the cause: `adopt_existing` evaluates these INSIDE the
    transaction it is about to commit, so one malformed header line would
    surface as an InFailedSqlTransaction from its `commit()`, and `/readyz`
    -- which reports the exception TYPE and never its text (clinical/app.py) --
    would answer `schema_state_unreadable` naming a class and nothing else.
    With the savepoint the failure is caught where it happened and named:
    which migration, which expression.

    THE SAVEPOINT ONLY WHERE THERE IS A TRANSACTION TO PROTECT. Under
    autocommit each statement stands alone, so there is nothing to poison --
    and `SAVEPOINT` outside a transaction block is itself an error (25P01),
    which would turn this guard into the failure it exists to prevent.
    """
    nested = not bool(getattr(connection, "autocommit", False))
    with connection.cursor() as cur:
        if nested:
            cur.execute(f"SAVEPOINT {_ASSERT_SAVEPOINT}")
        try:
            cur.execute(f"SELECT ({expression})")  # noqa: S608 -- from the repo's own files
            row = cur.fetchone()
        except Exception as exc:  # noqa: BLE001 -- re-raised as a domain error below
            if nested:
                cur.execute(f"ROLLBACK TO SAVEPOINT {_ASSERT_SAVEPOINT}")
            raise MigrationNotVerifiable(
                f"the post-condition {expression!r} cannot be evaluated against this "
                f"database: {type(exc).__name__}. A post-condition that does not run is "
                "not a post-condition -- it is a declaration that satisfies the "
                "declare-something rule and measures nothing. Fix the expression."
            ) from exc
        if nested:
            cur.execute(f"RELEASE SAVEPOINT {_ASSERT_SAVEPOINT}")
    return bool(row and row[0] is True)


# ─── SUPERSEDED POST-CONDITIONS ─────────────────────────────────────────────
#
# `inspect_state` re-evaluates every applied migration's post-conditions on every call, so a LATER migration that deliberately
# takes back something an EARLIER one asserted would turn the earlier migration's post-condition false and report the database as
# drifted. Editing the earlier file is not an option (its checksum is recorded in every history table and in schema.sql's stamp).
# So the retraction is declared HERE, by exact expression, naming the migration that retracts it: the assertion stops being
# evaluated once -- and only once -- that migration is recorded as applied. Nothing else about the earlier migration changes.
#
# 0023 retires the legacy `clinical_app` login (data-isolation cutover): 0017 and 0021 asserted privileges that role no longer holds.
SUPERSEDED_POST_CONDITIONS: dict = {
    (21, "tenant_isolation_and_least_privilege"): (
        23,
        frozenset(
            {
                "has_column_privilege('clinical_app', 'users', 'failed_login_attempts', 'UPDATE')",
                "has_column_privilege('clinical_app', 'samples', 'qc_status', 'UPDATE')",
                "has_column_privilege('clinical_app', 'exceptions', 'status', 'UPDATE')",
            }
        ),
    ),
    (17, "least_privilege_grants"): (
        23,
        frozenset(
            {
                "has_column_privilege('clinical_app', 'consents', 'withdrawn_at', 'UPDATE')",
                "has_column_privilege('clinical_app', 'orders', 'state', 'UPDATE')",
            }
        ),
    ),
}


def _superseded_expressions(connection, migration: Migration) -> frozenset:
    entry = SUPERSEDED_POST_CONDITIONS.get((migration.version, migration.name))
    if entry is None:
        return frozenset()
    superseding_version, expressions = entry
    if not _evaluate(connection, "to_regclass('schema_migrations') IS NOT NULL"):
        return frozenset()
    if not _evaluate(connection, f"EXISTS (SELECT 1 FROM schema_migrations WHERE version = {int(superseding_version)})"):
        return frozenset()
    return expressions


def _failed_assertions(connection, migration: Migration) -> Tuple[str, ...]:
    """
    Which of this migration's catalog post-conditions are NOT true.

    TWO SOURCES, ONE LOOP, AND THAT IS THE POINT. The migration file's own
    `MIGRATION-ASSERT` lines come first, unchanged; then the generation
    invariants held in this module for that migration. Putting both here --
    rather than only in `adopt_existing` -- is what makes the fix reach
    `/readyz`: `inspect_state` calls this for every applied migration on every
    call, so a database that was stamped by an older build of this runner, or
    by a hand-written history row, is reported `schema_drift` instead of ready.

    THE LOOP IS OVER `post_conditions(migration)`, which is the SAME tuple the
    declare-at-least-one refusal counts. A migration cannot be declared to the
    refusal and invisible to this loop.

    RAISES `MigrationNotVerifiable` if a declared post-condition cannot be
    evaluated at all -- see `_evaluate`. "Not true" and "not checkable" are
    different findings and are not collapsed into one another.
    """
    superseded = _superseded_expressions(connection, migration)
    return tuple(
        invariant.description
        for invariant in post_conditions(migration)
        if invariant.expression not in superseded and not _evaluate(connection, invariant.expression)
    )


def inspect_state(connection, migrations: Optional[Sequence[Migration]] = None) -> MigrationState:
    """
    THE VERDICT, and it is a judgement rather than a count.

    It is not enough to compare how MANY rows the history has against how many
    files are on disk; that number is equal in a database whose history was
    written by a runner that never ran the DDL. So this asks five separate
    questions, in the order in which each makes the next meaningful, and the
    last one reads the CATALOG:

      0. does every migration DECLARE a post-condition at all?
      1. does the history table exist?
      2. is every migration on disk recorded as applied?
      3. does every recorded row's checksum match the bytes on disk?
      4. is every applied migration's stated post-condition actually TRUE of
         this database's catalog right now?

    Question 4 is the one that costs a query per assertion and it is the one
    worth having: 1-3 can all be satisfied by a history table somebody filled
    in by hand.

    QUESTION 0 IS NEW (human ruling, 2026-09-19) AND IT IS ASKED FIRST BECAUSE
    IT IS NOT A QUESTION ABOUT THE DATABASE. It is a fact about the migration
    SET -- about the code this service is shipping -- so it has the same answer
    on every database and needs no connection to reach it. Asked last it would
    be shadowed: a fresh database would answer `schema_not_initialised`, a
    behind one `schema_migrations_pending`, and the undeclared migration would
    only become visible once everything else was already right.

    AND THIS IS WHY THE REFUSAL LIVES HERE RATHER THAN IN `migrate`.
    `clinical/schema.sql` stamps the history itself, in its own transaction, so
    a FRESH database reaches the current version without `migrate` ever being
    called. `inspect_state` is the one chokepoint BOTH paths cross -- it is
    what `/readyz` calls on every probe and what the CLI prints for every
    verdict -- so a check placed here sees the fresh database, the upgraded
    one, and the one some older build of this runner stamped years ago.
    `migrate` and `adopt_existing` refuse as well, earlier and harder (nothing
    is applied), but neither of them can see a database they never touched.

    The three database-derived fields are deliberately EMPTY in the question-0
    verdict: no history has been read at that point, and reporting an `applied`
    tuple nobody measured would be the same kind of unearned claim this whole
    module exists to refuse.
    """
    on_disk = tuple(migrations) if migrations is not None else discover()

    silent = undeclared(on_disk)
    if silent:
        return MigrationState(
            ok=False,
            reason="schema_migration_not_verifiable",
            detail=_undeclared_detail(silent),
            applied=(),
            pending=(),
            current_version=None,
        )

    if not history_table_exists(connection):
        return MigrationState(
            ok=False,
            reason="schema_not_initialised",
            detail=(
                f"table {HISTORY_TABLE!r} does not exist; this database has no migration "
                "history. Run python -m clinical.migrate --migrate (empty database) or "
                "--adopt-existing (a database created before this mechanism)."
            ),
            applied=(),
            pending=tuple(m.version for m in on_disk),
            current_version=None,
        )

    applied = {a.version: a for a in read_history(connection)}
    pending = tuple(m.version for m in on_disk if m.version not in applied)
    current = max(applied) if applied else None

    if pending:
        return MigrationState(
            ok=False,
            reason="schema_migrations_pending",
            detail=(
                "this database is behind the code: migration(s) "
                + ", ".join(str(v) for v in pending)
                + " have not been applied."
            ),
            applied=tuple(sorted(applied)),
            pending=pending,
            current_version=current,
        )

    for migration in on_disk:
        recorded = applied[migration.version]
        if recorded.checksum != migration.checksum:
            return MigrationState(
                ok=False,
                reason="schema_migration_checksum_mismatch",
                detail=(
                    f"migration {migration.version} ({migration.name}) was applied from "
                    "different bytes than the file now on disk; the file has been edited "
                    "since it ran, so this database does not hold what the repository says."
                ),
                applied=tuple(sorted(applied)),
                pending=(),
                current_version=current,
            )

    for migration in on_disk:
        try:
            failed = _failed_assertions(connection, migration)
        except MigrationNotVerifiable as exc:
            # A DECLARED-BUT-UNRUNNABLE post-condition is the same verdict as
            # an undeclared one and deliberately shares its `reason`: in both
            # cases nothing about this migration has been measured. It is a
            # SEPARATE detail because the fix is different -- one migration
            # needs a post-condition written, the other needs its expression
            # corrected -- and it is NOT `schema_drift`, which would tell an
            # operator the database is wrong when the repository is.
            return MigrationState(
                ok=False,
                reason="schema_migration_not_verifiable",
                detail=(
                    f"migration {migration.version} ({migration.name}) declares a "
                    f"post-condition that cannot be evaluated: {exc}"
                ),
                applied=tuple(sorted(applied)),
                pending=(),
                current_version=current,
            )
        if failed:
            return MigrationState(
                ok=False,
                reason="schema_drift",
                detail=(
                    f"migration {migration.version} ({migration.name}) is recorded as "
                    "applied, but the database does not satisfy it: " + "; ".join(failed)
                ),
                applied=tuple(sorted(applied)),
                pending=(),
                current_version=current,
            )

    return MigrationState(
        ok=True,
        reason=None,
        detail=None,
        applied=tuple(sorted(applied)),
        pending=(),
        current_version=current,
    )


def _acquire(connection, lock_timeout: str) -> None:
    """
    Take the advisory lock, or refuse. Never proceed without it.

    The refusal is the point. Two runners that both proceed produce, at best,
    one crash-looping replica and, at worst, a second run of a migration's
    non-DDL half. One runner waits; if the wait is longer than `lock_timeout`
    it raises with an actionable message rather than hanging in a deploy.
    """
    with connection.cursor() as cur:
        # set_config(), not `SET lock_timeout = %s`: SET is a utility
        # statement and Postgres accepts no bound parameters in one -- it
        # raises `syntax error at or near "$1"`. The alternative, composing
        # the value into the statement text, is how an injection gets in.
        # `false` is is_local: this is a session setting, so it outlives each
        # migration's transaction the way the advisory lock does.
        cur.execute("SELECT set_config('lock_timeout', %s, false)", (lock_timeout,))
        try:
            cur.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
        except Exception as exc:  # noqa: BLE001 -- re-raised as a domain error below
            sqlstate = getattr(exc, "sqlstate", None)
            if sqlstate != "55P03":  # lock_not_available
                raise
            connection.rollback()
            raise MigrationLockUnavailable(
                "another process holds the clinical migration lock "
                f"(pg_advisory_lock {ADVISORY_LOCK_KEY}) and did not release it within "
                f"{lock_timeout}. Exactly one migration runner may touch a database at a "
                "time; this one applied nothing."
            ) from exc
    connection.commit()


def _release(connection) -> None:
    """
    ROLL BACK FIRST, THEN UNLOCK. The ordering is load-bearing and it was found
    by a test rather than by reasoning. `_release` runs in a `finally`, so it
    also runs after a migration has FAILED -- and a failed statement leaves the
    connection in an ABORTED transaction, where Postgres rejects every further
    command with InFailedSqlTransaction. The unlock therefore raised inside the
    `finally`, the SESSION-level advisory lock stayed held for the life of the
    connection, and the next runner queued behind a process that had already
    given up. The symptom is a deploy that hangs, and it names nothing.
    """
    connection.rollback()
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
    connection.commit()


def _record(cur, migration: Migration) -> None:
    """The history row. INSERT, never UPSERT, and always in the caller's
    transaction -- see `_apply`."""
    cur.execute(
        f"INSERT INTO {HISTORY_TABLE} (version, name, checksum) VALUES (%s, %s, %s)",
        (migration.version, migration.name, migration.checksum),
    )


def _apply(connection, migration: Migration, *, ddl_lock_timeout: Optional[str] = None) -> None:
    """
    ONE MIGRATION, ONE TRANSACTION, THE DDL AND THE HISTORY ROW INSIDE IT.

    Postgres has transactional DDL, so this is available and it is the whole
    failure story: if any statement in the migration fails, the transaction
    rolls back and the history row goes with it -- the database is exactly as
    it was and the next run retries the same step. If the history row were
    written first, or in its own transaction, a step that failed halfway would
    leave the database RECORDED as upgraded and actually not, and every later
    run would skip it for ever.

    It is also why re-application cannot be silent: `version` is the PRIMARY
    KEY of `schema_migrations`, so a second INSERT of the same version is a
    duplicate-key violation in the same transaction as the DDL, and takes the
    DDL down with it. The refusal is structural, not a check to remember.

    The one DDL statement Postgres cannot run inside a transaction block is
    CREATE INDEX CONCURRENTLY. A migration that needs one cannot use this
    function's guarantee and must say so; no migration in this repository
    needs one today.
    """
    with connection.cursor() as cur:
        if ddl_lock_timeout is not None:
            # `true` = is_local: the bound ends with THIS transaction, so the session's longer advisory-lock wait is
            # untouched for the next migration. See DEFAULT_DDL_LOCK_TIMEOUT for why the table-lock wait is short.
            cur.execute("SELECT set_config('lock_timeout', %s, true)", (ddl_lock_timeout,))
        cur.execute(migration.sql)
        _record(cur, migration)
    connection.commit()


def _history_table_exists_now(connection) -> bool:
    """
    Does the history table exist, as of THIS STATEMENT, read from the catalog TABLE rather than through `to_regclass`.

    ADDED AFTER THE EXISTING RACE TESTS FAILED INTERMITTENTLY with DuplicateTable (a runner that had waited on the
    transaction lock re-ran migration 1). The suspected cause was a stale `to_regclass` negative catalog-cache entry
    surviving the wait. THAT MECHANISM COULD NOT BE REPRODUCED DETERMINISTICALLY on PostgreSQL 16.15 (`to_regclass`
    accepts invalidation messages itself), so the cause is NOT PROVEN; what is proven is that the race tests stopped
    failing once the probe became a plain pg_class scan, which uses the statement's own MVCC snapshot. Kept as a
    defence; `test_rem_runner_ordering_and_retry.py` pins its observable behaviour.
    """
    with connection.cursor() as cur:
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relname = %s AND c.relkind IN ('r', 'p') AND n.nspname = ANY (current_schemas(false)))",
            (HISTORY_TABLE,),
        )
        return bool(cur.fetchone()[0])


def _take_xact_lock(connection, lock_timeout: str) -> None:
    """
    THE RUNNER LOCK, TRANSACTION-SCOPED. `pg_advisory_xact_lock` is held until the CURRENT TRANSACTION ends and is then
    released by PostgreSQL itself: no unlock call, no leak after a crash, no dependence on which server connection a
    later statement lands on.

    WHY NOT THE SESSION LOCK THIS MODULE USED TO TAKE (`_acquire`). Measured through PgBouncer 1.22.0 in TRANSACTION
    pooling mode (pool of one server connection): runner A took the session lock, runner B asked for it and ALSO got it,
    because both clients were served by the same server session and a session lock is re-entrant within a session.
    Mutual exclusion silently did not exist, and with a larger pool `pg_advisory_unlock` can land on a different server
    connection than the lock and leave it held. A transaction is the one unit a transaction pooler never splits, so a
    lock scoped to it is correct under direct connections, session pooling and transaction pooling alike. It conflicts
    with the old session lock on the same key, so a runner of either kind excludes the other during a rolling upgrade.
    """
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('lock_timeout', %s, true)", (lock_timeout,))
        try:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK_KEY,))
        except Exception as exc:  # noqa: BLE001 -- re-raised unless it is the lock timeout
            if getattr(exc, "sqlstate", None) != "55P03":  # lock_not_available
                raise
            connection.rollback()
            raise MigrationLockUnavailable(
                "another process holds the clinical migration lock "
                f"(pg_advisory_xact_lock {ADVISORY_LOCK_KEY}) and did not release it within "
                f"{lock_timeout}. Exactly one migration runner may touch a database at a "
                "time; this one applied nothing."
            ) from exc


def _apply_one(
    connection,
    migration: Migration,
    *,
    lock_timeout: str,
    ddl_lock_timeout: str,
    predecessors: Tuple[int, ...] = (),
) -> bool:
    """
    ONE TRANSACTION: take the runner lock, RE-READ whether this migration is already recorded, then (only if not) run it
    and record it. Returns True if it was applied, False if another runner had already applied it while this one waited.

    The re-read INSIDE the lock is what makes two concurrent runners safe without holding anything across migrations:
    the loser of the lock wakes up, sees the history row the winner committed, and skips. A recorded migration whose
    checksum differs from the file is refused here too (an applied migration is immutable).
    """
    try:
        _take_xact_lock(connection, lock_timeout)
        if _history_table_exists_now(connection):
            with connection.cursor() as cur:
                cur.execute(f"SELECT checksum FROM {HISTORY_TABLE} WHERE version = %s", (migration.version,))
                row = cur.fetchone()
            if row is not None:
                if row[0] != migration.checksum:
                    raise MigrationChecksumMismatch(
                        f"migration {migration.version} ({migration.name}) is recorded as applied from checksum "
                        f"{row[0][:12]}..., but the file on disk hashes to {migration.checksum[:12]}.... An applied "
                        "migration is immutable; add a new one instead. Nothing was applied."
                    )
                connection.rollback()
                return False
        if predecessors:
            # VF-08 / B4: NEVER APPLY A MIGRATION WHOSE PREDECESSOR IS NOT RECORDED, checked INSIDE the runner lock so that two
            # runners (one of them staged with --only/--up-to) cannot leave a hole in the history between a pre-check and the write.
            missing = _unrecorded(connection, predecessors)
            if missing:
                raise MigrationStateError(
                    f"refusing to apply migration {migration.version} ({migration.name}): its predecessor(s) "
                    + ", ".join(f"{v:04d}" for v in missing)
                    + " are not recorded as applied. Migrations are applied in order and never skipped; apply the earlier "
                    "ones first (--up-to applies them in order). Nothing was applied by this step."
                )
        with connection.cursor() as cur:
            cur.execute("SELECT set_config('lock_timeout', %s, true)", (ddl_lock_timeout,))
            cur.execute(migration.sql)
            _record(cur, migration)
        connection.commit()
        return True
    except BaseException:
        # THE TRANSACTION-SCOPED LOCK IS HELD UNTIL THE TRANSACTION ENDS, so a failure must end it HERE. The session
        # design released in a `finally` (`_release`); without this a library caller whose migration failed would keep
        # the runner lock, and an aborted transaction, until it remembered to roll back. Found in review, not by a test.
        try:
            connection.rollback()
        except Exception:  # noqa: BLE001 -- a broken connection has already lost its locks
            pass
        raise


def _unrecorded(connection, versions: Sequence[int]) -> Tuple[int, ...]:
    """The given versions that the history table does not hold (all of them when the table does not exist yet)."""
    if not versions:
        return ()
    if not _history_table_exists_now(connection):
        return tuple(versions)
    with connection.cursor() as cur:
        cur.execute(f"SELECT version FROM {HISTORY_TABLE} WHERE version = ANY(%s)", (list(versions),))
        recorded = {row[0] for row in cur.fetchall()}
    return tuple(v for v in versions if v not in recorded)


def _backoff_seconds(attempt: int) -> float:
    """Growing, jittered pause between attempts (1: ~1-2 s ... capped at 15 s). Jitter keeps two operators' retries
    from marching in step."""
    return min(2**attempt, 15) * random.uniform(0.5, 1.0)


def _describe_blockers(connection) -> str:
    """
    BEST-EFFORT, READ-ONLY, AND DELIBERATELY WITHOUT QUERY TEXT. Lists the open transactions on this database that
    could be holding the locks a migration needs: pid, role, state, age, wait. `pg_stat_activity.query` is not read:
    it can contain literals, and here the literals can be patient data. A role that is neither a superuser nor a
    member of pg_read_all_stats sees no transaction details for other roles, which the text says rather than hiding.
    """
    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT pid, usename, application_name, state, "
                "EXTRACT(EPOCH FROM (now() - xact_start))::int, wait_event_type "
                "FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() "
                "AND xact_start IS NOT NULL ORDER BY xact_start LIMIT 5"
            )
            rows = cur.fetchall()
        connection.rollback()
    except Exception:  # noqa: BLE001 -- diagnostics must never mask the real refusal
        try:
            connection.rollback()
        except Exception:  # noqa: BLE001
            pass
        return "open transactions could not be listed by this role."
    if not rows:
        return (
            "no open transaction is visible to this role (a role that is not a superuser or a member of "
            "pg_read_all_stats cannot see other roles' transactions; check as an administrator)."
        )
    return "oldest open transactions: " + "; ".join(
        f"pid {pid} role {user} app {app or '-'} state {state} open {age}s wait {wait or '-'}"
        for pid, user, app, state, age, wait in rows
    )


def _apply_bounded(
    connection,
    migration: Migration,
    *,
    ddl_lock_timeout: str,
    attempts: int,
    sleep=time.sleep,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
    predecessors: Tuple[int, ...] = (),
) -> bool:
    """
    Apply one migration under the transaction-scoped runner lock with a short table-lock wait, retrying ONLY the two
    contention outcomes in RETRYABLE_SQLSTATES (a table-lock timeout, or being chosen as a deadlock victim): both roll the
    whole migration back. Returns True if applied, False if already applied by a concurrent runner. A wait for the RUNNER
    lock is not retried: it raises MigrationLockUnavailable.
    """
    attempts = max(1, int(attempts))
    deadlocks = 0
    for attempt in range(1, attempts + 1):
        try:
            return _apply_one(
                connection,
                migration,
                lock_timeout=lock_timeout,
                ddl_lock_timeout=ddl_lock_timeout,
                predecessors=predecessors,
            )
        except Exception as exc:  # noqa: BLE001 -- only SQLSTATE 55P03 is handled; the rest is re-raised unchanged
            if getattr(exc, "sqlstate", None) not in RETRYABLE_SQLSTATES:
                raise
            connection.rollback()
            if getattr(exc, "sqlstate", None) == "40P01":
                deadlocks += 1
            if attempt < attempts:
                sleep(_backoff_seconds(attempt))
    raise MigrationLockContention(
        f"migration {migration.version} ({migration.name}) could not obtain its table locks within "
        f"{ddl_lock_timeout} on any of {attempts} attempts, because other transactions held conflicting locks"
        + (f" ({deadlocks} attempt(s) were chosen as a deadlock victim)" if deadlocks else "")
        + ". It "
        f"rolled back each time and APPLIED NOTHING; the database is at the version it was at before this migration. "
        f"{_describe_blockers(connection)} Let or make those transactions finish (or schedule a quieter moment), then "
        f"re-run `--migrate`: repeating it is safe."
    )


def migrate(
    connection,
    migrations: Optional[Sequence[Migration]] = None,
    *,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
    ddl_lock_timeout: str = DEFAULT_DDL_LOCK_TIMEOUT,
    ddl_lock_attempts: int = DEFAULT_DDL_LOCK_ATTEMPTS,
    sleep=time.sleep,
    up_to: Optional[int] = None,
    only: Optional[int] = None,
) -> Tuple[int, ...]:
    """
    Apply every pending migration, in order. Returns the versions applied.

    STAGED EXECUTION (VF-08 / B4, for a hospital DBA who applies one stage at a time and verifies between stages):
      * `up_to=N` applies the pending migrations whose version is <= N, in order, and stops. The ones above N stay pending.
      * `only=N` applies exactly migration N, and REFUSES (nothing applied) unless every lower version is already recorded: a
        stage can be taken alone but never out of order, and never skipped.
      * The two are mutually exclusive; a version that is not in the migration set is refused (nothing applied). Re-running a
        stage that is already applied is a no-op. Both keep every other rule below (undeclared set, checksum, locking, retry).
      * Whatever the mode, a migration is never applied while a lower-version one is unrecorded; that is re-checked inside the
        runner lock (`_apply_one`).
      * When a migration in the middle of a run fails, the exception carries `applied_in_run`: the versions this run had
        already COMMITTED (each migration is its own transaction and stays applied). `main` says so in its message.

    Refuses, rather than guesses, on the one ambiguous state there is: a
    database that already holds the clinical schema but has no migration
    history. Running the baseline against it would abort at 42P07 with nothing
    applied (a clean failure, but an opaque one); stamping it silently would
    be a runner deciding on its own that an unknown database is at a known
    version. `--adopt-existing` is that decision made by a person, once.

    REFUSES AN UNVERIFIABLE SET BEFORE IT TOUCHES ANYTHING (human ruling,
    2026-09-19). The check is first -- ahead of the pre-mechanism probe, ahead
    of the advisory lock -- so a set containing a migration that declares no
    post-condition applies NOTHING, rather than applying the declared ones and
    leaving a half-upgraded database carrying a verdict that will not clear.
    """
    on_disk = tuple(migrations) if migrations is not None else discover()
    _refuse_undeclared(on_disk)
    if up_to is not None and only is not None:
        raise MigrationSetError("--up-to and --only are mutually exclusive. Nothing was applied.")
    target = up_to if up_to is not None else only
    if target is not None and target not in {m.version for m in on_disk}:
        raise MigrationSetError(
            f"version {target} is not in the migration set (known: {', '.join(str(m.version) for m in on_disk)}). "
            "Nothing was applied."
        )

    if not history_table_exists(connection) and schema_is_present(connection):
        raise MigrationStateError(
            f"this database already holds the clinical schema (table {SENTINEL_TABLE!r} "
            f"exists) but has no {HISTORY_TABLE} table. It predates the migration "
            "mechanism. Run `python -m clinical.migrate --adopt-existing` once to record "
            "the baseline it is already at, then migrate. Nothing was applied."
        )

    # NO SESSION-LEVEL LOCK IS TAKEN HERE ANY MORE (see `_take_xact_lock`): each migration takes the runner lock for its
    # own transaction and re-checks the history inside it. The pre-check below is advisory -- it makes the whole set
    # refuse BEFORE anything is applied if a recorded file has been edited -- and `_apply_one` repeats it under the lock.
    applied = {a.version: a for a in read_history(connection)} if history_table_exists(connection) else {}
    connection.rollback()  # end the read-only transaction: nothing may be held between the pre-check and the first lock
    for migration in on_disk:
        recorded = applied.get(migration.version)
        if recorded is not None and recorded.checksum != migration.checksum:
            raise MigrationChecksumMismatch(
                f"migration {migration.version} ({migration.name}) is recorded as "
                f"applied from checksum {recorded.checksum[:12]}..., but the file on "
                f"disk hashes to {migration.checksum[:12]}.... An applied migration is "
                "immutable; add a new one instead. Nothing was applied."
            )

    if only is not None and only not in applied:
        missing = tuple(m.version for m in on_disk if m.version < only and m.version not in applied)
        if missing:
            raise MigrationStateError(
                f"refusing to apply only migration {only:04d}: its predecessor(s) "
                + ", ".join(f"{v:04d}" for v in missing)
                + " are not recorded as applied. Migrations are applied in order and never skipped; use --up-to "
                f"{only} to apply them in order. Nothing was applied."
            )

    done: list = []
    try:
        for migration in on_disk:
            if migration.version in applied:
                continue
            if up_to is not None and migration.version > up_to:
                break
            if only is not None and migration.version != only:
                continue
            if _apply_bounded(
                connection,
                migration,
                ddl_lock_timeout=ddl_lock_timeout,
                attempts=ddl_lock_attempts,
                sleep=sleep,
                lock_timeout=lock_timeout,
                predecessors=tuple(m.version for m in on_disk if m.version < migration.version),
            ):
                done.append(migration.version)
    except BaseException as exc:
        try:
            exc.applied_in_run = tuple(done)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 -- an exception type that refuses attributes still propagates unchanged
            pass
        raise
    return tuple(done)


def adopt_existing(
    connection,
    migrations: Optional[Sequence[Migration]] = None,
    *,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
) -> Tuple[int, ...]:
    """
    ONE-TIME ADOPTION of a database created before this mechanism existed.

    Such a database holds the baseline schema and no history, and there is no
    way for it to acquire one by running migrations: migration 2 IS that
    schema, and applying it would abort at 42P07.

    So: migration 1 (the history table) is APPLIED for real, because that
    table genuinely is not there; migration 2 (the baseline) is STAMPED
    WITHOUT RUNNING, because its post-image demonstrably already is. Both in
    ONE transaction, so a database is never left with a history table and no
    baseline row. Everything above the baseline runs normally, by `migrate`.

    THE THREE REFUSALS, each of which is a state where stamping would be a
    lie:
      * the schema is NOT present -- this is an empty or unknown database and
        the baseline should actually run. Use --migrate.
      * a history table already exists -- adoption has happened, or this
        database is further along than the caller thinks.
      * the baseline's post-conditions do not hold -- the sentinel table
        exists but this is not the baseline GENERATION. This is the refusal
        the false-positive defeated: the file's own five post-conditions are
        table probes over tables that predate every security change, so a
        real pre-security database satisfied all five and was stamped as
        current. `_failed_assertions` now also evaluates
        `BASELINE_GENERATION_INVARIANTS` -- column- and constraint-level facts
        that a database of the earlier generation cannot have -- so adoption
        proves the database IS this generation rather than merely holding
        tables of the right names.

    A FOURTH REFUSAL SINCE 2026-09-19: an unverifiable migration set. Adoption
    STAMPS rather than runs, so it is the one path where a migration's
    post-conditions are the ONLY evidence that the database holds what is being
    recorded -- an undeclared migration here would be a version stamped on no
    evidence whatsoever. Checked over the whole set and before anything is
    touched, for the same reason `migrate` checks the whole set: the code being
    shipped is unverifiable, and which migration happens to be stamped today
    does not change that.
    """
    on_disk = tuple(migrations) if migrations is not None else discover()
    _refuse_undeclared(on_disk)
    by_version = {m.version: m for m in on_disk}
    if BASELINE_VERSION not in by_version or 1 not in by_version:
        raise MigrationSetError(
            f"adoption needs migrations 1 and {BASELINE_VERSION} on disk; found {sorted(by_version)}"
        )

    if history_table_exists(connection):
        raise MigrationStateError(
            f"{HISTORY_TABLE} already exists; this database has a migration history and "
            "does not need adopting. Nothing was changed."
        )
    if not schema_is_present(connection):
        raise MigrationStateError(
            f"this database does not hold the clinical schema (no table "
            f"{SENTINEL_TABLE!r}), so there is no baseline to adopt. Use --migrate, which "
            "will create it. Nothing was changed."
        )

    baseline = by_version[BASELINE_VERSION]
    # Transaction-scoped runner lock (see `_take_xact_lock`), then the two state refusals are RE-CHECKED inside it: a
    # concurrent runner may have created the history between the checks above and the lock.
    try:
        _take_xact_lock(connection, lock_timeout)
        if _history_table_exists_now(connection):
            connection.rollback()
            raise MigrationStateError(
                f"{HISTORY_TABLE} already exists; this database has a migration history and "
                "does not need adopting. Nothing was changed."
            )
        with connection.cursor() as cur:
            cur.execute(by_version[1].sql)
            _record(cur, by_version[1])
            _record(cur, baseline)
        # The post-condition check happens INSIDE the transaction, so a
        # database that is not actually at the baseline is never stamped.
        failed = _failed_assertions(connection, baseline)
        if failed:
            connection.rollback()
            raise MigrationStateError(
                f"refusing to stamp the baseline: table {SENTINEL_TABLE!r} exists but this "
                "database is not at the baseline schema generation -- it does not satisfy: "
                + "; ".join(failed)
                + ". This database is an EARLIER generation than the code expects; stamping "
                "it would record a version it does not hold and every later migration would "
                "compound the lie. Nothing was changed."
            )
        connection.commit()
        return (1, BASELINE_VERSION)
    except BaseException:
        # as in `_apply_one`: the transaction-scoped lock is held until the transaction ends, so end it on ANY failure
        try:
            connection.rollback()
        except Exception:  # noqa: BLE001 -- a broken connection has already lost its locks
            pass
        raise


# ─── CLI ────────────────────────────────────────────────────────────────────
# `CLINICAL_BOOTSTRAP_DSN`, the same ADMINISTRATIVE DSN clinical/bootstrap.py
# reads, and deliberately not `CLINICAL_DSN`: a migration needs privileges the
# entire GRANT/REVOKE block exists to deny clinical_app, and the service must
# DETECT a version mismatch (it does, at /readyz) rather than fix one.

_BOOTSTRAP_DSN_ENV = "CLINICAL_BOOTSTRAP_DSN"


def _print_state(state: MigrationState) -> None:
    print(f"applied       : {', '.join(str(v) for v in state.applied) or '(none)'}")
    print(f"pending       : {', '.join(str(v) for v in state.pending) or '(none)'}")
    print(f"version       : {state.current_version if state.current_version is not None else '(none)'}")
    print(f"verdict       : {'OK' if state.ok else state.reason}")
    if state.detail:
        print(f"  {state.detail}")


def preflight(connection, migrations: Optional[Sequence[Migration]] = None, *, min_open_seconds: int = 30) -> str:
    """The text of `preflight_report`; kept for callers that want only the report."""
    return preflight_report(connection, migrations, min_open_seconds=min_open_seconds)[0]


def preflight_report(
    connection, migrations: Optional[Sequence[Migration]] = None, *, min_open_seconds: int = 30
) -> Tuple[str, int]:
    """
    READ-ONLY readiness report for an upgrade, to run BEFORE `--migrate` (and printed by `--preflight`). It changes
    nothing and takes no lock. It answers the questions an operator has before a window: what is pending, is another
    runner active, and is any transaction old enough to stall a migration's table locks. Open transactions are
    reported by pid, role, state and age only, never by query text (which can carry patient data).

    It also runs the READ-ONLY DATA CHECKS of every pending migration that can refuse because existing rows would break a
    new key (`clinical/migration_preflight.py`) and reports how many groups would block each one, by count only. Returns
    (text, blocking_count): violating rows/groups plus outstanding prerequisites (an operator step not done, or an
    object in the way). A non-zero count means a pending migration WILL refuse; nothing here repairs a row: data findings
    are for authorised human review, prerequisites never involve editing rows.
    """
    on_disk = tuple(migrations) if migrations is not None else discover()
    state = inspect_state(connection, on_disk)
    lines = [
        f"pending migrations : {', '.join(str(v) for v in state.pending) or '(none)'}",
        f"database verdict   : {'OK' if state.ok else state.reason}",
    ]
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted AND pid <> pg_backend_pid() "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
            "AND ((classid::bigint << 32) | objid::bigint) = %s",
            (ADVISORY_LOCK_KEY,),
        )
        runners = cur.fetchone()[0]
        cur.execute(
            "SELECT count(*), COALESCE(max(EXTRACT(EPOCH FROM (now() - xact_start)))::int, 0) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid() AND xact_start IS NOT NULL "
            "AND now() - xact_start > make_interval(secs => %s)",
            (min_open_seconds,),
        )
        old_count, oldest = cur.fetchone()
    connection.rollback()
    lines.append(f"another runner     : {'YES - wait for it' if runners else 'no'}")
    lines.append(
        f"open transactions older than {min_open_seconds}s : {old_count}"
        + (
            f" (oldest {oldest}s) - they can stall a migration's table locks; {_describe_blockers(connection)}"
            if old_count
            else ""
        )
    )
    from clinical import migration_preflight

    data_results = migration_preflight.run_data_preflight(connection, state.pending)
    applicable = [r for r in data_results if r.violations is not None]
    violations = sum(r.violations or 0 for r in applicable)
    for result in data_results:
        if result.violations is None:
            lines.append(f"data check {result.version:04d}: NOT EVALUATED: {result.label}: {result.note}")
        elif result.violations:
            lines.append(
                f"data check {result.version:04d}: BLOCKS the migration: {result.violations} {result.unit}(s): {result.label}"
            )
    if data_results:
        if not applicable:
            lines.append(
                f"data checks for pending migrations: 0 of {len(data_results)} could be evaluated (the tables they read "
                "do not exist yet). This is NOT a pass: run --preflight again once the schema is at the version the "
                "migration expects."
            )
        else:
            lines.append(
                f"data checks for pending migrations: {len(applicable)} of {len(data_results)} evaluated, "
                + (f"{violations} violating row(s)/group(s) in total" if violations else "none would block")
                + ("" if len(applicable) == len(data_results) else " (the rest NOT EVALUATED)")
            )
    prerequisites = migration_preflight.prerequisite_findings(connection, state.pending)
    for item in prerequisites:
        lines.append(f"prerequisite {item.version:04d}: {item.severity}: {item.label}. Remedy: {item.remedy}")
    if prerequisites:
        lines.append(
            f"prerequisites for pending migrations: {len(prerequisites)} outstanding (they make --migrate refuse)"
        )
    elif state.pending:
        lines.append("prerequisites for pending migrations: none outstanding (audit index, name collisions)")
    if violations:
        lines.append(
            "STOP (data): existing rows would make a pending migration refuse. They are NOT repaired by any command. Give "
            "`python -m clinical.migration_preflight --details VERSION` (identifiers only) to the authorised data owner "
            "or clinical governance, and do not run --migrate until they have decided."
        )
    if prerequisites:
        lines.append(
            "STOP (operator): complete or resolve the prerequisites above before --migrate; none of them involves editing rows."
        )
    if not (violations or prerequisites):
        if not state.pending:
            lines.append("nothing to apply.")
        elif old_count:
            lines.append("RECOMMENDATION: let those transactions finish (or pick a quieter moment) before --migrate.")
        else:
            lines.append("no stalling transaction visible to this role (see the caveat in the deployment guide).")
    return "\n".join(lines), violations + len(prerequisites)


def _report_state_after_failure(dsn: str) -> None:
    """After a failed run, say plainly where the database is, on a FRESH connection (the failed one is gone). Best effort."""
    try:
        import psycopg

        with psycopg.connect(dsn, autocommit=False, connect_timeout=10) as connection:
            state = inspect_state(connection)
        print(
            "database state after the failure (every migration is all-or-nothing, so this is a clean state):",
            file=sys.stderr,
        )
        print(
            f"  applied {', '.join(str(v) for v in state.applied) or '(none)'}; pending "
            f"{', '.join(str(v) for v in state.pending) or '(none)'}; verdict {'OK' if state.ok else state.reason}",
            file=sys.stderr,
        )
    except Exception:  # noqa: BLE001 -- the original failure is what matters
        print("  (the database state could not be read after the failure; run --status)", file=sys.stderr)


def _say_what_the_run_applied(exc: BaseException) -> None:
    """VF-08 / B4: a run that stops part-way must SAY that the earlier migrations of the same run are applied and stay applied
    (each migration is its own committed transaction), so nobody reads the failure as "nothing happened"."""
    done = getattr(exc, "applied_in_run", None)
    if done is None:
        return
    if done:
        print(
            "clinical.migrate: PARTIAL RUN: before this failure the run had already applied and COMMITTED migration(s) "
            + ", ".join(f"{v:04d}" for v in done)
            + "; they STAY applied. The failing migration changed nothing (it is all-or-nothing). Re-run to continue "
            "from the next pending one, or restore the pre-stage backup if the stage must be undone.",
            file=sys.stderr,
        )
    else:
        print("clinical.migrate: this run applied nothing before the failure.", file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m clinical.migrate",
        description="Apply and verify clinical schema migrations. Forward-only.",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="report what this database is at")
    group.add_argument("--migrate", action="store_true", help="apply every pending migration, in order")
    group.add_argument(
        "--adopt-existing",
        action="store_true",
        help="record the baseline on a database created before this mechanism (once)",
    )
    group.add_argument(
        "--preflight",
        action="store_true",
        help="READ-ONLY upgrade readiness report: pending migrations, other runners, stalling transactions",
    )
    group.add_argument(
        "--verify",
        action="store_true",
        help="exit non-zero unless the database matches the migration set (for CI and deploys)",
    )
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument(
        "--up-to",
        type=int,
        metavar="N",
        help="with --migrate: apply pending migrations in order up to and including version N, then stop (staged upgrade)",
    )
    stage.add_argument(
        "--only",
        type=int,
        metavar="N",
        help="with --migrate: apply exactly migration N; refuses unless every lower version is already recorded",
    )
    parser.add_argument(
        "--lock-timeout",
        default=DEFAULT_LOCK_TIMEOUT,
        help="how long to wait for ANOTHER RUNNER (the advisory lock)",
    )
    parser.add_argument(
        "--ddl-lock-timeout",
        default=DEFAULT_DDL_LOCK_TIMEOUT,
        help="how long ONE ATTEMPT of a migration waits for table locks (short on purpose: queued writers wait too)",
    )
    parser.add_argument(
        "--ddl-lock-attempts",
        type=int,
        default=DEFAULT_DDL_LOCK_ATTEMPTS,
        help="attempts per migration when table locks are contended (each rolls back completely)",
    )
    args = parser.parse_args(argv)
    if (args.up_to is not None or args.only is not None) and not args.migrate:
        parser.error("--up-to and --only apply to --migrate only")

    dsn = os.environ.get(_BOOTSTRAP_DSN_ENV)
    if not dsn:
        print(
            f"clinical.migrate: {_BOOTSTRAP_DSN_ENV} is not set. It is the ADMINISTRATIVE "
            "DSN (the one clinical/bootstrap.py uses), not CLINICAL_DSN.",
            file=sys.stderr,
        )
        return 1

    import psycopg

    try:
        # prepare_threshold=None: no server-side prepared statements. A transaction pooler (PgBouncer with
        # max_prepared_statements=0, the default before 1.21 and still the default unless configured) hands a later
        # statement to a server connection that never saw the PREPARE, which fails with InvalidSqlStatementName.
        # A one-shot administrative command gains nothing from prepared statements.
        with psycopg.connect(dsn, autocommit=False, prepare_threshold=None) as connection:
            if args.preflight:
                text, violations = preflight_report(connection)
                print(text)
                return 5 if violations else 0
            if args.migrate:
                done = migrate(
                    connection,
                    lock_timeout=args.lock_timeout,
                    ddl_lock_timeout=args.ddl_lock_timeout,
                    ddl_lock_attempts=args.ddl_lock_attempts,
                    up_to=args.up_to,
                    only=args.only,
                )
                print(f"applied: {', '.join(str(v) for v in done) or '(nothing pending)'}")
            elif args.adopt_existing:
                done = adopt_existing(connection, lock_timeout=args.lock_timeout)
                print(f"adopted: baseline recorded as {', '.join(str(v) for v in done)}")
            staged = args.migrate and (args.up_to is not None or args.only is not None)
            if staged:
                # A STAGED RUN is judged against the stage, not the whole set: the database is expected to be behind the code by
                # exactly the migrations above the stage. Everything at or below the stage (history, checksums, catalogue
                # post-conditions) is verified exactly as for a full run; the remaining migrations are listed, not failed.
                limit = args.up_to if args.up_to is not None else args.only
                full = discover()
                state = inspect_state(connection, tuple(m for m in full if m.version <= limit))
                later = tuple(m.version for m in full if m.version > limit)
                _print_state(state)
                print(
                    f"stage: {'reached' if state.ok else 'NOT reached'} version {limit}; "
                    f"not yet applied (above this stage): {', '.join(str(v) for v in later) or '(none)'}"
                )
            else:
                state = inspect_state(connection)
                _print_state(state)
    except MigrationError as exc:
        _say_what_the_run_applied(exc)
        print(f"clinical.migrate: {exc}", file=sys.stderr)
        if isinstance(exc, MigrationLockContention):
            _report_state_after_failure(dsn)
        return 2
    except psycopg.errors.RaiseException as exc:
        _say_what_the_run_applied(exc)
        # A migration's own deliberate refusal (RAISE EXCEPTION, SQLSTATE P0001): operator-readable, no traceback.
        # The migration ran in ONE transaction, so it applied nothing; earlier migrations in this run stay applied.
        print(f"clinical.migrate: a migration REFUSED and changed nothing: {exc.diag.message_primary}", file=sys.stderr)
        _report_state_after_failure(dsn)
        print(
            "  Resolve the stated cause, then re-run --migrate; repeating it is safe. If it names rows, they are NOT "
            "repaired by any command: report them to the authorised data owner (`--preflight`, then "
            "`python -m clinical.migration_preflight --details VERSION`) and do not edit them to make this pass.",
            file=sys.stderr,
        )
        return 2
    except psycopg.Error as exc:
        _say_what_the_run_applied(exc)
        # Any other database error: the SQLSTATE and the server's primary message, never a traceback. The migration
        # that was running rolled back, so the database is at a clean version. Exit 4 = unexpected database error.
        print(
            f"clinical.migrate: database error (SQLSTATE {exc.sqlstate or '?'}): "
            f"{(exc.diag.message_primary if exc.diag and exc.diag.message_primary else str(exc).splitlines()[0])}",
            file=sys.stderr,
        )
        if exc.sqlstate == "42501":  # insufficient_privilege
            print(
                "  This role lacks a privilege the migration needs. Run migrations as the role that OWNS the clinical "
                "tables (normally the database owner that applied the earlier migrations), not as clinical_app or an "
                "unrelated administrative role; see docs/CLINICAL_DEPLOYMENT.md, 'Privilege model'.",
                file=sys.stderr,
            )
        _report_state_after_failure(dsn)
        return 4

    # EXIT NON-ZERO WHENEVER THE DATABASE IS NOT AT THE VERSION THIS CODE
    # EXPECTS -- not only under --verify. A deploy step that runs `--migrate`
    # and exits 0 on a database whose history claims a version the catalog
    # does not have is the falsely-ready report this mechanism exists to end,
    # moved from /readyz into the pipeline. "Nothing was pending" is not
    # "everything is right": a drifted or checksum-mismatched database has
    # nothing pending and is still wrong.
    #
    # --status is the exception and stays 0 always: it is a QUERY. An operator
    # asking what a database is at has not failed by getting an answer, and a
    # non-zero status would make `--status` unusable in a shell pipeline.
    if not args.status and not state.ok:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
