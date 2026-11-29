"""PIPE-12: every loader that downloads or reuses a model checkpoint is wired to the digest gate, and the gate sits BEFORE the parser.

One section per loader. Each section shows the gate (a) accepting the pinned bytes, (b) refusing altered bytes on REUSE of a cache
without deleting it, (c) deleting a bad file the call itself just downloaded, and (d) that the thing which parses the bytes
(`torch.load`, `from_pretrained`, `load_model`, `exec` of layers.py, R `load()`) is never reached for a refusal. Nothing touches the
network; a test manifest pins synthetic bytes, so these tests prove wiring and ordering, while the shipped manifest's own digests
are covered in test_pipe12_checkpoint_integrity.py and test_pipe12_checkpoint_manifest_coverage.py.
"""

import hashlib
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

from pipeline.models import checkpoint_integrity as integrity

GOOD = b"pinned weights " * 200
BAD = b"altered weights" * 200  # same length as GOOD (15 * 200 bytes), different bytes


def _entry(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}


def _install(monkeypatch, artifacts=None, bundles=None, not_yet_pinned=None):
    manifest = {
        "schema_version": 1,
        "artifacts": artifacts or {},
        "bundles": bundles or {},
        "not_yet_pinned": not_yet_pinned or {},
    }
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
    return manifest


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

    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(a) or _Response(data))
    return calls


# ================================================================================================================ SpliceFormer


def test_spliceformer_download_is_verified_before_it_takes_its_cache_name(tmp_path, monkeypatch):
    from pipeline.models.spliceformer import loader

    name = "transformer_encoder_40k_171022_0"
    _install(monkeypatch, {f"spliceformer.{name}": _entry(GOOD)})
    _serve(monkeypatch, GOOD)
    dest = tmp_path / name
    assert loader.download_checkpoint(dest, checkpoint=name) == dest
    assert dest.read_bytes() == GOOD


def test_spliceformer_bad_download_is_deleted_and_never_reaches_the_cache(tmp_path, monkeypatch):
    from pipeline.models.spliceformer import loader

    name = "transformer_encoder_40k_171022_0"
    _install(monkeypatch, {f"spliceformer.{name}": _entry(GOOD)})
    _serve(monkeypatch, BAD)
    dest = tmp_path / name
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        loader.download_checkpoint(dest, checkpoint=name)
    assert not dest.exists()
    assert not (tmp_path / (name + ".part")).exists()


def test_spliceformer_unpinned_checkpoint_is_refused_before_any_request(tmp_path, monkeypatch):
    from pipeline.models.spliceformer import loader

    _install(monkeypatch, {})
    calls = _serve(monkeypatch, GOOD)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        loader.download_checkpoint(tmp_path / "x", checkpoint="transformer_encoder_40k_171022_0")
    assert calls == []


def test_spliceformer_cached_checkpoint_is_verified_before_torch_load_and_a_tampered_one_is_never_unpickled(
    tmp_path, monkeypatch
):
    from pipeline.models.spliceformer import loader

    name = "transformer_encoder_40k_171022_0"
    _install(monkeypatch, {f"spliceformer.{name}": _entry(GOOD)})
    path = tmp_path / name
    path.write_bytes(GOOD)
    loaded = []
    monkeypatch.setattr(loader.torch, "load", lambda *a, **k: loaded.append(a) or {"w": 1}, raising=False)
    model = mock.Mock()
    loader.load_checkpoint_into(model, path, "cpu")  # the pinned bytes: reaches torch.load
    assert len(loaded) == 1

    loaded.clear()
    path.write_bytes(BAD)  # altered AFTER a good download
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        loader.load_checkpoint_into(model, path, "cpu")
    assert loaded == [], "torch.load unpickles: it must never be handed bytes that failed verification"
    assert path.exists(), "a cached file that no longer matches is refused, not deleted"


# ================================================================================================================ HyenaDNA


