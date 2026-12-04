"""QC gating (owner decision): a submitted LIMS `passed` is never trusted on its own; measurements are judged ONLY against
EXPLICITLY configured thresholds; an unconfigured threshold leaves the metric UNRESOLVED -- never pass or fail against a
placeholder. The numbers used below are TEST-ONLY configuration, not approved clinical thresholds."""

import copy

import pytest

from config import CONFIG
from report import negative_result as nr
from report.models import compute_content_hash

ENV = {
    "mean_coverage_depth": "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN",
    "bases_at_20x": "GEPER_QC_BASES_AT_20X_PASS_MIN",
    "q30_score": "GEPER_QC_Q30_SCORE_PASS_MIN",
}


def found(value):
    return {"status": "found", "value": value, "reason": None}


GOOD = {"mean_coverage_depth": found(40.0), "bases_at_20x": found(95.0), "q30_score": found(90.0)}


@pytest.fixture
def unconfigured(monkeypatch):
    for name in ENV.values():
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def configured(monkeypatch):
    for name, value in zip(ENV.values(), ("30", "90", "85")):
        monkeypatch.setenv(name, value)


# ── the 'explicitly configured' concept ──────────────────────────────────────────────────────────────────────────────


def test_unset_threshold_is_not_configured_and_never_a_default(unconfigured):
    for metric in ENV:
        assert CONFIG.qc_report.explicit_threshold(metric) is None


@pytest.mark.parametrize("raw", ["", "   ", "abc", "nan", "inf", "-inf"])
def test_blank_or_non_finite_values_are_not_configured(monkeypatch, unconfigured, raw):
    monkeypatch.setenv(ENV["q30_score"], raw)
    assert CONFIG.qc_report.explicit_threshold("q30_score") is None


def test_set_threshold_is_configured_at_call_time(monkeypatch, unconfigured):
    monkeypatch.setenv(ENV["mean_coverage_depth"], "25.5")
    assert CONFIG.qc_report.explicit_threshold("mean_coverage_depth") == 25.5


def test_placeholder_defaults_are_unchanged_for_display(unconfigured):
    # The PASS/WARNING display column keeps its documented placeholders; gating never consumes them.
    assert (
        CONFIG.qc_report.MEAN_COVERAGE_DEPTH_PASS_MIN,
        CONFIG.qc_report.BASES_AT_20X_PASS_MIN,
        CONFIG.qc_report.Q30_SCORE_PASS_MIN,
    ) == (30.0, 90.0, 85.0)


# ── evaluate_qc ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_measurements_with_no_configured_thresholds_are_unresolved_never_pass(unconfigured):
    qc = nr.evaluate_qc(GOOD)
    assert qc["overall"] == "not_assessed"
    assert qc["not_assessed"] == list(nr.QC_METRICS) and qc["failed"] == []
    for info in qc["metrics"].values():
        assert info["verdict"] == "not_assessed" and info["threshold"] is None and info["threshold_configured"] is False
        assert info["reason"] == "threshold_not_explicitly_configured"


def test_a_terrible_value_with_no_configured_threshold_is_not_judged_fail_either(unconfigured):
    qc = nr.evaluate_qc(dict(GOOD, mean_coverage_depth=found(0.1)))
    assert qc["overall"] == "not_assessed" and qc["failed"] == []


def test_partially_configured_only_judges_the_configured_metric(monkeypatch, unconfigured):
    monkeypatch.setenv(ENV["mean_coverage_depth"], "30")
    qc = nr.evaluate_qc(dict(GOOD, mean_coverage_depth=found(10.0)))
    assert qc["failed"] == ["mean_coverage_depth"] and qc["overall"] == "fail"
    assert qc["metrics"]["q30_score"]["verdict"] == "not_assessed"


def test_all_configured_and_met_passes_with_inclusive_boundary(configured):
    qc = nr.evaluate_qc({"mean_coverage_depth": found(30.0), "bases_at_20x": found(90.0), "q30_score": found(85.0)})
    assert qc["overall"] == "pass"


# ── qc_gate: the conservative rule ───────────────────────────────────────────────────────────────────────────────────


def test_gate_resolved_only_when_everything_measured_configured_met_and_lims_passed(configured):
    gate = nr.qc_gate(GOOD, lims_status_passed=True)
    assert gate["state"] == "resolved" and gate["reasons"] == []


def test_lims_passed_contradicted_by_a_measurement_is_blocked(configured):
    gate = nr.qc_gate(dict(GOOD, q30_score=found(50.0)), lims_status_passed=True)
    assert gate["state"] == "blocked"
    assert gate["reasons"][0] == "lims_passed_contradicted_by_measurement"
    assert "qc_metric_below_threshold:q30_score" in gate["reasons"]


def test_a_failing_metric_blocks_even_when_another_metric_is_missing(configured):
    qc = {"mean_coverage_depth": found(1.0), "q30_score": {"status": "error", "value": None, "reason": "x"}}
    assert nr.qc_gate(qc)["state"] == "blocked"


