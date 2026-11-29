"""
pytest configuration for shared/tests.

Ensures the repo root is on sys.path so shared/ package is importable
when running tests from the shared/tests/ directory.
"""

import sys
from pathlib import Path

# Add repo root to sys.path so shared/ package is importable
_repo_root = Path(__file__).resolve().parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

# TST-N14: a per-test ceiling (default 300 s; see shared/pytest_per_test_timeout.py).
from shared.pytest_per_test_timeout import pytest_configure, pytest_runtest_protocol  # noqa: E402, F401
