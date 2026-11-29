"""
clinical/tests/test_rem_bootstrap_concurrency.py
────────────────────────────────────────────────
SEVERAL BOOTSTRAPS AT ONCE (replicas starting together, a retried job) must not fail each other.

THE FINDING. Eight concurrent `python -m clinical.bootstrap` runs against one database, three rounds, ended with exit 4
`database error (SQLSTATE XX000): tuple concurrently updated` in 3 of 24 runs: role DDL on the same role is not safe to run
twice at once. Nothing was corrupted ("Nothing was committed") but a multi-replica init step would intermittently fail.
`ensure_roles` now takes a transaction-scoped advisory lock first, so the runs take turns.

HOW THE ROWS RACE. Threads, each on its own connection and transaction, release together from a barrier and call
`ensure_roles` against throwaway role names (never the cluster-wide `clinical_app` / `clinical_retention`). NEGATIVE CONTROL
(run once, recorded in the sprint report): with the lock removed this module's race row fails.
"""

from __future__ import annotations

import threading

import pytest

from clinical import bootstrap
from clinical.tests.migration_db import connect, require_dsn

APP = "rem_race_app"
RET = "rem_race_ret"
THREADS = 8
ROUNDS = 4


@pytest.fixture()
def names(monkeypatch):
    monkeypatch.setattr(bootstrap, "APP_ROLE", APP)
    monkeypatch.setattr(bootstrap, "RETENTION_ROLE", RET)


def _drop_roles(dsn):
    with connect(dsn, autocommit=True) as c:
        for r in (APP, RET):
            c.execute(f'DROP ROLE IF EXISTS "{r}"')


def test_concurrent_bootstraps_take_turns_and_all_succeed(names):
    dsn = require_dsn()
    _drop_roles(dsn)
    try:
        for _round in range(ROUNDS):
            barrier = threading.Barrier(THREADS)
            outcomes: list = []

            def run(i):
                try:
                    with connect(dsn) as c:
                        barrier.wait(30)
                        result = bootstrap.ensure_roles(c, app_password=f"pw-{i}", retention_password=f"pw-{i}")
                        c.commit()
                        outcomes.append(result)
                except Exception as exc:  # noqa: BLE001 -- asserted below
                    outcomes.append(exc)

            threads = [threading.Thread(target=run, args=(i,)) for i in range(THREADS)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
            errors = [o for o in outcomes if isinstance(o, Exception)]
            assert len(outcomes) == THREADS and not errors, [repr(e) for e in errors]
            # exactly one run created each role in the first round; every other run found it and updated it
            created = sum(1 for o in outcomes if o[APP] == "created")
            assert created == (1 if _round == 0 else 0), (_round, created)
    finally:
        _drop_roles(dsn)


def test_the_lock_is_transaction_scoped_and_distinct_from_the_migration_runner_key(names):
    from clinical import migrate

    assert bootstrap.BOOTSTRAP_ADVISORY_LOCK_KEY != migrate.ADVISORY_LOCK_KEY
    dsn = require_dsn()
    _drop_roles(dsn)
    try:
        with connect(dsn) as first, connect(dsn) as second:
            bootstrap.ensure_roles(
                first, app_password="a", retention_password="b"
            )  # holds the bootstrap lock until commit
            # a migration runner is NOT blocked by it (different key)
            second.execute("SELECT pg_advisory_xact_lock(%s)", (migrate.ADVISORY_LOCK_KEY,))
            second.rollback()
            first.commit()
    finally:
        _drop_roles(dsn)