@pytest.mark.parametrize(
    "qc",
    [
        None,
        {},
        {k: {"status": "not_run", "value": None, "reason": "r"} for k in nr.QC_METRICS},
        {k: {"status": "error", "value": None, "reason": "r"} for k in nr.QC_METRICS},
        dict(GOOD, bases_at_20x={"status": "not_run", "value": None, "reason": "Kim never computes it"}),
        dict(GOOD, q30_score="garbage"),
        dict(GOOD, q30_score={"status": "found", "value": float("nan"), "reason": None}),
    ],
)
def test_missing_not_run_error_or_unverified_measurements_are_unresolved(configured, qc):
    gate = nr.qc_gate(qc)
    assert gate["state"] == "unresolved" and gate["reasons"]


def test_unconfigured_thresholds_are_unresolved_with_a_reason_per_metric(unconfigured):
    gate = nr.qc_gate(GOOD)
    assert gate["state"] == "unresolved"
    assert gate["reasons"] == [f"qc_threshold_not_configured:{m}" for m in nr.QC_METRICS]


def test_lims_not_passed_is_never_resolved(configured):
    gate = nr.qc_gate(GOOD, lims_status_passed=False)
    assert gate["state"] == "unresolved" and "lims_qc_not_passed" in gate["reasons"]


# ── the negative pathway consumes the gate ───────────────────────────────────────────────────────────────────────────


def _neg(qc, **kw):
    base = dict(
        input_vcf="x.vcf",
        assembly="GRCh38",
        assembly_note=None,
        vcf_samples=["S"],
        vcf_record_count=0,
        qc_metrics=qc,
        variant_caller_completed=True,
        pipeline_version="v",
    )
    base.update(kw)
    return nr.build_negative_result_document(**base)


def test_no_negative_report_when_thresholds_are_not_configured(unconfigured):
    doc = _neg(GOOD)
    assert doc["negative_result"]["outcome"] == nr.ANALYSIS_INCOMPLETE and doc["run_complete"] is False
    assert any(r.startswith("qc_not_assessed:") for r in doc["negative_result"]["reasons"])


def test_clean_negative_when_everything_is_established(configured):
    doc = _neg(GOOD)
    assert doc["negative_result"]["outcome"] == nr.NO_VARIANTS_IN_VALIDATED_SCOPE and doc["run_complete"] is True
    assert doc["review_status"] == "draft" and doc["reviewed_by"] is None


@pytest.mark.parametrize("attested", [None, False])
def test_not_attested_is_never_run_complete(configured, attested):
    doc = _neg(GOOD, variant_caller_completed=attested)
    assert doc["negative_result"]["outcome"] == nr.ANALYSIS_INCOMPLETE and doc["run_complete"] is False


def test_qc_failed_is_never_run_complete(configured):
    doc = _neg(dict(GOOD, mean_coverage_depth=found(1.0)))
    assert doc["negative_result"]["outcome"] == nr.QC_FAILED and doc["run_complete"] is False


def test_markdown_shows_not_configured_threshold(unconfigured):
    assert "not configured" in nr.render_markdown(_neg(GOOD))


# ── the reviewer-visible flag for the variant pathway ────────────────────────────────────────────────────────────────


def test_variant_pathway_gets_a_qc_unresolved_flag_but_no_block(unconfigured):
    doc = {"qc_assessment": nr.evaluate_qc(GOOD)}
    text = nr.qc_unresolved_caveat_text(doc)
    assert text and text.startswith("QC unresolved") and "placeholder" in text


def test_no_flag_when_qc_resolved_or_no_assessment(configured):
    assert nr.qc_unresolved_caveat_text({"qc_assessment": nr.evaluate_qc(GOOD)}) is None
    assert nr.qc_unresolved_caveat_text({}) is None


def test_flag_names_a_failing_metric(configured):
    text = nr.qc_unresolved_caveat_text({"qc_assessment": nr.evaluate_qc(dict(GOOD, q30_score=found(1.0)))})
    assert text and "q30_score" in text


def test_flag_reaches_the_markdown_report(unconfigured):
    from report.report_generator import ReportGenerator

    lines = ReportGenerator._render_reviewer_attention({"variants": [], "qc_assessment": nr.evaluate_qc(GOOD)})
    assert any("QC unresolved" in line for line in lines)


# ── signed negative document: hash and PDFs ──────────────────────────────────────────────────────────────────────────


def _signed(tmp_path, doc):
    from report import final_render_cli

    payload = {
        "document": doc,
        "overrides": [],
        "signer": {"full_name": "Dr Test", "registration_number": "R1", "hospital": "H"},
        "reviewed_at": "2026-01-01T00:00:00+00:00",
        "revision": {},
    }
    meta = final_render_cli.render(payload, str(tmp_path))
    return meta


def _pdf_text(path):
    from pypdf import PdfReader

    return " ".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)


def test_content_hash_covers_the_negative_statement(configured):
    doc = _neg(GOOD)
    doc["content_hash_version"] = 3
    before = compute_content_hash(doc)
    edited = copy.deepcopy(doc)
    edited["negative_result"]["limitations"] = []
    assert compute_content_hash(edited) != before
    assert compute_content_hash(doc) == before  # deterministic


