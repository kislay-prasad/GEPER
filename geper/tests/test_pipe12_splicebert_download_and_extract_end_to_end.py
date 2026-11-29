"""PIPE-12, end to end: `download_and_extract_checkpoint` with a hostile archive served in place of the real download.

`test_pipe12_splicebert_archive_extraction_is_contained.py` pins the member filter alone. This file runs the whole function (download
to a `.part`, extract, move, clean up) against crafted archives, because the defect was about what reaches the DISK, and the filter
is only one of the layers that decides that. Nothing here touches the network: `requests.get` is replaced with a local response.

PIPE-12 digest pinning is now enforced by `download_and_extract_checkpoint`, so each archive crafted here is served WITH a manifest
that pins its own SHA-256 (and its genuine members'). That makes these the "hostile but correctly hashed" cases: the digest check
passes, and containment alone must still keep the writes inside the checkpoint directory. The digest gate itself (mismatch,
truncation, extraction never reached, tampered cache) is tested in test_pipe12_checkpoint_integrity_splicebert.py.
"""

import io
import tarfile
from pathlib import Path

import hashlib

import pytest

from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.splicebert import loader as splicebert_loader

CHECKPOINT = "SpliceBERT.1024nt"


def _archive(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = payload
                tar.addfile(info)
            elif kind == "hardlink":
                info.type = tarfile.LNKTYPE
                info.linkname = payload
                tar.addfile(info)
    return buffer.getvalue()


class _Response:
    def __init__(self, data):
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self._data), chunk_size):
            yield self._data[start : start + chunk_size]


def _pinning_manifest(data, entries):
    """A manifest pinning the crafted archive and the genuine members of CHECKPOINT (no `..`, regular files)."""
    prefix = f"models/{CHECKPOINT}/"

    def _entry(payload):
        return {"sha256": hashlib.sha256(payload).hexdigest(), "size_bytes": len(payload)}

    files = {
        name[len(prefix) :]: payload
        for name, kind, payload in entries
        if kind == "file" and name.startswith(prefix) and ".." not in name.split("/")
    }
    files = files or {"config.json": b"{}"}  # a bundle must list something; this archive simply does not contain it
    artifacts = {
        integrity_id: _entry(payload)
        for integrity_id, payload in (
            (splicebert_loader.ARCHIVE_ARTIFACT_ID, data),
            *((f"test.{CHECKPOINT}.{rel}", payload) for rel, payload in files.items()),
        )
    }
    bundle = {rel: f"test.{CHECKPOINT}.{rel}" for rel in files}
    return {
        "schema_version": 1,
        "artifacts": artifacts,
        "bundles": {splicebert_loader.checkpoint_bundle_id(CHECKPOINT): {"files": bundle}},
        "not_yet_pinned": {},
    }


def _serve(monkeypatch, entries):
    import requests

    data = _archive(entries)
    manifest = _pinning_manifest(data, entries)
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: _Response(data))


def _everything_under(root: Path):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def test_a_genuine_archive_extracts_only_the_requested_checkpoint(tmp_path, monkeypatch):
    _serve(
        monkeypatch,
        [
            (f"models/{CHECKPOINT}/config.json", "file", b"{}"),
            (f"models/{CHECKPOINT}/pytorch_model.bin", "file", b"weights"),
            ("models/SpliceBERT.510nt/config.json", "file", b"other"),
        ],
    )
    destination = splicebert_loader.download_and_extract_checkpoint(tmp_path / "cache", CHECKPOINT)
    assert (destination / "config.json").read_bytes() == b"{}"
    assert (destination / "pytorch_model.bin").read_bytes() == b"weights"
    assert _everything_under(tmp_path / "cache") == [
        CHECKPOINT,
        f"{CHECKPOINT}/config.json",
        f"{CHECKPOINT}/pytorch_model.bin",
    ]


def test_a_hostile_archive_writes_nothing_outside_the_checkpoint_directory(tmp_path, monkeypatch):
    _serve(
        monkeypatch,
        [
            (f"models/{CHECKPOINT}/config.json", "file", b"{}"),
            (f"models/{CHECKPOINT}/pytorch_model.bin", "file", b"weights"),
            (f"models/{CHECKPOINT}/../../escape.txt", "file", b"PWNED"),
            (f"models/{CHECKPOINT}/a/../../../../escape2.txt", "file", b"PWNED"),
            (f"models/{CHECKPOINT}/symlink", "symlink", "/etc/passwd"),
            (f"models/{CHECKPOINT}/hardlink", "hardlink", "../../../etc/passwd"),
        ],
    )
    destination = splicebert_loader.download_and_extract_checkpoint(tmp_path / "cache", CHECKPOINT)
    assert sorted(p.name for p in destination.iterdir()) == ["config.json", "pytorch_model.bin"]
    everything = _everything_under(tmp_path)
    assert not [name for name in everything if "escape" in name or name.endswith(("symlink", "hardlink"))], everything


def test_an_archive_with_nothing_safe_in_it_fails_and_leaves_no_checkpoint_and_no_archive(tmp_path, monkeypatch):
    _serve(monkeypatch, [(f"models/{CHECKPOINT}/../../escape.txt", "file", b"PWNED")])
    with pytest.raises(RuntimeError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path / "cache", CHECKPOINT)
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "cache" / CHECKPOINT).exists()
    assert not (tmp_path / "cache" / "models.tar.gz").exists()
    assert not (tmp_path / "cache" / "_extract_tmp").exists()
