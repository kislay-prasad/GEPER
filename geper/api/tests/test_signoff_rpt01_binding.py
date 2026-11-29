"""
api/tests/test_signoff_rpt01_binding.py
───────────────────────────────────────
RPT-01 (founder decision): the report the SERVER stores and the report the PDF is rendered from must be the same document, and the
server verifies that BEFORE it accepts a sign-off; what was actually PRESENTED (signed results JSON, full and short PDF) is then
recorded once, by the Approver who signed. Real in-process clinical service, real database, no database connection from the tool.

  * a local `geper_results.json` that differs from the stored document is refused: nothing recorded, nothing written locally
  * the fields a sign-off or an override layers on (review_status, reviewed_by, overrides ...) do NOT break the match
  * `record_presented_artifacts` stores the hashes of the files on disk, once, for the signing Approver only
  * a directory that no longer matches its own manifest is refused and nothing is sent
"""

from __future__ import annotations

import json
import os

import pytest

from api.tests import test_signoff_clinical_link as _base
from api.tests import test_signoff_over_http as _h
from review import signoff as s
from utils.exceptions import SignoffError

dao = _base.dao
service = _h.service
URL = _h.URL
clinical = _base.clinical
run_dir = _base.run_dir
linked_run_dir = _base.linked_run_dir
draft_linked_run_dir = _base.draft_linked_run_dir
preparer_creds = _base.preparer_creds
creds = _base.creds
_wire = _h._wire
_directory_state = _base._directory_state
_report_row = _base._report_row
REASON = _h.REASON


def _rewrite_results(output_dir, mutate):
    path = os.path.join(output_dir, s.RESULTS_FILENAME)
    with open(path, "r", encoding="utf-8") as fh:
        document = json.load(fh)
    mutate(document)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(document, fh)


def _artifact_rows(conn, report_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT document_sha256, results_json_sha256, full_pdf_sha256, short_pdf_sha256, recorded_by "
            "FROM report_presented_artifacts WHERE report_id = %s",
            (report_id,),
        )
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_a_run_directory_that_differs_from_the_stored_document_is_refused_and_nothing_is_written(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)
    _rewrite_results(
        linked_run_dir, lambda d: d.update(assembly="GRCh37")
    )  # an engine-output field, not a sign-off field
    before = _directory_state(linked_run_dir)
    with pytest.raises(ValueError, match="not the document the server stores"):
        s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    assert _directory_state(linked_run_dir) == before, "a refused sign-off writes no local file"
    assert _report_row(clinical_conn, clinical["report_id"])[0] == "under_review", "and records nothing on the server"


def test_a_removed_variant_is_refused_too(linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch):
    _wire(monkeypatch, service)
    # (variant_count is kept consistent: RPT-10 refuses an inconsistent count before the server comparison this test is about)
    _rewrite_results(linked_run_dir, lambda d: (d["variants"].pop(), d.update(variant_count=len(d["variants"]))))
    with pytest.raises(ValueError, match="not the document the server stores"):
        s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    assert _report_row(clinical_conn, clinical["report_id"])[0] == "under_review"


def test_the_fields_a_signoff_or_an_override_adds_locally_do_not_break_the_match(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)

    def layered(document):
        document["review_status"] = "draft"
        document["reviewed_by"] = "someone"
        document["variants"][0]["overrides"] = [{"new_classification": "Pathogenic", "reason": "clinician"}]
        document["variants"][0]["candidate_interpretation"].setdefault("acmg_classification", {})[
            "clinician_override"
        ] = {"x": 1}

    _rewrite_results(linked_run_dir, layered)
    s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    assert _report_row(clinical_conn, clinical["report_id"])[0] == "approved"


def test_presented_artifacts_are_recorded_once_from_the_files_on_disk_by_the_signing_approver(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)
    manifest = s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    assert _artifact_rows(clinical_conn, clinical["report_id"]) == []
    recorded = s.record_presented_artifacts(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    assert recorded["report_id"] == str(clinical["report_id"])
    ((doc, results, full, short, by),) = _artifact_rows(clinical_conn, clinical["report_id"])
    assert (results, full, short) == (
        manifest["results_json_sha256"],
        manifest["pdf_sha256"],
        manifest["short_pdf_sha256"],
    )
    assert doc == s.document_binding_sha256(_base._make_document())
    assert by == clinical["signatory"].user_id
    with pytest.raises(ValueError):  # once only
        s.record_presented_artifacts(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    assert len(_artifact_rows(clinical_conn, clinical["report_id"])) == 1


def test_someone_other_than_the_signing_approver_cannot_record_them(
    linked_run_dir, clinical, clinical_conn, service, creds, preparer_creds, monkeypatch
):
    from clinical.data_access import AuthorizationError

    _wire(monkeypatch, service)
    s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    with pytest.raises((AuthorizationError, ValueError)):
        s.record_presented_artifacts(linked_run_dir, clinical_credentials=preparer_creds, clinical_url=URL)
    assert _artifact_rows(clinical_conn, clinical["report_id"]) == []


def test_a_directory_that_no_longer_matches_its_manifest_sends_nothing(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)
    s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    with open(os.path.join(linked_run_dir, s.FULL_PDF_FILENAME), "ab") as fh:
        fh.write(b"tampered")
    with pytest.raises(SignoffError, match="no longer match"):
        s.record_presented_artifacts(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    assert _artifact_rows(clinical_conn, clinical["report_id"]) == []


def test_an_unsigned_or_unlinked_run_has_nothing_to_record(linked_run_dir, creds, service, monkeypatch, tmp_path):
    _wire(monkeypatch, service)
    with pytest.raises(SignoffError, match="not been approved"):
        s.record_presented_artifacts(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    unlinked = tmp_path / "unlinked"
    unlinked.mkdir()
    (unlinked / s.RESULTS_FILENAME).write_text(json.dumps(_base._make_document()), encoding="utf-8")
    with pytest.raises(SignoffError, match="not linked"):
        s.record_presented_artifacts(str(unlinked), clinical_credentials=creds, clinical_url=URL)
