"""
TST-N06 / TST-N07: the CI geper job's pytest command must keep the opt-in tests out.

`geper/pytest.ini` has `addopts = -m "not real_pip and not live_network and not real_model"`, which keeps ~32 tests that run a real `pip install`
or call live third-party APIs out of a default run. When TST-N07 added `../bridge/tests` to the CI command, the common ancestor of
the paths became the repository root, pytest's ini search stopped there, geper/pytest.ini was never read, and every opt-in test
would have run in CI (measured: 5,948 collected, nothing deselected; with `-c pytest.ini`, 5,916 collected and 32 deselected).
This test runs the workflow's own command line in collect-only mode and fails if the opt-in tests would be selected.
"""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
from pathlib import Path

import yaml

GEPER_DIR = Path(__file__).resolve().parent.parent
WORKFLOW = GEPER_DIR.parent / ".github" / "workflows" / "pytest.yml"


def _ci_command() -> str:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = document["jobs"]["geper-tests"]["steps"]
    commands = [s["run"] for s in steps if s.get("name") == "Run pytest"]
    assert len(commands) == 1, "the geper-tests job must have exactly one 'Run pytest' step"
    return commands[0].strip()


def test_the_ci_command_pins_the_geper_ini_file():
    command = _ci_command()
    assert "../bridge/tests" in command, "TST-N07: the bridge tests run in this job"
    assert re.search(r"(^|\s)-c\s+pytest\.ini(\s|$)", command), (
        "the CI command lists ../bridge/tests, so pytest's rootdir becomes the repository root and geper/pytest.ini (the "
        f"addopts that deselect real_pip / live_network) is not read unless the command says `-c pytest.ini`: {command!r}"
    )


def test_collecting_with_the_ci_arguments_deselects_the_opt_in_tests():
    words = shlex.split(_ci_command())
    assert words[:3] == ["python", "-m", "pytest"], words
    paths_and_options = [w for w in words[3:] if w not in ("-v", "-rs")]
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *paths_and_options],
        capture_output=True,
        text=True,
        cwd=str(GEPER_DIR),
        timeout=600,
    )
    out = done.stdout + done.stderr
    assert done.returncode == 0, out[-3000:]
    assert re.search(r"\d+/\d+ tests collected \((\d+) deselected\)", out), (
        "nothing was deselected: the opt-in markers are not excluded by this command line\n" + out[-1500:]
    )
    assert "test_processing_real_engine" not in out, "the live-network real-engine test would run in CI"
    for opt_in in ("test_spliceformer_real_cpu_inference", "test_enformer_real_cpu_inference",
                   "test_borzoi_real_cpu_inference", "test_variant_bearing_sample_real_freebayes_call"):
        assert opt_in not in out, f"the real_model opt-in test {opt_in} would be selected by the CI command"
    # Evo2 / SpliceBERT are NOT opt-in: they stay in the default run and are covered by the strict skip allow-list.
    assert "test_evo2" in out or "evo2" in out.lower(), "the Evo2 capability test must stay in the default run"


HYGIENE_SWITCHES = ("GEPER_REQUIRE_REAL_HEAVY_DEPS", "GEPER_REQUIRE_DEPS", "GEPER_BLOCK_NETWORK")


def _switches_missing(job_env: dict) -> list:
    """The hygiene switches this job must set to exactly "1" (each guard is a no-op for any other value)."""
    return [name for name in HYGIENE_SWITCHES if str(job_env.get(name)) != "1"]


def test_the_geper_ci_job_turns_the_hygiene_guards_on():
    """TST-N06: the three guards of geper/_test_hygiene.py and geper/_fake_heavy_deps.py are opt-in; CI must opt in."""
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    env = document["jobs"]["geper-tests"]["env"]
    assert _switches_missing(env) == [], f'the geper-tests job does not set {_switches_missing(env)} to "1"'


def test_the_switch_check_notices_a_removed_or_misspelt_switch():
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    env = dict(document["jobs"]["geper-tests"]["env"])
    del env["GEPER_BLOCK_NETWORK"]
    env["GEPER_REQUIRE_DEPS"] = "true"  # the guard compares to exactly "1": "true" would leave it off
    assert _switches_missing(env) == ["GEPER_REQUIRE_DEPS", "GEPER_BLOCK_NETWORK"]
