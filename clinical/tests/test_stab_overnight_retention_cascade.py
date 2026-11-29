"""
Overnight sprint: the evidence tables added by migrations 0014-0016 take part in the retention tombstone cascade (D4: tombstone,
never delete), and they do so with ONLY the privileges the retention principal holds after migration 0017 (column UPDATE on the
two tombstone columns).

  claim_resolutions                 (RPT-06)  go with their reviewer claim, when the interpretation's run document is purged
  report_returns                    (RPT-21)  go with their report
  report_presented_artifacts        (RPT-01)  go with their report
  retraction_notification_events    (RPT-11)  go with their notification debt, which goes with the retraction and the report
"""

import uuid


from clinical.tests.test_phase_7_commit4_retention import (  # noqa: F401  (fixtures)
    NOW,
    _fetchone,
    _full_unit,
    _live,
    _tombstone_amendment_report_directly,
    conn,
    dao,
    org_a,
    retention,
    session_a,
)


def _add_new_evidence(conn, session, unit):
    org, user = session.org_id, session.user_id
    ids = {}
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO claim_resolutions (org_id, claim_id, action, outcome, note, actor_id, recorded_at) "
            "VALUES (%s, %s, 'acknowledged', NULL, 'read', %s, now()) RETURNING id",
            (org, unit["claim_id"], user),
        )
        ids["claim_resolutions"] = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO report_returns (org_id, report_id, returned_at, returned_by, reason, required_corrections) "
            "VALUES (%s, %s, now(), %s, 'r', 'c') RETURNING id",
            (org, unit["report_id"], user),
        )
        ids["report_returns"] = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO report_presented_artifacts (org_id, report_id, document_sha256, results_json_sha256, full_pdf_sha256, "
            "short_pdf_sha256, recorded_by, recorded_at) VALUES (%s, %s, %s, %s, %s, %s, %s, now()) RETURNING id",
            (org, unit["report_id"], "a" * 64, "b" * 64, "c" * 64, "d" * 64, user),
        )
        ids["report_presented_artifacts"] = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO report_retractions (org_id, report_id, retracted_at, retracted_by, reason, retracted_from_state) "
            "VALUES (%s, %s, now(), %s, 'r', 'approved') RETURNING id",
            (org, unit["report_id"], user),
        )
        retraction = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO retraction_notifications (org_id, retraction_id, consumer, reason_for_retraction, created_at, created_by) "
            "VALUES (%s, %s, 'clinician', 'r', now(), %s) RETURNING id",
            (org, retraction, user),
        )
        notification = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO retraction_notification_events (org_id, notification_id, event, note, actor_id, recorded_at) "
            "VALUES (%s, %s, 'delivered', 'sent', %s, now()) RETURNING id",
            (org, notification, user),
        )
        ids["retraction_notification_events"] = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO retraction_review_events (org_id, retraction_id, event, actor_id, recorded_at) "
            "VALUES (%s, %s, 'opened', %s, now()) RETURNING id",
            (org, retraction, user),
        )
        ids["retraction_review_events"] = cur.fetchone()[0]
    conn.commit()
    return ids


def test_purging_a_report_and_its_run_document_tombstones_the_new_evidence_and_deletes_nothing(
    dao, conn, session_a, retention
):
    dao._create_system_session(session_a.org_id)
    unit = _full_unit(dao, conn, session_a)
    new = _add_new_evidence(conn, session_a, unit)
    for table, row_id in new.items():
        assert _live(conn, table, row_id), f"{table} should start live"

    _tombstone_amendment_report_directly(conn, session_a, unit["amendment_report_id"], NOW)
    assert unit["report_id"] in retention.purge_expired(session_a.org_id, "report", now=NOW).tombstoned_ids
    assert unit["interp_id"] in retention.purge_expired(session_a.org_id, "run_document", now=NOW).tombstoned_ids

    for table, row_id in new.items():
        assert not _live(conn, table, row_id), f"{table} should be unreadable after the purge"
        assert _fetchone(conn, f"SELECT id FROM {table} WHERE id = %s", (row_id,)) is not None, (
            f"{table}: D4, never deleted"
        )


def test_the_cascade_works_with_the_privileges_the_retention_principal_holds_after_0017(dao, conn, session_a):
    """Run the same purge as `clinical_retention` itself (SET ROLE), so a cascade statement touching a column outside the
    tombstone pair would fail here with a privilege error instead of passing on the superuser connection."""
    from clinical.retention import RetentionPrincipal

    dao._create_system_session(session_a.org_id)
    unit = _full_unit(dao, conn, session_a)
    new = _add_new_evidence(conn, session_a, unit)
    _tombstone_amendment_report_directly(conn, session_a, unit["amendment_report_id"], NOW)
    conn.execute("SET ROLE clinical_retention")
    try:
        principal = RetentionPrincipal(conn)
        assert unit["report_id"] in principal.purge_expired(session_a.org_id, "report", now=NOW).tombstoned_ids
        assert unit["interp_id"] in principal.purge_expired(session_a.org_id, "run_document", now=NOW).tombstoned_ids
        conn.commit()
    finally:
        conn.rollback()
        conn.execute("RESET ROLE")
        conn.commit()
    for table, row_id in new.items():
        assert not _live(conn, table, row_id), table
    assert uuid.UUID(str(unit["report_id"]))


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
