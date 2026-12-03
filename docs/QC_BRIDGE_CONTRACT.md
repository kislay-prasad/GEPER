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

This closes the shape mismatch between the bridge's rich sidecar and the clinical worker's submission payload. It does not change Kim's QC calculations or the clinical pass thresholds.
