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
records`), the documented default of `GeperPipeline(negative_result_report=False)` (docs/NEGATIVE_RESULT_REPORTS.md); the
negative-result document itself is tested by calling `report/negative_result.py` directly, because `GeperPipeline` cannot be
imported without the model stack.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

GEPER_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(GEPER_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))  # for `api.tests` and the repo root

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
        sys.stderr.write(f"PipelineError: '{args.vcf}' contained no usable variant records.\n")
        return 1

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
    os.makedirs(args.output_dir, exist_ok=True)
    builder.write(os.path.join(args.output_dir, "geper_results.json"))
    Path(args.output_dir, "geper_report.md").write_text(
        f"# SIMULATED ENGINE OUTPUT\n\n{len(variants)} variant record(s) read by the real VCF parser. "
        f"No interpretation was performed.\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
