"""PIPE-12 closure (W4): ESM-2 and Evo 2 are pinned through verified source/revision evidence; tamper tests on the real small ESM-2 files.

What this proves, offline (nothing is downloaded; `HF_HUB_OFFLINE` is irrelevant because every hub call here is `local_files_only`):
  * the manifest holds an entry for EVERY file `from_pretrained` reads for ESM-2 (config, three tokenizer files, safetensors weights) and for the
    Evo 2 weights, each pinned to the 40-hex immutable HuggingFace revision named in the loader, with the digests the HUB ITSELF published
    (independent statements below, from the HF API `?blobs=true` listing on 2026-11-29);
  * the four small ESM-2 files embedded below (their real bytes, retrieved 2026-11-29 from the pinned revision under BOTH repository names, `facebook/` and `biohub/`)
    hash to the manifest digests and to the git blob ids the host lists, so the manifest cannot drift from the bytes;
  * a cached copy of a small pinned file with ONE modified byte is refused by `verify_hf_files` before anything could load it, and a planted extra file in
    the snapshot (`added_tokens.json`, which a tokenizer would read) is refused by the strict snapshot check.
The 2.6 GB weights file itself is not in the repository; its tamper path is the same `verify_file` with a synthetic small file standing in (marked below).
"""

import base64
import hashlib
import json

import pytest

from pipeline.models import checkpoint_integrity as integrity

ESM2_REPO = "facebook/esm2_t33_650M_UR50D"
ESM2_REVISION = "08e4846e537177426273712802403f7ba8261b6c"
EVO2_REPO = "arcinstitute/evo2_7b_base"
EVO2_REVISION = "074097e9dc788e8bfe045d6495b9f6153a7c6bfc"

# Independent statements: the host's own metadata at the pinned revisions (HF API tree with blobs=true, 2026-11-29). LFS files carry the sha256 oid;
# the others the git blob SHA-1.
HOST_LFS_SHA256 = {
    (ESM2_REPO, "model.safetensors"): ("a08adabb949fa67ad3c14b509d04fd60368b35007b0095e3358f81200c4f4db0", 2609506392),
    (EVO2_REPO, "evo2_7b_base.pt"): ("d8a0e775a5d849921b8725837c6a3cbc71fa15e712f4189a2ed52ef955aad29b", 13006429947),
}
HOST_GIT_BLOB_SHA1 = {
    "config.json": "a956a25d277f30bd870d3760b9a116f19ead885e",
    "special_tokens_map.json": "ba0f9b53dbbf27934f7555e5d31e37bdea9317f1",
    "tokenizer_config.json": "3f0d47e841e1cb75257aeaf76d156802899a217e",
    "vocab.txt": "6b946952cc35537226f07fd70957ee2f848880d2",
}
SMALL_FILES = {
    "config.json": "ewogICJhcmNoaXRlY3R1cmVzIjogWwogICAgIkVzbUZvck1hc2tlZExNIgogIF0sCiAgImF0dGVudGlvbl9wcm9ic19kcm9wb3V0X3Byb2IiOiAwLjAsCiAgImNsYXNzaWZpZXJfZHJvcG91dCI6IG51bGwsCiAgImVtYl9sYXllcl9ub3JtX2JlZm9yZSI6IGZhbHNlLAogICJlc21mb2xkX2NvbmZpZyI6IG51bGwsCiAgImhpZGRlbl9hY3QiOiAiZ2VsdSIsCiAgImhpZGRlbl9kcm9wb3V0X3Byb2IiOiAwLjAsCiAgImhpZGRlbl9zaXplIjogMTI4MCwKICAiaW5pdGlhbGl6ZXJfcmFuZ2UiOiAwLjAyLAogICJpbnRlcm1lZGlhdGVfc2l6ZSI6IDUxMjAsCiAgImlzX2ZvbGRpbmdfbW9kZWwiOiBmYWxzZSwKICAibGF5ZXJfbm9ybV9lcHMiOiAxZS0wNSwKICAibWFza190b2tlbl9pZCI6IDMyLAogICJtYXhfcG9zaXRpb25fZW1iZWRkaW5ncyI6IDEwMjYsCiAgIm1vZGVsX3R5cGUiOiAiZXNtIiwKICAibnVtX2F0dGVudGlvbl9oZWFkcyI6IDIwLAogICJudW1faGlkZGVuX2xheWVycyI6IDMzLAogICJwYWRfdG9rZW5faWQiOiAxLAogICJwb3NpdGlvbl9lbWJlZGRpbmdfdHlwZSI6ICJyb3RhcnkiLAogICJ0b2tlbl9kcm9wb3V0IjogdHJ1ZSwKICAidG9yY2hfZHR5cGUiOiAiZmxvYXQzMiIsCiAgInRyYW5zZm9ybWVyc192ZXJzaW9uIjogIjQuMjUuMC5kZXYwIiwKICAidXNlX2NhY2hlIjogdHJ1ZSwKICAidm9jYWJfbGlzdCI6IG51bGwsCiAgInZvY2FiX3NpemUiOiAzMwp9Cg==",
    "vocab.txt": "PGNscz4KPHBhZD4KPGVvcz4KPHVuaz4KTApBCkcKVgpTCkUKUgpUCkkKRApQCksKUQpOCkYKWQpNCkgKVwpDClgKQgpVCloKTwouCi0KPG51bGxfMT4KPG1hc2s+",
    "tokenizer_config.json": "ewogICJtb2RlbF9tYXhfbGVuZ3RoIjogMTAwMDAwMDAwMDAwMDAwMDAxOTg4NDYyNDgzODY1NiwKICAidG9rZW5pemVyX2NsYXNzIjogIkVzbVRva2VuaXplciIKfQo=",
    "special_tokens_map.json": "ewogICJjbHNfdG9rZW4iOiAiPGNscz4iLAogICJlb3NfdG9rZW4iOiAiPGVvcz4iLAogICJtYXNrX3Rva2VuIjogIjxtYXNrPiIsCiAgInBhZF90b2tlbiI6ICI8cGFkPiIsCiAgInVua190b2tlbiI6ICI8dW5rPiIKfQo=",
}


