"""
PIPE-01 / PIPE-02 / PIPE-03: what a checkpoint may be resumed from, and what may never be overwritten.

BEFORE THE FIX (from the code paths; reproduced for the key mismatch):
  PIPE-01  two consecutive runs into the default output directory on two different patients' VCFs produced a second document
           that carried the first patient's variants (resume merged everything it found, with no check of the input);
  PIPE-02  resume looked up the ORIGINAL coordinates in a file that stored the NORMALISED ones:
           stored ('1', 100, 'AT', 'A') vs looked-up ('1', 100, 'ATG', 'AG'), so every trimmed indel was processed again and
           appended twice;
  PIPE-03  a re-run replaced a signed-off document with a draft, in place; and the write truncated the file first, so a crash
           left unreadable JSON and the next resume silently started from nothing.

TWO LAYERS, so a refactor of either cannot pass by silence:
  * the pure rules in `pipeline/resume_guard.py`;
  * the REAL `GeperPipeline.run()` (the harness style of test_assembly_all_mito_exception.py), with only the per-variant work
    replaced, so the wiring the rules depend on is exercised, not assumed.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pipeline.orchestrator as orchestrator  # noqa: E402
from pipeline import resume_guard as rg  # noqa: E402
from pipeline.sequence_context import SequenceContextGenerator  # noqa: E402
from report.json_builder import JSONResultBuilder  # noqa: E402
from utils.exceptions import PipelineError  # noqa: E402

FP = {"vcf_sha256": "a" * 64, "assembly": "GRCh38", "vcf_samples": ["S1"]}


def _result(chrom, pos, ref, alt, orig=None):
    """A saved variant result: `variant` holds the NORMALISED coordinates; the original ones live in the normalisation record."""
    o = orig or (pos, ref, alt)
    return {
        "variant": {"chrom": chrom, "pos": pos, "ref": ref, "alt": alt},
        "normalization": {
            "normalized": {
                "pos": pos,
                "ref": ref,
                "alt": alt,
                "original_pos": o[0],
                "original_ref": o[1],
                "original_alt": o[2],
            }
        },
        "errors": [],
    }


class TestTheKeysAgree(unittest.TestCase):
    def test_a_trimmed_indel_is_keyed_by_its_original_coordinates(self):
        saved = _result("1", 100, "AT", "A", orig=(100, "ATG", "AG"))
        self.assertEqual(rg.original_key_of_result(saved), ("1", 100, "ATG", "AG"))

    def test_without_a_normalisation_record_the_stored_coordinates_are_used(self):
        saved = {"variant": {"chrom": "2", "pos": 5, "ref": "C", "alt": "T"}}
        self.assertEqual(rg.original_key_of_result(saved), ("2", 5, "C", "T"))

    def test_the_old_key_function_really_disagreed_on_this_input(self):
        """The control: the pre-fix comparison (stored dict coordinates vs parser coordinates) does NOT match."""
        saved = _result("1", 100, "AT", "A", orig=(100, "ATG", "AG"))
        old_key = (saved["variant"]["chrom"], saved["variant"]["pos"], saved["variant"]["ref"], saved["variant"]["alt"])
        parser_key = ("1", 100, "ATG", "AG")
        self.assertNotEqual(old_key, parser_key)
        self.assertEqual(rg.original_key_of_result(saved), parser_key)


class TestTheVerdict(unittest.TestCase):
    def _doc(self, **kw):
        d = {"review_status": "draft", "run_fingerprint": dict(FP), "variants": []}
        d.update(kw)
        return d

    def test_same_input_is_reused(self):
        self.assertEqual(rg.checkpoint_verdict(self._doc(), FP)[0], "reuse")

    def test_a_different_vcf_is_not_reused(self):
        other = dict(FP, vcf_sha256="b" * 64)
        self.assertEqual(rg.checkpoint_verdict(self._doc(run_fingerprint=other), FP)[0], "supersede")

    def test_a_different_assembly_is_not_reused(self):
        self.assertEqual(
            rg.checkpoint_verdict(self._doc(run_fingerprint=dict(FP, assembly="GRCh37")), FP)[0], "supersede"
        )

    def test_different_sample_columns_are_not_reused(self):
        self.assertEqual(
            rg.checkpoint_verdict(self._doc(run_fingerprint=dict(FP, vcf_samples=["S2"])), FP)[0], "supersede"
        )

    def test_a_document_with_no_fingerprint_cannot_be_verified_and_is_not_reused(self):
        d = self._doc()
        del d["run_fingerprint"]
        self.assertEqual(rg.checkpoint_verdict(d, FP)[0], "supersede")

    def test_a_reviewed_document_is_never_reusable_or_replaceable(self):
        for status in ("reviewed", "overridden", "approved"):
            self.assertEqual(rg.checkpoint_verdict(self._doc(review_status=status), FP)[0], "refuse_reviewed", status)

    def test_something_that_is_not_a_document_is_superseded(self):
        self.assertEqual(rg.checkpoint_verdict([1, 2], FP)[0], "supersede")


class TestReusableResults(unittest.TestCase):
    def test_only_variants_present_in_this_run_are_carried(self):
        doc = {"variants": [_result("1", 1, "A", "G"), _result("1", 2, "A", "G"), _result("1", 3, "A", "G")]}
        keep, dropped = rg.reusable_results(doc, {("1", 1, "A", "G"), ("1", 3, "A", "G")})
        self.assertEqual([k["variant"]["pos"] for k in keep], [1, 3])
        self.assertEqual(dropped, 1)

    def test_duplicates_in_a_prior_document_are_carried_once(self):
        doc = {"variants": [_result("1", 1, "A", "G"), _result("1", 1, "A", "G")]}
        keep, dropped = rg.reusable_results(doc, {("1", 1, "A", "G")})
        self.assertEqual(len(keep), 1)
        self.assertEqual(dropped, 1)


class TestFilesAreNotLostOrTruncated(unittest.TestCase):
    def test_supersede_moves_the_file_aside_and_deletes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "geper_results.json")
            open(p, "w").write("{}")
            moved = rg.supersede(p)
            self.assertFalse(os.path.exists(p))
            self.assertTrue(os.path.exists(moved))
            self.assertIn("superseded-", moved)
            open(p, "w").write("{}")
            self.assertNotEqual(
                rg.supersede(p), moved, "a second supersede in the same second must not overwrite the first"
            )

    def test_atomic_write_leaves_the_previous_file_intact_when_the_write_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "geper_results.json")
            open(p, "w").write('{"good": true}')
            with mock.patch("os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    rg.atomic_write_text(p, '{"new": true}')
            self.assertEqual(open(p).read(), '{"good": true}')
            self.assertEqual(os.listdir(d), ["geper_results.json"], "no temp file may be left behind")

    def test_the_builder_writes_through_the_atomic_path_and_stamps_the_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            b = JSONResultBuilder(
                input_vcf_path="x.vcf", assembly="GRCh38", vcf_samples=["S1"], run_fingerprint=dict(FP)
            )
            with mock.patch.object(rg, "atomic_write_text", wraps=rg.atomic_write_text) as spy:
                b.write(p)
            spy.assert_called_once()
            self.assertEqual(json.load(open(p))["run_fingerprint"], FP)


# ─────────────────────────── the real run() ───────────────────────────

_VCF_A = """##fileformat=VCFv4.2
##reference=GRCh38
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPATIENT_A
17\t100\t.\tC\tT\t100\tPASS\t.\tGT\t0/1
17\t200\t.\tATG\tAG\t100\tPASS\t.\tGT\t0/1
"""
_VCF_B = _VCF_A.replace("PATIENT_A", "PATIENT_B").replace("17\t100\t.\tC\tT", "17\t900\t.\tG\tA")


class _RunHarness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out = os.path.join(self._tmp.name, "out")
        self.processed = []

    def _write(self, name, text):
        p = os.path.join(self._tmp.name, name)
        with open(p, "w") as fh:
            fh.write(text)
        return p

    def _pipeline(self):
        with (
            mock.patch.dict(orchestrator.MODEL_REGISTRY, {}, clear=True),
            mock.patch.object(orchestrator.GeperPipeline, "_probe_standalone_plugins_at_startup", lambda self: None),
            mock.patch.object(orchestrator, "log_environment_versions", lambda: None),
            # TST-N06: the constructor's provenance capture calls Ensembl's /info/data. Under GEPER_BLOCK_NETWORK=1 that is an
            # unmocked network call (the guard fails the test at teardown). The stub returns the shape the real function
            # returns when Ensembl cannot be reached ("version" None, "error" set), so the run proceeds exactly as offline.
            mock.patch.object(
                orchestrator,
                "capture_ensembl_release",
                lambda *a, **k: {"version": None, "releases": [], "endpoint": "https://rest.ensembl.org", "error": "stubbed: no network in this test"},
            ),
        ):
            return orchestrator.GeperPipeline(output_dir=self.out, assembly=None, ai_only=True)

    def _run(self, vcf_path, resume=True):
        pipeline = self._pipeline()

        def fake_process(variant):
            self.processed.append((variant.chrom, variant.pos, variant.ref, variant.alt))
            # a saved result stores the NORMALISED variant; the original coordinates sit in the normalisation record
            if (variant.ref, variant.alt) == ("ATG", "AG"):
                return _result(variant.chrom, variant.pos, "AT", "A", orig=(variant.pos, "ATG", "AG"))
            return _result(variant.chrom, variant.pos, variant.ref, variant.alt)

        with (
            mock.patch.object(pipeline, "_process_variant", side_effect=fake_process),
            mock.patch.object(SequenceContextGenerator, "prefetch_regions", lambda *a, **k: None),
            # TST-N06: the MMSplice batch prefetch asks Ensembl for exon annotation when tensorflow is installed (CI); this test
            # is about resume, not MMSplice, and the prefetch is a cache-warming step that never changes a result.
            mock.patch.object(pipeline, "_prefetch_mmsplice_results", lambda variants: None),
            mock.patch.object(pipeline, "_run_startup_validation", lambda: None),
            mock.patch.object(pipeline.report_generator, "write", lambda *a, **k: None),
            mock.patch.object(orchestrator, "generate_pdf", lambda *a, **k: None),
            mock.patch.object(orchestrator, "generate_short_pdf", lambda *a, **k: None, create=True),
        ):
            return pipeline.run(vcf_path, resume=resume)

    def _json(self):
        with open(os.path.join(self.out, "geper_results.json")) as fh:
            return json.load(fh)


class TestTheRealRun(_RunHarness):
    def test_resume_of_the_same_input_does_not_reprocess_a_trimmed_indel_or_duplicate_it(self):
        vcf = self._write("a.vcf", _VCF_A)
        self._run(vcf)
        self.assertEqual(len(self.processed), 2)
        self.processed.clear()
        doc = self._run(vcf)  # resume=True
        self.assertEqual(
            self.processed, [], "nothing may be processed again, including the left-shifted indel (PIPE-02)"
        )
        self.assertEqual(len(doc["variants"]), 2, "and nothing may be duplicated")

    def test_a_different_patients_vcf_in_the_same_output_directory_gets_none_of_the_first_patients_variants(self):
        self._run(self._write("a.vcf", _VCF_A))
        self.processed.clear()
        doc = self._run(self._write("b.vcf", _VCF_B))
        positions = sorted(v["variant"]["pos"] for v in doc["variants"])
        self.assertEqual(
            positions, [200, 900], "patient A's chr17:100 must not appear in patient B's document (PIPE-01)"
        )
        self.assertEqual(len(self.processed), 2, "every one of B's variants is processed afresh")

    def test_the_superseded_document_is_kept_not_deleted(self):
        self._run(self._write("a.vcf", _VCF_A))
        self._run(self._write("b.vcf", _VCF_B))
        kept = [f for f in os.listdir(self.out) if "superseded-" in f]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.out, kept[0])) as fh:
            self.assertEqual(sorted(v["variant"]["pos"] for v in json.load(fh)["variants"]), [100, 200])

    def test_the_document_records_the_input_fingerprint(self):
        self._run(self._write("a.vcf", _VCF_A))
        fp = self._json()["run_fingerprint"]
        self.assertEqual(fp["vcf_sha256"], rg.sha256_of_file(os.path.join(self._tmp.name, "a.vcf")))
        self.assertEqual(fp["vcf_samples"], ["PATIENT_A"])
        self.assertEqual(fp["assembly"], "GRCh38")

    def test_a_reviewed_document_is_never_replaced_by_a_rerun(self):
        vcf = self._write("a.vcf", _VCF_A)
        self._run(vcf)
        path = os.path.join(self.out, "geper_results.json")
        doc = self._json()
        doc["review_status"] = "reviewed"
        doc["reviewed_by"] = "Dr Example"
        with open(path, "w") as fh:
            json.dump(doc, fh)
        before = open(path).read()
        for resume in (True, False):
            with self.assertRaises(PipelineError) as ctx:
                self._run(vcf, resume=resume)
            self.assertIn("reviewed", str(ctx.exception))
        self.assertEqual(open(path).read(), before, "the reviewed record must be byte-identical afterwards")
        self.assertEqual([f for f in os.listdir(self.out) if "superseded" in f], [])

    def test_no_resume_asks_for_a_fresh_run_but_keeps_the_old_draft(self):
        vcf = self._write("a.vcf", _VCF_A)
        self._run(vcf)
        self.processed.clear()
        self._run(vcf, resume=False)
        self.assertEqual(len(self.processed), 2)
        self.assertEqual(len([f for f in os.listdir(self.out) if "superseded-" in f]), 1)

    def test_an_unreadable_checkpoint_is_moved_aside_not_silently_discarded(self):
        vcf = self._write("a.vcf", _VCF_A)
        os.makedirs(self.out, exist_ok=True)
        with open(os.path.join(self.out, "geper_results.json"), "w") as fh:
            fh.write('{"variants": [ {"truncated')
        self._run(vcf)
        self.assertEqual(len([f for f in os.listdir(self.out) if "superseded-" in f]), 1)
        self.assertEqual(len(self._json()["variants"]), 2)

    def test_a_prior_result_for_a_variant_outside_this_runs_selection_is_not_carried(self):
        vcf = self._write("a.vcf", _VCF_A)
        self._run(vcf)
        self.processed.clear()
        pipeline = self._pipeline()
        with (
            mock.patch.object(
                pipeline, "_process_variant", side_effect=lambda v: _result(v.chrom, v.pos, v.ref, v.alt)
            ),
            mock.patch.object(SequenceContextGenerator, "prefetch_regions", lambda *a, **k: None),
            mock.patch.object(pipeline, "_prefetch_mmsplice_results", lambda variants: None),  # TST-N06 (see _run)
            mock.patch.object(pipeline, "_run_startup_validation", lambda: None),
            mock.patch.object(pipeline.report_generator, "write", lambda *a, **k: None),
            mock.patch.object(orchestrator, "generate_pdf", lambda *a, **k: None),
            mock.patch.object(orchestrator, "generate_short_pdf", lambda *a, **k: None, create=True),
        ):
            doc = pipeline.run(vcf, max_variants=1, resume=True)
        self.assertEqual(
            len(doc["variants"]), 1, "the second prior result is outside --max-variants 1 and must not be merged in"
        )


if __name__ == "__main__":
    unittest.main()
