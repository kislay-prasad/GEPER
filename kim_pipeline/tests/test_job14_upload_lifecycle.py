"""
JOB-14 (second half): uploads have a lifecycle. A per-key quota refuses an upload that would take one key past its allowance, and
stored uploads past the retention period are deleted unless a live run names them. (The first half, no partial file after a
failed write, is in test_stab_upload_limit_and_import_guard.py.)
"""

import io
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import api.main as main_mod  # noqa: E402
from api import upload_lifecycle as lifecycle  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FASTQ = b"@r\nACGT\n+\nIIII\n"
KEY_A, KEY_B = "key-a-secret", "key-b-secret"


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(main_mod, "_UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(main_mod, "_MAX_UPLOAD_MB", 4)
    monkeypatch.setattr(main_mod, "_UPLOAD_QUOTA_MB", 3)
    monkeypatch.setattr(main_mod, "_UPLOAD_TTL_HOURS", 1.0)
    monkeypatch.setattr(main_mod, "_API_KEYS", {KEY_A, KEY_B})
    monkeypatch.setattr(lifecycle, "_last_sweep", [float("-inf")])  # same start as the module: 0.0 fails on a host up for < SWEEP_MIN_INTERVAL
    monkeypatch.setattr(main_mod, "_RUNS", {})
    return tmp_path


@pytest.fixture
def client():
    return TestClient(main_mod.app, raise_server_exceptions=False)


def _post(client, key, megabytes, name="s.fastq"):
    body = (FASTQ * (megabytes * 1024 * 1024 // len(FASTQ) + 1))[: megabytes * 1024 * 1024]
    return client.post(
        "/api/v1/upload/fastq",
        headers={"X-Api-Key": key},
        files={"file": (name, io.BytesIO(body), "text/plain")},
    )


# ---- quota -------------------------------------------------------------------------------------------------------------------


def test_an_upload_that_would_take_a_key_past_its_quota_is_refused_and_leaves_nothing(
    client, uploads
):
    assert _post(client, KEY_A, 2).status_code == 201
    refused = _post(client, KEY_A, 2)
    assert refused.status_code == 413 and "upload_quota_exceeded" in refused.json()["detail"]
    assert len(list(uploads.iterdir())) == 1  # the refused one left no partial file


def test_one_keys_quota_is_not_another_keys(client, uploads):
    assert _post(client, KEY_A, 2).status_code == 201
    assert _post(client, KEY_B, 2).status_code == 201
    names = sorted(p.name.split("-")[0] for p in uploads.iterdir())
    assert names[0] != names[1]
    assert not any(KEY_A in p.name or KEY_B in p.name for p in uploads.iterdir()), (
        "no key is ever written to disk"
    )


def test_the_quota_can_be_switched_off(client, uploads, monkeypatch):
    monkeypatch.setattr(main_mod, "_UPLOAD_QUOTA_MB", 0)
    assert _post(client, KEY_A, 2).status_code == 201 and _post(client, KEY_A, 2).status_code == 201


def test_freeing_space_frees_the_quota(client, uploads):
    assert _post(client, KEY_A, 2).status_code == 201
    assert _post(client, KEY_A, 2).status_code == 413
    for path in uploads.iterdir():
        path.unlink()
    assert _post(client, KEY_A, 2).status_code == 201


# ---- retention ---------------------------------------------------------------------------------------------------------------


def _stored(directory, owner, name, age_seconds, size=10):
    path = directory / lifecycle.stored_name(owner, os.urandom(16).hex(), name)
    path.write_bytes(b"x" * size)
    old = time.time() - age_seconds
    os.utime(path, (old, old))
    return path


def test_expired_uploads_are_deleted_and_recent_ones_are_kept(tmp_path):
    owner = lifecycle.owner_id("k")
    old = _stored(tmp_path, owner, "old.fastq", 7200)
    fresh = _stored(tmp_path, owner, "fresh.fastq", 60)
    assert lifecycle.sweep_expired(tmp_path, 3600) == [old.name]
    assert not old.exists() and fresh.exists()


def test_an_expired_upload_that_a_live_run_still_names_is_kept(tmp_path):
    old = _stored(tmp_path, lifecycle.owner_id("k"), "in-use.fastq", 99999)
    assert lifecycle.sweep_expired(tmp_path, 3600, protected=[str(old)]) == []
    assert old.exists()


def test_files_that_are_not_stored_uploads_are_never_touched(tmp_path):
    stranger = tmp_path / "somebody-elses-file.txt"
    stranger.write_text("keep me")
    os.utime(stranger, (1, 1))
    (tmp_path / "subdir").mkdir()
    assert lifecycle.sweep_expired(tmp_path, 1) == [] and stranger.exists()


def test_a_ttl_of_zero_keeps_everything(tmp_path):
    old = _stored(tmp_path, lifecycle.owner_id("k"), "old.fastq", 10**9)
    assert lifecycle.sweep_expired(tmp_path, 0) == [] and old.exists()


def test_an_upload_triggers_the_sweep_but_never_deletes_what_a_running_run_names(
    client, uploads, monkeypatch
):
    owner = lifecycle.owner_id(KEY_B)
    expired = _stored(uploads, owner, "expired.fastq", 99999)
    in_use = _stored(uploads, owner, "in-use.fastq", 99999)
    monkeypatch.setattr(main_mod, "_RUNS", {"r1": {"status": "running", "fastq_r1": str(in_use)}})
    assert _post(client, KEY_A, 1).status_code == 201
    assert not expired.exists() and in_use.exists()


def test_the_sweep_runs_at_start_up(uploads, monkeypatch):
    expired = _stored(uploads, lifecycle.owner_id(KEY_A), "expired.fastq", 99999)
    assert main_mod._sweep_uploads(force=True) == [expired.name]


def test_the_sweep_is_rate_limited_between_uploads(uploads):
    first = _stored(uploads, lifecycle.owner_id(KEY_A), "a.fastq", 99999)
    assert main_mod._sweep_uploads() == [first.name]
    second = _stored(uploads, lifecycle.owner_id(KEY_A), "b.fastq", 99999)
    assert main_mod._sweep_uploads() == [] and second.exists()


def test_the_first_sweep_is_due_even_on_a_host_that_booted_a_moment_ago(tmp_path, monkeypatch):
    """First real CI run (2026-11-30): time.monotonic() is the host UPTIME on Linux. With the marker starting at 0.0 a runner up for less than SWEEP_MIN_INTERVAL
    (600 s) found the first sweep 'not yet due' and skipped it. The marker starts at -inf, so the first sweep is always due; simulated here with a 5 s uptime."""
    import inspect

    assert '_last_sweep = [float("-inf")]' in inspect.getsource(lifecycle)  # the module's own start value, not the fixture's
    monkeypatch.setattr(lifecycle, "_last_sweep", [float("-inf")])
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: 5.0)
    old = _stored(tmp_path, lifecycle.owner_id("k"), "old.fastq", 99999)
    assert lifecycle.sweep_if_due(tmp_path, 3600) == [old.name]
    assert lifecycle.sweep_if_due(tmp_path, 3600) == []  # and the rate limit still applies afterwards
    monkeypatch.setattr(lifecycle, "_last_sweep", [0.0])  # the OLD start value really would have skipped it (negative control)
    again = _stored(tmp_path, lifecycle.owner_id("k"), "again.fastq", 99999)
    assert lifecycle.sweep_if_due(tmp_path, 3600) == [] and again.exists()
