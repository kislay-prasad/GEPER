"""
clinical/tests/rem_pooler_harness.py
────────────────────────────────────
OPT-IN CHECK of the migration runner's lock through a TRANSACTION POOLER (PgBouncer). A script, not a pytest module (no
`test_` prefix): the clinical suite runs with CLINICAL_REQUIRE_DB=1, where a skipped test is a failure, and this check
needs a service the repository does not ship.

MEASURED, with PgBouncer 1.22.0 in `pool_mode = transaction` and ONE server connection: runner A took the old SESSION
advisory lock and runner B, a separate client, ALSO got it. Both clients were served by the same server session, and a
session advisory lock is re-entrant inside a session, so "exactly one runner" was silently false. The runner now takes a
TRANSACTION-scoped lock inside each migration's own transaction, which a transaction pooler cannot split. A second
finding from the same experiment: psycopg's server-side prepared statements fail behind a pooler that has
max_prepared_statements = 0 (`prepared statement "_pg3_0" does not exist`), so the migration and bootstrap commands
connect with `prepare_threshold=None`.

USAGE (throwaway server only; it creates and drops its own scratch databases):
    CLINICAL_TEST_DB_DISPOSABLE=1 \\
    CLINICAL_TEST_DSN=postgresql://USER:PW@HOST:PORT/postgres \\          the REAL server (superuser or database creator)
    CLINICAL_POOLER_TXN_DSN=postgresql://USER@HOST:6435/postgres \\       transaction-mode pooler, pool size >= 2
    CLINICAL_POOLER_TXN1_DSN=postgresql://USER@HOST:6433/postgres \\      (optional) transaction-mode pool of exactly ONE
    CLINICAL_POOLER_SESSION_DSN=postgresql://USER@HOST:6434/postgres \\   (optional) session-mode pooler
    python -m clinical.tests.rem_pooler_harness
Both poolers must forward to the same server. Exit 0 when every executed check holds, 1 otherwise; checks whose DSN is
not given are reported as NOT RUN, never as passed.

GETTING A PGBOUNCER WITHOUT INSTALLING ANYTHING SYSTEM-WIDE (Debian/Ubuntu): `apt-get download pgbouncer libcares2
libevent-2.1-7t64`, `dpkg-deb -x` each into a scratch directory, run `pgbouncer` as a non-root user with a config such as
`[databases] * = host=<PG host> port=<PG port>` / `listen_addr=127.0.0.1` / `listen_port=<P>` / `auth_type=trust` /
`auth_file=<userlist.txt with the server password>` / `pool_mode=transaction` / `default_pool_size=4`.
NOT RUN IN CI today: a CI job would have to add a PgBouncer service.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import traceback

import psycopg
from psycopg.conninfo import make_conninfo

from clinical import migrate


def _admin():
    return psycopg.connect(os.environ["CLINICAL_TEST_DSN"], autocommit=True)


def _scratch():
    name = f"pooler_{secrets.token_hex(3)}"
    with _admin() as c:
        c.execute(f'CREATE DATABASE "{name}"')
    return name


def _drop(name):
    with _admin() as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _dsn(base, name):
    return make_conninfo(base, dbname=name)


def _connect(dsn):
    return psycopg.connect(dsn, autocommit=False, prepare_threshold=None)


def check_refuses_while_another_runner_holds_the_lock(pooler, name):
    holder = psycopg.connect(_dsn(os.environ["CLINICAL_TEST_DSN"], name), autocommit=False)
    holder.execute("SELECT pg_advisory_xact_lock(%s)", (migrate.ADVISORY_LOCK_KEY,))
    try:
        with _connect(_dsn(pooler, name)) as runner:
            try:
                migrate.migrate(runner, lock_timeout="1s")
            except migrate.MigrationLockUnavailable:
                return True, "refused"
            return False, "the pooled runner was NOT refused while another runner held the lock"
    finally:
        holder.rollback()
        holder.close()


def check_concurrent_runners_apply_each_migration_once(pooler, name):
    results: list = []

    def run():
        try:
            with _connect(_dsn(pooler, name)) as connection:
                results.append(migrate.migrate(connection, lock_timeout="60s"))
        except Exception as exc:  # noqa: BLE001
            results.append(exc)

    threads = [threading.Thread(target=run) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(300)
    errors = [r for r in results if isinstance(r, Exception)]
    expected = sorted(m.version for m in migrate.discover())
    applied = sorted(v for r in results if not isinstance(r, Exception) for v in r)
    ok = len(results) == 6 and not errors and applied == expected
    return ok, f"6 runners; errors={[repr(e) for e in errors]}; applied={applied}"


def check_repeat_applies_nothing(pooler, name):
    with _connect(_dsn(pooler, name)) as connection:
        first = migrate.migrate(connection)
    with _connect(_dsn(pooler, name)) as connection:
        second = migrate.migrate(connection)
    return bool(first) and second == (), f"first run applied {first}; the repeat applied {second}"


def check_legacy_session_lock_lets_two_runners_in(pooler, name):
    """CHARACTERISATION of the OLD behaviour: expected to show the break. `migrate()` no longer uses `_acquire`."""
    first, second = _connect(_dsn(pooler, name)), _connect(_dsn(pooler, name))
    try:
        migrate._acquire(first, "2s")
        try:
            migrate._acquire(second, "2s")
            return True, "the legacy session lock admitted BOTH runners (the reason it was replaced)"
        except migrate.MigrationLockUnavailable:
            return False, "the legacy lock held; the characterisation no longer applies"
    finally:
        for connection in (first, second):
            try:
                connection.rollback()
                connection.close()
            except Exception:  # noqa: BLE001
                pass


PLAN = (
    (
        "CLINICAL_POOLER_TXN_DSN",
        "transaction pool >=2: a runner refuses while another holds the lock",
        check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "CLINICAL_POOLER_TXN_DSN",
        "transaction pool >=2: 6 concurrent runners, each migration exactly once",
        check_concurrent_runners_apply_each_migration_once,
    ),
    ("CLINICAL_POOLER_TXN_DSN", "transaction pool >=2: the repeat run applies nothing", check_repeat_applies_nothing),
    (
        "CLINICAL_POOLER_TXN1_DSN",
        "transaction pool of ONE: the CURRENT runner still refuses",
        check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "CLINICAL_POOLER_TXN1_DSN",
        "transaction pool of ONE: 6 concurrent runners, each migration exactly once",
        check_concurrent_runners_apply_each_migration_once,
    ),
    (
        "CLINICAL_POOLER_TXN1_DSN",
        "transaction pool of ONE: the LEGACY session lock admits two runners (characterisation)",
        check_legacy_session_lock_lets_two_runners_in,
    ),
    (
        "CLINICAL_POOLER_SESSION_DSN",
        "session pool: a runner refuses while another holds the lock",
        check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "CLINICAL_POOLER_SESSION_DSN",
        "session pool: 6 concurrent runners, each migration exactly once",
        check_concurrent_runners_apply_each_migration_once,
    ),
)


def main() -> int:
    if os.environ.get("CLINICAL_TEST_DB_DISPOSABLE") != "1" or not os.environ.get("CLINICAL_TEST_DSN"):
        print(
            "refusing to run: set CLINICAL_TEST_DB_DISPOSABLE=1 and CLINICAL_TEST_DSN (a throwaway server)",
            file=sys.stderr,
        )
        return 2
    rows, failed = [], False
    for env, label, check in PLAN:
        pooler = os.environ.get(env)
        if not pooler:
            rows.append({"check": label, "result": "NOT RUN", "why": f"{env} not set"})
            continue
        name = _scratch()
        try:
            ok, detail = check(pooler, name)
        except Exception:  # noqa: BLE001
            ok, detail = False, traceback.format_exc(limit=3)
        finally:
            _drop(name)
        failed = failed or not ok
        rows.append({"check": label, "result": "PASS" if ok else "FAIL", "detail": detail})
    print(json.dumps(rows, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
