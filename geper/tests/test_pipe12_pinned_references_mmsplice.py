"""PIPE-12 follow-up: MMSplice is installed at an exact version AND wheel SHA-256 on both paths, and any other installed version is refused.

Before: `Dockerfile` ran `pip install "mmsplice==2.4.0" --no-deps` (version only) and the runtime fallback in
`pipeline/models/mmsplice/loader.py` ran `pip install --no-deps mmsplice` (no version at all). Now both use the one-line
requirements text `mmsplice==2.4.0 --hash=sha256:d70a3a28...b60a` with `--no-deps --require-hashes --only-binary=:all:` (pip insists
that every requirement is hashed under `--require-hashes`, hence the requirements file and `--no-deps`). The hash is the wheel's
SHA-256 from https://pypi.org/pypi/mmsplice/2.4.0/json, re-derived by hashing the downloaded wheel on 2026-11-28; the sdist
(e467f5a9...c0ed) is recorded but is not installable under this command. The loader also refuses an installed `mmsplice` whose version is
not exactly 2.4.0. The existing per-file digests (layers.py and the five `.h5` files) are unchanged and re-checked at the end.

Nothing here touches the network: pip's own hash enforcement is exercised offline against a synthetic wheel in a temp directory.
"""

import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from config import CONFIG
from pipeline.models import checkpoint_integrity as integrity
from pipeline.models.mmsplice import loader
from utils.auto_install import PackageCheckStatus
from utils.exceptions import ModelLoadError

VERSION = "2.4.0"  # independent statement of the pin
WHEEL_SHA256 = "d70a3a281b9433b89e6a8612cc2ca2611f54c35b90f46e16772b2868ec94b60a"
SDIST_SHA256 = "e467f5a96485afe1fbd01ab91dc22261df9c256fb67c4bc0d8fb38017b99c0ed"
REQUIREMENT_LINE = f"mmsplice=={VERSION} --hash=sha256:{WHEEL_SHA256}"
GEPER_ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = GEPER_ROOT.parent / "Dockerfile"
MMSPLICE_IDS = [
    f"mmsplice.{n}" for n in ("Acceptor.h5", "Donor.h5", "Exon.h5", "Intron3.h5", "Intron5.h5", "layers.py")
]


def _dockerfile_instructions():
    """Logical Dockerfile instructions (backslash continuations joined, comment-only lines dropped)."""
    logical, current = [], ""
    for raw in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not current and (not stripped or stripped.startswith("#")):
            continue
        if current and stripped.startswith("#"):  # a comment line inside a continued instruction
            continue
        if stripped.endswith("\\"):
            current += stripped[:-1] + " "
        else:
            logical.append(current + stripped)
            current = ""
    if current:
        logical.append(current)
    return logical


def _mmsplice_instructions():
    return [i for i in _dockerfile_instructions() if "mmsplice" in i.lower()]


# ------------------------------------------------------------------------------------------------- constants agree everywhere


def test_loader_constants_equal_the_independent_statement_and_the_manifest():
    assert loader.PINNED_MMSPLICE_VERSION == VERSION
    assert loader.PINNED_MMSPLICE_WHEEL_SHA256 == WHEEL_SHA256
    assert loader.PINNED_MMSPLICE_REQUIREMENT_LINE == REQUIREMENT_LINE
    manifest = integrity.load_default_manifest()["artifacts"]
    for artifact_id in MMSPLICE_IDS:
        reference = manifest[artifact_id]["provenance"]["pinned_reference"]
        assert reference["version"] == VERSION
        assert reference["identifier"] == WHEEL_SHA256
        assert reference["sdist_sha256"] == SDIST_SHA256
        assert reference["requirement_line"] == loader.PINNED_MMSPLICE_REQUIREMENT_LINE
        assert reference["evidence_class"] == "independently_cross_checked"
        # the PyPI-published wheel digest recorded as the crosscheck by PIPE-12 is the same value
        assert manifest[artifact_id]["provenance"]["upstream_crosscheck"]["value"] == WHEEL_SHA256


