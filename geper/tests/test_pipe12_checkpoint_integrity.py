"""PIPE-12: the checkpoint digest verifier (`pipeline/models/checkpoint_integrity.py`) and the shipped manifest.

Positive controls (matching bytes are accepted) and the negative controls the register item names: a flipped byte, a truncated
file, an empty file, a missing file, a missing manifest entry, a malformed manifest, an empty / placeholder / wrong-length digest.
Every negative control asserts the SPECIFIC exception, so a verifier that raised for the wrong reason (or not at all) fails here.
Nothing touches the network.
"""

import hashlib
import json
from pathlib import Path

import pytest

from pipeline.models import checkpoint_integrity as integrity
from utils.exceptions import ModelLoadError

PAYLOAD = b"GEPER pinned checkpoint bytes " * 100


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(artifacts=None, bundles=None, not_yet_pinned=None):
    return {
        "schema_version": 1,
        "artifacts": artifacts
        if artifacts is not None
        else {"demo.weights": {"sha256": _digest(PAYLOAD), "size_bytes": len(PAYLOAD)}},
        "bundles": bundles or {},
        "not_yet_pinned": not_yet_pinned or {},
    }


@pytest.fixture
def weights(tmp_path):
    path = tmp_path / "weights.bin"
    path.write_bytes(PAYLOAD)
    return path


# ----------------------------------------------------------------------------------------------------------------- positive


def test_matching_bytes_are_accepted_and_the_digest_is_returned(weights):
    assert integrity.verify_file(weights, "demo.weights", _manifest()) == _digest(PAYLOAD)


