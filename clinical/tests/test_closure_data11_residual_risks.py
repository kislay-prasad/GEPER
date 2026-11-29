# ruff: noqa: F811
"""
DATA-11 final closure: the four residual risks of the application cutover, each resolved or precisely documented, with negative controls.

  1. `clinical_auth` session-minting authorisation   -- a session can only be minted straight after the authenticator verified THAT user, once,
                                                         never for a system account, a disabled or locked user, never in bulk
  2. `clinical_worker` tenant binding                 -- a worker binds an organisation only through a job, and a job belongs to ONE organisation
  3. parameter logging                                -- the raw session token is never sent to the database, never logged, never in a trace
  4. `purge_tenant_binding()` lifecycle               -- in-band clean-up, an owner, a command, a monitor

Scratch PostgreSQL only. See docs/review/DATA11_APPLICATION_CUTOVER.md sections 7 and 8 for what remains by design.
"""

import ast
import hashlib
import logging
import os
import pathlib
import re
import traceback
import uuid

import pytest

from clinical.data_access import AuthenticationError, NotFoundError, Session, SessionExpired
from clinical.session_tokens import encode_token, new_token, parse_token, token_hash
from clinical.tests.test_privilege_boundary import DSN, conn, dao, seeded, tenant  # noqa: F401  (fixtures)
from clinical.tests.test_stab_data11_application_cutover import (  # noqa: F401  (fixtures and helpers)
    EMAIL_A,
    EMAIL_B,
    IP,
    PASSWORD,
    _login_as,
    _psycopg,
    _row,
    make_dao,
    sessions_a,
)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

ROOT = pathlib.Path(__file__).resolve().parents[2]
MINT = "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'closure-test')"
MINT_PATIENT = "SELECT public.mint_patient_session(%s, %s, %s, interval '1 hour', 30, NULL, 'closure-test')"


def _mark(conn, user, when="now()"):
    conn.execute(f"UPDATE users SET auth_verified_at = {when} WHERE user_id = %s", (user,))  # noqa: S608 -- fixed expressions
    conn.commit()


# ═══════════════════════════════════════════════════════════════════════════
# 1. THE AUTHENTICATOR MAY MINT ONLY AFTER IT VERIFIED THE INTENDED USER
# ═══════════════════════════════════════════════════════════════════════════


