"""
PIPE-13: what a finished run IS, at the process boundary.

Until now `main()` returned 0 whenever no `PipelineError` was raised, so a run in which ClinVar and Ensembl were both
offline, or in which every variant failed, or in which both PDFs failed to render, exited 0 and set `run_complete: true`.
The bridge (`bridge/combined_pipeline.py`) and the submission worker key on the exit code; a consumer had to parse
`service_health` and every variant's `errors` to learn that the run was degraded.

Exit codes of `geper/main.py`:

    0     EXIT_OK            the run finished and nothing below applies
    1     EXIT_PIPELINE_ERROR a `PipelineError` aborted the run (nothing usable was written)
    2     (argparse)         the command line was rejected
    3     EXIT_DEGRADED      the run FINISHED and wrote its outputs, but they are incomplete or unreliable for a reason
                             named in `run_status.reasons`. The outputs are kept as an audit trail; a caller must NOT
                             publish or record them as an accepted interpretation.
    130   EXIT_INTERRUPTED   interrupted by the operator

A run is DEGRADED (and only then) when any of these holds -- every reason is a stable code in `run_status.reasons`:

    variants_failed                  at least one variant has no usable ACMG interpretation (`_classify_variant_result`)
    no_variant_interpreted           variants were processed and not one of them was interpreted
    required_service_offline:<name>  a REQUIRED evidence source is confirmed offline at the end of the run
    report_pdf_failed                the full clinical PDF could not be rendered
    report_short_pdf_failed          the short-form PDF could not be rendered

A source that failed and RECOVERED (an `Intermittent` entry in `service_health`) does not by itself degrade the run: it is
already disclosed in the document. Which sources are required is a deployment/clinical-owner setting: it defaults to
`DEFAULT_REQUIRED_SERVICES` and is overridden by `GEPER_REQUIRED_SERVICES` (comma-separated service names as shown in the
service-health table; an empty value means none). Nothing here touches ACMG/AMP classification.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

EXIT_OK = 0
EXIT_PIPELINE_ERROR = 1
EXIT_DEGRADED = 3
EXIT_INTERRUPTED = 130

STATUS_COMPLETE = "complete"
STATUS_DEGRADED = "degraded"

# The sources without which a variant cannot be placed or its population/clinical evidence read at all.
DEFAULT_REQUIRED_SERVICES = ("Ensembl", "ClinVar")
REQUIRED_SERVICES_ENV = "GEPER_REQUIRED_SERVICES"


def required_services() -> List[str]:
    raw = os.environ.get(REQUIRED_SERVICES_ENV)
    if raw is None:
        return list(DEFAULT_REQUIRED_SERVICES)
    return [name.strip() for name in raw.split(",") if name.strip()]


def assess_run_status(
    *,
    stats: Mapping[str, int],
    offline_services: Iterable[str],
    report_failures: Sequence[str] = (),
    required: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """
    `{"status": "complete"|"degraded", "reasons": [codes], "exit_code": 0|3}` for a finished run.

    `stats` is the orchestrator's per-variant bucket count; `offline_services` the registry's services confirmed offline;
    `report_failures` the report artefacts that could not be written (`report_pdf_failed`, `report_short_pdf_failed`).
    """
    reasons: List[str] = []
    failed = int(stats.get("failed", 0))
    if failed > 0:
        reasons.append("variants_failed")
    attempted = int(stats.get("processed", 0)) - int(stats.get("out_of_scope", 0))
    if attempted > 0 and int(stats.get("success", 0)) == 0:
        reasons.append("no_variant_interpreted")
    needed = list(required_services() if required is None else required)
    offline = set(offline_services)
    for name in needed:
        if name in offline:
            reasons.append(f"required_service_offline:{name}")
    reasons.extend(code for code in report_failures if code not in reasons)
    degraded = bool(reasons)
    return {
        "status": STATUS_DEGRADED if degraded else STATUS_COMPLETE,
        "reasons": reasons,
        "exit_code": EXIT_DEGRADED if degraded else EXIT_OK,
    }


def exit_code_for_document(document: Any) -> int:
    """The process exit code a finished run's document asks for; 0 when it carries no usable `run_status`."""
    if not isinstance(document, dict):
        return EXIT_OK
    status = document.get("run_status")
    if isinstance(status, dict) and status.get("status") == STATUS_DEGRADED:
        return EXIT_DEGRADED
    return EXIT_OK


def degraded_reasons(document: Any) -> List[str]:
    if isinstance(document, dict) and isinstance(document.get("run_status"), dict):
        reasons = document["run_status"].get("reasons")
        if isinstance(reasons, list):
            return [str(r) for r in reasons]
    return []


def record_run_status_on_disk(results_path: str, status: Mapping[str, Any]) -> None:
    """Set `run_status` in an already-written results file, atomically (temp file, fsync, rename), changing nothing else.
    Used only when a report artefact failed AFTER the JSON was written: the JSON is written first so a rendering fault can
    never invalidate it, and is amended afterwards so it does not claim a completeness the run did not have."""
    import json

    from pipeline.resume_guard import atomic_write_text

    with open(results_path, "r", encoding="utf-8") as fh:
        document = json.load(fh)
    document["run_status"] = dict(status)
    atomic_write_text(results_path, json.dumps(document, indent=2, allow_nan=False))