def test_documents_without_a_negative_block_hash_as_before(configured):
    doc = {"variants": [], "assembly": "GRCh38", "content_hash_version": 3}
    with_block = dict(doc, negative_result={"outcome": "x"})
    assert compute_content_hash(doc) != compute_content_hash(with_block)
    legacy = dict(with_block, content_hash_version=2)
    assert compute_content_hash(legacy) == compute_content_hash(dict(doc, content_hash_version=2))


def test_final_render_of_a_negative_document_states_the_limits_in_both_pdfs(configured, tmp_path):
    meta = _signed(tmp_path, _neg(GOOD, input_vcf=str(tmp_path / "x.vcf")))
    assert len(meta["content_hash"]) == 64
    for name in ("full.pdf", "short.pdf"):
        text = _pdf_text(tmp_path / name).replace("\n", " ")
        assert "No variants were detected within the analysed scope" in text
        assert "not evidence that the person has no genetic condition" in text
        assert "no_variants_in_validated_scope" in text
    signed = (tmp_path / "signed_results.json").read_text()
    assert '"review_status": "reviewed"' in signed and '"negative_result"' in signed


def test_variant_run_pdf_carries_the_qc_unresolved_flag(unconfigured, tmp_path):
    doc = _neg(GOOD)
    doc.pop("negative_result")
    doc.pop("run_complete")
    doc["qc_assessment"] = nr.evaluate_qc(GOOD)
    _signed(tmp_path, doc)
    assert "QC unresolved" in _pdf_text(tmp_path / "full.pdf").replace("\n", " ")
    assert "QC unresolved" in _pdf_text(tmp_path / "short.pdf").replace("\n", " ")


# ── D1: bases_at_20x boundary and malformed-value matrix (threshold 90 here is TEST-ONLY, not an approved clinical value) ──


@pytest.mark.parametrize(
    "value, verdict",
    [
        (89.9999, "fail"),  # just below
        (90.0, "pass"),  # exactly at the threshold: inclusive
        (90.0001, "pass"),  # just above
        (0.0, "fail"),
        (100.0, "pass"),
    ],
)
def test_bases_at_20x_boundary_values(configured, value, verdict):
    qc = nr.evaluate_qc(dict(GOOD, bases_at_20x=found(value)))
    assert qc["metrics"]["bases_at_20x"]["verdict"] == verdict
    assert (nr.qc_gate(dict(GOOD, bases_at_20x=found(value)))["state"] == "resolved") is (verdict == "pass")


@pytest.mark.parametrize(
    "entry",
    [
        {"status": "found", "value": float("nan"), "reason": None},
        {"status": "found", "value": float("inf"), "reason": None},
        {"status": "found", "value": float("-inf"), "reason": None},
        {"status": "found", "value": True, "reason": None},  # a bool is not a measurement
        {"status": "found", "value": "99", "reason": None},  # a string is not a measurement
        {"status": "found", "value": None, "reason": None},
        {"status": "error", "value": 99.0, "reason": "samtools failed"},  # a number beside a failed status is never trusted
        {"status": "not_run", "value": 99.0, "reason": "x"},
        {"status": "unverified", "value": 99.0, "reason": "x"},
        {"status": "FOUND", "value": 99.0, "reason": None},  # status vocabulary is exact
        {"value": 99.0},  # no status at all
        [],
        "99",
        99.0,
    ],
)
def test_a_malformed_or_unverified_bases_at_20x_never_passes_and_is_never_assumed(configured, entry):
    qc = dict(GOOD, bases_at_20x=entry)
    judged = nr.evaluate_qc(qc)["metrics"]["bases_at_20x"]
    assert judged["verdict"] == "not_assessed" and judged["value"] is None
    gate = nr.qc_gate(qc)
    assert gate["state"] == "unresolved" and gate["reasons"]


def test_a_missing_bases_at_20x_key_fails_closed_even_when_the_other_two_pass(configured):
    qc = {k: v for k, v in GOOD.items() if k != "bases_at_20x"}
    gate = nr.qc_gate(qc)
    assert gate["state"] == "unresolved" and "qc_not_assessed:bases_at_20x" in gate["reasons"]


def test_bases_at_20x_below_threshold_blocks_and_outranks_a_missing_metric(configured):
    qc = {"bases_at_20x": found(10.0), "q30_score": {"status": "not_run", "value": None, "reason": "r"}}
    gate = nr.qc_gate(qc, lims_status_passed=True)
    assert gate["state"] == "blocked" and "qc_metric_below_threshold:bases_at_20x" in gate["reasons"]


def test_without_an_explicit_threshold_a_perfect_bases_at_20x_still_does_not_pass(unconfigured):
    judged = nr.evaluate_qc(dict(GOOD, bases_at_20x=found(100.0)))["metrics"]["bases_at_20x"]
    assert judged["verdict"] == "not_assessed" and judged["reason"] == "threshold_not_explicitly_configured"
    assert nr.qc_gate(GOOD)["state"] == "unresolved"
