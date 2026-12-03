"""Negative-result reporting: what a run that produced no reportable finding may and may not say.

A run with no findings is not one thing. Four situations look identical in a naive "0 variants" output, and only one of them is a
negative result:

* ``no_variants_in_validated_scope`` -- the VCF was read to its end, contains no variant records, the upstream variant caller is
  attested as having completed, and every run-level QC metric was measured and met its threshold.
* ``qc_failed`` -- at least one measured QC metric is below its threshold. With insufficient coverage/quality, absence of a
  variant is not informative, so no negative statement is made.
* ``analysis_incomplete`` -- the run cannot support a negative statement for another reason: QC not measured or errored, the
  upstream caller's completion not attested, the engine degraded, or records the parser could not analyse.
* ``no_reportable_variants`` -- variant records were analysed, none reached a class this report treats as reportable.

Malformed input (no ``#CHROM`` header, truncated gzip, bad records) never reaches this module: the VCF parser raises and the run
stays fail-closed.

Whatever the outcome, the report never states that the person has no genetic condition: a negative result is bounded by the
assay, the callable regions, the reference build, the variant classes the pipeline evaluates, and the evidence available at the
time. Classification of an outcome is deterministic and recorded with its reason codes; nothing is inferred when a fact is
missing -- a missing fact moves the outcome towards ``analysis_incomplete``, never towards a clean negative.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional

REPORT_TYPE = "negative_result"
SCHEMA_VERSION = "geper-negative-result/1"

NO_VARIANTS_IN_VALIDATED_SCOPE = "no_variants_in_validated_scope"
NO_REPORTABLE_VARIANTS = "no_reportable_variants"
QC_FAILED = "qc_failed"
ANALYSIS_INCOMPLETE = "analysis_incomplete"

OUTCOMES = (NO_VARIANTS_IN_VALIDATED_SCOPE, NO_REPORTABLE_VARIANTS, QC_FAILED, ANALYSIS_INCOMPLETE)

# ACMG classes this report treats as reportable. A product/clinical-owner decision (documented in
# docs/NEGATIVE_RESULT_REPORTS.md); conservative default: everything that is not Benign / Likely Benign.
REPORTABLE_CLASSES = frozenset({"Pathogenic", "Likely Pathogenic", "Uncertain Significance"})

QC_METRICS = ("mean_coverage_depth", "bases_at_20x", "q30_score")

HEADLINES = {
    NO_VARIANTS_IN_VALIDATED_SCOPE: "No variants were detected within the analysed scope",
    NO_REPORTABLE_VARIANTS: "Variants were analysed; none met the criteria for reporting",
    QC_FAILED: "Sequencing quality control did not pass -- no negative statement can be made",
    ANALYSIS_INCOMPLETE: "The analysis is incomplete -- no negative statement can be made",
}

# Said on every negative-result report, whatever the outcome.
NOT_A_CLEARANCE = (
    "This is not evidence that the person has no genetic condition. A negative finding is limited to the assay, the regions "
    "adequately covered, the reference build, the variant types this pipeline evaluates and the knowledge available at the "
    "time of analysis. Variants outside that scope (structural variants, repeat expansions, deep-intronic or regulatory "
    "variants, low-level mosaicism, regions with insufficient coverage) are not excluded. Clinical correlation and review by "
    "a qualified professional are required."
)

_OUTCOME_LIMITATIONS = {
    NO_VARIANTS_IN_VALIDATED_SCOPE: [
        "Absence of a variant call is only informative where coverage and quality supported a call; per-region callability was not assessed by this report.",
    ],
    NO_REPORTABLE_VARIANTS: [
        "The reporting threshold is a configurable policy; variants below it exist in the machine-readable results and were not reported.",
    ],
    QC_FAILED: [
        "A QC failure means the data may be too sparse or too low-quality to detect variants; the absence of calls is not interpretable.",
    ],
    ANALYSIS_INCOMPLETE: [
        "The reasons listed above prevent any statement about the presence or absence of variants.",
    ],
}


def _threshold(metric: str) -> float:
    from config import CONFIG

    return {
        "mean_coverage_depth": CONFIG.qc_report.MEAN_COVERAGE_DEPTH_PASS_MIN,
        "bases_at_20x": CONFIG.qc_report.BASES_AT_20X_PASS_MIN,
        "q30_score": CONFIG.qc_report.Q30_SCORE_PASS_MIN,
    }[metric]


def evaluate_qc(qc_metrics: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Judge run-level QC. `qc_metrics` is the normalised ``{metric: {status, value, reason}}`` document (None = not supplied).

    ``overall``: ``"pass"`` (all three found and >= threshold), ``"fail"`` (any found metric below threshold),
    ``"not_assessed"`` (otherwise: absent, not_run, error, non-numeric). A failing metric outranks a missing one.
    """
    per_metric: Dict[str, Dict[str, Any]] = {}
    failed: List[str] = []
    unassessed: List[str] = []
    for key in QC_METRICS:
        entry = (qc_metrics or {}).get(key) if isinstance(qc_metrics, Mapping) else None
        threshold = _threshold(key)
        if not isinstance(entry, Mapping):
            per_metric[key] = {"status": "not_supplied", "value": None, "threshold": threshold, "verdict": "not_assessed"}
            unassessed.append(key)
            continue
        status = entry.get("status")
        value = entry.get("value")
        usable = (
            status == "found"
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and value == value  # not NaN
            and value not in (float("inf"), float("-inf"))
        )
        if not usable:
            per_metric[key] = {
                "status": status if isinstance(status, str) else "invalid",
                "value": None,
                "threshold": threshold,
                "verdict": "not_assessed",
                "reason": entry.get("reason"),
            }
            unassessed.append(key)
            continue
        verdict = "pass" if value >= threshold else "fail"
        per_metric[key] = {"status": "found", "value": float(value), "threshold": threshold, "verdict": verdict}
        if verdict == "fail":
            failed.append(key)
    overall = "fail" if failed else ("not_assessed" if unassessed else "pass")
    return {"overall": overall, "failed": failed, "not_assessed": unassessed, "metrics": per_metric}


