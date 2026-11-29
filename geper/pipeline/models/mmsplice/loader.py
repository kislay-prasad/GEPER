"""
MMSplice model loader.

WHY THIS DOESN'T `import mmsplice` (read before "simplifying" this)
--------------------------------------------------------------------
See the top-of-file docstring in `pipeline/models/mmsplice/utils.py`
for the full dependency-chain analysis. Short version: the official
`mmsplice` PyPI package pins `cyvcf2<=0.30.15`, which cannot be built
on CPython 3.12+ and has no matching prebuilt wheel, and `mmsplice`'s
own `__init__.py` unconditionally imports that entire chain
(`mmsplice.mmsplice` -> `mmsplice.utils` / `mmsplice.exon_dataloader`
-> `kipoiseq`/`kipoi`/`pyranges` -> `cyvcf2`) even though GEPER never
uses any of the VCF-dataloader functionality those packages exist
for.

This loader therefore:
  1. Installs the `mmsplice` PyPI package with `--no-deps` (so pip
     never even attempts to resolve/build cyvcf2), purely to obtain
     the package's *data files* -- the five official pretrained Keras
     `.h5` weight files under `<mmsplice>/models/`.
  2. Loads `<mmsplice>/layers.py` directly **by file path** via
     `importlib.util.spec_from_file_location`, bypassing Python's
     normal package-import machinery entirely so `mmsplice/__init__.py`
     is never executed and the kipoiseq/cyvcf2 chain is never touched.
     `layers.py` itself imports only `tensorflow`/`scipy`/`numpy` (no
     kipoiseq), so this is safe and self-contained. It defines the two
     custom Keras layers (`ConvDNA`, `GlobalAveragePooling1D_Mask0`)
     the five `.h5` files need to deserialize.
  3. Loads each `.h5` file with `tensorflow.keras.models.load_model`,
     giving those two layer classes as `custom_objects`.

Every one of the five submodels loaded this way is the real, official,
unmodified MMSplice network (Cheng et al. 2019, *Genome Biology*) --
this is not a re-trained or approximated model.

This same "load once, cache, reuse" contract every other GEPER model
uses (`BaseGenomicModel` + `ModelCache`) applies here unchanged: the
five Keras models are loaded exactly once per process and reused for
every subsequent variant.
"""

import importlib.util
import os
import tempfile
from typing import Any, Dict, List, Optional, Tuple

from config import CONFIG
from models.base_model import BaseGenomicModel
from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.mmsplice.models import MODEL_FILENAMES, MODULE_NAMES, ModularScores
from pipeline.models.mmsplice.utils import SeqSplitter, encode_batch
from utils.auto_install import (
    PackageCheckStatus,
    _auto_install_disabled_for_tests,
    check_pip_package_availability,
    auto_install_enabled,
    ensure_pip_package_available,
    install_timeout_seconds,
    installer_refusal_reason,
    is_pip_package_installed,
)
from utils.exceptions import ModelInferenceError, ModelLoadError
from utils.logger import get_logger

logger = get_logger(__name__)

_MMSPLICE_PIP_NAME = "mmsplice"

# PIPE-12 follow-up: the runtime fallback used to run `pip install --no-deps mmsplice` -- no version, no hash. It now installs
# EXACTLY this wheel: the version and the wheel's SHA-256 (PyPI JSON API https://pypi.org/pypi/mmsplice/2.4.0/json, and
# re-derived by hashing the downloaded wheel, 2026-11-28; the sdist is e467f5a9...c0ed and is deliberately NOT accepted because
# `--only-binary=:all:` is used and only the wheel hash is listed). `--require-hashes` makes pip verify it, and requires every
# requirement to be hashed, hence `--no-deps` and a one-line requirements file. The Dockerfile carries the same line. The tests
# keep these constants equal to the Dockerfile and to `provenance.pinned_reference` of the `mmsplice.*` manifest entries.
PINNED_MMSPLICE_VERSION = "2.4.0"
PINNED_MMSPLICE_WHEEL_SHA256 = "d70a3a281b9433b89e6a8612cc2ca2611f54c35b90f46e16772b2868ec94b60a"
PINNED_MMSPLICE_REQUIREMENT_LINE = (
    f"{_MMSPLICE_PIP_NAME}=={PINNED_MMSPLICE_VERSION} --hash=sha256:{PINNED_MMSPLICE_WHEEL_SHA256}"
)