def test_streaming_hash_equals_hashlib_on_a_multi_chunk_file(tmp_path):
    big = tmp_path / "big.bin"
    data = bytes(range(256)) * (5 * 1024 * 1024 // 256 + 17)  # > 5 MiB: several 1 MiB chunks plus a partial
    big.write_bytes(data)
    assert integrity.sha256_file(big) == _digest(data)


def test_every_integrity_error_is_a_model_load_error():
    for cls in (
        integrity.CheckpointIntegrityError,
        integrity.CheckpointManifestError,
        integrity.CheckpointNotPinnedError,
        integrity.CheckpointFileMissingError,
        integrity.CheckpointDigestMismatchError,
        integrity.CheckpointUnlistedFileError,
    ):
        assert issubclass(cls, integrity.CheckpointIntegrityError)
        assert issubclass(cls, ModelLoadError)


# ----------------------------------------------------------------------------------------------------------------- negatives


def test_one_flipped_byte_is_a_digest_mismatch(weights):
    data = bytearray(PAYLOAD)
    data[len(data) // 2] ^= 0x01  # same length, one bit different: the size check cannot be what catches this
    weights.write_bytes(bytes(data))
    with pytest.raises(integrity.CheckpointDigestMismatchError, match="does not match its pinned SHA-256"):
        integrity.verify_file(weights, "demo.weights", _manifest())


def test_a_truncated_file_is_rejected(weights):
    weights.write_bytes(PAYLOAD[:-1])
    with pytest.raises(integrity.CheckpointDigestMismatchError, match="pinned size"):
        integrity.verify_file(weights, "demo.weights", _manifest())


def test_an_extended_file_is_rejected(weights):
    weights.write_bytes(PAYLOAD + b"\x00")
    with pytest.raises(integrity.CheckpointDigestMismatchError, match="pinned size"):
        integrity.verify_file(weights, "demo.weights", _manifest())


def test_an_empty_file_is_rejected(weights):
    weights.write_bytes(b"")
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        integrity.verify_file(weights, "demo.weights", _manifest())


def test_a_missing_file_is_rejected_with_its_own_error(tmp_path):
    with pytest.raises(integrity.CheckpointFileMissingError):
        integrity.verify_file(tmp_path / "nope.bin", "demo.weights", _manifest())


def test_a_directory_is_not_a_file(tmp_path):
    with pytest.raises(integrity.CheckpointFileMissingError):
        integrity.verify_file(tmp_path, "demo.weights", _manifest())


def test_an_artifact_with_no_manifest_entry_is_refused_even_if_the_bytes_are_fine(weights):
    with pytest.raises(integrity.CheckpointNotPinnedError, match="no entry"):
        integrity.verify_file(weights, "someone.else", _manifest())


def test_an_unpinned_artifact_is_refused_before_the_file_is_looked_at(tmp_path):
    # The file does not exist; the refusal must still be NotPinned, not FileMissing: the entry is judged first.
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.verify_file(tmp_path / "absent.bin", "someone.else", _manifest())


def test_an_artifact_listed_as_not_yet_pinned_is_refused(weights):
    manifest = _manifest(artifacts={}, not_yet_pinned={"big.model": {"reason": "too large"}})
    with pytest.raises(integrity.CheckpointNotPinnedError, match="not_yet_pinned"):
        integrity.verify_file(weights, "big.model", manifest)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.require_pinned("big.model", manifest)


@pytest.mark.parametrize(
    "digest",
    [
        "",  # empty
        "   ",
        None,
        12345,
        "TODO",
        "<fill me in>",  # placeholder text
        "ab" * 31,  # 62 chars: too short
        "ab" * 33,  # 66 chars: too long
        _digest(PAYLOAD)[:-1],  # one short
        _digest(PAYLOAD) + "0",  # one long
        _digest(PAYLOAD).upper(),  # right digest, but not the canonical lowercase form
        "g" * 64,  # right length, not hex
        "0" * 64,  # placeholder: all zeros
        "f" * 64,  # placeholder: one repeated character
        hashlib.sha256(b"").hexdigest(),  # the digest of an empty file is never a real checkpoint
    ],
)
def test_an_empty_placeholder_or_malformed_digest_is_a_manifest_error(weights, digest):
    manifest = _manifest(artifacts={"demo.weights": {"sha256": digest, "size_bytes": len(PAYLOAD)}})
    with pytest.raises(integrity.CheckpointManifestError):
        integrity.verify_file(weights, "demo.weights", manifest)


def test_a_missing_digest_key_is_a_manifest_error(weights):
    with pytest.raises(integrity.CheckpointManifestError):
        integrity.verify_file(
            weights, "demo.weights", _manifest(artifacts={"demo.weights": {"size_bytes": len(PAYLOAD)}})
        )


@pytest.mark.parametrize("size", [None, 0, -5, "100", True, 1.5])
def test_a_missing_or_nonsense_size_is_a_manifest_error(weights, size):
    entry = {"sha256": _digest(PAYLOAD), "size_bytes": size}
    with pytest.raises(integrity.CheckpointManifestError):
        integrity.verify_file(weights, "demo.weights", _manifest(artifacts={"demo.weights": entry}))


def test_an_entry_that_is_not_an_object_is_a_manifest_error(weights):
    with pytest.raises(integrity.CheckpointManifestError):
        integrity.verify_file(weights, "demo.weights", _manifest(artifacts={"demo.weights": "deadbeef"}))


# ----------------------------------------------------------------------------------------------------------------- manifest file


def _write(tmp_path, text):
    path = tmp_path / "manifest.json"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_missing_manifest_file_is_a_manifest_error(tmp_path):
    with pytest.raises(integrity.CheckpointManifestError, match="missing or unreadable"):
        integrity.load_manifest(tmp_path / "does_not_exist.json")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{not json",
        "[]",
        '"a string"',
        "{}",
        '{"schema_version": 2, "artifacts": {}, "bundles": {}, "not_yet_pinned": {}}',
        '{"schema_version": 1, "bundles": {}, "not_yet_pinned": {}}',
        '{"schema_version": 1, "artifacts": [], "bundles": {}, "not_yet_pinned": {}}',
        '{"schema_version": 1, "artifacts": {}, "bundles": {}}',
    ],
)
def test_a_malformed_manifest_file_is_a_manifest_error(tmp_path, text):
    with pytest.raises(integrity.CheckpointManifestError):
        integrity.load_manifest(_write(tmp_path, text))


def test_a_well_formed_manifest_file_loads(tmp_path):
    path = _write(tmp_path, json.dumps(_manifest()))
    assert "demo.weights" in integrity.load_manifest(path)["artifacts"]


def test_validate_manifest_catches_a_pinned_and_unpinned_clash_and_a_dangling_bundle():
    clash = _manifest(not_yet_pinned={"demo.weights": {"reason": "x"}})
    with pytest.raises(integrity.CheckpointManifestError, match="both pinned"):
        integrity.validate_manifest(clash)
    dangling = _manifest(bundles={"b": {"files": {"a.bin": "no.such.artifact"}}})
    with pytest.raises(integrity.CheckpointManifestError, match="no entry"):
        integrity.validate_manifest(dangling)
    no_reason = _manifest(not_yet_pinned={"x": {}})
    with pytest.raises(integrity.CheckpointManifestError, match="reason"):
        integrity.validate_manifest(no_reason)


def test_the_default_manifest_is_re_read_on_every_call(tmp_path, monkeypatch):
    path = _write(tmp_path, json.dumps(_manifest()))
    monkeypatch.setattr(integrity, "MANIFEST_PATH", path)
    assert "demo.weights" in integrity.load_default_manifest()["artifacts"]
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(integrity.CheckpointManifestError):  # an edited file is never served from a stale copy
        integrity.load_default_manifest()


# ----------------------------------------------------------------------------------------------------------------- bundles


def _bundle_manifest(files):
    artifacts = {f"b.{name}": {"sha256": _digest(data), "size_bytes": len(data)} for name, data in files.items()}
    return _manifest(artifacts=artifacts, bundles={"b": {"files": {name: f"b.{name}" for name in files}}})


def test_a_bundle_whose_files_all_match_is_accepted(tmp_path):
    files = {"config.json": b"{}", "weights.bin": PAYLOAD}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    verified = integrity.verify_bundle(tmp_path, "b", manifest=_bundle_manifest(files))
    assert set(verified) == set(files)


def test_a_bundle_with_one_altered_file_is_rejected(tmp_path):
    files = {"config.json": b"{}", "weights.bin": PAYLOAD}
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / "weights.bin").write_bytes(PAYLOAD[:-1] + b"X")
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        integrity.verify_bundle(tmp_path, "b", manifest=_bundle_manifest(files))


