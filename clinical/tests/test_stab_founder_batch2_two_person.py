"""
Founder decisions, batch 2 (see GEPER_DECISION_RECONCILIATION.md):

  AUTH-04   an Administrator cannot grant THEMSELVES the Approver role
  two-person approval (aligned with D-05)
            the person who PREPARED a report (created it, or recorded any reviewer claim on it) cannot approve it; a
            separate Approver reviews and signs
  retraction stays OUTSIDE the two-person rule, and is not blocked by a consent withdrawal either
            (GEPER_C1_CANCELLATION_VS_RETRACTION_ANALYSIS.md, section 2)

Real database, real roles, real report chain: nothing here is mocked.
"""

import pytest

from clinical.data_access import (
    AuthorizationError,
    SelfRoleGrantError,
    TwoPersonApprovalError,
)
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    _approver_session,
    _make_interpretation,
    _set_report_state,
    approver_a,
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)

BASIS = "Board-certified clinical geneticist, licence #B-002"


def _user_with(dao, session_admin, org_id, email, *roles):
    """A second person, granted `roles` by the Administrator session (Approver needs a basis)."""
    user_id = dao.create_user(org_id, email, "password")
    for role in roles:
        if role == "Administrator":
            # WP9 (founder decision 2026-11-29): the Administrator role is granted only with a fresh second-factor confirmation; this fixture has no factor, so
            # the SETUP row is written by the owner connection (as `onb_dao_support.Env.user` does). What this file asserts is about the APPROVER grant.
            _owner_grants_administrator(user_id, org_id)
            continue
        dao.assign_role(session_admin, user_id, role, basis=BASIS if role == "Approver" else None)
    return dao.login(email, org_id, "password")


def _owner_grants_administrator(user_id, org_id):
    import os

    import psycopg

    with psycopg.connect(os.environ["CLINICAL_TEST_DSN"], autocommit=True, connect_timeout=10) as owner:
        owner.execute(
            "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Administrator', %s, now())",
            (user_id, org_id, user_id),
        )


def _roles_of(dao, session, user_id):
    return {a.role for a in dao.get_user_roles(session, target_user_id=user_id)}


def _row(conn, report_id):
    with conn.cursor() as cur:
        cur.execute("SELECT state, approver_id, content_hash FROM reports WHERE id = %s", (report_id,))
        value = cur.fetchone()
    conn.commit()
    return value


def _prepared_report(dao, conn, creator_session, interpreter_session, interp):
    """creator drafts the report; the interpreter records the review claim and submits it. Returns (report_id)."""
    report_id = dao.create_report(creator_session, interp)
    dao.record_sole_signatory_claim(interpreter_session, interp, report_id, "Reviewed the findings and concur.")
    dao.submit_for_review(interpreter_session, report_id)
    return report_id


# ── AUTH-04: no self-grant of Approver ──


def test_an_administrator_cannot_grant_themselves_approver_and_nothing_is_written(dao, conn, session_a):
    before = _roles_of(dao, session_a, session_a.user_id)
    with pytest.raises(SelfRoleGrantError, match="cannot grant themselves"):
        dao.assign_role(session_a, session_a.user_id, "Approver", basis=BASIS)
    assert _roles_of(dao, session_a, session_a.user_id) == before
    assert "Approver" not in before
    # it is an AuthorizationError, so the audit trail records it as a denied act
    assert issubclass(SelfRoleGrantError, AuthorizationError)


def test_a_different_administrator_can_grant_approver_and_so_can_the_same_administrator_to_someone_else(
    dao, conn, session_a, org_a
):
    other = dao.create_user(org_a, "second.person@org-a.test", "password")
    assert dao.assign_role(session_a, other, "Approver", basis=BASIS)  # positive: granting to another person works
    # a second administrator can then grant the first one the role (the one-person lab needs two people, by design)
    second_admin = _user_with(dao, session_a, org_a, "admin2@org-a.test", "Administrator")
    assert dao.assign_role(second_admin, session_a.user_id, "Approver", basis=BASIS)
    assert "Approver" in _roles_of(dao, session_a, session_a.user_id)


def test_self_grant_of_another_role_is_unchanged_the_founders_words_name_approver_only(dao, session_a):
    # Conflict C4 in the reconciliation: Interpreter self-grant is NOT part of this decision.
    assert dao.assign_role(session_a, session_a.user_id, "Interpreter")


def test_a_non_administrator_still_meets_the_role_gate_first(dao, conn, session_a, org_a):
    approver = _user_with(dao, session_a, org_a, "approver2@org-a.test", "Approver")
    with pytest.raises(AuthorizationError) as excinfo:
        dao.assign_role(approver, approver.user_id, "Approver", basis=BASIS)
    assert not isinstance(excinfo.value, SelfRoleGrantError), "the Administrator gate runs FIRST and tells nothing more"