def pinned_mmsplice_pip_args(requirements_file: str) -> List[str]:
    """The pip arguments (after `python -m pip`) that install exactly the pinned wheel and nothing else, verified by hash."""
    return ["install", "--quiet", "--no-deps", "--require-hashes", "--only-binary=:all:", "-r", requirements_file]


def installed_mmsplice_version() -> Optional[str]:
    """Version of the installed `mmsplice` distribution (read from package metadata; nothing is imported), or None."""
    from importlib import metadata

    importlib.invalidate_caches()  # a package installed earlier in this process must be visible
    try:
        return metadata.version(_MMSPLICE_PIP_NAME)
    except metadata.PackageNotFoundError:
        return None


def require_pinned_mmsplice_version(installed: Optional[str] = None) -> str:
    """Raises `ModelLoadError` unless the installed `mmsplice` distribution is EXACTLY `PINNED_MMSPLICE_VERSION`. A missing or
    unreadable version is refused too (fail closed). `installed` is for tests; by default the real metadata is read."""
    version = installed if installed is not None else installed_mmsplice_version()
    if version != PINNED_MMSPLICE_VERSION:
        raise integrity.CheckpointReferenceNotApprovedError(
            f"The installed 'mmsplice' package is version {version!r}; only {PINNED_MMSPLICE_VERSION} (the version whose weights "
            "and layers.py are pinned in checkpoint_manifest.json) is accepted. Refusing to use it. Install the pinned wheel "
            f"({PINNED_MMSPLICE_REQUIREMENT_LINE}) or point GEPER_MMSPLICE_MODEL_DIR at verified 2.4.0 files."
        )
    return version


# Cache of the --no-deps auto-install outcome, same "cheap check,
# install-once, cache the outcome" shape as utils/auto_install.py.
#
# INVARIANT: this only ever holds the outcome of a REAL install attempt.
# A check skipped under pytest is not a result and is never written here
# -- see the guard in `_ensure_mmsplice_package_files_available` -- so a
# cached False always means "attempted, and it failed", never "we did
# not look".
_NO_DEPS_INSTALL_RESULT: Dict[str, bool] = {}


def _ensure_mmsplice_package_files_available() -> PackageCheckStatus:
    """
    Idempotent, automatic setup: installs the `mmsplice` PyPI package
    with `--no-deps` (see module docstring) if it isn't already
    present, purely so its bundled `.h5` weight files and `layers.py`
    exist on disk. Never triggers a normal `import mmsplice` anywhere
    in this process.
    """
    if is_pip_package_installed(_MMSPLICE_PIP_NAME):
        return PackageCheckStatus.PRESENT
    if _MMSPLICE_PIP_NAME in _NO_DEPS_INSTALL_RESULT:
        # A real attempt already happened this process; its outcome stands.
        return PackageCheckStatus.PRESENT if _NO_DEPS_INSTALL_RESULT[_MMSPLICE_PIP_NAME] else PackageCheckStatus.ABSENT
    if _auto_install_disabled_for_tests():
        # THE SECOND SEAM. `utils/auto_install.py` refuses to spawn a
        # live `pip install` under pytest -- an unpinned install running
        # mid-run makes package availability mutable process state, so
        # outcomes start depending on test order and network reach (see
        # that guard's docstring for the CI run that proved it). This
        # install path is separate code and honoured none of that: it
        # shelled out regardless, and was safe only because both callers
        # happen to short-circuit first.
        #
        # NOT memoised, deliberately: the cache exists solely to avoid
        # re-running the subprocess, this branch never reaches the
        # subprocess, so the write would buy nothing -- while a cached
        # False would be read straight back as a confirmed ABSENT,
        # reintroducing the conflation inside its own fix.
        return PackageCheckStatus.NOT_CHECKED

    if not auto_install_enabled():
        # PIPE-11: nothing is spawned; not cached (the cache records real attempts only).
        logger.warning(installer_refusal_reason("mmsplice"))
        return PackageCheckStatus.ABSENT

    import subprocess
    import sys

    logger.info(
        f"'mmsplice' package files are not present; installing 'mmsplice=={PINNED_MMSPLICE_VERSION}' (wheel SHA-256 pinned, "
        "--require-hashes) "
        "with --no-deps now (its own pinned 'cyvcf2<=0.30.15' "
        "dependency cannot build on this Python and is not needed by "
        "GEPER's integration -- see pipeline/models/mmsplice/utils.py "
        "module docstring)."
    )
    # PIPE-12 follow-up: exact version AND wheel hash, enforced by pip itself (`--require-hashes`). A wheel with a different hash
    # (a replaced upload, a poisoned mirror) fails the install instead of being installed.
    with tempfile.TemporaryDirectory(prefix="geper_mmsplice_req_") as requirements_dir:
        requirements_file = os.path.join(requirements_dir, "mmsplice-requirements.txt")
        with open(requirements_file, "w", encoding="utf-8") as fh:
            fh.write(PINNED_MMSPLICE_REQUIREMENT_LINE + "\n")
        base_cmd = [sys.executable, "-m", "pip", *pinned_mmsplice_pip_args(requirements_file)]
        try:
            result = subprocess.run(base_cmd, capture_output=True, text=True, timeout=install_timeout_seconds())
        except subprocess.TimeoutExpired:
            # PIPE-11: an install that hangs is abandoned, not waited for.
            result = subprocess.CompletedProcess(base_cmd, 124, "", f"timed out after {install_timeout_seconds()}s")
        if result.returncode != 0 and "externally-managed-environment" in (result.stderr or ""):
            # PIPE-11: never `--break-system-packages` (the hash-pinned wheel is still the only thing that may be installed,
            # and an externally-managed interpreter is not ours to override).
            logger.error(
                "pip refused the 'mmsplice' install: this interpreter is externally managed (PEP 668). No "
                "--break-system-packages retry is made; bake the pinned wheel into the image or use a virtual environment."
            )
    ok = result.returncode == 0 and is_pip_package_installed(_MMSPLICE_PIP_NAME)
    if not ok:
        logger.error(f"Automatic 'mmsplice --no-deps' installation failed: {(result.stderr or '').strip()[-500:]}")
    _NO_DEPS_INSTALL_RESULT[_MMSPLICE_PIP_NAME] = ok
    return PackageCheckStatus.PRESENT if ok else PackageCheckStatus.ABSENT