def classify_outcome(
    *,
    vcf_record_count: int,
    qc: Mapping[str, Any],
    variant_caller_completed: Optional[bool],
    run_status: Optional[Mapping[str, Any]] = None,
    records_not_analysed: Optional[Mapping[str, Any]] = None,
    reportable_count: int = 0,
) -> Dict[str, Any]:
    """Deterministic outcome and its reason codes. Any unknown fact pushes towards ``analysis_incomplete``/``qc_failed``."""
    reasons: List[str] = []
    if qc.get("overall") == "fail":
        reasons.extend(f"qc_metric_below_threshold:{m}" for m in qc.get("failed", []))
    incomplete: List[str] = []
    if qc.get("overall") == "not_assessed":
        incomplete.extend(f"qc_not_assessed:{m}" for m in qc.get("not_assessed", []))
    if variant_caller_completed is not True:
        incomplete.append("variant_caller_completion_not_attested")
    if isinstance(run_status, Mapping) and run_status.get("status") == "degraded":
        incomplete.extend(f"run_degraded:{r}" for r in (run_status.get("reasons") or ["unspecified"]))
    if isinstance(records_not_analysed, Mapping) and records_not_analysed:
        incomplete.append("vcf_records_not_analysed")
    if vcf_record_count < 0 or not isinstance(vcf_record_count, int):
        incomplete.append("record_count_invalid")

    if qc.get("overall") == "fail":
        outcome = QC_FAILED
        reasons.extend(incomplete)
    elif incomplete:
        outcome = ANALYSIS_INCOMPLETE
        reasons = incomplete
    elif vcf_record_count == 0:
        outcome = NO_VARIANTS_IN_VALIDATED_SCOPE
    elif reportable_count == 0:
        outcome = NO_REPORTABLE_VARIANTS
    else:
        raise ValueError("classify_outcome called for a run that has reportable variants; no negative report applies.")
    return {"outcome": outcome, "reasons": reasons}


def reportable_variant_count(variants: Iterable[Mapping[str, Any]]) -> int:
    """Variants whose ACMG class is in REPORTABLE_CLASSES. A variant with no usable class counts as reportable (fail-safe)."""
    count = 0
    for variant in variants:
        interp = variant.get("interpretation") if isinstance(variant, Mapping) else None
        acmg = interp.get("acmg_evaluation") if isinstance(interp, Mapping) else None
        cls = acmg.get("classification") if isinstance(acmg, Mapping) else None
        if cls is None or cls in REPORTABLE_CLASSES:
            count += 1
    return count


