"""
AUTH-01: exception work items are gated by role. (Stabilisation sprint, register id AUTH-01.)

BEFORE (reproduced over HTTP against the real app by the audit): an account holding NO role, and an Auditor, could list an order's
exceptions, read the worklist, and PATCH /exceptions/{id} with ANY action string, repeatedly, overwriting who resolved it and how;
`retry_check` is what re-queues failed genomic submissions, so a role-less account could trigger re-processing.

NOW: reading needs a staff role (Auditor included, read-only) or the worker's System session; RESOLVING needs an operational role
(Administrator, Orderer, Lab technician, Interpreter, Approver); the action must be a known `ResolutionAction`; and an exception
that is already resolved is not resolved again: the second call is a harmless no-op that keeps the first decision. Tenant isolation is unchanged: another organisation's exception is still a 404.
Which role should OWN which exception category is NOT decided here (register item D-10).
"""

import uuid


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


def _events(conn, exc):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM exception_events WHERE exception_id = %s", (exc,))
        return cur.fetchone()[0]


def _row(conn, exc):
    with conn.cursor() as cur:
        cur.execute("SELECT status, resolution_action, last_resolved_by FROM exceptions WHERE id = %s", (exc,))
        return cur.fetchone()


class TestRolelessAndAuditorCannotWrite:
    def test_a_roleless_account_can_neither_read_nor_resolve(self, client, world, dao, conn):
        a = world["a"]
        oid, exc = _make_exception(dao, conn, a)
        before_events, before_row = _events(conn, exc), _row(conn, exc)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["nobody_email"])}
        assert client.get(f"/exceptions/orders/{oid}", cookies=ck).status_code == 403
        assert client.get("/exceptions/worklist?owner=orderer", cookies=ck).status_code == 403
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "retry_check", "resolution_note": "x"}, cookies=ck
        )
        assert r.status_code == 403
        conn.rollback()
        assert _events(conn, exc) == before_events, "a refused resolve must write no event"
        assert _row(conn, exc) == before_row, "and must not change the exception"

    def test_an_auditor_can_read_but_not_resolve(self, client, world, dao, conn):
        a = world["a"]
        oid, exc = _make_exception(dao, conn, a)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["auditor_email"])}
        assert client.get(f"/exceptions/orders/{oid}", cookies=ck).status_code == 200
        assert client.get("/exceptions/worklist?owner=orderer", cookies=ck).status_code == 200
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "retry_check", "resolution_note": "x"}, cookies=ck
        )
        assert r.status_code == 403
        conn.rollback()
        assert _row(conn, exc)[0] == "open"


class TestOperationalRolesStillWork:
    def test_an_orderer_resolves_once_with_a_known_action(self, client, world, dao, conn):
        a = world["a"]
        oid, exc = _make_exception(dao, conn, a)
        base = _events(conn, exc)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["orderer_email"])}
        r = client.patch(
            f"/exceptions/{exc}",
            json={"resolution_action": "accept_failure", "resolution_note": "reviewed"},
            cookies=ck,
        )
        assert r.status_code == 200 and r.json()["status"] == "resolved"
        conn.rollback()
        assert _events(conn, exc) == base + 1

    def test_an_unknown_action_is_a_400_and_changes_nothing(self, client, world, dao, conn):
        a = world["a"]
        oid, exc = _make_exception(dao, conn, a)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["orderer_email"])}
        r = client.patch(f"/exceptions/{exc}", json={"resolution_action": "banana", "resolution_note": "x"}, cookies=ck)
        assert r.status_code == 400
        conn.rollback()
        assert _row(conn, exc)[0] == "open"

    def test_resolving_twice_is_a_noop_and_keeps_the_first_decision(self, client, world, dao, conn):
        a = world["a"]
        oid, exc = _make_exception(dao, conn, a)
        ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a["orderer_email"])}
        assert (
            client.patch(
                f"/exceptions/{exc}",
                json={"resolution_action": "accept_failure", "resolution_note": "first"},
                cookies=ck,
            ).status_code
            == 200
        )
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "retry_check", "resolution_note": "second"}, cookies=ck
        )
        assert r.status_code == 200, "an impatient second click is tolerated (test_exception_recovery pins it)"
        conn.rollback()
        status, action, _ = _row(conn, exc)
        assert (status, action) == ("resolved", "accept_failure"), "the first decision must survive"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM exception_events WHERE exception_id = %s AND action = 'resolve'", (exc,))
            assert cur.fetchone()[0] == 1, "the second click appended no second resolve event"

    def test_every_operational_role_may_read_and_resolve(self, client, world, dao, conn):
        a = world["a"]
        for role_email in ("admin_email", "orderer_email", "labtech_email", "interpreter_email", "approver_email"):
            oid, exc = _make_exception(dao, conn, a)
            ck = {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a[role_email])}
            assert client.get(f"/exceptions/orders/{oid}", cookies=ck).status_code == 200, role_email
            r = client.patch(
                f"/exceptions/{exc}", json={"resolution_action": "accept_failure", "resolution_note": "ok"}, cookies=ck
            )
            assert r.status_code == 200, (role_email, r.text)


class TestTenantIsolationIsUnchanged:
    def test_another_organisations_orderer_still_gets_404_for_the_resolve_and_the_row_is_untouched(
        self, client, world, dao, conn
    ):
        a, b = world["a"], world["b"]
        oid, exc = _make_exception(dao, conn, a)
        ck = {STAFF_COOKIE: _staff_cookie(client, b["org_id"], b["orderer_email"])}
        r = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "accept_failure", "resolution_note": "x"}, cookies=ck
        )
        assert r.status_code == 404
        conn.rollback()
        assert _row(conn, exc)[0] == "open"


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
