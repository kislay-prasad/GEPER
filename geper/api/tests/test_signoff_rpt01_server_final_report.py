"""
RPT-01 (founder decision), the TOOL side: a linked run is signed off, then the SERVER generates and stores the final signed report
and the tool publishes exactly those bytes after verifying them against the hashes the server recorded; if anything fails after
the approval, the report stays approved and `finalise` recovers. Real in-process clinical service, real database, real renderer.
"""

from __future__ import annotations

import hashlib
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


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


_STORE = {}


@pytest.fixture(autouse=True)
def _immutable_artifact_store(monkeypatch):
    """D-07: the in-process clinical service writes the final artefacts to an immutable store. The test double stands in for it (it is
    NOT a real provider); the tool under test downloads over HTTP exactly as in production, so what is checked is unchanged."""
    from clinical.artifact_store import InMemoryObjectStore
    from clinical.data_access import DataAccess

    store = InMemoryObjectStore()
    monkeypatch.setattr(DataAccess, "_artifact_settings", lambda self: (store, 7))
    _STORE["store"] = store
    return store


def _final_row(conn, report_id):
    """(full_pdf, short_pdf, results_json, their three hashes, document hash) for the report, the BYTES read back from the store by
    the recorded key and version (the table holds references and hashes only)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT full_pdf_key, full_pdf_version_id, short_pdf_key, short_pdf_version_id, results_json_key, results_json_version_id, "
            "full_pdf_sha256, short_pdf_sha256, results_json_sha256, document_sha256 "
            "FROM report_final_artifacts WHERE report_id = %s",
            (report_id,),
        )
        rows = cur.fetchall()
    conn.commit()
    store = _STORE["store"]
    return [
        (store.read(r[0], r[1]), store.read(r[2], r[3]), store.read(r[4], r[5]), r[6], r[7], r[8], r[9]) for r in rows
    ]


def test_the_files_the_tool_publishes_are_the_servers_stored_bytes_and_the_manifest_keeps_both_integrity_records(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)
    manifest = s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    ((full, short, results, h_full, h_short, h_results, doc_hash),) = _final_row(clinical_conn, clinical["report_id"])
    assert open(os.path.join(linked_run_dir, s.FULL_PDF_FILENAME), "rb").read() == bytes(full)
    assert open(os.path.join(linked_run_dir, s.SHORT_PDF_FILENAME), "rb").read() == bytes(short)
    assert open(os.path.join(linked_run_dir, s.RESULTS_FILENAME), "rb").read() == bytes(results)
    assert (manifest["pdf_sha256"], manifest["short_pdf_sha256"], manifest["results_json_sha256"]) == (
        h_full,
        h_short,
        h_results,
    )
    final = manifest["clinical"]["final_report"]
    assert final["document_sha256"] == doc_hash and final["full_pdf_sha256"] == h_full
    assert doc_hash not in (h_full, h_short, h_results), (
        "the pre-sign-off content hash and the final-file hashes are distinct"
    )
    on_disk = json.load(open(os.path.join(linked_run_dir, s.MANIFEST_FILENAME)))
    assert on_disk["clinical"]["final_report"] == final


def test_a_download_that_does_not_match_the_recorded_hash_is_never_written_and_finalise_recovers(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    _wire(monkeypatch, service)
    from review.clinical_http import HttpClinicalDataAccess

    real = HttpClinicalDataAccess.get_final_report_artifact

    def corrupt(self, session, report_id, kind):
        data, digest = real(self, session, report_id, kind)
        return (data + b"x" if kind == "full-pdf" else data), digest

    monkeypatch.setattr(HttpClinicalDataAccess, "get_final_report_artifact", corrupt)
    before = _directory_state(linked_run_dir)
    with pytest.raises(SignoffError, match="does not match the hash.*IS approved.*finalise"):
        s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    assert _directory_state(linked_run_dir) == before, "nothing is written when a download does not verify"
    assert _report_row(clinical_conn, clinical["report_id"])[0] == "approved", "the approval stands"
    assert len(_final_row(clinical_conn, clinical["report_id"])) == 1, "and the server holds the final report"

    monkeypatch.setattr(HttpClinicalDataAccess, "get_final_report_artifact", real)
    manifest = s.finalise(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    ((full, *_),) = _final_row(clinical_conn, clinical["report_id"])
    assert open(os.path.join(linked_run_dir, s.FULL_PDF_FILENAME), "rb").read() == bytes(full)
    assert manifest["clinical"]["final_report"]["full_pdf_sha256"] == _sha(
        os.path.join(linked_run_dir, s.FULL_PDF_FILENAME)
    )


def test_finalise_refuses_an_unsigned_run_a_published_run_and_an_account_that_did_not_sign(
    linked_run_dir, clinical, clinical_conn, service, creds, preparer_creds, monkeypatch
):
    from clinical.data_access import AuthorizationError

    _wire(monkeypatch, service)
    with pytest.raises(SignoffError, match="only an approved report"):
        s.finalise(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    with pytest.raises(SignoffError, match="already has a sign-off manifest"):
        s.finalise(linked_run_dir, clinical_credentials=creds, clinical_url=URL)
    os.remove(os.path.join(linked_run_dir, s.MANIFEST_FILENAME))
    with pytest.raises((AuthorizationError, SignoffError)):
        s.finalise(linked_run_dir, clinical_credentials=preparer_creds, clinical_url=URL)


def test_the_published_pdf_carries_the_signer_from_the_server_record(
    linked_run_dir, clinical, clinical_conn, service, creds, monkeypatch
):
    from pypdf import PdfReader

    _wire(monkeypatch, service)
    s.approve(linked_run_dir, clinical_credentials=creds, clinical_reason=REASON, clinical_url=URL)
    text = "\n".join(p.extract_text() for p in PdfReader(os.path.join(linked_run_dir, s.FULL_PDF_FILENAME)).pages)
    assert _base.SIGNATORY_NAME.split(",")[0] in text and _base.SIGNATORY_REG in text
