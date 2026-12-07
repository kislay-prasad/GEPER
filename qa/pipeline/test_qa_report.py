# ruff: noqa: F811, F401, F403, E402, E731, E741, PGH004, B018
"""QA areas 7 and 8 (logic level): report document integrity, negative-result report wording, sign-off guards.
Run (py3.12 venv): cd geper && GEPER_DEV_INSECURE=1 python -m pytest ../qa/pipeline/test_qa_report.py -c pytest.ini -p no:cacheprovider"""

import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "geper"))
from report import negative_result as nr
from report.models import compute_content_hash, verify_content_hash

THR = {
    "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN": "30",
    "GEPER_QC_BASES_AT_20X_PASS_MIN": "90",
    "GEPER_QC_Q30_SCORE_PASS_MIN": "85",
}


def QC(d=40, b=95, q=90):
    return {
        k: {"status": "found", "value": v}
        for k, v in zip(("mean_coverage_depth", "bases_at_20x", "q30_score"), (d, b, q))
    }


def doc(monkeypatch, qc=None, caller=True, thresholds=True, **kw):
    for k, v in THR.items():
        (monkeypatch.setenv if thresholds else lambda *a: monkeypatch.delenv(a[0], raising=False))(k, v)
    return nr.build_negative_result_document(
        input_vcf="x.vcf",
        assembly="GRCh38",
        assembly_note=None,
        vcf_samples=["S1"],
        vcf_record_count=0,
        qc_metrics=QC() if qc is None else qc,
        variant_caller_completed=caller,
        pipeline_version="qa",
        **kw,
    )


def outcome_of(d):
    return d.get("outcome") or d.get("negative_result", {}).get("outcome") or str(d)[:300]


def test_clean_negative_report_states_scope_and_not_a_clearance(monkeypatch):
    d = doc(monkeypatch)
    txt = nr.render_markdown(d).lower()
    assert "no_variants_in_validated_scope" in str(d)
    assert "not" in txt and ("clearance" in txt or "exclude" in txt), txt[:400]
    assert d.get("run_complete") is True


@pytest.mark.parametrize(
    "label,kw",
    [
        ("failed_qc", dict(qc=QC(d=3))),
        ("missing_qc", dict(qc={})),
        ("caller_not_attested", dict(caller=None)),
        ("no_thresholds", dict(thresholds=False)),
        ("degraded_run", dict(run_status={"status": "degraded", "reasons": ["model_missing"]})),
        ("unanalysed_records", dict(records_not_analysed={"total": 3})),
    ],
)
def test_incomplete_or_failed_analysis_is_never_a_recordable_negative(monkeypatch, label, kw):
    d = doc(monkeypatch, **kw)
    assert d.get("run_complete") is False, (label, str(d)[:300])
    assert "no_variants_in_validated_scope" not in str(d.get("outcome", "")) + str(
        d.get("negative_result", {}).get("outcome", "")
    )


def test_incomplete_document_text_does_not_imply_negative(monkeypatch):
    txt = nr.render_markdown(doc(monkeypatch, caller=None)).lower()
    assert "no variants detected" not in txt.replace("not ", "")[:0] + txt or "incomplete" in txt


CONTENT = {
    "variants": [
        {
            "variant": {"chrom": "1", "pos": 5, "ref": "A", "alt": "G"},
            "interpretation_result": {"gene_symbol": "BRCA1", "acmg_classification": "Pathogenic"},
            "candidate_interpretation": {
                "acmg_classification": {"classification": "Pathogenic", "triggered_criteria": []}
            },
        }
    ],
    "content_hash_version": 1,
}


def test_content_hash_is_deterministic_and_detects_tampering():
    h = compute_content_hash(CONTENT)
    assert h == compute_content_hash(copy.deepcopy(CONTENT)) and len(h) == 64
    assert verify_content_hash(CONTENT, h)
    t = copy.deepcopy(CONTENT)
    t["variants"][0]["interpretation_result"]["acmg_classification"] = "Benign"
    assert not verify_content_hash(t, h), "reclassification after approval not detected"
    t2 = copy.deepcopy(CONTENT)
    t2["variants"][0]["candidate_interpretation"]["acmg_classification"]["classification"] = "Benign"
    assert not verify_content_hash(t2, h), "candidate reclassification after approval not detected"
    t3 = copy.deepcopy(CONTENT)
    t3["variants"][0]["variant"]["pos"] = 6
    assert not verify_content_hash(t3, h), "variant coordinate change not detected"


def test_hash_ignores_workflow_state_only():
    h = compute_content_hash(CONTENT)
    w = copy.deepcopy(CONTENT)
    w["review_status"] = "approved"
    w["generated_at"] = "2030-01-01"
    assert compute_content_hash(w) == h


@pytest.mark.parametrize("bad", [None, "", "0" * 64, "zz", 123])
def test_wrong_or_missing_stored_hash_never_verifies(bad):
    assert not verify_content_hash(CONTENT, bad)


def test_unknown_hash_version_fails_closed():
    d = copy.deepcopy(CONTENT)
    d["content_hash_version"] = 99
    assert not verify_content_hash(d, "0" * 64)


def test_signoff_refuses_unattributed_or_incomplete_run():
    from review import signoff
    from utils.exceptions import SignoffError

    problems = signoff.structural_completeness_problems({"variants": [], "vcf_samples": []})
    assert problems, "an empty run with no sample must not be sign-off-able"
    assert any("sample" in str(p) for p in problems)
