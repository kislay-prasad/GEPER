"""
RPT-20 on a LINKED, signed run, against a real clinical service: the current-status copy `refresh_revision` renders must print the
patient block that was signed. Before this, editing `geper_patient_meta.json` after sign-off put a patient name in the derived
copy that the signed PDF never carried (reproduced in the closure review). Now such an edit is refused, nothing is written, the
signed report and its audit trail stay as they are, and the message says a legitimate correction is a NEW REPORT VERSION.
"""

import json
import os

import pytest

from api.tests.test_report_revision_refresh import (  # noqa: F401  (fixtures and helpers)
    DERIVED_FILES,
    SIGNED_FILES,
    _audit,
    _read,
    _refresh,
    _snapshot,
    clinical,
    creds,
    dao,
    draft_linked_run_dir,
    linked_run_dir,
    preparer_creds,
    run_dir,
    signed,
)
from review import signoff as s
from utils.exceptions import SignoffError

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811


def _edit_meta(directory, **changes):
    path = os.path.join(directory, s.PATIENT_META_FILENAME)
    with open(path, encoding="utf-8") as fh:
        meta = json.load(fh)
    meta.update(changes)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh)


def _derived_present(directory):
    return [name for name in DERIVED_FILES if os.path.exists(os.path.join(directory, name))]


def test_the_manifest_of_a_linked_signoff_carries_the_digest_of_the_server_rendered_patient_block(signed):
    manifest = json.loads(_read(os.path.join(signed, s.MANIFEST_FILENAME)))
    assert len(manifest["patient_meta_sha256"]) == 64
    assert s.patient_meta_binding_problem(signed, manifest) is None


def test_an_untouched_run_refreshes_as_before(signed, dao, creds):
    _refresh(signed, dao, creds)
    assert len(_derived_present(signed)) == len(DERIVED_FILES)


@pytest.mark.parametrize("changes", [{"patient_name": "Mallory Tampered"}, {"physician": "Dr Someone Else"}])
def test_an_edit_of_the_patient_metadata_after_signoff_is_refused_and_nothing_is_written(signed, dao, creds, changes):
    before = _snapshot(signed, SIGNED_FILES)
    _edit_meta(signed, **changes)
    with pytest.raises(SignoffError, match="NEW REPORT VERSION"):
        _refresh(signed, dao, creds)
    assert _derived_present(signed) == [], "no current-status copy was derived from the edited metadata"
    assert _snapshot(signed, SIGNED_FILES) == before, (
        "the signed originals and the manifest are byte for byte unchanged"
    )
    last = _audit(signed)[-1]
    assert last["action"] == "revision_refresh_failed" and last["outcome"] == "error"


def test_a_whitespace_only_edit_is_not_a_change(signed, dao, creds):
    path = os.path.join(signed, s.PATIENT_META_FILENAME)
    with open(path, encoding="utf-8") as fh:
        meta = json.load(fh)
    meta["physician"] = f" {meta['physician']} "
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh)
    _refresh(signed, dao, creds)
    assert len(_derived_present(signed)) == len(DERIVED_FILES)


def test_a_report_signed_before_the_binding_is_not_rewritten_or_refused(signed, dao, creds):
    """A manifest without the key is the shape every earlier report has. It is not touched (that would rewrite a signed report),
    and the metadata check does not apply to it."""
    manifest_path = os.path.join(signed, s.MANIFEST_FILENAME)
    manifest = json.loads(_read(manifest_path))
    assert "patient_meta_sha256" in manifest
    legacy = {k: v for k, v in manifest.items() if k != "patient_meta_sha256"}
    assert s.patient_meta_binding_problem(signed, legacy) is None
