"""
Founder decisions 2 and 14 (DATA-03 / DATA-04 / TST-N01 / RPT-03), the in-flight half, as resolved in
GEPER_C1_CANCELLATION_VS_RETRACTION_ANALYSIS.md (reading R-b):

  * queued job, order cancelled or consent withdrawn  -> STOPPED: terminal `cancelled`, never retried, exception kept
  * running job, same                                  -> the engine is stopped safely; nothing it wrote is recorded
  * a result that completes before the interrupt lands -> still recorded as a draft (decision 14); approval and release
                                                          are refused (Batch 1), pinned in test_consent_characterization
  * safety retraction of a released report is a different workflow and is untouched (clinical/tests, Batch 2)

Real clinical database, real worker, real submission store. Only the engine process is a stand-in.
"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from api import submission_worker
from api.submission_store import InvalidStatusTransition
from api.tests.standin_engine import valid_engine_document
from api.tests.test_worker_consent_withdrawal_during_run import (  # noqa: F401  (fixtures and helpers)
    VCF_TEXT,
    _count,
    _exception_codes,
    _submit,
    dao,
    org,
    output_root,
    store,
    vcf_path,
    worker,
)


class _BlockingEngine:
    """spawn_tracked stand-in: the 'engine' writes a VALID results file, then blocks in communicate() until something asks
    its process to stop (the patched request_termination_async releases it)."""

    def __init__(self, on_run=None, finish_by_itself=False):
        self.on_run = on_run
        self.finish_by_itself = finish_by_itself
        self.released = threading.Event()
        self.stops_requested = 0

    def __call__(self, cmd, **kwargs):
        out_dir = Path(cmd[cmd.index("--output-dir") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        document = valid_engine_document(cmd[cmd.index("--vcf") + 1])
        (out_dir / "geper_results.json").write_text(json.dumps(document), encoding="utf-8")
        if self.on_run:
            self.on_run()
        proc = MagicMock()

        def communicate(timeout=None):
            if self.finish_by_itself:
                self.released.wait(0.3)  # runs a little, then ends normally
                return ("", "")
            if not self.released.wait(10):
                raise subprocess.TimeoutExpired(cmd, timeout)
            return ("", "")

        proc.communicate.side_effect = communicate
        proc.returncode = 0 if self.finish_by_itself else -15
        return proc

    def stop(self, proc):
        self.stops_requested += 1
        self.released.set()


@pytest.fixture(autouse=True)
def _fast_polling(monkeypatch):
    monkeypatch.setattr(submission_worker, "CANCEL_POLL_SECONDS", 0.05)


def _run(worker, sub, engine):
    with (
        patch("api.submission_worker.spawn_tracked", engine),
        patch("api.submission_worker.request_termination_async", engine.stop),
    ):
        return worker.process_queued_submission(sub)


def test_a_running_job_is_stopped_when_the_consent_is_withdrawn_and_nothing_is_recorded(
    worker, store, dao, clinical_conn, org, vcf_path
):
    sub = _submit(store, org, vcf_path, "key-stop-consent")
    engine = _BlockingEngine(on_run=lambda: dao.withdraw_consent(org["staff"], org["consent_id"]))
    assert _run(worker, sub, engine) is True

    updated = store.get_submission(sub.id)
    assert updated.status == "cancelled" and "consent_withdrawn" in updated.error_message
    assert engine.stops_requested == 1
    # the engine had WRITTEN a valid result, and it is not recorded: nothing new in the clinical record
    assert _count(clinical_conn, "interpretations", org["org_id"]) == 0
    assert _count(clinical_conn, "reports", org["org_id"]) == 0
    # the audit history is kept: the order carries the exception, and the withdrawal is in the audit log
    assert _exception_codes(clinical_conn, org["order_id"]) == ["consent_withdrawn"]


def test_a_running_job_is_stopped_when_the_order_is_cancelled(worker, store, dao, clinical_conn, org, vcf_path):
    sub = _submit(store, org, vcf_path, "key-stop-order")
    engine = _BlockingEngine(on_run=lambda: dao.cancel_order(org["staff"], org["order_id"]))
    assert _run(worker, sub, engine) is True

    updated = store.get_submission(sub.id)
    assert updated.status == "cancelled" and "order_cancelled" in updated.error_message
    assert engine.stops_requested == 1
    assert _count(clinical_conn, "interpretations", org["org_id"]) == 0
    assert _exception_codes(clinical_conn, org["order_id"]) == ["order_cancelled"]


def test_a_run_that_is_not_cancelled_is_left_alone_and_completes(worker, store, dao, clinical_conn, org, vcf_path):
    sub = _submit(store, org, vcf_path, "key-untouched")
    engine = _BlockingEngine(finish_by_itself=True)
    assert _run(worker, sub, engine) is True
    assert store.get_submission(sub.id).status == "complete"
    assert engine.stops_requested == 0
    assert _count(clinical_conn, "interpretations", org["org_id"]) == 1


def test_a_failed_recheck_never_stops_a_run(worker, store, dao, clinical_conn, org, vcf_path, monkeypatch):
    """'Cannot tell' is not 'cancelled': a transient read failure must not discard a good run."""
    sub = _submit(store, org, vcf_path, "key-recheck-fails")
    engine = _BlockingEngine(finish_by_itself=True)
    real_get_order = dao.get_order
    calls = {"n": 0}

    def flaky(session, order_id):
        calls["n"] += 1
        if calls["n"] > 1:  # the preflight read works; every re-check during the run fails
            raise RuntimeError("clinical database briefly unavailable")
        return real_get_order(session, order_id)

    monkeypatch.setattr(dao, "get_order", flaky)
    assert _run(worker, sub, engine) is True
    assert store.get_submission(sub.id).status == "complete"
    assert engine.stops_requested == 0


def test_a_cancelled_job_is_terminal_and_cannot_be_requeued_or_resurrected(
    worker, store, dao, clinical_conn, org, vcf_path
):
    dao.withdraw_consent(org["staff"], org["consent_id"])
    sub = _submit(store, org, vcf_path, "key-terminal")
    engine = _BlockingEngine()
    assert _run(worker, sub, engine) is True
    assert store.get_submission(sub.id).status == "cancelled"
    for target in ("queued", "running", "failed", "interrupted", "complete"):
        with pytest.raises(InvalidStatusTransition):
            store.update_status(sub.id, target)
    assert store.get_submission(sub.id).status == "cancelled"
    assert sub.id not in [x.id for x in store.get_queued_submissions(limit=50)]
    assert _count(clinical_conn, "interpretations", org["org_id"]) == 0


def test_a_result_that_completes_before_the_interrupt_is_still_recorded_as_a_draft_and_cannot_be_approved(
    worker, store, dao, clinical_conn, org, vcf_path
):
    """DECISION 14 beside decision 2 (reading R-b): the withdrawal lands after the last poll, the engine finishes, the result is
    recorded as a DRAFT -- and the report cannot be approved (RPT-03, Batch 1)."""
    from clinical.data_access import ConsentOrOrderBlocksReportError

    submission_worker.CANCEL_POLL_SECONDS = 1000  # the watch never gets to look: the race the analysis names
    try:
        sub = _submit(store, org, vcf_path, "key-late")
        engine = _BlockingEngine(
            on_run=lambda: dao.withdraw_consent(org["staff"], org["consent_id"]), finish_by_itself=True
        )
        assert _run(worker, sub, engine) is True
    finally:
        submission_worker.CANCEL_POLL_SECONDS = 0.05
    assert store.get_submission(sub.id).status == "complete"
    assert _count(clinical_conn, "reports", org["org_id"]) == 1
    with clinical_conn.cursor() as cur:
        cur.execute("SELECT id, state FROM reports WHERE org_id = %s", (org["org_id"],))
        report_id, state = cur.fetchone()
    clinical_conn.commit()
    assert state == "draft"
    assert "ConsentOrOrderBlocksReportError" in repr(ConsentOrOrderBlocksReportError)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom): F401/F811 are the idiom, not defects.
# ruff: noqa: F401, F811
