"""D3: P/LP, VUS, unclassified and benign are distinct; a VUS is never a negative; the disclosure is explicit.

The wording asserted here is an ENGINEERING DRAFT (WORDING_STATUS); clinical owners approve the real wording
(docs/CLINICAL_CONFIGURATION_DECISIONS.md). These tests pin behaviour: which category, what is disclosed, what is refused."""

import copy


from api.submission_worker import validate_engine_output
from report import findings_classification as fc
from report import negative_result as nr
from report.models import compute_content_hash


def var(cls, pos=100, gene="BRCA1"):
    interp = {"gene": gene}
    if cls is not None:
        interp["acmg_evaluation"] = {"classification": cls}
    return {"variant": {"chrom": "chr17", "pos": pos, "ref": "A", "alt": "G"}, "interpretation": interp}


P, LP, V, B, LB = (var(c, i) for i, c in enumerate(("Pathogenic", "Likely Pathogenic", "Uncertain Significance", "Benign", "Likely Benign"), 1))
OK_QC = {"overall": "pass"}


def category(variants, **kw):
    return fc.classify_findings(variants, **kw)["category"]


# ── the seven required cases ─────────────────────────────────────────────────────────────────────────────────────────

def test_pathogenic_and_likely_pathogenic_are_reported_as_such():
    block = fc.classify_findings([P, LP], qc_assessment=OK_QC)
    assert block["category"] == fc.CATEGORY_PLP and block["counts"][fc.CATEGORY_PLP] == 2
    assert block["negative_eligible"] is False


def test_vus_only_is_never_a_negative_and_names_the_vus():
    block = fc.classify_findings([V, B], qc_assessment=OK_QC)
    assert block["category"] == fc.CATEGORY_VUS_ONLY and block["negative_eligible"] is False
    assert block["counts"][fc.CATEGORY_PLP] == 0 and block["counts"]["uncertain_significance"] == 1
    assert "No pathogenic or likely pathogenic variant was identified" in block["statement"]
    assert "NOT a negative result" in block["statement"] and "does not rule out" in block["statement"]
    assert block["vus_variants"] == [{"locus": "chr17:3 A>G", "gene": "BRCA1", "classification": "Uncertain Significance"}]


def test_mixed_keeps_plp_and_vus_separate():
    block = fc.classify_findings([P, V, V], qc_assessment=OK_QC)
    assert block["category"] == fc.CATEGORY_MIXED
    assert block["counts"][fc.CATEGORY_PLP] == 1 and block["counts"]["uncertain_significance"] == 2
    assert "reported separately" in block["statement"] and "not diagnostic" in block["statement"]


def test_no_findings_and_only_benign_are_the_only_negative_eligible_categories():
    assert category([], qc_assessment=OK_QC) == fc.CATEGORY_NO_FINDINGS
    assert category([B, LB], qc_assessment=OK_QC) == fc.CATEGORY_NO_REPORTABLE
    for variants in ([P], [V], [P, V], [var(None)]):
        assert fc.classify_findings(variants, qc_assessment=OK_QC)["negative_eligible"] is False


def test_insufficient_evidence_is_never_benign_and_never_negative():
    block = fc.classify_findings([var(None), B], qc_assessment=OK_QC)
    assert block["category"] == fc.CATEGORY_INSUFFICIENT and block["counts"]["unclassified"] == 1
    assert "not evidence that a variant is benign" in block["statement"] and "NOT a negative result" in block["statement"]
    assert fc.classify_findings([var("A made-up class")])["counts"]["unclassified"] == 1  # unknown class: not benign, not dropped


def test_incomplete_analysis_outranks_what_was_found():
    degraded = {"status": "degraded", "reasons": ["source_offline"]}
    assert category([], run_status=degraded) == fc.CATEGORY_INCOMPLETE  # an empty list proves nothing when the run is degraded
    assert category([B], run_status=degraded) == fc.CATEGORY_INCOMPLETE
    assert category([], negative_outcome="analysis_incomplete") == fc.CATEGORY_INCOMPLETE
    assert "No statement can be made about the absence" in fc.classify_findings([], run_status=degraded)["statement"]