# ── two-person approval ──


def test_the_creator_of_a_report_cannot_approve_it_and_the_report_is_left_untouched(
    dao, conn, session_a, org_a, interp_a
):
    both = _user_with(dao, session_a, org_a, "creator@org-a.test", "Interpreter", "Approver")
    report_id = _prepared_report(dao, conn, both, both, interp_a)
    with pytest.raises(TwoPersonApprovalError, match="prepared it"):
        dao.approve_report(both, report_id)
    state, approver_id, content_hash = _row(conn, report_id)
    assert (state, approver_id, content_hash) == ("under_review", None, None)


def test_someone_who_recorded_a_claim_cannot_approve_the_report_even_if_another_person_created_it(
    dao, conn, session_a, org_a, interp_a
):
    both = _user_with(dao, session_a, org_a, "claimant@org-a.test", "Interpreter", "Approver")
    report_id = _prepared_report(
        dao, conn, session_a, both, interp_a
    )  # the administrator created it; `both` reviewed it
    with pytest.raises(TwoPersonApprovalError):
        dao.approve_report(both, report_id)
    assert _row(conn, report_id)[0] == "under_review"


def test_a_session_cannot_record_the_preparer_as_the_approver_either(dao, conn, session_a, org_a, interp_a):
    # `_approve_report` takes an actor_id separate from the session. Checking only the session would let a second person
    # approve "as" the preparer's colleague; both identities are checked.
    preparer = _user_with(dao, session_a, org_a, "preparer@org-a.test", "Interpreter", "Approver")
    independent = _user_with(dao, session_a, org_a, "independent@org-a.test", "Approver")
    report_id = _prepared_report(dao, conn, session_a, preparer, interp_a)
    with pytest.raises(TwoPersonApprovalError):
        dao._approve_report(independent, report_id, actor_id=preparer.user_id)
    assert _row(conn, report_id)[0] == "under_review"


def test_a_separate_interpreter_and_approver_can_complete_the_workflow(dao, conn, session_a, org_a, interp_a):
    interpreter = _user_with(dao, session_a, org_a, "interpreter@org-a.test", "Interpreter")
    approver = _user_with(dao, session_a, org_a, "approver3@org-a.test", "Approver")
    report_id = _prepared_report(dao, conn, session_a, interpreter, interp_a)
    dao.approve_report(approver, report_id)
    state, approver_id, content_hash = _row(conn, report_id)
    assert state == "approved" and approver_id == approver.user_id and content_hash
    assert dao.verify_report_integrity(approver, report_id) is True


def test_the_interpreter_who_prepared_cannot_also_hold_approver_and_sign_but_a_second_approver_can(
    dao, conn, session_a, org_a, interp_a
):
    both = _user_with(dao, session_a, org_a, "both@org-a.test", "Interpreter", "Approver")
    second = _user_with(dao, session_a, org_a, "second-approver@org-a.test", "Approver")
    report_id = _prepared_report(dao, conn, session_a, both, interp_a)
    with pytest.raises(TwoPersonApprovalError):
        dao.approve_report(both, report_id)
    dao.approve_report(second, report_id)  # the same report, a different person: fine
    assert _row(conn, report_id)[0] == "approved"


# ── retraction stays outside the rule (and outside consent state) ──


def test_the_preparer_may_retract_their_own_approved_report_safety_retraction_is_not_delayed(
    dao, conn, session_a, org_a, interp_a
):
    both = _user_with(dao, session_a, org_a, "preparer2@org-a.test", "Interpreter", "Approver")
    approver = _user_with(dao, session_a, org_a, "approver4@org-a.test", "Approver")
    report_id = _prepared_report(dao, conn, both, both, interp_a)
    dao.approve_report(approver, report_id)
    assert dao.retract_report(
        both, report_id, "wrong sample identified after approval"
    )  # the preparer, no second person needed


def test_a_released_report_can_still_be_retracted_after_the_consent_is_withdrawn(dao, conn, session_a, org_a, interp_a):
    interpreter = _user_with(dao, session_a, org_a, "interpreter2@org-a.test", "Interpreter")
    approver = _user_with(dao, session_a, org_a, "approver5@org-a.test", "Approver")
    report_id = _prepared_report(dao, conn, session_a, interpreter, interp_a)
    dao.approve_report(approver, report_id)
    dao.release_report(approver, report_id)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE consents SET withdrawn_at = now(), withdrawn_by = %s WHERE org_id = %s",
            (session_a.user_id, org_a),
        )
    conn.commit()
    # the withdrawal blocks approval and release (Batch 1), not a safety retraction of what was already released
    assert dao.retract_report(approver, report_id, "unsafe: wrong variant classification")


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