def _resolve_mmsplice_package_dir() -> Optional[str]:
    """
    Locate the installed `mmsplice` package directory on disk without
    ever importing it (`find_spec` only resolves the module's location;
    it does not execute `__init__.py`). Honors
    `CONFIG.mmsplice.MODEL_DIR` first, for air-gapped/custom
    deployments that vendor the `.h5` files directly.
    """
    if CONFIG.mmsplice.MODEL_DIR:
        # An operator-supplied directory is not an installed distribution: it is held to the pinned file digests instead.
        return CONFIG.mmsplice.MODEL_DIR
    spec = importlib.util.find_spec(_MMSPLICE_PIP_NAME)
    if spec is None or not spec.submodule_search_locations:
        return None
    # PIPE-12 follow-up: the installed package must be exactly the pinned version (raises `ModelLoadError` otherwise).
    require_pinned_mmsplice_version()
    return list(spec.submodule_search_locations)[0]


def _mmsplice_model_dir_missing_files(model_dir: str) -> List[str]:
    """
    Human-ruled 2026-09-10: `GEPER_MMSPLICE_MODEL_DIR` set is a
    declaration of intent by an operator who knows their host is
    air-gapped -- once set, MMSplice must never attempt a pip install,
    complete or not. This is the completeness check that decision
    depends on: returns the required files missing from `model_dir`
    (empty list means complete), checked against the EXACT same
    `layers.py` + `MODEL_FILENAMES` entries `_load_impl` itself
    verifies further down (:289-317+) -- kept in lock-step so this can
    never claim "complete" for a directory `_load_impl` would still
    reject, and never claim "incomplete" for one it would accept.

    Follows the RNA-FM `_cached_weights_path` precedent (check local
    first, rather than failing into a local check only after a network
    attempt already failed): this runs BEFORE
    `_ensure_mmsplice_package_files_available` is ever called, so a
    complete MODEL_DIR is used immediately with no pip/network attempt,
    and an incomplete one fails immediately with an accurate reason
    instead of a misleading "could not be installed automatically"
    after a network attempt that could never have succeeded anyway
    (there is no network on the host this setting exists for).
    """
    missing = []
    if not os.path.isfile(os.path.join(model_dir, "layers.py")):
        missing.append("layers.py")
    for filename in MODEL_FILENAMES.values():
        if not os.path.isfile(os.path.join(model_dir, "models", filename)):
            missing.append(f"models/{filename}")
    return missing


