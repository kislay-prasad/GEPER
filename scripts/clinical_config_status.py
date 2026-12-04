#!/usr/bin/env python3
"""
scripts/clinical_config_status.py
─────────────────────────────────
Prints what the clinical-configuration decisions (docs/CLINICAL_CONFIGURATION_DECISIONS.md) currently resolve to in THIS
environment, read from the real configuration code. It decides nothing and approves nothing: the repository holds no record of a
clinical owner's approval, so every decision is reported `needs_owner_approval`. `configured` only says whether a value was set
explicitly (and so whether the fail-closed default is still in force).

  python scripts/clinical_config_status.py            # JSON on stdout, exit 0
  python scripts/clinical_config_status.py --require-configured
        # exit 1 while any of the three QC thresholds is unset: a deployment gate, not an approval
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(_ROOT / "geper"), str(_ROOT)]


def status() -> dict:
    from config import CONFIG
    from report import negative_result as nr

    thresholds = {m: CONFIG.qc_report.explicit_threshold(m) for m in nr.QC_METRICS}
    return {
        "decision_status": "needs_owner_approval (no approval is recorded in this repository)",
        "D1_qc_thresholds": {
            "env": dict(CONFIG.qc_report._EXPLICIT_ENV),
            "explicit_values": thresholds,
            "configured": all(v is not None for v in thresholds.values()),
            "behaviour_while_unset": "metric is UNRESOLVED; no negative report, variants show 'QC unresolved'; the display placeholders never gate",
        },
        "D2_bases_at_20x": {
            "required_metrics": list(nr.QC_METRICS),
            "behaviour": "all three must be measured ('found') and meet their configured minimum; no alternative metric is accepted",
            "measured_by": "kim_pipeline/pipeline/alignment/coverage_breadth.py (percent of non-N reference bases, or a target BED, at depth >= 20)",
        },
        "D3_caller_completion_attestation": {
            "behaviour": "a validated, versioned caller manifest (geper-caller-manifest/1) is required for the negative pathway; a "
            "self-declared boolean is refused. Kim writes it after the VCF is final; the bridge, the engine and the worker validate it",
            "log_or_manifest_required": True,
            "signature_required": False,
            "signature_decision": "open (compliance/security): GEPER_CALLER_MANIFEST_HMAC_KEY enables it",
        },
        "D4_reportable_classes": {
            "reportable": sorted(nr.REPORTABLE_CLASSES),
            "vus_only_run_is_negative": "Uncertain Significance" not in nr.REPORTABLE_CLASSES,
        },
        "D5_below_threshold_vs_lims_passed": {
            "behaviour": "a measurement below a configured threshold blocks both pathways even when the LIMS QC status is 'passed'",
            "configurable": False,
        },
        "D6_portal_report_read_auditing": {
            "staff_report_reads": "audited (success and denied)",
            "patient_portal_reads": "audited (success and denied; one append-only row per read, written in the read's own transaction)",
            "row_volume_controls": "none in the database (the audit must not drop events); retention, partitioning and indexing are "
            "not decided: docs/PORTAL_READ_AUDIT_VOLUME.md",
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--require-configured", action="store_true")
    args = ap.parse_args(argv)
    doc = status()
    print(json.dumps(doc, indent=2))
    if args.require_configured and not doc["D1_qc_thresholds"]["configured"]:
        print("QC thresholds are not all configured", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
