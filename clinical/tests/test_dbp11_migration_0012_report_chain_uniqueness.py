"""
clinical/tests/test_dbp11_migration_0012_report_chain_uniqueness.py
────────────────────────────────────────────────────────────────────
Migration 0012 (DBP-11): ONE retraction per report, ONE first amendment per
original, ONE successor per amendment -- enforced by PostgreSQL, so that the
read-then-insert in `retract_report` / `create_amendment` cannot be raced into a
doubled retraction or a forked chain.

RAW SQL ON PURPOSE, as in test_w167: the application's own checks are not what is
under test. These rows prove the refusal survives the application being wrong or
being raced. Each refusal asserts the SQLSTATE AND the CONSTRAINT/INDEX NAME, so a
different error cannot pass for the guarantee.

EVERY GUARANTEE HAS A NEGATIVE CONTROL: the same scenario against a database at
version 11, where it must produce the defect. A test that cannot fail on the old
schema proves nothing about the new one.

Each test builds its own scratch database (clinical/tests/migration_db.py).
"""

from __future__ import annotations

import threading
import uuid

import pytest

from clinical import migrate
from clinical.tests.migration_db import connect, require_psycopg, scratch_database

T = "2026-01-01T00:00:00+00:00"
NEW_INDEXES = ("report_retractions_one_per_report", "amendments_one_successor", "amendments_one_first_per_original")
KEPT_INDEXES = (
    "idx_retraction_org_report",
    "idx_amendment_org_original",
)  # 0003's assertion names the first one: never drop


def _upto(version):
    return tuple(m for m in migrate.discover() if m.version <= version)


def _at(dsn, version):
    with connect(dsn) as c:
        migrate.migrate(c, _upto(version))
        c.commit()


def _world(cur, reports=6):
    """One organisation, one user, `reports` approved reports. Raw SQL under replica role: the chain above
    reports (interpretation -> vcf -> run -> sample -> order) is irrelevant to what 0012 constrains."""
    cur.execute("SET session_replication_role = replica")
    org, user = uuid.uuid4(), uuid.uuid4()
    cur.execute("INSERT INTO organisations (org_id, name, created_at) VALUES (%s, 'dbp11', %s)", (org, T))
    cur.execute(
        "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, created_at, updated_at) "
        "VALUES (%s, %s, 'u@dbp11.example', 'x', %s, %s, %s)",
        (user, org, T, T, T),
    )
    ids = []
    for _ in range(reports):
        rid = uuid.uuid4()
        cur.execute(
            "INSERT INTO reports (org_id, id, interpretation_id, created_at, created_by, state, approver_id, approved_at, content_hash) "
            "VALUES (%s, %s, %s, %s, %s, 'approved', %s, %s, %s)",
            (org, rid, uuid.uuid4(), T, user, user, T, "0" * 64),
        )
        ids.append(rid)
    cur.execute("SET session_replication_role = DEFAULT")
    return org, user, ids


def _retract(cur, org, user, report, reason="r"):
    cur.execute(
        "INSERT INTO report_retractions (org_id, report_id, retracted_at, retracted_by, reason, retracted_from_state) "
        "VALUES (%s, %s, %s, %s, %s, 'approved') RETURNING id",
        (org, report, T, user, reason),
    )
    return cur.fetchone()[0]


def _amend(cur, org, user, original, supersedes=None, reason="a"):
    arep, aid = uuid.uuid4(), uuid.uuid4()
    cur.execute("SET session_replication_role = replica")
    cur.execute(
        "INSERT INTO reports (org_id, id, interpretation_id, created_at, created_by) VALUES (%s, %s, %s, %s, %s)",
        (org, arep, uuid.uuid4(), T, user),
    )
    cur.execute("SET session_replication_role = DEFAULT")
    cur.execute(
        "INSERT INTO amendments (org_id, id, original_report_id, amendment_report_id, reason, supersedes_amendment_id, created_at, created_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (org, aid, original, arep, reason, supersedes, T, user),
    )
    return aid


def _violation(connection, runner):
    psycopg = require_psycopg()
    with pytest.raises(psycopg.errors.Error) as info:
        runner()
    connection.rollback()
    return info.value.sqlstate, info.value.diag.constraint_name


def _index_names(connection):
    rows = connection.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()
    return {r[0] for r in rows}


def _digest(connection):
    return {
        t: connection.execute(
            f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {t} x"
        ).fetchone()[0]
        for t in ("reports", "amendments", "report_retractions", "users")
    }


# ─── declaration ─────────────────────────────────────────────────────────────


