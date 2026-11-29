"""OPS-N11: a malformed security tunable is no longer silently replaced by its default."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _import(var, value):
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLINICAL_LOGIN_")}
    if value is not None:
        env[var] = value
    return subprocess.run(
        [sys.executable, "-c", "import clinical.auth_endpoints as m; print(m._LOGIN_THROTTLE._max_attempts)"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.parametrize("value", ["5O", "ten", "0", "-3", "1.5"])
def test_a_set_but_invalid_login_limit_refuses_to_start_and_names_the_variable(value):
    proc = _import("CLINICAL_LOGIN_MAX_ATTEMPTS_PER_WINDOW", value)
    assert proc.returncode != 0 and "CLINICAL_LOGIN_MAX_ATTEMPTS_PER_WINDOW" in proc.stderr


@pytest.mark.parametrize("value,expected", [(None, "10"), ("", "10"), ("  ", "10"), ("3", "3")])
def test_unset_empty_and_valid_values_still_work(value, expected):
    proc = _import("CLINICAL_LOGIN_MAX_ATTEMPTS_PER_WINDOW", value)
    assert proc.returncode == 0, proc.stderr[-400:]
    assert proc.stdout.strip().splitlines()[-1] == expected


def test_a_malformed_callset_limit_warns_and_uses_the_default(caplog):
    from clinical.data_access import DataAccess

    os.environ["CLINICAL_CALLSET_MAX_RECORDS"] = "lots"
    try:
        with caplog.at_level("WARNING", logger="clinical.data_access"):
            _bytes, records = DataAccess._callset_limits()
    finally:
        del os.environ["CLINICAL_CALLSET_MAX_RECORDS"]
    assert records == DataAccess.CALLSET_DEFAULT_MAX_RECORDS
    assert "CLINICAL_CALLSET_MAX_RECORDS" in caplog.text and "lots" not in caplog.text
