"""
B11 -- regressions for the DEFECTS the bound-role run of the suite found in the application (not in the tests), each with a negative control.

Found by running the existing clinical suite with `CLINICAL_TEST_BOUND_ROLES=1` (every data-access call under `clinical_web` / `clinical_worker` /
`clinical_auth`, tenant bound from a live token; docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md). They are invisible to the owner-connection suite because the
owner has no row-level security: an UNBOUND statement sees no rows, and a legitimate caller is then answered "not found" or "not permitted".

  1. A GATE THAT COMMITS DROPPED THE TENANT BINDING. The role gates (`_require_role` and its siblings) called the PUBLIC `get_user_roles`, which is
     `@transactional` and commits when it is the outermost transactional call, as it is inside the gate-and-delegate wrappers (`approve_report`,
     `release_report`, `record_disagreement_claim`). The commit ended the transaction the request role had bound to its organisation, so the rest of
     the call ran unbound: an Approver of organisation A was refused "requires the Approver role" on `/review/reports/{id}/approval` and `/release`
     (HTTP 403) and `/disagreement` answered 404. Fixed by `_user_roles_rows` (the same read, no transaction boundary) and by binding at the start of
     every transaction the audit decorator opens.
  2. READ METHODS THAT NEVER BOUND. `@auditable(auditable=False)` returned the function without binding: `get_patient`, `get_order`, `get_consent`,
     `get_sample`, `check_order_data`, ... reached the database unbound as the outermost call and answered "nothing there" unless an earlier call in
     the same open transaction had happened to bind it. Fixed in the decorator (bind when outermost, nothing nested inside will).

Scratch PostgreSQL only; real logins for `clinical_auth` (login) and `clinical_web` (every call under test).
"""

import datetime

import pytest

from clinical.data_access import AuthorizationError, BcryptHasher, DataAccess
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures and helpers)
    _make_interpretation,
    _set_report_state,
)
from clinical.tests.verify_data11_support import AUTH, WEB, login_as

# the fixtures of the phase-6 module build the schema and the two organisations; they are imported, not copied
from clinical.tests.test_phase_6_approval_release import conn, dao, org_a, org_b, session_a, session_b, approver_a  # noqa: F401,E402

# ruff: noqa: F811

PASSWORD = "password"


@pytest.fixture()
def roles(conn):
    """The roles need LOGIN and the scratch password for this test (the phase-6 fixtures create them without)."""
    from clinical.tests.bound_roles import ensure_login_roles
    from clinical.tests.test_privilege_boundary import DSN

    ensure_login_roles(DSN, ("clinical_web", "clinical_worker", "clinical_auth"))
    yield


