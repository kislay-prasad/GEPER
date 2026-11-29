"""
VF-12: `status` read CONSISTENT for a forged but self-consistent LINKED run and printed a stale "Content binding: NOT VERIFIED" notice.

Now, for a LINKED run with credentials, `status` compares the SHA-256 of the signed results JSON and of both PDFs ON DISK with the hashes
the clinical service recorded for its stored final signed artefacts (`GET /review/reports/{id}/final-report-record`, read in the same
session) and says what that shows, no more:

  VERIFIED     every one of the three equals the server-recorded hash (and the output says so, once, in plain words)
  MISMATCH     any differs: INVESTIGATE (CONTENT_BINDING_MISMATCH) even when everything else reads consistent (the forged run)
  NOT VERIFIED the report is not approved, the server holds no final artefact record (a report signed before it stored them), the
               record could not be read, or the run is UNLINKED (nothing outside the directory to compare with): said with the reason

Against a stand-in clinical service (httpx.MockTransport) that records every request; no database. The forged run is the verification
sprint's own: the signed document edited, its content hash recomputed, the manifest regenerated and RE-SIGNED (the attacker is given
the signing key on purpose, to show that the content binding catches what a valid signature alone cannot).
"""

from __future__ import annotations

import hashlib
import json
import os

import httpx

from review import signoff_status as st
from tests.signing_helpers import resign_manifest_file
from tests.test_signoff_status import ME, SIGNED, build_run
from api.tests.test_signoff_status_http import REPORT, StandIn, body, status_of

RECORD_PATH = f"/review/reports/{REPORT}/final-report-record"


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


class WithRecord(StandIn):
    def __init__(self, answers, record, **kwargs):
        super().__init__(answers, **kwargs)
        self.record = record

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == RECORD_PATH and request.method == "GET":
            self.requests.append((request.method, request.url.path))
            if self.record is None:
                return httpx.Response(404, json={"detail": "not found"})
            if isinstance(self.record, httpx.Response):
                return self.record
            return httpx.Response(200, json=self.record)
        return super().handler(request)


def _record_for(run, **override):
    record = {
        "results_json_sha256": _sha(os.path.join(run, "geper_results.json")),
        "full_pdf_sha256": _sha(os.path.join(run, "geper_report_full.pdf")),
        "short_pdf_sha256": _sha(os.path.join(run, "geper_report_short.pdf")),
        "document_sha256": "d" * 64,
        "content_hash": "c" * 64,
    }
    record.update(override)
    return record


def _approved():
    return [(200, body("approved", approver=ME))]


def test_a_run_whose_files_equal_the_server_recorded_hashes_is_VERIFIED_and_says_so(tmp_path):
    run = build_run(tmp_path, **SIGNED)
    service = WithRecord(_approved(), _record_for(str(run)))
    result = status_of(run, service)
    assert (result.group, result.code, result.content_binding) == ("CONSISTENT", "SIGNED_OFF_BY_YOU", "VERIFIED")
    text = st.format_text(result)
    assert "Content binding: VERIFIED against the server-recorded hashes" in text and "NOT VERIFIED" not in text
    assert result.to_dict()["content_binding"] == "VERIFIED"
    assert all(m == "POST" and p.startswith("/auth/") for m, p in service.non_get())  # still read-only: only the credential exchange
    assert ("GET", RECORD_PATH) in service.requests