def build_negative_result_document(
    *,
    input_vcf: str,
    assembly: Optional[str],
    assembly_note: Optional[str],
    vcf_samples: List[str],
    vcf_record_count: int,
    qc_metrics: Optional[Mapping[str, Any]],
    variant_caller_completed: Optional[bool],
    pipeline_version: Optional[str],
    analysis_scope: Optional[str] = None,
    run_status: Optional[Mapping[str, Any]] = None,
    records_not_analysed: Optional[Mapping[str, Any]] = None,
    variants: Optional[List[Mapping[str, Any]]] = None,
    provenance: Optional[List[Any]] = None,
    run_fingerprint: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """The JSON document for a run with no reportable finding. Never claims more than the facts passed in support."""
    variants = list(variants or [])
    qc = evaluate_qc(qc_metrics)
    verdict = classify_outcome(
        vcf_record_count=vcf_record_count,
        qc=qc,
        variant_caller_completed=variant_caller_completed,
        run_status=run_status,
        records_not_analysed=records_not_analysed,
        reportable_count=reportable_variant_count(variants),
    )
    outcome = verdict["outcome"]
    limitations = [NOT_A_CLEARANCE] + _OUTCOME_LIMITATIONS[outcome]
    return {
        "report_type": REPORT_TYPE,
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_vcf": input_vcf,
        "vcf_samples": list(vcf_samples or []),
        "assembly": assembly,
        "assembly_note": assembly_note,
        "variant_count": len(variants),
        "variants": variants,
        "negative_result": {
            "outcome": outcome,
            "headline": HEADLINES[outcome],
            "reasons": verdict["reasons"],
            "clearance_statement": NOT_A_CLEARANCE,
            "limitations": limitations,
            "analysis": {
                "scope": analysis_scope
                or "Variant records present in the supplied VCF; regions without coverage are not distinguished from regions without variants.",
                "vcf_records_read": vcf_record_count,
                "variant_caller_completion_attested": variant_caller_completed is True,
                "reference_build": assembly or assembly_note or "not specified",
                "pipeline_version": pipeline_version,
            },
            "qc": qc,
        },
        "run_status": dict(run_status) if isinstance(run_status, Mapping) else None,
        "vcf_records_not_analysed": dict(records_not_analysed) if isinstance(records_not_analysed, Mapping) else None,
        "provenance": list(provenance or []),
        "run_fingerprint": dict(run_fingerprint) if isinstance(run_fingerprint, Mapping) else None,
        "review_status": "draft",
        "reviewed_by": None,
        "reviewed_at": None,
    }


def render_markdown(document: Mapping[str, Any]) -> str:
    """Human-readable report for a negative-result document. Always carries the not-a-clearance statement."""
    if document.get("report_type") != REPORT_TYPE or not isinstance(document.get("negative_result"), Mapping):
        raise ValueError("not a negative-result document")
    neg = document["negative_result"]
    analysis = neg["analysis"]
    lines = [
        "# Genomic Analysis Report -- Negative Result",
        "",
        "> DRAFT -- requires qualified human review and sign-off. Not for clinical use until reviewed.",
        "",
        f"## {neg['headline']}",
        "",
        f"**Outcome code:** `{neg['outcome']}`",
        f"**Input VCF:** `{document.get('input_vcf')}`",
        f"**Samples:** {', '.join(document.get('vcf_samples') or []) or 'not stated'}",
        f"**Reference build:** {analysis['reference_build']}",
        f"**Pipeline version:** {analysis['pipeline_version'] or 'not recorded'}",
        f"**VCF records read:** {analysis['vcf_records_read']}",
        f"**Variant caller completion attested:** {'yes' if analysis['variant_caller_completion_attested'] else 'NO'}",
        f"**Analysis scope:** {analysis['scope']}",
        "",
    ]
    if neg["reasons"]:
        lines += ["### Reasons", ""] + [f"- `{r}`" for r in neg["reasons"]] + [""]
    lines += ["### Quality control", "", f"Overall: **{neg['qc']['overall']}**", ""]
    lines += ["| Metric | Status | Value | Threshold | Verdict |", "|---|---|---|---|---|"]
    for key, m in neg["qc"]["metrics"].items():
        value = "n/a" if m["value"] is None else m["value"]
        lines.append(f"| {key} | {m['status']} | {value} | {m['threshold']} | {m['verdict']} |")
    lines += ["", "### Limitations", ""] + [f"- {item}" for item in neg["limitations"]] + [""]
    prov = document.get("provenance") or []
    lines += ["### Provenance", "", f"{len(prov)} data-source record(s) captured in the JSON document.", ""]
    return "\n".join(lines)
