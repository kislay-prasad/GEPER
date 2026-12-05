# QC bridge contract

## Canonical payload

The Kim-to-GEPER bridge emits one entry per recognized metric. The clinical submission API accepts this same shape:

```json
{
  "mean_coverage_depth": {
    "status": "found",
    "value": 42.5,
    "reason": null
  },
  "q30_score": {
    "status": "error",
    "value": null,
    "reason": "Kim QC stage did not complete"
  },
  "bases_at_20x": {
    "status": "not_run",
    "value": null,
    "reason": "No upstream computation is available"
  }
}
```

Allowed metric names are the report's recognized QC metrics: `mean_coverage_depth`, `bases_at_20x`, and `q30_score`.

Allowed states:
- `found`: requires a real numeric `value`; `reason` is a string or null.
- `error`: requires `value: null`; preserves the failure reason.
- `not_run`: requires `value: null`; preserves why the metric was not computed.

A non-found state must never carry a numeric value. It cannot be treated as a measurement or compared against a pass threshold.

## Compatibility

The API continues accepting the legacy flat numeric form, for example `{"mean_coverage_depth": 42.5}`, and normalizes it to `found`. Unknown metric names are rejected; names such as `depth` are not guessed or aliased.

## Boundary and tests

The normalization/validation boundary is `geper/api/submission_worker.py::_qc_metrics_validated`. The request model already accepts structured JSON, so no API schema widening is needed. Contract tests live in `geper/api/tests/test_qc_metrics_contract.py`.

This closes the shape mismatch between the bridge's rich sidecar and the clinical worker's submission payload. It does not change the clinical pass thresholds.

**Gating uses explicitly configured thresholds only.** A threshold counts only when its `GEPER_QC_*_PASS_MIN` variable is set; the
built-in numbers are unapproved placeholders for display. A metric with no configured threshold is unresolved, never passed or failed
(`report/negative_result.py::evaluate_qc` / `qc_gate`; table of required approvals in `docs/NEGATIVE_RESULT_REPORTS.md`).

## `bases_at_20x`: how Kim measures it

Why it used to be `not_run`: nothing in Kim computed coverage *breadth* (the `samtools coverage` "coverage" column is the fraction of
positions with depth > 0, a different question), so the bridge always wrote `not_run` and every Kim-only run ended `analysis_incomplete`.
The alignment stage now measures it from the final (duplicate-marked) BAM: `kim_pipeline/pipeline/alignment/coverage_breadth.py`, recorded
in the checkpoint as `alignment.metrics.coverage_breadth` and translated by `bridge/combined_pipeline.py::_bases_at_20x_from_checkpoint`.

| Item | Definition |
|---|---|
| Unit | percent, 0-100 (same scale as `q30_score`), **floored** to 4 decimals so rounding can never lift a value over a threshold it did not reach |
| Numerator | target positions with depth >= 20 |
| Denominator | target positions. Default target: every non-N base of every contig of the reference FASTA. With a target BED (`alignment.coverage_breadth.target_bed`): the merged union of its intervals (validated against the reference; overlaps counted once; N inside a design is not removed) |
| Depth | `samtools depth -s -G 0x704 -q <min_baseq> -Q <min_mapq>`: unmapped, secondary, QC-fail and duplicate reads excluded; read-pair overlap counted once; base/mapping-quality floors default 20/20 (the floors Kim's FreeBayes stage uses; configuration, not an approved clinical definition) |
| Reference | the BAM header (@SQ names and lengths) must equal the reference FASTA's contigs; otherwise the computation refuses (error) |
| Failure | any failure is recorded as `{"status": "error", "reason": ...}` in the checkpoint; the metric is then `error` and the QC gate keeps it unresolved |

Bridge translation (never infers a value from `mean_depth` or any other field):

| Checkpoint | Sidecar entry |
|---|---|
| alignment stage not completed | `error` |
| no `coverage_breadth` record (older checkpoint, or the stage did not attempt it) | `not_run` |
| record with `status != found`, non-finite / non-numeric / boolean value, value outside 0-100, or `min_depth != 20` | `error` |
| valid record | `found`, value as recorded |

Tests: `kim_pipeline/tests/test_coverage_breadth.py` (values checked against an independent in-Python computation from the known read
layout; overlap counted once, duplicates, base quality, target BED with merged overlaps, N masking, reference mismatch, missing/corrupt
inputs, failure recorded as error), `bridge/tests/test_bridge.py` (translation: valid, below any threshold, 12 malformed/failed variants),
`bridge/tests/test_e2e_real_components.py` (measured 91.5 equals the independent figure; a measured value below a configured threshold
blocks the negative). A value below a configured threshold is reported as measured and blocks via the gate; no threshold is built in.
