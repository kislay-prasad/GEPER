"""
RPT-20 (founder-approved approach): the patient metadata a signed report prints is bound into the signed manifest and the content hash.

  * `report/patient_binding.py`: the digest of the PRINTED patient block, normalised as the renderer normalises it.
  * content hash version 3 covers it; versions 1 and 2 are untouched (nothing signed earlier is rewritten or stops verifying).
  * `approve` records it in the document and the manifest; editing the metadata afterwards is refused by the status check and by
    `refresh_revision` (the latter in api/tests/test_report_revision_refresh_patient_binding.py, against a real clinical service);
    a report signed before RPT-20 has no digest and is not checked.
  * a legitimate change is a NEW REPORT VERSION: the refusal says so, and the signed original and its audit trail are left alone.
"""

import copy
import json
import os

import pytest

from report.models import (
    CONTENT_HASH_VERSION,
    LEGACY_CONTENT_HASH_VERSION,
    compute_content_hash,
    content_hash_version_of,
    verify_content_hash,
)
from report.patient_binding import canonical_patient_block, patient_meta_sha256
from review import signoff as s
from review import signoff_status as st
from tests.test_signoff import _make_document, _write_run

IDENTITY = ("Dr. Rajesh Sharma", "MCI-12345", "AIIMS Delhi")


@pytest.fixture()
def run(tmp_path):
    return _write_run(str(tmp_path))


def _meta_path(run):
    return os.path.join(run, s.PATIENT_META_FILENAME)


def _edit_meta(run, **changes):
    with open(_meta_path(run), encoding="utf-8") as fh:
        meta = json.load(fh)
    meta.update(changes)
    with open(_meta_path(run), "w", encoding="utf-8") as fh:
        json.dump(meta, fh)


