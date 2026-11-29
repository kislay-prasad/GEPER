"""
RPT-07: release re-verifies the content hash sealed at approval. (Stabilisation sprint.)

BEFORE: the hash was written at approval and checked nowhere on the delivery path, so an approved report whose stored seal no
longer matched its run document / claims was released as the approved one. NOW: `no_match` refuses the release and inserts
nothing; an untouched report releases as before.
"""

import pytest

from clinical.data_access import ReportIntegrityError
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    _set_report_state,
    approver_a,
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)


def _approved(dao, conn, session, approver, interp):
    report_id = dao.create_report(session, interp)
    _set_report_state(conn, report_id, "under_review")
    dao._approve_report(approver, report_id, actor_id=approver.user_id)
    return report_id


def _count_releases(conn, report_id):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM release_events WHERE report_id = %s", (report_id,))
        n = cur.fetchone()[0]
    conn.commit()
    return n


def test_an_untouched_approved_report_still_releases(dao, conn, session_a, approver_a, interp_a):
    report_id = _approved(dao, conn, session_a, approver_a, interp_a)
    dao._release_report(approver_a, report_id, consumer="LIMS", actor_id=approver_a.user_id)
    assert _count_releases(conn, report_id) == 1


def test_a_report_whose_seal_no_longer_verifies_is_refused_and_nothing_is_inserted(
    dao, conn, session_a, approver_a, interp_a
):
    report_id = _approved(dao, conn, session_a, approver_a, interp_a)
    with conn.cursor() as cur:  # the immutability trigger is what normally prevents this; bypassing it IS the scenario
        cur.execute("ALTER TABLE reports DISABLE TRIGGER trg_reports_content_immutability")
        cur.execute("UPDATE reports SET content_hash = %s WHERE id = %s", ("d" * 64, report_id))
        cur.execute("ALTER TABLE reports ENABLE TRIGGER trg_reports_content_immutability")
    conn.commit()

    with pytest.raises(ReportIntegrityError) as exc:
        dao._release_report(approver_a, report_id, consumer="LIMS", actor_id=approver_a.user_id)
    assert "does not verify" in str(exc.value) and "tampered" not in str(exc.value)
    assert _count_releases(conn, report_id) == 0
    with conn.cursor() as cur:
        cur.execute("SELECT state FROM reports WHERE id = %s", (report_id,))
        assert cur.fetchone()[0] == "approved"


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
