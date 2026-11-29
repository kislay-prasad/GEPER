"""
WRK-07, recovery half. When the clinical database is unreachable at the moment a run fails, the failure's clinical exception
cannot be written, so nothing scheduled a retry and an operator had to notice the `failed` row. Now the submission row
carries `exception_recorded_at` (worker-local SQLite, additive) and the retry worker gives every unconfirmed failure its
exception once the database answers; the existing retry then re-queues it and the worker records the saved output, so the
engine does not run again.

Failure injection, restart, duplicate-recovery and concurrency are all exercised against a real PostgreSQL with the real
workers and the stand-in engine as a real subprocess. Pure store behaviour needs no database.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta

import pytest

from api import exception_retry_worker as erw
from api import failure_exceptions
from api.submission_store import SubmissionStore
from api.tests import test_processing_handoff as _h

api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
engine = _h.engine
worker = _h.worker
org_a = _h.org_a
org_b = _h.org_b
vcf_path = _h.vcf_path
_cleanup_overrides = _h._cleanup_overrides
KEY_A = _h.KEY_A
NOTHING_RECORDED = _h.NOTHING_RECORDED
clinical_counts = _h.clinical_counts
submit = _h.submit
process = _h.process
q = _h.q

CODE = "clinical_record_write_failed"


@pytest.fixture
def clinical_dsn_for_threads():
    dsn = os.environ.get("CLINICAL_TEST_DSN")
    if not dsn:
        pytest.skip("CLINICAL_TEST_DSN not set")
    return dsn


def _row(store, name):
    with sqlite3.connect(store.db_path) as conn:
        return conn.execute(
            "SELECT status, failure_code, exception_recorded_at FROM submissions WHERE id = ?", (name,)
        ).fetchone()


def _failed(store, org, order_id, key, *, code=CODE, age_days=0):
    sub = store.create_submission(
        org_id=str(org),
        order_id=str(order_id),
        sample_id=str(uuid.uuid4()),
        submission_key=key,
        vcf_path="/x.vcf",
        assembly="GRCh38",
        sample_ref="s",
        consent_ref="c",
    )
    store.update_status(sub.id, "failed", error_message="boom", failure_code=code)
    if age_days:
        old = (datetime.utcnow() - timedelta(days=age_days)).isoformat()
        with sqlite3.connect(store.db_path) as conn:
            conn.execute("UPDATE submissions SET updated_at = ? WHERE id = ?", (old, sub.id))
    return sub.id


# ───────────────────────────────────────── the store (no database) ──────────────────────────────────────────────────
class TestTheLocalStoreColumn:
    def test_a_store_file_from_before_the_column_gets_it_and_old_failures_are_treated_as_handled(self, tmp_path):
        path = tmp_path / "old.db"
        with sqlite3.connect(path) as conn:  # the schema as it was before this column, with a failed and a queued row
            conn.execute(
                "CREATE TABLE submissions (id TEXT PRIMARY KEY, org_id TEXT NOT NULL, order_id TEXT, submission_key TEXT NOT NULL, "
                "vcf_path TEXT NOT NULL, assembly TEXT NOT NULL, sample_ref TEXT NOT NULL, consent_ref TEXT NOT NULL, "
                "status TEXT NOT NULL, interpretation_id TEXT, run_document_ref TEXT, error_message TEXT, hpo_terms TEXT, "
                "qc_metrics TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, sample_id TEXT, failure_code TEXT, "
                "claimed_by TEXT, attempts INTEGER NOT NULL DEFAULT 0, UNIQUE(org_id, submission_key))"
            )
            for sid, status in (("f1", "failed"), ("q1", "queued")):
                conn.execute(
                    "INSERT INTO submissions (id, org_id, order_id, submission_key, vcf_path, assembly, sample_ref, consent_ref, "
                    "status, created_at, updated_at, failure_code) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        sid,
                        "o",
                        "ord",
                        sid,
                        "/v",
                        "GRCh38",
                        "s",
                        "c",
                        status,
                        "2026-01-01T00:00:00",
                        "2026-01-02T00:00:00",
                        CODE,
                    ),
                )
        reopened = SubmissionStore(path)
        assert _row(reopened, "f1")[2] == "2026-01-02T00:00:00", "an old failure is treated as already handled"
        assert _row(reopened, "q1")[2] is None
        SubmissionStore(path)  # opening again changes nothing and does not fail
        assert _row(SubmissionStore(path), "f1")[2] == "2026-01-02T00:00:00"

    def test_every_status_change_resets_the_marker_and_only_a_failed_row_can_be_marked(self, store):
        sid = _failed(store, uuid.uuid4(), uuid.uuid4(), "k1")
        assert _row(store, sid)[2] is None
        assert store.mark_exception_recorded(sid) is True
        assert store.mark_exception_recorded(sid) is False, "idempotent"
        store.update_status(sid, "failed", error_message="again", failure_code=CODE)  # a NEW failure
        assert _row(store, sid)[2] is None
        store.update_status(sid, "queued")
        assert store.mark_exception_recorded(sid) is False, "a row that is not failed is not marked"

    def test_the_selection_is_bounded_scoped_and_in_window(self, store):
        org, other = uuid.uuid4(), uuid.uuid4()
        ids = [_failed(store, org, uuid.uuid4(), f"k{i}") for i in range(5)]
        _failed(store, other, uuid.uuid4(), "other-org")
        _failed(store, org, uuid.uuid4(), "old", age_days=30)
        _failed(store, org, uuid.uuid4(), "other-code", code="not_a_known_code")
        no_order = store.create_submission(
            org_id=str(org),
            order_id=None,
            sample_id=None,
            submission_key="no-order",
            vcf_path="/x",
            assembly="GRCh38",
            sample_ref="s",
            consent_ref="c",
        )
        store.update_status(no_order.id, "failed", error_message="x", failure_code=CODE)
        since = (datetime.utcnow() - timedelta(days=7)).isoformat()
        rows = store.failed_without_exception(str(org), since, [CODE], 3)
        assert len(rows) == 3 and [r[0] for r in rows] == ids[:3], "oldest first, at most the limit"
        everything = store.failed_without_exception(str(org), since, [CODE], 100)
        assert {r[0] for r in everything} == set(ids), (
            "other organisation, old, unknown-code and no-order rows excluded"
        )
        assert store.failed_without_exception(str(org), since, [], 10) == []


# ───────────────────────────────────────── recovery against PostgreSQL ───────────────────────────────────────────────
def _outage(dao, monkeypatch):
    """The clinical database 'goes down' for the worker from the moment the run's result is about to be written."""
    state = {"recovered": False, "down": False}
    real_record, real_system = dao.record_pipeline_result, dao._create_system_session

    def record(*a, **k):
        if not state["recovered"]:
            state["down"] = True
            raise RuntimeError("connection to the clinical database was lost")
        return real_record(*a, **k)

    def system(*a, **k):
        if state["down"] and not state["recovered"]:
            raise RuntimeError("connection to the clinical database was lost")
        return real_system(*a, **k)

    monkeypatch.setattr(dao, "record_pipeline_result", record)
    monkeypatch.setattr(dao, "_create_system_session", system)
    return state


