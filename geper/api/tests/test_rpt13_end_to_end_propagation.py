"""
RPT-13 (FOUNDER DECISION, Option A) END TO END: a REAL linked run, signed through the real linked path against a real clinical
service (PostgreSQL), then the REPORT IS RETRACTED on the server, and the propagation to the files already on disk is exercised with
the real status read (no stubbed revision):

  * before any operator action the signed files are byte-identical and carry no signal (the documented design), and `list-pending`
    without credentials says "unknown", never "not retracted";
  * `refresh-revision` (an operator action) writes the SIGNED revocation notice next to the run and REGISTERS it in the status record
    (its SHA-256), leaves the signed originals and the manifest byte-identical, and the manifest still verifies;
  * from then on EVERY local gate refuses with no server at all (require_reviewed, both LIMS exports, list-pending, status);
  * the LIMS export of a linked run (the automatic refresh) learns of the retraction from the real service, writes the notice by itself
    and refuses; a credentialed `list-pending` does the same;
  * the retraction on the SERVER already refuses the staff artefact download and every release: tested in
    clinical/tests/test_closure_rpt13_retraction_propagation.py.
"""

import hashlib
import json
import os

import pytest

from api.tests.test_report_revision_refresh import (  # noqa: F401  (fixtures and helpers)
    SIGNED_FILES,
    _refresh,
    _retract,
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
from report import export_lims as lims
from report.export_lims import LIMSExportBlockedError
from review import manifest_signing as ms
from review import revocation as rv
from review import signoff as s
from review import signoff_status as st
from utils.exceptions import SignoffError

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

NOTICE = rv.REVOCATION_NOTICE_FILENAME


def _hashes(directory):
    return {
        name: hashlib.sha256(open(os.path.join(directory, name), "rb").read()).hexdigest()
        for name in (s.RESULTS_FILENAME, s.FULL_PDF_FILENAME, s.SHORT_PDF_FILENAME, s.MANIFEST_FILENAME)
    }


def _document(directory):
    with open(os.path.join(directory, s.RESULTS_FILENAME), encoding="utf-8") as fh:
        return json.load(fh)


class _Args:
    clinical_url = None


def test_the_whole_timeline_on_a_real_run(signed, clinical, dao, creds, tmp_path, monkeypatch):
    run = signed
    originals = _hashes(run)
    document = _document(run)

    # ── released and signed: nothing recorded locally yet ──
    assert rv.revocation_state(run)["revoked"] is False

    # ── THE RETRACTION happens on the server ──
    _retract(clinical, dao)

    # before any operator action: nothing on disk says so (documented by design) and list-pending says UNKNOWN, never not-retracted
    assert _hashes(run) == originals and not os.path.exists(os.path.join(run, NOTICE))
    (row,) = s.list_pending(os.path.dirname(run), show_all=True)
    assert row["retraction"] == "unknown" and row["status"] == "REVIEWED"

    # ── refresh-revision: the notice is written, signed, registered; the signed originals are untouched ──
    result = _refresh(run, dao, creds)
    assert result["is_retracted"] is True and result["revocation_notice"] == NOTICE
    assert _hashes(run) == originals, "the signed results, both PDFs and the manifest are byte-identical"
    assert ms.verify_manifest_file(run).key_status == "active"
    state = rv.revocation_state(run)
    assert state["revoked"] and state["signature"] == "verified" and state["report_id"] == str(clinical["report_id"])
    record = json.load(open(os.path.join(run, s.REVISION_STATUS_FILENAME), encoding="utf-8"))
    assert record["is_retracted"] is True
    assert record["revocation_notice"] == {
        "filename": NOTICE,
        "sha256": hashlib.sha256(open(os.path.join(run, NOTICE), "rb").read()).hexdigest(),
    }
    assert "wrong sample" not in open(os.path.join(run, NOTICE), encoding="utf-8").read()  # no clinical reason on disk in the notice

    # ── from now on EVERY local gate refuses with no server and no credentials ──
    with pytest.raises(SignoffError, match="RETRACTED"):
        s.require_reviewed(document, consumer="LIMS export", output_dir=run)
    for export, name in ((lims.export_lims_json, "x.json"), (lims.export_lims_csv, "x.csv")):
        with pytest.raises(LIMSExportBlockedError, match="RETRACTED"):
            export(document, os.path.join(run, name), run_dir=run)
        assert not os.path.exists(os.path.join(run, name))
    (row,) = s.list_pending(os.path.dirname(run), show_all=True)
    assert (row["status"], row["retraction_source"]) == ("RETRACTED", "revocation_notice")
    result = st.run_status(run)
    assert (result.group, result.code) == ("INVESTIGATE", "RETRACTED_RECORDED_ON_DISK")
    with pytest.raises(SignoffError, match="RETRACTED"):
        s.prepare(run, clinical_credentials=creds, clinical_reason="r", clinical_data_access=dao)


def test_the_export_of_a_linked_run_learns_of_the_retraction_from_the_real_service_and_writes_the_notice_itself(
    signed, clinical, dao, creds, monkeypatch
):
    run = signed
    document = _document(run)
    real = s.fetch_linked_revision_status
    monkeypatch.setattr(s, "fetch_linked_revision_status", lambda link, credentials, data_access=None, clinical_url=None: real(link, credentials, dao, None))
    clean = lims._status_for_cli_export(run, _Args(), lambda args: creds, document)
    assert clean.is_retracted is False and not os.path.exists(os.path.join(run, NOTICE))
    _retract(clinical, dao)
    status = lims._status_for_cli_export(run, _Args(), lambda args: creds, document)
    assert status.is_retracted is True
    assert rv.revocation_state(run)["signature"] == "verified"  # written automatically, by the export, not by an operator command
    with pytest.raises(LIMSExportBlockedError, match="RETRACTED"):
        lims.export_lims_json(document, os.path.join(run, "x.json"), run_dir=run, report_status=status)


def test_a_credentialed_list_pending_against_the_real_service_writes_the_notice(signed, clinical, dao, creds, tmp_path):
    run = signed
    _retract(clinical, dao)
    (row,) = s.list_pending(os.path.dirname(run), show_all=True, clinical_credentials=creds, clinical_data_access=dao)
    assert row["retraction"] == "retracted" and row["retraction_source"] == "clinical_service"
    assert rv.revocation_state(run)["signature"] == "verified"


def test_an_export_without_a_reachable_service_is_refused_for_a_linked_run(signed, creds, monkeypatch):
    run = signed
    document = _document(run)

    def down(link, credentials, data_access=None, clinical_url=None):
        raise SignoffError("clinical service unreachable")

    monkeypatch.setattr(s, "fetch_linked_revision_status", down)
    with pytest.raises(LIMSExportBlockedError):
        lims._status_for_cli_export(run, _Args(), lambda args: creds, document)
    with pytest.raises(LIMSExportBlockedError, match="status"):
        lims.export_lims_json(document, os.path.join(run, "x.json"), run_dir=run)  # no status object at all: refused
