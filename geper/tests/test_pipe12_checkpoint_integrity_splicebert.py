"""PIPE-12: SpliceBERT's download, extraction and cache reuse are gated by pinned SHA-256 digests.

The properties that matter, each with a negative control:
  * the ARCHIVE digest is checked BEFORE extraction -- `tarfile.open` is never reached for a bad archive;
  * the extracted FILES are checked too, and a bad extraction never replaces an existing checkpoint;
  * a cached checkpoint altered AFTER a good download is refused on reuse (`is_checkpoint_cached` and `build_model_and_tokenizer`),
    and is not deleted;
  * an unpinned checkpoint / record is refused before a single byte is requested.
Archives are synthetic and served by replacing `requests.get`; the manifest is a test manifest pinning exactly those bytes.
(The "hostile but correctly hashed" archives are in test_pipe12_splicebert_download_and_extract_end_to_end.py.)
"""

import hashlib
import io
import tarfile

import pytest

from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.splicebert import loader as splicebert_loader

CHECKPOINT = "SpliceBERT.1024nt"
FILES = {"config.json": b'{"model": "tiny"}', "pytorch_model.bin": b"W" * 4096, "vocab.txt": b"[PAD]\n"}


def _archive(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, payload in files.items():
            info = tarfile.TarInfo(f"models/{CHECKPOINT}/{name}")
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _entry(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}


def _manifest(archive_bytes, files=FILES):
    artifacts = {splicebert_loader.ARCHIVE_ARTIFACT_ID: _entry(archive_bytes)}
    artifacts.update({f"t.{name}": _entry(data) for name, data in files.items()})
    return {
        "schema_version": 1,
        "artifacts": artifacts,
        "bundles": {splicebert_loader.checkpoint_bundle_id(CHECKPOINT): {"files": {n: f"t.{n}" for n in files}}},
        "not_yet_pinned": {},
    }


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


@pytest.fixture
def served(monkeypatch):
    """serve(archive_bytes, manifest) -> list recording every requests.get call; installs the test manifest."""

    def serve(data, manifest):
        import requests

        calls = []
        monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(a) or _Response(data))
        monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
        return calls

    return serve


@pytest.fixture
def tar_open_calls(monkeypatch):
    """Records every tarfile.open the loader makes: proof of whether extraction was ever reached."""
    real_open = tarfile.open
    calls = []

    def spy(*args, **kwargs):
        if args:  # the loader opens by path; this file's own `_archive` helper builds in memory with fileobj= and is not recorded
            calls.append(args)
        return real_open(*args, **kwargs)

    monkeypatch.setattr(splicebert_loader.tarfile, "open", spy)
    return calls


# ----------------------------------------------------------------------------------------------------------------- download


def test_a_pinned_archive_is_extracted_verified_and_reported_cached(tmp_path, served, tar_open_calls):
    data = _archive(FILES)
    served(data, _manifest(data))
    destination = splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert {p.name for p in destination.iterdir()} == set(FILES)
    assert tar_open_calls, "a good archive must reach extraction"
    assert splicebert_loader.is_checkpoint_cached(tmp_path, CHECKPOINT) is True


def test_a_wrong_archive_is_rejected_before_extraction_is_ever_called(tmp_path, served, tar_open_calls):
    good = _archive(FILES)
    served(_archive({**FILES, "pytorch_model.bin": b"SUBSTITUTED" * 400}), _manifest(good))  # well-formed, wrong bytes
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert tar_open_calls == [], "tarfile.open (extraction) must not be reached for a digest mismatch"
    assert not (tmp_path / CHECKPOINT).exists()
    assert not (tmp_path / "models.tar.gz").exists(), "the bad download is ours: it is deleted"
    assert not (tmp_path / "models.tar.gz.part").exists()
    assert not (tmp_path / "_extract_tmp").exists()


