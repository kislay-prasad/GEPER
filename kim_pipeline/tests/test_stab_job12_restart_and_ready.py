"""
JOB-12 (Kim API, kept per D-18):
  * a run still `pending` at a restart (its queue entry lived in the dead process) is marked `interrupted`, like a `running` one
  * `/api/v1/ready` answers 503 with a stable code when the configuration did not load or a data directory is not writable
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import api.main as main_mod  # noqa: E402
from api.run_store import RunStore  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def client():
    return TestClient(main_mod.app, raise_server_exceptions=False)


def _restart_with(monkeypatch, tmp_path, rows):
    store = RunStore(str(tmp_path / "runs.db"))
    for run_id, status in rows:
        store.create(run_id, {"status": status, "sample_id": f"s-{run_id}"})
    monkeypatch.setattr(main_mod, "_RUN_STORE", store)
    monkeypatch.setattr(main_mod, "_RUNS", {})
    asyncio.run(main_mod._reconcile_runs_on_startup())
    return store


def test_pending_and_running_runs_are_marked_interrupted_at_startup_and_finished_ones_are_left_alone(
    monkeypatch, tmp_path
):
    store = _restart_with(
        monkeypatch,
        tmp_path,
        [
            ("r-pending", "pending"),
            ("r-running", "running"),
            ("r-done", "complete"),
            ("r-failed", "failed"),
        ],
    )
    states = {
        run_id: store.get(run_id)["status"]
        for run_id in ("r-pending", "r-running", "r-done", "r-failed")
    }
    assert states == {
        "r-pending": "interrupted",
        "r-running": "interrupted",
        "r-done": "complete",
        "r-failed": "failed",
    }
    assert "restart" in store.get("r-pending")["error"].lower()


def test_ready_is_503_when_the_configuration_did_not_load(client, monkeypatch):
    monkeypatch.setattr(main_mod, "_CONFIG_ERROR", "config_unreadable")
    response = client.get("/api/v1/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "problems": ["config_unreadable"]}


def test_ready_is_503_when_a_data_directory_is_not_writable(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main_mod, "_CONFIG_ERROR", None)
    monkeypatch.setattr(main_mod, "_UPLOAD_DIR", tmp_path / "does-not-exist")
    response = client.get("/api/v1/ready")
    assert response.status_code == 503 and response.json()["problems"] == [
        "upload_dir_not_writable"
    ]


def test_ready_is_200_when_everything_is_in_order(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main_mod, "_CONFIG_ERROR", None)
    monkeypatch.setattr(main_mod, "_UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "_OUTPUT_DIR", tmp_path)
    assert client.get("/api/v1/ready").status_code == 200


def test_a_broken_or_missing_or_empty_config_file_is_remembered_not_swallowed(
    monkeypatch, tmp_path
):
    for content, code in (
        (None, "config_not_found"),
        ("", "config_empty_or_not_a_mapping"),
        (": : not yaml [", "config_unreadable"),
    ):
        path = tmp_path / f"{code}.yaml"
        if content is not None:
            path.write_text(content, encoding="utf-8")
        monkeypatch.setattr(main_mod, "_CONFIG_PATH", path)
        assert main_mod._load_config() == {}
        assert main_mod._CONFIG_ERROR == code
    good = tmp_path / "good.yaml"
    good.write_text("a: 1\n", encoding="utf-8")
    monkeypatch.setattr(main_mod, "_CONFIG_PATH", good)
    assert main_mod._load_config() == {"a": 1} and main_mod._CONFIG_ERROR is None
