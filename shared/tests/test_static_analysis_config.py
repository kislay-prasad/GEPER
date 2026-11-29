"""
TST-N11: the static-analysis configuration cannot be silently disarmed or drift.

  * the two ruff configs (root ruff.toml for geper/ clinical/ shared/ bridge/, kim_pipeline/pyproject.toml for kim_pipeline/)
    select the same rules (ruff resolves the NEAREST config, so a rule added to one only is silently absent from the other);
  * every file named in mypy-wide.ini exists, and the config really reports a deliberate type error;
  * ruff really reports a rule of the second tier (a mutable default argument) under the repo configuration;
  * the CI workflow contains the ruff job and the wide-mypy step (static check: a job deleted from the workflow would
    otherwise leave every other check green).

The two tool checks skip (with a stated reason) where the tool is not installed; the CI jobs that run them install it.
"""

from __future__ import annotations

import configparser
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent


def _ruff_command():
    exe = shutil.which("ruff")
    if exe:
        return [exe]
    probe = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True)
    return [sys.executable, "-m", "ruff"] if probe.returncode == 0 else None


def _mypy_command():
    probe = subprocess.run([sys.executable, "-m", "mypy", "--version"], capture_output=True, text=True)
    if probe.returncode == 0:
        return [sys.executable, "-m", "mypy"]
    exe = shutil.which("mypy")
    return [exe] if exe else None


class TestRuff:
    def test_both_configs_select_the_same_rules(self):
        root = tomllib.loads((REPO / "ruff.toml").read_text(encoding="utf-8"))["lint"]["select"]
        kim = tomllib.loads((REPO / "kim_pipeline" / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"][
            "lint"
        ]["select"]
        assert sorted(root) == sorted(kim), (
            "ruff.toml and kim_pipeline/pyproject.toml must select the same rules: "
            f"only in root {sorted(set(root) - set(kim))}, only in kim_pipeline {sorted(set(kim) - set(root))}"
        )

    def test_the_second_tier_is_present(self):
        root = set(tomllib.loads((REPO / "ruff.toml").read_text(encoding="utf-8"))["lint"]["select"])
        assert {"F", "B006", "PLE", "S307", "S506", "S602", "S605", "RUF006", "T10"} <= root

    def test_ruff_reports_a_second_tier_rule_under_the_repo_configuration(self, tmp_path):
        ruff = _ruff_command()
        if ruff is None:
            pytest.skip("ruff is not installed in this environment (the CI ruff job installs it)")
        sample = tmp_path / "sample.py"
        sample.write_text(
            "def accumulate(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n", encoding="utf-8"
        )
        done = subprocess.run(
            [*ruff, "check", "--config", str(REPO / "ruff.toml"), "--no-cache", str(sample)],
            capture_output=True,
            text=True,
        )
        assert done.returncode == 1 and "B006" in done.stdout, done.stdout + done.stderr

    def test_the_repository_is_clean_under_its_own_ruff_configuration(self):
        """The CI ruff job's own command. Run here as well so a finding is seen on a developer machine, not first in CI."""
        ruff = _ruff_command()
        if ruff is None:
            pytest.skip("ruff is not installed in this environment (the CI ruff job installs it)")
        done = subprocess.run([*ruff, "check", "--no-cache", "."], capture_output=True, text=True, cwd=str(REPO))
        assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-1000:]


class TestWideMypy:
    CONFIG = REPO / "mypy-wide.ini"

    def _files(self):
        parser = configparser.ConfigParser()
        parser.read(self.CONFIG, encoding="utf-8")
        return [f.strip() for f in parser["mypy"]["files"].replace("\n", ",").split(",") if f.strip()]

    def test_every_listed_file_exists_and_the_scope_is_wide(self):
        files = self._files()
        assert len(files) >= 150, len(files)
        assert not [f for f in files if not (REPO / f).is_file()], "mypy-wide.ini names a file that does not exist"
        # the clinical, worker-side and sign-off code the register said no static analysis reached
        for expected in (
            "clinical/endpoints.py",
            "clinical/migrate.py",
            "geper/review/signoff.py",
            "geper/api/submission_store.py",
        ):
            assert expected in files, expected

    def test_the_strict_scope_is_untouched_and_a_subset_of_nothing_is_dropped(self):
        strict = configparser.ConfigParser()
        strict.read(REPO / "mypy.ini", encoding="utf-8")
        assert strict["mypy"]["strict"].strip() == "True"
        assert len([f for f in strict["mypy"]["files"].replace("\n", ",").split(",") if f.strip()]) == 14

    def test_the_wide_config_reports_a_deliberate_type_error(self, tmp_path):
        mypy = _mypy_command()
        if mypy is None:
            pytest.skip("mypy is not installed in this environment (the CI mypy job installs it)")
        sample = tmp_path / "canary_wide.py"
        sample.write_text("def f(x: int) -> str:\n    return x\n", encoding="utf-8")
        done = subprocess.run(
            [
                *mypy,
                "--config-file",
                str(self.CONFIG),
                "--no-incremental",
                "--cache-dir",
                str(tmp_path / "cache"),
                str(sample),
            ],
            capture_output=True,
            text=True,
            cwd=str(tmp_path),
        )
        out = done.stdout + done.stderr
        if "No module named mypy" in out:
            pytest.skip("mypy is not installed in this environment")
        assert done.returncode == 1 and "[return-value]" in out, out

    def test_the_wide_scope_is_clean(self, tmp_path):
        """The CI step's own command, so a finding appears on a developer machine first."""
        mypy = _mypy_command()
        if mypy is None:
            pytest.skip("mypy is not installed in this environment (the CI mypy job installs it)")
        done = subprocess.run(
            [*mypy, "--config-file", "mypy-wide.ini", "--cache-dir", str(tmp_path / "cache")],
            capture_output=True,
            text=True,
            cwd=str(REPO),
            timeout=900,
        )
        out = done.stdout + done.stderr
        if "No module named mypy" in out or "plugin" in out and "pydantic" in out and "Error importing plugin" in out:
            pytest.skip("mypy or its pydantic plugin is not installed in this environment")
        assert done.returncode == 0, out[-4000:]


class TestTheWorkflowRunsThem:
    TEXT = (REPO / ".github" / "workflows" / "pytest.yml").read_text(encoding="utf-8")

    def test_a_ruff_job_exists_and_checks_the_whole_repository(self):
        assert "ruff check" in self.TEXT and "ruff==" in self.TEXT

    def test_the_wide_mypy_scope_runs_in_ci(self):
        assert "--config-file=mypy-wide.ini" in self.TEXT