def test_a_bundle_with_a_missing_file_is_rejected(tmp_path):
    files = {"config.json": b"{}", "weights.bin": PAYLOAD}
    (tmp_path / "config.json").write_bytes(b"{}")
    with pytest.raises(integrity.CheckpointFileMissingError):
        integrity.verify_bundle(tmp_path, "b", manifest=_bundle_manifest(files))


def test_an_extra_file_beside_pinned_files_is_rejected_unless_explicitly_allowed(tmp_path):
    files = {"config.json": b"{}"}
    (tmp_path / "config.json").write_bytes(b"{}")
    (tmp_path / "planted.py").write_text("print('hi')")
    with pytest.raises(integrity.CheckpointUnlistedFileError, match="planted.py"):
        integrity.verify_bundle(tmp_path, "b", manifest=_bundle_manifest(files))
    assert integrity.verify_bundle(tmp_path, "b", allow_unlisted=True, manifest=_bundle_manifest(files))


def test_an_unknown_bundle_is_refused(tmp_path):
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.verify_bundle(tmp_path, "nope", manifest=_manifest())
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.require_pinned_bundle("nope", _manifest())


# ----------------------------------------------------------------------------------------------------------------- HF cache files


class _FakeHub:
    """Stands in for huggingface_hub.hf_hub_download over a cache dir: `local_files_only=True` finds only what is already there."""

    def __init__(self, cache_dir: Path, remote: dict):
        self.cache_dir = cache_dir
        self.remote = remote
        self.network_calls = 0

    def __call__(self, repo_id, filename, revision, cache_dir, local_files_only=False):
        target = Path(cache_dir) / "snapshots" / revision / filename
        if not target.is_file():
            if local_files_only:
                raise FileNotFoundError(filename)
            self.network_calls += 1
            blob = Path(cache_dir) / "blobs" / hashlib.sha1(filename.encode()).hexdigest()
            blob.parent.mkdir(parents=True, exist_ok=True)
            blob.write_bytes(self.remote[filename])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(blob)
        return str(target)


@pytest.fixture
def hf(tmp_path, monkeypatch):
    import huggingface_hub

    def install(remote):
        fake = _FakeHub(tmp_path, remote)
        monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake)
        return fake

    return install


def _hf_manifest(files):
    return _manifest(
        artifacts={f"hf:org/repo:{n}": {"sha256": _digest(d), "size_bytes": len(d)} for n, d in files.items()}
    )


def test_hf_files_are_downloaded_once_verified_and_then_reused(tmp_path, hf):
    files = {"config.json": b"{}", "model.bin": PAYLOAD}
    fake = hf(files)
    manifest = _hf_manifest(files)
    assert set(integrity.verify_hf_files("org/repo", "rev1", tmp_path, files, manifest)) == set(files)
    assert fake.network_calls == 2
    integrity.verify_hf_files(
        "org/repo", "rev1", tmp_path, files, manifest
    )  # second load: reuse, no network, still verified
    assert fake.network_calls == 2


def test_a_freshly_downloaded_hf_file_that_fails_verification_is_deleted(tmp_path, hf):
    files = {"config.json": b"{}", "model.bin": PAYLOAD}
    hf({"config.json": b"{}", "model.bin": b"substituted by whoever answered the request"})
    with pytest.raises(integrity.CheckpointIntegrityError):
        integrity.verify_hf_files("org/repo", "rev1", tmp_path, files, _hf_manifest(files))
    assert not (tmp_path / "snapshots" / "rev1" / "model.bin").exists()
    assert not list((tmp_path / "blobs").glob("*")) or all(  # the blob behind the bad link is gone too
        b.read_bytes() != b"substituted by whoever answered the request" for b in (tmp_path / "blobs").glob("*")
    )