class TestMintingNeedsAFreshSingleUseVerificationOfThatUser:
    def test_without_a_verification_mark_nothing_is_minted(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        before = _row(conn, "SELECT count(*) FROM sessions")[0]
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification, match="no fresh authentication"):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))
        auth.rollback()
        assert _row(conn, "SELECT count(*) FROM sessions")[0] == before

    def test_a_mark_for_one_user_cannot_mint_for_another(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        _mark(conn, world["user_a"])
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT, (world["user_b"], world["b"], token_hash(new_token())))
        auth.rollback()
        # A's mark is untouched by the refused attempt, and mints for A
        assert _row(conn, "SELECT auth_verified_at IS NOT NULL FROM users WHERE user_id = %s", (world["user_a"],))[0]
        auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))
        auth.commit()

    def test_the_mark_is_single_use(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        _mark(conn, world["user_a"])
        auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))
        auth.commit()
        assert _row(conn, "SELECT auth_verified_at IS NULL FROM users WHERE user_id = %s", (world["user_a"],))[0]
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))

    @pytest.mark.parametrize(
        "when", ["now() - interval '61 seconds'", "now() - interval '1 day'", "now() + interval '1 minute'"]
    )
    def test_a_stale_or_future_mark_is_refused(self, conn, world, make_dao, when):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        _mark(conn, world["user_a"], when)
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))

    def test_a_user_of_another_organisation_name_does_not_help(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        _mark(conn, world["user_a"])
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT, (world["user_a"], world["b"], token_hash(new_token())))  # A's user, B's organisation

    def test_a_system_account_never_gets_a_session_even_with_a_mark(self, conn, world, make_dao):
        psycopg = _psycopg()
        worker, worker_conn = make_dao("worker")
        system = worker._create_system_session(world["a"])
        worker_conn.commit()
        _mark(conn, system.user_id)
        _, auth = make_dao("auth")
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification, match="system account"):
            auth.execute(MINT, (system.user_id, world["a"], token_hash(new_token())))

    @pytest.mark.parametrize("state", ["disabled = true", "locked_until = now() + interval '1 hour'"])
    def test_a_disabled_or_locked_user_is_refused_even_with_a_mark(self, conn, world, make_dao, state):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        conn.execute(f"UPDATE users SET {state}, auth_verified_at = now() WHERE user_id = %s", (world["user_a"],))  # noqa: S608
        conn.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))

    def test_the_number_of_live_sessions_per_user_is_capped(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        conn.execute(
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, token_hash) "
            "SELECT %s, %s, now() - interval '10 minutes', now() + interval '1 hour', now(), 30, sha256(gen_random_uuid()::text::bytea) FROM generate_series(1, 50)",
            (world["user_a"], world["a"]),
        )
        _mark(conn, world["user_a"])
        with pytest.raises(psycopg.errors.ProgramLimitExceeded, match="too many live sessions"):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))

    def test_bulk_minting_is_rate_limited(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        conn.execute(
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, terminated_at, terminated_by, idle_timeout_minutes, token_hash) "
            "SELECT %s, %s, now(), now() + interval '1 hour', now(), now(), %s, 30, sha256(gen_random_uuid()::text::bytea) FROM generate_series(1, 600)",
            (world["user_a"], world["a"], world["user_a"]),
        )
        _mark(conn, world["user_a"])
        with pytest.raises(psycopg.errors.ProgramLimitExceeded, match="rate limit"):
            auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token())))

    def test_every_mint_leaves_a_database_written_audit_row(self, conn, world, make_dao):
        _, auth = make_dao("auth")
        _mark(conn, world["user_a"])
        session_id = auth.execute(MINT, (world["user_a"], world["a"], token_hash(new_token()))).fetchone()[0]
        auth.commit()
        row = _row(
            conn,
            "SELECT action, outcome, org_id, user_id, details->>'source' FROM audit_log WHERE resource_type = 'session' AND resource_id = %s AND action = 'session_minted'",
            (str(session_id),),
        )
        assert row == ("session_minted", "success", world["a"], world["user_a"], "mint_session")

    def test_the_login_path_writes_the_mark_only_after_the_credentials_check_and_the_mint_consumes_it(
        self, conn, world, make_dao
    ):
        auth, _ = make_dao("auth")
        before = _row(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (world["user_a"],))[0]
        for _ in range(2):
            with pytest.raises(AuthenticationError):
                auth.login(EMAIL_A, world["a"], "wrong-password", ip_address=IP)
        assert _row(conn, "SELECT auth_verified_at IS NULL FROM users WHERE user_id = %s", (world["user_a"],))[0], (
            "a failed login left a mark"
        )
        assert _row(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (world["user_a"],))[0] == before
        session = auth.login(EMAIL_A, world["a"], PASSWORD, ip_address=IP)
        assert (
            session.token
            and _row(conn, "SELECT auth_verified_at IS NULL FROM users WHERE user_id = %s", (world["user_a"],))[0]
        )

    def test_a_compromised_authenticator_can_still_mark_and_mint_for_an_active_user_this_is_the_documented_residual(
        self, conn, world, make_dao
    ):
        """NOT A CONTROL, A MEASUREMENT: the database cannot verify a password it does not hold. What it does bound: only active non-system
        users, one mint per mark, 60 seconds, per-user and per-minute caps, and an audit row written by the database. See the cutover document."""
        _, auth = make_dao("auth")
        auth.execute(
            "UPDATE users SET auth_verified_at = now() WHERE user_id = %s AND org_id = %s",
            (world["user_b"], world["b"]),
        )
        auth.execute(MINT, (world["user_b"], world["b"], token_hash(new_token())))
        auth.commit()
        assert _row(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (world["user_b"],))[0] == 1

    def test_the_other_roles_can_neither_write_the_mark_nor_mint(self, conn, world, make_dao):
        psycopg = _psycopg()
        for kind in ("web", "worker"):
            _, c = make_dao(kind)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (world["user_a"],))
            c.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT auth_verified_at FROM users")
            c.rollback()


