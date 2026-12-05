# ruff: noqa: F811
"""FINAL CLOSURE D5: every patient-portal report read is an append-only audit event.

Pinned here: one event per read (repeated reads are separate events); a denied read -- another patient's report, another
organisation's report, the caller's own unreleased report, an invented id -- is audited under the CALLER's organisation with the id
the caller supplied and the acting patient; a list read is audited with the ids and count; the rows hold identifiers and counts and
no content; the audit write is part of the read's own transaction, so it cannot be silently dropped (a failed audit write fails the
read and serves nothing); tenant isolation of the audit itself.

Policy items (retention, partitioning, volume, indexing) are evaluated in docs/PORTAL_READ_AUDIT_VOLUME.md and need compliance/security
approval; none is decided by these tests.
"""

import json
import uuid

import pytest

from clinical.data_access import NotFoundError
from clinical.tests.test_w135_patient_report_access import (  # noqa: F401  (fixtures and helpers)
    PASSWORD,
    _pipeline,
    clinical_dsn,
    conn,
    dao,
    reset_the_login_throttle,
    vcf,
    world,
)

READ_ACTIONS = ("portal_report_read", "portal_reports_read")
ALLOWED_DETAIL_KEYS = {
    "surface", "actor", "patient_id", "correlation_id", "withdrawn_notice_served",
    "report_count", "report_ids", "report_ids_truncated",
}


def _session(dao, org, which="first_email"):
    return dao.patient_login(org[which], org["org_id"], PASSWORD)


def _rows(conn, org_id=None):
    conn.rollback()
    with conn.cursor() as cur:
        sql = "SELECT log_id, org_id, user_id, action, resource_type, resource_id, outcome, details FROM audit_log WHERE action = ANY(%s)"
        params = [list(READ_ACTIONS)]
        if org_id is not None:
            sql += " AND org_id = %s"
            params.append(org_id)
        cur.execute(sql + " ORDER BY log_id", params)
        return [
            dict(zip(("log_id", "org_id", "user_id", "action", "resource_type", "resource_id", "outcome", "details"), r))
            for r in cur.fetchall()
        ]


def _released(dao, conn, world, vcf, org="a", patient="first_patient"):
    _, report_id = _pipeline(dao, world[org], world[org][patient], vcf, "released")
    conn.commit()
    return report_id


def test_a_successful_read_is_one_success_event_naming_the_actor_org_and_report(dao, conn, world, vcf):
    org = world["a"]
    report_id = _released(dao, conn, world, vcf)
    session = _session(dao, org)
    before = len(_rows(conn))
    dao.get_my_released_report(session, uuid.UUID(str(report_id)), correlation_id="req-1234")
    new = _rows(conn)[before:]
    assert len(new) == 1
    row = new[0]
    assert row["action"] == "portal_report_read" and row["outcome"] == "success" and row["resource_type"] == "report"
    assert str(row["org_id"]) == str(org["org_id"]) and row["resource_id"] == str(report_id)
    d = row["details"] if isinstance(row["details"], dict) else json.loads(row["details"])
    assert d["surface"] == "detail" and d["correlation_id"] == "req-1234"
    assert d["patient_id"] == str(org["first_patient"]) and d["actor"].startswith("patient_login:")
    assert set(d) <= ALLOWED_DETAIL_KEYS  # identifiers only: no content, no variant, no hash, no credential


def test_repeated_reads_are_separate_events(dao, conn, world, vcf):
    org = world["a"]
    report_id = uuid.UUID(str(_released(dao, conn, world, vcf)))
    session = _session(dao, org)
    before = len(_rows(conn))
    for n in range(3):
        dao.get_my_released_report(session, report_id, correlation_id=f"r{n}")
    new = _rows(conn)[before:]
    assert [r["outcome"] for r in new] == ["success"] * 3
    ids = [(r["details"] if isinstance(r["details"], dict) else json.loads(r["details"]))["correlation_id"] for r in new]
    assert ids == ["r0", "r1", "r2"]  # three events, each with its own correlation id; none merged or deduplicated


def test_a_list_read_is_one_event_with_the_ids_and_the_count(dao, conn, world, vcf):
    org = world["a"]
    r1, r2 = (str(_released(dao, conn, world, vcf)) for _ in range(2))
    session = _session(dao, org)
    before = len(_rows(conn))
    dao.list_my_released_reports(session, correlation_id="list-1")
    (row,) = _rows(conn)[before:]
    d = row["details"] if isinstance(row["details"], dict) else json.loads(row["details"])
    assert row["action"] == "portal_reports_read" and row["outcome"] == "success"
    assert d["surface"] == "list" and d["report_count"] == 2 and sorted(d["report_ids"]) == sorted([r1, r2])
    assert set(d) <= ALLOWED_DETAIL_KEYS


