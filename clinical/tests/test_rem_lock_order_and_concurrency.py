"""
clinical/tests/test_rem_lock_order_and_concurrency.py
─────────────────────────────────────────────────────
MIGRATION 0013'S LOCK ORDER, PROVED AGAINST A REAL SERVER WITH INTERLEAVINGS THE TEST CONTROLS (nothing is raced).

THE FINDING THIS CLOSES. The first 0013 locked `test_genes` before `tests`, `orders` before `samples`, and held the
`sessions` lock for the whole migration. A transaction that writes tables in the opposite order deadlocks with a migration
that locks them in this one, and `create_test` (tests THEN test_genes) and `receive_sample` (samples THEN orders) do. The
order is now a contract (see the file's header and `test_rem_lock_order_contract.py`).

HOW EACH ROW IS DETERMINISTIC. An application-shaped transaction takes its FIRST lock and stops. The migration is started
and the test waits, from `pg_locks`, until the migration is genuinely WAITING. Only then does the application transaction
take its SECOND lock (the step that would close a cycle) and commit. A deadlock, if the order were wrong, would be reported
by PostgreSQL within `deadlock_timeout` (1 s) as SQLSTATE 40P01 on one side; the rows assert that neither side sees it and
that the migration applies. No sleeps decide the outcome: they only bound how long a hang could last.

WHAT THIS DOES AND DOES NOT PROVE. It proves ordering against the six multi-table writers a static scan found, plus the
audit_log-last convention, and that `sessions`/`users` are not locked while the slow index builds run. It does NOT prove that
no deadlock is possible with any other path (nested or dynamic calls, other services, owner-run scripts): NOT VERIFIED, and
it would need production-like traffic against a production-sized copy.

THE HARNESS IS ITSELF CHECKED: a toy migration that locks two tables in the opposite order of the application transaction
DOES deadlock here (`TestTheHarnessCanSeeAnInversion`), so a pass elsewhere is not a harness that cannot fail.
"""

from __future__ import annotations

import threading
import time

import pytest

from clinical import migrate
from clinical.tests import test_dbp32_migration_0013_actor_integrity_and_indexes as t13
from clinical.tests.migration_db import connect, require_psycopg, scratch_database

AUDIT_PREBUILD = 'CREATE INDEX CONCURRENTLY audit_org_timestamp ON audit_log (org_id, "timestamp", log_id)'


def _open(dsn):
    import psycopg

    return psycopg.connect(dsn, autocommit=False)


def _ready(dsn):
    """Version 12, one organisation with a row in every actor table, and the audit index pre-built (the operator step), so
    an audit row written during a scenario is accepted rather than refused."""
    t13._at(dsn, 12)
    with connect(dsn) as c, c.cursor() as cur:
        ids = t13._world(cur, genes_have_org=False)
        c.commit()
    with connect(dsn, autocommit=True) as c:
        c.execute(AUDIT_PREBUILD)
    return ids


def _waiting_on(observer, pid, seconds=20.0):
    """The relation the backend `pid` is currently waiting for a lock on, or None if it never waits."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        row = observer.execute(
            "SELECT relation::regclass::text FROM pg_locks WHERE pid = %s AND NOT granted AND locktype = 'relation'",
            (pid,),
        ).fetchone()
        if row:
            return row[0]
        time.sleep(0.05)
    return None


BLOCKS_WRITERS = ("ShareLock", "ShareRowExclusiveLock", "ExclusiveLock", "AccessExclusiveLock")


def _two_sessions(dsn):
    """Add a second session row and return (first, other): one for the in-flight request to hold, one for a new request."""
    with connect(dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at) "
            "SELECT user_id, org_id, now(), now() + interval '1 day', now() FROM sessions LIMIT 1"
        )
        rows = [r[0] for r in c.execute("SELECT session_id FROM sessions ORDER BY session_id").fetchall()]
    return rows[0], rows[1]


def _wait_until_polling(observer, pid, seconds=30.0):
    """Block until backend `pid` is inside pg_sleep: the migration's sessions step, polling instead of queueing."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        row = observer.execute("SELECT wait_event FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone()
        if row and row[0] == "PgSleep":
            return True
        time.sleep(0.02)
    raise AssertionError("the migration never reached its sessions poll")


def _held_by(observer, pid):
    """Tables on which the backend `pid` holds a lock that BLOCKS WRITERS. (Its read locks, ACCESS SHARE, from the refusal
    check are held to the end of the transaction too, but they do not block an INSERT or UPDATE and are not counted.)"""
    rows = observer.execute(
        "SELECT c.relname FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
        "WHERE l.pid = %s AND l.granted AND l.locktype = 'relation' AND l.mode = ANY(%s) AND c.relkind = 'r'",
        (pid, list(BLOCKS_WRITERS)),
    ).fetchall()
    return {r[0] for r in rows}