class TestPatientMintingHasTheSameDiscipline:
    @pytest.fixture()
    def login(self, conn, world):
        patient = _row(conn, "SELECT patient_id FROM patients WHERE org_id = %s LIMIT 1", (world["a"],))[0]
        login_id = _row(
            conn,
            "INSERT INTO patient_logins (patient_login_id, patient_id, org_id, email, password_hash, password_changed_at, enrolled_by, created_at, updated_at) "
            "VALUES (gen_random_uuid(), %s, %s, 'mint@org.test', 'x', now(), %s, now(), now()) RETURNING patient_login_id",
            (patient, world["a"], world["user_a"]),
        )[0]
        conn.commit()
        return login_id

    def test_no_mark_no_session(self, conn, world, make_dao, login):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification, match="no fresh authentication"):
            auth.execute(MINT_PATIENT, (login, world["a"], token_hash(new_token())))

    def test_a_mark_mints_once_and_is_audited(self, conn, world, make_dao, login):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        conn.execute("UPDATE patient_logins SET auth_verified_at = now() WHERE patient_login_id = %s", (login,))
        conn.commit()
        session_id = auth.execute(MINT_PATIENT, (login, world["a"], token_hash(new_token()))).fetchone()[0]
        auth.commit()
        assert (
            _row(
                conn,
                "SELECT count(*) FROM audit_log WHERE action = 'patient_session_minted' AND resource_id = %s",
                (str(session_id),),
            )[0]
            == 1
        )
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT_PATIENT, (login, world["a"], token_hash(new_token())))

    def test_a_disabled_login_is_refused_even_with_a_mark(self, conn, world, make_dao, login):
        psycopg = _psycopg()
        _, auth = make_dao("auth")
        conn.execute(
            "UPDATE patient_logins SET disabled = true, auth_verified_at = now() WHERE patient_login_id = %s", (login,)
        )
        conn.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(MINT_PATIENT, (login, world["a"], token_hash(new_token())))


# ═══════════════════════════════════════════════════════════════════════════
# 2. A WORKER ACTS FOR THE ORGANISATION OF ITS JOB, AND A JOB HAS ONE ORGANISATION
# ═══════════════════════════════════════════════════════════════════════════

BIND_JOB = "SELECT public.worker_job_bind(%s, %s)"


_JOB_KEYS: dict = {}


def _job(name):
    """A job key unique to this process (the same name gives the same key within it): `clinical_private` is not dropped with the public
    schema, so a fixed key would outlive the test and collide with the next run's different organisations."""
    return _JOB_KEYS.setdefault(name, f"{name}:{uuid.uuid4().hex[:12]}")



