"""
PIPE-16: the BLAST cache must not replay for ever, must not survive a rebuilt local database, and a remote BLAST search must have
an overall wall-clock limit.
"""

import dataclasses
import os
import sqlite3
import sys
import time
import types
from unittest import mock

import pytest

from config import CONFIG
from database import blast_client as bc
from database.blast_client import BLASTClient, _BlastDiskCache, _call_with_deadline, _local_db_fingerprint
from utils.auto_install import PackageCheckStatus
from utils.exceptions import ExternalAPIError

# ---- expiry ----------------------------------------------------------------------------------------------------------------


def test_the_default_cache_age_is_finite():
    assert 0 < CONFIG.api.BLAST_DISK_CACHE_MAX_AGE_DAYS <= 90


def test_expired_rows_are_deleted_from_the_file_when_the_cache_is_opened(tmp_path):
    path = str(tmp_path / "b.sqlite")
    first = _BlastDiskCache(path, max_age_seconds=3600)
    first.set("old", {"hits": ["patient-derived"]})
    first.set("fresh", {"hits": []})
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE blast_cache SET created_at = ? WHERE cache_key = 'old'", (time.time() - 7200,))
    _BlastDiskCache(path, max_age_seconds=3600)  # opened again, as the next run does
    with sqlite3.connect(path) as conn:
        keys = {row[0] for row in conn.execute("SELECT cache_key FROM blast_cache")}
    assert keys == {"fresh"}, "an expired row must be gone from disk, not merely ignored"


def test_with_no_maximum_age_nothing_is_purged(tmp_path):
    path = str(tmp_path / "b.sqlite")
    cache = _BlastDiskCache(path, max_age_seconds=0)
    cache.set("k", {"hits": []})
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE blast_cache SET created_at = 1")
    _BlastDiskCache(path, max_age_seconds=0)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM blast_cache").fetchone()[0] == 1


# ---- database identity in the key ------------------------------------------------------------------------------------------


def _make_db(directory, prefix="nt", content=b"volume-1"):
    for suffix in ("nhr", "nin", "nsq"):
        (directory / f"{prefix}.{suffix}").write_bytes(content + suffix.encode())
    return str(directory / prefix)


def test_the_fingerprint_changes_when_the_database_is_rebuilt_and_not_otherwise(tmp_path):
    db = _make_db(tmp_path)
    first = _local_db_fingerprint(db)
    assert first == _local_db_fingerprint(db) and first != "unfingerprinted"
    time.sleep(0.01)
    _make_db(tmp_path, content=b"a-rebuilt-and-longer-volume")
    assert _local_db_fingerprint(db) != first


def test_unrelated_files_next_to_the_database_do_not_change_the_fingerprint(tmp_path):
    db = _make_db(tmp_path)
    first = _local_db_fingerprint(db)
    (tmp_path / "nt.log").write_text("noise")
    (tmp_path / "other.nhr").write_text("another database")
    assert _local_db_fingerprint(db) == first


def test_a_missing_database_is_unfingerprinted_not_an_error(tmp_path):
    assert _local_db_fingerprint(str(tmp_path / "absent")) == "unfingerprinted"
    assert _local_db_fingerprint(None) == "unfingerprinted"


def _local_client(db):
    client = BLASTClient.__new__(BLASTClient)
    client.mode = "local"
    client.local_db_path = db
    return client


def test_a_rebuilt_local_database_gives_a_different_cache_key_for_the_same_sequence(tmp_path):
    db = _make_db(tmp_path)
    before = bc._cache_key(_local_client(db)._mode_identity(), "blastn", "nt", 5, "ACGT")
    time.sleep(0.01)
    _make_db(tmp_path, content=b"rebuilt-with-new-sequences")
    after = bc._cache_key(_local_client(db)._mode_identity(), "blastn", "nt", 5, "ACGT")
    assert before != after


def test_the_same_database_gives_the_same_key_run_after_run(tmp_path):
    db = _make_db(tmp_path)
    assert _local_client(db)._mode_identity() == _local_client(db)._mode_identity()


def test_remote_identity_is_unchanged(tmp_path):
    client = BLASTClient.__new__(BLASTClient)
    client.mode = "remote"
    assert client._mode_identity() == "remote"


