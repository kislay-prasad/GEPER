"""PIPE-12 follow-up: RNA-FM's HuggingFace mirror is fetched at an immutable revision, never at the movable `main` branch.

`models/rna_fm.py::_fetch_from_official_hf_mirror` used to call `hf_hub_download` with no `revision` (which follows `main`). It now
passes the commit `91d4a46d...` (live 2026-11-28: https://huggingface.co/api/models/cuhkaih/rnafm -> sha 91d4a46d..., whose tree lists the
LFS oids that equal the manifest digests) for both weight files, and an unexpected revision raises
`CheckpointReferenceNotApprovedError` instead of being swallowed into the "fall through to the upstream endpoint" path.
The network is replaced by a fake `huggingface_hub`; nothing is downloaded.
"""

import hashlib
import inspect
import sys
import types
from unittest import mock

import pytest

from models import rna_fm
from pipeline.models import checkpoint_integrity as integrity

REVISION = "91d4a46d28d8054a7b429955e8fc0c253ba0afd6"  # independent statement of the pin
GOOD = b"pinned rna-fm weights " * 100
BAD = b"altered rna-fm weights" * 100  # same length as GOOD


def _install(monkeypatch, variant="rna_fm_t12"):
    manifest = {
        "schema_version": 1,
        "artifacts": {f"rna-fm.{variant}": {"sha256": hashlib.sha256(GOOD).hexdigest(), "size_bytes": len(GOOD)}},
        "bundles": {},
        "not_yet_pinned": {},
    }
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)


def _fake_hub(tmp_path, payload):
    """A fake huggingface_hub whose hf_hub_download records its kwargs and 'downloads' `payload`."""
    calls = []

    def hf_hub_download(**kwargs):
        calls.append(kwargs)
        source = tmp_path / "hf_cache_download.pth"
        source.write_bytes(payload)
        return str(source)

    module = types.ModuleType("huggingface_hub")
    module.hf_hub_download = hf_hub_download
    return module, calls


@pytest.fixture
def hub(tmp_path, monkeypatch):
    checkpoints = tmp_path / "torch_hub_checkpoints"
    monkeypatch.setattr(rna_fm, "_torch_hub_checkpoint_path", lambda filename: checkpoints / filename)
    monkeypatch.setattr(rna_fm, "ensure_pip_package_available", lambda *a, **k: True)
    return checkpoints


# ------------------------------------------------------------------------------------------------------------------- positive


def test_the_revision_constant_the_default_argument_and_the_manifest_all_name_the_same_commit():
    assert rna_fm._HF_MIRROR_REVISION == REVISION
    assert rna_fm._APPROVED_HF_MIRROR_REVISIONS == frozenset({REVISION})
    assert inspect.signature(rna_fm._fetch_from_official_hf_mirror).parameters["revision"].default == REVISION
    manifest = integrity.load_default_manifest()["artifacts"]
    for artifact_id in ("rna-fm.rna_fm_t12", "rna-fm.mrna_fm_t12"):
        assert manifest[artifact_id]["provenance"]["pinned_reference"]["identifier"] == REVISION
        assert f"/resolve/{REVISION}/" in manifest[artifact_id]["source_url"]


@pytest.mark.parametrize(
    "variant,filename", [("rna_fm_t12", "RNA-FM_pretrained.pth"), ("mrna_fm_t12", "mRNA-FM_pretrained.pth")]
)
def test_the_hub_download_is_made_with_the_pinned_revision_for_both_weight_files(
    tmp_path, monkeypatch, hub, variant, filename
):
    fake, calls = _fake_hub(tmp_path, GOOD)
    with mock.patch.dict(sys.modules, {"huggingface_hub": fake}):
        result = rna_fm._fetch_from_official_hf_mirror(variant, mock.Mock())
    assert result is not None and result.read_bytes() == GOOD
    assert len(calls) == 1
    assert calls[0]["revision"] == REVISION
    assert calls[0]["repo_id"] == "cuhkaih/rnafm"
    assert calls[0]["filename"] == filename


def test_the_load_path_reaches_the_mirror_fetch_with_the_default_pinned_revision(tmp_path, monkeypatch, hub):
    """`_load_pretrained_with_fallback` -> `_fetch_from_official_hf_mirror(variant, logger)`: no caller-supplied revision, so the pin applies."""
    _install(monkeypatch)
    fake, calls = _fake_hub(tmp_path, GOOD)
    monkeypatch.setattr(rna_fm, "_cached_weights_path", lambda variant: None)
    monkeypatch.setattr(rna_fm, "_allow_argparse_namespace_in_checkpoints", lambda: None)
    instance = rna_fm.RNAFMModel.__new__(rna_fm.RNAFMModel)
    instance.logger = mock.Mock()
    loaded = []

    def loader(model_location=None):
        loaded.append(model_location)
        return ("model", "alphabet")

    with mock.patch.dict(sys.modules, {"huggingface_hub": fake}):
        assert instance._load_pretrained_with_fallback(loader, "rna_fm_t12") == ("model", "alphabet")
    assert [c["revision"] for c in calls] == [REVISION]
    assert len(loaded) == 1


# ------------------------------------------------------------------------------------------------------------------ negative

UNAPPROVED = [
    "main",
    "master",
    "refs/heads/main",
    "v1",
    "",
    None,
    "91d4a46",  # abbreviated
    REVISION.upper(),
    REVISION + "0",
    "8aa19b35d5e00ec37f30a7722061cef476daf706",  # a REAL earlier commit of the same repo: valid shape, not approved
]


@pytest.mark.parametrize("revision", UNAPPROVED)
def test_an_unexpected_revision_is_refused_before_any_download_and_is_not_swallowed_into_the_fallback(
    tmp_path, hub, revision
):
    fake, calls = _fake_hub(tmp_path, GOOD)
    with mock.patch.dict(sys.modules, {"huggingface_hub": fake}):
        with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
            rna_fm._fetch_from_official_hf_mirror("rna_fm_t12", mock.Mock(), revision=revision)
    assert calls == [], "nothing may be fetched for an unapproved revision"
    assert not hub.exists() or not any(hub.iterdir())


def test_the_public_validator_refuses_unexpected_revisions_and_accepts_the_pin():
    assert rna_fm.require_approved_hf_mirror_revision(REVISION) == REVISION
    for bad in UNAPPROVED:
        with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
            rna_fm.require_approved_hf_mirror_revision(bad)


def test_a_digest_mismatch_of_the_bytes_fetched_at_the_pinned_revision_is_refused_deleted_and_never_loaded(
    tmp_path, monkeypatch, hub
):
    _install(monkeypatch)
    fake, calls = _fake_hub(tmp_path, BAD)
    monkeypatch.setattr(rna_fm, "_cached_weights_path", lambda variant: None)
    monkeypatch.setattr(rna_fm, "_allow_argparse_namespace_in_checkpoints", lambda: None)
    instance = rna_fm.RNAFMModel.__new__(rna_fm.RNAFMModel)
    instance.logger = mock.Mock()
    loaded = []
    with mock.patch.dict(sys.modules, {"huggingface_hub": fake}):
        with pytest.raises(integrity.CheckpointDigestMismatchError):
            instance._load_pretrained_with_fallback(
                lambda model_location=None: loaded.append(model_location), "rna_fm_t12"
            )
    assert [c["revision"] for c in calls] == [REVISION]
    assert loaded == [], "the file must never reach the unpickler"
    assert not (hub / "RNA-FM_pretrained.pth").exists(), "a copy this call made and could not verify is deleted"
