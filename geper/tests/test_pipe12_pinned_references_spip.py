"""PIPE-12 follow-up: SPiP's GitHub-hosted reference files are fetched from an immutable commit, never from `master`.

`pipeline/models/spip/loader.py` used `https://raw.githubusercontent.com/LBGC-CFB/SPiP/master/`. It now uses the commit `cae95fe0...`
(live 2026-11-28: `git ls-remote https://github.com/LBGC-CFB/SPiP.git` -> refs/heads/master = cae95fe0..., and the four files at that
commit have exactly the manifest digests). Any other commit, a branch or a tag is refused with `CheckpointReferenceNotApprovedError`
at the fetch point. The SourceForge transcriptome files have no immutable identifier and stay protected by their digest only; that
is recorded in the manifest and asserted here. The network is replaced by a fake `requests.get`; nothing is downloaded.
"""

import hashlib

import pytest

from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.spip import loader

COMMIT = "cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0"  # independent statement of the pin
GOOD = b"pinned spip reference " * 100
BAD = b"altered spip reference" * 100  # same length as GOOD
GITHUB_IDS = ("spip.model.RData", "spip.RefFiles.RData", "spip.dataRefSeqhg19.RData")
SOURCEFORGE_ID = "spip.transcriptome_hg19.RData"


def _install(monkeypatch):
    entry = {"sha256": hashlib.sha256(GOOD).hexdigest(), "size_bytes": len(GOOD)}
    manifest = {
        "schema_version": 1,
        "artifacts": {artifact_id: dict(entry) for artifact_id in (*GITHUB_IDS, SOURCEFORGE_ID)},
        "bundles": {},
        "not_yet_pinned": {},
    }
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)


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


def _serve(monkeypatch, data):
    import requests

    urls = []
    monkeypatch.setattr(requests, "get", lambda url, *a, **k: urls.append(url) or _Response(data))
    return urls


def _forbid_network(monkeypatch):
    import requests

    def boom(*a, **k):
        raise AssertionError("no request may be made for an unapproved reference")

    monkeypatch.setattr(requests, "get", boom)


# ------------------------------------------------------------------------------------------------------------------- positive


def test_the_constant_the_base_url_and_the_manifest_all_name_the_same_commit():
    assert loader.SPIP_GITHUB_COMMIT == COMMIT
    assert loader.APPROVED_SPIP_COMMITS == frozenset({COMMIT})
    assert loader._GITHUB_RAW_BASE == f"https://raw.githubusercontent.com/LBGC-CFB/SPiP/{COMMIT}/"
    manifest = integrity.load_default_manifest()["artifacts"]
    for artifact_id in (
        "spip.model.RData",
        "spip.RefFiles.RData",
        "spip.dataRefSeqhg19.RData",
        "spip.dataRefSeqhg38.RData",
    ):
        reference = manifest[artifact_id]["provenance"]["pinned_reference"]
        assert reference["identifier"] == COMMIT
        assert manifest[artifact_id]["source_url"].startswith(
            f"https://raw.githubusercontent.com/LBGC-CFB/SPiP/{COMMIT}/RefFiles/"
        )


def test_the_transcriptomes_are_recorded_as_same_origin_checksum_with_no_immutable_identifier():
    manifest = integrity.load_default_manifest()["artifacts"]
    for artifact_id in ("spip.transcriptome_hg19.RData", "spip.transcriptome_hg38.RData"):
        reference = manifest[artifact_id]["provenance"]["pinned_reference"]
        assert reference["evidence_class"] == "same_origin_checksum"
        assert reference["identifier"] is None
        assert manifest[artifact_id]["source_url"].startswith("https://sourceforge.net/")


def test_prepare_runtime_dir_fetches_every_github_file_at_the_commit_and_the_transcriptome_from_sourceforge(
    tmp_path, monkeypatch
):
    _install(monkeypatch)
    urls = _serve(monkeypatch, GOOD)
    runtime = loader.prepare_runtime_dir(tmp_path, "hg19")
    assert runtime == tmp_path / "runtime"
    github = [u for u in urls if "githubusercontent" in u]
    assert sorted(github) == sorted(
        f"https://raw.githubusercontent.com/LBGC-CFB/SPiP/{COMMIT}/RefFiles/{name}"
        for name in ("model.RData", "RefFiles.RData", "dataRefSeqhg19.RData")
    )
    assert [u for u in urls if "sourceforge" in u] == [
        "https://sourceforge.net/projects/splicing-prediction-pipeline/files/transcriptome/transcriptome_hg19.RData/download"
    ]
    assert len(urls) == 4
    for name in ("model.RData", "RefFiles.RData", "dataRefSeqhg19.RData", "transcriptome_hg19.RData"):
        assert (runtime / "RefFiles" / name).read_bytes() == GOOD


# ------------------------------------------------------------------------------------------------------------------ negative

UNAPPROVED = [
    "master",
    "main",
    "HEAD",
    "v2.1",
    "cae95fe",  # abbreviated
    COMMIT.upper(),
    COMMIT + "0",
    "",
    "6a0c15fab8e08aeeb084b189c28795a183bd0e9f",  # a REAL SPiP commit (refs/pull/10/head): valid shape, not approved
]


@pytest.mark.parametrize("ref", UNAPPROVED)
def test_an_unexpected_commit_or_movable_ref_is_refused_by_the_url_builder_and_the_validator(ref):
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        loader.github_raw_base(ref)
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        loader.require_approved_spip_commit(ref)
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        loader.require_pinned_github_url(f"https://raw.githubusercontent.com/LBGC-CFB/SPiP/{ref}/RefFiles/model.RData")


@pytest.mark.parametrize("ref", UNAPPROVED)
def test_prepare_runtime_dir_refuses_a_base_url_at_an_unexpected_ref_before_any_request(tmp_path, monkeypatch, ref):
    _install(monkeypatch)
    _forbid_network(monkeypatch)
    monkeypatch.setattr(loader, "_GITHUB_RAW_BASE", f"https://raw.githubusercontent.com/LBGC-CFB/SPiP/{ref}/")
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        loader.prepare_runtime_dir(tmp_path, "hg19")
    assert not any((tmp_path / "runtime" / "RefFiles").glob("*.RData"))


def test_the_download_helper_itself_refuses_a_master_url(tmp_path, monkeypatch):
    _install(monkeypatch)
    _forbid_network(monkeypatch)
    dest = tmp_path / "model.RData"
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        loader._download_file(
            "https://raw.githubusercontent.com/LBGC-CFB/SPiP/master/RefFiles/model.RData", dest, "spip.model.RData"
        )
    assert not dest.exists() and not (tmp_path / "model.RData.part").exists()


def test_a_non_github_url_is_not_mistaken_for_a_github_ref():
    url = "https://sourceforge.net/projects/splicing-prediction-pipeline/files/transcriptome/transcriptome_hg19.RData/download"
    assert loader.require_pinned_github_url(url) == url


def test_a_digest_mismatch_of_the_stream_fetched_at_the_pinned_commit_is_refused_and_leaves_nothing(
    tmp_path, monkeypatch
):
    _install(monkeypatch)
    urls = _serve(monkeypatch, BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        loader.prepare_runtime_dir(tmp_path, "hg19")
    assert urls and all(COMMIT in u or "sourceforge" in u for u in urls)
    ref_dir = tmp_path / "runtime" / "RefFiles"
    assert not list(ref_dir.glob("*.part")), "the bad download is deleted"
    assert not (ref_dir / "model.RData").exists() and not (ref_dir / "RefFiles.RData").exists()
