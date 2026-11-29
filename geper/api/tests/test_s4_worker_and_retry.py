"""
Work package S4: DBP-23, WRK-07, WRK-08, IDN-13. Real PostgreSQL, the real worker and retry scheduler, the stand-in engine
(a real subprocess) and a real SubmissionStore. Written to fail against the behaviour before the change; the negative controls
are in the S4 report.

DBP-23  a run document over the size limit is refused BEFORE any write, with a classified error, and the worker fails it ONCE
        with the non-transient `bij_ai_error_other` instead of retrying a write that can never succeed.
WRK-07  when the clinical write fails after a finished engine run, the validated output is kept with a note naming exactly
        what it is; a retry records THAT output without running the engine again, and does so only when every identity
        condition still holds.
WRK-08  a retry pass that finds the previous retry still queued or running is not counted as an attempt.
IDN-13  the retry worker reuses one system session per organisation instead of minting a new `sessions` row per pass.
"""

from __future__ import annotations

import json
import uuid
from unittest import mock

import pytest

from api import exception_retry_worker, submission_worker
from api.tests import test_processing_handoff as _h

api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
engine = _h.engine
worker = _h.worker
org_a = _h.org_a
vcf_path = _h.vcf_path
_cleanup_overrides = _h._cleanup_overrides
KEY_A = _h.KEY_A
NOTHING_RECORDED = _h.NOTHING_RECORDED
clinical_counts = _h.clinical_counts
submit = _h.submit
process = _h.process
q = _h.q
exception_rows = _h.exception_rows
schedule_rows = _h.schedule_rows


def failure_code(store, submission_id):
    """The submission's recorded failure code (the store's row model does not expose the column)."""
    import sqlite3

    with sqlite3.connect(store.db_path) as conn:
        return conn.execute("SELECT failure_code FROM submissions WHERE id = ?", (submission_id,)).fetchone()[0]


def _fail_the_clinical_write_once(dao, monkeypatch):
    """Make `record_pipeline_result` fail the way a database outage does, then work again."""
    real = dao.record_pipeline_result
    state = {"fail": True}

    def flaky(*args, **kwargs):
        if state["fail"]:
            raise RuntimeError("connection to the clinical database was lost")
        return real(*args, **kwargs)

    monkeypatch.setattr(dao, "record_pipeline_result", flaky)
    return state


# ─────────────────────────────────────────────────── DBP-23 ──────────────────────────────────────────────────────────
class TestTheRunDocumentSizeGuard:
    def test_a_document_over_the_limit_is_refused_before_it_is_serialised_into_a_write(self, monkeypatch):
        from clinical import data_access as da

        monkeypatch.setattr(da, "MAX_RUN_DOCUMENT_BYTES", 100)
        assert da.run_document_json({"a": 1}) == '{"a": 1}'
        with pytest.raises(da.RunDocumentTooLargeError, match="nothing was written"):
            da.run_document_json({"blob": "x" * 200})

    def test_the_limit_is_in_bytes_and_inclusive(self, monkeypatch):
        from clinical import data_access as da

        text = da.run_document_json({"k": "é"})
        monkeypatch.setattr(da, "MAX_RUN_DOCUMENT_BYTES", len(text.encode("utf-8")))
        assert da.run_document_json({"k": "é"}) == text  # exactly at the limit: allowed
        monkeypatch.setattr(da, "MAX_RUN_DOCUMENT_BYTES", len(text.encode("utf-8")) - 1)
        with pytest.raises(da.RunDocumentTooLargeError):
            da.run_document_json({"k": "é"})  # one byte over, counted in UTF-8 bytes not characters

    def test_the_worker_fails_it_once_with_a_non_transient_code_and_records_nothing(
        self, api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        from clinical import data_access as da

        monkeypatch.setattr(da, "MAX_RUN_DOCUMENT_BYTES", 50)
        sub_id = submit(api(org_a["org_id"], KEY_A), org_a, vcf_path)
        done = process(worker, store, sub_id)

        assert done.status == "failed"
        assert failure_code(store, sub_id) == "bij_ai_error_other", failure_code(store, sub_id)
        assert "could not be recorded" in done.error_message
        assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 0 for k in NOTHING_RECORDED}
        ((reason, _status, _message, attempts, next_retry_at),) = exception_rows(clinical_conn, org_a["order_id"])
        assert reason == "bij_ai_error_other" and next_retry_at is None, "must not be scheduled for a blind retry"
        assert len(engine.runs()) == 1