@pytest.fixture
def hyena(tmp_path, monkeypatch):
    """HyenaDNA with the unpickling step and the git-lfs clone replaced by spies."""
    from models import hyenadna

    fake_backbone = types.ModuleType("standalone_hyenadna")
    fake_backbone.HyenaDNAModel = mock.MagicMock()
    monkeypatch.setitem(sys.modules, "standalone_hyenadna", fake_backbone)
    monkeypatch.setattr(hyenadna, "_allow_lightning_checkpoint_globals", lambda: None)
    load_calls = []
    monkeypatch.setattr(
        hyenadna.torch, "load", lambda *a, **k: load_calls.append(a) or {"state_dict": {}}, raising=False
    )
    monkeypatch.setattr(hyenadna.torch, "device", lambda d: d, raising=False)
    name = "hyenadna-medium-450k-seqlen"
    config = b'{"d_model": 4}'
    _install(
        monkeypatch,
        {f"t.{name}.config.json": _entry(config), f"t.{name}.weights.ckpt": _entry(GOOD)},
        {
            f"hyenadna.{name}": {
                "files": {"config.json": f"t.{name}.config.json", "weights.ckpt": f"t.{name}.weights.ckpt"}
            }
        },
    )
    directory = tmp_path / name
    directory.mkdir()
    (directory / "config.json").write_bytes(config)
    (directory / "weights.ckpt").write_bytes(GOOD)
    (directory / "README.md").write_text("a git clone also holds files that are never loaded")
    return types.SimpleNamespace(module=hyenadna, root=tmp_path, directory=directory, name=name, load_calls=load_calls)


def _run_hyena(h):
    try:
        h.module._load_hyenadna_checkpoint(str(h.root), h.name, "cpu")
    except integrity.CheckpointIntegrityError:
        raise
    except Exception:  # noqa: BLE001 - past the gate the (stubbed) backbone may complain; only reaching torch.load matters here
        pass


def test_hyenadna_pinned_checkpoint_directory_reaches_torch_load(hyena):
    _run_hyena(hyena)
    assert len(hyena.load_calls) == 1


def test_hyenadna_cached_weights_altered_after_download_are_refused_before_torch_load_and_kept(hyena):
    (hyena.directory / "weights.ckpt").write_bytes(BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        _run_hyena(hyena)
    assert hyena.load_calls == []
    assert (hyena.directory / "weights.ckpt").exists()


def test_hyenadna_cached_config_altered_after_download_is_refused(hyena):
    (hyena.directory / "config.json").write_bytes(b'{"d_model": 4096}')
    with pytest.raises(integrity.CheckpointIntegrityError):
        _run_hyena(hyena)
    assert hyena.load_calls == []


def test_hyenadna_unpinned_model_name_is_refused_before_a_clone(hyena, monkeypatch):
    ran = []
    monkeypatch.setattr(hyena.module.subprocess, "run", lambda *a, **k: ran.append(a))
    with pytest.raises(integrity.CheckpointNotPinnedError):
        hyena.module._load_hyenadna_checkpoint(str(hyena.root), "hyenadna-some-other-model", "cpu")
    assert ran == [], "nothing is cloned for an unpinned checkpoint"


def test_hyenadna_fresh_clone_that_fails_verification_is_removed(hyena, monkeypatch):
    import shutil

    shutil.rmtree(hyena.directory)  # nothing cached: the loader will clone

    def fake_clone(cmd, **kwargs):
        if cmd[:2] == ["git", "clone"]:
            hyena.directory.mkdir(parents=True)
            (hyena.directory / "config.json").write_bytes(b'{"d_model": 4}')
            (hyena.directory / "weights.ckpt").write_bytes(BAD)  # what a hostile mirror served

    monkeypatch.setattr(hyena.module.subprocess, "run", fake_clone)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        hyena.module._load_hyenadna_checkpoint(str(hyena.root), hyena.name, "cpu")
    assert not hyena.directory.exists(), "a clone this call made and could not verify is ours to delete"
    assert hyena.load_calls == []


# ================================================================================================================ RNA-FM


@pytest.fixture
def rnafm(tmp_path, monkeypatch):
    from models import rna_fm

    _install(monkeypatch, {"rna-fm.rna_fm_t12": _entry(GOOD)})
    monkeypatch.setattr(
        rna_fm, "_allow_argparse_namespace_in_checkpoints", lambda: None
    )  # needs real torch; irrelevant here
    instance = rna_fm.RNAFMModel.__new__(rna_fm.RNAFMModel)
    instance.logger = mock.Mock()
    instance.device = "cpu"
    loader_calls = []

    def loader(model_location=None):
        loader_calls.append(model_location)
        return ("model", "alphabet")

    return types.SimpleNamespace(
        module=rna_fm, instance=instance, loader=loader, loader_calls=loader_calls, tmp=tmp_path
    )


def test_rnafm_cached_weights_are_verified_before_they_are_loaded(rnafm, monkeypatch):
    cached = rnafm.tmp / "RNA-FM_pretrained.pth"
    cached.write_bytes(GOOD)
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: cached)
    assert rnafm.instance._load_pretrained_with_fallback(rnafm.loader, "rna_fm_t12") == ("model", "alphabet")
    assert rnafm.loader_calls == [str(cached)]