def test_a_forged_but_self_consistent_linked_run_is_NOT_consistent_it_is_a_content_binding_mismatch(tmp_path):
    """The recorded finding: edit the signed document, recompute its hash, regenerate (and here even RE-SIGN) the manifest. Every
    local check agrees; the server's recorded hashes do not."""
    from report.models import compute_content_hash

    run = build_run(tmp_path, **SIGNED)
    record = _record_for(str(run))  # what the server stored: the ORIGINAL signed files
    results = os.path.join(str(run), "geper_results.json")
    document = json.load(open(results, encoding="utf-8"))
    document["forged"] = True
    document["content_hash"] = compute_content_hash(document)
    json.dump(document, open(results, "w", encoding="utf-8"))
    manifest_path = os.path.join(str(run), "geper_signoff_manifest.json")
    manifest = json.load(open(manifest_path, encoding="utf-8"))
    manifest["results_json_sha256"] = _sha(results)
    manifest["content_hash"] = document["content_hash"]
    json.dump(manifest, open(manifest_path, "w", encoding="utf-8"))
    resign_manifest_file(str(run))  # a key holder's forgery: every LOCAL check is satisfied
    local = st.inspect_local(str(run))
    assert local.manifest == "valid" and local.document_hash == "self_consistent"

    result = status_of(run, WithRecord(_approved(), record))
    assert result.group == "INVESTIGATE" and result.code == "CONTENT_BINDING_MISMATCH" and result.hold is True
    assert result.content_binding == "MISMATCH"
    text = st.format_text(result)
    assert "MISMATCH" in text and "geper_results.json" in text and "VERIFIED against" not in text
    assert "CONSISTENT" not in text.splitlines()[0]
    assert result.exit_code == 20


def test_each_one_of_the_three_files_is_compared(tmp_path):
    for name, key in (("geper_report_full.pdf", "full_pdf_sha256"), ("geper_report_short.pdf", "short_pdf_sha256"), ("geper_results.json", "results_json_sha256")):
        run = build_run(tmp_path, name=f"r-{key}", **SIGNED)
        result = status_of(run, WithRecord(_approved(), _record_for(str(run), **{key: "0" * 64})))
        assert result.code == "CONTENT_BINDING_MISMATCH" and name in result.content_binding_why, (key, result.code)


def test_a_server_with_no_final_artefact_record_leaves_the_binding_NOT_VERIFIED_with_the_reason(tmp_path):
    run = build_run(tmp_path, **SIGNED)
    result = status_of(run, WithRecord(_approved(), None))
    assert (result.group, result.content_binding) == ("CONSISTENT", "NOT VERIFIED")
    text = st.format_text(result)
    assert "Content binding: NOT VERIFIED" in text and "no stored final signed artefact" in text


def test_an_unreadable_record_leaves_the_binding_NOT_VERIFIED_never_verified(tmp_path):
    run = build_run(tmp_path, **SIGNED)
    result = status_of(run, WithRecord(_approved(), httpx.Response(500, json={"detail": "x"})))
    assert result.content_binding == "NOT VERIFIED" and "could not be read" in result.content_binding_why


def test_a_draft_report_has_nothing_to_compare_and_the_binding_stays_NOT_VERIFIED(tmp_path):
    run = build_run(tmp_path, link=True)
    result = status_of(run, WithRecord([(200, body())], _record_for(str(run))))
    assert result.code == "NOT_STARTED" and result.content_binding == "NOT VERIFIED"
    assert "not approved" in result.content_binding_why


def test_an_unlinked_run_is_NOT_VERIFIED_because_there_is_nothing_outside_the_directory_to_compare_with(tmp_path):
    from tests.test_rpt_c_signoff_integrity import _approve
    from tests.test_signoff import _write_run

    run = _write_run(str(tmp_path))
    _approve(run)
    result = st.run_status(run)
    assert result.code == "UNLINKED_SIGNED_OFF" and result.content_binding == "NOT VERIFIED"
    text = st.format_text(result)
    assert "not linked to a clinical record" in text and "manifest signature: verified" in text


def test_a_mismatch_found_on_top_of_another_investigation_keeps_that_investigation_and_marks_the_binding(tmp_path):
    run = build_run(tmp_path, status="reviewed", manifest="pdf_changed", audit=True, link=True)
    result = status_of(run, WithRecord(_approved(), _record_for(str(run), results_json_sha256="0" * 64)))
    assert result.group == "INVESTIGATE" and result.code.startswith("APPROVED_FILES_INCOMPLETE") and result.content_binding == "MISMATCH"
