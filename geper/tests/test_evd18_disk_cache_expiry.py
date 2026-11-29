"""
EVD-18: persisted (on-disk) cache entries are not immortal.

THE DEFECT. `SimpleTTLCache._load_from_disk` and `GnomadCache._load_from_disk` reloaded every persisted line with
`expires_at = None` and stored no source release, so an entry written once was served for as long as the file existed,
past any TTL and across a data-release change. Persisted lines are append-only, so nothing ever removed them.

THE FIX under test: each persisted line now carries its wall-clock write time (and the release the cache is bound to,
when it is bound to one). On reload the TTL is re-applied from that write time, a line that records no write time is
treated as expired when a TTL is configured, a line from another release is dropped, and the newest line for a key wins.
Dropping an entry only ever causes a fresh lookup.

No network, no database.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pipeline.gnomad.cache import GnomadCache
from utils.simple_cache import SimpleTTLCache

CACHES = [
    pytest.param(lambda **kw: SimpleTTLCache(label="test", **kw), id="SimpleTTLCache"),
    pytest.param(lambda **kw: GnomadCache(**kw), id="GnomadCache"),
]

VALUE = {"found": True, "marker": "v1"}


def _write(path: Path, *records: dict) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


@pytest.mark.parametrize("make", CACHES)
class TestPersistedEntriesExpire:
    def test_a_fresh_entry_is_served_after_reload(self, make, tmp_path):
        disk = str(tmp_path / "c.jsonl")
        first = make(max_size=10, ttl_seconds=3600, disk_path=disk)
        first.put("k", VALUE)
        second = make(max_size=10, ttl_seconds=3600, disk_path=disk)
        assert second.get("k") == VALUE

    def test_an_entry_older_than_the_ttl_is_a_miss_after_reload(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE, "written_at": time.time() - 7200})
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") is None

    def test_the_remaining_lifetime_is_what_is_left_of_the_ttl_not_a_fresh_ttl(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE, "written_at": time.time() - 3500})
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        expires_at, _ = cache._store["k"]
        remaining = expires_at - time.monotonic()
        assert 0 < remaining <= 100 + 1.0  # about 100 s were left, not the full 3600

    def test_a_legacy_line_without_a_write_time_is_expired_when_a_ttl_is_set(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE})
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") is None

    def test_without_a_ttl_a_legacy_line_is_still_served(self, make, tmp_path):
        # No TTL configured means "never expires" by the caller's own choice; that behaviour is unchanged.
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE})
        cache = make(max_size=10, ttl_seconds=None, disk_path=str(disk))
        assert cache.get("k") == VALUE

    def test_a_future_dated_line_is_not_trusted(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE, "written_at": time.time() + 86400})
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") is None

    @pytest.mark.parametrize("bad", ["yesterday", None, True, [1]])
    def test_a_malformed_write_time_is_treated_as_expired_not_as_a_crash(self, make, tmp_path, bad):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE, "written_at": bad})
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") is None

    def test_a_newer_line_that_cannot_be_served_retires_an_older_servable_one(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        now = time.time()
        _write(
            disk,
            {"key": "k", "value": {"marker": "old"}, "written_at": now - 10},
            {"key": "k", "value": {"marker": "new"}, "written_at": now - 7200},
        )
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") is None  # the last write for the key wins, and it is expired

    def test_garbage_lines_are_skipped(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        disk.write_text(
            "not json\n[1,2]\n" + json.dumps({"key": "k", "value": VALUE, "written_at": time.time()}) + "\n"
        )
        cache = make(max_size=10, ttl_seconds=3600, disk_path=str(disk))
        assert cache.get("k") == VALUE


@pytest.mark.parametrize("make", CACHES)
class TestReleaseBinding:
    def test_an_entry_from_another_release_is_dropped(self, make, tmp_path):
        disk = str(tmp_path / "c.jsonl")
        writer = make(max_size=10, ttl_seconds=3600, disk_path=disk, release="r2.1")
        writer.put("k", VALUE)
        reader = make(max_size=10, ttl_seconds=3600, disk_path=disk, release="r4.1")
        assert reader.get("k") is None

    def test_an_entry_from_the_same_release_is_served(self, make, tmp_path):
        disk = str(tmp_path / "c.jsonl")
        make(max_size=10, ttl_seconds=3600, disk_path=disk, release="r4.1").put("k", VALUE)
        assert make(max_size=10, ttl_seconds=3600, disk_path=disk, release="r4.1").get("k") == VALUE

    def test_a_line_with_no_release_is_dropped_by_a_release_bound_cache(self, make, tmp_path):
        disk = tmp_path / "c.jsonl"
        _write(disk, {"key": "k", "value": VALUE, "written_at": time.time()})
        assert make(max_size=10, ttl_seconds=3600, disk_path=str(disk), release="r4.1").get("k") is None

    def test_an_unbound_cache_does_not_check_the_release(self, make, tmp_path):
        disk = str(tmp_path / "c.jsonl")
        make(max_size=10, ttl_seconds=3600, disk_path=disk, release="r2.1").put("k", VALUE)
        assert make(max_size=10, ttl_seconds=3600, disk_path=disk).get("k") == VALUE

    def test_the_release_is_persisted_only_when_one_is_set(self, make, tmp_path):
        bound, unbound = tmp_path / "b.jsonl", tmp_path / "u.jsonl"
        make(max_size=10, ttl_seconds=3600, disk_path=str(bound), release="r4.1").put("k", VALUE)
        make(max_size=10, ttl_seconds=3600, disk_path=str(unbound)).put("k", VALUE)
        assert json.loads(bound.read_text())["release"] == "r4.1"
        assert "release" not in json.loads(unbound.read_text())
        assert isinstance(json.loads(unbound.read_text())["written_at"], float)
