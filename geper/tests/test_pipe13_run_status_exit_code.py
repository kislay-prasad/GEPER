"""
PIPE-13: `geper/main.py` must not exit 0 for a run that finished DEGRADED.

`pipeline.orchestrator` needs torch, which this suite's environment does not always have, so `main()` is exercised with a
stand-in `GeperPipeline` (the orchestrator module is replaced in `sys.modules` only for the import of `main`), and the
orchestrator's own wiring is pinned as source text, the technique `test_round17_run_complete_marker.py` established.
"""

import importlib
import json
import os
import re
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

from pipeline import run_status as rs
from pipeline.run_status import (
    EXIT_DEGRADED,
    EXIT_OK,
    assess_run_status,
    degraded_reasons,
    exit_code_for_document,
)
from report.json_builder import JSONResultBuilder

_ORCHESTRATOR = Path(__file__).resolve().parent.parent / "pipeline" / "orchestrator.py"

GOOD = {"processed": 3, "success": 3, "skipped": 0, "out_of_scope": 0, "failed": 0}


@pytest.fixture(autouse=True)
def _default_required_services(monkeypatch):
    monkeypatch.delenv(rs.REQUIRED_SERVICES_ENV, raising=False)


# ---- the decision itself ------------------------------------------------------------------------------------------


def test_a_clean_run_is_complete_and_asks_for_exit_zero():
    status = assess_run_status(stats=GOOD, offline_services=[])
    assert status == {"status": "complete", "reasons": [], "exit_code": EXIT_OK}


def test_a_failed_variant_degrades_the_run():
    status = assess_run_status(stats={**GOOD, "success": 2, "failed": 1}, offline_services=[])
    assert status["status"] == "degraded" and status["reasons"] == ["variants_failed"]
    assert status["exit_code"] == EXIT_DEGRADED == 3


def test_a_run_in_which_no_variant_was_interpreted_is_degraded_even_with_nothing_marked_failed():
    status = assess_run_status(
        stats={"processed": 2, "success": 0, "skipped": 2, "out_of_scope": 0, "failed": 0}, offline_services=[]
    )
    assert status["reasons"] == ["no_variant_interpreted"]


def test_variants_that_were_deliberately_out_of_scope_are_not_a_failure():
    status = assess_run_status(
        stats={"processed": 2, "success": 0, "skipped": 0, "out_of_scope": 2, "failed": 0}, offline_services=[]
    )
    assert status["status"] == "complete"


@pytest.mark.parametrize("name", ["Ensembl", "ClinVar"])
def test_a_required_source_that_is_offline_degrades_the_run(name):
    status = assess_run_status(stats=GOOD, offline_services=[name])
    assert status["reasons"] == [f"required_service_offline:{name}"] and status["status"] == "degraded"


def test_an_optional_source_that_is_offline_does_not_by_itself_degrade_the_run():
    assert assess_run_status(stats=GOOD, offline_services=["IndiGenomes", "MaveDB"])["status"] == "complete"


def test_the_required_sources_are_configurable_and_an_empty_value_means_none(monkeypatch):
    monkeypatch.setenv(rs.REQUIRED_SERVICES_ENV, "MaveDB, dbSNP")
    assert assess_run_status(stats=GOOD, offline_services=["Ensembl"])["status"] == "complete"
    assert assess_run_status(stats=GOOD, offline_services=["dbSNP"])["reasons"] == ["required_service_offline:dbSNP"]
    monkeypatch.setenv(rs.REQUIRED_SERVICES_ENV, "")
    assert assess_run_status(stats=GOOD, offline_services=["Ensembl", "ClinVar"])["status"] == "complete"


def test_a_report_artefact_that_could_not_be_rendered_degrades_the_run_and_every_reason_is_listed():
    status = assess_run_status(
        stats={**GOOD, "failed": 1, "success": 2},
        offline_services=["ClinVar"],
        report_failures=["report_pdf_failed", "report_short_pdf_failed"],
    )
    assert status["reasons"] == [
        "variants_failed",
        "required_service_offline:ClinVar",
        "report_pdf_failed",
        "report_short_pdf_failed",
    ]


def test_a_document_without_a_run_status_asks_for_exit_zero_not_degraded():
    assert exit_code_for_document({"variants": []}) == EXIT_OK
    assert exit_code_for_document(None) == EXIT_OK
    assert exit_code_for_document({"run_status": {"status": "complete"}}) == EXIT_OK
    assert (
        exit_code_for_document({"run_status": assess_run_status(stats=GOOD, offline_services=["Ensembl"])})
        == EXIT_DEGRADED
    )
    assert degraded_reasons({"run_status": {"status": "degraded", "reasons": ["x"]}}) == ["x"]
    assert degraded_reasons({"run_status": "garbled"}) == []


# ---- the document ---------------------------------------------------------------------------------------------------


