"""shared/analysis_registry.py: the registry cannot claim more than the repository holds.

These are the rules that stop a layer being described as supported before it is validated. They read the real repository
tree (paths must exist) and never write to it.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from shared import analysis_registry as ar
from shared import genomic_result as gr

REPO = Path(__file__).resolve().parents[2]
ROWS = list(ar.REGISTRY.values())
IDS = [r.analysis_type for r in ROWS]


def test_every_layer_has_exactly_one_row() -> None:
    assert sorted(ar.REGISTRY) == sorted(gr.ANALYSIS_TYPES)
    assert all(key == row.analysis_type for key, row in ar.REGISTRY.items())


@pytest.mark.parametrize("row", ROWS, ids=IDS)
class TestRowInvariants:
    def test_states_are_known(self, row: ar.AnalysisCapability) -> None:
        assert row.implementation_state in ar.IMPLEMENTATION_STATES
        assert row.validation_state in ar.VALIDATION_STATES

    def test_component_and_test_paths_exist(self, row: ar.AnalysisCapability) -> None:
        for path in [c.path for c in row.components] + list(row.tests):
            assert (REPO / path).is_file(), f"{row.analysis_type}: {path} does not exist"

    def test_validation_claim_needs_a_report_on_disk(self, row: ar.AnalysisCapability) -> None:
        if row.validation_state == ar.NOT_VALIDATED:
            assert row.validation_report is None
        else:
            assert row.validation_report is not None
            assert row.validation_report.startswith(ar.VALIDATION_REPORT_DIR)
            assert (REPO / row.validation_report).is_file()

    def test_clinical_validation_needs_a_full_implementation(self, row: ar.AnalysisCapability) -> None:
        if row.validation_state == ar.CLINICALLY_VALIDATED:
            assert row.implementation_state == ar.IMPLEMENTED

    def test_missing_layer_lists_no_code(self, row: ar.AnalysisCapability) -> None:
        if row.implementation_state == ar.MISSING:
            assert row.components == () and row.tests == () and row.implemented_features == ()
            assert row.supported_assemblies == () and row.input_requirements == ()
        else:
            assert row.components and row.tests and row.implemented_features and row.input_requirements

    def test_partial_layer_names_what_is_missing(self, row: ar.AnalysisCapability) -> None:
        if row.implementation_state != ar.IMPLEMENTED:
            assert row.missing_features

    def test_declares_the_shared_output_schema_and_limitations(self, row: ar.AnalysisCapability) -> None:
        assert gr.SCHEMA_VERSION in row.output_schemas
        assert row.limitations
        assert set(row.supported_assemblies) <= set(gr.ASSEMBLIES)

    def test_audit_reference_exists(self, row: ar.AnalysisCapability) -> None:
        assert (REPO / row.audit_reference.split(" ")[0]).is_file()

    def test_unvalidated_rows_say_so_in_their_limitations(self, row: ar.AnalysisCapability) -> None:
        if row.validation_state == ar.NOT_VALIDATED and row.implementation_state != ar.MISSING:
            assert any(x.startswith("Not validated") for x in row.limitations)


def test_current_snapshot_matches_the_audit() -> None:
    """The state recorded in docs/GENOMIC_EXPANSION_AUDIT.md on 2026-12-08. Changing a state means changing this test
    deliberately, in the same commit as the evidence for it."""
    labels = {t: ar.REGISTRY[t].status_label for t in gr.ANALYSIS_TYPES}
    assert labels == {
        gr.SMALL_VARIANT: ar.IMPLEMENTED,
        gr.COPY_NUMBER_VARIANT: ar.PARTIALLY_IMPLEMENTED,
        gr.STRUCTURAL_VARIANT: ar.PARTIALLY_IMPLEMENTED,
        gr.MITOCHONDRIAL: ar.PARTIALLY_IMPLEMENTED,
        gr.REPEAT_EXPANSION: ar.MISSING,
        gr.RNA: ar.MISSING,
        gr.METHYLATION: ar.MISSING,
    }
    assert all(r.validation_state == ar.NOT_VALIDATED for r in ROWS)
    assert not (REPO / ar.VALIDATION_REPORT_DIR).exists() or not any((REPO / ar.VALIDATION_REPORT_DIR).iterdir())


class TestClinicalGate:
    def test_no_layer_is_validated_today(self) -> None:
        for t in gr.ANALYSIS_TYPES:
            allowed, reason = ar.validated_for_clinical_reporting(t)
            assert allowed is False
            assert reason in ("not_validated", "not_implemented")

    def test_unknown_layer_fails_closed(self) -> None:
        assert ar.validated_for_clinical_reporting("karyotype") == (False, "unknown_analysis_type")
        with pytest.raises(KeyError):
            ar.capability("karyotype")

    def test_unvalidated_positive_is_presented_as_unavailable(self) -> None:
        doc = gr.build_document(
            analysis_type=gr.MITOCHONDRIAL,
            performed=True,
            sample_id="S1",
            run_id="R1",
            engine={"name": "e", "version": "1"},
            assembly="GRCh38",
            inputs=[{"role": "calls", "name": "x.vcf", "sha256": "b" * 64}],
            completion={"status": gr.COMPLETION_COMPLETED, "attested_by": "caller_manifest"},
            qc={
                "verdict": gr.QC_PASS,
                "metrics": [{"name": "depth", "threshold": 1, "threshold_source": "lab", "verdict": "pass"}],
            },
            analysed_scope=[{"kind": "chromosome", "id": "chrM"}],
            findings=[
                {
                    "finding_id": "f1",
                    "call_status": gr.CALL_DETECTED,
                    "interpretation": {"scheme": "s", "category": gr.CATEGORY_POSITIVE},
                }
            ],
        )
        assert doc["section_state"] == gr.STATE_POSITIVE
        state, reasons = ar.presented_section_state(doc)
        assert state == gr.STATE_UNAVAILABLE
        assert reasons == ("analysis_not_validated", "derived_state:positive")

    def test_not_tested_is_presented_as_not_tested(self) -> None:
        doc = gr.not_tested_document(gr.METHYLATION, sample_id="S1", run_id="R1", reason="assay not ordered")
        assert ar.presented_section_state(doc)[0] == gr.STATE_NOT_TESTED

    def test_invalid_document_is_presented_as_unavailable(self) -> None:
        state, reasons = ar.presented_section_state({"schema_version": "other"})
        assert state == gr.STATE_UNAVAILABLE and reasons[0] == "invalid_document"


def test_registry_document_is_json_and_cli_prints_it() -> None:
    doc = ar.registry_document()
    assert [layer["analysis_type"] for layer in doc["layers"]] == list(gr.ANALYSIS_TYPES)
    out = subprocess.run(
        [sys.executable, "-m", "shared.analysis_registry"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout
    assert json.loads(out) == json.loads(json.dumps(doc))


def test_nothing_in_the_existing_pipeline_imports_these_modules_yet() -> None:
    """Additive by construction: until a separately approved phase wires them in, no production module imports them."""
    offenders = []
    for tree in ("geper", "clinical", "kim_pipeline", "bridge"):
        for path in (REPO / tree).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "genomic_result" in text or "analysis_registry" in text:
                offenders.append(str(path.relative_to(REPO)))
    assert offenders == []