def test_rnafm_cached_weights_altered_after_download_are_refused_not_quarantined_and_not_loaded(rnafm, monkeypatch):
    cached = rnafm.tmp / "RNA-FM_pretrained.pth"
    cached.write_bytes(BAD)
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: cached)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        rnafm.instance._load_pretrained_with_fallback(rnafm.loader, "rna_fm_t12")
    assert rnafm.loader_calls == [], "the file must never reach torch.load / the loader"
    assert cached.exists() and cached.read_bytes() == BAD, "not quarantined, not renamed, not deleted"


def test_rnafm_unpinned_variant_is_refused_before_any_route_is_tried(rnafm, monkeypatch):
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: pytest.fail("no route may be tried"))
    with pytest.raises(integrity.CheckpointNotPinnedError):
        rnafm.instance._load_pretrained_with_fallback(rnafm.loader, "rna_fm_future_variant")


def test_rnafm_mirror_download_that_fails_verification_is_deleted_and_not_loaded(rnafm, monkeypatch):
    mirror = rnafm.tmp / "mirrored.pth"
    mirror.write_bytes(BAD)
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: None)
    monkeypatch.setattr(rnafm.module, "_fetch_from_official_hf_mirror", lambda variant, logger: mirror)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        rnafm.instance._load_pretrained_with_fallback(rnafm.loader, "rna_fm_t12")
    assert not mirror.exists()
    assert rnafm.loader_calls == []


def test_rnafm_mirror_download_that_verifies_is_loaded(rnafm, monkeypatch):
    mirror = rnafm.tmp / "mirrored.pth"
    mirror.write_bytes(GOOD)
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: None)
    monkeypatch.setattr(rnafm.module, "_fetch_from_official_hf_mirror", lambda variant, logger: mirror)
    rnafm.instance._load_pretrained_with_fallback(rnafm.loader, "rna_fm_t12")
    assert rnafm.loader_calls == [str(mirror)]


class _FakeHub:
    """A stand-in for torch.hub: downloads write `payload`, and loading records that it happened."""

    def __init__(self, hub_dir: Path, payload: bytes):
        self.dir = hub_dir
        self.payload = payload
        self.downloads = []
        self.loads = []

    def get_dir(self):
        return str(self.dir)

    def download_url_to_file(self, url, dst, hash_prefix=None, progress=True):
        self.downloads.append((url, dst))
        Path(dst).write_bytes(self.payload)

    def load_state_dict_from_url(self, url, model_dir=None, map_location=None, progress=True, check_hash=False, file_name=None,
                                 weights_only=False):  # fmt: skip
        self.loads.append((url, weights_only))
        return {"loaded": True}


def _hub_path(rnafm, monkeypatch, payload, preexisting=None):
    hub = _FakeHub(rnafm.tmp / "hub", payload)
    (hub.dir / "checkpoints").mkdir(parents=True)
    if preexisting is not None:
        (hub.dir / "checkpoints" / "RNA-FM_pretrained.pth").write_bytes(preexisting)
    monkeypatch.setattr(rnafm.module, "torch", types.SimpleNamespace(hub=hub), raising=False)
    monkeypatch.setattr(rnafm.module, "_cached_weights_path", lambda variant: None)
    monkeypatch.setattr(rnafm.module, "_fetch_from_official_hf_mirror", lambda variant, logger: None)

    def hub_loader(model_location=None):  # what fm.pretrained.rna_fm_t12() does: one call into torch.hub
        return rnafm.module.torch.hub.load_state_dict_from_url(
            "https://proj.cse.cuhk.edu.hk/rnafm/api/download?filename=RNA-FM_pretrained.pth",
            progress=True,
            map_location="cpu",
            file_name="RNA-FM_pretrained.pth",  # exactly how fm.pretrained calls it
        )

    return hub, hub_loader


