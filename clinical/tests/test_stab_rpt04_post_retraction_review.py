"""
RPT-04 (founder decision): the retraction is immediate and never waits for anything; a FORMAL, TRACKED clinical review follows it
as a separate stage (assigned reviewer, status, reviewer identity, timestamp, outcome and notes, completion history). Delivering
or acknowledging the notification is not a clinical review. Real database, real roles.
"""

import pytest

from clinical.data_access import (
    AuthorizationError,
    NotAssignedReviewerError,
    NotFoundError,
    TwoPersonApprovalError,
)
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)
from clinical.tests.test_stab_founder_batch2_two_person import _prepared_report, _user_with


@pytest.fixture()
def world(dao, conn, session_a, org_a, interp_a):
    """A released report, retracted by `retractor`; a second Approver (`reviewer`), a third (`other`), an Auditor, an Orderer."""
    interpreter = _user_with(dao, session_a, org_a, "interp-r@org-a.test", "Interpreter")
    approver = _user_with(dao, session_a, org_a, "approver-r@org-a.test", "Approver")
    retractor = _user_with(dao, session_a, org_a, "retractor@org-a.test", "Approver")
    reviewer = _user_with(dao, session_a, org_a, "reviewer@org-a.test", "Approver")
    other = _user_with(dao, session_a, org_a, "other-approver@org-a.test", "Approver")
    auditor = _user_with(dao, session_a, org_a, "auditor-r@org-a.test", "Auditor")
    orderer = _user_with(dao, session_a, org_a, "orderer-r@org-a.test", "Orderer")
    report_id = _prepared_report(dao, conn, session_a, interpreter, interp_a)
    dao.approve_report(approver, report_id)
    dao.release_report(approver, report_id)
    retraction_id = dao.retract_report(retractor, report_id, "wrong sample identified after release")
    return dict(
        report=report_id,
        retraction=retraction_id,
        retractor=retractor,
        reviewer=reviewer,
        other=other,
        auditor=auditor,
        orderer=orderer,
        interpreter=interpreter,
        admin=session_a,
        approver=approver,
    )


def _events(conn, retraction_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT event, assignee_id, outcome, note, actor_id FROM retraction_review_events "
            "WHERE retraction_id = %s "
            "ORDER BY recorded_at, CASE event WHEN 'opened' THEN 0 WHEN 'assigned' THEN 1 ELSE 2 END, id",
            (retraction_id,),
        )
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_a_retraction_is_immediate_and_opens_a_separate_pending_review(dao, conn, world):
    # the retraction exists and is final already; the review is a later stage that merely OWES work
    assert world["retraction"] is not None
    assert [e[0] for e in _events(conn, world["retraction"])] == ["opened"]
    history = dao.get_retraction_review_history(world["auditor"], world["retraction"])
    assert history["status"] == "pending_assignment"
    ((row,),) = [
        (r,) for r in dao.list_retraction_reviews(world["auditor"]) if r["retraction_id"] == world["retraction"]
    ]
    assert row["status"] == "pending_assignment" and row["reviewed_at"] is None and row["assigned_reviewer_id"] is None


def test_assignment_then_completion_records_reviewer_time_outcome_notes_and_keeps_the_history(dao, conn, world):
    dao.assign_retraction_review(world["approver"], world["retraction"], world["other"].user_id, "first choice")
    dao.assign_retraction_review(
        world["admin"], world["retraction"], world["reviewer"].user_id
    )  # re-assignment is allowed
    assert dao.get_retraction_review_history(world["auditor"], world["retraction"])["status"] == "assigned"
    dao.complete_retraction_review(
        world["reviewer"],
        world["retraction"],
        "confirmed_with_follow_up",
        "Retraction justified; patient to be re-contacted.",
    )
    history = dao.get_retraction_review_history(world["auditor"], world["retraction"])
    assert history["status"] == "completed"
    assert [e["event"] for e in history["events"]] == ["opened", "assigned", "assigned", "completed"]
    done = history["events"][-1]
    assert done["actor_id"] == world["reviewer"].user_id and done["outcome"] == "confirmed_with_follow_up"
    assert done["note"] == "Retraction justified; patient to be re-contacted." and done["recorded_at"] is not None
    (listed,) = [
        r
        for r in dao.list_retraction_reviews(world["auditor"], state="all")
        if r["retraction_id"] == world["retraction"]
    ]
    assert listed["status"] == "completed" and listed["reviewed_by"] == world["reviewer"].user_id
    assert (
        listed["assigned_reviewer_id"] == world["reviewer"].user_id and listed["outcome"] == "confirmed_with_follow_up"
    )
    assert dao.list_retraction_reviews(world["auditor"], state="open") == [] or all(
        r["retraction_id"] != world["retraction"] for r in dao.list_retraction_reviews(world["auditor"], state="open")
    )