def _new_relations(observer, pid):
    """Relations the backend holds locks on that other sessions cannot see yet: the indexes it has built and not committed."""
    return observer.execute(
        "SELECT count(*) FROM pg_locks l WHERE l.pid = %s AND l.granted AND l.locktype = 'relation' "
        "AND NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid = l.relation)",
        (pid,),
    ).fetchone()[0]


class _Migration:
    """Runs migrate.migrate in a thread on its own connection; records the result or the exception."""

    def __init__(self, dsn, **kwargs):
        self.connection = _open(dsn)
        self.pid = self.connection.execute("SELECT pg_backend_pid()").fetchone()[0]
        self.connection.rollback()
        self.result = None
        self.error = None
        kwargs.setdefault("ddl_lock_timeout", "30s")
        kwargs.setdefault("ddl_lock_attempts", 1)
        self._kwargs = kwargs
        self.thread = threading.Thread(target=self._run)

    def _run(self):
        try:
            # These rows test migration 0013's lock order: they apply the set UP TO 0013 only (0014-0017 are additive tables and
            # grants with their own tests in test_stab_migrations_0014_0017.py).
            upto_0013 = tuple(m for m in migrate.discover() if m.version <= 13)
            self.result = migrate.migrate(self.connection, upto_0013, **self._kwargs)
        except Exception as exc:  # noqa: BLE001 -- asserted by the rows
            self.error = exc

    def start(self):
        self.thread.start()

    def finish(self):
        self.thread.join(90)
        assert not self.thread.is_alive(), "the migration hung"
        self.connection.close()


def _app_transaction(dsn, first, second):
    """An application-shaped transaction: take the FIRST lock, return a callable that takes the SECOND and commits."""
    conn = _open(dsn)
    conn.execute(first)
    outcome = {}

    def finish():
        try:
            conn.execute(second)
            conn.commit()
            outcome["ok"] = True
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
        finally:
            conn.close()
        return outcome

    return finish


def _no_deadlock(outcome, migration):
    for who, error in (("application", outcome.get("error")), ("migration", migration.error)):
        assert getattr(error, "sqlstate", None) != "40P01", f"DEADLOCK: the {who} transaction was chosen as the victim"
    assert outcome.get("ok") is True, outcome
    assert migration.error is None, repr(migration.error)
    assert migration.result == (13,), migration.result


# The application write orders found by the scan, as (first statement, second statement). Each takes ROW EXCLUSIVE on the
# first table, stops, and later writes the second table: the shape that closes a cycle with a migration that locks the
# second before the first. `x = x` updates take the same locks as a real change without needing valid new values.
APP_ORDERS = {
    "create_test: tests THEN test_genes": (
        "INSERT INTO tests (test_id, org_id, name, assembly, approved_by, approved_at, created_at) "
        "SELECT gen_random_uuid(), org_id, 'late', 'GRCh38', approved_by, now(), now() FROM tests LIMIT 1",
        "INSERT INTO test_genes (gene_id, test_id, gene, added_at, added_by) "
        "SELECT gen_random_uuid(), test_id, 'LATE', now(), added_by FROM test_genes LIMIT 1",
    ),
    "receive_sample: samples THEN orders": (
        "UPDATE samples SET created_at = created_at",
        "UPDATE orders SET created_at = created_at",
    ),
    "login / set_user_disabled: users THEN sessions": (
        "UPDATE users SET updated_at = updated_at",
        "UPDATE sessions SET last_activity_at = last_activity_at",
    ),
    "provision_organisation: users THEN role_assignments": (
        "UPDATE users SET updated_at = updated_at",
        "UPDATE role_assignments SET assigned_at = assigned_at",
    ),
    "_create_system_session: role_assignments THEN sessions": (
        "UPDATE role_assignments SET assigned_at = assigned_at",
        "UPDATE sessions SET last_activity_at = last_activity_at",
    ),
    "any audited act: orders THEN audit_log": (
        "UPDATE orders SET created_at = created_at",
        "INSERT INTO audit_log (\"timestamp\", action, outcome) VALUES (now(), 'rem_probe', 'success')",
    ),
}


class TestApplicationWriteOrdersDoNotDeadlockWithTheMigration:
    @pytest.mark.parametrize("name", list(APP_ORDERS))
    def test_the_migration_waits_for_the_first_lock_and_the_application_finishes_without_a_deadlock(self, name):
        first, second = APP_ORDERS[name]
        with scratch_database("rem_lock") as dsn:
            _ready(dsn)
            with connect(dsn, autocommit=True) as observer:
                finish = _app_transaction(dsn, first, second)
                migration = _Migration(dsn)
                migration.start()
                waited_on = _waiting_on(observer, migration.pid)
                assert waited_on is not None, (
                    "the migration never reached a lock that the application transaction holds"
                )
                outcome = finish()
                migration.finish()
        _no_deadlock(outcome, migration)