# ─────────────────────────────────────────────────── WRK-07 ──────────────────────────────────────────────────────────
class TestARecordFailureDoesNotCostAnotherEngineRun:
    def _first_attempt_fails_to_record(self, api, worker, store, dao, org, vcf_path, monkeypatch):
        state = _fail_the_clinical_write_once(dao, monkeypatch)
        sub_id = submit(api(org["org_id"], KEY_A), org, vcf_path)
        done = process(worker, store, sub_id)
        assert done.status == "failed" and failure_code(store, sub_id) == "clinical_record_write_failed"
        return sub_id, state

    def test_the_retry_records_the_saved_output_and_the_engine_runs_once(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, output_root, monkeypatch
    ):
        sub_id, state = self._first_attempt_fails_to_record(api, worker, store, dao, org_a, vcf_path, monkeypatch)
        assert (output_root / sub_id / submission_worker.RECORD_PENDING_FILENAME).is_file()
        assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 0 for k in NOTHING_RECORDED}

        state["fail"] = False  # the database is back
        assert store.requeue(sub_id)
        done = process(worker, store, sub_id)

        assert done.status == "complete", done.error_message
        assert len(engine.runs()) == 1, "the engine must NOT run again to record output it already produced"
        assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
        assert not (output_root / sub_id / submission_worker.RECORD_PENDING_FILENAME).exists(), "the note is spent"
        assert (output_root / sub_id / (submission_worker.RECORD_PENDING_FILENAME + ".recorded")).is_file()

    def test_the_recorded_document_is_exactly_what_the_first_attempt_produced(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, output_root, monkeypatch
    ):
        sub_id, state = self._first_attempt_fails_to_record(api, worker, store, dao, org_a, vcf_path, monkeypatch)
        saved = json.loads((output_root / sub_id / "geper_results.json").read_text(encoding="utf-8"))
        state["fail"] = False
        store.requeue(sub_id)
        process(worker, store, sub_id)
        (row,) = q(clinical_conn, "SELECT run_document FROM interpretations WHERE org_id = %s", (org_a["org_id"],))
        stored = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        assert stored == saved

    @pytest.mark.parametrize(
        "tamper", ["results_changed", "marker_for_another_submission", "marker_missing", "vcf_changed"]
    )
    def test_any_broken_condition_runs_the_engine_again_exactly_as_before(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, output_root, monkeypatch, tamper
    ):
        sub_id, state = self._first_attempt_fails_to_record(api, worker, store, dao, org_a, vcf_path, monkeypatch)
        out = output_root / sub_id
        marker = out / submission_worker.RECORD_PENDING_FILENAME
        if tamper == "results_changed":
            document = json.loads((out / "geper_results.json").read_text(encoding="utf-8"))
            document["tampered"] = True
            (out / "geper_results.json").write_text(json.dumps(document), encoding="utf-8")
        elif tamper == "marker_for_another_submission":
            note = json.loads(marker.read_text(encoding="utf-8"))
            note["submission_id"] = "some-other-submission"
            marker.write_text(json.dumps(note), encoding="utf-8")
        elif tamper == "marker_missing":
            marker.unlink()
        elif tamper == "vcf_changed":
            with open(vcf_path, "a", encoding="utf-8") as fh:
                fh.write("chr1\t2000\t.\tC\tG\t30\tPASS\t.\tGT\t0/1\n")

        state["fail"] = False
        store.requeue(sub_id)
        done = process(worker, store, sub_id)
        assert len(engine.runs()) == 2, f"{tamper}: the saved output must not be trusted"
        assert done.status == "complete", done.error_message

    def test_a_second_failure_keeps_the_note_for_the_next_retry(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, output_root, monkeypatch
    ):
        sub_id, state = self._first_attempt_fails_to_record(api, worker, store, dao, org_a, vcf_path, monkeypatch)
        store.requeue(sub_id)
        again = process(worker, store, sub_id)  # the database is still down
        assert again.status == "failed" and failure_code(store, sub_id) == "clinical_record_write_failed"
        assert len(engine.runs()) == 1
        assert (output_root / sub_id / submission_worker.RECORD_PENDING_FILENAME).is_file()
        state["fail"] = False
        store.requeue(sub_id)
        assert process(worker, store, sub_id).status == "complete"
        assert len(engine.runs()) == 1


