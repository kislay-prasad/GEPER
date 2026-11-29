"""RPT-15: a linked run is exported only when the clinical record says the report is approved or released."""

import hashlib
import json
import os

import pytest

from report.export_lims import _require_status_for_linked_run
from review.revision_status import ReportRevisionStatus
from utils.exceptions import LIMSExportBlockedError

ORG, REPORT = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"


SIGNED_RESULTS = b'{"review_status": "reviewed"}'
SIGNED_RESULTS_SHA256 = hashlib.sha256(SIGNED_RESULTS).hexdigest()


def _linked_dir(tmp_path):
    with open(os.path.join(tmp_path, "clinical_link.json"), "w", encoding="utf-8") as fh:
        json.dump({"report_id": REPORT, "org_id": ORG, "interpretation_id": "33333333-3333-4333-8333-333333333333"}, fh)
    with open(os.path.join(tmp_path, "geper_results.json"), "wb") as fh:  # the run's published signed results file (D-07)
        fh.write(SIGNED_RESULTS)
    return str(tmp_path)


def _status(state, final="recorded"):
    """`final`: 'recorded' = the server holds a final record whose results hash is the local signed file's (the normal case),
    None = the server holds none, or a dict = an explicit record."""
    record = {"results_json_sha256": SIGNED_RESULTS_SHA256} if final == "recorded" else final
    return ReportRevisionStatus(
        org_id=ORG,
        interpretation_id="33333333-3333-4333-8333-333333333333",
        report_id=REPORT,
        report_state=state,
        checked_at="2026-11-27T00:00:00+00:00",
        revision={},
        final_report=record,
    )


@pytest.mark.parametrize("state", ["draft", "under_review"])
def test_a_report_not_yet_approved_on_the_server_blocks_the_export(tmp_path, state):
    with pytest.raises(LIMSExportBlockedError) as exc:
        _require_status_for_linked_run(_linked_dir(tmp_path), _status(state))
    assert state in str(exc.value)


@pytest.mark.parametrize("state", ["approved", "released"])
def test_approved_and_released_reports_pass_this_gate(tmp_path, state):
    _require_status_for_linked_run(_linked_dir(tmp_path), _status(state))


def test_an_unlinked_run_is_unaffected(tmp_path):
    _require_status_for_linked_run(str(tmp_path), None)


# ── D-07 (founder decision, FAIL CLOSED): a LIMS is not delivered a report whose final signed artefact the server does not hold ──


def test_a_linked_run_whose_report_has_no_stored_final_artefact_is_not_exported(tmp_path):
    with pytest.raises(LIMSExportBlockedError, match="no stored final signed artefact"):
        _require_status_for_linked_run(_linked_dir(tmp_path), _status("approved", final=None))


def test_a_signed_results_file_that_is_not_the_recorded_final_artefact_is_not_exported(tmp_path):
    run_dir = _linked_dir(tmp_path)
    with open(os.path.join(run_dir, "geper_results.json"), "ab") as fh:  # edited after publication
        fh.write(b" ")
    with pytest.raises(LIMSExportBlockedError, match="not the final signed artefact"):
        _require_status_for_linked_run(run_dir, _status("approved"))


def test_a_missing_signed_results_file_cannot_be_verified_and_is_not_exported(tmp_path):
    run_dir = _linked_dir(tmp_path)
    os.remove(os.path.join(run_dir, "geper_results.json"))
    with pytest.raises(LIMSExportBlockedError, match="cannot be read to verify"):
        _require_status_for_linked_run(run_dir, _status("approved"))


@pytest.mark.parametrize("record", [{}, {"results_json_sha256": ""}, {"results_json_sha256": None}])
def test_an_empty_or_hashless_record_counts_as_no_record(tmp_path, record):
    with pytest.raises(LIMSExportBlockedError, match="no stored final signed artefact"):
        _require_status_for_linked_run(_linked_dir(tmp_path), _status("approved", final=record))


def test_the_hash_comparison_is_case_insensitive_about_the_recorded_value(tmp_path):
    _require_status_for_linked_run(
        _linked_dir(tmp_path), _status("released", final={"results_json_sha256": SIGNED_RESULTS_SHA256.upper()})
    )

