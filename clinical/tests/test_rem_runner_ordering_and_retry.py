"""
clinical/tests/test_rem_runner_ordering_and_retry.py
────────────────────────────────────────────────────
THE MIGRATION RUNNER'S ORDERING, SPLITTING, STALE-CACHE AND RETRY GUARANTEES, each on a real PostgreSQL with the
interleaving CHOSEN BY THE TEST (events and pg_locks, not sleeps and luck).

  1. A runner that WAITED on the lock must see what the winner committed. `_history_table_exists_now` exists because
     `to_regclass` answers from a stale catalog cache after such a wait (found by the old probabilistic race tests; this
     file pins it deterministically, and characterises the hazard).
  2. TWO RUNNERS FORCED TO SPLIT A SET (A applies the first migration, B the rest) apply every migration exactly once, in
     ascending order, and NO migration runs before its predecessor is recorded.
  3. A FAILING MIGRATION STOPS THE SET: nothing after it runs, even with a second runner racing.
  4. RETRY: a lock timeout and a DEADLOCK VICTIM are retried (both leave nothing behind); anything else fails at once;
     exhaustion says so. One row makes a REAL deadlock on the server and shows the runner recover from it.
"""

from __future__ import annotations

import threading
import time

import pytest

from clinical import migrate
from clinical.tests.migration_db import connect, require_psycopg, scratch_database
from clinical.tests.test_rem_migration_runner_lock_strategy import _history, _migrations, _open

PSQL = "SELECT 1"


def _set(tmp_path, count):
    """History plus `count` trivial migrations 0002..: each creates its own table and declares a post-condition on it."""
    extras = []
    for version in range(2, 2 + count):
        extras.append(
            (
                f"{version:04d}_step{version}.sql",
                f"-- MIGRATION-ASSERT: to_regclass('rem_step{version}') IS NOT NULL\nCREATE TABLE rem_step{version} (x int);\n",
            )
        )
    return _migrations(tmp_path, *extras)