def test_the_existing_per_file_digests_are_still_pinned_and_unchanged():
    manifest = integrity.load_default_manifest()["artifacts"]
    expected = {
        "mmsplice.layers.py": "11baa6b203541461d8e36f75537178f06f12eec812d1234b79699d732583da71",
        "mmsplice.Acceptor.h5": "e696c29ead85b167a9102dc24020d8c072a232236be6e75bbae4515efb46aa44",
    }
    for artifact_id, digest in expected.items():
        assert manifest[artifact_id]["sha256"] == digest
    for artifact_id in MMSPLICE_IDS:
        integrity.require_pinned(artifact_id)


def test_the_dockerfile_installs_the_exact_version_and_wheel_hash_with_require_hashes_and_agrees_with_loader_and_manifest():
    instructions = _mmsplice_instructions()
    assert len(instructions) == 1, (
        f"expected exactly one Dockerfile instruction that installs mmsplice, found {instructions}"
    )
    instruction = instructions[0]
    assert instruction.startswith("RUN ")
    match = re.search(r"mmsplice==(?P<version>[0-9][0-9A-Za-z.]*) --hash=sha256:(?P<hash>[0-9a-f]{64})", instruction)
    assert match, "the Dockerfile must carry mmsplice==<exact version> --hash=sha256:<64 hex>"
    assert match["version"] == VERSION == loader.PINNED_MMSPLICE_VERSION
    assert match["hash"] == WHEEL_SHA256 == loader.PINNED_MMSPLICE_WHEEL_SHA256
    assert match[0] == REQUIREMENT_LINE
    for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:", "pip install", " -r "):
        assert flag in instruction, flag
    # the manifest agrees with what the image installs
    manifest = integrity.load_default_manifest()["artifacts"]
    assert {manifest[i]["provenance"]["pinned_reference"]["identifier"] for i in MMSPLICE_IDS} == {match["hash"]}
    assert {manifest[i]["provenance"]["pinned_reference"]["version"] for i in MMSPLICE_IDS} == {match["version"]}


def test_no_unhashed_mmsplice_install_remains_anywhere_in_the_dockerfile():
    for instruction in _dockerfile_instructions():
        if "pip install" in instruction and "mmsplice" in instruction.lower():
            assert "--require-hashes" in instruction and "--hash=sha256:" in instruction, instruction
    assert not any(
        re.search(r'pip install[^|]*"?mmsplice(==[0-9.]+)?"?\s+--no-deps\s*$', i) for i in _dockerfile_instructions()
    )


# --------------------------------------------------------------------------------------------------- the runtime fallback command


def _run_the_fallback(monkeypatch, returncode=0):
    """Runs `_ensure_mmsplice_package_files_available` down its real install branch with `subprocess.run` replaced; returns
    (argv list, requirements file text as it was during the call, returned status)."""
    loader._NO_DEPS_INSTALL_RESULT.clear()
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = list(argv)
        requirements = argv[argv.index("-r") + 1]
        captured["requirements"] = Path(requirements).read_text(encoding="utf-8")
        captured["requirements_path"] = requirements
        return mock.Mock(returncode=returncode, stderr="")

    with (
        mock.patch.object(loader, "_auto_install_disabled_for_tests", return_value=False),
        mock.patch.object(loader, "is_pip_package_installed", side_effect=[False, True]),
        mock.patch("subprocess.run", side_effect=fake_run),
    ):
        status = loader._ensure_mmsplice_package_files_available()
    loader._NO_DEPS_INSTALL_RESULT.clear()
    return captured, status


def test_the_runtime_fallback_installs_the_exact_pinned_requirement_with_require_hashes(monkeypatch):
    captured, status = _run_the_fallback(monkeypatch)
    argv = captured["argv"]
    assert status is PackageCheckStatus.PRESENT
    assert argv[:4] == [sys.executable, "-m", "pip", "install"]
    for flag in ("--no-deps", "--require-hashes", "--only-binary=:all:"):
        assert flag in argv
    assert captured["requirements"].strip() == REQUIREMENT_LINE
    assert "mmsplice" not in argv, "no bare, unversioned, unhashed package name may be passed to pip"
    assert not Path(captured["requirements_path"]).exists(), "the temporary requirements file is removed"


