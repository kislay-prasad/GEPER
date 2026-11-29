"""
RPT-13 (FOUNDER DECISION, Option A), THE LOCAL HALF: how a retraction reaches the signed files that are ALREADY on disk.

The signed PDFs and JSON cannot be stamped (the manifest hashes them and "the approved report stays byte-identical" is the point). So:

  * a REVOCATION NOTICE (`geper_revocation_notice.json`, signed with the manifest's Ed25519 machinery, fixed non-clinical wording, no
    reason, ids and times only) is written NEXT TO the run by any credentialed operation that learns of the retraction (refresh-revision,
    a LIMS export of a linked run, list-pending with credentials) and an audit line names it;
  * EVERY local gate checks it FIRST, before it believes anything else in the directory: require_reviewed, the LIMS export (JSON and CSV),
    list-pending, status, approve / prepare / finalise / override / record-artifacts;
  * its mere PRESENCE refuses (a retraction is never undone), whatever its content or signature, so a forged, damaged or wrongly
    signed notice can only block, never release;
  * an export of a LINKED run that cannot read the server's status FAILS CLOSED;
  * the signed originals and their manifest are byte-identical before and after, and still verify.

THE RESIDUAL, tested as a residual and not hidden: a copy of the signed files that was already taken elsewhere cannot be recalled; and a
directory from which BOTH the notice and the audit log's line about it are removed looks as it did before the retraction until the next
credentialed check against the clinical service (the server is authoritative for a linked run: the export of such a run fails closed
without that check).
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid

import pytest

from report import export_lims as lims
from report.export_lims import LIMSExportBlockedError
from review import cli
from review import manifest_signing as ms
from review import revocation as rv
from review import signoff as s
from review import signoff_status as st
from review.revision_status import ReportRevisionStatus
from tests.signing_helpers import sign as _signed_for_test
from tests.test_rpt_c_signoff_integrity import (
    CREDS,
    INTERP,
    ORG,
    REPORT,
    _approve,
    _document_of,
    _FakeAccess,
    _link,
    _row,
    _signed_linked_run,
    _snapshot,
)
from tests.test_signoff import _write_run
from utils.exceptions import SignoffError

NOTICE = rv.REVOCATION_NOTICE_FILENAME


def _status(retracted=True):
    return ReportRevisionStatus(
        org_id=ORG,
        interpretation_id=INTERP,
        report_id=REPORT,
        report_state="approved",
        checked_at="2026-11-29T01:00:00+00:00",
        revision={
            "is_retracted": retracted,
            **(
                {
                    "retracted": {
                        "issued_at": "2026-11-01T00:00:00+00:00",
                        "retracted_at": "2026-11-29T00:30:00+00:00",
                        "reason": "SECRET-CLINICAL-REASON-must-never-be-written-to-disk",
                        "retracted_by": "Dr X",
                    }
                }
                if retracted
                else {}
            ),
        },
    )


def _signed_hashes(run):
    return {
        name: hashlib.sha256(open(os.path.join(run, name), "rb").read()).hexdigest()
        for name in (s.RESULTS_FILENAME, s.FULL_PDF_FILENAME, s.SHORT_PDF_FILENAME, s.MANIFEST_FILENAME)
    }


def _notice(run):
    with open(os.path.join(run, NOTICE), encoding="utf-8") as fh:
        return json.load(fh)


def _audit_lines(run):
    with open(os.path.join(run, s.AUDIT_LOG_FILENAME), encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _retract_locally(run):
    """What a credentialed operation does when the clinical service says the report is retracted."""
    return s.record_revocation_from_status(run, _status(True), str(uuid.uuid4()))


# ═══ the notice itself ═══════════════════════════════════════════════════════════════════════════════════════════════════════


def test_the_notice_is_signed_names_only_ids_and_times_and_never_the_reason(tmp_path):
    run = _signed_linked_run(tmp_path)
    result = _retract_locally(run)
    assert result["created"] is True and result["signed"] is True
    notice = _notice(run)
    assert notice["notice"] == rv.NOTICE_TEXT and notice["status"] == "retracted"
    assert (notice["org_id"], notice["interpretation_id"], notice["report_id"]) == (ORG, INTERP, REPORT)
    text = open(os.path.join(run, NOTICE), encoding="utf-8").read()
    assert "SECRET-CLINICAL-REASON" not in text and "Dr X" not in text and "reason" not in notice
    check = ms.verify_body(ms.PURPOSE_REVOCATION, notice, run)
    assert check.key_id.startswith("ed25519-")
    state = rv.revocation_state(run)
    assert state["revoked"] and state["signature"] == "verified" and state["sources"] == ["revocation_notice"]
    line = [e for e in _audit_lines(run) if e["action"] == rv.AUDIT_ACTION]
    assert len(line) == 1 and line[0]["signed"] is True and line[0]["notice_sha256"] == hashlib.sha256(open(os.path.join(run, NOTICE), "rb").read()).hexdigest()


def test_writing_it_is_idempotent_and_never_rewrites_it(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    first = open(os.path.join(run, NOTICE), "rb").read()
    again = _retract_locally(run)
    assert again["created"] is False and open(os.path.join(run, NOTICE), "rb").read() == first
    assert len([e for e in _audit_lines(run) if e["action"] == rv.AUDIT_ACTION]) == 1


def test_a_status_that_is_not_retracted_writes_nothing(tmp_path):
    run = _signed_linked_run(tmp_path)
    assert s.record_revocation_from_status(run, _status(False)) is None
    assert not os.path.exists(os.path.join(run, NOTICE)) and rv.revocation_state(run)["revoked"] is False


def test_the_signed_originals_and_their_manifest_are_byte_identical_and_still_verify(tmp_path):
    run = _signed_linked_run(tmp_path)
    before = _signed_hashes(run)
    _retract_locally(run)
    assert _signed_hashes(run) == before
    assert ms.verify_manifest_file(run).key_status == "active"
    assert s._publication_problems(run, _document_of(run)) == []  # the publication is still internally consistent: only the notice refuses


# ═══ every local gate checks it FIRST ═══════════════════════════════════════════════════════════════════════════════════════


def test_require_reviewed_refuses_first_even_when_everything_else_in_the_directory_is_wrong(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    os.remove(os.path.join(run, s.MANIFEST_FILENAME))  # the manifest is GONE: the retraction, not the missing manifest, is the answer
    with pytest.raises(SignoffError) as caught:
        s.require_reviewed(_document_of(run), consumer="LIMS export", output_dir=run)
    assert "RETRACTED" in str(caught.value) and "manifest_missing" not in str(caught.value)
    assert "SECRET" not in str(caught.value)


def test_both_lims_exports_refuse_without_any_server_and_write_nothing(tmp_path):
    run = _signed_linked_run(tmp_path)
    document = _document_of(run)
    _retract_locally(run)
    for fn, name in ((lims.export_lims_json, "x.json"), (lims.export_lims_csv, "x.csv")):
        out = os.path.join(run, name)
        with pytest.raises(LIMSExportBlockedError, match="RETRACTED"):
            fn(document, out, run_dir=run)  # no report_status, no credentials: the notice is checked first
        assert not os.path.exists(out)
    assert _audit_lines(run)[-1]["action"] == "export_blocked"


def test_list_pending_without_credentials_shows_retracted_from_the_notice(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    row = _row(tmp_path)
    assert (row["status"], row["retraction"], row["retraction_source"]) == ("RETRACTED", "retracted", "revocation_notice")
    assert "verified" in row["retraction_note"]
    assert s.list_pending(str(tmp_path)) == []  # not a pending (DRAFT) run


def test_a_credentialed_list_pending_that_sees_a_retraction_writes_the_notice(tmp_path, monkeypatch):
    run = _signed_linked_run(tmp_path)
    monkeypatch.setattr(s, "_linked_revision_status", lambda dao, session, link: _status(True))
    row = _row(tmp_path, clinical_credentials=CREDS, clinical_data_access=_FakeAccess())
    assert row["retraction_source"] == "clinical_service" and os.path.exists(os.path.join(run, NOTICE))
    # the next listing needs no credentials
    assert _row(tmp_path)["retraction_source"] == "revocation_notice"


def test_status_checks_it_first_even_without_credentials_and_even_when_the_results_file_is_unreadable(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    result = st.run_status(run)  # linked and no credentials: it would otherwise be UNREADABLE (CREDENTIALS_NOT_SUPPLIED)
    assert (result.group, result.code) == ("INVESTIGATE", "RETRACTED_RECORDED_ON_DISK") and result.exit_code == 20
    assert result.summary == rv.NOTICE_TEXT and any("verified" in r for r in result.reasons)
    open(os.path.join(run, s.RESULTS_FILENAME), "w").write("{broken")
    assert st.run_status(run).code == "RETRACTED_RECORDED_ON_DISK"


@pytest.mark.parametrize(
    "call",
    [
        lambda run: s.prepare(run, clinical_credentials=CREDS, clinical_reason="r", clinical_data_access=_FakeAccess()),
        lambda run: s.finalise(run, clinical_credentials=CREDS, clinical_data_access=_FakeAccess()),
        lambda run: s.record_presented_artifacts(run, clinical_credentials=CREDS, clinical_data_access=_FakeAccess()),
        lambda run: s.override(
            run, "17:43106534:C>A", "Likely Pathogenic", "reason", "me@x", clinical_credentials=CREDS, clinical_data_access=_FakeAccess()
        ),
        lambda run: s.approve(run, "Dr. A", "R-1", "H"),
    ],
    ids=["prepare", "finalise", "record-artifacts", "override", "approve"],
)
def test_no_sign_off_step_runs_on_a_retracted_run_and_nothing_is_changed(tmp_path, call):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    before = _snapshot(run)
    with pytest.raises(SignoffError, match="RETRACTED"):
        call(run)
    assert _snapshot(run) == before


# ═══ the notice cannot be used to release anything ═══════════════════════════════════════════════════════════════════════════


def test_a_forged_unsigned_or_damaged_notice_still_refuses(tmp_path):
    run = _signed_linked_run(tmp_path)
    path = os.path.join(run, NOTICE)
    for content, signature in (
        ("{not json", "unreadable"),
        (json.dumps({"status": "retracted"}), "unsigned"),
        (json.dumps({"status": "retracted", "signature": {"algorithm": "Ed25519", "key_id": "ed25519-00", "signed_at": "x", "signature": "AA=="}}), "invalid:unknown_key"),
    ):
        open(path, "w", encoding="utf-8").write(content)
        state = rv.revocation_state(run)
        assert state["revoked"] is True and state["signature"] == signature, (content, state)
        with pytest.raises(SignoffError, match="RETRACTED"):
            s.require_reviewed(_document_of(run), consumer="x", output_dir=run)


def test_a_notice_edited_after_signing_is_flagged_invalid_and_still_refuses(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    notice = _notice(run)
    notice["retracted_at"] = "2001-01-01T00:00:00+00:00"
    json.dump(notice, open(os.path.join(run, NOTICE), "w", encoding="utf-8"))
    assert rv.revocation_state(run)["signature"] == "invalid:signature_invalid" and rv.is_revoked(run)


def test_a_notice_written_by_a_host_that_cannot_sign_is_unsigned_and_still_refuses(tmp_path, monkeypatch):
    run = _signed_linked_run(tmp_path)
    monkeypatch.delenv(ms.KEY_DIR_ENV)
    result = _retract_locally(run)
    assert result["signed"] is False and result["signing_problem"] == "signing_key_dir_not_configured"
    assert _notice(run)["signature"] is None and rv.is_revoked(run)
    assert [e for e in _audit_lines(run) if e["action"] == rv.AUDIT_ACTION][0]["signed"] is False


def test_deleting_the_notice_is_itself_detected_while_the_audit_line_remains(tmp_path):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    os.remove(os.path.join(run, NOTICE))
    state = rv.revocation_state(run)
    assert state["revoked"] is True and state["sources"] == ["notice_missing"]
    with pytest.raises(SignoffError, match="RETRACTED"):
        s.require_reviewed(_document_of(run), consumer="x", output_dir=run)
    assert _row(tmp_path)["retraction_source"] == "notice_missing"


def test_RESIDUAL_removing_both_the_notice_and_its_audit_line_leaves_nothing_local_but_a_linked_export_still_fails_closed(tmp_path):
    """Documented, not hidden: nothing on disk can then say the report was retracted. The server is authoritative for a linked run,
    and the export of one needs its status read there; without that read it is refused, so the removal buys nothing at export."""
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    os.remove(os.path.join(run, NOTICE))
    lines = [line for line in open(os.path.join(run, s.AUDIT_LOG_FILENAME), encoding="utf-8") if rv.AUDIT_ACTION not in line]
    open(os.path.join(run, s.AUDIT_LOG_FILENAME), "w", encoding="utf-8").writelines(lines)
    assert rv.is_revoked(run) is False  # the residual
    with pytest.raises(LIMSExportBlockedError, match="status"):
        lims.export_lims_json(_document_of(run), os.path.join(run, "x.json"), run_dir=run)  # linked: no status, no export


# ═══ the export of a LINKED run fails closed, and is the automatic refresh ═════════════════════════════════════════════════════


class _Args:
    clinical_url = None


def test_an_export_of_a_linked_run_that_cannot_reach_the_server_fails_closed_and_is_audited(tmp_path, monkeypatch):
    run = _signed_linked_run(tmp_path)
    document = _document_of(run)

    def unreachable(link, credentials, data_access=None, clinical_url=None):
        raise SignoffError("clinical service unreachable")

    monkeypatch.setattr(s, "fetch_linked_revision_status", unreachable)
    with pytest.raises(LIMSExportBlockedError, match="could not be read and validated"):
        lims._status_for_cli_export(run, _Args(), lambda args: CREDS, document)
    assert _audit_lines(run)[-1]["action"] == "export_blocked"
    # and with NO credentials at all the CLI helper has nothing to ask with: also refused
    monkeypatch.undo()
    with pytest.raises(LIMSExportBlockedError):
        lims._status_for_cli_export(run, _Args(), lambda args: None, document)


def test_an_export_that_learns_of_the_retraction_writes_the_notice_automatically_then_refuses(tmp_path, monkeypatch):
    run = _signed_linked_run(tmp_path)
    document = _document_of(run)
    monkeypatch.setattr(s, "fetch_linked_revision_status", lambda link, credentials, data_access=None, clinical_url=None: (_status(True), uuid.uuid4()))
    status = lims._status_for_cli_export(run, _Args(), lambda args: CREDS, document)
    assert status.is_retracted and os.path.exists(os.path.join(run, NOTICE)) and rv.revocation_state(run)["signature"] == "verified"
    out = os.path.join(run, "x.json")
    with pytest.raises(LIMSExportBlockedError, match="RETRACTED"):
        lims.export_lims_json(document, out, run_dir=run, report_status=status)
    assert not os.path.exists(out)


def test_a_not_retracted_status_writes_no_notice_and_a_clean_linked_run_still_exports(tmp_path, monkeypatch):
    import dataclasses

    run = _signed_linked_run(tmp_path)
    document = _document_of(run)
    monkeypatch.setattr(s, "fetch_linked_revision_status", lambda link, credentials, data_access=None, clinical_url=None: (_status(False), uuid.uuid4()))
    status = lims._status_for_cli_export(run, _Args(), lambda args: CREDS, document)
    assert not os.path.exists(os.path.join(run, NOTICE))
    sha = hashlib.sha256(open(os.path.join(run, s.RESULTS_FILENAME), "rb").read()).hexdigest()
    status = dataclasses.replace(status, final_report={"results_json_sha256": sha})
    out = os.path.join(run, "x.json")
    lims.export_lims_json(document, out, run_dir=run, report_status=status)
    assert os.path.exists(out)


# ═══ unlinked runs, other runs, the CLI ═══════════════════════════════════════════════════════════════════════════════════════


def test_an_unlinked_run_is_untouched_by_any_of_this(tmp_path):
    run = _write_run(str(tmp_path))
    _approve(run)
    assert rv.revocation_state(run)["revoked"] is False
    lims.export_lims_json(_document_of(run), os.path.join(run, "ok.json"), run_dir=run)
    assert st.run_status(run).code == "UNLINKED_SIGNED_OFF"


def test_a_notice_in_one_run_does_not_affect_another(tmp_path):
    a = _signed_linked_run(tmp_path, "a")
    b = _write_run(str(tmp_path), "b")
    _approve(b)
    _retract_locally(a)
    assert rv.is_revoked(a) and not rv.is_revoked(b)
    lims.export_lims_json(_document_of(b), os.path.join(b, "ok.json"), run_dir=b)


def test_verify_run_reports_the_revocation(tmp_path, capsys):
    run = _signed_linked_run(tmp_path)
    _retract_locally(run)
    capsys.readouterr()
    assert cli.main(["signing", "verify-run", run]) == 20
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "REFUSED" and report["revocation"]["revoked"] is True and report["revocation"]["signature"] == "verified"


def test_a_hand_written_notice_naming_another_report_still_refuses_this_run(tmp_path):
    """The conservative reading: the file's presence is what refuses (it can only block, never release)."""
    run = _signed_linked_run(tmp_path)
    notice = _signed_for_test({"kind": "x", "report_id": str(uuid.uuid4())}, run)
    json.dump(notice, open(os.path.join(run, NOTICE), "w", encoding="utf-8"))
    assert rv.is_revoked(run)
    _ = _link