class TestSessionsAndUsersAreLockedLate:
    def test_while_the_index_builds_are_waiting_neither_sessions_nor_users_are_locked_or_blocked(self):
        with scratch_database("rem_lock") as dsn:
            _ready(dsn)
            holder = _open(dsn)
            holder.execute("LOCK TABLE fastq_sets IN ROW EXCLUSIVE MODE")  # an ingest transaction in flight
            with connect(dsn, autocommit=True) as observer:
                migration = _Migration(dsn)
                migration.start()
                assert _waiting_on(observer, migration.pid) == "fastq_sets"
                held = _held_by(observer, migration.pid)
                assert {"tests", "test_genes", "samples", "orders", "consents"} <= held, held
                assert not ({"users", "sessions", "role_assignments"} & held), held
                assert _new_relations(observer, migration.pid) < 3, "the index builds have not started yet"
                with _open(dsn) as probe:  # an authenticated request and a login, while the slow phase is stuck
                    probe.execute("SET LOCAL lock_timeout = '1s'")
                    probe.execute("UPDATE sessions SET last_activity_at = last_activity_at")
                    probe.execute("UPDATE users SET updated_at = updated_at")
                    probe.commit()
                holder.rollback()
                holder.close()
                migration.finish()
            assert migration.error is None, repr(migration.error)
            assert migration.result == (13,)

    def test_sessions_is_the_last_table_the_migration_asks_for_and_the_index_builds_are_already_done(self):
        """An authenticated request is in flight (a ROW EXCLUSIVE lock on sessions). The migration reaches its sessions step with
        everything else locked and the index builds done, and POLLS (NOWAIT + pg_sleep): it is not enqueued behind that request, so
        a NEW authenticated request, which would queue behind a waiting lock request, goes straight through. When the request
        ends the migration takes the lock and finishes."""
        with scratch_database("rem_lock") as dsn:
            _ready(dsn)
            first, other = _two_sessions(dsn)
            blocker = _open(dsn)
            blocker.execute(
                "UPDATE sessions SET last_activity_at = last_activity_at WHERE session_id = %s", (first,)
            )  # an authenticated request in flight
            with connect(dsn, autocommit=True) as observer:
                migration = _Migration(dsn)
                migration.start()
                _wait_until_polling(observer, migration.pid)
                held = _held_by(observer, migration.pid)
                assert {"tests", "test_genes", "samples", "orders", "consents", "users", "role_assignments"} <= held, (
                    held
                )
                assert _new_relations(observer, migration.pid) >= 3, "the three index builds ran before this step"
                assert _waiting_on(observer, migration.pid, seconds=0.5) is None, (
                    "the migration must not be queued on sessions"
                )
                with _open(dsn) as probe:  # a NEW authenticated request while the migration is polling
                    probe.execute("SET LOCAL lock_timeout = '1s'")
                    t0 = time.monotonic()
                    probe.execute(
                        "UPDATE sessions SET last_activity_at = last_activity_at WHERE session_id = %s", (other,)
                    )
                    probe.commit()
                    assert time.monotonic() - t0 < 1.0, (
                        "a new session write was queued behind the migration's lock request"
                    )
                blocker.commit()
                blocker.close()
                migration.finish()
            assert migration.error is None, repr(migration.error)
            assert migration.result == (13,)

    def test_a_session_write_that_never_ends_makes_the_migration_give_up_cleanly_and_never_blocks_requests(self):
        """The failure mode of the poll: nothing ever releases a session row. Each attempt raises lock_not_available after the lock timeout (2 s here),
        the runner rolls back and retries, then refuses with MigrationLockContention (exit 2 on the CLI) having applied nothing,
        and a stream of authenticated requests on OTHER sessions was never delayed: that is the point of not queueing."""
        with scratch_database("rem_lock") as dsn:
            _ready(dsn)
            with connect(dsn, autocommit=True) as c:
                c.execute(
                    "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at) "
                    "SELECT user_id, org_id, now(), now() + interval '1 day', now() FROM sessions LIMIT 1"
                )
                first, other = [
                    r[0] for r in c.execute("SELECT session_id FROM sessions ORDER BY session_id").fetchall()
                ][:2]
            blocker = _open(dsn)
            blocker.execute("UPDATE sessions SET last_activity_at = last_activity_at WHERE session_id = %s", (first,))
            latencies: list = []
            stop = threading.Event()

            def requests():
                with _open(dsn) as p:
                    while not stop.is_set():
                        t0 = time.monotonic()
                        p.execute("UPDATE sessions SET last_activity_at = now() WHERE session_id = %s", (other,))
                        p.commit()
                        latencies.append(time.monotonic() - t0)
                        time.sleep(0.02)

            stream = threading.Thread(target=requests)
            migration = _Migration(dsn, ddl_lock_attempts=2, ddl_lock_timeout="2s")
            stream.start()
            migration.start()
            migration.thread.join(90)
            stop.set()
            stream.join(10)
            assert not migration.thread.is_alive()
            assert isinstance(migration.error, migrate.MigrationLockContention), repr(migration.error)
            assert len(latencies) > 100 and max(latencies) < 1.0, (len(latencies), max(latencies))
            with connect(dsn) as c:
                assert [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")][-1] == 12
                assert c.execute("SELECT to_regclass('sessions_terminated_by_user_fk')").fetchone()[0] is None
            blocker.rollback()
            blocker.close()
            migration.connection.close()

    def test_invalid_data_is_refused_before_any_write_lock_is_taken(self):
        psycopg = require_psycopg()
        with scratch_database("rem_lock") as dsn:
            ids = _ready(dsn)
            with connect(dsn) as c, c.cursor() as cur:
                cur.execute("SET session_replication_role = replica")
                t13._set_actor(cur, "orders", "order_id", "ordered_by", "", ids["ub"])  # a user of ANOTHER organisation
                cur.execute("SET session_replication_role = DEFAULT")
                c.commit()
            holder = _open(dsn)
            holder.execute("LOCK TABLE tests IN ROW EXCLUSIVE MODE")  # would block a tests lock, if one were requested
            with connect(dsn, autocommit=True) as observer:
                migration = _Migration(dsn, ddl_lock_timeout="30s")
                migration.start()
                migration.thread.join(30)
                assert not migration.thread.is_alive(), "the refusal must not wait for a lock it does not need"
                assert isinstance(migration.error, psycopg.errors.RaiseException), repr(migration.error)
                assert "orders.ordered_by=1" in str(migration.error)
                assert (
                    observer.execute(
                        "SELECT count(*) FROM pg_locks WHERE pid = %s AND NOT granted", (migration.pid,)
                    ).fetchone()[0]
                    == 0
                )
            holder.rollback()
            holder.close()
            migration.finish()


class TestTheHarnessCanSeeAnInversion:
    """A toy migration that locks the tables in the OPPOSITE order of the application transaction. If this does not
    deadlock, none of the 'no deadlock' rows above would mean anything."""

    def _toy(self, dsn, order):
        with connect(dsn, autocommit=True) as c:
            c.execute("CREATE TABLE rem_a (x int); CREATE TABLE rem_b (x int)")
        app = _open(dsn)
        app.execute("LOCK TABLE rem_a IN ROW EXCLUSIVE MODE")  # the application's FIRST table
        result = {}

        def migration():
            conn = _open(dsn)
            result["pid"] = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
            try:
                for table in order:
                    conn.execute(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE")
                conn.commit()
                result["ok"] = True
            except Exception as exc:  # noqa: BLE001
                result["error"] = exc
                conn.rollback()
            finally:
                conn.close()

        thread = threading.Thread(target=migration)
        thread.start()
        deadline = time.time() + 20
        while time.time() < deadline and "pid" not in result:
            time.sleep(0.05)
        # the migration holds what it locked FIRST and waits for the second. TST-N14: wait until the server SHOWS that its first
        # lock exists (granted, or queued behind the application's), instead of sleeping and hoping half a second was enough.
        with connect(dsn, autocommit=True) as observer:
            deadline = time.time() + 20
            while time.time() < deadline:
                if observer.execute(
                    "SELECT count(*) FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
                    "WHERE l.pid = %s AND c.relname IN ('rem_a', 'rem_b')",
                    (result["pid"],),
                ).fetchone()[0]:
                    break
                time.sleep(0.02)
            else:
                raise AssertionError("the migration never reached its first lock")
        outcome = {}
        try:
            app.execute("LOCK TABLE rem_b IN ROW EXCLUSIVE MODE")  # the application's SECOND table
            app.commit()
            outcome["ok"] = True
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc
            app.rollback()
        app.close()
        thread.join(30)
        return outcome, result

    def test_the_opposite_order_deadlocks(self):
        with scratch_database("rem_lock") as dsn:
            # the migration locks b THEN a: the inversion of the application's a THEN b
            outcome, result = self._toy(dsn, ("rem_b", "rem_a"))
        victims = [e for e in (outcome.get("error"), result.get("error")) if getattr(e, "sqlstate", None) == "40P01"]
        assert victims, (outcome, result)

    def test_the_same_order_does_not(self):
        with scratch_database("rem_lock") as dsn:
            outcome, result = self._toy(dsn, ("rem_a", "rem_b"))
        assert outcome.get("ok") is True and result.get("ok") is True, (outcome, result)
