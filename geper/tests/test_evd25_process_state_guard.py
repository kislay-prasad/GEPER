"""
EVD-25: guard tests for process-level mutable state. NO behaviour change.

`pipeline/provenance.py` (`_STALE_FALLBACKS`, `_LOADED_MODEL_ARTIFACTS`), `utils/service_health.py` (`HEALTH`) and a few other
modules hold process-wide state. Two engine runs in ONE process would share and clobber it. That cannot happen today because
the submission worker runs the engine as a SUBPROCESS and nothing served imports the orchestrator. These tests pin that
assumption, and characterise the current cross-run behaviour, so that anyone who makes the engine run in-process finds out
here (and in `EVD25_ANALYSIS.md`) instead of in a clinical report. The refactor itself (a RunContext) is deliberately
deferred; its acceptance test is recorded in that analysis.

No network, no database.
"""

from __future__ import annotations

import ast
import pathlib

GEPER = pathlib.Path(__file__).resolve().parent.parent
REPO = GEPER.parent
FORBIDDEN = {"pipeline.orchestrator", "GeperPipeline"}


def _imports_the_orchestrator(path: pathlib.Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name in FORBIDDEN or a.name.startswith("pipeline.orchestrator")]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "pipeline.orchestrator" or module.startswith("pipeline.orchestrator."):
                found.append(module)
            if module == "pipeline" and any(a.name == "orchestrator" for a in node.names):
                found.append("pipeline.orchestrator")
            if any(a.name == "GeperPipeline" for a in node.names):
                found.append("GeperPipeline")
    return found


class TestTheEngineIsNeverRunInsideAServedProcess:
    def test_no_served_or_long_lived_module_imports_the_orchestrator(self):
        offenders = {}
        roots = [GEPER / "api", GEPER / "review", REPO / "clinical"]
        for root in roots:
            for path in root.rglob("*.py"):
                if "tests" in path.parts or "__pycache__" in path.parts:
                    continue
                hits = _imports_the_orchestrator(path)
                if hits:
                    offenders[str(path.relative_to(REPO))] = hits
        assert not offenders, (
            f"{offenders} import the pipeline orchestrator. Process-level state (provenance stale-fallbacks, loaded-model "
            "artifacts, service health) is shared by every run in a process, so an in-process engine run in a served or "
            "long-lived process would let two runs clobber each other (EVD-25). Read EVD25_ANALYSIS.md first."
        )

    def test_the_submission_worker_still_starts_the_engine_as_a_subprocess(self):
        source = (GEPER / "api" / "submission_worker.py").read_text(encoding="utf-8")
        assert "spawn_tracked(" in source and "geper_main_path" in source and "sys.executable" in source
        assert "GeperPipeline" not in source


class TestTheCurrentSharedStateIsCharacterisedNotEndorsed:
    def _provenance(self):
        import _fake_heavy_deps

        _fake_heavy_deps.install()
        from pipeline import provenance

        return provenance

    def test_a_new_collector_resets_the_process_wide_stale_fallback_list(self):
        provenance = self._provenance()
        provenance.RunProvenanceCollector()
        provenance.record_stale_fallback(source="ClinGen", path="/x", reason="refresh failed")
        assert len(provenance.get_stale_fallbacks()) == 1
        provenance.RunProvenanceCollector()  # a second run in the same process
        assert provenance.get_stale_fallbacks() == [], (
            "if this now holds the first run's fallback, the registry became per-run: update EVD25_ANALYSIS.md and this test"
        )

    def test_service_health_is_one_process_wide_registry(self):
        import importlib

        health_module = importlib.import_module("utils.service_health")
        assert health_module.HEALTH is importlib.import_module("utils.service_health").HEALTH
        assert isinstance(health_module.HEALTH, health_module.ServiceHealthRegistry)
