"""
OPS-10 (the cheap, static part): .github/workflows/pytest.yml is least-privilege, bounded and de-duplicated.

* the workflow token is read-only (no job writes to the repository);
* every job has a `timeout-minutes` (otherwise a hung job holds a runner for GitHub's 360-minute default);
* a concurrency group exists and only PULL-REQUEST runs are cancelled (a push run is evidence about that exact commit);
* the TST-11 `shared-tests` step captures pytest's exit status without `bash -e` aborting first.

This proves the file says so; that GitHub honours it needs a real CI run (CI_VALIDATION_PLAN.md).
"""

import re
import unittest
from pathlib import Path

import yaml

_WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "pytest.yml"


class TestWorkflowHardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))

    def test_token_is_read_only_for_the_whole_workflow(self):
        self.assertEqual(self.doc.get("permissions"), {"contents": "read"})
        for name, job in self.doc["jobs"].items():
            self.assertNotIn("permissions", job, f"{name}: a job-level block could widen the token")

    def test_every_job_has_a_bounded_timeout(self):
        for name, job in self.doc["jobs"].items():
            minutes = job.get("timeout-minutes")
            self.assertIsInstance(minutes, int, f"{name} has no timeout-minutes")
            self.assertTrue(1 <= minutes <= 120, f"{name}: {minutes} is not a sane ceiling")

    def test_only_pull_request_runs_are_cancelled(self):
        conc = self.doc["concurrency"]
        self.assertIn("github.ref", conc["group"])
        self.assertIn("pull_request", str(conc["cancel-in-progress"]))
        self.assertNotEqual(conc["cancel-in-progress"], True, "an unconditional cancel would discard push-run evidence")

    def test_shared_tests_step_captures_the_exit_status_under_bash_e(self):
        steps = self.doc["jobs"]["shared-tests"]["steps"]
        script = next(s["run"] for s in steps if s.get("name") == "Run pytest")
        self.assertRegex(script, r"python -m pytest shared/tests/[^\n]*\|\| EXIT_CODE=\$\?")
        self.assertIsNone(
            re.search(r"^\s*EXIT_CODE=\$\?\s*$", script, re.M), "a bare EXIT_CODE=$? is unreachable under -e"
        )
        self.assertIn("-eq 5", script)


if __name__ == "__main__":
    unittest.main()