# ─────────────────────────────────────────────────── WRK-08 ──────────────────────────────────────────────────────────
class TestRetryAccounting:
    def _failed_and_due(self, api, worker, store, clinical_conn, org, vcf_path, engine, monkeypatch):
        sub_id = _h._make_transient_failure(api, worker, store, clinical_conn, org, vcf_path, engine, monkeypatch)
        _h._make_retry_due(clinical_conn, org["order_id"])
        return sub_id

    def _attempts(self, clinical_conn, org):
        ((_r, _c, status, attempts, next_retry_at, _created),) = schedule_rows(clinical_conn, org["order_id"])
        return status, attempts, next_retry_at

    def test_a_pass_that_finds_the_earlier_retry_still_queued_is_not_counted(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id = self._failed_and_due(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
        system = dao._create_system_session(org_a["org_id"])

        dao.retry_scheduler(system, store)  # pass 1: re-queues, counts
        assert store.get_submission(sub_id).status == "queued"
        assert self._attempts(clinical_conn, org_a)[:2] == ("open", 1)

        _h._make_retry_due(clinical_conn, org_a["order_id"])
        dao.retry_scheduler(system, store)  # pass 2: nothing ran in between; the job is still queued
        status, attempts, next_retry_at = self._attempts(clinical_conn, org_a)
        assert (status, attempts) == ("open", 1), "an attempt was burned without any run"
        assert next_retry_at is not None and store.get_submission(sub_id).status == "queued"

    def test_a_real_retry_after_a_failed_run_is_still_counted_and_escalation_is_still_reachable(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id = self._failed_and_due(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
        system = dao._create_system_session(org_a["org_id"])
        for expected in (1, 2):
            dao.retry_scheduler(system, store)
            assert self._attempts(clinical_conn, org_a)[1] == expected
            process(worker, store, sub_id)  # the engine hangs again -> failed again, so the next pass can requeue
            assert store.get_submission(sub_id).status == "failed"
            _h._make_retry_due(clinical_conn, org_a["order_id"])

    def test_a_store_without_the_in_flight_check_keeps_the_earlier_behaviour(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        class OldStore:
            """Stands in for a store that predates `has_in_flight_submission`: only what the scheduler used to need."""

            def __init__(self, inner):
                self._inner = inner
                self.db_path = inner.db_path

            def __getattr__(self, name):
                if name == "has_in_flight_submission":
                    raise AttributeError(name)
                return getattr(self._inner, name)

        self._failed_and_due(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
        system = dao._create_system_session(org_a["org_id"])
        old = OldStore(store)
        dao.retry_scheduler(system, old)
        _h._make_retry_due(clinical_conn, org_a["order_id"])
        dao.retry_scheduler(system, old)
        assert self._attempts(clinical_conn, org_a)[1] == 2, "without the check every due pass counts, as before"

    def test_the_store_answers_in_flight_only_for_queued_or_running_rows_of_that_order(
        self, api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
    ):
        sub_id = self._failed_and_due(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
        org, order = str(org_a["org_id"]), str(org_a["order_id"])
        assert store.has_in_flight_submission(org, order) is False  # failed
        store.requeue(sub_id)
        assert store.has_in_flight_submission(org, order) is True  # queued
        assert store.has_in_flight_submission(org, str(uuid.uuid4())) is False  # another order
        assert store.has_in_flight_submission(str(uuid.uuid4()), order) is False  # another organisation


# ─────────────────────────────────────────────────── IDN-13 ──────────────────────────────────────────────────────────
class TestTheRetryWorkerReusesItsSystemSession:
    def _worker(self, orgs):
        fake = mock.MagicMock()
        fake.list_active_organisation_ids.return_value = orgs
        fake._create_system_session.side_effect = lambda org_id: mock.MagicMock(name=f"session-{org_id}")
        return exception_retry_worker.ExceptionRetryWorker(fake, submission_store=None), fake

    def test_a_hundred_passes_mint_one_session_per_organisation(self):
        orgs = [uuid.uuid4(), uuid.uuid4()]
        retry_worker, fake = self._worker(orgs)
        for _ in range(100):
            retry_worker._process_all_orgs()
        assert fake._create_system_session.call_count == 2
        assert fake.retry_scheduler.call_count == 200  # every pass still runs the scheduler for every organisation
        used = {call.args[0] for call in fake.retry_scheduler.call_args_list}
        assert len(used) == 2, "each organisation keeps ITS OWN session"

    def test_a_session_is_re_minted_after_the_reuse_window(self, monkeypatch):
        org = uuid.uuid4()
        retry_worker, fake = self._worker([org])
        clock = {"now": 1000.0}
        monkeypatch.setattr(exception_retry_worker.time, "monotonic", lambda: clock["now"])
        retry_worker._process_all_orgs()
        clock["now"] += exception_retry_worker._SYSTEM_SESSION_REUSE_SECONDS - 1
        retry_worker._process_all_orgs()
        assert fake._create_system_session.call_count == 1
        clock["now"] += 2
        retry_worker._process_all_orgs()
        assert fake._create_system_session.call_count == 2

    def test_the_window_is_well_inside_the_sessions_lifetime(self):
        from clinical.data_access import SESSION_ABSOLUTE_HOURS

        assert exception_retry_worker._SYSTEM_SESSION_REUSE_SECONDS <= SESSION_ABSOLUTE_HOURS * 3600 / 2

    def test_against_the_real_database_one_session_row_per_organisation(self, dao, clinical_conn, org_a):
        retry_worker = exception_retry_worker.ExceptionRetryWorker(dao, submission_store=None)
        before = q(clinical_conn, "SELECT count(*) FROM sessions WHERE org_id = %s", (org_a["org_id"],))[0][0]
        for _ in range(25):
            retry_worker._process_all_orgs()
        after = q(clinical_conn, "SELECT count(*) FROM sessions WHERE org_id = %s", (org_a["org_id"],))[0][0]
        assert after - before <= 1, f"{after - before} session rows were minted in 25 passes"