def test_the_runtime_fallback_requirement_text_equals_the_dockerfile_line():
    (instruction,) = _mmsplice_instructions()
    assert REQUIREMENT_LINE in instruction
    assert loader.PINNED_MMSPLICE_REQUIREMENT_LINE in instruction


def test_a_failed_pinned_install_is_reported_absent_not_silently_retried_unpinned(monkeypatch):
    captured, status = _run_the_fallback(monkeypatch, returncode=1)
    assert status is PackageCheckStatus.ABSENT
    assert captured["requirements"].strip() == REQUIREMENT_LINE


def test_an_externally_managed_interpreter_is_not_overridden_and_the_one_install_keeps_the_hash_requirement(monkeypatch):
    """PIPE-11 changed this test's expectation. It used to require a SECOND `pip install --break-system-packages` after an
    externally-managed refusal (and only checked that the retry kept the hash requirement); that retry was the defect named
    by PIPE-11 (overriding the interpreter's own protection from a running pipeline). What PIPE-12 added is kept: the one
    and only install command still carries --require-hashes and --no-deps."""
    loader._NO_DEPS_INSTALL_RESULT.clear()
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((list(argv), kwargs))
        return mock.Mock(returncode=1, stderr="error: externally-managed-environment")

    with (
        mock.patch.object(loader, "_auto_install_disabled_for_tests", return_value=False),
        mock.patch.object(loader, "is_pip_package_installed", return_value=False),
        mock.patch("subprocess.run", side_effect=fake_run),
    ):
        status = loader._ensure_mmsplice_package_files_available()
    loader._NO_DEPS_INSTALL_RESULT.clear()
    assert status is PackageCheckStatus.ABSENT
    assert len(calls) == 1 and all("--break-system-packages" not in argv for argv, _ in calls)
    argv, kwargs = calls[0]
    assert "--require-hashes" in argv and "--no-deps" in argv
    assert kwargs.get("timeout"), "the install is time-bounded (PIPE-11)"


# ------------------------------------------------- pip itself enforces the hash (offline, synthetic wheel, throwaway target dir)


def _synthetic_wheel(directory: Path) -> Path:
    wheel = directory / "mmsplice-2.4.0-py2.py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("mmsplice/__init__.py", "")
        zf.writestr("mmsplice-2.4.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: mmsplice\nVersion: 2.4.0\n")
        zf.writestr(
            "mmsplice-2.4.0.dist-info/WHEEL",
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py2.py3-none-any\n",
        )
        zf.writestr("mmsplice-2.4.0.dist-info/RECORD", "")
    return wheel


def _pip_install(tmp_path, wheel, digest):
    requirements = tmp_path / "req.txt"
    requirements.write_text(f"mmsplice=={VERSION} --hash=sha256:{digest}\n", encoding="utf-8")
    target = tmp_path / "target"
    args = loader.pinned_mmsplice_pip_args(str(requirements))
    env = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INDEX": "1"}
    return subprocess.run(
        [sys.executable, "-m", "pip", *args, "--no-index", "--find-links", str(wheel.parent), "--target", str(target)],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    ), target


@pytest.mark.skipif(importlib.util.find_spec("pip") is None, reason="pip is not importable in this interpreter")
def test_pip_with_the_loader_arguments_refuses_a_wheel_whose_hash_differs_and_installs_one_that_matches(tmp_path):
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    wheel = _synthetic_wheel(wheel_dir)
    real_hash = hashlib.sha256(wheel.read_bytes()).hexdigest()

    refused, refused_target = _pip_install(
        tmp_path, wheel, WHEEL_SHA256
    )  # the pinned PyPI hash does not match this stand-in
    assert refused.returncode != 0
    assert "do not match the hashes" in (refused.stderr + refused.stdout).lower() or "hash" in refused.stderr.lower()
    assert not (refused_target / "mmsplice").exists(), "nothing is installed when the hash differs"

    accepted, accepted_target = _pip_install(tmp_path, wheel, real_hash)
    assert accepted.returncode == 0, accepted.stderr
    assert (accepted_target / "mmsplice" / "__init__.py").is_file()


# ------------------------------------------------------------------------------------------------------- version refusal