@pytest.mark.parametrize("who", ["other_patient_same_org", "other_org_patient", "own_unreleased", "invented"])
def test_a_denied_read_is_audited_under_the_callers_organisation_and_names_the_actor(dao, conn, world, vcf, who):
    a, b = world["a"], world["b"]
    foreign = uuid.UUID(str(_released(dao, conn, world, vcf)))  # org A, first patient, released
    if who == "other_patient_same_org":
        session, wanted, home = _session(dao, a, "second_email"), foreign, a
    elif who == "other_org_patient":
        session, wanted, home = _session(dao, b, "second_email"), foreign, b
    elif who == "own_unreleased":
        _, unreleased = _pipeline(dao, a, a["second_patient"], vcf, "approved")
        conn.commit()
        session, wanted, home = _session(dao, a, "second_email"), uuid.UUID(str(unreleased)), a
    else:
        session, wanted, home = _session(dao, a, "second_email"), uuid.uuid4(), a
    before = len(_rows(conn))
    with pytest.raises(NotFoundError):
        dao.get_my_released_report(session, wanted, correlation_id="deny-1")
    new = _rows(conn)[before:]
    assert len(new) == 1, new
    row = new[0]
    assert row["action"] == "portal_report_read" and row["outcome"] == "denied"
    assert str(row["org_id"]) == str(home["org_id"])  # the CALLER'S organisation, never the owner's
    assert row["resource_id"] == str(wanted)  # the id the caller supplied
    d = row["details"] if isinstance(row["details"], dict) else json.loads(row["details"])
    assert d["correlation_id"] == "deny-1" and d["patient_id"] == str(home["second_patient"])
    assert set(d) <= ALLOWED_DETAIL_KEYS


def test_the_owners_audit_partition_learns_nothing_of_a_foreign_probe(dao, conn, world, vcf):
    a, b = world["a"], world["b"]
    foreign = uuid.UUID(str(_released(dao, conn, world, vcf)))
    before_a = len(_rows(conn, a["org_id"]))
    with pytest.raises(NotFoundError):
        dao.get_my_released_report(_session(dao, b, "second_email"), foreign)
    assert len(_rows(conn, a["org_id"])) == before_a  # org A sees nothing of org B's patient probing its report id
    assert any(r["outcome"] == "denied" and str(r["org_id"]) == str(b["org_id"]) for r in _rows(conn, b["org_id"]))


def test_a_failed_audit_write_fails_the_read_and_serves_nothing(dao, conn, world, vcf, monkeypatch):
    org = world["a"]
    report_id = uuid.UUID(str(_released(dao, conn, world, vcf)))
    session = _session(dao, org)
    before = len(_rows(conn))
    original = dao._write_audit_entry

    def broken(action, *args, **kwargs):
        if action == "portal_report_read":
            raise RuntimeError("audit store unavailable")
        return original(action, *args, **kwargs)

    monkeypatch.setattr(dao, "_write_audit_entry", broken)
    with pytest.raises(RuntimeError):
        dao.get_my_released_report(session, report_id)  # the read is NOT served without its audit event
    monkeypatch.undo()
    conn.rollback()
    assert [r for r in _rows(conn)[before:] if r["outcome"] == "success"] == []  # no success row for a read that did not happen


def test_the_audit_rows_cannot_be_updated_or_deleted_by_the_application_role(dao, conn, world, vcf):
    """Append-only is a database grant, not a convention (schema.sql: INSERT and SELECT only for the application role)."""
    with conn.cursor() as cur:
        cur.execute("SELECT has_table_privilege('clinical_app', 'audit_log', 'UPDATE'), has_table_privilege('clinical_app', 'audit_log', 'DELETE')")
        assert cur.fetchone() == (False, False)


def test_correlation_id_is_taken_from_a_safe_header_or_generated():
    from types import SimpleNamespace

    from clinical.portal_endpoints import _correlation_id

    request = lambda **h: SimpleNamespace(headers={k.lower().replace("_", "-"): v for k, v in h.items()})  # noqa: E731
    assert _correlation_id(request(X_Request_ID="abc-123_x.9")) == "abc-123_x.9"
    assert _correlation_id(request(X_Correlation_ID="corr-1")) == "corr-1"
    for bad in ("", "has space", "x" * 65, "new\nline", "<script>", "'; DROP TABLE audit_log;--"):
        generated = _correlation_id(request(X_Request_ID=bad))
        assert generated != bad and len(generated) == 32  # a fresh id; the unsafe value never reaches the append-only row
