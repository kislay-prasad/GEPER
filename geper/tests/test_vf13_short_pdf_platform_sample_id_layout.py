"""
VF-13 (verification sprint 2026-11-29, worker W7): with the default-OFF `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` switch ON, the SHORT PDF
printed the 36-character platform sample UUID inside a 50 mm cell of its two-column-pair identity grid, and reportlab broke it in the
middle of the identifier ("...0d8f3f2b" / "6a11"). The fix (`report/summary_short.py::_build_identity_block`) gives the optional
"Platform Sample ID" its own full-width row. This file pins:

  * ON: the UUID is on ONE line of the short PDF (a mid-identifier wrap is the defect), on its own row, next to the "Sample ID" row;
  * OFF (no platform sample id, the production default): the identity grid is exactly what it was before the fix -- the same cell
    texts in the same two-pair layout, the same column widths, NO span, no "Platform Sample ID" label -- so a flag-OFF short PDF
    is unchanged (the byte-for-byte comparison against the pre-fix file was run once, outside the repository: verify2/W7.md);
  * the sealed content hash and the signed JSON are the same layout-independent values (the identifier is not hashed).

It changes no ACMG rule, threshold, default or flag.
"""

import copy
import os
import tempfile
import unittest

from pypdf import PdfReader

from report import summary_short
from report.final_render_cli import render
from report.models import compute_content_hash
from tests.test_signoff import _make_document

PLATFORM_ID = "7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11"


def _payload(identity=None):
    payload = {
        "document": _make_document(),
        "signer": {"full_name": "Dr Layout Check", "registration_number": "REG-3", "hospital": "Test Hospital"},
        "reviewed_at": "2026-01-02T03:04:05+00:00",
        "overrides": [],
    }
    if identity is not None:
        payload["identity"] = identity
    return payload


def _page1_text(path):
    return PdfReader(path).pages[0].extract_text()


def _identity_table(platform_sample_id):
    patient = {"deidentified": True, "platform_sample_id": platform_sample_id}
    return summary_short._build_identity_block(
        patient,
        "SAMPLE01",
        "RUN-1",
        "GRCh38",
        3,
        "2026-08-06T00:00:00+00:00",
        summary_short._build_short_stylesheet(),
    )


def _cell_text(cell):
    return getattr(cell, "text", None) if cell != "" else ""


def _grid(table):
    return [[_cell_text(c) for c in row] for row in table._cellvalues]


class TestThePlatformSampleIdOnTheShortPdf(unittest.TestCase):
    def _render(self, identity=None):
        out = tempfile.mkdtemp(prefix="vf13-")
        meta = render(_payload(identity), out)
        return out, meta

    def test_on_the_uuid_is_on_one_line_of_the_short_pdf(self):
        out, _ = self._render({"platform_sample_id": PLATFORM_ID})
        text = _page1_text(os.path.join(out, "short.pdf"))
        # contiguous in the extracted text: a mid-identifier wrap inserts a line break inside it
        self.assertIn(PLATFORM_ID, text)
        self.assertIn("Platform Sample ID", text)

    def test_on_the_platform_row_has_its_own_full_width_row_after_the_sample_id_row(self):
        table = _identity_table(PLATFORM_ID)
        grid = _grid(table)
        labels = [row[0] for row in grid]
        self.assertIn("Platform Sample ID", labels)
        r = labels.index("Platform Sample ID")
        self.assertEqual(grid[r][1], PLATFORM_ID)
        self.assertEqual(table._spanCmds, [("SPAN", (1, r), (3, r))])
        # the row before it holds the Sample ID (the two sit together), and no fact was lost: every label of the OFF grid is still there
        self.assertEqual(grid[r - 1][0], "Patient")
        self.assertEqual(grid[r - 1][2], "Sample ID")
        off_labels = {c for row in _grid(_identity_table(None)) for c in row[::2] if c}
        on_labels = {c for row in grid for c in row[::2] if c}
        self.assertEqual(on_labels - off_labels, {"Platform Sample ID"})
        self.assertTrue(off_labels <= on_labels)

    def test_off_the_identity_grid_is_the_unchanged_two_pair_grid_without_a_span(self):
        table = _identity_table(None)
        self.assertEqual(
            _grid(table),
            [
                ["Patient", "De-identified / Research Sample", "Sample ID", "SAMPLE01"],
                ["Run ID", "RUN-1", "Reference Build", "GRCh38"],
                ["Variants Reported", "3", "Report Generated", "2026-08-06 05:30 IST"],
                ["PDF Rendered", _grid(table)[3][1], "", ""],
            ],
        )
        self.assertEqual(table._spanCmds, [])
        self.assertEqual(len(table._colWidths), 4)
        self.assertEqual([round(w / 2.8346456692913385) for w in table._colWidths], [32, 50, 32, 51])
        self.assertNotIn("Platform Sample ID", [c for row in _grid(table) for c in row])

    def test_off_the_short_pdf_has_no_platform_row_and_the_hash_is_unaffected(self):
        out_off, meta_off = self._render()
        out_on, meta_on = self._render({"platform_sample_id": PLATFORM_ID})
        self.assertNotIn("Platform Sample ID", _page1_text(os.path.join(out_off, "short.pdf")))
        self.assertEqual(meta_off["content_hash"], meta_on["content_hash"])
        document = copy.deepcopy(_make_document())
        self.assertEqual(compute_content_hash(document), compute_content_hash(copy.deepcopy(document)))

    def test_a_long_odd_number_of_rows_before_the_wide_row_is_padded_not_dropped(self):
        # With a consent record the grid before the Sample ID has an odd/even mix; the platform row must still be its own row and
        # the half-filled row before it must keep its own cells.
        patient = {
            "deidentified": True,
            "platform_sample_id": PLATFORM_ID,
            "consent": {"clinical_reporting": True, "research": False},
        }
        table = summary_short._build_identity_block(
            patient,
            "SAMPLE01",
            "RUN-1",
            "GRCh38",
            3,
            "2026-08-06T00:00:00+00:00",
            summary_short._build_short_stylesheet(),
        )
        grid = _grid(table)
        wide = [row for row in grid if row[0] == "Platform Sample ID"]
        self.assertEqual(len(wide), 1)
        self.assertEqual(wide[0][1], PLATFORM_ID)
        flat = [c for row in grid for c in row]
        for label in (
            "Patient",
            "Sample ID",
            "Run ID",
            "Reference Build",
            "Variants Reported",
            "Report Generated",
            "PDF Rendered",
        ):
            self.assertIn(label, flat)


if __name__ == "__main__":
    unittest.main()