def _waiting_for_advisory_lock(observer, pid, seconds=20.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if observer.execute(
            "SELECT count(*) FROM pg_locks WHERE pid = %s AND NOT granted AND locktype = 'advisory'", (pid,)
        ).fetchone()[0]:
            return True
        time.sleep(0.05)
    return False


class TestAWaitingRunnerSeesWhatTheWinnerCommitted:
    def _scenario(self, tmp_path, existence_check):
        psycopg = require_psycopg()
        migrations = _migrations(tmp_path)  # the history migration only
        history = migrations[0]
        with scratch_database("rem_ord") as dsn:
            winner = _open(dsn)
            loser = _open(dsn)
            loser_pid = loser.execute("SELECT pg_backend_pid()").fetchone()[0]
            # THE LOSER PRIMES ITS CATALOG CACHE with "there is no schema_migrations", in an earlier transaction
            # (inside the SAME transaction that will then wait: that is how migrate() reaches _apply_one after its
            # own history probe, and it is what keeps the negative cache entry alive across the wait)
            assert loser.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is None
            # THE WINNER takes the runner lock and builds the history table, uncommitted
            winner.execute("SELECT pg_advisory_xact_lock(%s)", (migrate.ADVISORY_LOCK_KEY,))
            with winner.cursor() as cur:
                cur.execute(history.sql)
                migrate._record(cur, history)
            outcome = {}
            original = migrate._history_table_exists_now
            migrate._history_table_exists_now = existence_check

            def run():
                try:
                    outcome["applied"] = migrate._apply_one(loser, history, lock_timeout="30s", ddl_lock_timeout="5s")
                except Exception as exc:  # noqa: BLE001
                    outcome["error"] = exc

            thread = threading.Thread(target=run)
            try:
                thread.start()
                with connect(dsn, autocommit=True) as observer:
                    assert _waiting_for_advisory_lock(observer, loser_pid), (
                        "the loser never waited on the winner's lock"
                    )
                winner.commit()  # the winner finishes; the loser wakes inside a transaction that began BEFORE this
                thread.join(60)
            finally:
                migrate._history_table_exists_now = original
                winner.close()
                loser.close()
        del psycopg
        return outcome

    def test_the_loser_skips_a_migration_the_winner_just_applied(self, tmp_path):
        outcome = self._scenario(tmp_path, migrate._history_table_exists_now)
        assert outcome == {"applied": False}, outcome

    def test_the_history_probe_reads_the_catalog_table_and_sees_a_table_committed_after_the_transaction_began(
        self, tmp_path
    ):
        """What can be pinned deterministically on PostgreSQL 16: the probe is a plain pg_class scan (its own statement
        snapshot), so it sees a history table another session committed AFTER this transaction began, ignores a
        same-named non-table, and honours the search path. NOT REPRODUCED: the stale `to_regclass` negative cache that
        motivated the helper (PostgreSQL 16 refreshes invalidations inside `to_regclass`); the helper is kept as a
        defence and the docstring says so."""
        with scratch_database("rem_ord") as dsn:
            observer = _open(dsn)
            assert migrate._history_table_exists_now(observer) is False
            with connect(dsn, autocommit=True) as other:
                other.execute("CREATE VIEW schema_migrations AS SELECT 1 AS version")
            assert migrate._history_table_exists_now(observer) is False, "a view is not the history table"
            with connect(dsn, autocommit=True) as other:
                other.execute("DROP VIEW schema_migrations")
                other.execute("CREATE TABLE schema_migrations (version int)")
            assert migrate._history_table_exists_now(observer) is True
            with connect(dsn, autocommit=True) as other:
                other.execute("DROP TABLE schema_migrations")
                other.execute("CREATE SCHEMA elsewhere")
                other.execute("CREATE TABLE elsewhere.schema_migrations (version int)")
            assert migrate._history_table_exists_now(observer) is False, (
                "a table outside the search path does not count"
            )
            observer.close()


class TestRunnersForcedToSplitASetStayInOrder:
    def test_a_applies_the_first_b_applies_the_rest_in_ascending_order_and_nothing_runs_early(self, tmp_path):
        migrations = _set(tmp_path, 3)  # versions 1..4
        versions = [m.version for m in migrations]
        with scratch_database("rem_ord") as dsn:
            watcher = _open(dsn)
            a_applied_first = threading.Event()
            b_finished = threading.Event()
            log: list = []
            premature: list = []
            real = migrate._apply_one

            def instrumented(connection, migration, **kwargs):
                who = threading.current_thread().name
                if who == "B" and migration.version == 1:
                    assert a_applied_first.wait(60)  # B may not even try until A has applied migration 1
                if who == "A" and migration.version == 2:
                    assert b_finished.wait(60)  # A is held back before migration 2 until B has done the rest
                applied = real(connection, migration, **kwargs)
                if applied:
                    recorded = {r[0] for r in watcher.execute("SELECT version FROM schema_migrations").fetchall()}
                    watcher.rollback()
                    if not {v for v in versions if v < migration.version} <= recorded:
                        premature.append((who, migration.version, sorted(recorded)))
                    log.append((who, migration.version))
                    if who == "A" and migration.version == 1:
                        a_applied_first.set()
                return applied

            results: dict = {}

            def runner(name):
                with connect(dsn) as connection:
                    try:
                        results[name] = migrate.migrate(connection, migrations, lock_timeout="60s")
                    except Exception as exc:  # noqa: BLE001
                        results[name] = exc
                if name == "B":
                    b_finished.set()

            migrate._apply_one = instrumented
            try:
                threads = [threading.Thread(target=runner, args=(n,), name=n) for n in ("A", "B")]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(120)
            finally:
                migrate._apply_one = real
            with connect(dsn) as c:
                history = _history(c)
                by_time = [
                    r[0]
                    for r in c.execute("SELECT version FROM schema_migrations ORDER BY applied_at, version").fetchall()
                ]
            watcher.close()
        assert results == {"A": (1,), "B": (2, 3, 4)}, results  # a forced SPLIT
        assert [v for _, v in log] == versions, log  # completion order is ascending
        assert by_time == versions, "applied_at order must equal version order"
        assert history == tuple(versions), history
        assert premature == [], f"a migration committed before its predecessor was recorded: {premature}"

    def test_a_failing_migration_stops_the_set_even_with_a_second_runner_racing(self, tmp_path):
        psycopg = require_psycopg()
        migrations = _migrations(
            tmp_path,
            ("0002_ok.sql", "-- MIGRATION-ASSERT: to_regclass('rem_ok') IS NOT NULL\nCREATE TABLE rem_ok (x int);\n"),
            ("0003_fails.sql", "-- MIGRATION-ASSERT: to_regclass('rem_never') IS NOT NULL\nSELECT 1/0;\n"),
            (
                "0004_after.sql",
                "-- MIGRATION-ASSERT: to_regclass('rem_after') IS NOT NULL\nCREATE TABLE rem_after (x int);\n",
            ),
        )
        with scratch_database("rem_ord") as dsn:
            results: list = []

            def runner():
                with connect(dsn) as connection:
                    try:
                        results.append(migrate.migrate(connection, migrations, lock_timeout="60s"))
                    except Exception as exc:  # noqa: BLE001
                        results.append(exc)

            threads = [threading.Thread(target=runner) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(120)
            with connect(dsn) as c:
                assert [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
                assert c.execute("SELECT to_regclass('rem_after')").fetchone()[0] is None, (
                    "migration 4 ran after 3 failed"
                )
        errors = [r for r in results if isinstance(r, Exception)]
        assert len(results) == 2 and len(errors) == 2, results
        assert all(isinstance(e, psycopg.errors.DivisionByZero) for e in errors), errors


class TestRetryAndFailure:
    class _Fake(Exception):
        def __init__(self, sqlstate):
            super().__init__(sqlstate)
            self.sqlstate = sqlstate

    def _runner(self, monkeypatch, outcomes):
        calls = {"n": 0}

        def fake(connection, migration, **kwargs):
            calls["n"] += 1
            outcome = outcomes[min(calls["n"], len(outcomes)) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        monkeypatch.setattr(migrate, "_apply_one", fake)
        return calls

    class _Conn:
        def __init__(self):
            self.rollbacks = 0

        def rollback(self):
            self.rollbacks += 1

        def cursor(self):
            raise RuntimeError("diagnostics need no cursor in this unit row")

    def _migration(self, tmp_path):
        return _migrations(tmp_path)[0]

    @pytest.mark.parametrize("sqlstate", ["55P03", "40P01"])
    def test_a_lock_timeout_and_a_deadlock_victim_are_retried_and_then_succeed(self, monkeypatch, tmp_path, sqlstate):
        calls = self._runner(monkeypatch, [self._Fake(sqlstate), self._Fake(sqlstate), True])
        pauses: list = []
        conn = self._Conn()
        assert (
            migrate._apply_bounded(
                conn, self._migration(tmp_path), ddl_lock_timeout="1s", attempts=5, sleep=pauses.append
            )
            is True
        )
        assert calls["n"] == 3 and len(pauses) == 2 and conn.rollbacks == 2

    def test_other_errors_are_not_retried(self, monkeypatch, tmp_path):
        calls = self._runner(monkeypatch, [self._Fake("23505")])
        pauses: list = []
        with pytest.raises(self._Fake):
            migrate._apply_bounded(
                self._Conn(), self._migration(tmp_path), ddl_lock_timeout="1s", attempts=5, sleep=pauses.append
            )
        assert calls["n"] == 1 and pauses == []

    def test_exhaustion_is_a_clear_refusal_that_counts_deadlock_victims(self, monkeypatch, tmp_path):
        calls = self._runner(monkeypatch, [self._Fake("40P01"), self._Fake("55P03"), self._Fake("40P01")])
        with pytest.raises(migrate.MigrationLockContention) as info:
            migrate._apply_bounded(
                self._Conn(), self._migration(tmp_path), ddl_lock_timeout="1s", attempts=3, sleep=lambda s: None
            )
        text = str(info.value)
        assert (
            calls["n"] == 3
            and "on any of 3 attempts" in text
            and "2 attempt(s) were chosen as a deadlock victim" in text
        )
        assert "APPLIED NOTHING" in text and "repeating it is safe" in text

    def test_a_REAL_deadlock_on_the_server_is_survived_by_the_runner(self, tmp_path):
        """A toy migration locks rem_b then rem_a; an application-shaped transaction holds rem_a and then asks for rem_b.
        The migration's `deadlock_timeout` is 100 ms and the application's is 20 s, so the SERVER picks the MIGRATION as the
        victim (the backend whose timer fires aborts itself). The runner must roll back, retry, and apply it once the
        application has finished."""
        psycopg = require_psycopg()
        toy = (
            "-- MIGRATION-ASSERT: to_regclass('rem_done') IS NOT NULL\n"
            "LOCK TABLE rem_b IN SHARE ROW EXCLUSIVE MODE;\nLOCK TABLE rem_a IN SHARE ROW EXCLUSIVE MODE;\n"
            "CREATE TABLE rem_done (x int);\n"
        )
        migrations = _migrations(tmp_path, ("0002_toy.sql", toy))
        with scratch_database("rem_ord") as dsn:
            with connect(dsn, autocommit=True) as c:
                c.execute("CREATE TABLE rem_a (x int); CREATE TABLE rem_b (x int)")
            app = _open(dsn)
            app.execute("SET deadlock_timeout = '20s'")
            app.commit()
            app.execute("LOCK TABLE rem_a IN ROW EXCLUSIVE MODE")
            runner = _open(dsn)
            runner.execute("SET deadlock_timeout = '100ms'")
            runner.commit()
            pid = runner.execute("SELECT pg_backend_pid()").fetchone()[0]
            runner.rollback()
            attempts = {"n": 0}
            real = migrate._apply_one

            def counting(connection, migration, **kwargs):
                if migration.version == 2:
                    attempts["n"] += 1
                return real(connection, migration, **kwargs)

            outcome = {}

            def run():
                migrate._apply_one = counting
                try:
                    outcome["result"] = migrate.migrate(
                        runner, migrations, ddl_lock_timeout="30s", sleep=lambda s: None
                    )
                except Exception as exc:  # noqa: BLE001
                    outcome["error"] = exc

            thread = threading.Thread(target=run)
            try:
                thread.start()
                with connect(dsn, autocommit=True) as observer:
                    deadline = time.time() + 20
                    while (
                        time.time() < deadline
                        and not observer.execute(
                            "SELECT count(*) FROM pg_locks WHERE pid = %s AND NOT granted AND locktype = 'relation'",
                            (pid,),
                        ).fetchone()[0]
                    ):
                        time.sleep(0.05)
                app.execute("LOCK TABLE rem_b IN ROW EXCLUSIVE MODE")  # closes the cycle; the migration is the victim
                app.commit()
                thread.join(60)
            finally:
                migrate._apply_one = real
                app.close()
            with connect(dsn) as c:
                assert c.execute("SELECT to_regclass('rem_done')").fetchone()[0] is not None
                assert [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2]
            runner.close()
        assert "error" not in outcome, repr(outcome.get("error"))
        assert outcome["result"] == (1, 2)
        assert attempts["n"] == 2, (
            "the first attempt must have been the deadlock victim and the second must have applied"
        )
        del psycopg
