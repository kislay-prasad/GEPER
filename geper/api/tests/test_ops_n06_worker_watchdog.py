"""OPS-N06: an opt-in watchdog turns a silent, hung worker into a process exit so `restart:` can act; and the docs say plainly that
`unhealthy` alone does not restart anything."""

import threading
from pathlib import Path

from api import service_health as sh


def test_the_decision_rule():
    assert sh.watchdog_should_exit(age=10, max_age=100, seconds_since_start=500) is False
    assert sh.watchdog_should_exit(age=101, max_age=100, seconds_since_start=500) is True
    # never beaten: only after the same allowance has passed since the watchdog started
    assert sh.watchdog_should_exit(age=None, max_age=100, seconds_since_start=50) is False
    assert sh.watchdog_should_exit(age=None, max_age=100, seconds_since_start=150) is True


def test_it_is_off_by_default_and_on_only_for_explicit_values(monkeypatch):
    monkeypatch.delenv(sh.WATCHDOG_ENV, raising=False)
    assert sh.start_watchdog("retry_worker") is None
    for value in ("0", "", "maybe"):
        monkeypatch.setenv(sh.WATCHDOG_ENV, value)
        assert sh.watchdog_enabled() is False
    for value in ("1", "true", "YES", "on"):
        monkeypatch.setenv(sh.WATCHDOG_ENV, value)
        assert sh.watchdog_enabled() is True


def test_a_silent_worker_makes_the_thread_exit_with_status_1(monkeypatch, tmp_path):
    monkeypatch.setenv(sh.WATCHDOG_ENV, "1")
    monkeypatch.setenv(sh.HEARTBEAT_ENV, str(tmp_path / "hb"))
    Path(tmp_path / "hb").write_text("1.0")  # beat at the epoch: ancient
    exited = threading.Event()
    codes = []
    thread = sh.start_watchdog(
        "retry_worker", max_age=60, check_every=0.01, exit_fn=lambda c: (codes.append(c), exited.set())
    )
    assert thread is not None and exited.wait(10)
    assert codes == [1]


def test_a_beating_worker_is_left_alone(monkeypatch, tmp_path):
    import time

    monkeypatch.setenv(sh.WATCHDOG_ENV, "1")
    monkeypatch.setenv(sh.HEARTBEAT_ENV, str(tmp_path / "hb"))
    beat = sh.make_heartbeat("retry_worker")
    beat()
    codes = []
    sh.start_watchdog("retry_worker", max_age=60, check_every=0.01, exit_fn=codes.append)
    for _ in range(20):
        beat()
        time.sleep(0.01)
    assert codes == []


def test_the_deployment_doc_no_longer_implies_unhealthy_means_restarted():
    text = (Path(__file__).resolve().parents[3] / "docs" / "PROCESSING_DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "merely hung is NOT restarted" in text and "GEPER_WORKER_WATCHDOG" in text
