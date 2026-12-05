# ruff: noqa: F811
"""FINAL CLOSURE D6: an incomplete analysis is never approved (the one D6 rule that was not enforced at the data layer).

The rest of the review workflow is pinned by existing suites (see docs/REVIEW_WORKFLOW_VERIFICATION.md for the requirement ->
test map). This file adds the gate: `_approve_report` refuses, with the reason codes, a report whose stored document says the run
did not complete, was degraded, failed QC, or carries a negative-result block that does not establish a negative -- and a refused
approval changes nothing."""

import json

import pytest

from clinical.data_access import AnalysisIncompleteError, DataAccess
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures and helpers)
    _make_interpretation,
    _set_report_state,
    approver_a,
    conn,
    dao,
    org_a,
    session_a,
)

COMPLETE = {"variants": [], "run_complete": True}


def _under_review(dao, conn, session, document):
    interpretation = _make_interpretation(dao, conn, session, run_document=document)
    report_id = dao.create_report(session, interpretation)
    _set_report_state(conn, report_id, "under_review")
    return report_id


def _state(conn, report_id):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("SELECT state, approver_id, approved_at, content_hash FROM reports WHERE id = %s", (report_id,))
        return cur.fetchone()


@pytest.mark.parametrize(
    "document, code",
    [
        ({"variants": [], "run_complete": False}, "run_incomplete"),
        ({"variants": [], "run_complete": None}, "run_incomplete"),
        ({"variants": [], "run_complete": "true"}, "run_incomplete"),  # a string is not true
        ({**COMPLETE, "run_status": {"status": "degraded", "reasons": ["source_offline"]}}, "run_degraded"),
        ({**COMPLETE, "qc_assessment": {"overall": "fail", "failed": ["bases_at_20x"]}}, "qc_failed"),
        ({**COMPLETE, "negative_result": {"outcome": "qc_failed"}}, "negative_result_not_established:qc_failed"),
        ({**COMPLETE, "negative_result": {"outcome": "analysis_incomplete"}}, "negative_result_not_established:analysis_incomplete"),
        ({**COMPLETE, "negative_result": {"outcome": "something_new"}}, "negative_result_not_established:something_new"),
        ({**COMPLETE, "findings_classification": {"category": "qc_failed"}}, "findings_qc_failed"),
        ({**COMPLETE, "findings_classification": {"category": "analysis_incomplete"}}, "findings_analysis_incomplete"),
    ],
)
def test_an_incomplete_analysis_cannot_be_approved_and_nothing_changes(dao, conn, session_a, approver_a, document, code):
    report_id = _under_review(dao, conn, session_a, document)
    with pytest.raises(AnalysisIncompleteError) as exc:
        dao._approve_report(approver_a, report_id, actor_id=approver_a.user_id)
    assert code in str(exc.value)
    state, approver_id, approved_at, content_hash = _state(conn, report_id)
    assert state == "under_review" and approver_id is None and approved_at is None and content_hash is None


@pytest.mark.parametrize(
    "document",
    [
        COMPLETE,
        {**COMPLETE, "negative_result": {"outcome": "no_variants_in_validated_scope"}},
        {**COMPLETE, "negative_result": {"outcome": "no_reportable_variants"}},
        {**COMPLETE, "qc_assessment": {"overall": "pass"}},
        {**COMPLETE, "findings_classification": {"category": "vus_only"}},  # a VUS-only report IS approvable (and is not a negative)
        {"variants": []},  # legacy document with none of the keys: not refused here (completeness is enforced at ingestion)
    ],
)
def test_a_complete_analysis_still_approves_and_records_who_when_and_the_content_hash(dao, conn, session_a, approver_a, document):
    report_id = _under_review(dao, conn, session_a, document)
    dao._approve_report(approver_a, report_id, actor_id=approver_a.user_id)
    state, approver_id, approved_at, content_hash = _state(conn, report_id)
    assert state == "approved" and approver_id == approver_a.user_id and approved_at.tzinfo is not None
    assert content_hash and len(content_hash) == 64


def test_the_reason_function_reads_a_json_string_and_fails_closed_on_junk():
    f = DataAccess._analysis_incompleteness_reasons
    assert f(json.dumps({"run_complete": False})) == ["run_incomplete"]
    assert f(COMPLETE) == []
    assert f("not json") == ["run_document_unreadable"]
    assert f(["a list"]) == ["run_document_not_an_object"]
    assert f(None) == ["run_document_not_an_object"]
    assert sorted(f({"run_complete": False, "run_status": {"status": "degraded"}, "qc_assessment": {"overall": "fail"}})) == [
        "qc_failed", "run_degraded", "run_incomplete",
    ]
