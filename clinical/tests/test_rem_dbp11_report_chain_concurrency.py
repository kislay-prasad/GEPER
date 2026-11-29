"""
clinical/tests/test_rem_dbp11_report_chain_concurrency.py
─────────────────────────────────────────────────────────
DBP-11, THE CODE HALF: concurrent retractions of one report leave EXACTLY ONE retraction, and concurrent amendments of one
original form ONE LINEAR chain. No migration is involved: the fix is that `retract_report` and `create_amendment` take
the report row's lock (`FOR NO KEY UPDATE`) before they read-then-insert, so callers take turns.

THE DEFECT, MEASURED BEFORE THE FIX (PostgreSQL 16, eight parallel callers with a barrier between read and insert):
8 retractions of one report; 8 amendments superseding one predecessor (a fork); 8 first amendments of one original.

THE ROWS. The deterministic row pauses the first caller INSIDE its transaction after its INSERT, starts the second, proves
(from pg_locks) that the second is WAITING on the first rather than reading past it, then lets the first commit. The
thread rows are the honest race. The planted-index rows show that, on the day the held uniqueness migration is approved,
a caller that somehow bypasses the lock gets the existing refusal and not a database error: the index is created by the
TEST (a stand-in for that migration), never by this change.
"""

# ruff: noqa: F811  (pytest fixtures are imported by name and re-used as parameters)
from __future__ import annotations

import threading
import time

import pytest

from clinical.data_access import BcryptHasher, DataAccess
from clinical.tests.test_w156_retraction_reachability import (  # noqa: F401  (fixtures and helpers)
    DSN,
    _retract_over_http,
    _staff_cookie,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    vcf,
    world,
)

RETRACTION_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS report_retractions_one_per_report ON report_retractions (org_id, report_id)"
)
FIRST_AMENDMENT_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS amendments_one_first_per_original ON amendments (org_id, original_report_id) "
    "WHERE supersedes_amendment_id IS NULL"
)


def _fresh_dao():
    import psycopg

    connection = psycopg.connect(DSN, autocommit=False, connect_timeout=10)
    return DataAccess(connection, password_hasher=BcryptHasher(rounds=4)), connection


def _scalar(sql, params=()):
    import psycopg

    with psycopg.connect(DSN) as c:
        return c.execute(sql, params).fetchone()[0]