def _load_module_from_path(module_name: str, file_path: str):
    """Load a single .py file as a standalone module, bypassing any parent package __init__."""
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ModelLoadError(f"Could not create an import spec for '{file_path}'.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MMSpliceModel(BaseGenomicModel):
    """
    Loads and holds the five pretrained MMSplice Keras submodels.

    Unlike the embedding-based models (HyenaDNA, RNA-FM,
    ESM-2), MMSplice's public contract goes beyond a single
    "sequence in -> result out" call: variant-level eligibility,
    exon-annotation lookup, ref/alt window construction, caching, and
    interpretation all live in `service.py` (mirroring how
    `models/alphamissense.py` also departs from the plain embedding
    contract for a domain-specific reason). This class implements the
    required `BaseGenomicModel` contract for startup validation and
    lifecycle management, and additionally exposes `score_modular()`,
    used internally by `predictor.py`.
    """

    def __init__(self):
        super().__init__()
        # TensorFlow, not PyTorch -- self.device (from BaseGenomicModel)
        # is kept as CPU for reporting purposes; actual TF device
        # placement is handled separately via `_tf_device()`.
        import torch

        self.device = torch.device("cpu")
        self._keras_models: Dict[str, Any] = {}
        self._splitter = SeqSplitter()
        self._model_version = "mmsplice-2.4.0 (official pretrained weights)"

    def cache_key(self) -> str:
        return "mmsplice"

    @classmethod
    def is_available(cls) -> bool:
        if not CONFIG.mmsplice.ENABLED:
            return False
        if not ensure_pip_package_available("tensorflow"):
            return False
        if CONFIG.mmsplice.MODEL_DIR and not _mmsplice_model_dir_missing_files(CONFIG.mmsplice.MODEL_DIR):
            # REACHABILITY FIX ONLY (human-ruled 2026-09-10) -- see
            # _load_impl's identical branch for the full comment and
            # what remains on hold (a set-but-incomplete MODEL_DIR
            # falls through below, unchanged from before this card).
            return True
        return _ensure_mmsplice_package_files_available() is PackageCheckStatus.PRESENT

    @classmethod
    def unavailability_reason(cls) -> str:
        if not CONFIG.mmsplice.ENABLED:
            return "disabled via configuration (GEPER_ENABLE_MMSPLICE=false)"
        # Was reading `is_pip_package_installed` directly and hardcoding a
        # reason it cannot support: that function answers "is it importable
        # right now", never "was an install attempted". Consult the seam.
        tensorflow = check_pip_package_availability("tensorflow")
        if tensorflow is PackageCheckStatus.NOT_CHECKED:
            return "tensorflow availability not checked (auto-install disabled under pytest)"
        if tensorflow is PackageCheckStatus.ABSENT:
            return "tensorflow could not be installed automatically"
        # A COMPLETE MODEL_DIR makes is_available() True, so this
        # method is never reached for that case; a set-but-incomplete
        # MODEL_DIR is deliberately UNCHANGED from before this card --
        # HOLD (human-ruled 2026-09-10), see _load_impl's identical
        # branch for the full context of what is and isn't decided yet.
        # Read the memo cache DIRECTLY rather than calling the seam. A
        # function named `unavailability_reason` must not be able to
        # trigger an install, and the seam's pytest guard is a property
        # of the ENVIRONMENT, not of this function -- so the first caller
        # in a new context would inherit the trap. `.get()` returning
        # None (nobody attempted) is deliberately distinguished from a
        # cached False (attempted, failed); `if not cached:` would
        # collapse exactly those two, which is the bug class this whole
        # type exists to prevent.
        attempted = _NO_DEPS_INSTALL_RESULT.get(_MMSPLICE_PIP_NAME)
        if attempted is None:
            return "mmsplice package-file availability not checked (no install has been attempted)"
        return "mmsplice package files could not be installed automatically (--no-deps)"

    def _tf_device(self) -> str:
        cfg_device = (CONFIG.mmsplice.DEVICE or "auto").strip().lower()
        if cfg_device == "cpu":
            return "/CPU:0"
        try:
            import tensorflow as tf

            gpus = tf.config.list_physical_devices("GPU")
        except Exception:  # noqa: BLE001
            gpus = []
        if cfg_device == "cuda" and not gpus:
            self.logger.warning(
                "GEPER_MMSPLICE_DEVICE=cuda requested but no GPU is visible to "
                "TensorFlow; falling back to CPU for MMSplice."
            )
        return "/GPU:0" if gpus and cfg_device in ("auto", "cuda") else "/CPU:0"

    def _load_impl(self):
        if not CONFIG.mmsplice.ENABLED:
            raise ModelLoadError("MMSplice is disabled via configuration (GEPER_ENABLE_MMSPLICE=false).")
        tensorflow_status = check_pip_package_availability("tensorflow")
        if tensorflow_status is PackageCheckStatus.NOT_CHECKED:
            raise ModelLoadError(
                "MMSplice requires 'tensorflow', whose availability was not "
                "checked in this environment (auto-install is disabled under "
                "pytest) -- it is not confirmed missing, it was never looked for."
            )
        if tensorflow_status is PackageCheckStatus.ABSENT:
            raise ModelLoadError("MMSplice requires 'tensorflow', which could not be installed automatically.")

        # REACHABILITY FIX ONLY (human-ruled 2026-09-10), following the
        # RNA-FM `_cached_weights_path` precedent (check local first,
        # rather than failing into a local check only after a network
        # attempt already failed): a COMPLETE MODEL_DIR is used
        # directly below, with `_ensure_mmsplice_package_files_available`
        # (which shells out to `pip install`) never called at all --
        # closing the defect where the function that actually reads
        # MODEL_DIR (`_resolve_mmsplice_package_dir`) was unreachable
        # on this path. See `_mmsplice_model_dir_missing_files`'s own
        # docstring.
        #
        # HOLD, DELIBERATELY NOT BUILT: whether a set-but-INCOMPLETE
        # MODEL_DIR should instead fail immediately, naming MODEL_DIR
        # and the missing file(s), is a separate clinical failure-path
        # decision (silent degradation vs. hard failure vs.
        # disclose-on-report) this card does not own -- an earlier
        # version of this fix built that behaviour and it was withdrawn
        # pending the human's own ruling. Until it lands, a
        # set-but-incomplete MODEL_DIR falls through to the SAME
        # branch as an unset one, unchanged: this is a one-branch edit
        # away from wherever that ruling lands, not a rewrite.
        model_dir_complete = bool(CONFIG.mmsplice.MODEL_DIR) and not _mmsplice_model_dir_missing_files(
            CONFIG.mmsplice.MODEL_DIR
        )
        if not model_dir_complete:
            package_files_status = _ensure_mmsplice_package_files_available()
            if package_files_status is PackageCheckStatus.NOT_CHECKED:
                raise ModelLoadError(
                    "MMSplice requires the 'mmsplice' package's bundled model files, whose "
                    "availability was not checked in this environment (auto-install is "
                    "disabled under pytest) -- they are not confirmed missing, they were "
                    "never looked for."
                )
            if package_files_status is PackageCheckStatus.ABSENT:
                raise ModelLoadError(
                    "MMSplice requires the 'mmsplice' package's bundled model files, which "
                    "could not be installed automatically (pip install mmsplice --no-deps)."
                )

        # Round 22: every raise below this point used to embed a local
        # filesystem path directly into the exception it raises. This
        # method is called (via `instance.predict(dummy_sequence)`) from
        # `pipeline/orchestrator.py`'s startup validation loop, whose
        # `except (ModelLoadError, ModelInferenceError)` branch stores
        # `str(exc)[:600]` verbatim in `self._model_stage_errors["mmsplice"]`
        # -- which `pipeline/models/status.py::_mmsplice_status` then
        # returns as-is as the "reason" for a FAILED MMSplice entry in
        # `build_ai_model_status()`'s output, which
        # `report/report_generator.py::_render_ai_model_status` renders
        # into the "### AI Models" table on EVERY report unconditionally
        # (that method's own docstring: never allowed to return empty).
        # Same leak class round 20/21 fixed for SpliceBERT, traced end to
        # end here rather than assumed. Full detail (including every
        # path) now goes to `self.logger.warning(..., exc_info=True)`
        # only; what's raised keeps enough to be actionable (env var
        # names, bare filenames) without naming this machine's own
        # directory layout.
        package_dir = _resolve_mmsplice_package_dir()
        if not package_dir or not os.path.isdir(package_dir):
            self.logger.warning(
                f"Could not resolve the installed 'mmsplice' package directory (resolved: {package_dir!r})."
            )
            raise ModelLoadError(
                "Could not resolve the installed 'mmsplice' package directory. Set "
                "GEPER_MMSPLICE_MODEL_DIR to a directory containing layers.py and a "
                "models/ subdirectory with Acceptor.h5, Donor.h5, Exon.h5, Intron3.h5, "
                "Intron5.h5."
            )

        layers_path = os.path.join(package_dir, "layers.py")
        if not os.path.isfile(layers_path):
            self.logger.warning(f"'{layers_path}' not found -- cannot load MMSplice's custom Keras layers.")
            raise ModelLoadError(
                "MMSplice's custom Keras layers file ('layers.py') was not found in the resolved package directory."
            )
        # PIPE-12: `layers.py` is EXECUTED from the installed package, and the five `.h5` files are deserialised by Keras, so every
        # one of them must match its pinned SHA-256 first, on every load. All six are checked before any is executed or loaded;
        # the runtime fallback installs the pinned wheel (version + SHA-256) and `_resolve_mmsplice_package_dir` refuses any other version, but
        # a package whose files differ from `mmsplice==2.4.0`'s is still
        # refused rather than trusted (CheckpointIntegrityError is a ModelLoadError and is re-raised by the `except` below).
        integrity.verify_file(layers_path, "mmsplice.layers.py")
        for _filename in MODEL_FILENAMES.values():
            integrity.verify_file(os.path.join(package_dir, "models", _filename), f"mmsplice.{_filename}")
        layers_module = _load_module_from_path("_geper_mmsplice_layers", layers_path)

        from tensorflow.keras.models import load_model  # local import: only needed once loaded

        custom_objects = {
            "ConvDNA": layers_module.ConvDNA,
            "GlobalAveragePooling1D_Mask0": layers_module.GlobalAveragePooling1D_Mask0,
        }

        tf_device = self._tf_device()
        try:
            import tensorflow as tf

            with tf.device(tf_device):
                for module_name, filename in MODEL_FILENAMES.items():
                    h5_path = os.path.join(package_dir, "models", filename)
                    if not os.path.isfile(h5_path):
                        self.logger.warning(
                            f"MMSplice weight file '{h5_path}' not found under the "
                            f"resolved package directory '{package_dir}'."
                        )
                        raise ModelLoadError(f"MMSplice weight file '{filename}' not found in the installed package.")
                    self._keras_models[module_name] = load_model(h5_path, compile=False, custom_objects=custom_objects)
        except ModelLoadError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.logger.warning(f"Failed to load one or more MMSplice Keras submodels: {exc}", exc_info=True)
            raise ModelLoadError(
                "Failed to load one or more MMSplice Keras submodels; see server logs for detail."
            ) from exc

        self.model = self._keras_models  # satisfies BaseGenomicModel._verify_materialized's `is None` check
        self.tokenizer = None
        self._tf_device_str = tf_device
        logger.info(
            f"Loaded all 5 MMSplice submodels ({', '.join(MODULE_NAMES)}) from "
            f"'{package_dir}' onto TensorFlow device '{tf_device}'."
        )

    def _verify_materialized(self) -> None:
        # BaseGenomicModel._verify_materialized() inspects
        # `self.model.named_parameters()` / `named_buffers()`, which
        # assumes a torch.nn.Module. self.model here is a plain dict of
        # Keras models (no torch parameters at all -- see
        # models/alphamissense.py for the same kind of override, for
        # the same reason: this check is meaningless for a non-torch
        # model and must not be silently skipped nor made to crash).
        return

    def _report_precision(self) -> str:
        return f"n/a (TensorFlow/Keras models, device={getattr(self, '_tf_device_str', 'n/a')})"

    def reported_max_length(self):
        return None  # variable-length exon/intron windows; no single fixed max.

    def _infer_impl(self, sequence: str, **kwargs) -> Dict[str, Any]:
        """
        Startup-validation contract only (see class docstring for why
        real variant-level scoring lives in `score_modular` /
        `predictor.py` / `service.py` instead). `sequence` here is a
        single overhanged-exon window string; returns its 5 modular
        scores as a sanity check that every submodel is loaded and
        runnable.
        """
        overhang = kwargs.get("overhang", (100, 100))
        scores = self.score_modular(sequence, overhang)
        return {"modular_scores": scores.as_list()}

    def score_modular(self, window_sequence: str, overhang: Tuple[int, int]) -> ModularScores:
        """
        Split one overhanged-exon window into its five module inputs,
        one-hot encode each, and run every submodel -- the same
        computation `mmsplice.MMSplice.predict_on_seq` performs,
        reimplemented on top of the models loaded above (see this
        file's and utils.py's module docstrings for why we don't call
        the official package's version of this function directly).
        """
        if not self._loaded:
            self.load()
        splits = self._splitter.split(window_sequence, overhang)

        import tensorflow as tf

        raw_scores: Dict[str, float] = {}
        with tf.device(getattr(self, "_tf_device_str", "/CPU:0")):
            for module_name in MODULE_NAMES:
                encoded = encode_batch([splits[module_name]])
                prediction = self._keras_models[module_name].predict(encoded, verbose=0)
                value = float(prediction[0][0])
                # The acceptor/donor site models are trained as binary
                # classifiers (sigmoid output); MMSplice's official
                # `predict_modular_scores_on_batch` applies `logit()`
                # to exactly these two before combining (see utils.py
                # module docstring / mmsplice.mmsplice.MMSplice's own
                # `np.concatenate([..., logit(acceptorM...), ...,
                # logit(donorM...), ...])`) so all five modules end up
                # on the same logit-scale before the linear model.
                if module_name in ("acceptor", "donor"):
                    from pipeline.models.mmsplice.utils import logit
                    import numpy as np

                    value = float(logit(np.array([value]))[0])
                raw_scores[module_name] = value

        return ModularScores.from_list([raw_scores[name] for name in MODULE_NAMES])

    def score_modular_batch(self, window_sequences: List[str], overhang: Tuple[int, int]) -> List[ModularScores]:
        """
        Batch variant of `score_modular` -- splits every window first,
        then runs each of the five submodels once per batch (one Keras
        `.predict()` call per module across all variants) rather than
        once per variant, which is where MMSplice's real per-call
        overhead lives (requirement #12: batch inference support).
        """
        if not self._loaded:
            self.load()
        if not window_sequences:
            return []

        splits_per_module: Dict[str, List[str]] = {name: [] for name in MODULE_NAMES}
        for seq in window_sequences:
            splits = self._splitter.split(seq, overhang)
            for module_name in MODULE_NAMES:
                splits_per_module[module_name].append(splits[module_name])

        import tensorflow as tf

        from pipeline.models.mmsplice.utils import logit as _logit

        per_module_values: Dict[str, List[float]] = {}
        with tf.device(getattr(self, "_tf_device_str", "/CPU:0")):
            for module_name in MODULE_NAMES:
                encoded = encode_batch(splits_per_module[module_name])
                predictions = self._keras_models[module_name].predict(
                    encoded, verbose=0, batch_size=CONFIG.mmsplice.BATCH_SIZE
                )
                values = predictions[:, 0].astype(float)
                if module_name in ("acceptor", "donor"):
                    values = _logit(values)
                per_module_values[module_name] = values.tolist()

        results = []
        for i in range(len(window_sequences)):
            results.append(ModularScores.from_list([per_module_values[name][i] for name in MODULE_NAMES]))
        return results

    def score_single_module(self, module_name: str, seq: str) -> float:
        """
        Score one already-correctly-sized raw sequence fragment (e.g. an
        18bp donor-frame or 53bp acceptor-frame slice) directly with a
        single named submodel, bypassing `SeqSplitter` entirely. Used
        by `predictor.py`'s nearby-cryptic-site scan, which needs to
        score many small candidate windows that don't correspond to
        "the" annotated splice site.
        """
        return self.score_single_module_batch(module_name, [seq])[0]

    def score_single_module_batch(self, module_name: str, seqs: List[str]) -> List[float]:
        """Batched variant of `score_single_module` for a cryptic-site scan's many candidate windows."""
        if not seqs:
            return []
        if not self._loaded:
            self.load()
        if module_name not in self._keras_models:
            raise ModelInferenceError(f"Unknown MMSplice module '{module_name}'.")

        import tensorflow as tf

        from pipeline.models.mmsplice.utils import logit as _logit

        with tf.device(getattr(self, "_tf_device_str", "/CPU:0")):
            encoded = encode_batch(seqs)
            values = (
                self._keras_models[module_name]
                .predict(encoded, verbose=0, batch_size=CONFIG.mmsplice.BATCH_SIZE)[:, 0]
                .astype(float)
            )
        if module_name in ("acceptor", "donor"):
            values = _logit(values)
        return values.tolist()

    @property
    def model_version(self) -> str:
        return self._model_version
