"""
RPT-02 (founder decision): the signed report carries the PLATFORM SAMPLE ID and an approved privacy-preserving patient identifier,
never the full name. Only the first is implemented; the patient identifier's FORMAT is an external approval (Clinical and
Legal/Privacy) that has not been given, so no patient identifier is derived, guessed or printed.

This file pins the renderer side (the clinical service's side is `clinical/tests/test_stab_rpt02_platform_sample_id.py`):

  * with `identity.platform_sample_id` in the render input, the signed JSON carries it and BOTH PDFs print it on its own
    "Platform Sample ID" row, next to (not instead of) the VCF-derived "Sample ID";
  * without it, nothing changes: no key in the JSON, no row in either PDF;
  * it is not part of the content hash (the clinical content is what the hash covers; the stored artefact's own SHA-256 binds the
    printed identity), so the sealed canonical hash still verifies;
  * a patient's full name is never in the render input and never in the output.
"""

import copy
import json
import os
import tempfile
import unittest

from pypdf import PdfReader

from report.final_render_cli import render
from report.models import compute_content_hash
from tests.test_signoff import _make_document

PLATFORM_ID = "7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11"


def _payload(identity=None):
    payload = {
        "document": _make_document(),
        "signer": {"full_name": "Dr Identity Check", "registration_number": "REG-2", "hospital": "Test Hospital"},
        "reviewed_at": "2026-01-02T03:04:05+00:00",
        "overrides": [],
    }
    if identity is not None:
        payload["identity"] = identity
    return payload


def _text(path):
    return "\n".join(page.extract_text() for page in PdfReader(path).pages)


def _flat(text):
    return "".join(text.split())


class TestThePlatformSampleIdOnTheFinalReport(unittest.TestCase):
    def _render(self, identity=None):
        out = tempfile.mkdtemp(prefix="rpt02-")
        meta = render(_payload(identity), out)
        with open(os.path.join(out, "signed_results.json"), encoding="utf-8") as fh:
            document = json.load(fh)
        return out, meta, document

    def test_with_the_identity_the_json_and_both_pdfs_carry_the_platform_sample_id(self):
        out, _, document = self._render({"platform_sample_id": PLATFORM_ID})
        self.assertEqual(document["platform_sample_id"], PLATFORM_ID)
        for name in ("full.pdf", "short.pdf"):
            with self.subTest(pdf=name):
                text = _text(os.path.join(out, name))
                self.assertIn("Platform Sample ID", text)
                self.assertIn(_flat(PLATFORM_ID), _flat(text))

    def test_it_is_shown_in_addition_to_the_vcf_derived_sample_id_not_instead_of_it(self):
        out, _, document = self._render({"platform_sample_id": PLATFORM_ID})
        for name in ("full.pdf", "short.pdf"):
            text = _text(os.path.join(out, name))
            self.assertIn("Sample ID", text)
            self.assertIn("Platform Sample ID", text)
            for sample in document.get("vcf_samples") or []:
                self.assertIn(_flat(sample), _flat(text))

    def test_without_the_identity_nothing_changes(self):
        for identity in (None, {}, {"platform_sample_id": ""}):
            with self.subTest(identity=identity):
                out, _, document = self._render(identity)
                self.assertNotIn("platform_sample_id", document)
                for name in ("full.pdf", "short.pdf"):
                    self.assertNotIn("Platform Sample ID", _text(os.path.join(out, name)))

    def test_it_is_not_part_of_the_content_hash_so_the_sealed_canonical_hash_still_verifies(self):
        _, meta_with, document_with = self._render({"platform_sample_id": PLATFORM_ID})
        _, meta_without, document_without = self._render(None)
        self.assertEqual(meta_with["content_hash"], meta_without["content_hash"])
        stripped = copy.deepcopy(document_with)
        stripped.pop("platform_sample_id")
        self.assertEqual(compute_content_hash(document_with), compute_content_hash(stripped))
        self.assertEqual(compute_content_hash(document_with), document_with["content_hash"])

    def test_no_patient_name_reaches_the_output(self):
        """The render input has no patient-name field and the patient block stays the de-identified default plus the physician."""
        out, _, document = self._render({"platform_sample_id": PLATFORM_ID})
        blob = json.dumps(document)
        self.assertNotIn("patient_name", blob)
        for name in ("full.pdf", "short.pdf"):
            text = _text(os.path.join(out, name))
            self.assertIn("De-identified", text)
            self.assertNotIn("Patient Name", text)


if __name__ == "__main__":
    unittest.main()