# ---- the overall deadline ---------------------------------------------------------------------------------------------------


def test_a_call_that_finishes_returns_its_value_and_an_error_is_re_raised():
    assert _call_with_deadline(lambda: 7, 5) == 7
    with pytest.raises(KeyError):
        _call_with_deadline(lambda: {}["x"], 5)


def test_a_call_that_overruns_is_abandoned_not_waited_for():
    started = time.monotonic()
    with pytest.raises(bc._RemoteBlastDeadline):
        _call_with_deadline(lambda: time.sleep(30), 0.3)
    assert time.monotonic() - started < 5


def test_no_budget_left_raises_without_starting_anything():
    ran = []
    with pytest.raises(bc._RemoteBlastDeadline):
        _call_with_deadline(lambda: ran.append(1), 0)
    assert ran == []


def _config_with(monkeypatch, **api_overrides):
    """`blast_client.CONFIG` with some `api` fields replaced (the config is a frozen dataclass)."""
    monkeypatch.setattr(bc, "CONFIG", types.SimpleNamespace(api=dataclasses.replace(CONFIG.api, **api_overrides)))


def _fake_biopython(qblast):
    blast = types.ModuleType("Bio.Blast")
    blast.NCBIWWW = types.SimpleNamespace(qblast=qblast)
    blast.NCBIXML = types.SimpleNamespace(read=lambda handle: handle)
    bio = types.ModuleType("Bio")
    bio.Blast = blast
    return {"Bio": bio, "Bio.Blast": blast}


def _remote_client():
    client = BLASTClient.__new__(BLASTClient)
    client.mode = "remote"
    return client


def test_a_remote_search_that_never_returns_fails_within_the_overall_limit(monkeypatch):
    _config_with(monkeypatch, BLAST_REMOTE_TIMEOUT_SECS=0.5)
    release = []

    def stuck(*args, **kwargs):
        while not release:
            time.sleep(0.05)

    with (
        mock.patch.object(bc, "check_pip_package_availability", return_value=PackageCheckStatus.PRESENT),
        mock.patch.dict(sys.modules, _fake_biopython(stuck)),
    ):
        started = time.monotonic()
        with pytest.raises(ExternalAPIError, match="did not finish within"):
            _remote_client()._search_remote("ACGT", "blastn", "nt", 5)
        elapsed = time.monotonic() - started
    release.append(1)  # let the abandoned thread end
    assert elapsed < 5, f"took {elapsed:.1f}s although the limit is 0.5s"


def test_the_limit_covers_all_retries_not_each_attempt(monkeypatch):
    _config_with(monkeypatch, BLAST_REMOTE_TIMEOUT_SECS=1.0, RETRY_BACKOFF_SECS=0.3, MAX_RETRIES=50)
    calls = []

    def failing(*args, **kwargs):
        calls.append(1)
        raise ConnectionError("down")

    with (
        mock.patch.object(bc, "check_pip_package_availability", return_value=PackageCheckStatus.PRESENT),
        mock.patch.dict(sys.modules, _fake_biopython(failing)),
    ):
        started = time.monotonic()
        with pytest.raises(ExternalAPIError):
            _remote_client()._search_remote("ACGT", "blastn", "nt", 5)
        elapsed = time.monotonic() - started
    assert elapsed < 8 and 1 <= len(calls) < 50, (elapsed, len(calls))


def test_a_remote_search_that_answers_in_time_is_unchanged(monkeypatch):
    _config_with(monkeypatch, BLAST_REMOTE_TIMEOUT_SECS=5.0)
    alignment = types.SimpleNamespace(
        hit_id="h",
        title="t",
        length=10,
        hsps=[types.SimpleNamespace(expect=1e-9, identities=9, align_length=10, score=40)],
    )
    record = types.SimpleNamespace(alignments=[alignment], database="nt")
    with (
        mock.patch.object(bc, "check_pip_package_availability", return_value=PackageCheckStatus.PRESENT),
        mock.patch.dict(sys.modules, _fake_biopython(lambda *a, **k: record)),
    ):
        result = _remote_client()._search_remote("ACGT", "blastn", "nt", 5)
    assert result["hit_count"] == 1 and result["hits"][0]["hit_id"] == "h" and os.name
