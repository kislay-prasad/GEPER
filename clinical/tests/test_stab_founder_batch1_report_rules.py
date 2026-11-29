"""
Founder decisions, batch 1 (see GEPER_DECISION_RECONCILIATION.md):
  RPT-03  approval and release are refused after consent withdrawal or order cancellation (the draft result is still recorded)
  RPT-05  a retraction's replacement report must be the same patient's (same organisation is structural)
  RPT-16  a superseded report cannot be released through the patient portal
(RPT-12 is in geper/api/tests/test_report_revision_refresh.py; DATA-12 in test_stab_data12_*.)
"""

import pytest

from clinical.data_access import PORTAL_RELEASE_CONSUMER, ConsentOrOrderBlocksReportError
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    _approver_session,
    _set_report_state,
    approver_a,
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)


def _under_review(dao, conn, session, interp):
    report_id = dao.create_report(session, interp)
    _set_report_state(conn, report_id, "under_review")
    return report_id


def _order_and_consent_of(conn, report_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT o.order_id, o.consent_id FROM reports r "
            "JOIN interpretations i ON i.id = r.interpretation_id JOIN vcfs v ON v.id = i.vcf_id "
            "JOIN sequencing_runs sr ON sr.id = v.sequencing_run_id JOIN samples s ON s.sample_id = sr.sample_id "
            "JOIN orders o ON o.order_id = s.order_id WHERE r.id = %s",
            (report_id,),
        )
        row = cur.fetchone()
    conn.commit()
    return row


def _state(conn, report_id):
    with conn.cursor() as cur:
        cur.execute("SELECT state FROM reports WHERE id = %s", (report_id,))
        value = cur.fetchone()[0]
    conn.commit()
    return value


# ── RPT-03 ──


def test_approval_is_refused_after_the_consent_is_withdrawn_and_nothing_changes(
    dao, conn, session_a, approver_a, interp_a
):
    report_id = _under_review(dao, conn, session_a, interp_a)
    _, consent_id = _order_and_consent_of(conn, report_id)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE consents SET withdrawn_at = now(), withdrawn_by = %s WHERE consent_id = %s",
            (approver_a.user_id, consent_id),
        )
    conn.commit()
    with pytest.raises(ConsentOrOrderBlocksReportError, match="withdrawn"):
        dao._approve_report(approver_a, report_id, actor_id=approver_a.user_id)
    assert _state(conn, report_id) == "under_review"


def test_approval_is_refused_after_the_order_is_cancelled(dao, conn, session_a, approver_a, interp_a):
    report_id = _under_review(dao, conn, session_a, interp_a)
    order_id, _ = _order_and_consent_of(conn, report_id)
    with conn.cursor() as cur:
        cur.execute("UPDATE orders SET state = 'cancelled', cancelled_at = now() WHERE order_id = %s", (order_id,))
    conn.commit()
    with pytest.raises(ConsentOrOrderBlocksReportError, match="cancelled"):
        dao._approve_report(approver_a, report_id, actor_id=approver_a.user_id)
    assert _state(conn, report_id) == "under_review"


def test_release_is_refused_after_withdrawal_but_an_untouched_report_still_releases(
    dao, conn, session_a, approver_a, interp_a
):
    report_id = _under_review(dao, conn, session_a, interp_a)
    dao._approve_report(approver_a, report_id, actor_id=approver_a.user_id)
    dao._release_report(approver_a, report_id, consumer="LIMS", actor_id=approver_a.user_id)  # untouched: fine
    _, consent_id = _order_and_consent_of(conn, report_id)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE consents SET withdrawn_at = now(), withdrawn_by = %s WHERE consent_id = %s",
            (approver_a.user_id, consent_id),
        )
    conn.commit()
    with pytest.raises(ConsentOrOrderBlocksReportError):
        dao._release_report(approver_a, report_id, consumer="Clinician portal", actor_id=approver_a.user_id)
    assert _state(conn, report_id) == "released", "an already released report keeps its state"


# ── RPT-05 ──


def test_a_replacement_of_another_patient_is_refused(dao, conn, session_a, approver_a, interp_a, org_a):
    from clinical.tests.test_phase_6_approval_release import _make_interpretation

    original = _under_review(dao, conn, session_a, interp_a)
    dao._approve_report(approver_a, original, actor_id=approver_a.user_id)
    with conn.cursor() as cur:  # the helper always names its test "Panel"; free the name for the second chain
        cur.execute("UPDATE tests SET name = 'Panel (first)' WHERE org_id = %s", (session_a.org_id,))
    conn.commit()
    other_interp = _make_interpretation(dao, conn, session_a)  # a different patient/order chain
    other_patient_report = dao.create_report(session_a, other_interp)
    with pytest.raises(ValueError, match="same patient"):
        dao.retract_report(approver_a, original, "wrong sample", other_patient_report)


def test_a_retraction_without_a_replacement_is_unchanged(dao, conn, session_a, approver_a, interp_a):
    original = _under_review(dao, conn, session_a, interp_a)
    dao._approve_report(approver_a, original, actor_id=approver_a.user_id)
    assert dao.retract_report(approver_a, original, "wrong sample") is not None


# ── RPT-16 ──


def test_a_superseded_report_cannot_go_to_the_portal_but_the_current_one_can(
    dao, conn, session_a, org_a, approver_a, interp_a
):
    original = _under_review(dao, conn, session_a, interp_a)
    dao._approve_report(approver_a, original, actor_id=approver_a.user_id)
    amendment_id, _notification = dao.create_amendment(approver_a, original, "Updated findings")
    _set_report_state(conn, amendment_id, "under_review")
    # two-person approval: approver_a created the amendment, so a SEPARATE Approver signs it
    second = _approver_session(dao, conn, session_a, org_a, "second-approver@org-a.test")
    dao._approve_report(second, amendment_id, actor_id=second.user_id)
    with pytest.raises(ValueError, match="superseded"):
        dao._release_report(approver_a, original, consumer=PORTAL_RELEASE_CONSUMER, actor_id=approver_a.user_id)
    assert dao._release_report(approver_a, amendment_id, consumer=PORTAL_RELEASE_CONSUMER, actor_id=approver_a.user_id)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
