"""Negative-result pathway: four distinct outcomes, never a clearance claim, malformed input still fail-closed."""

import gzip
import json

import pytest

from pipeline.vcf_parser import VCFParser, VCFParsingError
from report import negative_result as nr
from report.report_generator import ReportGenerator

# TEST-ONLY threshold configuration. These numbers are NOT approved clinical thresholds; they exist so the gating logic, which
# only judges against EXPLICITLY configured thresholds, can be exercised. Without them every metric is unresolved.
EXPLICIT_THRESHOLDS = {
    "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN": "30",
    "GEPER_QC_BASES_AT_20X_PASS_MIN": "90",
    "GEPER_QC_Q30_SCORE_PASS_MIN": "85",
}


@pytest.fixture(autouse=True)
def _explicit_thresholds(monkeypatch):
    for name, value in EXPLICIT_THRESHOLDS.items():
        monkeypatch.setenv(name, value)


GOOD_QC = {k: {"status": "found", "value": 1e9, "reason": None} for k in nr.QC_METRICS}
HEADER = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"


def _doc(**kw):
    base = dict(
        input_vcf="x.vcf",
        assembly="GRCh38",
        assembly_note=None,
        vcf_samples=["S1"],
        vcf_record_count=0,
        qc_metrics=GOOD_QC,
        variant_caller_completed=True,
        pipeline_version="v-test",
    )
    base.update(kw)
    return nr.build_negative_result_document(**base)


def _outcome(doc):
    return doc["negative_result"]["outcome"]


def test_valid_negative():
    doc = _doc()
    assert _outcome(doc) == nr.NO_VARIANTS_IN_VALIDATED_SCOPE
    a = doc["negative_result"]["analysis"]
    assert a["reference_build"] == "GRCh38" and a["pipeline_version"] == "v-test" and a["vcf_records_read"] == 0
    assert doc["negative_result"]["qc"]["overall"] == "pass"
    assert doc["review_status"] == "draft"


def test_qc_failed_below_threshold_is_not_a_negative():
    qc = dict(GOOD_QC, mean_coverage_depth={"status": "found", "value": 0.5, "reason": None})
    doc = _doc(qc_metrics=qc)
    assert _outcome(doc) == nr.QC_FAILED
    assert "qc_metric_below_threshold:mean_coverage_depth" in doc["negative_result"]["reasons"]


def test_qc_failure_outranks_incomplete_but_keeps_reasons():
    qc = dict(GOOD_QC, q30_score={"status": "found", "value": 0.0, "reason": None})
    doc = _doc(qc_metrics=qc, variant_caller_completed=None)
    assert _outcome(doc) == nr.QC_FAILED
    assert "variant_caller_completion_not_attested" in doc["negative_result"]["reasons"]


@pytest.mark.parametrize(
    "qc",
    [
        None,
        {},
        {k: {"status": "not_run", "value": None, "reason": "r"} for k in nr.QC_METRICS},
        {k: {"status": "error", "value": None, "reason": "r"} for k in nr.QC_METRICS},
        dict(GOOD_QC, bases_at_20x={"status": "found", "value": float("nan"), "reason": None}),
        dict(GOOD_QC, bases_at_20x={"status": "found", "value": True, "reason": None}),
        dict(GOOD_QC, bases_at_20x="garbage"),
    ],
)
def test_unmeasured_or_invalid_qc_is_incomplete_never_clean(qc):
    assert _outcome(_doc(qc_metrics=qc)) == nr.ANALYSIS_INCOMPLETE


@pytest.mark.parametrize("attested", [None, False])
def test_caller_not_attested_is_incomplete(attested):
    doc = _doc(variant_caller_completed=attested)
    assert _outcome(doc) == nr.ANALYSIS_INCOMPLETE
    assert doc["negative_result"]["analysis"]["variant_caller_completion_attested"] is False


def test_degraded_run_or_unanalysed_records_is_incomplete():
    assert _outcome(_doc(run_status={"status": "degraded", "reasons": ["variants_failed"]})) == nr.ANALYSIS_INCOMPLETE
    assert _outcome(_doc(records_not_analysed={"count": 3})) == nr.ANALYSIS_INCOMPLETE


def _variant(cls):
    return {"interpretation": {"acmg_evaluation": {"classification": cls}}}


def test_no_reportable_variants_vs_reportable():
    doc = _doc(vcf_record_count=2, variants=[_variant("Benign"), _variant("Likely Benign")])
    assert _outcome(doc) == nr.NO_REPORTABLE_VARIANTS
    with pytest.raises(ValueError):
        _doc(vcf_record_count=1, variants=[_variant("Pathogenic")])
    # a variant with no usable class is conservatively reportable
    with pytest.raises(ValueError):
        _doc(vcf_record_count=1, variants=[{"interpretation": {}}])


def test_every_outcome_carries_not_a_clearance_and_never_claims_health():
    docs = [
        _doc(),
        _doc(qc_metrics=None),
        _doc(qc_metrics=dict(GOOD_QC, q30_score={"status": "found", "value": 0, "reason": None})),
        _doc(vcf_record_count=1, variants=[_variant("Benign")]),
    ]
    assert {_outcome(d) for d in docs} == set(nr.OUTCOMES)
    for d in docs:
        md = nr.render_markdown(d)
        text = (md + json.dumps(d)).lower()
        assert "not evidence that the person has no genetic condition" in text
        for forbidden in ("no genetic condition detected", "healthy", "disease-free", "normal result", "ruled out"):
            assert forbidden not in text


def test_render_rejects_wrong_document():
    with pytest.raises(ValueError):
        nr.render_markdown({"report_type": "variant_report"})


def test_markdown_report_generator_shows_negative_block():
    md = ReportGenerator().generate(
        {**_doc(), "variants": [], "variant_count": 0, "generated_at": "2026-01-01T00:00:00+00:00"}
        | {"negative_result": _doc()["negative_result"]}
    )
    assert "No variants were detected within the analysed scope" in md


# --- fail-closed input: malformed VCFs never become a "negative" -----------------------------------------------------

def test_header_only_vcf_parses_to_zero_records(tmp_path):
    p = tmp_path / "empty.vcf"
    p.write_text(HEADER)
    assert list(VCFParser(str(p)).iter_variants()) == []


@pytest.mark.parametrize(
    "content",
    ["", "##fileformat=VCFv4.2\n", "chr1\t10\t.\tA\tG\t.\t.\t.\n", HEADER + "chr1\tNOTANINT\t.\tA\tG\t.\t.\t.\tGT\t0/1\n"],
)
def test_malformed_vcf_raises(tmp_path, content):
    p = tmp_path / "bad.vcf"
    p.write_text(content)
    with pytest.raises(VCFParsingError):
        list(VCFParser(str(p)).iter_variants())


def test_truncated_gzip_raises(tmp_path):
    raw = gzip.compress((HEADER + "chr1\t10\t.\tA\tG\t.\t.\t.\tGT\t0/1\n").encode())
    p = tmp_path / "t.vcf.gz"
    p.write_bytes(raw[: len(raw) // 2])
    with pytest.raises(VCFParsingError):
        list(VCFParser(str(p)).iter_variants())
