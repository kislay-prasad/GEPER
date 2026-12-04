"""`geper/main.py --negative-result-report [--variant-caller-completed]` through the REAL CLI and the REAL `GeperPipeline`
(only its network/model start-up is stubbed): exit codes and the document the platform worker validates. Needs the full model
stack (imports GeperPipeline); on a host without it this module is skipped with an explicit reason and runs in the
container/CI environment. QC thresholds below are TEST-ONLY configuration, not approved clinical values."""

import gzip
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import pytest

try:
    import main as geper_main
    import pipeline.orchestrator as orchestrator
except Exception as exc:  # noqa: BLE001 - missing heavy dependency (torch etc.)
    pytest.skip(f"geper/main.py not importable on this host ({type(exc).__name__}: {exc})", allow_module_level=True)

HEADER = "##fileformat=VCFv4.2\n##reference=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"
GOOD_QC = {
    "mean_coverage_depth": {"status": "found", "value": 40.0, "reason": None},
    "bases_at_20x": {"status": "found", "value": 95.0, "reason": None},
    "q30_score": {"status": "found", "value": 90.0, "reason": None},
}
THRESHOLDS = {
    "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN": "30",
    "GEPER_QC_BASES_AT_20X_PASS_MIN": "90",
    "GEPER_QC_Q30_SCORE_PASS_MIN": "85",
}


class NegativeResultCli(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out = os.path.join(self._tmp.name, "out")
        patcher = mock.patch.dict(os.environ, THRESHOLDS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _vcf(self, text=HEADER, gz=False):
        path = os.path.join(self._tmp.name, "in.vcf.gz" if gz else "in.vcf")
        with gzip.open(path, "wt") if gz else open(path, "w", newline="") as fh:
            fh.write(text)
        return path

    def _qc(self, qc=GOOD_QC):
        path = os.path.join(self._tmp.name, "qc.json")
        with open(path, "w") as fh:
            json.dump(qc, fh)
        return path

    def _run(self, *argv):
        with (
            mock.patch.dict(orchestrator.MODEL_REGISTRY, {}, clear=True),
            mock.patch.object(orchestrator.GeperPipeline, "_probe_standalone_plugins_at_startup", lambda self: None),
            mock.patch.object(orchestrator, "log_environment_versions", lambda: None),
            mock.patch.object(
                orchestrator,
                "capture_ensembl_release",
                lambda *a, **k: {"version": None, "releases": [], "endpoint": "x", "error": "stubbed"},
            ),
            mock.patch.object(geper_main.HEALTH, "run_startup_checks", lambda *a, **k: None),
            mock.patch.object(
                sys, "argv", ["main.py", "--assembly", "GRCh38", "--ai-only", "--output-dir", self.out, *argv]
            ),
        ):
            code = geper_main.main()
        path = os.path.join(self.out, "geper_results.json")
        doc = json.load(open(path)) if os.path.exists(path) else None
        return code, doc

    def test_flags_are_declared_and_default_off(self):
        args = geper_main.build_arg_parser().parse_args(["--vcf", "x.vcf"])
        self.assertFalse(args.negative_result_report)
        self.assertFalse(args.variant_caller_completed)

    def test_default_zero_record_vcf_still_exits_1_with_no_document(self):
        code, doc = self._run("--vcf", self._vcf(), "--qc-metrics-json", self._qc())
        self.assertEqual(code, 1)
        self.assertIsNone(doc)

    def test_established_negative_exits_0_and_is_a_recordable_draft(self):
        code, doc = self._run(
            "--vcf",
            self._vcf(),
            "--qc-metrics-json",
            self._qc(),
            "--negative-result-report",
            "--variant-caller-completed",
        )
        self.assertEqual(code, 0)
        self.assertEqual(doc["negative_result"]["outcome"], "no_variants_in_validated_scope")
        self.assertIs(doc["run_complete"], True)
        self.assertEqual(doc["review_status"], "draft")
        self.assertTrue(os.path.isabs(doc["input_vcf_absolute_path"]))
        from api.submission_worker import validate_engine_output

        self.assertEqual(validate_engine_output(doc, self._vcf()), [])

    def test_completion_not_attested_exits_4_with_an_audit_document_that_is_not_recordable(self):
        code, doc = self._run("--vcf", self._vcf(), "--qc-metrics-json", self._qc(), "--negative-result-report")
        self.assertEqual(code, 4)
        self.assertEqual(doc["negative_result"]["outcome"], "analysis_incomplete")
        self.assertIs(doc["run_complete"], False)
        from api.submission_worker import validate_engine_output

        self.assertIn("negative_result_not_established", validate_engine_output(doc, self._vcf()))

    def test_qc_failed_exits_4(self):
        bad = dict(GOOD_QC, q30_score={"status": "found", "value": 10.0, "reason": None})
        code, doc = self._run(
            "--vcf",
            self._vcf(),
            "--qc-metrics-json",
            self._qc(bad),
            "--negative-result-report",
            "--variant-caller-completed",
        )
        self.assertEqual(code, 4)
        self.assertEqual(doc["negative_result"]["outcome"], "qc_failed")

    def test_no_qc_exits_4(self):
        code, doc = self._run("--vcf", self._vcf(), "--negative-result-report", "--variant-caller-completed")
        self.assertEqual(code, 4)
        self.assertEqual(doc["negative_result"]["outcome"], "analysis_incomplete")

    def test_unconfigured_thresholds_exit_4(self):
        env = {k: v for k, v in os.environ.items() if k not in THRESHOLDS}
        with mock.patch.dict(os.environ, env, clear=True):
            code, doc = self._run(
                "--vcf",
                self._vcf(),
                "--qc-metrics-json",
                self._qc(),
                "--negative-result-report",
                "--variant-caller-completed",
            )
        self.assertEqual(code, 4)
        self.assertTrue(any(r.startswith("qc_not_assessed:") for r in doc["negative_result"]["reasons"]))

    def test_malformed_vcf_exits_1_even_with_everything_attested(self):
        code, doc = self._run(
            "--vcf",
            self._vcf("garbage\n"),
            "--qc-metrics-json",
            self._qc(),
            "--negative-result-report",
            "--variant-caller-completed",
        )
        self.assertEqual(code, 1)
        self.assertIsNone(doc)

    def test_truncated_gzip_exits_1_even_with_everything_attested(self):
        path = self._vcf(HEADER + "".join(f"##contig=<ID=c{n},length={n * 7919}>\n" for n in range(4000)), gz=True)
        blob = open(path, "rb").read()
        open(path, "wb").write(blob[: int(len(blob) * 0.6)])
        code, doc = self._run(
            "--vcf", path, "--qc-metrics-json", self._qc(), "--negative-result-report", "--variant-caller-completed"
        )
        self.assertEqual(code, 1)
        self.assertIsNone(doc)
