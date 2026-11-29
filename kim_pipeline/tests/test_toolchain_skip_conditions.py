"""
TST-N05: the FASTQ -> VCF tests are gated on external binaries (bwa, minimap2, freebayes, samtools, bcftools). A gate that is
wrong in either direction is silent: stuck "absent" and the real-tool tests skip on every run, green (that is what happened in
CI: no job installed bwa / minimap2 / freebayes); stuck "present" and they fail for the wrong reason.

This module checks the gates themselves, locally and in CI:

  1. every `is_available()` gate follows the PATH: absent from PATH it is False, present on PATH it is True (checked with
     throw-away executables, so it needs none of the real tools);
  2. the test modules gate on those same probes (or the same `shutil.which` names), so one fix cannot leave a second,
     differently-spelt gate behind;
  3. CI sets `KIM_REQUIRE_TOOLS` (comma-separated binary names) and then a tool that is NOT on PATH FAILS this test instead of
     silently turning ten real-tool tests into skips. Locally the variable is unset and nothing is required.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

import pytest

from pipeline.alignment import bwa_runner, minimap2_runner
from pipeline.variant_calling import freebayes_runner

TESTS = Path(__file__).resolve().parent
REQUIRE_ENV = "KIM_REQUIRE_TOOLS"


def _fake_executable(directory: Path, name: str) -> None:
    path = directory / name
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.mark.skipif(os.name == "nt", reason="the throw-away executables are shell scripts")
class TestTheGatesFollowThePath:
    @pytest.mark.parametrize(
        "probe, binaries",
        [
            (bwa_runner.is_available, ["bwa", "bwa-mem2"]),
            (minimap2_runner.is_available, ["minimap2"]),
            (freebayes_runner.is_available, ["freebayes"]),
        ],
        ids=["bwa", "minimap2", "freebayes"],
    )
    def test_absent_means_false_present_means_true(self, probe, binaries, tmp_path, monkeypatch):
        monkeypatch.setenv("PATH", str(tmp_path))
        assert probe() is False, "the gate reports a tool that is not on PATH"
        for binary in binaries:
            sandbox = tmp_path / binary
            sandbox.mkdir()
            _fake_executable(sandbox, binary)
            monkeypatch.setenv("PATH", str(sandbox))
            assert probe() is True, f"the gate misses {binary} on PATH"

    def test_bwa_mem2_alone_is_enough_for_the_bwa_gate(self, tmp_path, monkeypatch):
        _fake_executable(tmp_path, "bwa-mem2")
        monkeypatch.setenv("PATH", str(tmp_path))
        assert shutil.which("bwa") is None and bwa_runner.is_available() is True


class TestTheTestModulesUseTheSameProbes:
    GATED = {
        "test_pipeline_alignment.py": (
            "bwa_runner.is_available()",
            "minimap2_runner.is_available()",
        ),
        "test_pipeline_variant_calling.py": (
            "bwa_runner.is_available()",
            "freebayes_runner.is_available()",
        ),
        "test_pipeline_orchestration.py": ("bwa_runner.is_available()",),
        "test_reference_cache.py": ("bwa_runner.is_available()",),
    }

    @pytest.mark.parametrize("module", sorted(GATED))
    def test_the_module_gates_on_the_runners_own_probe(self, module):
        text = (TESTS / module).read_text(encoding="utf-8")
        for probe in self.GATED[module]:
            assert probe in text, f"{module} no longer gates on {probe}"
        # a bare `shutil.which("bwa")` gate would disagree with the probe when only bwa-mem2 is installed
        assert not re.search(r'HAVE_BWA\s*=\s*shutil\.which\("bwa"\)', text), (
            f"{module} gates on bwa alone"
        )


class TestCiProvidesTheToolchain:
    def test_every_tool_ci_requires_is_on_path(self):
        required = [t.strip() for t in os.environ.get(REQUIRE_ENV, "").split(",") if t.strip()]
        missing = [t for t in required if shutil.which(t) is None]
        assert not missing, (
            f"{REQUIRE_ENV} names {required} but {missing} is not on PATH: every kim_pipeline test gated on it would SKIP "
            "and the job would still be green (TST-N05). Fix the install step in .github/workflows/pytest.yml."
        )

    def test_ci_requires_the_toolchain(self):
        """The workflow itself names the tools the kim job must provide, so deleting the install step AND the requirement
        together is a visible change to a file this test reads."""
        workflow = (TESTS.parent.parent / ".github" / "workflows" / "pytest.yml").read_text(
            encoding="utf-8"
        )
        match = re.search(r"KIM_REQUIRE_TOOLS:\s*\"?([a-z0-9,_-]+)\"?", workflow)
        assert match, "the kim_pipeline CI job no longer sets KIM_REQUIRE_TOOLS"
        assert {"bwa", "freebayes", "samtools", "bcftools"} <= set(match.group(1).split(","))
