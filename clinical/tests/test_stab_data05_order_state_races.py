"""
DATA-05: order state transitions lock the order row. (Stabilisation sprint.)

BEFORE (reproduced deterministically by the audit): `receive_sample` read the order's state, a concurrent `cancel_order` committed
`cancelled`, and `receive_sample` then inserted its sample and moved the order back to `sample_awaited`: a cancelled order with a
sample, and `check_order_data` no longer reporting `order_cancelled`, so the worker's preflight analysed a cancelled order. The same
shape let `place_order` overwrite `cancelled` with `placed`.

HOW THESE ROWS ARE DETERMINISTIC: connection A takes the order's row lock the way a competing transaction does (raw SQL, NOT
committed). The act under test is started on another connection in a thread and the test waits until PostgreSQL reports it is
BLOCKED on a lock; only then does A commit. If the act did not lock the row it would not block, and the row says so.
"""

import threading
import time

import psycopg
import pytest

from clinical.data_access import DataAccess
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    DSN,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)


def _new_order(dao, conn, a, place=True):
    tid = dao.create_test(a["admin"], f"Panel-{time.time_ns()}", "GRCh38", ["BRCA1"])
    oid = dao.create_order(a["orderer"], a["patient"], tid, "testing", a["consent"])
    if place:
        dao.place_order(a["orderer"], oid)
    conn.commit()
    return oid


def _blocked(observer, pid, seconds=20.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        row = observer.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (pid,)).fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


def _compete(dao_factory_session, act, hold_sql, hold_params):
    """Run `act(dao2)` on its own connection while connection A holds the order row with `hold_sql` uncommitted. Returns the
    outcome of `act` (value or exception) after A commits."""
    holder = psycopg.connect(DSN, autocommit=False)
    runner = psycopg.connect(DSN, autocommit=False)
    observer = psycopg.connect(DSN, autocommit=True)
    outcome = {}
    try:
        pid = runner.execute("SELECT pg_backend_pid()").fetchone()[0]
        runner.rollback()
        holder.execute(hold_sql, hold_params)  # A: holds the row, uncommitted

        def run():
            try:
                outcome["value"] = act(DataAccess(runner))
            except Exception as exc:  # noqa: BLE001 -- the outcome IS the observation
                outcome["error"] = exc

        t = threading.Thread(target=run)
        t.start()
        outcome["blocked"] = _blocked(observer, pid)
        holder.commit()
        t.join(60)
        assert not t.is_alive()
    finally:
        for c in (holder, runner, observer):
            c.close()
    return outcome


class TestReceiveVersusCancel:
    def test_a_sample_cannot_be_received_for_an_order_that_was_cancelled_meanwhile(self, dao, world, conn):
        a = world["a"]
        oid = _new_order(dao, conn, a, place=True)
        out = _compete(
            None,
            lambda d: d.receive_sample(a["labtech"], oid, "blood"),
            "UPDATE orders SET state = 'cancelled', cancelled_at = now() WHERE order_id = %s",
            (oid,),
        )
        assert out["blocked"], "receive_sample must wait on the order row (it did not lock it)"
        assert isinstance(out.get("error"), ValueError) and "cancelled" in str(out["error"]), out
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM orders WHERE order_id = %s", (oid,))
            assert cur.fetchone()[0] == "cancelled", "the cancelled order must not be moved back to sample_awaited"
            cur.execute("SELECT count(*) FROM samples WHERE order_id = %s", (oid,))
            assert cur.fetchone()[0] == 0, "and no sample may be attached to it"
        conn.rollback()


class TestPlaceVersusCancel:
    def test_a_cancelled_draft_cannot_be_placed(self, dao, world, conn):
        a = world["a"]
        oid = _new_order(dao, conn, a, place=False)
        out = _compete(
            None,
            lambda d: d.place_order(a["orderer"], oid),
            "UPDATE orders SET state = 'cancelled', cancelled_at = now() WHERE order_id = %s",
            (oid,),
        )
        assert out["blocked"]
        assert isinstance(out.get("error"), ValueError), out
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM orders WHERE order_id = %s", (oid,))
            assert cur.fetchone()[0] == "cancelled"
        conn.rollback()


class TestCancelVersusReceive:
    def test_a_cancel_waits_for_a_receipt_in_flight_and_then_sees_its_state(self, dao, world, conn):
        a = world["a"]
        oid = _new_order(dao, conn, a, place=True)
        out = _compete(
            None,
            lambda d: d.cancel_order(a["orderer"], oid),
            "UPDATE orders SET state = 'sample_awaited' WHERE order_id = %s",
            (oid,),
        )
        assert out["blocked"], "cancel_order must wait on the order row"
        assert "error" not in out, out
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM orders WHERE order_id = %s", (oid,))
            assert cur.fetchone()[0] == "cancelled"
        conn.rollback()


class TestSequentialBehaviourIsUnchanged:
    def test_place_receive_cancel_in_order(self, dao, world, conn):
        a = world["a"]
        oid = _new_order(dao, conn, a, place=False)
        dao.place_order(a["orderer"], oid)
        sid = dao.receive_sample(a["labtech"], oid, "blood")
        assert sid is not None
        dao.cancel_order(a["orderer"], oid)
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM orders WHERE order_id = %s", (oid,))
            assert cur.fetchone()[0] == "cancelled"
        with pytest.raises(ValueError):
            dao.cancel_order(a["orderer"], oid)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
