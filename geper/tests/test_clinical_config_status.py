"""scripts/clinical_config_status.py reports what the clinical-configuration decisions resolve to, from the real config code, and
never claims an approval. The gate flag fails while any QC threshold is unset (fail closed)."""

import json
import os
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "clinical_config_status.py"
_NAMES = ("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "GEPER_QC_BASES_AT_20X_PASS_MIN", "GEPER_QC_Q30_SCORE_PASS_MIN")


def _run(env_extra, *flags):
    env = {k: v for k, v in os.environ.items() if k not in _NAMES}
    env.update(env_extra)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run([sys.executable, str(_SCRIPT), *flags], env=env, capture_output=True, text=True, timeout=120)
    return proc, (json.loads(proc.stdout) if proc.stdout.strip() else None)


def test_unconfigured_thresholds_are_reported_unconfigured_and_the_gate_fails():
    proc, doc = _run({}, "--require-configured")
    assert proc.returncode == 1
    d1 = doc["D1_qc_thresholds"]
    assert d1["configured"] is False and set(d1["explicit_values"].values()) == {None}  # never a placeholder default
    assert doc["decision_status"].startswith("needs_owner_approval")


def test_explicitly_configured_thresholds_are_reported_and_the_gate_passes():
    env = dict(zip(_NAMES, ("31", "91", "86")))
    proc, doc = _run(env, "--require-configured")
    assert proc.returncode == 0
    assert doc["D1_qc_thresholds"]["configured"] is True
    assert doc["D1_qc_thresholds"]["explicit_values"] == {"mean_coverage_depth": 31.0, "bases_at_20x": 91.0, "q30_score": 86.0}


def test_a_partial_configuration_is_not_configured():
    proc, doc = _run({_NAMES[0]: "30"}, "--require-configured")
    assert proc.returncode == 1 and doc["D1_qc_thresholds"]["configured"] is False
    assert doc["D1_qc_thresholds"]["explicit_values"]["mean_coverage_depth"] == 30.0


def test_a_non_numeric_threshold_stops_the_process_rather_than_being_guessed():
    proc, doc = _run({_NAMES[1]: "not-a-number"})
    assert proc.returncode != 0 and doc is None and "ValueError" in proc.stderr


def test_the_current_behaviours_the_register_documents_are_what_the_code_does():
    _proc, doc = _run({})
    assert doc["D4_reportable_classes"]["vus_only_run_is_negative"] is False
    assert "Uncertain Significance" in doc["D4_reportable_classes"]["reportable"]
    assert doc["D2_bases_at_20x"]["required_metrics"] == ["mean_coverage_depth", "bases_at_20x", "q30_score"]
    assert doc["D3_caller_completion_attestation"]["log_or_manifest_required"] is True
    assert doc["D3_caller_completion_attestation"]["signature_required"] is False  # signing is an open decision, not enforced
    assert doc["D5_below_threshold_vs_lims_passed"]["configurable"] is False