def test_a_failed_pdf_amends_the_written_json_atomically_and_changes_nothing_else(tmp_path):
    builder = JSONResultBuilder(input_vcf_path="x.vcf")
    builder.run_complete = True
    builder.run_status = assess_run_status(stats=GOOD, offline_services=[])
    path = builder.write(str(tmp_path / "geper_results.json"))
    before = json.loads(Path(path).read_text(encoding="utf-8"))
    rs.record_run_status_on_disk(
        path, assess_run_status(stats=GOOD, offline_services=[], report_failures=["report_pdf_failed"])
    )
    after = json.loads(Path(path).read_text(encoding="utf-8"))
    assert before["run_status"]["status"] == "complete"
    assert after["run_status"]["reasons"] == ["report_pdf_failed"] and exit_code_for_document(after) == EXIT_DEGRADED
    assert {k: v for k, v in after.items() if k != "run_status"} == {
        k: v for k, v in before.items() if k != "run_status"
    }
    assert sorted(os.listdir(tmp_path)) == ["geper_results.json"]  # no temp file left behind


def test_the_run_document_carries_run_status_and_a_checkpoint_does_not_claim_one(tmp_path):
    builder = JSONResultBuilder(input_vcf_path="x.vcf")
    assert builder.build()["run_status"] is None  # "not stated" -- never read as complete
    builder.run_status = assess_run_status(stats=GOOD, offline_services=["Ensembl"])
    path = builder.write(str(tmp_path / "geper_results.json"))
    on_disk = json.loads(Path(path).read_text(encoding="utf-8"))
    assert on_disk["run_status"]["status"] == "degraded"
    assert exit_code_for_document(on_disk) == EXIT_DEGRADED


# ---- main(): the process boundary ---------------------------------------------------------------------------------


@pytest.fixture
def main_module(monkeypatch):
    """`main` imported with a stand-in orchestrator module (the real one needs torch)."""
    from utils.exceptions import PipelineError

    state = types.SimpleNamespace(document=None, error=None, PipelineError=PipelineError)

    class FakePipeline:
        def __init__(self, **kwargs):
            pass

        def run(self, vcf, max_variants=None, resume=True):
            if state.error is not None:
                raise state.error
            return state.document

    fake = types.ModuleType("pipeline.orchestrator")
    fake.GeperPipeline = FakePipeline
    monkeypatch.setitem(sys.modules, "pipeline.orchestrator", fake)
    sys.modules.pop("main", None)
    module = importlib.import_module("main")
    monkeypatch.setattr(module, "HEALTH", mock.MagicMock())
    monkeypatch.setattr(module, "default_service_checks", lambda: [])
    monkeypatch.setattr(sys, "argv", ["main.py", "--vcf", "x.vcf", "--output-dir", "/tmp/never-written"])
    yield module, state
    sys.modules.pop("main", None)


def _document(**kwargs):
    return {"variants": [], "run_complete": True, "run_status": assess_run_status(**kwargs)}


def test_main_exits_zero_for_a_complete_run(main_module):
    module, state = main_module
    state.document = _document(stats=GOOD, offline_services=[])
    assert module.main() == 0


def test_main_exits_three_for_a_run_that_finished_degraded(main_module):
    module, state = main_module
    state.document = _document(stats={**GOOD, "success": 2, "failed": 1}, offline_services=["Ensembl"])
    assert module.main() == 3


def test_main_exits_three_when_a_report_artefact_failed(main_module):
    module, state = main_module
    state.document = _document(stats=GOOD, offline_services=[], report_failures=["report_pdf_failed"])
    assert module.main() == 3


def test_main_still_exits_one_for_a_pipeline_error_and_130_for_an_interrupt(main_module):
    module, state = main_module
    state.error = state.PipelineError("boom")
    assert module.main() == 1
    state.error = KeyboardInterrupt()
    assert module.main() == 130


# ---- the orchestrator's wiring (source text: the module needs torch) -------------------------------------------------


def _source():
    return _ORCHESTRATOR.read_text(encoding="utf-8")


def test_the_orchestrator_decides_run_status_before_it_builds_the_final_document():
    text = _source()
    decide = text.index(
        "result_builder.run_status = assess_run_status(stats=stats, offline_services=HEALTH.offline_services())"
    )
    build = text.index("json_document = result_builder.build()")
    assert decide < build


def test_the_orchestrator_records_a_failed_pdf_in_the_document_and_rewrites_it():
    text = _source()
    tail = text[text.index("self._log_run_summary(stats)") :]
    assert (
        'report_failures.append("report_pdf_failed")' in tail
        and 'report_failures.append("report_short_pdf_failed")' in tail
    )
    assert re.search(
        r"result_builder\.run_status = final_status\s+json_document\[\"run_status\"\] = final_status", tail
    )
    assert "record_run_status_on_disk(json_path, final_status)" in tail
    assert os.path.basename(str(_ORCHESTRATOR)) == "orchestrator.py"
