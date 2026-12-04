"""
pytest configuration for bridge/tests.

TST-N14: the per-test ceiling of shared/pytest_per_test_timeout.py (default 300 s; GEPER_TEST_TIMEOUT_SECONDS). bridge/tests
spawns real child processes, so a hang here would otherwise hold the CI job to its ceiling.
"""

import sys
from pathlib import Path

_repo_root = Path(__file__).resolve().parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from shared.pytest_per_test_timeout import pytest_configure, pytest_runtest_protocol  # noqa: E402, F401


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _stand_in_tests_are_not_flipped_by_the_outer_shell(monkeypatch):
    """E2E_REAL_ALIGNER / E2E_REAL_CALLER select REAL Kim stages inside the e2e shim. A test that declares stand-ins must not
    silently change meaning because the developer exported those variables; the real-component tests set them themselves
    (bridge/tests/test_e2e_real_components.py), after this fixture has run."""
    monkeypatch.delenv("E2E_REAL_ALIGNER", raising=False)
    monkeypatch.delenv("E2E_REAL_CALLER", raising=False)
