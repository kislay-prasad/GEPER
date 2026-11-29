"""
clinical/tests/test_rem_migration_runner_lock_strategy.py
─────────────────────────────────────────────────────────
THE MIGRATION RUNNER'S TABLE-LOCK STRATEGY (remediation of the lock-queue convoy), proved against a real server.

THE DEFECT, MEASURED. A migration's `ALTER TABLE` needs a lock that conflicts with an open write transaction, and while
it waits every NEW writer queues behind it. The runner's one 30 s timeout therefore turned a single forgotten
transaction into a 30 s write stall. The fix is a SHORT per-attempt table-lock wait (`ddl_lock_timeout`), a bounded
retry of ONLY lock timeouts, an operator-readable refusal when contention persists, and a CLI that reports a migration's
own refusal and other database errors without a traceback.

HOW THE ROWS ARE MADE DETERMINISTIC. Contention is created, not raced: a holder connection takes ROW EXCLUSIVE on a
table inside an open transaction and keeps it until the test says otherwise. The test confirms through `pg_locks` that
the migration is genuinely WAITING before it measures anything, so no row depends on how fast a machine is.
"""

from __future__ import annotations

import threading
import time

import pytest

from clinical import migrate
from clinical.tests.migration_db import connect, scratch_database

TABLE_SQL = "CREATE TABLE rem_t (id int)"
ALTER_SQL = (
    "-- MIGRATION-ASSERT: EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('rem_t') "
    "AND attname = 'x' AND NOT attisdropped)\nALTER TABLE rem_t ADD COLUMN x int;\n"
)


def _migrations(tmp_path, *extra):
    history = (migrate.MIGRATIONS_DIR / "0001_schema_migrations.sql").read_text(encoding="utf-8")
    directory = tmp_path / "m"
    directory.mkdir(exist_ok=True)
    (directory / "0001_history.sql").write_text(history, encoding="utf-8")
    for name, sql in extra:
        (directory / name).write_text(sql, encoding="utf-8")
    return migrate.discover(directory)


def _history(connection):
    with connection.cursor() as cur:
        cur.execute("SELECT version FROM schema_migrations ORDER BY version")
        return tuple(r[0] for r in cur.fetchall())


def _has_column(connection) -> bool:
    with connection.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pg_attribute WHERE attrelid = to_regclass('rem_t') AND attname = 'x' AND NOT attisdropped"
        )
        return cur.fetchone()[0] == 1


def _wait_until_a_lock_request_is_waiting(observer, mode: str, seconds: float = 10.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        with observer.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_locks WHERE relation = to_regclass('rem_t') AND NOT granted AND mode = %s",
                (mode,),
            )
            if cur.fetchone()[0]:
                return
        time.sleep(0.05)
    raise AssertionError(f"no waiting {mode} request on rem_t appeared")


def _open(dsn):
    """A connection that outlives a `with` block (the helper's context manager closes it on garbage collection)."""
    import psycopg

    return psycopg.connect(dsn, autocommit=False)


def _prepared(dsn):
    with connect(dsn, autocommit=True) as c, c.cursor() as cur:
        cur.execute(TABLE_SQL)