class TestWorkerJobs:
    def test_the_worker_can_no_longer_bind_an_organisation_of_its_own_choosing(self, world, make_dao):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        for org in (world["a"], world["b"]):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                worker.execute("SELECT public.bind_system_tenant(%s)", (org,))
            worker.rollback()

    def test_a_job_binds_its_organisation_and_only_that_one(self, world, make_dao):
        _, worker = make_dao("worker")
        worker.execute(BIND_JOB, (_job("submission:test-1"), world["a"]))
        assert worker.execute("SELECT public.bound_tenant()").fetchone()[0] == world["a"]
        assert worker.execute("SELECT count(*) FROM users WHERE org_id = %s", (world["b"],)).fetchone()[0] == 0
        worker.rollback()

    def test_a_job_can_never_be_moved_to_another_organisation(self, world, make_dao):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        worker.execute(BIND_JOB, (_job("submission:test-2"), world["a"]))
        worker.commit()
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="belongs to another organisation"):
            worker.execute(BIND_JOB, (_job("submission:test-2"), world["b"]))
        worker.rollback()
        worker.execute(
            BIND_JOB, (_job("submission:test-2"), world["a"])
        )  # the right organisation still binds, on a new transaction
        worker.rollback()

    def test_two_different_jobs_cannot_share_one_transaction_across_organisations(self, world, make_dao):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        worker.execute(BIND_JOB, (_job("submission:test-3a"), world["a"]))
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="already bound to another organisation"):
            worker.execute(BIND_JOB, (_job("submission:test-3b"), world["b"]))
        worker.rollback()

    def test_an_ended_job_cannot_bind_again(self, world, make_dao):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        worker.execute(BIND_JOB, (_job("submission:test-4"), world["a"]))
        worker.commit()
        assert worker.execute("SELECT public.worker_job_end(%s)", (_job("submission:test-4"),)).fetchone()[0] is True
        worker.commit()
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="has ended"):
            worker.execute(BIND_JOB, (_job("submission:test-4"), world["a"]))

    def test_a_disabled_or_unknown_organisation_cannot_be_bound(self, conn, world, make_dao):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            worker.execute(BIND_JOB, (_job("submission:test-5"), uuid.uuid4()))
        worker.rollback()
        conn.execute("UPDATE organisations SET disabled = true WHERE org_id = %s", (world["b"],))
        conn.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            worker.execute(BIND_JOB, (_job("submission:test-6"), world["b"]))

    @pytest.mark.parametrize("job", ["", "x" * 201])
    def test_a_missing_or_oversized_job_key_is_refused(self, world, make_dao, job):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        with pytest.raises(psycopg.errors.Error):
            worker.execute(BIND_JOB, (job, world["a"]))

    def test_a_job_is_audited_once_when_it_starts(self, conn, world, make_dao):
        _, worker = make_dao("worker")
        for _ in range(3):
            worker.execute(BIND_JOB, (_job("submission:test-7"), world["a"]))
            worker.commit()
        assert (
            _row(
                conn,
                "SELECT count(*) FROM audit_log WHERE action = 'worker_job_started' AND resource_id = %s AND org_id = %s",
                (_job("submission:test-7"), world["a"]),
            )[0]
            == 1
        )

    def test_the_job_registry_is_closed_to_every_application_role(self, world, make_dao):
        psycopg = _psycopg()
        for kind in ("web", "worker", "auth"):
            _, c = make_dao(kind)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT * FROM clinical_private.worker_jobs")
            c.rollback()
        for statement in ("SELECT public.worker_job_bind('x', %s)", "SELECT public.worker_job_end('x')"):
            for kind in ("web", "auth"):
                _, c = make_dao(kind)
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute(statement, (world["a"],) if "%s" in statement else ())
                c.rollback()

    def test_the_data_access_layer_binds_through_the_job_and_cannot_cross_tenants(self, world, make_dao):
        worker, worker_conn = make_dao("worker")
        job = f"submission:{uuid.uuid4()}"
        system_a = worker._create_system_session(world["a"], job_key=job)
        worker_conn.commit()
        assert system_a.job == job and system_a.system is True
        assert worker.get_user(system_a, world["user_a"]).org_id == world["a"]
        with pytest.raises(NotFoundError):
            worker.get_user(system_a, world["user_b"])  # B's user through A's job: not found
        # the same job key for B: refused by the database, at the point the session is created
        with pytest.raises(Exception) as caught:  # noqa: B017 -- a database refusal
            worker._create_system_session(world["b"], job_key=job)
        assert "belongs to another organisation" in str(caught.value)
        worker_conn.rollback()
        # a hand-made session object claiming B under A's job is refused at bind time
        forged = Session(session_id=uuid.uuid4(), user_id=world["user_b"], org_id=world["b"], system=True, job=job)
        with pytest.raises(SessionExpired):
            worker.get_user(forged, world["user_b"])

    def test_the_periodic_loops_get_one_job_per_organisation_per_day(self, conn, world, make_dao):
        worker, worker_conn = make_dao("worker")
        a = worker._create_system_session(world["a"])
        worker_conn.commit()  # one organisation per transaction
        b = worker._create_system_session(world["b"])
        worker_conn.commit()
        assert a.job != b.job and a.job.startswith(f"org:{world['a']}:") and b.job.startswith(f"org:{world['b']}:")

    def test_every_submission_worker_call_site_names_the_job_after_its_submission(self):
        tree = ast.parse((ROOT / "geper/api/submission_worker.py").read_text(encoding="utf-8"))
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "_create_system_session"
        ]
        assert len(calls) >= 4
        for call in calls:
            keyword = {k.arg: ast.unparse(k.value) for k in call.keywords}
            assert "job_key" in keyword and "submission:" in keyword["job_key"], ast.unparse(call)

    def test_a_worker_job_also_cannot_reach_another_organisation_through_the_request_role_functions(
        self, world, make_dao
    ):
        psycopg = _psycopg()
        _, worker = make_dao("worker")
        worker.execute(BIND_JOB, (_job("submission:test-9"), world["a"]))
        for statement in ("SELECT public.bind_retention_tenant(%s)", "SELECT public.bind_system_tenant(%s)"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                worker.execute(statement, (world["b"],))
            worker.rollback()
            worker.execute(BIND_JOB, (_job("submission:test-9"), world["a"]))


# ═══════════════════════════════════════════════════════════════════════════
# 3. SESSION TOKENS CANNOT APPEAR IN SQL LOGS, APPLICATION LOGS OR ERROR TRACES
# ═══════════════════════════════════════════════════════════════════════════


def _forms(raw: bytes):
    """Every way the raw token could be written down: base64url text, hex, bytea escape, and the bare bytes."""
    return {encode_token(raw), raw.hex(), "\\x" + raw.hex(), "\\x" + raw.hex().upper(), raw.hex().upper()}


def leaks(text: str, raws) -> list:
    return [form for raw in raws for form in _forms(raw) if form in text]


class _RecordingCursor:
    def __init__(self, cursor, log):
        self._cursor, self._log = cursor, log

    def execute(self, sql, params=None, *a, **k):
        self._log.append((sql, params))
        return self._cursor.execute(sql, params, *a, **k)

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._cursor.close()


class _RecordingConnection:
    """Wraps a psycopg connection and records every statement and parameter the data-access layer sends."""

    def __init__(self, connection):
        self._connection = connection
        self.sent = []

    def cursor(self, *a, **k):
        return _RecordingCursor(self._connection.cursor(*a, **k), self.sent)

    def __getattr__(self, name):
        return getattr(self._connection, name)


def _flatten(value):
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _flatten(item)
    elif value is not None:
        yield value


class TestTheRawTokenNeverLeavesTheApplicationProcess:
    def _web(self, make_dao):
        web, connection = make_dao("web")
        recorder = _RecordingConnection(connection)
        web._DataAccess__connection = recorder
        return web, recorder

    def test_no_statement_the_request_path_sends_carries_the_raw_token_in_any_form(
        self, conn, world, sessions_a, make_dao
    ):
        web, recorder = self._web(make_dao)
        raw = parse_token(sessions_a["a"].token)
        session = web.session_valid(sessions_a["a"].token)
        web.get_user(session, world["user_a"])
        web.terminate_my_session(session)
        with pytest.raises(SessionExpired):
            web.session_valid(sessions_a["a"].token)
        assert recorder.sent, "guard: the recorder saw nothing"
        sent_text = repr(recorder.sent)
        assert leaks(sent_text, [raw]) == []
        assert not any(p == raw or p == sessions_a["a"].token for _, params in recorder.sent for p in _flatten(params))
        # and what IS sent for the lookup is the hash, so the recorder can see the parameters at all (non-vacuity)
        assert any(p == token_hash(raw) for _, params in recorder.sent for p in _flatten(params))

    def test_the_authenticator_sends_only_the_hash_when_it_mints(self, conn, world, make_dao):
        auth, connection = make_dao("auth")
        recorder = _RecordingConnection(connection)
        auth._DataAccess__connection = recorder
        session = auth.login(EMAIL_A, world["a"], PASSWORD, ip_address=IP)
        raw = parse_token(session.token)
        assert leaks(repr(recorder.sent), [raw]) == []
        assert any(p == token_hash(raw) for _, params in recorder.sent for p in _flatten(params))

    def test_the_patient_path_sends_only_hashes(self, conn, world, sessions_a, make_dao):
        auth, connection = make_dao("auth")
        web, web_connection = make_dao("web")
        recorder = _RecordingConnection(web_connection)
        web._DataAccess__connection = recorder
        admin = web.session_valid(sessions_a["a"].token)
        patient_id = _row(conn, "SELECT patient_id FROM patients WHERE org_id = %s LIMIT 1", (world["a"],))[0]
        web.enrol_patient_login(admin, patient_id, "log@org.test", "a-portal-password-1")
        session = auth.patient_login("log@org.test", world["a"], "a-portal-password-1")
        web.patient_session_valid(session.token)
        assert leaks(repr(recorder.sent), [parse_token(session.token)]) == []

    def test_the_leak_checker_does_catch_a_leak(self):
        raw = new_token()
        assert (
            leaks(f"cookie={encode_token(raw)}", [raw])
            and leaks(f"param = '\\x{raw.hex()}'", [raw])
            and leaks(raw.hex(), [raw])
        )
        assert leaks("nothing here", [raw]) == []


class TestTheTokenIsNotInApplicationLogsOrTraces:
    def test_no_log_record_and_no_exception_text_across_success_and_failure_paths(
        self, conn, world, sessions_a, make_dao, caplog
    ):
        caplog.set_level(logging.DEBUG)
        web, _ = make_dao("web")
        raw = parse_token(sessions_a["a"].token)
        texts = []
        session = web.session_valid(sessions_a["a"].token)
        # failures that carry the token: revoked, expired, wrong kind, and a hand-made session
        for attempt in (
            lambda: web.patient_session_valid(sessions_a["a"].token),
            lambda: web.get_user(
                Session(
                    session_id=uuid.uuid4(), user_id=world["user_a"], org_id=world["b"], token=sessions_a["a"].token
                ),
                world["user_b"],
            ),
        ):
            try:
                attempt()
            except Exception as exc:  # noqa: BLE001
                texts.append("".join(traceback.format_exception(exc)))
                texts.append(repr(exc) + str(exc))
        web.terminate_my_session(session)
        try:
            web.session_valid(sessions_a["a"].token)
        except Exception as exc:  # noqa: BLE001
            texts.append("".join(traceback.format_exception(exc, chain=True)))
        assert texts, "guard: no failure was produced"
        assert leaks(caplog.text, [raw]) == []
        for text in texts:
            assert leaks(text, [raw]) == [], text[-300:]

    def test_the_http_responses_and_logs_never_echo_the_cookie(self, conn, world, monkeypatch, caplog):
        from fastapi.testclient import TestClient
        from psycopg.conninfo import make_conninfo

        from clinical.app import app
        from clinical.auth_endpoints import _LOGIN_THROTTLE
        from clinical.tests.test_privilege_boundary import _LOCAL_TEST_PASSWORD

        monkeypatch.delenv("CLINICAL_TENANT_MODE", raising=False)
        monkeypatch.delenv("CLINICAL_DSN", raising=False)
        monkeypatch.setenv("CLINICAL_WEB_DSN", make_conninfo(DSN, user="clinical_web", password=_LOCAL_TEST_PASSWORD))
        monkeypatch.setenv("CLINICAL_AUTH_DSN", make_conninfo(DSN, user="clinical_auth", password=_LOCAL_TEST_PASSWORD))
        _LOGIN_THROTTLE.reset()
        caplog.set_level(logging.DEBUG)
        client = TestClient(app, base_url="https://testserver", client=(IP, 45678))
        login = client.post("/auth/login", json={"email": EMAIL_A, "org_id": str(world["a"]), "password": PASSWORD})
        assert login.status_code == 204
        cookie = client.cookies.get("clinical_session")
        raw = parse_token(cookie)
        everything = [client.get("/auth/me"), client.get("/auth/me/signing-identity"), client.post("/auth/logout")]
        client.cookies.clear()
        everything += [
            client.get("/auth/me", cookies={"clinical_session": cookie}),  # now revoked
            client.get("/auth/me", headers={"Authorization": f"Bearer {cookie}"}),
        ]
        for response in everything:
            assert leaks(response.text, [raw]) == [] and leaks(repr(dict(response.headers)), [raw]) == []
        assert leaks(caplog.text, [raw]) == []
        _LOGIN_THROTTLE.reset()

    def test_no_source_line_logs_prints_or_formats_a_token_attribute(self):
        offenders = []
        for directory in ("clinical", "geper/api", "geper/review"):
            for path in sorted((ROOT / directory).rglob("*.py")):
                if "/tests/" in str(path):
                    continue
                for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    code = line.split("#", 1)[0]
                    if re.search(
                        r"(logger|logging|log)\.(debug|info|warning|error|exception|critical)\(|\bprint\(", code
                    ) and re.search(r"\.token\b|session_token|raw_token", code):
                        offenders.append(f"{path.relative_to(ROOT)}:{number}")
        assert offenders == [], offenders

    def test_the_session_object_never_prints_its_token(self):
        session = Session(session_id=uuid.uuid4(), user_id=uuid.uuid4(), org_id=uuid.uuid4(), token="T" * 43)
        assert "T" * 43 not in repr(session) and "T" * 43 not in str(session)


PG_LOG = os.environ.get("CLINICAL_TEST_PG_LOG")


class TestTheServerLogHoldsNoUsableToken:
    """The server is told to log EVERY statement with its parameters in full, including the parameters of failed statements, and the log is read back."""

    def test_with_full_statement_and_parameter_logging_the_log_still_holds_no_token(self, conn, world, make_dao, request):
        if not PG_LOG:
            # CI-safe (B11 / lead request): no server log was supplied, so run this very test on a throw-away server of its own
            from clinical.tests.pg_server_log import run_on_throwaway_instance

            run_on_throwaway_instance(request.node.nodeid)
            return
        psycopg = _psycopg()
        for role in ("clinical_web", "clinical_auth"):
            conn.execute(
                f"ALTER ROLE {role} SET log_statement = 'all'; ALTER ROLE {role} SET log_parameter_max_length = -1; "  # noqa: S608
                f"ALTER ROLE {role} SET log_parameter_max_length_on_error = -1; ALTER ROLE {role} SET log_min_error_statement = 'error'"
            )
        conn.commit()
        log = pathlib.Path(PG_LOG)
        start = log.stat().st_size
        try:
            auth, _ = make_dao("auth")
            web, web_conn = make_dao("web")
            session = auth.login(EMAIL_A, world["a"], PASSWORD, ip_address=IP)
            live = web.session_valid(session.token)
            web.get_user(live, world["user_a"])
            with pytest.raises(SessionExpired):
                web.session_valid(
                    encode_token(new_token())
                )  # an unknown token: the statement fails inside the database (28000)
            with pytest.raises(psycopg.errors.Error):
                web_conn.rollback()
                web_conn.execute(
                    "SELECT * FROM public.bind_tenant_by_hash(%s)", (b"short",)
                )  # a statement that errors with its parameter logged
            web_conn.rollback()
            web.terminate_my_session(live)
        finally:
            for role in ("clinical_web", "clinical_auth"):
                conn.execute(
                    f"ALTER ROLE {role} RESET log_statement; ALTER ROLE {role} RESET log_parameter_max_length; "  # noqa: S608
                    f"ALTER ROLE {role} RESET log_parameter_max_length_on_error; ALTER ROLE {role} RESET log_min_error_statement"
                )
            conn.commit()
        with log.open("rb") as handle:
            handle.seek(start)
            text = handle.read().decode("utf-8", "replace")
        raw = parse_token(session.token)
        assert "bind_tenant_by_hash" in text and "mint_session" in text, (
            "guard: the server log did not capture the statements"
        )
        assert hashlib.sha256(raw).hexdigest() in text.replace("\\x", ""), (
            "guard: the HASH should be what the log shows"
        )
        assert leaks(text, [raw]) == []


# ═══════════════════════════════════════════════════════════════════════════
# 4. purge_tenant_binding(): LIFECYCLE
# ═══════════════════════════════════════════════════════════════════════════


class TestBindingLifecycle:
    def test_a_backend_cleans_its_own_finished_bindings_in_band(self, conn, world, sessions_a, make_dao):
        web, web_conn = make_dao("web")
        pid = web_conn.execute("SELECT pg_backend_pid()").fetchone()[0]
        web_conn.rollback()
        for _ in range(60):
            web.get_user(web.session_valid(sessions_a["a"].token), world["user_a"])
        assert _row(conn, "SELECT count(*) FROM clinical_private.tenant_binding WHERE backend_pid = %s", (pid,))[0] <= 2

    def test_the_table_stays_near_one_row_per_live_backend_however_much_work_is_done(
        self, conn, world, sessions_a, make_dao
    ):
        connections = [make_dao("web") for _ in range(3)]
        for _ in range(25):
            for web, _c in connections:
                web.session_valid(sessions_a["a"].token)
        # rows of LIVE backends only: the rows of backends that died earlier are exactly what purge_tenant_binding() exists for
        rows = _row(
            conn,
            "SELECT count(*) FROM clinical_private.tenant_binding b WHERE b.backend_pid IN (SELECT pid FROM pg_stat_activity)",
        )[0]
        live = _row(conn, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")[0]
        conn.rollback()
        assert 0 < rows <= live + 3, (rows, live)

    def test_a_dead_backends_row_is_removed_by_the_purge_and_a_live_ones_is_not(
        self, conn, world, sessions_a, make_dao
    ):
        _, doomed = make_dao("web")
        doomed_pid = doomed.execute("SELECT pg_backend_pid()").fetchone()[0]
        doomed.execute("SELECT * FROM public.bind_tenant(%s)", (parse_token(sessions_a["a"].token),))
        doomed.commit()
        doomed.execute(
            "SELECT * FROM public.bind_tenant(%s)", (parse_token(sessions_a["a"].token),)
        )  # open transaction: a live binding
        _, survivor = make_dao("web")
        survivor_pid = survivor.execute("SELECT pg_backend_pid()").fetchone()[0]
        survivor.execute("SELECT * FROM public.bind_tenant(%s)", (parse_token(sessions_a["b"].token),))
        survivor.commit()  # a committed row of a live backend: the purge must leave it alone
        conn.execute("SELECT pg_terminate_backend(%s)", (doomed_pid,))
        conn.commit()
        import time

        # pg_stat_activity is a per-transaction snapshot: ask from a fresh autocommit connection each time
        with _psycopg().connect(DSN, autocommit=True) as watcher:
            deadline = time.monotonic() + 10
            while (
                time.monotonic() < deadline
                and watcher.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s", (doomed_pid,)).fetchone()[0]
            ):
                time.sleep(0.05)
            assert (
                watcher.execute(
                    "SELECT count(*) FROM clinical_private.tenant_binding WHERE backend_pid = %s", (doomed_pid,)
                ).fetchone()[0]
                >= 1
            )
            removed = watcher.execute("SELECT public.purge_tenant_binding()").fetchone()[0]
        conn.rollback()
        assert removed >= 1
        assert (
            _row(conn, "SELECT count(*) FROM clinical_private.tenant_binding WHERE backend_pid = %s", (doomed_pid,))[0]
            == 0
        )
        assert (
            _row(conn, "SELECT count(*) FROM clinical_private.tenant_binding WHERE backend_pid = %s", (survivor_pid,))[
                0
            ]
            == 1
        )
        survivor.rollback()

    def test_a_stale_row_binds_nothing(self, conn, world, make_dao):
        _, web = make_dao("web")
        pid = web.execute("SELECT pg_backend_pid()").fetchone()[0]
        web.rollback()
        conn.execute(
            "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind) VALUES (%s, '1', %s, 'system')",
            (pid, world["a"]),
        )
        conn.commit()
        assert web.execute("SELECT public.bound_tenant()").fetchone()[0] is None
        assert web.execute("SELECT count(*) FROM users").fetchone()[0] == 0
        web.rollback()

    def test_no_application_role_can_purge(self, world, make_dao):
        psycopg = _psycopg()
        for kind in ("web", "worker", "auth"):
            _, c = make_dao(kind)
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT public.purge_tenant_binding()")
            c.rollback()
        for role in ("clinical_app", "clinical_retention"):
            c = _login_as(role, autocommit=True)
            try:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute("SELECT public.purge_tenant_binding()")
            finally:
                c.close()

    def test_the_maintenance_command_reports_and_purges(self, conn, world, make_dao, monkeypatch, capsys):
        from clinical import maintenance

        monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", DSN)
        conn.execute(
            "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind, bound_at) VALUES (2147483646, '9', %s, 'system', now() - interval '3 days')",
            (world["a"],),
        )
        conn.commit()
        assert maintenance.main(["status"]) == 1  # the oldest row is over 48 hours
        assert "binding rows" in capsys.readouterr().out
        assert maintenance.main(["purge-bindings"]) == 0
        assert "purged" in capsys.readouterr().out
        assert maintenance.main(["status"]) == 0
        assert maintenance.main(["status", "--max-rows", "-1"]) == 1  # the row-count limit is honoured
        capsys.readouterr()
        monkeypatch.delenv("CLINICAL_BOOTSTRAP_DSN")
        assert maintenance.main(["status"]) == 2

    def test_the_lifecycle_is_documented_and_owned(self):
        text = (ROOT / "docs/review/DATA11_APPLICATION_CUTOVER.md").read_text(encoding="utf-8")
        assert (
            "purge_tenant_binding" in text
            and "python -m clinical.maintenance purge-bindings" in text
            and "owner" in text.lower()
        )
        assert "clinical.maintenance" in (ROOT / "docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md").read_text(
            encoding="utf-8"
        )
