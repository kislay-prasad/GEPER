"""
PIPE-04 / PIPE-15: a VCF record the pipeline cannot analyse must be COUNTED AND SHOWN, never silently dropped, and only literal
A/C/G/T/N alleles at a real position may become Variants.

BEFORE THE FIX (reproduced): a `<DEL>` record produced a log line and then vanished: not in the JSON, the Markdown report or either
PDF, so "no structural call" and "structural call present but not analysable" read identically. Breakends
(`G]17:43045500]`), IUPAC codes and arbitrary text, on the other hand, were accepted as ordinary Variants and flowed into BLAST
queries, models and the LIMS export, and POS 0 or a negative POS was accepted.

AFTER: skipped records are counted by reason, up to 200 examples are kept, the summary is stamped on the run document
(`vcf_records_not_analysed`), added to the run-level caveats, and printed beside the other reviewer-attention items by the Markdown
report and both PDFs.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pipeline.vcf_parser import VCFParser  # noqa: E402
from report.clinical_report_builder import unanalysed_records_caveat_text  # noqa: E402
from report.json_builder import JSONResultBuilder  # noqa: E402
from report.report_generator import ReportGenerator  # noqa: E402

HEADER = "##fileformat=VCFv4.2\n##reference=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"


def _parse(body):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "t.vcf")
        with open(p, "w") as fh:
            fh.write(HEADER + body)
        parser = VCFParser(p)
        variants = list(parser.iter_variants())
    return parser, variants


class TestTheParserCountsAndKeepsWhatItSkips(unittest.TestCase):
    BODY = (
        "17\t43044295\t.\tA\t<DEL>\t.\tPASS\t.\n"  # symbolic
        "17\t43045000\t.\tA\tG]17:43045500]\t.\tPASS\t.\n"  # breakend
        "17\t43045100\t.\tA\tR\t.\tPASS\t.\n"  # IUPAC ambiguity code
        "17\t43045200\t.\tA\tG\t.\tPASS\t.\n"  # a normal SNV
        "17\t43045300\t.\tT\t*\t.\tPASS\t.\n"  # spanning-deletion placeholder
        "17\t43045400\t.\tT\t.\t.\tPASS\t.\n"  # missing ALT
        "17\t0\t.\tT\tC\t.\tPASS\t.\n"  # POS 0
    )

    def test_only_the_literal_snv_survives(self):
        _, variants = _parse(self.BODY)
        self.assertEqual([(v.pos, v.ref, v.alt) for v in variants], [(43045200, "A", "G")])

    def test_every_skip_is_counted_by_reason(self):
        parser, _ = _parse(self.BODY)
        self.assertEqual(
            dict(parser.skip_counts),
            {
                "symbolic_structural_allele": 1,
                "invalid_allele_sequence": 2,
                "spanning_deletion_star": 1,
                "missing_ref_alt": 1,
                "invalid_position": 1,
            },
        )

    def test_the_summary_lists_examples_and_totals(self):
        parser, _ = _parse(self.BODY)
        summary = parser.unanalysed_summary()
        self.assertEqual(summary["total"], 6)
        self.assertFalse(summary["examples_truncated"])
        self.assertEqual({e["pos"] for e in summary["examples"]}, {43044295, 43045000, 43045100, 43045300, 43045400, 0})

    def test_a_clean_vcf_has_no_summary(self):
        parser, _ = _parse("17\t100\t.\tC\tT\t.\tPASS\t.\n")
        self.assertIsNone(parser.unanalysed_summary())

    def test_examples_are_bounded_but_the_counts_stay_exact(self):
        parser, _ = _parse("".join(f"1\t{n}\t.\tA\t<DEL>\t.\tPASS\t.\n" for n in range(1, 251)))
        summary = parser.unanalysed_summary()
        self.assertEqual(summary["total"], 250)
        self.assertEqual(len(summary["examples"]), 200)
        self.assertTrue(summary["examples_truncated"])

    def test_lowercase_and_n_alleles_are_still_accepted(self):
        _, variants = _parse("1\t10\t.\tc\tn\t.\tPASS\t.\n1\t20\t.\tAT\tA\t.\tPASS\t.\n")
        self.assertEqual([(v.ref, v.alt) for v in variants], [("C", "N"), ("AT", "A")])


class TestTheDocumentAndTheReportsShowIt(unittest.TestCase):
    SUMMARY = {
        "total": 2,
        "by_reason": {"symbolic_structural_allele": 1, "invalid_allele_sequence": 1},
        "examples": [],
        "examples_truncated": False,
    }

    def test_the_run_document_carries_the_summary_and_a_caveat(self):
        doc = JSONResultBuilder(input_vcf_path="x.vcf", vcf_records_not_analysed=dict(self.SUMMARY)).build()
        self.assertEqual(doc["vcf_records_not_analysed"]["total"], 2)
        self.assertEqual(len(doc["caveats"]), 2)
        self.assertIn("could not be analysed and are NOT in this report", doc["caveats"][1])

    def test_a_run_with_nothing_skipped_is_unchanged(self):
        doc = JSONResultBuilder(input_vcf_path="x.vcf").build()
        self.assertIsNone(doc["vcf_records_not_analysed"])
        self.assertEqual(len(doc["caveats"]), 1)

    def test_the_caveat_text_names_the_reasons_and_says_absence_is_not_evidence(self):
        text = unanalysed_records_caveat_text({"vcf_records_not_analysed": self.SUMMARY})
        self.assertIn("structural / symbolic ALT", text)
        self.assertIn("not evidence", text)

    def test_a_partial_count_says_so(self):
        text = unanalysed_records_caveat_text({"vcf_records_not_analysed": dict(self.SUMMARY, partial=True)})
        self.assertIn("--max-variants", text)

    def test_the_markdown_report_lists_it_among_the_reviewer_attention_items(self):
        lines = ReportGenerator._render_reviewer_attention({"variants": [], "vcf_records_not_analysed": self.SUMMARY})
        self.assertTrue(any("could not be analysed" in line for line in lines), lines)

    def test_the_markdown_report_without_skips_has_no_such_line(self):
        lines = ReportGenerator._render_reviewer_attention({"variants": []})
        self.assertFalse(any("could not be analysed" in line for line in lines))


class TestEveryRenderedSurfaceShowsIt(unittest.TestCase):
    """The notice must reach the Markdown report and BOTH PDFs, not only the JSON (the fix is for a human reading the report)."""

    NEEDLE = "could not be analysed and are NOT in this report"

    def _doc(self, summary):
        from tests.test_disclaimer_consistency import _document as renderable

        builder = JSONResultBuilder(
            input_vcf_path="x.vcf", assembly="GRCh38", vcf_samples=["S1"], vcf_records_not_analysed=summary
        )
        document = builder.build()
        document["variants"] = renderable(1)["variants"]
        document["variant_count"] = 1
        return document

    def _pdf_text(self, path):
        from pypdf import PdfReader

        return " ".join((page.extract_text() or "").replace("\n", " ") for page in PdfReader(path).pages)

    def test_markdown_full_pdf_and_short_pdf_all_show_the_notice_when_records_were_skipped(self):
        from report.summary import generate_pdf
        from report.summary_short import generate_short_pdf

        summary = TestTheDocumentAndTheReportsShowIt.SUMMARY
        document = self._doc(dict(summary))
        with tempfile.TemporaryDirectory() as tmp:
            md = ReportGenerator().generate(document)
            generate_pdf(document, os.path.join(tmp, "full.pdf"))
            generate_short_pdf(document, os.path.join(tmp, "short.pdf"))
            full = self._pdf_text(os.path.join(tmp, "full.pdf"))
            short = self._pdf_text(os.path.join(tmp, "short.pdf"))
        for name, text in (("markdown", md), ("full pdf", full), ("short pdf", short)):
            self.assertIn(self.NEEDLE, " ".join(text.split()), f"{name} does not show the unanalysed-records notice")

    def test_no_surface_shows_it_when_nothing_was_skipped(self):
        from report.summary import generate_pdf
        from report.summary_short import generate_short_pdf

        document = self._doc(None)
        with tempfile.TemporaryDirectory() as tmp:
            md = ReportGenerator().generate(document)
            generate_pdf(document, os.path.join(tmp, "full.pdf"))
            generate_short_pdf(document, os.path.join(tmp, "short.pdf"))
            texts = [md, self._pdf_text(os.path.join(tmp, "full.pdf")), self._pdf_text(os.path.join(tmp, "short.pdf"))]
        for text in texts:
            self.assertNotIn(self.NEEDLE, " ".join(text.split()))


if __name__ == "__main__":
    unittest.main()