def _entries():
    return integrity.load_default_manifest()["artifacts"]


def test_esm2_manifest_has_an_entry_for_every_file_the_loader_reads_pinned_to_the_revision():
    from models import esm2

    assert esm2._ESM2_REVISION == ESM2_REVISION
    assert set(esm2.ESM2_PINNED_FILES) == {
        "config.json",
        "model.safetensors",
        "special_tokens_map.json",
        "tokenizer_config.json",
        "vocab.txt",
    }
    for filename in esm2.ESM2_PINNED_FILES:
        artifact_id = integrity.hf_artifact_id(ESM2_REPO, filename)
        entry = integrity.require_pinned(artifact_id)
        reference = entry["provenance"]["pinned_reference"]
        assert reference["identifier_kind"] == "huggingface_revision" and reference["identifier"] == ESM2_REVISION
        assert f"/{ESM2_REVISION}/{filename}" in entry["source_url"]
        assert (
            reference["evidence_class"] == "same_origin_checksum"
        )  # a locally computed hash is never publisher authentication
        assert set(reference["repo_names_observed"]) == {"facebook/esm2_t33_650M_UR50D", "biohub/esm2_t33_650M_UR50D"}
        assert "redirect" in reference["repo_rename_note"] and "biohub" in reference["repo_rename_note"]


def test_the_large_pins_equal_the_hosts_own_lfs_digest_and_size():
    for (repo, filename), (digest, size) in HOST_LFS_SHA256.items():
        entry = _entries()[integrity.hf_artifact_id(repo, filename)]
        assert entry["sha256"] == digest and entry["size_bytes"] == size
        assert entry["provenance"]["upstream_crosscheck"]["value"] == digest


def test_evo2_pin_is_recorded_with_what_was_and_was_not_rehashed():
    entry = _entries()[integrity.hf_artifact_id(EVO2_REPO, "evo2_7b_base.pt")]
    reference = entry["provenance"]["pinned_reference"]
    assert reference["identifier"] == EVO2_REVISION and f"/{EVO2_REVISION}/" in entry["source_url"]
    assert entry["provenance"]["digest_origin"] == "host_published_lfs_oid_plus_prior_full_rehash"
    assert "NOT downloaded by W4" in entry["provenance"]["computed_by"]
    assert "NOT repeated by W4" in entry["provenance"]["method"]
    assert reference["evidence_class"] == "same_origin_checksum"
    from models import evo2

    assert evo2.EVO2_PINNED_WEIGHTS["evo2_7b_base"] == (EVO2_REPO, EVO2_REVISION, "evo2_7b_base.pt")


def test_nothing_is_left_isolated_in_the_shipped_manifest_and_nothing_pinned_is_also_isolated():
    manifest = integrity.load_default_manifest()
    assert manifest["not_yet_pinned"] == {}
    integrity.validate_manifest(manifest)