def test_rnafm_upstream_endpoint_download_is_verified_before_torch_hub_unpickles_it(rnafm, monkeypatch):
    hub, hub_loader = _hub_path(rnafm, monkeypatch, GOOD)
    assert rnafm.instance._load_pretrained_with_fallback(hub_loader, "rna_fm_t12") == {"loaded": True}
    assert len(hub.downloads) == 1 and len(hub.loads) == 1
    assert hub.loads[0][1] is True, "weights_only=True is still forced"


def test_rnafm_upstream_endpoint_download_that_fails_verification_is_deleted_and_never_unpickled(rnafm, monkeypatch):
    hub, hub_loader = _hub_path(rnafm, monkeypatch, BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        rnafm.instance._load_pretrained_with_fallback(hub_loader, "rna_fm_t12")
    assert hub.loads == [], "torch.hub's own load (the unpickle) must not be reached"
    assert not (hub.dir / "checkpoints" / "RNA-FM_pretrained.pth").exists()


def test_rnafm_file_already_in_torch_hub_cache_that_fails_verification_is_refused_and_kept(rnafm, monkeypatch):
    hub, hub_loader = _hub_path(rnafm, monkeypatch, GOOD, preexisting=BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        rnafm.instance._load_pretrained_with_fallback(hub_loader, "rna_fm_t12")
    assert hub.downloads == [] and hub.loads == []
    assert (hub.dir / "checkpoints" / "RNA-FM_pretrained.pth").read_bytes() == BAD


# ================================================================================================================ Enformer / Borzoi / ESM-2 / Evo 2


def _plugin_run(monkeypatch, plugin_module, plugin_cls, package_name, fake_package):
    monkeypatch.setitem(sys.modules, package_name, fake_package)
    monkeypatch.setattr(
        plugin_module, "check_pip_package_availability", lambda *a, **k: plugin_module.PackageCheckStatus.PRESENT
    )
    return plugin_cls()


def test_enformer_verifies_its_pinned_files_before_from_pretrained_and_a_refusal_skips_from_pretrained(monkeypatch):
    from pipeline.models import enformer_plugin

    fake = mock.MagicMock()
    plugin = _plugin_run(monkeypatch, enformer_plugin, enformer_plugin.EnformerPlugin, "enformer_pytorch", fake)
    order = []
    monkeypatch.setattr(integrity, "verify_hf_files", lambda *a, **k: order.append(("verify", a)))
    fake.from_pretrained.side_effect = lambda *a, **k: order.append(("from_pretrained", None)) or mock.MagicMock()
    try:
        plugin._load_impl()
    except Exception:  # noqa: BLE001 - the stubbed model cannot be moved to a device; only the ordering is under test
        pass
    assert [step for step, _ in order][:2] == ["verify", "from_pretrained"]
    args = order[0][1]
    assert args[1] == enformer_plugin._ENFORMER_REVISION and tuple(args[3]) == ("config.json", "pytorch_model.bin")

    fake.from_pretrained.reset_mock()
    monkeypatch.setattr(
        integrity, "verify_hf_files", mock.Mock(side_effect=integrity.CheckpointDigestMismatchError("altered"))
    )
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        plugin._load_impl()
    assert not fake.from_pretrained.called


def test_borzoi_verifies_its_pinned_files_before_from_pretrained_and_a_refusal_skips_from_pretrained(monkeypatch):
    from pipeline.models import borzoi_plugin

    fake = mock.MagicMock()
    plugin = _plugin_run(monkeypatch, borzoi_plugin, borzoi_plugin.BorzoiPlugin, "borzoi_pytorch", fake)
    seen = []
    monkeypatch.setattr(integrity, "verify_hf_files", lambda *a, **k: seen.append(a))
    try:
        plugin._load_impl()
    except Exception:  # noqa: BLE001
        pass
    assert (
        seen
        and seen[0][1] == borzoi_plugin._BORZOI_REVISION
        and tuple(seen[0][3]) == ("config.json", "model.safetensors")
    )

    fake.Borzoi.from_pretrained.reset_mock()
    monkeypatch.setattr(
        integrity, "verify_hf_files", mock.Mock(side_effect=integrity.CheckpointDigestMismatchError("altered"))
    )
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        plugin._load_impl()
    assert not fake.Borzoi.from_pretrained.called


def _esm2_model(monkeypatch):
    from models import esm2

    model = esm2.ESM2Model.__new__(esm2.ESM2Model)
    model.device = "cpu"
    model.logger = mock.MagicMock()
    # distinct fakes (the fake transformers stub used when torch is absent shares one class between the two names)
    monkeypatch.setattr(esm2, "AutoTokenizer", mock.Mock(name="AutoTokenizer"))
    monkeypatch.setattr(esm2, "EsmModel", mock.Mock(name="EsmModel"))
    monkeypatch.setattr(esm2, "capture_hf_cache_artifact", mock.Mock())
    return esm2, model


def test_esm2_verifies_every_file_from_pretrained_reads_at_the_pinned_revision_before_loading(monkeypatch):
    # W4 closure: this test replaces test_esm2_fails_closed_before_from_pretrained_because_its_weights_are_not_pinned. ESM-2 is now pinned
    # (model.safetensors, config.json and the three tokenizer files, at commit 08e4846e), so the gate is verify_hf_files with strict_snapshot.
    esm2, model = _esm2_model(monkeypatch)
    order = []
    verify = mock.Mock(side_effect=lambda *a, **k: order.append("verify") or {})
    monkeypatch.setattr(integrity, "verify_hf_files", verify)
    esm2.AutoTokenizer.from_pretrained.side_effect = lambda *a, **k: order.append("tokenizer")
    esm2.EsmModel.from_pretrained.side_effect = lambda *a, **k: order.append("model") or mock.MagicMock()
    model._load_impl()
    assert order == ["verify", "tokenizer", "model"]
    args, kwargs = verify.call_args
    assert args[0] == "facebook/esm2_t33_650M_UR50D" and args[1] == "08e4846e537177426273712802403f7ba8261b6c"
    assert tuple(args[3]) == esm2.ESM2_PINNED_FILES
    assert kwargs["strict_snapshot"] is True


def test_esm2_a_tampered_or_unlisted_file_refuses_the_load_and_from_pretrained_is_never_called(monkeypatch):
    esm2, model = _esm2_model(monkeypatch)
    for error in (integrity.CheckpointDigestMismatchError("altered"), integrity.CheckpointUnlistedFileError("planted")):
        monkeypatch.setattr(integrity, "verify_hf_files", mock.Mock(side_effect=error))
        with pytest.raises(type(error)):
            model._load_impl()
    assert not esm2.AutoTokenizer.from_pretrained.called and not esm2.EsmModel.from_pretrained.called


def test_esm2_another_repo_or_revision_is_refused_before_any_download(monkeypatch):
    esm2, model = _esm2_model(monkeypatch)
    monkeypatch.setattr(
        esm2,
        "CONFIG",
        types.SimpleNamespace(models=types.SimpleNamespace(ESM2="someone-else/esm2_t33_650M_UR50D"), CACHE_DIR="/nonexistent"),
    )
    downloads = mock.Mock()
    monkeypatch.setattr("huggingface_hub.hf_hub_download", downloads)
    with pytest.raises(integrity.CheckpointNotPinnedError):  # no manifest entry for that repo id: nothing is fetched
        model._load_impl()
    assert not downloads.called and not esm2.EsmModel.from_pretrained.called
    monkeypatch.undo()
    esm2, model = _esm2_model(monkeypatch)
    monkeypatch.setattr(esm2, "_ESM2_REVISION", "main")
    with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
        model._load_impl()
    assert not esm2.EsmModel.from_pretrained.called


def _evo2_model(monkeypatch):
    from models import evo2

    model = evo2.Evo2Model.__new__(evo2.Evo2Model)
    model.device = evo2.torch.device("cuda") if hasattr(evo2.torch, "device") else "cuda"
    constructed = mock.MagicMock()
    fake_module = types.ModuleType("evo2")
    fake_module.Evo2 = constructed
    monkeypatch.setitem(sys.modules, "evo2", fake_module)
    monkeypatch.setattr(evo2.torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(evo2, "get_cuda_compute_capability", lambda: (8, 0))
    monkeypatch.setattr(evo2, "check_pip_package_availability", lambda *a, **k: evo2.PackageCheckStatus.PRESENT)
    return evo2, model, constructed


def test_evo2_an_unpinned_variant_is_refused_before_the_package_is_asked_for_weights(monkeypatch):
    # W4 closure: replaces test_evo2_fails_closed_before_the_package_is_asked_for_weights_because_they_are_not_pinned. The default
    # variant evo2_7b_base is now pinned; every OTHER variant still has no entry and is refused with no network access at all.
    evo2, model, constructed = _evo2_model(monkeypatch)
    monkeypatch.setattr(
        evo2, "CONFIG", types.SimpleNamespace(models=types.SimpleNamespace(EVO2_VARIANT="evo2_40b"), CACHE_DIR="/nonexistent")
    )
    downloads = mock.Mock()
    monkeypatch.setattr("huggingface_hub.hf_hub_download", downloads)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        model._load_impl()
    assert not constructed.called and not downloads.called


def test_evo2_the_pinned_weights_are_verified_then_handed_to_the_package_by_local_path(monkeypatch, tmp_path):
    evo2, model, constructed = _evo2_model(monkeypatch)
    weights = tmp_path / "evo2_7b_base.pt"
    weights.write_bytes(b"weights")
    order = []
    monkeypatch.setattr(integrity, "verify_hf_files", mock.Mock(side_effect=lambda *a, **k: order.append("verify") or {}))
    monkeypatch.setattr("huggingface_hub.hf_hub_download", mock.Mock(return_value=str(weights)))
    constructed.side_effect = lambda *a, **k: order.append("construct") or mock.MagicMock()
    model._load_impl()
    assert order == ["verify", "construct"]
    args, kwargs = integrity.verify_hf_files.call_args
    assert args[:2] == ("arcinstitute/evo2_7b_base", "074097e9dc788e8bfe045d6495b9f6153a7c6bfc")
    assert tuple(args[3]) == ("evo2_7b_base.pt",)
    assert constructed.call_args.args == ("evo2_7b_base",) and constructed.call_args.kwargs == {"local_path": str(weights)}


def test_evo2_tampered_weights_are_refused_and_the_package_is_never_constructed(monkeypatch):
    evo2, model, constructed = _evo2_model(monkeypatch)
    monkeypatch.setattr(
        integrity, "verify_hf_files", mock.Mock(side_effect=integrity.CheckpointDigestMismatchError("altered"))
    )
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        model._load_impl()
    assert not constructed.called


# ================================================================================================================ MMSplice


@pytest.fixture
def mmsplice_model_dir(tmp_path):
    """Points CONFIG.mmsplice.MODEL_DIR (a frozen dataclass: same object.__setattr__ idiom as test_mmsplice_loader.py) at tmp_path."""
    from config import CONFIG

    original = CONFIG.mmsplice.MODEL_DIR
    object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", str(tmp_path))
    yield tmp_path
    object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", original)


def _mmsplice_dir(tmp_path, tamper=None):
    from pipeline.models.mmsplice.models import MODEL_FILENAMES

    (tmp_path / "models").mkdir()
    layers = b"# stands in for mmsplice/layers.py\n"
    (tmp_path / "layers.py").write_bytes(layers)
    artifacts = {"mmsplice.layers.py": _entry(layers)}
    for filename in MODEL_FILENAMES.values():
        data = f"keras weights {filename}".encode()
        (tmp_path / "models" / filename).write_bytes(data)
        artifacts[f"mmsplice.{filename}"] = _entry(data)
    if tamper:
        target = tmp_path / tamper
        target.write_bytes(target.read_bytes() + b" altered")
    return artifacts


@pytest.mark.parametrize("tampered", ["layers.py", "models/Donor.h5", "models/Exon.h5"])
def test_mmsplice_refuses_altered_layers_or_weights_before_executing_or_loading_anything(
    tmp_path, monkeypatch, mmsplice_model_dir, tampered
):
    from pipeline.models.mmsplice import loader

    _install(monkeypatch, _mmsplice_dir(tmp_path, tamper=tampered))
    monkeypatch.setattr(loader, "check_pip_package_availability", lambda *a, **k: loader.PackageCheckStatus.PRESENT)
    executed = []
    monkeypatch.setattr(loader, "_resolve_mmsplice_package_dir", lambda: str(tmp_path))
    monkeypatch.setattr(loader, "_load_module_from_path", lambda *a, **k: executed.append(a))
    instance = loader.MMSpliceModel.__new__(loader.MMSpliceModel)
    instance.logger = mock.Mock()
    instance._keras_models = {}
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        instance._load_impl()
    assert executed == [], "layers.py is executed by the loader: it must not be, once any pinned file fails"


def test_mmsplice_pinned_files_pass_the_gate_and_reach_layers_execution(tmp_path, monkeypatch, mmsplice_model_dir):
    from pipeline.models.mmsplice import loader

    _install(monkeypatch, _mmsplice_dir(tmp_path))
    monkeypatch.setattr(loader, "check_pip_package_availability", lambda *a, **k: loader.PackageCheckStatus.PRESENT)

    class _Reached(Exception):
        pass

    def reached(*a, **k):
        raise _Reached

    monkeypatch.setattr(loader, "_resolve_mmsplice_package_dir", lambda: str(tmp_path))
    monkeypatch.setattr(loader, "_load_module_from_path", reached)
    instance = loader.MMSpliceModel.__new__(loader.MMSpliceModel)
    instance.logger = mock.Mock()
    instance._keras_models = {}
    with pytest.raises(_Reached):
        instance._load_impl()


# ================================================================================================================ SPiP


def test_spip_download_is_verified_before_it_takes_its_name_and_a_bad_one_is_deleted(tmp_path, monkeypatch):
    from pipeline.models.spip import loader

    _install(monkeypatch, {"spip.model.RData": _entry(GOOD)})
    _serve(monkeypatch, GOOD)
    dest = tmp_path / "model.RData"
    loader._download_file("https://example.invalid/model.RData", dest, "spip.model.RData")
    assert dest.read_bytes() == GOOD

    bad = tmp_path / "other" / "model.RData"
    _serve(monkeypatch, BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        loader._download_file("https://example.invalid/model.RData", bad, "spip.model.RData")
    assert not bad.exists() and not (bad.parent / "model.RData.part").exists()


def test_spip_download_requires_an_artifact_id_and_refuses_an_unpinned_one_before_any_request(tmp_path, monkeypatch):
    from pipeline.models.spip import loader

    _install(monkeypatch, {})
    calls = _serve(monkeypatch, GOOD)
    with pytest.raises(ValueError):
        loader._download_file("https://example.invalid/x", tmp_path / "x")
    with pytest.raises(integrity.CheckpointNotPinnedError):
        loader._download_file("https://example.invalid/x", tmp_path / "x", "spip.nothing")
    assert calls == []


def test_spip_reused_reference_file_altered_after_download_is_refused_before_anything_is_fetched(tmp_path, monkeypatch):
    from pipeline.models.spip import loader

    names = ["model.RData", "RefFiles.RData", "dataRefSeqhg19.RData", "transcriptome_hg19.RData"]
    _install(monkeypatch, {f"spip.{n}": _entry(GOOD) for n in names})
    calls = _serve(monkeypatch, GOOD)
    ref_dir = tmp_path / "runtime" / "RefFiles"
    ref_dir.mkdir(parents=True)
    for n in names:
        (ref_dir / n).write_bytes(GOOD)
    loader.prepare_runtime_dir(tmp_path)  # everything present and pinned: no network, no error
    assert calls == []

    (ref_dir / "model.RData").write_bytes(BAD)
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        loader.prepare_runtime_dir(tmp_path)
    assert (ref_dir / "model.RData").read_bytes() == BAD, "refused, not replaced or deleted"
    assert calls == []


def test_spip_unpinned_genome_is_refused(tmp_path, monkeypatch):
    from pipeline.models.spip import loader

    _install(monkeypatch, {f"spip.{n}": _entry(GOOD) for n in ("model.RData", "RefFiles.RData")})
    calls = _serve(monkeypatch, GOOD)
    with pytest.raises(integrity.CheckpointNotPinnedError):
        loader.prepare_runtime_dir(tmp_path, genome="hg99")
    assert calls == []
