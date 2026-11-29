"""
report/patient_binding.py
─────────────────────────
RPT-20 (founder-approved approach): the patient metadata a signed report prints is BOUND into the signed manifest and the content hash.

`patient_meta_sha256(raw)` is the ONE definition of "the same patient metadata". It is a digest of the fields the report PRINTS about
the patient (name, date of birth, gender, referring physician), normalised exactly as `report/summary.py::_parse_patient_meta`
normalises them, so that a whitespace-only edit is not a change and an edit that alters what is printed always is:

  * values are stripped; an empty value is "not given";
  * with no usable `patient_name` the report is de-identified: date of birth and gender are not printed and are therefore not part of
    the digest either (the physician still is, as `_parse_patient_meta` also keeps it for a de-identified report).

Consent is NOT part of it: the reports take consent from the results document (`_document_consent`), which the content hash covers.
Absent metadata and a de-identified report with no physician have the same digest: both print the same patient block.

Pure standard library: this module is imported by the hash code and by the server-side renderer, and must not pull in the report stack.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Optional

_FIELDS = ("patient_name", "dob", "gender", "physician")


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def canonical_patient_block(raw: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """The printed patient block of `raw` (a patient-metadata mapping, or None), normalised."""
    raw = raw if isinstance(raw, dict) else {}
    name = _clean(raw.get("patient_name"))
    block: Dict[str, Optional[str]] = {
        "patient_name": name,
        "dob": _clean(raw.get("dob")) if name else None,
        "gender": _clean(raw.get("gender")) if name else None,
        "physician": _clean(raw.get("physician")),
    }
    return {field: block[field] for field in _FIELDS}


def patient_meta_sha256(raw: Optional[Dict[str, Any]]) -> str:
    """SHA-256 (hex) of the canonical form of the printed patient block."""
    canonical = json.dumps(canonical_patient_block(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