def _due(conn, order_id):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE exceptions SET next_retry_at = now() - interval '1 minute' WHERE order_id = %s AND status = 'open'",
            (order_id,),
        )
    conn.commit()


def _exceptions(conn, order_id):
    return q(conn, "SELECT reason_code, status FROM exceptions WHERE order_id = %s", (order_id,))


class TestRecoveryAfterAnOutage:
    def _fail_during_outage(self, api, worker, store, dao, org, vcf_path, engine, monkeypatch):
        state = _outage(dao, monkeypatch)
        sub_id = submit(api(org["org_id"], KEY_A), org, vcf_path)
        done = process(worker, store, sub_id)
        assert done.status == "failed" and len(engine.runs()) == 1
        assert _row(store, sub_id) == ("failed", CODE, None), "failed, and its exception is NOT confirmed"
        return sub_id, state

    def test_the_failure_gets_its_exception_then_is_retried_and_the_engine_runs_once(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id, state = self._fail_during_outage(api, worker, store, dao, org_a, vcf_path, engine, monkeypatch)
        assert _exceptions(clinical_conn, org_a["order_id"]) == [], "the outage swallowed the exception (the gap)"
        state["recovered"] = True  # the database is back

        retry = erw.ExceptionRetryWorker(dao, store)
        retry._process_all_orgs()
        assert _exceptions(clinical_conn, org_a["order_id"]) == [(CODE, "open")]
        marker = _row(store, sub_id)[2]
        assert marker is not None and not marker.startswith("claimed:"), "the exception is now confirmed"
        assert store.get_submission(sub_id).status == "failed", "recovery only creates the record; it never re-queues"
        assert len(engine.runs()) == 1, "recovery never runs an engine"

        _due(clinical_conn, org_a["order_id"])
        retry._process_all_orgs()  # the existing scheduler re-queues it
        assert store.get_submission(sub_id).status == "queued"
        done = process(worker, store, sub_id)
        assert done.status == "complete", done.error_message
        assert len(engine.runs()) == 1, "recovery must never re-run an engine execution that already finished"
        assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}

    def test_a_restart_between_failure_and_recovery_changes_nothing(
        self, api, worker, store, store_path, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id, state = self._fail_during_outage(api, worker, store, dao, org_a, vcf_path, engine, monkeypatch)
        state["recovered"] = True
        restarted_store = SubmissionStore(store_path)  # a new process: no in-memory state survives
        erw.ExceptionRetryWorker(dao, restarted_store)._process_all_orgs()
        assert _exceptions(clinical_conn, org_a["order_id"]) == [(CODE, "open")]
        assert _row(restarted_store, sub_id)[2] is not None

    def test_running_recovery_repeatedly_leaves_one_exception_and_one_creation_event(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id, state = self._fail_during_outage(api, worker, store, dao, org_a, vcf_path, engine, monkeypatch)
        state["recovered"] = True
        retry = erw.ExceptionRetryWorker(dao, store)
        for _ in range(4):
            retry._process_all_orgs()
        assert _exceptions(clinical_conn, org_a["order_id"]) == [(CODE, "open")]
        (events,) = q(clinical_conn, "SELECT count(*) FROM exception_events WHERE action = 'open'")[0:1]
        assert events[0] == 1, "no repeated OPEN/REOPEN events once the marker is set"
        assert len(engine.runs()) == 1

    def test_two_recovery_passes_running_at_once_leave_one_exception(
        self, api, worker, store, dao, clinical_conn, clinical_dsn_for_threads, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id, state = self._fail_during_outage(api, worker, store, dao, org_a, vcf_path, engine, monkeypatch)
        state["recovered"] = True
        import psycopg

        from api.tests.test_worker_clinical_link import _PlainHasher
        from clinical.data_access import DataAccess, SystemClock

        errors, results = [], []
        barrier = threading.Barrier(2)

        def one_pass():
            connection = psycopg.connect(clinical_dsn_for_threads, autocommit=False, connect_timeout=10)
            try:
                own = DataAccess(connection, clock=SystemClock(), password_hasher=_PlainHasher())
                retry = erw.ExceptionRetryWorker(own, SubmissionStore(store.db_path))
                session = own._create_system_session(org_a["org_id"])
                barrier.wait(timeout=30)
                results.append(retry.recover_failures_without_exception(org_a["org_id"], session))
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))
            finally:
                connection.close()

        threads = [threading.Thread(target=one_pass) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
        assert _exceptions(clinical_conn, org_a["order_id"]) == [(CODE, "open")], "concurrent recovery created two"
        assert _row(store, sub_id)[2] is not None

    def test_another_organisations_failure_is_never_touched(
        self, api, worker, store, dao, clinical_conn, org_a, org_b, vcf_path, engine, monkeypatch
    ):
        sub_id, state = self._fail_during_outage(api, worker, store, dao, org_a, vcf_path, engine, monkeypatch)
        state["recovered"] = True
        other = _failed(store, org_b["org_id"], org_b["order_id"], "b-failure")
        erw.ExceptionRetryWorker(dao, store).recover_failures_without_exception(
            org_a["org_id"], dao._create_system_session(org_a["org_id"])
        )
        assert _row(store, other)[2] is None, "org_b's row was not handled by org_a's pass"
        assert _exceptions(clinical_conn, org_b["order_id"]) == []

    def test_a_failure_with_no_outage_is_confirmed_immediately_as_before(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        monkeypatch.setattr(_h.submission_worker, "INTERPRETATION_TIMEOUT_SECONDS", 2)
        engine.mode("hang")
        sub_id = submit(api(org_a["org_id"], KEY_A), org_a, vcf_path)
        assert process(worker, store, sub_id).status == "failed"
        marker = _row(store, sub_id)[2]
        assert marker is not None and not marker.startswith("claimed:"), "the worker CONFIRMED the exception it created"
        assert [r[0] for r in _exceptions(clinical_conn, org_a["order_id"])] == ["bij_ai_timeout"]


class TestTheBounds:
    def _pass(self, dao, store, org):
        retry = erw.ExceptionRetryWorker(dao, store)
        return retry, retry.recover_failures_without_exception(org["org_id"], dao._create_system_session(org["org_id"]))

    def test_at_most_twenty_per_pass_oldest_first_and_nothing_beyond_seven_days(self, store, dao, org_a):
        ghost_orders = [
            uuid.uuid4() for _ in range(25)
        ]  # no such order: recovered as an audit record (the unlinked path)
        ids = [_failed(store, org_a["org_id"], ghost_orders[i], f"k{i}") for i in range(25)]
        old = _failed(store, org_a["org_id"], uuid.uuid4(), "too-old", age_days=8)
        retry, first = self._pass(dao, store, org_a)
        assert first == erw.RECOVERY_PER_PASS == 20
        assert all(_row(store, i)[2] is not None for i in ids[:20]) and all(_row(store, i)[2] is None for i in ids[20:])
        _, second = self._pass(dao, store, org_a)
        assert second == 5
        assert _row(store, old)[2] is None, "older than seven days is left for an operator"
        _, third = self._pass(dao, store, org_a)
        assert third == 0

    def test_a_row_that_keeps_failing_waits_and_does_not_starve_the_rows_behind_it(
        self, store, dao, org_a, monkeypatch
    ):
        first = _failed(store, org_a["org_id"], uuid.uuid4(), "poison")
        others = [_failed(store, org_a["org_id"], uuid.uuid4(), f"ok{i}") for i in range(3)]
        real = failure_exceptions.record_failure_exception
        calls = []

        def flaky(data_access, session, **kw):
            calls.append(kw["submission_id"])
            if kw["submission_id"] == first:
                raise RuntimeError("cannot be created")
            return real(data_access, session, **kw)

        monkeypatch.setattr(failure_exceptions, "record_failure_exception", flaky)
        retry = erw.ExceptionRetryWorker(dao, store)
        session = dao._create_system_session(org_a["org_id"])
        assert retry.recover_failures_without_exception(org_a["org_id"], session) == 3
        assert all(_row(store, i)[2] is not None for i in others) and _row(store, first)[2] is None
        calls.clear()
        retry.recover_failures_without_exception(org_a["org_id"], session)
        assert first not in calls, "the failing row waits instead of being retried on the next pass"
        clock = {"t": erw.time.monotonic() if hasattr(erw, "time") else 0}
        import time as _t

        real_monotonic = _t.monotonic
        monkeypatch.setattr(_t, "monotonic", lambda: real_monotonic() + erw._RECOVERY_RETRY_FLOOR_SECONDS + 1)
        calls.clear()
        retry.recover_failures_without_exception(org_a["org_id"], session)
        assert first in calls, "after its delay it is tried again"
        del clock


class TestTheCreationClaim:
    """Two creators can reach the same failure at once (the worker at failure time, the recovery pass). One atomic UPDATE in
    the local store decides who creates, because creating twice yields two open exceptions."""

    def test_exactly_one_caller_wins_and_a_stale_claim_can_be_taken_over(self, store):
        sid = _failed(store, uuid.uuid4(), uuid.uuid4(), "claim-me")
        assert store.claim_exception_creation(sid) is True
        assert store.claim_exception_creation(sid) is False, "a live claim is exclusive"
        assert _row(store, sid)[2].startswith("claimed:")
        stale = (datetime.utcnow() - timedelta(seconds=store.CLAIM_STALE_SECONDS + 5)).isoformat()
        with sqlite3.connect(store.db_path) as conn:
            conn.execute("UPDATE submissions SET exception_recorded_at = ? WHERE id = ?", ("claimed:" + stale, sid))
        assert store.claim_exception_creation(sid) is True, "an abandoned claim (older than the limit) is taken over"
        store.release_exception_claim(sid)
        assert _row(store, sid)[2] is None
        assert store.claim_exception_creation(sid) is True
        assert store.mark_exception_recorded(sid) is True, "a claim is confirmed by marking"
        assert store.claim_exception_creation(sid) is False, "a confirmed row cannot be claimed again"

    def test_only_a_failed_row_can_be_claimed(self, store):
        sid = _failed(store, uuid.uuid4(), uuid.uuid4(), "not-failed")
        store.update_status(sid, "queued")
        assert store.claim_exception_creation(sid) is False

    def test_a_row_under_a_live_claim_is_not_offered_to_the_recovery_pass(self, store, dao, org_a):
        sid = _failed(store, org_a["org_id"], uuid.uuid4(), "being-created")
        assert store.claim_exception_creation(sid)
        retry = erw.ExceptionRetryWorker(dao, store)
        assert (
            retry.recover_failures_without_exception(org_a["org_id"], dao._create_system_session(org_a["org_id"])) == 0
        )
        assert _row(store, sid)[2].startswith("claimed:"), "the other creator's claim is left alone"

    def test_a_failed_attempt_gives_the_claim_back(self, store, dao, org_a, monkeypatch):
        sid = _failed(store, org_a["org_id"], uuid.uuid4(), "retry-me")

        def boom(*a, **k):
            raise RuntimeError("database unreachable")

        monkeypatch.setattr(failure_exceptions, "record_failure_exception", boom)
        retry = erw.ExceptionRetryWorker(dao, store)
        assert (
            retry.recover_failures_without_exception(org_a["org_id"], dao._create_system_session(org_a["org_id"])) == 0
        )
        assert _row(store, sid)[2] is None, "unconfirmed again, so a later pass can retry it"
