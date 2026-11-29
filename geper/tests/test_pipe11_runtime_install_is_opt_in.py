"""
PIPE-11: the engine must not run `pip install` / `apt-get` at runtime unless that was asked for.

Before: in a production process a missing optional package triggered an unbounded, unhashed `pip install` against PyPI and,
on an externally-managed interpreter, a retry with `--break-system-packages`. Now: `GEPER_AUTO_INSTALL` (unset = on in Colab
only) gates every runtime install, every install is time-bounded, and `--break-system-packages` is never used. The pytest
guard (`_auto_install_disabled_for_tests`) still comes first; the tests that exercise the policy force the "real" path past it
the way `test_auto_install.py` does.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from unittest import mock

import pytest

from pipeline.models.mmsplice import loader
from utils import auto_install
from utils.auto_install import PackageCheckStatus

_GEPER_DIR = str(Path(__file__).resolve().parent.parent)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    auto_install._INSTALL_RESULTS.clear()
    auto_install._SYSTEM_BINARY_INSTALL_RESULTS.clear()
    loader._NO_DEPS_INSTALL_RESULT.clear()
    monkeypatch.delenv(auto_install.AUTO_INSTALL_ENV, raising=False)
    monkeypatch.delenv(auto_install.INSTALL_TIMEOUT_ENV, raising=False)
    yield
    auto_install._INSTALL_RESULTS.clear()
    auto_install._SYSTEM_BINARY_INSTALL_RESULTS.clear()
    loader._NO_DEPS_INSTALL_RESULT.clear()


def _production(monkeypatch):
    """The process as it is outside pytest and outside Colab."""
    monkeypatch.setattr(auto_install, "_pytest_loaded", lambda: False)
    monkeypatch.setattr(auto_install, "_in_colab", lambda: False)
    monkeypatch.setattr(auto_install, "_auto_install_disabled_for_tests", lambda: False)
    monkeypatch.setattr(loader, "_auto_install_disabled_for_tests", lambda: False)


# ---- the switch --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value, expected",
    [
        ("1", True),
        ("true", True),
        ("YES", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("off", False),
        ("", False),
    ],
)
def test_the_explicit_switch_decides_when_it_is_set(monkeypatch, value, expected):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, value)
    assert auto_install.auto_install_enabled() is expected


def test_unset_means_off_outside_colab_and_on_inside_it(monkeypatch):
    _production(monkeypatch)
    assert auto_install.auto_install_enabled() is False
    monkeypatch.setattr(auto_install, "_in_colab", lambda: True)
    assert auto_install.auto_install_enabled() is True
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "0")
    assert auto_install.auto_install_enabled() is False  # an explicit "0" beats Colab


# ---- pip path ----------------------------------------------------------------------------------------------------------


def test_with_the_switch_off_no_subprocess_is_spawned_and_the_package_is_absent(monkeypatch):
    _production(monkeypatch)
    with (
        mock.patch.object(auto_install, "is_pip_package_installed", return_value=False),
        mock.patch.object(auto_install.subprocess, "run") as run,
    ):
        status = auto_install.check_pip_package_availability("not-a-real-package-xyz")
        assert auto_install.ensure_pip_package_available("not-a-real-package-xyz") is False
    run.assert_not_called()
    assert status is PackageCheckStatus.ABSENT
    assert auto_install._INSTALL_RESULTS == {}, "a refusal is not an install attempt and must not be memoised as one"


def test_enabling_the_switch_installs_and_the_install_is_time_bounded(monkeypatch):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    monkeypatch.setenv(auto_install.INSTALL_TIMEOUT_ENV, "77")
    with (
        mock.patch.object(auto_install, "is_pip_package_installed", side_effect=[False, True]),
        mock.patch.object(auto_install.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="")) as run,
    ):
        assert auto_install.check_pip_package_availability("x-pkg", import_name="x_pkg") is PackageCheckStatus.PRESENT
    run.assert_called_once()
    assert run.call_args.kwargs["timeout"] == 77
    assert "--constraint" in run.call_args.args[0]


def test_an_install_that_hangs_is_abandoned_and_reported_absent(monkeypatch):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    with (
        mock.patch.object(auto_install, "is_pip_package_installed", return_value=False),
        mock.patch.object(auto_install.subprocess, "run", side_effect=subprocess.TimeoutExpired("pip", 1)) as run,
    ):
        assert auto_install.check_pip_package_availability("slow-pkg") is PackageCheckStatus.ABSENT
        assert (
            auto_install.check_pip_package_availability("slow-pkg") is PackageCheckStatus.ABSENT
        )  # memoised: no second wait
    run.assert_called_once()


def test_an_externally_managed_refusal_is_never_overridden_with_break_system_packages(monkeypatch):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    refused = mock.Mock(returncode=1, stderr="error: externally-managed-environment")
    with (
        mock.patch.object(auto_install, "is_pip_package_installed", return_value=False),
        mock.patch.object(auto_install.subprocess, "run", return_value=refused) as run,
    ):
        assert auto_install.check_pip_package_availability("managed-pkg") is PackageCheckStatus.ABSENT
    run.assert_called_once()
    assert "--break-system-packages" not in run.call_args.args[0]


def test_the_pytest_guard_still_comes_first(monkeypatch):
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    with (
        mock.patch.object(auto_install, "is_pip_package_installed", return_value=False),
        mock.patch.object(auto_install.subprocess, "run") as run,
    ):
        assert auto_install.check_pip_package_availability("anything") is PackageCheckStatus.NOT_CHECKED
    run.assert_not_called()


# ---- apt-get path ------------------------------------------------------------------------------------------------------


def test_the_apt_path_follows_the_same_switch_and_is_time_bounded(monkeypatch):
    _production(monkeypatch)
    with (
        mock.patch.object(auto_install, "is_system_binary_available", return_value=False),
        mock.patch.object(auto_install.subprocess, "run") as run,
    ):
        assert auto_install.ensure_system_binary_available("tabix") is False
        run.assert_not_called()
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    auto_install._SYSTEM_BINARY_INSTALL_RESULTS.clear()
    with (
        mock.patch.object(auto_install, "is_system_binary_available", side_effect=[False, True]),
        mock.patch.object(auto_install.shutil, "which", return_value="/usr/bin/apt-get"),
        mock.patch.object(auto_install.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="")) as run,
    ):
        assert auto_install.ensure_system_binary_available("tabix") is True
    assert run.call_count == 2 and all(call.kwargs.get("timeout") for call in run.call_args_list)


# ---- MMSplice's own install path (PIPE-12 pinning is kept) ----------------------------------------------------------------


def test_the_mmsplice_fallback_is_refused_when_the_switch_is_off(monkeypatch):
    _production(monkeypatch)
    with (
        mock.patch.object(loader, "is_pip_package_installed", return_value=False),
        mock.patch("subprocess.run") as run,
    ):
        assert loader._ensure_mmsplice_package_files_available() is PackageCheckStatus.ABSENT
    run.assert_not_called()
    assert loader._NO_DEPS_INSTALL_RESULT == {}


def test_the_mmsplice_fallback_when_enabled_keeps_the_hash_pin_and_a_timeout(monkeypatch):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    with (
        mock.patch.object(loader, "is_pip_package_installed", side_effect=[False, True]),
        mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stderr="")) as run,
    ):
        assert loader._ensure_mmsplice_package_files_available() is PackageCheckStatus.PRESENT
    argv = run.call_args.args[0]
    assert "--require-hashes" in argv and "--no-deps" in argv and "--break-system-packages" not in argv
    assert run.call_args.kwargs["timeout"] > 0


def test_a_hung_mmsplice_install_is_abandoned_not_waited_for(monkeypatch):
    _production(monkeypatch)
    monkeypatch.setenv(auto_install.AUTO_INSTALL_ENV, "1")
    with (
        mock.patch.object(loader, "is_pip_package_installed", return_value=False),
        mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("pip", 1)),
    ):
        assert loader._ensure_mmsplice_package_files_available() is PackageCheckStatus.ABSENT


# ---- the real thing: a non-pytest process, no switch -----------------------------------------------------------------------


def test_a_real_non_pytest_process_without_the_switch_spawns_no_pip():
    """A fresh interpreter (so `pytest` is not in sys.modules, the real production situation) with subprocess.run replaced by
    a recorder: asking for a missing package records no call and returns ABSENT."""
    script = textwrap.dedent(
        f"""
        import os, subprocess, sys
        sys.path.insert(0, {_GEPER_DIR!r})
        os.environ.pop("GEPER_AUTO_INSTALL", None)
        for var in ("COLAB_RELEASE_TAG", "COLAB_GPU"):
            os.environ.pop(var, None)
        assert "pytest" not in sys.modules
        calls = []
        subprocess.run = lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(AssertionError("spawned"))
        from utils import auto_install
        status = auto_install.check_pip_package_availability("definitely-not-installed-package-xyz")
        print(status.value, len(calls))
        """
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        env={**{k: v for k, v in os.environ.items() if k != "GEPER_AUTO_INSTALL"}, "PYTHONPATH": _GEPER_DIR},
    )
    assert proc.returncode == 0, proc.stderr[-1500:]
    assert proc.stdout.strip().splitlines()[-1] == "absent 0"
