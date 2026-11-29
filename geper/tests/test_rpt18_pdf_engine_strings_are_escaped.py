"""RPT-18: engine-supplied strings that contain markup render as text and never abort the PDF."""

import copy
import os
import tempfile

import pytest

from report.summary import generate_pdf
from tests.test_clinician_summary import _DOCUMENT_WITH_FLAGS

HOSTILE = "<br>EVILNEEDLE</b></i>"


def _hostile_document(field):
    doc = copy.deepcopy(_DOCUMENT_WITH_FLAGS)
    if field == "code_version":
        doc["code_version"] = HOSTILE
        return doc
    for variant in doc["variants"]:
        clinical = variant.setdefault("candidate_interpretation", {})
        if field == "classification":
            clinical.setdefault("acmg_classification", {})["classification"] = HOSTILE
        elif field == "confidence_label":
            clinical["confidence"] = {"pending": False, "label": HOSTILE, "score": 55.0}
    return doc


@pytest.mark.parametrize("field", ["code_version", "classification", "confidence_label"])
def test_markup_in_an_engine_string_renders_as_text_and_does_not_abort_the_pdf(field):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "r.pdf")
        generate_pdf(_hostile_document(field), out)  # raised ValueError("No content allowed in br tag") before
        with open(out, "rb") as fh:
            assert fh.read(5) == b"%PDF-"
