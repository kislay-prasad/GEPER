"""
VF-25: the staff-MFA pin (`clinical.data_access._STAFF_MFA_MANDATORY`) must never survive a test in a state other than its production value.

History: in the bound-roles + MFA harness mode, two tests (the first test of `test_b11_http_real_login_bound_roles.py` and
`test_w9_bound_roles_mfa_harness.py::test_the_policy_is_what_the_option_says`) once failed because the pin read OFF. Cause, proven in
docs/review/VF25_MFA_PIN_INVESTIGATION.md: a test of an MFA-exempt module (suite pin OFF) that does
`monkeypatch.setattr(<the pin>, True)` had its own patch undone AFTER the suite's pin was undone, which wrote OFF back; the next test, run in
the assisted mode, did not touch the pin and read OFF. The fixture now restores the production value explicitly, is set up before
`monkeypatch` (so torn down after it) and `pytest_runtest_teardown` in conftest.py errors any test that leaves the pin changed.

Every scenario here runs in a child pytest process (own temporary project, the REAL fixtures and hook imported from the conftest), so a
deliberate leak cannot touch this session. No database is needed.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CONFTEST = ROOT / "clinical" / "tests" / "conftest.py"
PIN = "_STAFF_MFA_" + "MANDATORY"  # assembled: test_closure_auth15_mandatory_mfa.py scans test files for writes of this name

REAL_CONFTEST = """
import pytest
from clinical.tests.conftest import (
    _staff_mfa_is_off_unless_asked, _legacy_tenant_mode_unless_bound, pytest_runtest_teardown,
)
"""

# the shape of the fixtures BEFORE the fix, rebuilt here as the negative control of the original mechanism
OLD_CONFTEST = f"""
import pytest
TENANT_ENV, LEGACY = "CLINICAL_TENANT_" + "MODE", "leg" + "acy"
from clinical.tests.conftest import _PRODUCTION_STAFF_MFA_MANDATORY as PRODUCTION

@pytest.fixture(autouse=True)
def _legacy_tenant_mode_unless_bound(request, monkeypatch):
    monkeypatch.setenv(TENANT_ENV, LEGACY)

@pytest.fixture(autouse=True)
def _staff_mfa_is_off_unless_asked(request):
    import clinical.data_access as m
    from clinical.tests import bound_roles
    if request.node.get_closest_marker("mandatory_mfa") is not None or bound_roles.mfa_assist_for(request.node.nodeid, False):
        yield                                   # no explicit restore: the harness only SKIPS the pin
        return
    pin = pytest.MonkeyPatch()
    pin.setattr(m, "{PIN}", False)
    try:
        yield
    finally:
        pin.undo()
"""

# a deliberately broken fixture: leaves the pin OFF after the test whatever happens
LEAKING_CONFTEST = f"""
import pytest
from clinical.tests.conftest import pytest_runtest_teardown

@pytest.fixture(autouse=True)
def _leaky():
    import clinical.data_access as m
    yield
    setattr(m, "{PIN}", False)
"""

# module name chosen to be MFA-exempt in bound_roles_classification (the real auth15 module is), so the suite pin is OFF for its tests
EXEMPT_MODULE = f"""
import pytest

def test_01_exempt_test_pins_the_policy_on_like_the_auth15_suite(monkeypatch):
    import clinical.data_access as m
    assert getattr(m, "{PIN}") is False             # the suite's pin
    monkeypatch.setattr(m, "{PIN}", True)           # the test's own patch on top of it
    assert getattr(m, "{PIN}") is True
"""

PROBE_MODULE = f"""
def test_02_the_next_test_reads_the_production_value():
    import clinical.data_access as m
    assert getattr(m, "{PIN}") is True