@pytest.mark.parametrize("version", ["2.3.0", "2.4.1", "2.4.0.post1", "2.4", "3.0.0", "", None])
def test_an_installed_mmsplice_of_another_version_is_refused(version):
    # ONB-67: `None` makes `require_pinned_mmsplice_version` read the REAL installed metadata, so the `[None]` case ("no readable
    # version") only held on a machine without mmsplice; where the pinned 2.4.0 wheel is installed (the shipped image, the
    # model-stack lock) it returned 2.4.0 and did not raise. "Not installed" is stated here, not inherited from the machine.
    with (
        mock.patch.object(loader, "installed_mmsplice_version", return_value=None),
        pytest.raises(integrity.CheckpointReferenceNotApprovedError) as excinfo,
    ):
        loader.require_pinned_mmsplice_version(version)
    assert VERSION in str(excinfo.value)
    assert isinstance(excinfo.value, ModelLoadError)


def test_the_pinned_version_is_accepted():
    assert loader.require_pinned_mmsplice_version(VERSION) == VERSION


def _spec_with_dir(path):
    return mock.Mock(submodule_search_locations=[str(path)])


@pytest.fixture
def no_model_dir():
    original = CONFIG.mmsplice.MODEL_DIR
    object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", "")
    yield
    object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", original)


def test_resolving_the_installed_package_refuses_another_version_and_accepts_the_pinned_one(tmp_path, no_model_dir):
    with mock.patch("importlib.util.find_spec", return_value=_spec_with_dir(tmp_path)):
        with mock.patch.object(loader, "installed_mmsplice_version", return_value="2.3.0"):
            with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
                loader._resolve_mmsplice_package_dir()
        with mock.patch.object(loader, "installed_mmsplice_version", return_value=None):
            with pytest.raises(integrity.CheckpointReferenceNotApprovedError):
                loader._resolve_mmsplice_package_dir()
        with mock.patch.object(loader, "installed_mmsplice_version", return_value=VERSION):
            assert loader._resolve_mmsplice_package_dir() == str(tmp_path)


def test_load_impl_refuses_another_installed_version_before_executing_layers_or_loading_any_model(
    tmp_path, no_model_dir
):
    """End to end through `MMSpliceModel._load_impl`: a wrong version stops the load before layers.py is exec'd or any .h5 is read."""
    (tmp_path / "layers.py").write_text("raise SystemExit('layers.py must not be executed for a refused version')\n")
    (tmp_path / "models").mkdir()
    instance = loader.MMSpliceModel.__new__(loader.MMSpliceModel)
    instance.logger = mock.Mock()
    instance._keras_models = {}
    with (
        mock.patch.object(loader, "check_pip_package_availability", return_value=PackageCheckStatus.PRESENT),
        mock.patch.object(loader, "_ensure_mmsplice_package_files_available", return_value=PackageCheckStatus.PRESENT),
        mock.patch("importlib.util.find_spec", return_value=_spec_with_dir(tmp_path)),
        mock.patch.object(loader, "installed_mmsplice_version", return_value="2.3.0"),
        mock.patch.object(loader, "_load_module_from_path") as exec_layers,
        mock.patch.object(loader.integrity, "verify_file") as verify,
    ):
        with pytest.raises(ModelLoadError):
            instance._load_impl()
    exec_layers.assert_not_called()
    verify.assert_not_called()


def test_a_complete_operator_model_dir_is_not_subject_to_the_installed_version_check_but_to_the_digests(tmp_path):
    """GEPER_MMSPLICE_MODEL_DIR is not an installed distribution: `_resolve_mmsplice_package_dir` returns it untouched (the digests guard it)."""
    original = CONFIG.mmsplice.MODEL_DIR
    object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", str(tmp_path))
    try:
        with mock.patch.object(
            loader, "installed_mmsplice_version", side_effect=AssertionError("must not be consulted")
        ):
            assert loader._resolve_mmsplice_package_dir() == str(tmp_path)
    finally:
        object.__setattr__(CONFIG.mmsplice, "MODEL_DIR", original)


def test_a_layers_file_that_differs_from_the_pinned_digest_is_still_refused(tmp_path):
    layers = tmp_path / "layers.py"
    layers.write_bytes(b"print('not the pinned layers.py')\n")
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        integrity.verify_file(layers, "mmsplice.layers.py")