def test_a_truncated_archive_is_rejected_before_extraction(tmp_path, served, tar_open_calls):
    good = _archive(FILES)
    served(good[: len(good) // 2], _manifest(good))
    with pytest.raises(integrity.CheckpointDigestMismatchError, match="pinned size"):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert tar_open_calls == []
    assert not (tmp_path / "models.tar.gz").exists()


def test_an_empty_download_is_rejected_before_extraction(tmp_path, served, tar_open_calls):
    good = _archive(FILES)
    served(b"", _manifest(good))
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert tar_open_calls == []


def test_a_correct_archive_whose_extracted_file_is_not_the_pinned_file_never_replaces_the_cache(tmp_path, served):
    # The archive digest matches (pinned), but the per-file pin says config.json should be something else: the second gate.
    data = _archive(FILES)
    manifest = _manifest(data)
    manifest["artifacts"]["t.config.json"] = _entry(b"what the pin says config.json must be")
    served(data, manifest)
    existing = tmp_path / CHECKPOINT
    existing.mkdir()
    (existing / "keep.txt").write_text("a previous checkpoint the operator may still need")
    with pytest.raises(integrity.CheckpointIntegrityError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert (existing / "keep.txt").exists(), "a failed verification must not replace or delete the existing directory"
    assert not (tmp_path / "_extract_tmp").exists()
    assert not (tmp_path / "models.tar.gz").exists()


def test_an_unpinned_checkpoint_is_refused_before_any_request_is_made(tmp_path, served):
    data = _archive(FILES)
    calls = served(data, _manifest(data))
    with pytest.raises(integrity.CheckpointNotPinnedError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, "SpliceBERT.9999nt")
    assert calls == [], "nothing may be downloaded for a checkpoint with no pinned digests"


def test_a_manifest_without_the_archive_entry_refuses_the_download(tmp_path, served):
    data = _archive(FILES)
    manifest = _manifest(data)
    del manifest["artifacts"][splicebert_loader.ARCHIVE_ARTIFACT_ID]
    calls = served(data, manifest)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    assert calls == []


def test_a_different_zenodo_record_that_serves_different_bytes_is_refused(tmp_path, served):
    good = _archive(FILES)
    served(_archive({**FILES, "config.json": b"{}"}), _manifest(good))  # what record 1234567 would serve
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT, record="1234567")


# ----------------------------------------------------------------------------------------------------------------- reuse of a cache


@pytest.fixture
def good_cache(tmp_path, served):
    data = _archive(FILES)
    manifest = _manifest(data)
    served(data, manifest)
    splicebert_loader.download_and_extract_checkpoint(tmp_path, CHECKPOINT)
    return tmp_path


def test_an_untouched_cache_is_reused(good_cache):
    assert splicebert_loader.is_checkpoint_cached(good_cache, CHECKPOINT) is True


def test_a_cache_with_a_byte_flipped_after_a_good_download_is_rejected_on_reuse(good_cache):
    weights = good_cache / CHECKPOINT / "pytorch_model.bin"
    data = bytearray(weights.read_bytes())
    data[100] ^= 0x01
    weights.write_bytes(bytes(data))
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.is_checkpoint_cached(good_cache, CHECKPOINT)
    assert weights.exists(), "a tampered cache is refused, not deleted: the operator decides"


def test_a_truncated_cached_weight_file_is_rejected_on_reuse(good_cache):
    weights = good_cache / CHECKPOINT / "pytorch_model.bin"
    weights.write_bytes(weights.read_bytes()[:-1])
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.is_checkpoint_cached(good_cache, CHECKPOINT)


def test_a_cached_config_json_altered_after_download_is_rejected_on_reuse(good_cache):
    (good_cache / CHECKPOINT / "config.json").write_text('{"model": "swapped architecture"}')
    with pytest.raises(integrity.CheckpointIntegrityError):
        splicebert_loader.is_checkpoint_cached(good_cache, CHECKPOINT)


def test_a_planted_extra_file_in_the_cached_directory_is_rejected_on_reuse(good_cache):
    (good_cache / CHECKPOINT / "modeling_evil.py").write_text("raise SystemExit")
    with pytest.raises(integrity.CheckpointUnlistedFileError):
        splicebert_loader.is_checkpoint_cached(good_cache, CHECKPOINT)


def test_a_cache_that_is_not_there_is_simply_not_cached(tmp_path, monkeypatch):
    manifest = _manifest(_archive(FILES))
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
    assert splicebert_loader.is_checkpoint_cached(tmp_path, CHECKPOINT) is False


def test_is_checkpoint_cached_refuses_an_unpinned_checkpoint_name(tmp_path, monkeypatch):
    manifest = _manifest(_archive(FILES))
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        splicebert_loader.is_checkpoint_cached(tmp_path, "SpliceBERT.9999nt")


def test_build_model_and_tokenizer_verifies_before_transformers_parses_the_files(good_cache, monkeypatch):
    import sys
    import types

    parsed = []

    class _Auto:
        @staticmethod
        def from_pretrained(path):
            parsed.append(path)
            return object()

    fake_transformers = types.ModuleType("transformers")
    fake_transformers.AutoModelForMaskedLM = _Auto
    fake_transformers.AutoTokenizer = _Auto
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)

    (good_cache / CHECKPOINT / "pytorch_model.bin").write_bytes(b"tampered after the cache check passed")
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        splicebert_loader.build_model_and_tokenizer(good_cache / CHECKPOINT)
    assert parsed == [], "from_pretrained must never see files that fail verification"


def test_every_pinned_real_checkpoint_has_its_own_bundle_in_the_shipped_manifest():
    manifest = integrity.load_default_manifest()
    assert splicebert_loader.ARCHIVE_ARTIFACT_ID in manifest["artifacts"]
    for checkpoint in ("SpliceBERT.510nt", "SpliceBERT-human.510nt", splicebert_loader.DEFAULT_CHECKPOINT):
        integrity.require_pinned_bundle(splicebert_loader.checkpoint_bundle_id(checkpoint))
        files = manifest["bundles"][splicebert_loader.checkpoint_bundle_id(checkpoint)]["files"]
        assert {"config.json", "pytorch_model.bin"} <= set(files)
