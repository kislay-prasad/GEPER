"""OPS-N09: GEPER_CORS_ORIGINS is judged by its content. Empty/blank is "not set" (refuse to start), `*` is refused outside the
explicit dev flag, and "a, b" yields two usable origins. Import-time behaviour, so each case runs in a subprocess."""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

GEPER_ROOT = Path(__file__).resolve().parents[2]
KEY = f"k1:{uuid.uuid4()}"


def _import(cors, dev=False):
    env = {k: v for k, v in os.environ.items() if k not in ("GEPER_CORS_ORIGINS", "GEPER_DEV_INSECURE")}
    env["GEPER_API_KEYS"] = KEY
    if cors is not None:
        env["GEPER_CORS_ORIGINS"] = cors
    if dev:
        env["GEPER_DEV_INSECURE"] = "1"
    return subprocess.run(
        [sys.executable, "-c", "import api.main as m; print('ORIGINS=' + '|'.join(m._cors_origins))"],
        cwd=GEPER_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.parametrize("value", ["", " ", " , ", None])
def test_an_empty_or_unset_value_refuses_to_start(value):
    proc = _import(value)
    assert proc.returncode == 1 and "GEPER_CORS_ORIGINS" in proc.stderr


@pytest.mark.parametrize("value", ["*", "https://a.example,*", " * "])
def test_a_wildcard_refuses_to_start_outside_the_dev_flag(value):
    proc = _import(value)
    assert proc.returncode == 1 and "'*'" in proc.stderr


def test_whitespace_separated_origins_are_both_usable():
    proc = _import("https://a.example, https://b.example ,")
    assert proc.returncode == 0, proc.stderr[-400:]
    assert proc.stdout.strip().splitlines()[-1] == "ORIGINS=https://a.example|https://b.example"


def test_the_dev_flag_still_allows_a_wildcard_for_local_runs():
    proc = _import("", dev=True)
    assert proc.returncode == 0, proc.stderr[-400:]
    assert proc.stdout.strip().splitlines()[-1] == "ORIGINS=*"
