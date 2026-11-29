"""
W9 (found by running the geper/api worker tests under the bound roles): `DataAccess.ping()` promises to NEVER RAISE. A background worker
asks it before every pass whether its connection is still alive, and treats False as "the database is unreachable" (the submission worker
counts the losses and exits non-zero after _DB_LOSS_LIMIT; the retry worker stops instead of looping on a dead connection).

B11's F-7 fix made every `@auditable(auditable=False)` read end its transaction when the data-access object is bound (`web` / `worker`): the
decorator commits after the method returns. For `ping()` on a LOST connection the method correctly returned False and then the decorator's
`commit()` raised `OperationalError: the connection is closed` -- so in the production tenant mode of both workers the probe raised instead
of answering False (in the legacy mode the old tests ran in, the decorator never commits, so the contract looked intact). The retry worker
catches the exception as "Worker loop error" and keeps looping on the dead connection.

The fix is in the decorator (a lost connection has nothing to commit; the read's answer stands). These tests pin the contract in every
tenant mode, and that a LIVE connection is still left with no open transaction (the reason the decorator commits at all).
"""

from __future__ import annotations

import pytest

from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    clinical_dsn,
    reset_the_login_throttle,
)

__fixtures__ = (clinical_dsn, reset_the_login_throttle)

MODES = ("legacy", "web", "worker")


@pytest.mark.parametrize("mode", MODES)
def test_ping_is_true_on_a_live_connection_and_leaves_no_transaction_open(clinical_dsn, mode):
    import psycopg
    from psycopg.pq import TransactionStatus

    from clinical.data_access import DataAccess

    connection = psycopg.connect(clinical_dsn, autocommit=False, connect_timeout=10)
    try:
        assert DataAccess(connection, tenant_mode=mode).ping() is True
        assert connection.info.transaction_status == TransactionStatus.IDLE, "no snapshot is held while a worker sleeps"
    finally:
        connection.close()


@pytest.mark.parametrize("mode", MODES)
def test_ping_is_false_and_does_not_raise_when_the_connection_is_closed(clinical_dsn, mode):
    import psycopg

    from clinical.data_access import DataAccess

    connection = psycopg.connect(clinical_dsn, autocommit=False, connect_timeout=10)
    dao = DataAccess(connection, tenant_mode=mode)
    assert dao.ping() is True
    connection.close()
    assert dao.ping() is False


@pytest.mark.parametrize("mode", MODES)
def test_ping_is_false_and_does_not_raise_when_the_server_ended_the_session(clinical_dsn, mode):
    """The failure a worker really meets: the connection object is still open on the client, the server side is gone."""
    import psycopg

    from clinical.data_access import DataAccess

    victim = psycopg.connect(clinical_dsn, autocommit=False, connect_timeout=10)
    killer = psycopg.connect(clinical_dsn, autocommit=True, connect_timeout=10)
    try:
        dao = DataAccess(victim, tenant_mode=mode)
        assert dao.ping() is True
        victim.execute("SELECT 1")
        pid = victim.info.backend_pid
        killer.execute("SELECT pg_terminate_backend(%s)", (pid,))
        assert dao.ping() is False
    finally:
        killer.close()
        victim.close()
