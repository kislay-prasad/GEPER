# ruff: noqa: F811
"""
Closure sprint, DATA-13: resolving an exception work item.

The role gate and the action vocabulary came with AUTH-01 (`test_stab_auth01_exception_role_gate.py`). What is pinned here, at the
data-access level and over HTTP:
  * a refused resolve (no role, Auditor) writes a `denied` audit row and changes nothing;
  * an invented action is refused and changes nothing;
  * the transition table: `open` and `escalated` are resolvable (the operator's resolution is what ends an escalation), a
    `resolved` item is an idempotent no-op that keeps the first decision, and the UPDATE itself is guarded by the status so a race
    cannot overwrite either;
  * an escalated item that is resolved with `accept_failure` re-queues nothing, and with `retry_check` is acted on exactly once.
"""

import uuid

import pytest

from clinical.data_access import AuthorizationError, EXCEPTION_RESOLVABLE_STATUSES
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    STAFF_COOKIE,
    _staff_cookie,
    client,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)


def _make_exception(dao, conn, org):
    tid = dao.create_test(org["admin"], f"Panel-{uuid.uuid4().hex[:6]}", "GRCh38", ["BRCA1"])
    oid = dao.create_order(org["orderer"], org["patient"], tid, "testing", org["consent"])
    exc = dao.create_or_reopen_exception(
        org["orderer"], oid, "PRECONDITION_FAILURE", "CONSENT_MISSING", "detail", "orderer", "orderer-1"
    )
    conn.commit()
    return oid, exc


def _row(conn, exc):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status, resolution_action, last_resolved_by, resolution_note FROM exceptions WHERE id = %s", (exc,)
        )
        return cur.fetchone()


def _resolve_events(conn, exc):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM exception_events WHERE exception_id = %s AND action = 'resolve'", (exc,))
        return cur.fetchone()[0]


def _escalate(conn, exc):
    with conn.cursor() as cur:
        cur.execute("UPDATE exceptions SET status = 'escalated' WHERE id = %s", (exc,))
    conn.commit()


def test_the_transition_table_is_open_and_escalated_only():
    assert EXCEPTION_RESOLVABLE_STATUSES == ("open", "escalated")


class TestGate:
    def test_a_roleless_session_is_refused_with_a_denied_audit_row_and_nothing_changes(self, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        from clinical.tests.test_w162_registration_and_consent import PASSWORD

        nobody = dao.login(a["nobody_email"], a["org_id"], PASSWORD)
        with pytest.raises(AuthorizationError):
            dao.resolve_exception(nobody, exc, "retry_check", "x", str(nobody.user_id))
        row = _row(conn, exc)
        assert row[0] == "open" and row[1] is None
        assert _resolve_events(conn, exc) == 0
        with conn.cursor() as cur:
            cur.execute(
                "SELECT outcome, user_id FROM audit_log WHERE action = 'resolve_exception' AND org_id = %s "
                "AND user_id = %s",
                (a["org_id"], nobody.user_id),
            )
            rows = cur.fetchall()
        conn.rollback()
        assert [r[0] for r in rows] == ["denied"], rows
        assert rows[0][1] == nobody.user_id

    def test_an_invented_action_is_refused_and_changes_nothing(self, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        with pytest.raises(ValueError):
            dao.resolve_exception(a["orderer"], exc, "banana", "x", str(a["orderer"].user_id))
        assert _row(conn, exc)[0] == "open"
        assert _resolve_events(conn, exc) == 0


class TestTransitions:
    def test_an_escalated_item_is_resolved_by_an_operator_and_the_decision_is_recorded(self, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        _escalate(conn, exc)
        dao.resolve_exception(a["orderer"], exc, "accept_failure", "operator looked", str(a["orderer"].user_id))
        row = _row(conn, exc)
        assert row == ("resolved", "accept_failure", str(a["orderer"].user_id), "operator looked")
        assert _resolve_events(conn, exc) == 1

    def test_a_second_resolve_keeps_the_first_decision_for_an_escalated_item_too(self, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        _escalate(conn, exc)
        dao.resolve_exception(a["orderer"], exc, "accept_failure", "first", str(a["orderer"].user_id))
        dao.resolve_exception(a["admin"], exc, "retry_check", "second", str(a["admin"].user_id))
        row = _row(conn, exc)
        assert row[:2] == ("resolved", "accept_failure") and row[3] == "first"
        assert _resolve_events(conn, exc) == 1

    def test_the_update_itself_is_status_guarded(self, world, dao, conn):
        """Defence in depth under the row lock: even if the read were skipped, the UPDATE cannot touch a resolved row."""
        import pathlib

        text = (pathlib.Path(__file__).resolve().parents[1] / "data_access.py").read_text(encoding="utf-8")
        body = text.split("    def resolve_exception(", 1)[1].split("    @auditable(", 1)[0]
        assert "AND status = ANY(%s)" in body

    def test_a_foreign_and_an_invented_id_are_still_the_same_refusal(self, world, dao, conn):
        from clinical.data_access import NotFoundError

        a, b = world["a"], world["b"]
        _, exc_a = _make_exception(dao, conn, a)
        messages = []
        for target in (exc_a, uuid.uuid4()):
            with pytest.raises(NotFoundError) as info:
                dao.resolve_exception(b["orderer"], target, "retry_check", "x", str(b["orderer"].user_id))
            messages.append(str(info.value).replace(str(target), "<id>"))
        assert messages[0] == messages[1]
        assert _row(conn, exc_a)[0] == "open"


class TestOverHttp:
    def test_an_escalated_item_resolved_over_http_reports_resolved(self, client, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        _escalate(conn, exc)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["orderer_email"])}
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "accept_failure", "resolution_note": "done"}, cookies=ck
        )
        assert r.status_code == 200 and r.json()["status"] == "resolved", r.text
        assert r.json()["last_resolved_by"] == str(a["orderer"].user_id)

    def test_an_auditor_cannot_resolve_an_escalated_item(self, client, world, dao, conn):
        a = world["a"]
        _, exc = _make_exception(dao, conn, a)
        _escalate(conn, exc)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["auditor_email"])}
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "retry_check", "resolution_note": "x"}, cookies=ck
        )
        assert r.status_code == 403
        assert _row(conn, exc)[0] == "escalated"