@pytest.mark.parametrize("filename", sorted(SMALL_FILES))
def test_the_real_small_files_hash_to_the_manifest_digest_and_to_the_hosts_git_blob_id(filename):
    data = base64.b64decode(SMALL_FILES[filename])
    entry = _entries()[integrity.hf_artifact_id(ESM2_REPO, filename)]
    assert hashlib.sha256(data).hexdigest() == entry["sha256"] and len(data) == entry["size_bytes"]
    assert hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == HOST_GIT_BLOB_SHA1[filename]
    assert entry["provenance"]["upstream_crosscheck"]["value"] == HOST_GIT_BLOB_SHA1[filename]


def _cache(tmp_path, *, with_weights=True):
    """An HF cache holding the REAL small files at the pinned revision, and a synthetic stand-in for model.safetensors (a manifest copy
    pins the stand-in, so the same `verify_hf_files` code runs on all five files)."""
    snapshot = tmp_path / "models--facebook--esm2_t33_650M_UR50D" / "snapshots" / ESM2_REVISION
    snapshot.mkdir(parents=True)
    for filename, encoded in SMALL_FILES.items():
        (snapshot / filename).write_bytes(base64.b64decode(encoded))
    manifest = json.loads(json.dumps(integrity.load_default_manifest()))
    if with_weights:
        standin = b"safetensors stand-in " * 50
        (snapshot / "model.safetensors").write_bytes(standin)
        entry = manifest["artifacts"][integrity.hf_artifact_id(ESM2_REPO, "model.safetensors")]
        entry["sha256"], entry["size_bytes"] = hashlib.sha256(standin).hexdigest(), len(standin)
    return snapshot, manifest


def _verify(tmp_path, manifest, **kwargs):
    from models import esm2

    return integrity.verify_hf_files(
        ESM2_REPO,
        ESM2_REVISION,
        tmp_path,
        esm2.ESM2_PINNED_FILES,
        manifest,
        strict_snapshot=True,
        ignorable_snapshot_files=("README.md",),
        **kwargs,
    )


def test_a_pristine_cache_verifies_and_every_digest_is_recorded_for_the_run_stamp(tmp_path):
    snapshot, manifest = _cache(tmp_path)
    integrity.reset_verified_artifacts()
    verified = _verify(tmp_path, manifest)
    assert set(verified) == {
        "config.json",
        "model.safetensors",
        "special_tokens_map.json",
        "tokenizer_config.json",
        "vocab.txt",
    }
    used = integrity.verified_artifacts_snapshot()
    assert integrity.hf_artifact_id(ESM2_REPO, "vocab.txt") in used


@pytest.mark.parametrize("filename", sorted(SMALL_FILES) + ["model.safetensors"])
def test_one_modified_byte_in_a_cached_pinned_file_is_refused_before_load_and_the_file_is_kept(tmp_path, filename):
    snapshot, manifest = _cache(tmp_path)
    target = snapshot / filename
    data = bytearray(target.read_bytes())
    data[len(data) // 2] ^= 0x01  # ONE bit of one byte: same size, so only the digest can catch it
    target.write_bytes(bytes(data))
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        _verify(tmp_path, manifest)
    assert target.read_bytes() == bytes(data)  # a pre-existing cache file is refused, never silently deleted


def test_a_truncated_cached_file_is_refused(tmp_path):
    snapshot, manifest = _cache(tmp_path)
    target = snapshot / "config.json"
    target.write_bytes(target.read_bytes()[:-1])
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        _verify(tmp_path, manifest)


def test_a_planted_extra_file_in_the_snapshot_is_refused_but_readme_is_tolerated(tmp_path):
    snapshot, manifest = _cache(tmp_path)
    (snapshot / "README.md").write_text("never read by from_pretrained")
    _verify(tmp_path, manifest)
    (snapshot / "added_tokens.json").write_text('{"<evil>": 99}')
    with pytest.raises(integrity.CheckpointUnlistedFileError):
        _verify(tmp_path, manifest)


def test_a_missing_pinned_file_is_fetched_not_assumed_and_a_failed_fetch_refuses_the_load(tmp_path, monkeypatch):
    # verify_hf_files fetches an absent file; with the network replaced by a failure the load is refused (nothing is trusted unseen).
    # The hub call is replaced explicitly: this test must never depend on, or reach, the network.
    import huggingface_hub

    real = huggingface_hub.hf_hub_download

    def only_local(*args, **kwargs):
        if kwargs.get("local_files_only"):
            return real(*args, **kwargs)
        raise ConnectionError("network access is replaced by a failure in this test")

    snapshot, manifest = _cache(tmp_path)
    (snapshot / "vocab.txt").unlink()
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", only_local)
    with pytest.raises(ConnectionError):
        _verify(tmp_path, manifest)