@pytest.fixture()
def real(roles):
    """(auth, web): data-access objects on REAL logins as the authenticator and as the request role."""
    auth_conn, web_conn = login_as(AUTH), login_as(WEB)
    auth = DataAccess(auth_conn, password_hasher=BcryptHasher(rounds=4), tenant_mode="auth")
    web = DataAccess(web_conn, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
    yield auth, web
    auth_conn.close()
    web_conn.close()


def _login_real(auth, email, org_id):
    return auth.login(email, org_id, PASSWORD)


class _Watched:
    """A connection wrapper that asks the database, before EVERY statement of the data-access layer, whether the transaction is bound to a
    tenant (`public.bound_tenant()`, executable by the request role). A statement that runs unbound sees no rows and writes none."""

    def __init__(self, real):
        self._real = real
        self.unbound: list[str] = []

    def cursor(self, *args, **kwargs):
        outer = self
        real_cursor = self._real.cursor(*args, **kwargs)

        class Cursor:
            def execute(self, sql, params=()):
                text = " ".join(str(sql).split())
                if "bind_tenant" not in text:
                    with outer._real.cursor() as probe:
                        probe.execute("SELECT public.bound_tenant()")
                        if probe.fetchone()[0] is None:
                            outer.unbound.append(text[:100])
                real_cursor.execute(sql, params)
                return self

            def __getattr__(self, name):
                return getattr(real_cursor, name)

        return Cursor()

    def commit(self):
        self._real.commit()

    def rollback(self):
        self._real.rollback()

    def __getattr__(self, name):
        return getattr(self._real, name)


class TestAGateThatCommitsMustNotDropTheTenantBinding:
    def _approved_world(self, real, dao, conn, org_a, session_a, email):
        auth, web = real
        interp = _make_interpretation(dao, conn, session_a)
        report_id = dao.create_report(session_a, interp)
        _set_report_state(conn, report_id, "under_review")
        approver_id = dao.create_user(org_a, email, PASSWORD)
        dao.assign_role(
            session_a, approver_id, "Approver", basis="Board-certified clinical geneticist, licence #B11-001"
        )
        approver = _login_real(auth, email, org_a)
        assert approver.token  # a real bound token
        return report_id, approver_id, approver

    def test_an_approver_approves_and_releases_through_the_request_role_and_no_statement_runs_unbound(
        self, real, dao, conn, org_a, session_a
    ):
        auth, web = real
        report_id, approver_id, approver = self._approved_world(
            real, dao, conn, org_a, session_a, "approver-b11@org-a.test"
        )
        watched = _Watched(web._DataAccess__connection)
        watching = DataAccess(watched, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
        watching.approve_report(approver, report_id)
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT state, approver_id FROM reports WHERE id = %s", (report_id,))
            assert cur.fetchone() == ("approved", approver_id)
        conn.rollback()
        watching.release_report(approver, report_id)
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM reports WHERE id = %s", (report_id,))
            assert cur.fetchone()[0] == "released"
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_log WHERE action IN ('report_approved', 'report_released') AND outcome = 'success' AND user_id = %s",
                (approver_id,),
            )
            assert cur.fetchone()[0] == 2
        assert watched.unbound == [], watched.unbound

    def test_negative_control_the_old_gate_that_called_the_committing_public_reader_runs_statements_unbound(
        self, real, dao, conn, org_a, session_a, monkeypatch
    ):
        """The same release with the gate as it was (it read the roles through the public, COMMITTING `get_user_roles`): the gate's own commit
        ends the bound transaction and the next statement of the same call (the already-released check) runs unbound. This is the defect,
        reproduced and made visible; the test above is the fix."""
        auth, web = real
        report_id, approver_id, approver = self._approved_world(
            real, dao, conn, org_a, session_a, "approver-b11b@org-a.test"
        )
        web.approve_report(approver, report_id)
        conn.rollback()
        watched = _Watched(web._DataAccess__connection)
        watching = DataAccess(watched, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")

        def old_require_role(self, session, role, *, _second_factor_exempt=False):
            held = {a.role for a in self.get_user_roles(session)}  # the public method: it COMMITS
            if role not in held:
                raise AuthorizationError(f"This action requires the {role} role.")

        monkeypatch.setattr(DataAccess, "_require_role", old_require_role)
        watching.release_report(approver, report_id)
        assert any("release_events" in s for s in watched.unbound), watched.unbound


class TestNonAuditedReadsBindTheirOwnTenant:
    def _world(self, real, dao, conn, org_a, session_a):
        auth, web = real
        session = _login_real(auth, "admin@org-a.test", org_a)
        patient_id = web.create_patient(session, "Bound Reader", datetime.date(1990, 1, 1), "F")
        consent_id = web.record_consent(session, patient_id, "testing")
        return web, session, patient_id, consent_id

    @pytest.mark.parametrize("reader", ["get_patient", "get_consent"])
    def test_the_outermost_non_audited_read_returns_the_row_not_nothing(
        self, real, dao, conn, org_a, session_a, reader
    ):
        web, session, patient_id, consent_id = self._world(real, dao, conn, org_a, session_a)
        # a COMMITTING call first: the transaction that bound the tenant is over; the read below is the outermost call of a new one
        found = (
            web.get_patient(session, patient_id) if reader == "get_patient" else web.get_consent(session, consent_id)
        )
        assert found is not None

    def test_negative_control_without_the_binding_the_same_read_answers_nothing(
        self, real, dao, conn, org_a, session_a, monkeypatch
    ):
        import clinical.data_access as module

        web, session, patient_id, consent_id = self._world(real, dao, conn, org_a, session_a)
        monkeypatch.setattr(module, "_is_transactional", lambda func: True)  # the branch that skips the bind, as it was
        assert web.get_patient(session, patient_id) is None  # unbound: row-level security fails closed
        web._DataAccess__connection.rollback()
