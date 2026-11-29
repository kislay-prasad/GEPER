"""OPS-N09 for kim_pipeline: GEPER_CORS_ORIGINS is judged by its content (empty/blank = not set, `*` refused outside the dev flag,
"a, b" = two usable origins). Import-time behaviour, so each case runs in a subprocess."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

KIM_ROOT = Path(__file__).resolve().parents[1]


def _import(cors, dev=False):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GEPER_CORS_ORIGINS", "GEPER_DEV_INSECURE", "GEPER_API_KEYS")
    }
    env["GEPER_API_KEYS"] = "k1"
    env["PYTHONPATH"] = os.pathsep.join(
        [str(KIM_ROOT.parent), str(KIM_ROOT)]
    )  # `shared` lives at the repository root
    if cors is not None:
        env["GEPER_CORS_ORIGINS"] = cors
    if dev:
        env["GEPER_DEV_INSECURE"] = "1"
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import api.main as m; print('ORIGINS=' + '|'.join(m._cors_origins))",
        ],
        cwd=KIM_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )


@pytest.mark.parametrize("value", ["", " ", " , ", None])
def test_an_empty_or_unset_value_refuses_to_start(value):
    proc = _import(value)
    assert proc.returncode == 1 and "GEPER_CORS_ORIGINS" in proc.stderr, proc.stderr[-300:]


@pytest.mark.parametrize("value", ["*", "https://a.example,*", " * "])
def test_a_wildcard_refuses_to_start_outside_the_dev_flag(value):
    proc = _import(value)
    assert proc.returncode == 1 and "'*'" in proc.stderr, proc.stderr[-300:]


def test_whitespace_separated_origins_are_both_usable():
    proc = _import("https://a.example, https://b.example ,")
    assert proc.returncode == 0, proc.stderr[-400:]
    assert proc.stdout.strip().splitlines()[-1] == "ORIGINS=https://a.example|https://b.example"


def test_the_dev_flag_still_allows_a_wildcard_for_local_runs():
    proc = _import("", dev=True)
    assert proc.returncode == 0, proc.stderr[-400:]
    assert proc.stdout.strip().splitlines()[-1] == "ORIGINS=*"