class TestTheMigrationIsDeclared:
    def test_it_is_version_12_declares_post_conditions_and_is_stamped_by_schema_sql(self):
        by_version = {m.version: m for m in migrate.discover()}
        mig = by_version[12]
        assert mig.name == "report_chain_uniqueness"
        assert len(mig.assertions) == 3, "one capability post-condition per index"
        schema = (migrate.MIGRATIONS_DIR.parent / "schema.sql").read_text()
        assert f"(12, 'report_chain_uniqueness', '{mig.checksum}')" in schema

    def test_it_creates_no_table_column_grant_or_drop(self):
        sql = "\n".join(
            line
            for line in {m.version: m for m in migrate.discover()}[12].sql.splitlines()
            if not line.strip().startswith("--")
        ).upper()
        for forbidden in (
            "CREATE TABLE",
            "ADD COLUMN",
            "DROP ",
            "GRANT ",
            "REVOKE ",
            "DELETE FROM",
            "UPDATE ",
            "TRUNCATE",
        ):
            assert forbidden not in sql, forbidden


# ─── the upgrade path ────────────────────────────────────────────────────────


class TestUpgradeFromVersion11:
    def test_a_clean_database_upgrades_keeps_every_row_and_gains_exactly_the_three_indexes(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 11)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    _retract(cur, org, user, reps[0])
                    a1 = _amend(cur, org, user, reps[1])
                    a2 = _amend(cur, org, user, reps[1], supersedes=a1)
                    _amend(cur, org, user, reps[1], supersedes=a2)
                    _amend(cur, org, user, reps[2])  # another original's first amendment
                c.commit()
                before_indexes, before = _index_names(c), _digest(c)
                assert not set(NEW_INDEXES) & before_indexes
                assert migrate.migrate(c, _upto(12)) == (12,)
                state = migrate.inspect_state(c, _upto(12))
                assert state.ok, (state.reason, state.detail)
                after_indexes = _index_names(c)
                assert after_indexes - before_indexes == set(NEW_INDEXES)
                assert before_indexes <= after_indexes, "nothing was dropped"
                assert set(KEPT_INDEXES) <= after_indexes
                assert _digest(c) == before, "not one row altered, added or removed"
                assert migrate.migrate(c, _upto(12)) == ()  # idempotent

    def test_the_stored_definitions_are_the_agreed_ones(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                defs = dict(
                    c.execute(
                        "SELECT indexname, indexdef FROM pg_indexes WHERE indexname = ANY(%s)", (list(NEW_INDEXES),)
                    ).fetchall()
                )
        assert (
            "CREATE UNIQUE INDEX report_retractions_one_per_report ON public.report_retractions USING btree (org_id, report_id)"
            == defs["report_retractions_one_per_report"]
        )
        assert defs["amendments_one_successor"].endswith(
            "USING btree (org_id, supersedes_amendment_id) WHERE (supersedes_amendment_id IS NOT NULL)"
        )
        assert defs["amendments_one_first_per_original"].endswith(
            "USING btree (org_id, original_report_id) WHERE (supersedes_amendment_id IS NULL)"
        )


# ─── the refusals: counts, no change, and a negative control for each ───────


class TestExistingViolationsAreRefusedAndNothingChanges:
    @pytest.mark.parametrize(
        "name, plant, expect",
        [
            (
                "doubled retraction",
                lambda cur, o, u, r: (_retract(cur, o, u, r[0]), _retract(cur, o, u, r[0])),
                "1 report(s) carry more than one retraction, 0 amendment(s) have more than one successor, 0 original report(s)",
            ),
            (
                "forked successor",
                lambda cur, o, u, r: (
                    lambda a: (_amend(cur, o, u, r[1], supersedes=a), _amend(cur, o, u, r[1], supersedes=a))
                )(_amend(cur, o, u, r[1])),
                "0 report(s) carry more than one retraction, 1 amendment(s) have more than one successor, 0 original report(s)",
            ),
            (
                "two first amendments",
                lambda cur, o, u, r: (_amend(cur, o, u, r[2]), _amend(cur, o, u, r[2])),
                "0 report(s) carry more than one retraction, 0 amendment(s) have more than one successor, 1 original report(s)",
            ),
        ],
    )
    def test_each_violation_refuses_with_its_count_and_changes_nothing(self, name, plant, expect):
        psycopg = require_psycopg()
        with scratch_database("dbp11") as dsn:
            _at(dsn, 11)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    plant(cur, org, user, reps)
                c.commit()
                before, history = _digest(c), c.execute("SELECT version FROM schema_migrations ORDER BY 1").fetchall()
                with pytest.raises(psycopg.errors.RaiseException) as info:
                    migrate.migrate(c, _upto(12))
                assert "migration 0012 refused" in str(info.value) and expect in str(info.value), (
                    name,
                    str(info.value),
                )
                assert "nothing was changed" in str(info.value)
                c.rollback()
                assert not set(NEW_INDEXES) & _index_names(c)
                assert c.execute("SELECT version FROM schema_migrations ORDER BY 1").fetchall() == history
                assert _digest(c) == before
                # the verdict an operator sees afterwards is "pending", not "ok" and not "drift"
                state = migrate.inspect_state(c, _upto(12))
                assert not state.ok and state.reason == "schema_migrations_pending"

    def test_negative_control_the_same_data_without_the_violation_applies(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 11)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    _retract(cur, org, user, reps[0])
                    a = _amend(cur, org, user, reps[1])
                    _amend(cur, org, user, reps[1], supersedes=a)
                    _amend(cur, org, user, reps[2])
                c.commit()
                assert migrate.migrate(c, _upto(12)) == (12,)

    def test_a_tombstoned_retraction_still_counts_because_the_reader_counts_it(self):
        """The full (non-partial) key is deliberate: _read_retracted counts tombstoned rows and refuses a doubled retraction."""
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    first = _retract(cur, org, user, reps[0])
                    cur.execute(
                        "UPDATE report_retractions SET tombstoned_at = %s, tombstoned_by = %s WHERE id = %s",
                        (T, user, first),
                    )
                c.commit()
                sqlstate, name = _violation(c, lambda: _retract(c.cursor(), org, user, reps[0]))
                assert (sqlstate, name) == ("23505", "report_retractions_one_per_report")


# ─── behaviour of the constraints at version 12 ─────────────────────────────


class TestTheConstraintsAdmitLegitimateShapesAndRefuseForks:
    def test_legitimate_shapes_are_admitted(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    _retract(cur, org, user, reps[0])
                    _retract(cur, org, user, reps[1])  # a different report
                    a1 = _amend(cur, org, user, reps[2])
                    a2 = _amend(cur, org, user, reps[2], supersedes=a1)
                    _amend(cur, org, user, reps[2], supersedes=a2)  # a three-link chain
                    _amend(cur, org, user, reps[3])  # another original's first amendment
                    _amend(cur, org, user, reps[4])
                c.commit()

    def test_a_second_retraction_is_refused_by_name(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    _retract(cur, org, user, reps[0])
                c.commit()
                assert _violation(c, lambda: _retract(c.cursor(), org, user, reps[0])) == (
                    "23505",
                    "report_retractions_one_per_report",
                )

    def test_a_forked_successor_and_a_second_first_amendment_are_refused_by_name(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    a1 = _amend(cur, org, user, reps[2])
                    _amend(cur, org, user, reps[2], supersedes=a1)
                c.commit()
                assert _violation(c, lambda: _amend(c.cursor(), org, user, reps[2], supersedes=a1)) == (
                    "23505",
                    "amendments_one_successor",
                )
                assert _violation(c, lambda: _amend(c.cursor(), org, user, reps[2])) == (
                    "23505",
                    "amendments_one_first_per_original",
                )

    def test_negative_control_version_11_admits_every_one_of_them(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 11)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    _retract(cur, org, user, reps[0])
                    _retract(cur, org, user, reps[0])
                    a1 = _amend(cur, org, user, reps[2])
                    _amend(cur, org, user, reps[2])  # two first amendments
                    _amend(cur, org, user, reps[2], supersedes=a1)
                    _amend(cur, org, user, reps[2], supersedes=a1)  # two successors
                c.commit()


# ─── the race itself ────────────────────────────────────────────────────────


def _race(dsn, n, work):
    """`n` threads on their own connections run `work(connection, barrier)`; returns (successes, error names)."""
    psycopg = require_psycopg()
    barrier = threading.Barrier(n, timeout=30)
    results = [None] * n

    def run(k):
        c = psycopg.connect(dsn)
        try:
            work(c, barrier)
            c.commit()
            results[k] = "ok"
        except psycopg.Error as e:
            c.rollback()
            results[k] = getattr(e.diag, "constraint_name", None) or type(e).__name__
        finally:
            c.close()

    threads = [threading.Thread(target=run, args=(k,)) for k in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return results.count("ok"), sorted(r for r in results if r != "ok")


class TestTheRaceIsClosed:
    N = 8

    def _retraction_race(self, dsn, org, user, report):
        def work(c, barrier):
            seen = c.execute(
                "SELECT id FROM report_retractions WHERE org_id = %s AND report_id = %s LIMIT 1", (org, report)
            ).fetchone()
            barrier.wait()  # every caller has now read "not retracted": the interleaving the DAO's read-then-insert allows
            if seen is None:
                _retract(c.cursor(), org, user, report)

        return _race(dsn, self.N, work)

    def _amendment_race(self, dsn, org, user, original):
        def work(c, barrier):
            head = c.execute(
                "SELECT a.id FROM amendments a WHERE a.org_id = %s AND a.original_report_id = %s "
                "AND NOT EXISTS (SELECT 1 FROM amendments b WHERE b.org_id = %s AND b.supersedes_amendment_id = a.id)",
                (org, original, org),
            ).fetchone()
            barrier.wait()
            _amend(c.cursor(), org, user, original, supersedes=head[0] if head else None)

        return _race(dsn, self.N, work)

    def test_eight_parallel_retractions_leave_exactly_one_row_at_version_12(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                c.commit()
            ok, errors = self._retraction_race(dsn, org, user, reps[0])
            with connect(dsn) as c:
                rows = c.execute("SELECT count(*) FROM report_retractions WHERE report_id = %s", (reps[0],)).fetchone()[
                    0
                ]
            assert (ok, rows) == (1, 1) and errors == ["report_retractions_one_per_report"] * (self.N - 1)

    def test_eight_parallel_amendments_leave_a_linear_chain_at_version_12(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    head = _amend(cur, org, user, reps[1])
                    _amend(cur, org, user, reps[2])
                c.commit()
            ok, errors = self._amendment_race(dsn, org, user, reps[1])
            ok_first, errors_first = self._amendment_race(dsn, org, user, reps[3])
            with connect(dsn) as c:
                successors = c.execute(
                    "SELECT count(*) FROM amendments WHERE supersedes_amendment_id = %s", (head,)
                ).fetchone()[0]
                firsts = c.execute(
                    "SELECT count(*) FROM amendments WHERE original_report_id = %s AND supersedes_amendment_id IS NULL",
                    (reps[3],),
                ).fetchone()[0]
            assert (ok, successors) == (1, 1) and errors == ["amendments_one_successor"] * (self.N - 1)
            assert (ok_first, firsts) == (1, 1) and errors_first == ["amendments_one_first_per_original"] * (self.N - 1)

    def test_negative_control_the_same_races_fork_at_version_11(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 11)
            with connect(dsn) as c:
                with c.cursor() as cur:
                    org, user, reps = _world(cur)
                    head = _amend(cur, org, user, reps[1])
                c.commit()
            ok_r, _ = self._retraction_race(dsn, org, user, reps[0])
            ok_a, _ = self._amendment_race(dsn, org, user, reps[1])
            assert ok_r == self.N, "the retraction race must reproduce the defect on the old schema"
            assert ok_a == self.N, "the amendment race must reproduce the defect on the old schema"
            with connect(dsn) as c:
                assert (
                    c.execute("SELECT count(*) FROM amendments WHERE supersedes_amendment_id = %s", (head,)).fetchone()[
                        0
                    ]
                    == self.N
                )


# ─── the post-conditions are what /readyz measures ──────────────────────────


class TestReadinessMeasuresTheIndexes:
    def test_dropping_an_index_is_schema_drift_and_an_equivalent_replacement_recovers(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn, autocommit=True) as c:
                assert migrate.inspect_state(c, _upto(12)).ok
                c.execute("DROP INDEX amendments_one_successor")
                state = migrate.inspect_state(c, _upto(12))
                assert not state.ok and state.reason == "schema_drift" and "migration 12" in state.detail
                # a NON-unique index with the same key does not satisfy a uniqueness capability
                c.execute(
                    "CREATE INDEX amendments_successor_plain ON amendments (org_id, supersedes_amendment_id) WHERE supersedes_amendment_id IS NOT NULL"
                )
                assert migrate.inspect_state(c, _upto(12)).reason == "schema_drift"
                c.execute("DROP INDEX amendments_successor_plain")
                # an equivalent unique index under another name does
                c.execute(
                    "CREATE UNIQUE INDEX amendments_successor_renamed ON amendments (org_id, supersedes_amendment_id) WHERE supersedes_amendment_id IS NOT NULL"
                )
                assert migrate.inspect_state(c, _upto(12)).ok

    def test_a_wrong_predicate_is_drift(self):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn, autocommit=True) as c:
                c.execute("DROP INDEX amendments_one_first_per_original")
                c.execute(
                    "CREATE UNIQUE INDEX amendments_one_first_per_original ON amendments (org_id, original_report_id)"
                )  # no predicate
                state = migrate.inspect_state(c, _upto(12))
                assert not state.ok and state.reason == "schema_drift"

    @pytest.mark.parametrize("role", ["clinical_app"])
    def test_readiness_holds_under_the_service_role(self, role):
        with scratch_database("dbp11") as dsn:
            _at(dsn, 12)
            with connect(dsn, autocommit=True) as c:
                c.execute(f"SET ROLE {role}")
                state = migrate.inspect_state(c, _upto(12))
                assert c.execute("SELECT current_user").fetchone()[0] == role
                assert state.ok, (state.reason, state.detail)
                c.execute("RESET ROLE")
