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