def test_only_the_assigned_reviewer_completes_and_never_the_retractor(dao, conn, world):
    with pytest.raises(ValueError, match="assigned before"):
        dao.complete_retraction_review(world["reviewer"], world["retraction"], "confirmed", "notes")
    dao.assign_retraction_review(world["approver"], world["retraction"], world["reviewer"].user_id)
    with pytest.raises(NotAssignedReviewerError):
        dao.complete_retraction_review(world["other"], world["retraction"], "confirmed", "notes")
    with pytest.raises(NotAssignedReviewerError):
        dao.complete_retraction_review(world["retractor"], world["retraction"], "confirmed", "notes")
    assert [e[0] for e in _events(conn, world["retraction"])] == ["opened", "assigned"]


def test_the_retractor_cannot_be_assigned_and_the_assignee_must_be_an_enabled_approver(dao, conn, world):
    with pytest.raises(TwoPersonApprovalError):
        dao.assign_retraction_review(world["approver"], world["retraction"], world["retractor"].user_id)
    with pytest.raises(ValueError, match="Approver role"):
        dao.assign_retraction_review(world["approver"], world["retraction"], world["interpreter"].user_id)
    with pytest.raises(NotFoundError):
        dao.assign_retraction_review(world["approver"], world["retraction"], __import__("uuid").uuid4())
    with conn.cursor() as cur:
        cur.execute("UPDATE users SET disabled = true WHERE user_id = %s", (world["other"].user_id,))
    conn.commit()
    with pytest.raises(ValueError, match="disabled"):
        dao.assign_retraction_review(world["approver"], world["retraction"], world["other"].user_id)
    assert [e[0] for e in _events(conn, world["retraction"])] == ["opened"]


def test_outcome_and_notes_are_mandatory_and_a_completed_review_is_final(dao, conn, world):
    dao.assign_retraction_review(world["approver"], world["retraction"], world["reviewer"].user_id)
    with pytest.raises(ValueError, match="outcome must be one of"):
        dao.complete_retraction_review(world["reviewer"], world["retraction"], "fine", "notes")
    for blank in ("", "   "):
        with pytest.raises(ValueError, match="notes are required"):
            dao.complete_retraction_review(world["reviewer"], world["retraction"], "confirmed", blank)
    dao.complete_retraction_review(
        world["reviewer"], world["retraction"], "not_confirmed", "Sample identity was correct."
    )
    with pytest.raises(ValueError, match="already completed"):
        dao.complete_retraction_review(world["reviewer"], world["retraction"], "confirmed", "again")
    with pytest.raises(ValueError, match="already completed"):
        dao.assign_retraction_review(world["approver"], world["retraction"], world["other"].user_id)
    assert [e[0] for e in _events(conn, world["retraction"])] == ["opened", "assigned", "completed"]


def test_notification_delivery_acknowledgement_and_completion_are_not_a_clinical_review(dao, conn, world):
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO retraction_notifications (org_id, retraction_id, consumer, reason_for_retraction, created_at, created_by) "
            "VALUES (%s, %s, 'clinician', 'r', now(), %s) RETURNING id",
            (world["admin"].org_id, world["retraction"], world["retractor"].user_id),
        )
        notification = cur.fetchone()[0]
    conn.commit()
    for event in ("delivered", "acknowledged", "completed"):
        dao.record_retraction_notification_event(world["approver"], notification, event, "done")
    assert dao.get_retraction_review_history(world["auditor"], world["retraction"])["status"] == "pending_assignment"