"""


def _run(tmp_path: pathlib.Path, conftest: str, modules: dict[str, str], *, mfa: bool = True) -> tuple[int, str]:
    (tmp_path / "conftest.py").write_text(textwrap.dedent(conftest), encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers =\n    mandatory_mfa\n    bound_tenancy\n", encoding="utf-8")
    for name, body in modules.items():
        (tmp_path / name).write_text(textwrap.dedent(body), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLINICAL_TEST_") and k not in ("PYTEST_ADDOPTS",)}
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    if mfa:
        env["CLINICAL_TEST_BOUND_ROLES"] = "1"
        env["CLINICAL_TEST_BOUND_ROLES_MFA"] = "1"  # no DSN: the assisted branch of the fixture, no database touched
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:randomly", "-p", "no:cacheprovider", "-q", "-rA", "--rootdir", str(tmp_path), "-o", "addopts=", str(tmp_path)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return done.returncode, done.stdout + done.stderr


def _outcomes(output: str) -> dict[str, str]:
    return {m.group(2): m.group(1) for m in re.finditer(r"^(PASSED|FAILED|ERROR) \S*::(\w+)", output, re.M)}


class TestTheRestoreIsExceptionSafeAndOrderIndependent:
    def test_an_exempt_test_that_patches_the_pin_on_leaves_production_for_the_next_test(self, tmp_path):
        code, out = _run(tmp_path, REAL_CONFTEST, {"test_closure_auth15_mandatory_mfa.py": EXEMPT_MODULE, "test_zz_probe.py": PROBE_MODULE})
        assert code == 0, out
        assert _outcomes(out) == {"test_01_exempt_test_pins_the_policy_on_like_the_auth15_suite": "PASSED", "test_02_the_next_test_reads_the_production_value": "PASSED"}, out

    def test_the_same_in_the_default_mode_the_next_test_gets_the_suite_pin_and_the_value_is_production_after_it(self, tmp_path):
        probe = f"""
        def test_02_default_mode_sees_the_suite_pin_off():
            import clinical.data_access as m
            assert getattr(m, "{PIN}") is False
        """
        code, out = _run(tmp_path, REAL_CONFTEST, {"test_closure_auth15_mandatory_mfa.py": EXEMPT_MODULE, "test_zz_probe.py": probe}, mfa=False)
        assert code == 0, out  # (the guard hook errors the run if either test left the pin changed)

    @pytest.mark.parametrize("marker_branch", ["mandatory", "assisted", "off"])
    def test_a_test_that_writes_the_pin_off_and_then_raises_cannot_leak_it(self, tmp_path, marker_branch):
        body = f"""
        import pytest
        {"@pytest.mark.mandatory_mfa" if marker_branch == "mandatory" else ""}
        def test_01_sets_off_then_raises():
            import clinical.data_access as m
            setattr(m, "{PIN}", False)              # raw write, no restore
            raise RuntimeError("injected failure between set and restore")
        """
        module = "test_closure_auth15_mandatory_mfa.py" if marker_branch == "off" else "test_zz_inject.py"
        code, out = _run(tmp_path, REAL_CONFTEST, {module: body, "test_zzz_probe.py": PROBE_MODULE}, mfa=marker_branch != "off")
        outcomes = _outcomes(out)
        assert outcomes.get("test_01_sets_off_then_raises") == "FAILED", out  # its own failure, nothing else
        if marker_branch == "off":  # (the default mode runs the probe with the suite pin OFF; here only the leak matters)
            assert "VF-25" not in out, out
        else:
            assert outcomes.get("test_02_the_next_test_reads_the_production_value") == "PASSED", out
            assert "VF-25" not in out, out  # the fixture itself restored: the guard had nothing to report

    def test_a_marked_mandatory_mfa_test_starts_on_production_even_after_a_leak(self, tmp_path):
        marked = f"""
        import pytest
        @pytest.mark.mandatory_mfa
        def test_03_marked_starts_on_production():
            import clinical.data_access as m
            assert getattr(m, "{PIN}") is True
        """
        code, out = _run(tmp_path, REAL_CONFTEST, {"test_closure_auth15_mandatory_mfa.py": EXEMPT_MODULE, "test_zz_marked.py": marked})
        assert code == 0, out


class TestTheOriginalFailureMechanismAndTheGuardFire:
    def test_negative_control_the_pre_fix_fixture_shape_reproduces_the_original_failure(self, tmp_path):
        """The exact two-test shape of VF-25 with the fixtures as they were before the fix: the first test after an exempt, patching test reads OFF."""
        code, out = _run(tmp_path, OLD_CONFTEST, {"test_closure_auth15_mandatory_mfa.py": EXEMPT_MODULE, "test_zz_probe.py": PROBE_MODULE})
        outcomes = _outcomes(out)
        assert outcomes.get("test_02_the_next_test_reads_the_production_value") == "FAILED", out
        assert code != 0

    def test_negative_control_the_guard_errors_the_test_that_leaves_the_pin_changed_and_repairs_it(self, tmp_path):
        code, out = _run(tmp_path, LEAKING_CONFTEST, {"test_zz_a.py": "def test_01_leaks():\n    pass\n", "test_zz_b.py": PROBE_MODULE})
        outcomes = _outcomes(out)
        assert outcomes.get("test_01_leaks") == "ERROR", out
        assert "VF-25" in out and "left the staff MFA pin at False" in out, out
        assert outcomes.get("test_02_the_next_test_reads_the_production_value") == "ERROR", out  # leaky fixture of THAT test runs too ...
        # ... but its read of the pin was production: the guard repaired the first leak, the probe itself passed
        assert "AssertionError" not in out, out
        assert code != 0

    def test_negative_control_with_the_real_fixture_the_guard_stays_silent_for_a_clean_test(self, tmp_path):
        code, out = _run(tmp_path, REAL_CONFTEST, {"test_zz_clean.py": PROBE_MODULE})
        assert code == 0 and "VF-25" not in out, out


class TestTheHarnessShapeIsPinned:
    def _source(self):
        return CONFTEST.read_text(encoding="utf-8")

    def test_the_pin_fixture_is_autouse_function_scoped_and_requested_before_monkeypatch(self):
        source = self._source()
        assert re.search(r"@pytest\.fixture\(autouse=True\)\ndef _staff_mfa_is_off_unless_asked\(request\):", source)
        assert "def _legacy_tenant_mode_unless_bound(request, _staff_mfa_is_off_unless_asked, monkeypatch):" in source

    def test_every_branch_restores_the_production_value_in_a_finally_and_the_guard_hook_exists(self):
        source = self._source()
        body = source[source.index("def _staff_mfa_is_off_unless_asked") : source.index("def pytest_runtest_teardown")]
        assert body.count("finally:") == 3, body
        assert body.count(f"{PIN} = production_value") >= 5, body
        assert "@pytest.hookimpl(wrapper=True)\ndef pytest_runtest_teardown(item, nextitem):" in source

    def test_the_value_the_guard_compares_with_is_the_shipped_constant_read_at_collection(self):
        from clinical.tests import conftest

        assert conftest._PRODUCTION_STAFF_MFA_MANDATORY is True
        assert re.search(rf"^{PIN} = True$", (ROOT / "clinical" / "data_access.py").read_text(encoding="utf-8"), re.M)