def _manifest(run):
    with open(os.path.join(run, s.MANIFEST_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


def _document(run):
    with open(os.path.join(run, s.RESULTS_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


class TestTheDigestOfThePrintedPatientBlock:
    def test_whitespace_and_empty_values_are_not_changes(self):
        base = {"patient_name": "Asha Rao", "dob": "1990-01-01", "gender": "F", "physician": "Dr X"}
        assert patient_meta_sha256(base) == patient_meta_sha256(
            {"patient_name": "  Asha Rao ", "dob": " 1990-01-01", "gender": "F ", "physician": " Dr X "}
        )
        assert patient_meta_sha256(None) == patient_meta_sha256({}) == patient_meta_sha256({"patient_name": "  "})
        assert patient_meta_sha256({"consent": {"clinical_reporting": True}}) == patient_meta_sha256({})

    @pytest.mark.parametrize(
        "field,value",
        [("patient_name", "Asha Roy"), ("dob", "1990-01-02"), ("gender", "M"), ("physician", "Dr Y")],
    )
    def test_every_printed_field_is_covered(self, field, value):
        base = {"patient_name": "Asha Rao", "dob": "1990-01-01", "gender": "F", "physician": "Dr X"}
        assert patient_meta_sha256({**base, field: value}) != patient_meta_sha256(base)

    def test_a_deidentified_report_does_not_print_dob_or_gender_so_they_are_not_part_of_the_digest(self):
        assert patient_meta_sha256({"dob": "1990-01-01", "gender": "F", "physician": "Dr X"}) == patient_meta_sha256(
            {"physician": "Dr X"}
        )
        assert canonical_patient_block({"dob": "1990-01-01"})["dob"] is None

    def test_it_is_a_64_hex_digest(self):
        digest = patient_meta_sha256({"physician": "Dr X"})
        assert len(digest) == 64 and int(digest, 16) >= 0


class TestHashVersionThree:
    def test_new_approvals_are_sealed_under_version_three(self):
        assert CONTENT_HASH_VERSION == 3

    def test_the_digest_is_part_of_the_version_three_hash_and_not_of_earlier_versions(self):
        document = copy.deepcopy(_make_document())
        document["content_hash_version"] = 3
        document["patient_meta_sha256"] = "a" * 64
        v3 = compute_content_hash(document)
        document["patient_meta_sha256"] = "b" * 64
        assert compute_content_hash(document) != v3, "changing the bound digest changes the version-3 hash"
        del document["patient_meta_sha256"]
        assert compute_content_hash(document) != v3, "removing it does too"
        for version in (1, 2):
            with_digest = {**document, "patient_meta_sha256": "a" * 64, "content_hash_version": version}
            without = {k: v for k, v in with_digest.items() if k != "patient_meta_sha256"}
            assert compute_content_hash(with_digest) == compute_content_hash(without), f"v{version} is untouched"

    def test_a_report_signed_under_an_earlier_version_still_verifies_exactly_as_before(self):
        for version in (None, 1, 2):
            document = copy.deepcopy(_make_document())
            if version:
                document["content_hash_version"] = version
            digest = compute_content_hash(document)
            assert content_hash_version_of(document) == (version or LEGACY_CONTENT_HASH_VERSION)
            assert verify_content_hash(document, digest)

    def test_an_unknown_version_still_never_verifies(self):
        document = {**_make_document(), "content_hash_version": 4}
        assert content_hash_version_of(document) is None
        assert not verify_content_hash(document, "0" * 64)


class TestApproveBindsThePatientBlock:
    def test_the_document_and_the_manifest_carry_the_digest_of_what_the_pdfs_were_rendered_from(self, run):
        _edit_meta_before = {"patient_name": "Asha Rao", "dob": "1990-01-01", "gender": "F"}
        with open(_meta_path(run), "w", encoding="utf-8") as fh:
            json.dump(_edit_meta_before, fh)
        manifest = s.approve(run, *IDENTITY)
        with open(_meta_path(run), encoding="utf-8") as fh:
            printed = json.load(fh)
        expected = patient_meta_sha256(printed)
        assert (
            printed["patient_name"] == "Asha Rao" and printed["physician"]
        )  # approve added the physician; the rest stands
        assert manifest["patient_meta_sha256"] == expected == _manifest(run)["patient_meta_sha256"]
        document = _document(run)
        assert document["patient_meta_sha256"] == expected and document["content_hash_version"] == 3
        assert verify_content_hash(document, document["content_hash"])
        assert manifest["content_hash"] == document["content_hash"]

    def test_a_report_with_no_patient_metadata_binds_the_physician_only_block(self, run):
        manifest = s.approve(run, *IDENTITY)
        with open(_meta_path(run), encoding="utf-8") as fh:
            assert set(json.load(fh)) == {"physician"}
        assert manifest["patient_meta_sha256"] == patient_meta_sha256({"physician": IDENTITY_PHYSICIAN(run)})

    def test_the_document_hash_changes_if_the_bound_digest_is_altered_after_signing(self, run):
        s.approve(run, *IDENTITY)
        document = _document(run)
        document["patient_meta_sha256"] = "0" * 64
        assert not verify_content_hash(document, document["content_hash"])


def IDENTITY_PHYSICIAN(run):  # noqa: N802 - reads back what approve wrote, rather than re-deriving the string here
    with open(_meta_path(run), encoding="utf-8") as fh:
        return json.load(fh)["physician"]


class TestAnEditAfterSignOffIsRefused:
    def test_an_untouched_report_has_no_problem(self, run):
        manifest = s.approve(run, *IDENTITY)
        assert s.patient_meta_binding_problem(run, manifest) is None
        assert st.inspect_local(run).patient_meta_changed is False

    @pytest.mark.parametrize(
        "changes",
        [
            {"patient_name": "Mallory Tampered"},
            {"dob": "1980-05-05", "patient_name": "X"},
            {"physician": "Dr Someone Else"},
        ],
    )
    def test_an_edit_that_changes_what_would_be_printed_is_refused_and_visible_in_the_status(self, run, changes):
        manifest = s.approve(run, *IDENTITY)
        _edit_meta(run, **changes)
        assert "no longer describes the patient block" in (s.patient_meta_binding_problem(run, manifest) or "")
        facts = st.inspect_local(run)
        assert facts.patient_meta_changed is True
        assert facts.manifest == "valid", (
            "the signed files still verify; only deriving a new document from the file is refused"
        )

    def test_a_whitespace_only_edit_is_not_a_change(self, run):
        manifest = s.approve(run, *IDENTITY)
        with open(_meta_path(run), encoding="utf-8") as fh:
            meta = json.load(fh)
        meta["physician"] = f"  {meta['physician']}  "
        with open(_meta_path(run), "w", encoding="utf-8") as fh:
            json.dump(meta, fh)
        assert s.patient_meta_binding_problem(run, manifest) is None

    def test_deleting_or_corrupting_the_file_is_refused_too(self, run):
        manifest = s.approve(run, *IDENTITY)
        with open(_meta_path(run), "w", encoding="utf-8") as fh:
            fh.write("{not json")
        assert s.patient_meta_binding_problem(run, manifest)
        os.remove(_meta_path(run))
        assert s.patient_meta_binding_problem(run, manifest), (
            "the signed block had a physician; an absent file prints none"
        )

    def test_a_report_signed_before_rpt20_has_no_digest_and_is_not_checked_nothing_is_rewritten(self, run):
        manifest = s.approve(run, *IDENTITY)
        legacy = {k: v for k, v in manifest.items() if k != "patient_meta_sha256"}
        _edit_meta(run, patient_name="Edited Later")
        assert s.patient_meta_binding_problem(run, legacy) is None
        assert manifest["patient_meta_sha256"], (
            "guard: the current manifest does carry one, so the line above is the legacy path"
        )

    def test_the_signed_files_are_not_modified_by_the_check(self, run):
        manifest = s.approve(run, *IDENTITY)
        before = {
            n: open(os.path.join(run, n), "rb").read()
            for n in (s.RESULTS_FILENAME, s.FULL_PDF_FILENAME, s.MANIFEST_FILENAME)
        }
        _edit_meta(run, patient_name="Mallory")
        s.patient_meta_binding_problem(run, manifest)
        st.inspect_local(run)
        after = {n: open(os.path.join(run, n), "rb").read() for n in before}
        assert before == after


class TestWhatTheLocalBindingDoesNotDefend:
    """Pinned from the closure security review so the documentation cannot drift: an UNLINKED run's manifest is not signed. Someone
    with write access to the run directory who rewrites the metadata, the document, the hash, the PDFs and the manifest consistently
    defeats every local check (RPT-20's binding stops accidental or unauthorised edits of the metadata file, not that adversary).
    For a LINKED run the clinical service holds the authoritative hash of the signed results, and the export gate compares against
    it (see report/export_lims.py); that, not this binding, is what protects a released report."""

    def test_a_consistent_rewrite_of_the_local_files_is_not_detected_locally(self, run):
        manifest = s.approve(run, *IDENTITY)
        _edit_meta(run, patient_name="Rewritten Consistently")
        with open(_meta_path(run), encoding="utf-8") as fh:
            new_digest = patient_meta_sha256(json.load(fh))
        document = _document(run)
        document["patient_meta_sha256"] = new_digest
        document["content_hash"] = compute_content_hash(document)
        with open(os.path.join(run, s.RESULTS_FILENAME), "w", encoding="utf-8") as fh:
            json.dump(document, fh, indent=2)
        forged = {**manifest, "patient_meta_sha256": new_digest, "content_hash": document["content_hash"]}
        assert s.patient_meta_binding_problem(run, forged) is None
