"""Orchestrator wiring of the negative-result pathway. Needs the full model stack (imports GeperPipeline); on a host without
it this module is skipped with an explicit reason and runs in the container/CI environment."""

import json
import os
import tempfile
import unittest
from unittest import mock

import pytest

try:
    import pipeline.orchestrator as orchestrator
    from utils.exceptions import PipelineError
except Exception as exc:  # noqa: BLE001 - missing heavy dependency (torch etc.)
    pytest.skip(f"GeperPipeline not importable on this host ({type(exc).__name__}: {exc})", allow_module_level=True)

HEADER = "##fileformat=VCFv4.2\n##reference=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"
GOOD_QC = {
    k: {"status": "found", "value": 1e9, "reason": None} for k in ("mean_coverage_depth", "bases_at_20x", "q30_score")
}


class NegativeResultThroughRun(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # TEST-ONLY explicit thresholds (not approved clinical values): QC is judged only against explicitly configured ones.
        patcher = mock.patch.dict(
            os.environ,
            {
                "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN": "30",
                "GEPER_QC_BASES_AT_20X_PASS_MIN": "90",
                "GEPER_QC_Q30_SCORE_PASS_MIN": "85",
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _pipeline(self, **kw):
        with (
            mock.patch.dict(orchestrator.MODEL_REGISTRY, {}, clear=True),
            mock.patch.object(orchestrator.GeperPipeline, "_probe_standalone_plugins_at_startup", lambda self: None),
            mock.patch.object(orchestrator, "log_environment_versions", lambda: None),
            mock.patch.object(
                orchestrator,
                "capture_ensembl_release",
                lambda *a, **k: {"version": None, "releases": [], "endpoint": "x", "error": "stubbed"},
            ),
        ):
            return orchestrator.GeperPipeline(
                output_dir=os.path.join(self._tmp.name, "out"), assembly="GRCh38", ai_only=True, **kw
            )

    def _vcf(self, text):
        path = os.path.join(self._tmp.name, "in.vcf")
        with open(path, "w", newline="") as fh:
            fh.write(text)
        return path

    def test_default_stays_fail_closed(self):
        with self.assertRaises(PipelineError):
            self._pipeline().run(self._vcf(HEADER))

    def test_opt_in_valid_negative(self):
        qc = os.path.join(self._tmp.name, "qc.json")
        with open(qc, "w") as fh:
            json.dump(GOOD_QC, fh)
        doc = self._pipeline(negative_result_report=True, variant_caller_completed=True, qc_metrics_path=qc).run(
            self._vcf(HEADER)
        )
        self.assertEqual(doc["report_type"], "negative_result")
        self.assertEqual(doc["negative_result"]["outcome"], "no_variants_in_validated_scope")
        self.assertTrue(os.path.exists(os.path.join(self._tmp.name, "out", "geper_results.json")))

    def test_opt_in_without_attestation_or_qc_is_incomplete(self):
        doc = self._pipeline(negative_result_report=True).run(self._vcf(HEADER))
        self.assertEqual(doc["negative_result"]["outcome"], "analysis_incomplete")

    def test_opt_in_malformed_still_raises(self):
        with self.assertRaises(PipelineError):
            self._pipeline(negative_result_report=True, variant_caller_completed=True).run(self._vcf("garbage\n"))
