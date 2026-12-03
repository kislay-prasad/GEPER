# Negative-result reports

Code: `geper/report/negative_result.py`; wiring: `GeperPipeline(negative_result_report=True, variant_caller_completed=...)`.

## Four distinct outcomes

| Outcome | When | May say |
|---|---|---|
| `no_variants_in_validated_scope` | well-formed VCF, 0 records, caller completion attested, all 3 QC metrics measured and >= threshold | no variants detected in the analysed scope (never "no condition") |
| `no_reportable_variants` | records analysed, none Pathogenic / Likely Pathogenic / VUS | variants exist in the JSON; none met the reporting policy |
| `qc_failed` | any measured QC metric below its threshold | nothing: absence of calls is not interpretable |
| `analysis_incomplete` | QC absent/not_run/error/non-finite, caller completion not attested, engine degraded, or unanalysed VCF records | nothing |

A missing fact never produces a clean negative. QC failure outranks incomplete; reasons from both are recorded.
Every report carries the not-a-clearance statement, QC table, reference build, pipeline version, scope, limitations and provenance.

## Fail-closed behaviour (unchanged)

* Default `negative_result_report=False`: a zero-record VCF still aborts with `PipelineError` (and the clinical preflight still raises `vcf_no_variants`).
* Malformed input (no `#CHROM`, bad records, truncated gzip) raises in the parser in both modes and never becomes a negative.
* A plain VCF cannot prove the caller finished; completion must be attested by the caller (`variant_caller_completed=True`).

## Tests

`geper/tests/test_negative_result_reports.py` (23, pass on a light host): outcomes, QC thresholds, invalid/NaN/bool QC, attestation, degraded, no-reportable, forbidden wording, malformed/truncated input.
`geper/tests/test_negative_result_orchestrator.py` (4): through `GeperPipeline.run()`; **skipped on a host without the model stack** (`huggingface_hub`/torch missing here) -- not yet executed; must run in the full container/CI.

## Decisions for the product/clinical owner

1. Reportable classes (`REPORTABLE_CLASSES`: P, LP, VUS) and whether a VUS-only run is "negative".
2. QC thresholds are the existing placeholder values (`CONFIG.qc_report`); a clinically validated threshold set is needed before an outcome of `no_variants_in_validated_scope` is meaningful.
3. Whether the clinical platform should route zero-variant orders to this report instead of the `vcf_no_variants` exception (not changed here; needs the worker to pass the caller attestation).
4. Per-region callability is not assessed.
