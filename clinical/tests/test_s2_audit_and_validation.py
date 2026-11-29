"""
clinical/tests/test_s2_audit_and_validation.py
──────────────────────────────────────────────

Work package S2: DBP-01, IDN-09, IDN-03 (partial) and IDN-06. Real PostgreSQL, real HTTP, the real bcrypt hasher at a low
cost. Every test here was written to FAIL against the behaviour before the change (see the negative controls in the
S2 report): an assertion that would also pass against the old code proves nothing.

DBP-01  an `@auditable` act and its success audit row commit TOGETHER (atomic is the default). A failure of the audit
        write rolls the act back and leaves an `error` row but no success row. A refusal rolls the act back and leaves a
        `denied` row. login/patient_login are the deliberate exceptions: their failed-attempt counter and `login_failed`
        row must survive the AuthenticationError, or lockout would never engage.
IDN-09  a failed staff login writes ONE `login_failed` row and no `login_succeeded` row at all.
IDN-03  a password the service cannot store (empty, over 72 bytes) is refused before the hasher and answered 400, not 500.
        NOT tested because NOT changed: a minimum length or composition rule (authentication policy, D-08), and e-mail
        normalisation (it would need a migration for existing mixed-case rows).
IDN-06  every audit row is reachable through the admin route: cursor paging in both orders, filters, and no other
        organisation's rows, ever.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from clinical.data_access import (
    MAX_PASSWORD_BYTES,
    AuthenticationError,
    AuthorizationError,
    InvalidPasswordError,
    auditable,
    validate_password,
)
from clinical.tests import test_w136_trends_retraction as _w136
from clinical.tests.test_w136_trends_retraction import PASSWORD, STAFF_COOKIE, _staff_login

# Fixtures bound as names (see test_w169_portal_visibility for why).
client = _w136.client
clinical_dsn = _w136.clinical_dsn
conn = _w136.conn
dao = _w136.dao
reset_the_login_throttle = _w136.reset_the_login_throttle
world = _w136.world


@pytest.fixture()
def other(clinical_dsn):
    """A SECOND connection: what another session of the database sees, i.e. only what was COMMITTED."""
    import psycopg

    connection = psycopg.connect(clinical_dsn, autocommit=False, connect_timeout=10)
    yield connection
    connection.close()


def _scalar(connection, sql, params=()):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        value = cur.fetchone()[0]
    connection.rollback()
    return value


def _inject_audit_failure(dao, action):
    """Make the SUCCESS audit write of one action fail, the way a database fault between the act and its record would."""
    real = dao._write_audit_entry

    def faulty(act, resource_type, *args, **kwargs):
        if act == action and kwargs.get("outcome") == "success":
            raise RuntimeError("injected: the audit write failed")
        return real(act, resource_type, *args, **kwargs)

    dao._write_audit_entry = faulty


# ─────────────────────────────────────────────────── DBP-01 ──────────────────────────────────────────────────────────
class TestTheActAndItsAuditRowCommitTogether:
    def test_a_successful_act_and_its_row_are_both_visible_to_another_session(self, dao, other, world):
        org = world["a"]
        before = _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],))
        dao.create_patient(org["staff"], "Atomic Success", dt.date(2000, 1, 1), "F")
        assert _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],)) == before + 1
        assert (
            _scalar(
                other,
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'patient_created' AND outcome = 'success'",
                (org["org_id"],),
            )
            >= 1
        )

    def test_a_failed_audit_write_rolls_the_act_back_and_leaves_no_success_row(self, dao, other, world):
        org = world["a"]
        patients_before = _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],))
        successes_before = _scalar(
            other,
            "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'patient_created' AND outcome = 'success'",
            (org["org_id"],),
        )
        _inject_audit_failure(dao, "patient_created")

        with pytest.raises(RuntimeError, match="injected"):
            dao.create_patient(org["staff"], "Never Committed", dt.date(2000, 1, 1), "F")

        # THE POINT: no act without its record. Before DBP-01 the patient row had already been committed.
        assert _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],)) == patients_before
        assert (
            _scalar(
                other,
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'patient_created' AND outcome = 'success'",
                (org["org_id"],),
            )
            == successes_before
        )
        # ...and the failure itself is on the record.
        assert (
            _scalar(
                other,
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'patient_created' AND outcome = 'error'",
                (org["org_id"],),
            )
            == 1
        )

    def test_a_refused_act_leaves_no_write_and_one_denied_row(self, dao, conn, other, world):
        org = world["a"]
        dao.create_user(org["org_id"], "norole@a.example", PASSWORD)
        norole = dao.login("norole@a.example", org["org_id"], PASSWORD)
        patients_before = _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],))

        with pytest.raises(AuthorizationError):
            dao.create_patient(norole, "Refused", dt.date(2000, 1, 1), "F")

        assert _scalar(other, "SELECT count(*) FROM patients WHERE org_id = %s", (org["org_id"],)) == patients_before
        assert (
            _scalar(
                other,
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'patient_created' AND outcome = 'denied'",
                (org["org_id"],),
            )
            == 1
        )

    def test_the_default_is_atomic_and_a_denials_only_wrapper_never_is(self):
        class Connection:
            def __init__(self):
                self.commits = 0
                self.rollbacks = 0

            def commit(self):
                self.commits += 1

            def rollback(self):
                self.rollbacks += 1

        class Stub:
            def __init__(self):
                self._in_transaction = False
                self.seen_in_transaction = None
                self._DataAccess__connection = Connection()

            def _write_audit_entry(self, *args, **kwargs):
                pass

            def _get_actor_role(self, session):
                return "Tester"

            @auditable(action="act", resource_type="thing", resource_id_param="thing_id")
            def act(self, session, thing_id):
                self.seen_in_transaction = self._in_transaction
                return "ok"

            @auditable(action="wrap", resource_type="thing", auditable=False, audit_denials_only=True, reason="test")
            def wrap(self, session, thing_id):
                self.seen_in_transaction = self._in_transaction
                return "ok"

            @auditable(action="plain", resource_type="thing", resource_id_param="thing_id", atomic=False)
            def plain(self, session, thing_id):
                self.seen_in_transaction = self._in_transaction
                return "ok"

        from clinical.data_access import Session

        stub = Stub()
        session = Session(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
        stub.act(session, "t")
        assert stub.seen_in_transaction is True, "the default must own the transaction"
        assert stub._DataAccess__connection.commits == 1, "act and audit row commit ONCE"
        assert stub._in_transaction is False, "the flag is released afterwards"

        stub.seen_in_transaction = None
        stub.plain(session, "t")
        assert stub.seen_in_transaction is False, "atomic=False must not open the outer transaction"

        stub.seen_in_transaction = None
        stub._DataAccess__connection.commits = 0
        stub.wrap(session, "t")
        assert stub.seen_in_transaction is False, "a denials-only wrapper writes no success row and owns nothing"
        assert stub._DataAccess__connection.commits == 0


class TestLoginKeepsItsFailedAttemptEvidence:
    def test_failed_logins_persist_the_counter_and_one_row_each_and_no_success_row(self, dao, other, world):
        org = world["a"]
        email = org["staff_email"]
        for _ in range(3):
            with pytest.raises(AuthenticationError):
                dao.login(email, org["org_id"], "the wrong password")

        # Visible from ANOTHER session, i.e. committed: the AuthenticationError did not roll it back.
        assert (
            _scalar(
                other,
                "SELECT failed_login_attempts FROM users WHERE org_id = %s AND email = %s",
                (org["org_id"], email),
            )
            == 3
        )
        assert (
            _scalar(
                other, "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'login_failed'", (org["org_id"],)
            )
            == 3
        )
        # IDN-09: NO non-success row is named login_succeeded for these failures. Counted over the WHOLE table, because
        # the generic error row of a requires_session=False method carries org_id NULL: an org-filtered count is blind to it.
        assert (
            _scalar(other, "SELECT count(*) FROM audit_log WHERE action = 'login_succeeded' AND outcome <> 'success'")
            == 0
        )

    def test_a_successful_login_writes_exactly_one_success_row(self, dao, other, world):
        org = world["b"]
        before = _scalar(
            other,
            "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'login_succeeded' AND outcome = 'success'",
            (org["org_id"],),
        )
        dao.login(org["staff_email"], org["org_id"], PASSWORD)
        assert (
            _scalar(
                other,
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action = 'login_succeeded' AND outcome = 'success'",
                (org["org_id"],),
            )
            == before + 1
        )

    def test_an_unexpected_exception_during_login_still_writes_an_error_row(self, dao, other, world):
        org = world["a"]
        # An unexpected failure is not a refusal the method recorded itself, so the generic error row is kept. (Its org_id
        # is NULL because a requires_session=False error row has no principal to take it from: behaviour unchanged.)
        count_sql = "SELECT count(*) FROM audit_log WHERE action = 'login_succeeded' AND outcome = 'error'"
        before = _scalar(other, count_sql)
        dao._hasher.verify = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("hasher broke"))
        with pytest.raises(RuntimeError, match="hasher broke"):
            dao.login(org["staff_email"], org["org_id"], PASSWORD)
        assert _scalar(other, count_sql) == before + 1

    def test_the_patient_login_counter_also_survives_its_refusal(self, dao, other, world):
        org = world["a"]
        for _ in range(2):
            with pytest.raises(AuthenticationError):
                dao.patient_login(org["first_email"], org["org_id"], "the wrong password")
        assert (
            _scalar(
                other,
                "SELECT failed_login_attempts FROM patient_logins WHERE org_id = %s AND email = %s",
                (org["org_id"], org["first_email"]),
            )
            == 2
        )


# ─────────────────────────────────────────────────── IDN-03 ──────────────────────────────────────────────────────────
class TestValidatePassword:
    @pytest.mark.parametrize("bad", ["", None, 12345, b"bytes"])
    def test_empty_and_non_string_passwords_are_refused(self, bad):
        with pytest.raises(InvalidPasswordError):
            validate_password(bad)

    def test_the_limit_is_counted_in_bytes_not_characters(self):
        validate_password("a" * MAX_PASSWORD_BYTES)
        with pytest.raises(InvalidPasswordError):
            validate_password("a" * (MAX_PASSWORD_BYTES + 1))
        # AUTH-14 (founder decision, Option A: long passphrase support) REPLACED the 72-byte ceiling pinned here by IDN-03: the ceiling is
        # now 1024 BYTES (MAX_PASSWORD_BYTES), still counted in bytes, and a password over 72 bytes is stored under the versioned
        # pre-hash scheme instead of being refused. 37 two-byte characters (74 bytes) used to be refused; they are now accepted, and the
        # same arithmetic applies at the new ceiling: 513 two-byte characters = 1026 bytes (513 CHARACTERS, over the byte limit).
        validate_password("é" * 37)
        validate_password("é" * 512)  # exactly 1024 bytes
        with pytest.raises(InvalidPasswordError):
            validate_password("é" * 513)
        assert MAX_PASSWORD_BYTES == 1024

    def test_the_message_never_contains_the_password(self):
        secret = "s3cret-" + "x" * (MAX_PASSWORD_BYTES + 1)
        with pytest.raises(InvalidPasswordError) as raised:
            validate_password(secret)
        assert "s3cret" not in str(raised.value)

    def test_no_minimum_length_or_composition_rule_is_imposed_here(self):
        # still true after AUTH-14: the POLICY (12 characters, blocklist, identity) is applied by DataAccess._enforce_password_policy
        # behind its own switch (test_closure_auth14_password_policy.py); this structural function is the part that is always on.
        for acceptable in ("a", "password", "12345678", "   "):
            validate_password(acceptable)

    def test_it_is_a_value_error_so_a_caller_catching_that_still_works(self):
        assert issubclass(InvalidPasswordError, ValueError)


class TestTheServiceRefusesWhatItCannotStore:
    def test_create_user_refuses_an_empty_and_an_overlong_password(self, dao, other, world):
        org = world["a"]
        for bad in ("", "x" * (MAX_PASSWORD_BYTES + 1)):
            with pytest.raises(InvalidPasswordError):
                dao.create_user(org["org_id"], "bad@a.example", bad)
        assert (
            _scalar(other, "SELECT count(*) FROM users WHERE org_id = %s AND email = 'bad@a.example'", (org["org_id"],))
            == 0
        )

    def test_enrolment_refuses_them_after_the_role_gate_not_before(self, dao, other, world):
        org = world["a"]
        dao.create_user(org["org_id"], "norole2@a.example", PASSWORD)
        norole = dao.login("norole2@a.example", org["org_id"], PASSWORD)
        # An unauthorised caller learns nothing about password validity: the gate answers first.
        with pytest.raises(AuthorizationError):
            dao.enrol_patient_login(norole, org["second_patient"], "x@a.example", "")

    def test_the_admin_route_answers_400_not_500(self, client, dao, world):
        org = world["a"]
        # A patient WITHOUT a portal login: the fixture's own patients are already enrolled, and an enrolled patient is
        # answered 409 before the password is ever looked at, which would make this test blind to the change.
        patient = dao.create_patient(org["staff"], "No Login Yet", dt.date(1995, 3, 3), "F")
        cookie = _staff_login(client, org["org_id"], org["staff_email"])
        for bad in ("", "x" * (MAX_PASSWORD_BYTES + 1)):
            response = client.post(
                f"/admin/patients/{patient}/logins",
                json={"email": "route@a.example", "password": bad},
                cookies={STAFF_COOKIE: cookie},
            )
            assert response.status_code in (400, 422), response.text
            assert "x" * 10 not in response.text  # the password is never echoed
        good = client.post(
            f"/admin/patients/{patient}/logins",
            json={"email": "route@a.example", "password": "an acceptable password"},
            cookies={STAFF_COOKIE: cookie},
        )
        assert good.status_code == 201, good.text

    def test_a_valid_password_still_enrols_through_the_dao(self, dao, world):
        org = world["b"]
        patient = dao.create_patient(org["staff"], "Valid Pw", dt.date(1999, 1, 1), "F")
        login_id = dao.enrol_patient_login(org["staff"], patient, "valid@b.example", "a" * MAX_PASSWORD_BYTES)
        assert login_id is not None


# ─────────────────────────────────────────────────── IDN-06 ──────────────────────────────────────────────────────────
def _seed_audit_rows(conn, org_id, count, action="s2_probe", user_id=None):
    """`count` rows with THREE rows per timestamp, so the log_id tie-breaker of the cursor is what is exercised."""
    base = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    with conn.cursor() as cur:
        cur.execute(
            'INSERT INTO audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome) '
            "SELECT %s, %s, %s + (g / 3) * interval '1 second', NULL, %s, 'thing', g::text, 'success' "
            "FROM generate_series(1, %s) AS g",
            (org_id, user_id, base, action, count),
        )
    conn.commit()


def _page_all(dao, session, page_size, newest_first, **filters):
    seen, cursor = [], None
    while True:
        rows = dao.read_audit(session, ["s2_probe"], page_size, after=cursor, newest_first=newest_first, **filters)
        if not rows:
            return seen
        seen.extend(row[0] for row in rows)
        last = rows[-1]
        cursor = (last[6], last[0])
        if len(seen) > 10_000:
            raise AssertionError("paging did not terminate")


class TestEveryAuditRowIsReachable:
    def test_cursor_paging_returns_every_row_exactly_once_in_both_orders(self, dao, conn, world):
        org, other_org = world["a"], world["b"]
        _seed_audit_rows(conn, org["org_id"], 1250)
        _seed_audit_rows(conn, other_org["org_id"], 100)

        ascending = _page_all(dao, org["staff"], 400, newest_first=False)
        descending = _page_all(dao, org["staff"], 400, newest_first=True)

        assert len(ascending) == 1250 and len(set(ascending)) == 1250, "every row exactly once, oldest first"
        assert len(descending) == 1250 and len(set(descending)) == 1250, "every row exactly once, newest first"
        assert descending == ascending[::-1], "the two orders are exact mirrors"

    def test_the_first_page_is_unchanged_from_before(self, dao, conn, world):
        org = world["a"]
        _seed_audit_rows(conn, org["org_id"], 50)
        default = dao.read_audit(org["staff"], ["s2_probe"], 10)
        assert [r[0] for r in default] == sorted(r[0] for r in default), "default order is oldest first"
        assert len(default) == 10

    def test_the_other_organisations_rows_never_appear(self, dao, conn, world):
        org, other_org = world["a"], world["b"]
        _seed_audit_rows(conn, org["org_id"], 30)
        _seed_audit_rows(conn, other_org["org_id"], 30)
        for newest_first in (False, True):
            rows = dao.read_audit(org["staff"], ["s2_probe"], 1000, newest_first=newest_first)
            assert len(rows) == 30
            assert {str(r[1]) for r in rows} == {str(org["org_id"])}

    def test_a_cursor_taken_from_another_organisations_row_cannot_widen_the_read(self, dao, conn, world):
        org, other_org = world["a"], world["b"]
        _seed_audit_rows(conn, org["org_id"], 30)
        _seed_audit_rows(conn, other_org["org_id"], 30)
        foreign = dao.read_audit(other_org["staff"], ["s2_probe"], 1)[0]
        rows = dao.read_audit(org["staff"], ["s2_probe"], 1000, after=(foreign[6], foreign[0]))
        assert {str(r[1]) for r in rows} <= {str(org["org_id"])}

    def test_since_until_and_user_filters(self, dao, conn, world):
        org = world["a"]
        some_user = org["staff"].user_id
        _seed_audit_rows(conn, org["org_id"], 60)  # user NULL
        _seed_audit_rows(conn, org["org_id"], 9, user_id=some_user)
        base = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)

        by_user = dao.read_audit(org["staff"], ["s2_probe"], 1000, user_id=some_user)
        assert len(by_user) == 9 and {str(r[2]) for r in by_user} == {str(some_user)}

        window = dao.read_audit(
            org["staff"],
            ["s2_probe"],
            1000,
            since=base + dt.timedelta(seconds=2),
            until=base + dt.timedelta(seconds=4),
        )
        assert window and all(base + dt.timedelta(seconds=2) <= r[6] < base + dt.timedelta(seconds=4) for r in window)

    def test_the_role_gate_is_unchanged(self, dao, world):
        org = world["a"]
        dao.create_user(org["org_id"], "noaudit@a.example", PASSWORD)
        noaudit = dao.login("noaudit@a.example", org["org_id"], PASSWORD)
        with pytest.raises(AuthorizationError):
            dao.read_audit(noaudit, None, 10, newest_first=True)


class TestTheAuditRoute:
    def _get(self, client, cookie, **params):
        return client.get("/admin/audit", params=params, cookies={STAFF_COOKIE: cookie})

    def test_the_route_pages_through_every_row_using_the_last_row_as_the_cursor(self, client, conn, world):
        org = world["a"]
        _seed_audit_rows(conn, org["org_id"], 70)
        cookie = _staff_login(client, org["org_id"], org["staff_email"])

        collected, params = [], {"action": "s2_probe", "limit": 25, "order": "asc"}
        for _ in range(10):
            response = self._get(client, cookie, **params)
            assert response.status_code == 200, response.text
            page = response.json()
            if not page:
                break
            collected.extend(entry["log_id"] for entry in page)
            params = {**params, "after_log_id": page[-1]["log_id"], "after_timestamp": page[-1]["timestamp"]}
        assert len(collected) == 70 and len(set(collected)) == 70

        newest = self._get(client, cookie, action="s2_probe", limit=5, order="desc").json()
        assert [e["log_id"] for e in newest] == sorted((e["log_id"] for e in newest), reverse=True)
        assert newest[0]["log_id"] == max(collected)

    def test_half_a_cursor_is_a_400(self, client, world):
        org = world["a"]
        cookie = _staff_login(client, org["org_id"], org["staff_email"])
        assert self._get(client, cookie, after_log_id=5).status_code == 400
        assert self._get(client, cookie, after_timestamp="2026-01-01T00:00:00+00:00").status_code == 400

    def test_a_bad_order_is_refused_and_the_default_is_unchanged(self, client, conn, world):
        org = world["a"]
        _seed_audit_rows(conn, org["org_id"], 5)
        cookie = _staff_login(client, org["org_id"], org["staff_email"])
        assert self._get(client, cookie, order="sideways").status_code == 422
        default = self._get(client, cookie, action="s2_probe").json()
        assert [e["log_id"] for e in default] == sorted(e["log_id"] for e in default)

    def test_the_route_still_has_no_organisation_parameter(self, client, conn, world):
        org, other_org = world["a"], world["b"]
        _seed_audit_rows(conn, other_org["org_id"], 10)
        cookie = _staff_login(client, org["org_id"], org["staff_email"])
        response = self._get(client, cookie, action="s2_probe", org_id=str(other_org["org_id"]))
        assert response.status_code == 200 and response.json() == []