def test_authorisation_by_role_and_by_organisation(dao, conn, world, org_a):
    for who in ("interpreter", "orderer"):
        with pytest.raises(AuthorizationError):
            dao.list_retraction_reviews(world[who])
        with pytest.raises(AuthorizationError):
            dao.assign_retraction_review(world[who], world["retraction"], world["reviewer"].user_id)
        with pytest.raises(AuthorizationError):
            dao.complete_retraction_review(world[who], world["retraction"], "confirmed", "n")
    with pytest.raises(AuthorizationError):  # an Auditor reads, never acts
        dao.assign_retraction_review(world["auditor"], world["retraction"], world["reviewer"].user_id)
    assert dao.list_retraction_reviews(world["auditor"]) and dao.get_retraction_review_history(
        world["auditor"], world["retraction"]
    )
    other_org = dao.create_organisation("Org Z")
    admin = dao.create_user(other_org, "admin@z.test", "password")
    with conn.cursor() as cur:
        for role in ("Administrator", "Approver"):
            cur.execute(
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) "
                "VALUES (%s, %s, %s, %s, now(), %s)",
                (admin, other_org, role, admin, "licence" if role == "Approver" else None),
            )
    conn.commit()
    foreign = dao.login("admin@z.test", other_org, "password")
    with pytest.raises(NotFoundError):
        dao.get_retraction_review_history(foreign, world["retraction"])
    with pytest.raises(NotFoundError):
        dao.assign_retraction_review(foreign, world["retraction"], admin)
    assert dao.list_retraction_reviews(foreign, state="all") == []
    assert org_a


def test_a_retraction_that_predates_the_review_stage_is_owed_a_review_too(dao, conn, world):
    # simulate a legacy retraction: a retraction row with NO review events (raw insert as the owner)
    with conn.cursor() as cur:
        cur.execute("SET session_replication_role = replica")
        cur.execute(
            "INSERT INTO reports (org_id, id, interpretation_id, created_at, created_by, state, approver_id, approved_at, content_hash) "
            "VALUES (%s, gen_random_uuid(), gen_random_uuid(), now(), %s, 'approved', %s, now(), %s) RETURNING id",
            (world["admin"].org_id, world["approver"].user_id, world["approver"].user_id, "0" * 64),
        )
        legacy_report = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO report_retractions (org_id, report_id, retracted_at, retracted_by, reason, retracted_from_state) "
            "VALUES (%s, %s, now(), %s, 'legacy', 'approved') RETURNING id",
            (world["admin"].org_id, legacy_report, world["retractor"].user_id),
        )
        legacy = cur.fetchone()[0]
        cur.execute("SET session_replication_role = DEFAULT")
    conn.commit()
    assert any(
        r["retraction_id"] == legacy and r["status"] == "pending_assignment"
        for r in dao.list_retraction_reviews(world["auditor"])
    )
    dao.assign_retraction_review(world["approver"], legacy, world["reviewer"].user_id)
    assert [e[0] for e in _events(conn, legacy)] == ["opened", "assigned"]


def test_every_review_act_is_audited(dao, conn, world):
    dao.assign_retraction_review(world["approver"], world["retraction"], world["reviewer"].user_id)
    dao.complete_retraction_review(world["reviewer"], world["retraction"], "confirmed", "Appropriate.")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT action, outcome, user_id FROM audit_log WHERE action LIKE 'retraction_review_%%' ORDER BY log_id"
        )
        rows = cur.fetchall()
    conn.commit()
    assert [(a, o) for a, o, _ in rows] == [
        ("retraction_review_assigned", "success"),
        ("retraction_review_completed", "success"),
    ]
    assert rows[1][2] == world["reviewer"].user_id


def test_the_database_enforces_the_shape_and_the_append_only_rule(conn, world):
    psycopg = pytest.importorskip("psycopg")
    org, retraction, user = world["admin"].org_id, world["retraction"], world["reviewer"].user_id
    from clinical.tests import precutover

    precutover.apply(conn)  # DATA-11 cutover: this test is about the legacy application role's grants (see precutover.py)
    conn.commit()

    def attempt(sql, params, expected):
        with conn.cursor() as cur:
            cur.execute("SET ROLE clinical_app")
            with pytest.raises(expected):
                cur.execute(sql, params)
        conn.rollback()

    ins = (
        "INSERT INTO retraction_review_events (org_id, retraction_id, event, assignee_id, outcome, note, actor_id, recorded_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, now())"
    )
    attempt(ins, (org, retraction, "assigned", None, None, None, user), psycopg.errors.CheckViolation)  # no assignee
    attempt(ins, (org, retraction, "completed", None, None, "n", user), psycopg.errors.CheckViolation)  # no outcome
    attempt(
        ins, (org, retraction, "completed", None, "confirmed", "  ", user), psycopg.errors.CheckViolation
    )  # blank notes
    attempt(ins, (org, retraction, "opened", None, None, None, user), psycopg.errors.UniqueViolation)  # one opened
    attempt("UPDATE retraction_review_events SET note = 'x'", (), psycopg.errors.InsufficientPrivilege)
    attempt("DELETE FROM retraction_review_events", (), psycopg.errors.InsufficientPrivilege)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
