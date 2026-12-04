"""
api/tests/e2e_engine.py
───────────────────────
WS6: the labelled, deterministic ENGINE STAND-IN of the FASTQ -> report integration tests. It is NOT the GEPER engine: it
runs no AI model, queries no database and makes no biological or clinical claim. `geper/main.py` cannot run here (it needs
the whole model stack and live services; see test_processing_real_engine.py).

REAL, imported from the product code:
  * the command line: the parser is built from the syntax tree of the real `geper/main.py::build_arg_parser`
    (standin_engine.build_parser), so a flag the real CLI rejects is rejected here;
  * `pipeline.vcf_parser.VCFParser`: the input VCF is read, validated and its records counted by the production parser; a
    malformed VCF makes this process exit 1 exactly where the orchestrator raises `PipelineError`;
  * `report.summary._parse_qc_metrics`: the `--qc-metrics-json` sidecar is read by the production consumer;
  * `report.json_builder.JSONResultBuilder`: `geper_results.json` is written by the production writer.

SIMULATED: the per-variant interpretation (a placeholder naming itself as simulated, with NO ACMG class) and the engine
run itself. A VCF with zero records exits 1 with the orchestrator's own default-mode message (`contained no usable variant
records`), the documented default of `GeperPipeline(negative_result_report=False)` (docs/NEGATIVE_RESULT_REPORTS.md). With
`--negative-result-report` (which the worker passes ONLY for a preflight-proven valid zero-variant sample) it writes the
REAL negative-result document (`report/negative_result.py`) and exits 0, or 4 with an audit-only document when no negative
statement is established, as the real CLI does.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

GEPER_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GEPER_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # for `api.tests` and the repo root
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # the repository root, for `shared`

from api.tests import standin_engine  # noqa: E402

CODE_VERSION = "e2e-simulated-engine"


def main() -> int:
    args = standin_engine.build_parser().parse_args()
    from pipeline.vcf_parser import VCFParser, VCFParsingError
    from report.json_builder import JSONResultBuilder
    from report.summary import _parse_qc_metrics

    hang_once = os.environ.get("E2E_ENGINE_HANG_ONCE")  # a marker path: the FIRST run hangs (a transient fault), later runs proceed
    if hang_once and not os.path.exists(hang_once):
        Path(hang_once).write_text("hung once", encoding="utf-8")
        import time

        time.sleep(120)
        return 1
    parser = VCFParser(args.vcf)
    try:
        variants = list(parser.iter_variants())
    except VCFParsingError as exc:
        sys.stderr.write(f"PipelineError: Fatal error parsing input VCF: {exc}\n")
        return 1
    if not variants:
        if not getattr(args, "negative_result_report", False):
            sys.stderr.write(f"PipelineError: '{args.vcf}' contained no usable variant records.\n")
            return 1
        return _negative_result_run(args, parser)

    qc_metrics = _parse_qc_metrics(args.qc_metrics_json) if getattr(args, "qc_metrics_json", None) else None
    builder = JSONResultBuilder(
        input_vcf_path=args.vcf,
        assembly=args.assembly,
        vcf_samples=parser.samples,
        code_version=CODE_VERSION,
        qc_metrics=qc_metrics,
        vcf_records_not_analysed=parser.unanalysed_summary(),
    )
    for variant in variants:
        builder.add_variant_result(
            {
                "variant": variant.to_dict(),
                "interpretation_result": {"gene_symbol": "SIMULATED-ENGINE", "simulated": True},
            }
        )
    builder.run_complete = True
    # As geper/pipeline/orchestrator.py does for every variant run: the QC gate assessment against EXPLICITLY configured
    # thresholds (REAL `report.negative_result.evaluate_qc`), the reviewer-visible "QC unresolved" source.
    from report import negative_result

    builder.qc_assessment = negative_result.evaluate_qc(qc_metrics)
    os.makedirs(args.output_dir, exist_ok=True)
    builder.write(os.path.join(args.output_dir, "geper_results.json"))
    Path(args.output_dir, "geper_report.md").write_text(
        f"# SIMULATED ENGINE OUTPUT\n\n{len(variants)} variant record(s) read by the real VCF parser. "
        f"No interpretation was performed.\n"
    )
    return 0


def _negative_result_run(args, parser) -> int:
    """The zero-record path of `geper/pipeline/orchestrator.py::_write_negative_result` + `geper/main.py`, with the REAL
    `report.negative_result` document builder and renderer, the REAL `_parse_qc_metrics`, and the real exit-code contract
    (4 = a negative statement was NOT established; the audit document is still written). SIMULATED: only the orchestrator
    shell around those calls (GeperPipeline cannot be imported without the model stack; its own path is exercised by
    geper/tests/test_negative_result_orchestrator.py and test_negative_result_cli.py)."""
    import json

    from report import negative_result
    from report.summary import _parse_qc_metrics

    # As geper/main.py does: the caller's completion is attested ONLY if its manifest validates against the VCF (REAL validator).
    attestation = None
    if getattr(args, "caller_manifest", None):
        from shared import caller_manifest as _cm

        attestation = _cm.validate_manifest(
            _cm.load_manifest(args.caller_manifest), vcf_path=args.vcf, expected_assembly=args.assembly
        ).to_dict()
    document = negative_result.build_negative_result_document(
        input_vcf=args.vcf,
        assembly=args.assembly,
        assembly_note=None,
        vcf_samples=parser.samples,
        vcf_record_count=0,
        qc_metrics=_parse_qc_metrics(args.qc_metrics_json) if getattr(args, "qc_metrics_json", None) else None,
        variant_caller_completed=True if attestation and attestation["valid"] else None,
        caller_attestation=attestation,
        pipeline_version=CODE_VERSION,
        records_not_analysed=parser.unanalysed_summary(),
    )
    os.makedirs(args.output_dir, exist_ok=True)
    with open(os.path.join(args.output_dir, "geper_results.json"), "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=2, default=str)
    Path(args.output_dir, "geper_report.md").write_text(negative_result.render_markdown(document), encoding="utf-8")
    outcome = document["negative_result"]["outcome"]
    return 4 if outcome in (negative_result.QC_FAILED, negative_result.ANALYSIS_INCOMPLETE) else 0


if __name__ == "__main__":
    sys.exit(main())