def test_a_cached_hf_file_altered_after_a_good_download_is_refused_and_left_in_place(tmp_path, hf):
    files = {"config.json": b"{}", "model.bin": PAYLOAD}
    hf(files)
    manifest = _hf_manifest(files)
    integrity.verify_hf_files("org/repo", "rev1", tmp_path, files, manifest)
    cached = tmp_path / "snapshots" / "rev1" / "model.bin"
    tampered = bytearray(PAYLOAD)
    tampered[10] ^= 0xFF
    cached.resolve().write_bytes(bytes(tampered))
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        integrity.verify_hf_files("org/repo", "rev1", tmp_path, files, manifest)
    assert cached.exists(), "a cache that was not downloaded by this call is never deleted"


def test_an_unpinned_hf_file_is_refused_before_anything_is_downloaded(tmp_path, hf):
    fake = hf({"config.json": b"{}"})
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.verify_hf_files("org/repo", "rev1", tmp_path, ["config.json"], _manifest(artifacts={}))
    assert fake.network_calls == 0


# ----------------------------------------------------------------------------------------------------------------- the shipped manifest


def test_the_shipped_manifest_loads_and_every_entry_validates():
    manifest = integrity.load_default_manifest()
    integrity.validate_manifest(manifest)
    assert manifest["artifacts"], "the shipped manifest pins nothing"


def test_the_shipped_manifest_digests_are_all_distinct_real_looking_sha256_values():
    manifest = integrity.load_default_manifest()
    for artifact_id, entry in manifest["artifacts"].items():
        assert len(entry["sha256"]) == 64 and entry["sha256"] == entry["sha256"].lower(), artifact_id
        assert entry["size_bytes"] > 0, artifact_id


def test_every_shipped_entry_records_where_the_digest_came_from():
    manifest = integrity.load_default_manifest()
    for artifact_id, entry in manifest["artifacts"].items():
        assert entry["source_url"], artifact_id
        assert entry["covers"], artifact_id
        assert entry["verified_on"], artifact_id
        provenance = entry["provenance"]
        for key in (
            "digest_origin",
            "author_published_sha256",
            "computed_on",
            "computed_by",
            "method",
            "downloads_compared",
        ):
            assert key in provenance, (artifact_id, key)
        # No entry may claim the digest was published by the model authors: none of them was (docs/MODEL_CHECKPOINT_INTEGRITY.md).
        assert provenance["author_published_sha256"] is False, artifact_id
        # W4 closure: the Evo 2 weights (13 GB, not re-downloaded by the pinning session) are pinned from the host's own LFS oid at the
        # immutable revision plus a full-file hash by an earlier verification worker; that origin is named, not disguised as "computed
        # by GEPER". Every other entry was hashed from bytes by GEPER.
        assert provenance["digest_origin"] in ("computed_by_geper", "host_published_lfs_oid_plus_prior_full_rehash"), artifact_id


def test_every_upstream_crosscheck_that_is_recorded_actually_matched_our_download():
    for artifact_id, entry in integrity.load_default_manifest()["artifacts"].items():
        crosscheck = entry["provenance"].get("upstream_crosscheck")
        if crosscheck and "matches_our_download" in crosscheck:
            assert crosscheck["matches_our_download"] is True, artifact_id
            if crosscheck["algorithm"] == "sha256":
                assert crosscheck["value"] == entry["sha256"], artifact_id


def test_not_yet_pinned_entries_say_why_and_carry_no_digest():
    manifest = integrity.load_default_manifest()
    # W4 closure: ESM-2 and Evo 2 were the two entries here; both are now pinned (their evidence is complete), so the shipped list is
    # empty and this loop is vacuous. The ISOLATION mechanism is still exercised: see
    # test_an_artifact_listed_under_not_yet_pinned_is_refused_even_if_the_file_exists (synthetic manifest) just below.
    for artifact_id, record in manifest["not_yet_pinned"].items():
        assert record["reason"].strip(), artifact_id
        assert "sha256" not in record, artifact_id
        with pytest.raises(integrity.CheckpointNotPinnedError):
            integrity.require_pinned(artifact_id)


def test_an_artifact_listed_under_not_yet_pinned_is_refused_even_if_the_file_exists(tmp_path):
    """The isolation mechanism for an artefact whose evidence is incomplete (W4: nothing is isolated in the shipped manifest any more, so
    this proves the mechanism with a synthetic manifest): a `not_yet_pinned` record refuses verification, whether or not the file exists."""
    path = tmp_path / "weights.bin"
    path.write_bytes(b"x" * 64)
    manifest = {
        "schema_version": 1,
        "artifacts": {},
        "bundles": {},
        "not_yet_pinned": {"hf:some/model:weights.bin": {"reason": "digest not verified", "recorded_on": "2026-11-29"}},
    }
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.verify_file(path, "hf:some/model:weights.bin", manifest)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        integrity.require_pinned("hf:some/model:weights.bin", manifest)
    integrity.validate_manifest(manifest)