def test_failed_qc_outranks_everything():
    failed = {"overall": "fail", "failed": ["bases_at_20x"]}
    for variants in ([], [B], [V], [P]):
        assert category(variants, qc_assessment=failed) == fc.CATEGORY_QC_FAILED
    assert category([], negative_outcome="qc_failed") == fc.CATEGORY_QC_FAILED
    assert "not a result" in fc.classify_findings([], qc_assessment=failed)["statement"]


# ── disclosure, wording, hash, worker ────────────────────────────────────────────────────────────────────────────────

def doc_for(variants, **kw):
    return {"findings_classification": fc.classify_findings(variants, **kw)}


def test_disclosure_names_the_vus_for_vus_only_and_mixed_and_is_silent_for_plain_plp():
    text = fc.findings_disclosure_text(doc_for([V], qc_assessment=OK_QC))
    assert "vus_only" in text and "BRCA1 chr17:3 A>G" in text and "NOT a negative result" in text
    assert "mixed_pathogenic_and_vus" in fc.findings_disclosure_text(doc_for([P, V], qc_assessment=OK_QC))
    assert fc.findings_disclosure_text(doc_for([P], qc_assessment=OK_QC)) is None
    assert fc.findings_disclosure_text({}) is None  # an older document without the block: unchanged
    assert fc.findings_disclosure_text(doc_for([], qc_assessment=OK_QC)) is None  # the negative-result block speaks there


def test_statement_never_implies_a_condition_is_ruled_out():
    for variants, kw in (([V], {}), ([P, V], {}), ([var(None)], {}), ([], {"run_status": {"status": "degraded"}})):
        statement = fc.classify_findings(variants, qc_assessment=OK_QC, **kw)["statement"].lower()
        assert "ruled out" not in statement.replace("does not rule out", "").replace("not rule out", "")
        assert "no genetic condition" not in statement and "cleared" not in statement and "healthy" not in statement


def test_wording_is_marked_as_an_unapproved_engineering_draft():
    assert fc.classify_findings([V])["wording_status"] == "engineering_draft_pending_clinical_owner_approval"


def test_the_classification_is_covered_by_the_content_hash_so_editing_it_after_signoff_is_detected():
    base = {"variants": [], "assembly": "GRCh38", "content_hash_version": 3, **doc_for([V], qc_assessment=OK_QC)}
    edited = copy.deepcopy(base)
    edited["findings_classification"]["statement"] = "Nothing of concern was found."
    assert compute_content_hash(base) != compute_content_hash(edited)
    assert compute_content_hash({k: v for k, v in base.items() if k != "findings_classification"})  # absent: hashes as before


def test_the_negative_document_carries_a_classification_and_a_vus_makes_the_worker_refuse_a_negative(tmp_path):
    vcf = tmp_path / "x.vcf"
    vcf.write_text("")
    doc = nr.build_negative_result_document(
        input_vcf=str(vcf), assembly="GRCh38", assembly_note=None, vcf_samples=["S"], vcf_record_count=1,
        qc_metrics=None, variant_caller_completed=True, pipeline_version="t", variants=[V],
    )
    assert doc["findings_classification"]["category"] in (fc.CATEGORY_QC_FAILED, fc.CATEGORY_INCOMPLETE, fc.CATEGORY_VUS_ONLY)
    # a document that CLAIMS an established negative while listing a VUS is refused, whatever the block says
    forged = {
        "run_complete": True, "run_status": None, "variants": [V], "variant_count": 1, "review_status": "draft",
        "reviewed_by": None, "reviewed_at": None, "input_vcf_absolute_path": str(vcf),
        "negative_result": {"outcome": nr.NO_REPORTABLE_VARIANTS, "analysis": {"variant_caller_completion_attested": True}},
    }
    assert "negative_result_contradicts_findings" in validate_engine_output(forged, str(vcf))
    clean = dict(forged, variants=[B], variant_count=1)
    assert "negative_result_contradicts_findings" not in validate_engine_output(clean, str(vcf))
