"""
AUTH-05: an audit row names the role that SATISFIED the call's gate, not "the role assigned most recently".

BEFORE (reproduced by the audit): a user holding Administrator, Approver and Interpreter approved a report and the row read
`report_approved ... Interpreter`, because Interpreter happened to be the newest assignment.
"""

import datetime
import uuid

from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    _set_report_state,
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)


def _roles_row(conn, action, user_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT actor_role, outcome FROM audit_log WHERE action = %s AND user_id = %s ORDER BY log_id DESC LIMIT 1",
            (action, user_id),
        )
        row = cur.fetchone()
    conn.commit()
    return row


def test_a_multi_role_user_who_approves_is_recorded_as_approver_not_as_the_newest_role(
    dao, conn, session_a, org_a, interp_a
):
    user_id = dao.create_user(org_a, "multi@org-a.test", "password")
    dao.assign_role(session_a, user_id, "Approver", basis="Board-certified clinical geneticist, licence #A-009")
    dao.assign_role(
        session_a, user_id, "Interpreter", basis="newest assignment"
    )  # NEWEST: the old rule would record this
    multi = dao.login("multi@org-a.test", org_a, "password")

    report_id = dao.create_report(session_a, interp_a)
    _set_report_state(conn, report_id, "under_review")
    dao.approve_report(multi, report_id)

    assert _roles_row(conn, "report_approved", user_id) == ("Approver", "success")


def test_a_single_role_user_is_unchanged(dao, conn, session_a, org_a):
    user_id = dao.create_user(org_a, "solo@org-a.test", "password")
    dao.assign_role(session_a, user_id, "Orderer", basis=None)
    solo = dao.login("solo@org-a.test", org_a, "password")
    dao.create_patient(solo, "Solo Patient", datetime.date(1990, 1, 1), "F")
    assert _roles_row(conn, "patient_created", user_id) == ("Orderer", "success")


def test_a_gate_role_does_not_leak_into_a_later_ungated_call_on_the_same_data_access(dao, conn, session_a, org_a):
    """A long-lived DataAccess (the workers keep one) must not label a later call with an earlier call's gate."""
    user_id = dao.create_user(org_a, "leak@org-a.test", "password")
    dao.assign_role(session_a, user_id, "Orderer", basis=None)
    dao.assign_role(session_a, user_id, "Auditor", basis=None)  # newest
    who = dao.login("leak@org-a.test", org_a, "password")
    dao.create_patient(who, "First", datetime.date(1990, 1, 1), "F")  # gated as Orderer
    assert dao._gate_role is not None
    dao.get_user_roles(who)  # a different, top-level call: the remembered gate is cleared when it starts
    assert getattr(dao, "_audit_depth", 0) == 0
    row = _roles_row(conn, "patient_created", user_id)
    assert row == ("Orderer", "success")
    assert uuid.UUID(str(user_id))


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