class TestTheConvoyIsBoundedAndRefusedClearly:
    def test_a_persistent_open_writer_ends_in_a_clear_refusal_that_applied_nothing(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        waits: list = []
        with scratch_database() as dsn:
            _prepared(dsn)
            holder = _open(dsn)
            holder.cursor().execute("LOCK TABLE rem_t IN ROW EXCLUSIVE MODE")  # an uncommitted writer, held throughout
            result: dict = {}

            def run():
                with connect(dsn) as runner:
                    try:
                        migrate.migrate(
                            runner, migrations, ddl_lock_timeout="1s", ddl_lock_attempts=2, sleep=lambda s: None
                        )
                    except Exception as exc:  # noqa: BLE001
                        result["exc"] = exc

            def late_writer():
                with connect(dsn) as writer:
                    started = time.time()
                    writer.cursor().execute("SET lock_timeout = '30s'")
                    writer.cursor().execute("LOCK TABLE rem_t IN ROW EXCLUSIVE MODE")
                    waits.append(time.time() - started)

            with connect(dsn, autocommit=True) as observer:
                runner_thread = threading.Thread(target=run)
                runner_thread.start()
                _wait_until_a_lock_request_is_waiting(observer, "AccessExclusiveLock")
                writer_thread = threading.Thread(target=late_writer)  # arrives while the migration is queued
                writer_thread.start()
                runner_thread.join(30)
                writer_thread.join(30)
                holder.rollback()
                holder.close()

                exc = result.get("exc")
                assert isinstance(exc, migrate.MigrationLockContention), repr(exc)
                text = str(exc)
                assert "APPLIED NOTHING" in text and "re-run" in text and "safe" in text, text
                assert "on any of 2 attempts" in text and "idle in transaction" in text, text
                # A query text must never be in the message: only pid/role/state/age.
                assert "LOCK TABLE" not in text, text
                # THE POINT: the late writer was released after about ONE attempt's wait, not 30 s.
                assert waits and waits[0] < 2.9, waits
                # and the database: migration 1 applied (it needs no lock), migration 2 did NOT
                with connect(dsn) as check:
                    assert _history(check) == (1,)
                    assert not _has_column(check)

    def test_the_positive_twin_it_retries_and_succeeds_once_the_holder_lets_go(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            holder = _open(dsn)
            holder.cursor().execute("LOCK TABLE rem_t IN ROW EXCLUSIVE MODE")
            pauses: list = []

            def release_on_first_pause(seconds):
                pauses.append(seconds)
                holder.rollback()  # the long transaction finishes during the pause

            with connect(dsn) as runner:
                done = migrate.migrate(
                    runner, migrations, ddl_lock_timeout="1s", ddl_lock_attempts=3, sleep=release_on_first_pause
                )
            holder.close()
            assert done == (1, 2)
            assert len(pauses) == 1 and 0.5 <= pauses[0] <= 2.0, pauses
            with connect(dsn) as check:
                assert _history(check) == (1, 2) and _has_column(check)

    def test_only_a_lock_timeout_is_retried(self, tmp_path):
        failing = "-- MIGRATION-ASSERT: to_regclass('rem_never') IS NOT NULL\nSELECT 1/0;\n"
        migrations = _migrations(tmp_path, ("0002_boom.sql", failing))
        pauses: list = []
        with scratch_database() as dsn:
            with connect(dsn) as runner:
                with pytest.raises(Exception) as caught:  # noqa: B017 -- the server's own error
                    migrate.migrate(runner, migrations, ddl_lock_attempts=5, sleep=pauses.append)
                runner.rollback()
            assert getattr(caught.value, "sqlstate", None) == "22012", repr(caught.value)
            assert pauses == [], "a non-lock error must fail on the first attempt"
            with connect(dsn) as check:
                assert _history(check) == (1,)

    def test_the_runner_lock_wait_is_the_one_given_and_no_session_setting_or_lock_outlives_the_run(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            with connect(dsn) as runner:
                with runner.cursor() as cur:
                    cur.execute("SHOW lock_timeout")
                    before = cur.fetchone()[0]
                migrate.migrate(runner, migrations, lock_timeout="45s", ddl_lock_timeout="2s")
                with runner.cursor() as cur:
                    cur.execute("SHOW lock_timeout")
                    assert cur.fetchone()[0] == before  # every bound was SET LOCAL to a transaction
                    cur.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
                    assert cur.fetchone()[0] == 0  # transaction-scoped: nothing for a pooler to strand

    def test_a_runner_waiting_for_another_runner_refuses_after_the_given_wait_and_applies_nothing(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            holder = _open(dsn)
            holder.cursor().execute(
                "SELECT pg_advisory_xact_lock(%s)", (migrate.ADVISORY_LOCK_KEY,)
            )  # a runner mid-migration
            try:
                with connect(dsn) as runner:
                    started = time.time()
                    with pytest.raises(migrate.MigrationLockUnavailable):
                        migrate.migrate(runner, migrations, lock_timeout="1s")
                    assert 0.8 < time.time() - started < 4.0
                    runner.rollback()
                    assert _history_or_none(runner) is None  # not even the history table: it applied NOTHING
            finally:
                holder.rollback()
                holder.close()


def _history_or_none(connection):
    with connection.cursor() as cur:
        cur.execute("SELECT to_regclass('schema_migrations')")
        return cur.fetchone()[0]


class TestManyRunnersRacingApplyEachMigrationExactlyOnce:
    def test_six_runners_three_times_over(self):
        for _round in range(3):
            results: list = []

            def run(dsn):
                try:
                    with connect(dsn) as connection:
                        results.append(migrate.migrate(connection, lock_timeout="60s"))
                except Exception as exc:  # noqa: BLE001 -- asserted below
                    results.append(exc)

            with scratch_database("rem_race") as dsn:
                threads = [threading.Thread(target=run, args=(dsn,)) for _ in range(6)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(300)
                assert len(results) == 6, results
                errors = [r for r in results if isinstance(r, Exception)]
                assert not errors, errors
                applied = sorted(v for r in results for v in r)
                expected = sorted(m.version for m in migrate.discover())
                assert applied == expected, (applied, expected)  # each version applied by exactly one runner
                with connect(dsn) as check:
                    assert _history(check) == tuple(expected)
                    assert migrate.inspect_state(check).ok


class TestAFailedMigrationReleasesTheRunnerLockWithoutHelpFromTheCaller:
    """FOUND IN REVIEW. The runner lock is transaction-scoped, so it lives until the transaction ends. The old session
    lock was released in a `finally`; a library caller that does NOT roll back after a failure must not be left holding
    the lock (and an aborted transaction) because of that."""

    def _advisory_locks(self, dsn):
        with connect(dsn, autocommit=True) as observer, observer.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
            )
            return cur.fetchone()[0]

    def test_a_failing_migration(self, tmp_path):
        boom = "-- MIGRATION-ASSERT: to_regclass('rem_never') IS NOT NULL\nSELECT 1/0;\n"
        migrations = _migrations(tmp_path, ("0002_boom.sql", boom))
        with scratch_database() as dsn:
            with connect(dsn) as runner:
                with pytest.raises(Exception):  # noqa: B017 -- the server's error
                    migrate.migrate(runner, migrations)
                # NO runner.rollback() here, on purpose
                assert self._advisory_locks(dsn) == 0
                assert runner.info.transaction_status.name == "IDLE", runner.info.transaction_status

    def test_an_edited_applied_migration(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            with connect(dsn) as runner:
                migrate.migrate(runner, migrations)
                edited = [
                    m if m.version != 2 else m.__class__(**{**m.__dict__, "checksum": "0" * 64}) for m in migrations
                ]
                # bypass the up-front pre-check so the check UNDER the lock is the one that fires
                original = migrate.read_history
                migrate.read_history = lambda c: ()
                try:
                    with pytest.raises(migrate.MigrationChecksumMismatch):
                        migrate.migrate(runner, edited)
                finally:
                    migrate.read_history = original
                assert self._advisory_locks(dsn) == 0
                assert runner.info.transaction_status.name == "IDLE"


class TestTheCommandLineReportsRefusalsWithoutATraceback:
    def _run(self, monkeypatch, capsys, dsn, migrations, *argv):
        monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", dsn)
        monkeypatch.setattr(migrate, "discover", lambda *a, **k: migrations)
        code = migrate.main(list(argv))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_a_migrations_own_refusal_is_exit_2_with_the_message_and_the_state(self, tmp_path, monkeypatch, capsys):
        refusing = (
            "-- MIGRATION-ASSERT: to_regclass('rem_never') IS NOT NULL\n"
            "DO $$ BEGIN RAISE EXCEPTION 'migration 0002 refused: 3 rows violate the rule; nothing was changed'; END $$;\n"
        )
        migrations = _migrations(tmp_path, ("0002_refuses.sql", refusing))
        with scratch_database() as dsn:
            code, out, err = self._run(monkeypatch, capsys, dsn, migrations, "--migrate")
            assert code == 2, (code, out, err)
            assert "REFUSED and changed nothing: migration 0002 refused: 3 rows violate the rule" in err, err
            assert "Traceback" not in err and 'File "' not in err, err
            assert "applied 1; pending 2" in err and "repeating it is safe" in err, err

    def test_any_other_database_error_is_exit_4_with_the_sqlstate_and_no_traceback(self, tmp_path, monkeypatch, capsys):
        boom = "-- MIGRATION-ASSERT: to_regclass('rem_never') IS NOT NULL\nSELECT 1/0;\n"
        migrations = _migrations(tmp_path, ("0002_boom.sql", boom))
        with scratch_database() as dsn:
            code, out, err = self._run(monkeypatch, capsys, dsn, migrations, "--migrate")
            assert code == 4, (code, out, err)
            assert "SQLSTATE 22012" in err and "division by zero" in err, err
            assert "Traceback" not in err, err

    def test_lock_contention_through_the_cli_is_exit_2_and_names_the_state(self, tmp_path, monkeypatch, capsys):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            holder = _open(dsn)
            holder.cursor().execute("LOCK TABLE rem_t IN ROW EXCLUSIVE MODE")
            try:
                code, out, err = self._run(
                    monkeypatch,
                    capsys,
                    dsn,
                    migrations,
                    "--migrate",
                    "--ddl-lock-timeout",
                    "500ms",
                    "--ddl-lock-attempts",
                    "1",
                )
            finally:
                holder.rollback()
                holder.close()
            assert code == 2, (code, out, err)
            assert "APPLIED NOTHING" in err and "applied 1; pending 2" in err, err
            assert "Traceback" not in err, err


class TestAnUnprivilegedRunnerIsToldWhichRoleToUse:
    def test_insufficient_privilege_is_exit_4_with_the_ownership_hint(self, tmp_path, monkeypatch, capsys):
        from psycopg.conninfo import make_conninfo

        migrations = _migrations(tmp_path)
        role, password = "rem_unprivileged_runner", "rem-pw"
        with scratch_database() as dsn:
            with connect(dsn, autocommit=True) as admin, admin.cursor() as cur:
                cur.execute(f'DROP ROLE IF EXISTS "{role}"')
                cur.execute(f"CREATE ROLE \"{role}\" LOGIN PASSWORD '{password}'")
            try:
                monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", make_conninfo(dsn, user=role, password=password))
                monkeypatch.setattr(migrate, "discover", lambda *a, **k: migrations)
                code = migrate.main(["--migrate"])
                err = capsys.readouterr().err
                assert code == 4, (code, err)
                assert "SQLSTATE 42501" in err and "OWNS the clinical tables" in err and "Traceback" not in err, err
            finally:
                with connect(dsn, autocommit=True) as admin, admin.cursor() as cur:
                    cur.execute(f'DROP ROLE IF EXISTS "{role}"')


class TestPreflightIsReadOnlyAndReportsWhatMatters:
    def test_it_reports_pending_other_runners_and_stalling_transactions_without_query_text(self, tmp_path):
        migrations = _migrations(tmp_path, ("0002_alter.sql", ALTER_SQL))
        with scratch_database() as dsn:
            _prepared(dsn)
            with connect(dsn) as runner:
                quiet = migrate.preflight(runner, migrations, min_open_seconds=3600)
                assert "pending migrations : 1, 2" in quiet and "another runner     : no" in quiet, quiet
                assert "older than 3600s : 0" in quiet, quiet

            other_runner = _open(dsn)
            other_runner.cursor().execute("SELECT pg_advisory_lock(%s)", (migrate.ADVISORY_LOCK_KEY,))
            open_writer = _open(dsn)
            open_writer.cursor().execute("SELECT 'patient-secret-literal'")
            try:
                with connect(dsn) as runner:
                    loud = migrate.preflight(runner, migrations, min_open_seconds=0)
            finally:
                open_writer.rollback()
                open_writer.close()
                other_runner.cursor().execute("SELECT pg_advisory_unlock(%s)", (migrate.ADVISORY_LOCK_KEY,))
                other_runner.close()
            assert "another runner     : YES" in loud, loud
            assert "older than 0s :" in loud and "RECOMMENDATION" in loud, loud
            assert "patient-secret-literal" not in loud, "preflight must never print query text"
            # read-only: nothing was applied by looking
            with connect(dsn) as check, check.cursor() as cur:
                cur.execute("SELECT to_regclass('schema_migrations')")
                assert cur.fetchone()[0] is None