def _run_together(count, target):
    barrier = threading.Barrier(count)
    outcomes = [None] * count

    def go(i):
        dao_i, connection = _fresh_dao()
        try:
            barrier.wait(30)
            outcomes[i] = ("ok", target(dao_i, i))
        except Exception as exc:  # noqa: BLE001 -- classified by the assertions
            outcomes[i] = ("error", exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    return outcomes


class TestRetractionsTakeTurns:
    def test_the_second_caller_waits_for_the_first_and_is_then_refused_cleanly(self, world, monkeypatch):
        a = world["a"]
        report = a["released_report"]
        session = a["approver"]
        first_inserted, let_first_commit = threading.Event(), threading.Event()
        original = DataAccess._record_retraction_notification_debts

        def pause_after_the_insert(self, *args, **kwargs):
            if not first_inserted.is_set():
                first_inserted.set()
                assert let_first_commit.wait(60)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(DataAccess, "_record_retraction_notification_debts", pause_after_the_insert)
        results = {}

        def call(name):
            d, c = _fresh_dao()
            try:
                results[name] = ("ok", d.retract_report(session, report, f"turn {name}"))
            except Exception as exc:  # noqa: BLE001
                results[name] = ("error", exc)
            finally:
                c.close()

        t1 = threading.Thread(target=call, args=("first",))
        t1.start()
        assert first_inserted.wait(30), "the first caller never reached its INSERT"
        t2 = threading.Thread(target=call, args=("second",))
        t2.start()
        deadline = time.time() + 20
        waiting = 0
        while time.time() < deadline and not waiting:
            waiting = _scalar(
                "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype IN ('transactionid', 'tuple')"
            )
            time.sleep(0.05)
        assert waiting, "the second caller was not blocked on the first: it is reading past an uncommitted retraction"
        let_first_commit.set()
        t1.join(60)
        t2.join(60)
        assert results["first"][0] == "ok", results
        assert results["second"][0] == "error" and isinstance(results["second"][1], ValueError), results
        assert "already retracted" in str(results["second"][1])
        assert _scalar("SELECT count(*) FROM report_retractions WHERE report_id = %s", (report,)) == 1

    def test_eight_simultaneous_retractions_leave_exactly_one(self, world):
        a = world["a"]
        report, session = a["released_report"], a["approver"]
        outcomes = _run_together(8, lambda d, i: d.retract_report(session, report, f"simultaneous {i}"))
        ok = [o for o in outcomes if o and o[0] == "ok"]
        refused = [o for o in outcomes if o and o[0] == "error"]
        assert len(ok) == 1, outcomes
        assert len(refused) == 7 and all(
            isinstance(o[1], ValueError) and "already retracted" in str(o[1]) for o in refused
        ), outcomes
        assert _scalar("SELECT count(*) FROM report_retractions WHERE report_id = %s", (report,)) == 1

    def test_it_works_as_the_application_role_with_its_existing_grants(self, world):
        a = world["a"]
        from clinical.tests import precutover

        precutover.apply_dsn(DSN)  # DATA-11 cutover: this test is about the legacy application role's grants (see precutover.py)
        d, c = _fresh_dao()
        try:
            c.execute("SET ROLE clinical_app")
            retraction_id = d.retract_report(a["approver"], a["approved_report"], "as the application role")
            c.execute("RESET ROLE")
        finally:
            c.close()
        assert retraction_id is not None
        assert _scalar("SELECT count(*) FROM report_retractions WHERE report_id = %s", (a["approved_report"],)) == 1

    def test_a_planted_unique_index_turns_a_bypassed_lock_into_the_existing_refusal(self, world, monkeypatch):
        a = world["a"]
        report, session = a["approved_report"], a["approver"]
        import psycopg

        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute(RETRACTION_INDEX)  # stands in for the HELD migration 0012
        d, c = _fresh_dao()
        try:
            d.retract_report(session, report, "the winner")
            monkeypatch.setattr(DataAccess, "_read_retraction_row", lambda self, s, r: None)  # a stale read
            with pytest.raises(ValueError, match="already retracted"):
                d.retract_report(session, report, "the loser that read before the winner committed")
        finally:
            c.close()
        assert _scalar("SELECT count(*) FROM report_retractions WHERE report_id = %s", (report,)) == 1

    def test_other_unique_violations_are_not_translated(self):
        class Boom(Exception):
            sqlstate = "23505"

            class diag:  # noqa: N801
                constraint_name = "some_other_constraint"

        assert not DataAccess._is_unique_violation_of(Boom(), frozenset({"report_retractions_one_per_report"}))
        Boom.diag.constraint_name = "report_retractions_one_per_report"
        assert DataAccess._is_unique_violation_of(Boom(), frozenset({"report_retractions_one_per_report"}))
        Boom.sqlstate = "23503"
        assert not DataAccess._is_unique_violation_of(Boom(), frozenset({"report_retractions_one_per_report"}))


class TestAmendmentsFormOneLinearChain:
    def _chain(self, original):
        import psycopg

        with psycopg.connect(DSN) as c:
            return c.execute(
                "SELECT id, supersedes_amendment_id FROM amendments WHERE original_report_id = %s", (original,)
            ).fetchall()

    def test_six_simultaneous_amendments_are_a_single_chain_with_no_fork(self, world):
        a = world["a"]
        original, session = a["released_report"], a["approver"]
        outcomes = _run_together(6, lambda d, i: d.create_amendment(session, original, f"amend {i}"))
        assert all(o and o[0] == "ok" for o in outcomes), outcomes
        rows = self._chain(original)
        assert len(rows) == 6
        ids = {r[0] for r in rows}
        predecessors = [r[1] for r in rows]
        assert predecessors.count(None) == 1, "exactly one first amendment"
        non_null = [p for p in predecessors if p is not None]
        assert len(non_null) == len(set(non_null)), "no two amendments may supersede the same predecessor (a fork)"
        assert set(non_null) <= ids and len(non_null) == 5
        # linear: walking from the head reaches every row exactly once
        by_pred = {r[1]: r[0] for r in rows}
        walked, cursor = 0, None
        while cursor in by_pred:
            cursor = by_pred[cursor]
            walked += 1
        assert walked == 6

    def test_a_planted_unique_index_turns_a_stale_chain_read_into_a_retry_message(self, world, monkeypatch):
        a = world["a"]
        original, session = a["approved_report"], a["approver"]
        import psycopg

        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute(FIRST_AMENDMENT_INDEX)  # stands in for the HELD migration 0012
        d, c = _fresh_dao()
        try:
            d.create_amendment(session, original, "the first")
            real = DataAccess._query_one

            def stale(self, sql, params=()):
                if "FROM amendments a" in sql:
                    return None  # claims no amendment exists yet: the loser's stale view
                return real(self, sql, params)

            monkeypatch.setattr(DataAccess, "_query_one", stale)
            with pytest.raises(ValueError, match="amended by another request"):
                d.create_amendment(session, original, "the loser")
        finally:
            c.close()
        assert len(self._chain(original)) == 1


class TestTheHttpRouteIsConsistentUnderConcurrency:
    def test_eight_simultaneous_requests_give_one_201_and_seven_json_400s_and_no_500(self, clinical_dsn, world):
        from fastapi.testclient import TestClient

        from clinical.app import app

        a = world["a"]
        client = TestClient(app, raise_server_exceptions=False)
        cookie = _staff_cookie(client, a["org_id"], a["approver_email"])
        statuses = [None] * 8
        bodies = [None] * 8
        barrier = threading.Barrier(8)

        def go(i):
            local = TestClient(app, raise_server_exceptions=False)
            barrier.wait(30)
            r = _retract_over_http(local, cookie, a["released_report"], reason=f"http {i}")
            statuses[i], bodies[i] = r.status_code, r

        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        assert sorted(statuses) == [201] + [400] * 7, statuses
        for r in bodies:
            if r.status_code == 400:
                assert (
                    r.headers["content-type"].startswith("application/json")
                    and "already retracted" in r.json()["detail"]
                )
        assert _scalar("SELECT count(*) FROM report_retractions WHERE report_id = %s", (a["released_report"],)) == 1
