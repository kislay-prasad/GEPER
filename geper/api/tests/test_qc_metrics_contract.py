"""Contract tests for the Kim -> GEPER clinical QC boundary."""

import pytest

from api.submission_worker import _qc_metrics_validated


def test_accepts_bridge_rich_qc_records_without_losing_state_or_reason():
    payload = {
        "mean_coverage_depth": {"status": "found", "value": 42.5, "reason": None},
        "q30_score": {"status": "error", "value": None, "reason": "QC stage failed"},
        "bases_at_20x": {"status": "not_run", "value": None, "reason": "Not computed upstream"},
    }

    assert _qc_metrics_validated(payload) == {
        "mean_coverage_depth": {"status": "found", "value": 42.5, "reason": None},
        "q30_score": {"status": "error", "value": None, "reason": "QC stage failed"},
        "bases_at_20x": {"status": "not_run", "value": None, "reason": "Not computed upstream"},
    }


def test_keeps_legacy_flat_numeric_payload_compatible():
    assert _qc_metrics_validated({"mean_coverage_depth": 45.2}) == {
        "mean_coverage_depth": {"status": "found", "value": 45.2, "reason": None}
    }


@pytest.mark.parametrize(
    "entry",
    [
        {"status": "found", "value": None, "reason": "missing value"},
        {"status": "found", "value": True, "reason": None},
        {"status": "error", "value": 12.0, "reason": "must not retain a value"},
        {"status": "unknown", "value": None, "reason": "bad status"},
        {"status": "not_run", "value": None, "reason": 123},
        {"status": "found", "value": 1.0, "reason": None, "extra": "no"},
    ],
)
def test_rejects_malformed_rich_qc_records(entry):
    with pytest.raises(ValueError, match="qc_metrics"):
        _qc_metrics_validated({"q30_score": entry})


def test_rejects_unknown_metric_names_without_guessing_aliases():
    with pytest.raises(ValueError, match="unrecognized"):
        _qc_metrics_validated({"depth": 50})
