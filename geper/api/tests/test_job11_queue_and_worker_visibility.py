"""
JOB-11: readiness can see a queue nobody is working, a worker that stopped beating, and a full volume.

No PostgreSQL and no engine: the submission store is a real SQLite file in a temporary directory, rows are inserted through the
store's own API, and `/readyz` is read through the real FastAPI app. What an unauthenticated caller sees is CODES ONLY.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import service_health
from api.main import app
from api.submission_store import SubmissionStore
from api.tests.test_processing_services import set_dev_insecure

SECRET_MARKER = "patient-sample-ref-SECRET-123"


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vcf-root"
    root.mkdir(exist_ok=True)
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("GEPER_VCF_ROOT", str(root))
    monkeypatch.setenv("GEPER_SUBMISSION_STORE_PATH", str(state / "s.db"))
    monkeypatch.setenv("GEPER_SUBMISSION_OUTPUT_ROOT", str(tmp_path / "out"))
    monkeypatch.setenv("CLINICAL_DSN", "postgresql://example.invalid/none")
    monkeypatch.delenv("BIJ_AI_CLI_PATH", raising=False)
    for name in (
        service_health.QUEUE_MAX_AGE_ENV,
        service_health.QUEUE_GRACE_ENV,
        service_health.MIN_FREE_BYTES_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    set_dev_insecure(monkeypatch, False)
    return SubmissionStore(state / "s.db", reconcile_on_open=False)


def _queue_one(store, *, age_seconds=0, key="k1"):
    sub = store.create_submission(
        org_id="00000000-0000-4000-8000-0000000000aa",
        order_id="00000000-0000-4000-8000-000000000002",
        sample_id="00000000-0000-4000-8000-000000000003",
        submission_key=key,
        vcf_path="/vcf/x.vcf",
        assembly="GRCh38",
        sample_ref=SECRET_MARKER,
        consent_ref="c",
    )
    when = (datetime.now(timezone.utc) - timedelta(seconds=age_seconds)).replace(tzinfo=None).isoformat()
    with sqlite3.connect(os.environ["GEPER_SUBMISSION_STORE_PATH"]) as conn:
        conn.execute("UPDATE submissions SET created_at = ? WHERE id = ?", (when, sub.id))
    return sub


def _readyz():
    with TestClient(app) as client:
        response = client.get("/readyz")
        return response.status_code, response.json(), response.text


# ---- the numbers an operator sees ------------------------------------------------------------------------------------------


def test_queue_status_reports_depth_oldest_age_and_heartbeat_age(env):
    assert service_health.queue_status()["queued"] == 0
    _queue_one(env, age_seconds=500, key="a")
    _queue_one(env, age_seconds=50, key="b")
    assert service_health.record_store_heartbeat("submission_worker", now=time.time() - 30)
    status = service_health.queue_status()
    assert status["queued"] == 2 and status["store"] == "ok"
    assert 495 <= status["oldest_queued_age_seconds"] <= 520
    assert 25 <= status["worker_heartbeat_age_seconds"] <= 45


def test_queue_status_is_quiet_when_there_is_no_store_yet(env, tmp_path, monkeypatch):
    monkeypatch.setenv("GEPER_SUBMISSION_STORE_PATH", str(tmp_path / "state" / "nothing-here.db"))
    assert service_health.queue_status() == {
        "queued": 0,
        "oldest_queued_age_seconds": None,
        "worker_heartbeat_age_seconds": None,
        "store": "absent",
    }


def test_the_worker_heartbeat_reaches_the_store_not_just_a_local_file(env, tmp_path, monkeypatch):
    monkeypatch.setenv(service_health.HEARTBEAT_ENV, str(tmp_path / "hb"))
    beat = service_health.make_heartbeat("submission_worker")
    assert service_health.queue_status()["worker_heartbeat_age_seconds"] is None
    beat()
    assert service_health.queue_status()["worker_heartbeat_age_seconds"] < 5
    assert (tmp_path / "hb").is_file()


def test_store_beats_are_throttled_but_the_file_beat_is_not(env, tmp_path, monkeypatch):
    monkeypatch.setenv(service_health.HEARTBEAT_ENV, str(tmp_path / "hb"))
    writes = []
    monkeypatch.setattr(service_health, "record_store_heartbeat", lambda role, **k: writes.append(role) or True)
    beat = service_health.make_heartbeat("submission_worker")
    for _ in range(5):
        beat()
    assert writes == ["submission_worker"]  # five beats, one store write


def test_a_store_that_cannot_be_written_never_stops_the_worker(env, tmp_path, monkeypatch):
    monkeypatch.setenv(service_health.HEARTBEAT_ENV, str(tmp_path / "hb"))
    monkeypatch.setenv("GEPER_SUBMISSION_STORE_PATH", str(tmp_path / "no-such-dir" / "s.db"))
    service_health.make_heartbeat("submission_worker")()  # must not raise
    assert (tmp_path / "hb").is_file()


# ---- readiness --------------------------------------------------------------------------------------------------------------


def test_an_empty_queue_with_no_worker_is_ready(env):
    code, body, _ = _readyz()
    assert code == 200 and body == {"status": "ready"}


def test_a_fresh_job_is_not_yet_evidence_of_a_missing_worker(env):
    _queue_one(env, age_seconds=5)
    assert _readyz()[0] == 200


def test_jobs_waiting_with_no_worker_beating_make_the_api_not_ready(env):
    _queue_one(env, age_seconds=600)
    code, body, text = _readyz()
    assert code == 503 and body == {"status": "not_ready", "problems": ["worker_not_beating"]}
    assert SECRET_MARKER not in text and "/vcf/x.vcf" not in text and "00000000" not in text  # codes only


def test_a_beating_worker_keeps_the_api_ready_however_long_a_job_waits_behind_a_long_run(env):
    _queue_one(env, age_seconds=3000)
    service_health.record_store_heartbeat("submission_worker")
    assert _readyz()[0] == 200


def test_a_worker_that_stopped_beating_longer_than_an_engine_run_allows_is_reported(env):
    _queue_one(env, age_seconds=7000)
    service_health.record_store_heartbeat(
        "submission_worker", now=time.time() - (service_health.default_max_age("submission_worker") + 60)
    )
    assert _readyz()[1]["problems"] == ["worker_not_beating"]


def test_the_oldest_queued_job_older_than_the_threshold_is_reported_even_if_the_worker_beats(env, monkeypatch):
    monkeypatch.setenv(service_health.QUEUE_MAX_AGE_ENV, "900")
    _queue_one(env, age_seconds=1200)
    service_health.record_store_heartbeat("submission_worker")
    code, body, _ = _readyz()
    assert code == 503 and body["problems"] == ["queue_stalled"]


def test_the_age_threshold_can_be_turned_off(env, monkeypatch):
    monkeypatch.setenv(service_health.QUEUE_MAX_AGE_ENV, "0")
    _queue_one(env, age_seconds=10 * 86400)
    service_health.record_store_heartbeat("submission_worker")
    assert _readyz()[0] == 200


def test_a_nearly_full_volume_is_reported_by_volume_name_never_by_path(env, monkeypatch):
    monkeypatch.setenv(service_health.MIN_FREE_BYTES_ENV, str(10**18))  # more than any disk has
    code, body, text = _readyz()
    assert code == 503 and body["problems"] == ["disk_low:store", "disk_low:vcf_root"]
    assert str(Path(os.environ["GEPER_VCF_ROOT"])) not in text


def test_configuration_problems_and_runtime_problems_are_both_listed(env, monkeypatch):
    _queue_one(env, age_seconds=600)
    with TestClient(app) as client:
        monkeypatch.delenv("GEPER_VCF_ROOT")  # it goes away while running
        problems = client.get("/readyz").json()["problems"]
    assert problems[0] == "vcf_root_not_configured" and "worker_not_beating" in problems


# ---- the operator command -----------------------------------------------------------------------------------------------------


def test_the_queue_status_command_prints_numbers_and_codes_and_no_row_content(env, capsys):
    _queue_one(env, age_seconds=600)
    assert service_health.main(["queue-status"]) == 0
    out = capsys.readouterr().out
    printed = json.loads(out)
    assert printed["queued"] == 1 and printed["problems"] == ["worker_not_beating"]
    assert SECRET_MARKER not in out and "/vcf/x.vcf" not in out
