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


_BRIDGE_TESTS = Path(__file__).resolve().parent


@pytest.fixture(autouse=True)
def _stand_in_tests_are_not_flipped_by_the_outer_shell(request):
    """E2E_REAL_ALIGNER / E2E_REAL_CALLER select REAL Kim stages inside the e2e shim. A test that declares stand-ins must not
    silently change meaning because the developer exported those variables; the real-component tests set them themselves
    (bridge/tests/test_e2e_real_components.py), after this fixture has run.

    Two properties matter when the three suites run in ONE pytest session (the CI command `pytest tests/ api/tests/ ../bridge/tests`):
    this conftest lives outside the rootdir (`geper/`), so pytest gives it an empty base id and its autouse fixtures apply to EVERY
    test, not only the bridge's; and a fixture that asked for the shared `monkeypatch` would have been the first to instantiate it, so
    a test's own patches (for example one on `shutil.rmtree`) were undone only AFTER every other fixture's teardown, which broke them.
    So: act only on tests under this directory, and use a private MonkeyPatch that is undone when this fixture ends."""
    try:
        in_bridge = Path(str(request.node.fspath)).resolve().is_relative_to(_BRIDGE_TESTS)
    except (AttributeError, ValueError, OSError):
        in_bridge = False
    if not in_bridge:
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("E2E_REAL_ALIGNER", raising=False)
        patch.delenv("E2E_REAL_CALLER", raising=False)
        yield
