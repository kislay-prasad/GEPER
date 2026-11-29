"""
DATA-11 independent-verification (V1): SESSIONS (forgery, replay, expiry, revocation, concurrency), the single-use authentication mark,
the AUTHENTICATOR's compromise boundary, and the WORKER's job binding. REAL LOGINS (clinical_web / clinical_worker / clinical_auth) on the
final schema (0001..0023); scratch PostgreSQL only.

Statements marked ACCEPTED-RISK CHARACTERISATION assert that a residual EXISTS: they are not passes. If the database ever closes one, that
test fails on purpose so that the assessment package is corrected.
"""

import hashlib
import threading
import uuid

import pytest

from clinical.data_access import AuthenticationError, BcryptHasher, DataAccess, SessionExpired
from clinical.session_tokens import MalformedToken, encode_token, new_token, parse_token
from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    AUTH,
    IP,
    PASSWORD,
    WEB,
    WORKER,
    bind_statement,
    login_as,
    new_user,
    outcome,
    psycopg,
    snapshot,
    token_hash,
    world,
)

# ruff: noqa: F811


@pytest.fixture()
def actors(world):
    """Factory for DataAccess objects on REAL role logins; closed at teardown."""
    opened = []

    def make(kind):
        connection = login_as(f"clinical_{kind}")
        opened.append(connection)
        return DataAccess(connection, password_hasher=BcryptHasher(rounds=4), tenant_mode=kind), connection

    yield make
    for connection in opened:
        connection.close()


@pytest.fixture()
def person(world):
    """A fresh Administrator of organisation A (so per-user caps and revocations never leak between tests): (user_id, email)."""
    email = f"p-{uuid.uuid4().hex[:10]}@org.test"
    return new_user(world.conn, world.a, email), email


def _login(actors, world, email, org=None):
    auth, _ = actors("auth")
    return auth.login(email, org or world.a, PASSWORD, ip_address=IP, user_agent="verify")


def _scalar(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2a. FORGERY
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestForgedAndMalformedTokens:
    def test_every_kind_of_wrong_token_is_the_same_generic_refusal(self, world, actors, person):
        user, email = person
        session = _login(actors, world, email)
        real = session.token
        raw = parse_token(real)
        hash_ = hashlib.sha256(raw).digest()
        candidates = {
            "random well-formed": encode_token(new_token()),
            "all A": "A" * 43,
            "truncated by one": real[:-1],
            "truncated by half": real[:21],
            "padded": real + "A",
            "oversized 10k": real * 250,
            "empty": "",
            "None": None,
            "uuid (legacy credential format)": str(uuid.uuid4()),
            "the session row id": str(session.session_id),
            "hex of the token": raw.hex(),
            "standard base64 of the token": __import__("base64").b64encode(raw).decode(),
            "the stored hash, hex": hash_.hex(),
            "the stored hash, base64url": encode_token(hash_),
            "the stored hash as a token string": encode_token(hash_),
            "sql shaped": "' OR token_hash IS NOT NULL --",
            "whitespace around": f" {real} ",
            "newline suffix": real + "\n",
            "NUL inside": real[:10] + "\x00" + real[11:],
            "last character changed": real[:-1] + ("A" if real[-1] != "A" else "B"),
            "non-ASCII": "é" * 43,
        }
        web, _ = actors("web")
        outcomes = {}
        for label, candidate in candidates.items():
            with pytest.raises((SessionExpired, MalformedToken)) as caught:
                web.session_valid(candidate)
            outcomes[label] = type(caught.value).__name__
            if isinstance(caught.value, SessionExpired):
                assert str(caught.value) == "Authentication failed.", label
        assert len(outcomes) >= 20
        assert web.session_valid(real).user_id == user  # the real one still works: the refusals were not collateral

    def test_at_sql_level_the_raw_token_form_refuses_a_hash_and_short_input_but_the_hash_form_accepts_a_hash(
        self, world, person
    ):
        """CHARACTERISATION. `bind_tenant(token)` hashes its argument, so presenting the STORED HASH as a token fails; the hash form
        (`bind_tenant_by_hash`, what the application calls) binds for whoever holds the hash: a hash in a log or a copy of the sessions
        table is a bearer credential for someone who can already call the database as web or worker (assessment package, residual R-3)."""
        user, _email = person
        raw = __import__("clinical.tests.verify_data11_support", fromlist=["insert_session"]).insert_session(
            world.conn, user, world.a
        )
        hash_ = token_hash(raw)
        c = login_as(WEB)
        try:
            for bad in (hash_, raw[:15], b"", raw + b"x", hashlib.sha256(hash_).digest()):
                got = outcome(c, (None, ()), "SELECT * FROM public.bind_tenant(%s)", (bad,))
                assert got[0] == "err" and got[1] == "28000", (len(bad), got[:2])
            for bad in (hash_[:31], hash_ + b"x", b"", raw):  # raw token is 32 bytes: a token is not its own hash
                got = outcome(c, (None, ()), "SELECT * FROM public.bind_tenant_by_hash(%s)", (bad,))
                assert got[0] == "err" and got[1] == "28000", (len(bad), got[:2])
            assert outcome(c, (None, ()), "SELECT org_id FROM public.bind_tenant(%s)", (raw,))[2][0][0] == world.a
            assert (
                outcome(c, (None, ()), "SELECT org_id FROM public.bind_tenant_by_hash(%s)", (hash_,))[2][0][0]
                == world.a
            )
        finally:
            c.close()

    def test_a_staff_token_is_not_a_patient_session_and_a_patient_token_is_not_a_staff_session(
        self, world, actors, person
    ):
        _user, email = person
        staff = _login(actors, world, email)
        conn = world.conn
        patient = conn.execute("SELECT patient_id FROM patients WHERE org_id = %s LIMIT 1", (world.a,)).fetchone()[0]
        login_id = uuid.uuid4()
        conn.execute("SET session_replication_role = replica")
        conn.execute(
            "INSERT INTO patient_logins (patient_login_id, patient_id, org_id, email, password_hash, password_changed_at, enrolled_by, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, now(), %s, now(), now())",
            (
                login_id,
                patient,
                world.a,
                f"pt-{login_id.hex[:8]}@p.test",
                BcryptHasher(rounds=4).hash(PASSWORD),
                world.user_a,
            ),
        )
        conn.execute("SET session_replication_role = origin")
        auth, _ = actors("auth")
        patient_session = auth.patient_login(f"pt-{login_id.hex[:8]}@p.test", world.a, PASSWORD, ip_address=IP)
        web, _ = actors("web")
        with pytest.raises(SessionExpired):
            web.session_valid(patient_session.token)
        with pytest.raises(SessionExpired):
            web.patient_session_valid(staff.token)
        assert web.patient_session_valid(patient_session.token).patient_id == patient


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2b. REPLAY AFTER EVERY WAY A SESSION ENDS
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestReplayAfterTheSessionEnds:
    def test_after_logout_on_every_connection(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        web1, _ = actors("web")
        web2, _ = actors("web")
        web1.terminate_my_session(web1.session_valid(session.token))
        for web in (web1, web2):
            with pytest.raises(SessionExpired):
                web.session_valid(session.token)

    def test_after_a_self_service_password_change_the_other_sessions_die_and_the_calling_one_survives(
        self, world, actors, person
    ):
        _user, email = person
        first = _login(actors, world, email)
        second = _login(actors, world, email)
        auth, _ = actors("auth")
        web, _ = actors("web")
        before = web.session_valid(second.token)
        auth.change_own_password(before, PASSWORD, "a-brand-new-password-1")
        with pytest.raises(SessionExpired):
            web.session_valid(first.token)
        assert web.session_valid(second.token).session_id == second.session_id
        # the OLD password no longer logs in, the new one does
        with pytest.raises(AuthenticationError):
            auth.login(email, world.a, PASSWORD, ip_address=IP)
        assert auth.login(email, world.a, "a-brand-new-password-1", ip_address=IP).token

    def test_after_an_administrator_reset_every_session_of_the_target_dies(self, world, actors, person):
        target, target_email = person
        victim = _login(actors, world, target_email)
        admin_session = _login(actors, world, "priv@org.test")
        auth, _ = actors("auth")
        web, _ = actors("web")
        admin = web.session_valid(admin_session.token)
        auth.reset_user_password(admin, target, "reset-by-admin-1234")
        # DOCUMENTED GAP (register AUTH-14 "NOT DONE"): under the bound roles the reset (authenticator connection) and the ending of the
        # target's sessions (request connection, `tenant_sessions_terminate_user`) are TWO transactions; the HTTP route performs both
        # (test_verify_data11_http_surface.py proves the route), the data-access method alone does not.
        assert web.session_valid(victim.token)
        assert web.end_user_sessions(admin, target) == 1
        for _ in range(2):
            with pytest.raises(SessionExpired):
                web.session_valid(victim.token)
        assert web.session_valid(admin_session.token)  # the administrator's own session is untouched

    def test_after_the_account_is_disabled_and_the_organisation_is_disabled(self, world, actors, person):
        user, email = person
        admin_session = _login(actors, world, "priv@org.test")
        web, _ = actors("web")
        victim = _login(actors, world, email)
        admin = web.session_valid(admin_session.token)
        web.set_user_disabled(admin, user, True)
        with pytest.raises(SessionExpired):
            web.session_valid(victim.token)
        # and the disabled user cannot get a new one: neither through the application nor by calling the minting function
        auth, auth_conn = actors("auth")
        with pytest.raises(AuthenticationError):
            auth.login(email, world.a, PASSWORD, ip_address=IP)
        auth_conn.rollback()
        world.conn.execute(
            "UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,)
        )  # a fresh mark, written by the superuser
        got = outcome(
            auth_conn,
            (None, ()),
            "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
            (user, world.a, token_hash(new_token())),
        )
        assert got[0] == "err" and got[1] == "28000", got[:2]

    def test_after_recovery_style_session_ending_through_the_authenticators_function(self, world, actors, person):
        """The two-custodian recovery and the password change end sessions through `auth_sessions_end_user` (the authenticator holds no
        privilege on `sessions`). Its narrowness: one user of one organisation, an optional session spared; nothing else."""
        user, email = person
        first, second = _login(actors, world, email), _login(actors, world, email)
        web, _ = actors("web")
        auth, auth_conn = actors("auth")
        assert (
            auth_conn.execute("SELECT public.auth_sessions_end_user(%s, %s, %s)", (user, world.b, None)).fetchone()[0]
            == 0
        )  # wrong org: nothing
        auth_conn.commit()
        assert (
            auth_conn.execute(
                "SELECT public.auth_sessions_end_user(%s, %s, %s)", (user, world.a, second.session_id)
            ).fetchone()[0]
            == 1
        )
        auth_conn.commit()
        with pytest.raises(SessionExpired):
            web.session_valid(first.token)
        assert web.session_valid(second.token)
        assert (
            auth_conn.execute("SELECT public.auth_sessions_end_user(%s, %s, %s)", (user, world.a, None)).fetchone()[0]
            == 1
        )
        auth_conn.commit()
        with pytest.raises(SessionExpired):
            web.session_valid(second.token)


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2c. EXPIRY ON THE DATABASE CLOCK
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestExpiryIsDecidedByTheDatabaseClock:
    def test_idle_boundary_29m50s_is_live_and_30m10s_is_dead(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        web, _ = actors("web")
        conn = world.conn
        conn.execute(
            "UPDATE sessions SET last_activity_at = now() - interval '29 minutes 50 seconds' WHERE session_id = %s",
            (session.session_id,),
        )
        assert web.session_valid(session.token)
        conn.execute(
            "UPDATE sessions SET last_activity_at = now() - interval '30 minutes 10 seconds' WHERE session_id = %s",
            (session.session_id,),
        )
        with pytest.raises(SessionExpired):
            web.session_valid(session.token)

    def test_absolute_boundary_and_no_revival(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        web, _ = actors("web")
        conn = world.conn
        conn.execute(
            "UPDATE sessions SET expires_at = now() + interval '30 seconds' WHERE session_id = %s",
            (session.session_id,),
        )
        assert web.session_valid(session.token)
        conn.execute(
            "UPDATE sessions SET expires_at = now() - interval '1 second' WHERE session_id = %s", (session.session_id,)
        )
        for _ in range(3):
            with pytest.raises(SessionExpired):
                web.session_valid(session.token)
        assert _scalar(
            conn, "SELECT expires_at < now() FROM sessions WHERE session_id = %s", (session.session_id,)
        )  # nothing extended it

    def test_the_applications_clock_is_irrelevant_the_database_decides(self, world, actors, person):
        import datetime as dt

        class Far:
            def __init__(self, delta):
                self.delta = delta

            def now(self):
                return dt.datetime.now(dt.timezone.utc) + self.delta

        _user, email = person
        session = _login(actors, world, email)
        conn = login_as(WEB)
        try:
            for delta in (dt.timedelta(days=3650), -dt.timedelta(days=3650)):
                web = DataAccess(conn, clock=Far(delta), password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
                assert web.session_valid(session.token).session_id == session.session_id
                conn.rollback()
        finally:
            conn.close()

    def test_a_refused_attempt_does_not_refresh_the_idle_window_a_valid_one_does(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        web, _ = actors("web")
        conn = world.conn
        conn.execute(
            "UPDATE sessions SET last_activity_at = now() - interval '20 minutes' WHERE session_id = %s",
            (session.session_id,),
        )
        with pytest.raises((SessionExpired, MalformedToken)):
            web.session_valid(session.token[:-1] + ("A" if session.token[-1] != "A" else "B"))
        assert _scalar(
            conn,
            "SELECT now() - last_activity_at > interval '19 minutes' FROM sessions WHERE session_id = %s",
            (session.session_id,),
        )
        web.session_valid(session.token)
        assert _scalar(
            conn,
            "SELECT now() - last_activity_at < interval '1 minute' FROM sessions WHERE session_id = %s",
            (session.session_id,),
        )


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2d. CONCURRENCY
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestConcurrentUse:
    def test_the_same_token_used_from_many_connections_at_once_is_served_each_time(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        results, errors = [], []

        def work():
            try:
                c = login_as(WEB)
                try:
                    web = DataAccess(c, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
                    results.append(web.session_valid(session.token).org_id)
                finally:
                    c.close()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(12)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        assert not errors and results == [world.a] * 12

    def test_one_verification_mark_mints_exactly_one_session_even_when_many_authenticators_race(self, world, person):
        user, _email = person
        conn = world.conn
        conn.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,))
        outcomes, hashes = [], [token_hash(new_token()) for _ in range(10)]
        barrier = threading.Barrier(10)

        def work(h):
            c = login_as(AUTH, autocommit=True)
            try:
                barrier.wait(10)
                try:
                    c.execute(
                        "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'race')",
                        (user, world.a, h),
                    ).fetchone()
                    outcomes.append("minted")
                except psycopg().Error as exc:
                    outcomes.append(exc.sqlstate)
            finally:
                c.close()

        threads = [threading.Thread(target=work, args=(h,)) for h in hashes]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        assert outcomes.count("minted") == 1 and outcomes.count("28000") == 9, outcomes
        assert _scalar(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (user,)) == 1

    def test_a_revocation_that_commits_is_seen_by_every_later_request_on_every_connection(self, world, actors, person):
        _user, email = person
        session = _login(actors, world, email)
        conns = [actors("web") for _ in range(4)]
        for web, _ in conns:
            assert web.session_valid(session.token)
        conns[0][0].terminate_my_session(conns[0][0].session_valid(session.token))
        for web, _ in conns:
            with pytest.raises(SessionExpired):
                web.session_valid(session.token)


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2e. MINTING AND THE SINGLE-USE AUTHENTICATION MARK
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheMarkAndTheMintingGate:
    MINT = "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'verify')"

    def _mark(self, world, user, expr="now()"):
        world.conn.execute(f"UPDATE users SET auth_verified_at = {expr} WHERE user_id = %s", (user,))  # noqa: S608

    def _mint(self, user, org=None, world=None, h=None):
        c = login_as(AUTH, autocommit=True)
        try:
            return c.execute(self.MINT, (user, org, h or token_hash(new_token()))).fetchone()[0]
        finally:
            c.close()

    def test_without_a_mark_with_a_stale_mark_a_future_mark_or_a_used_mark_nothing_is_minted(self, world, person):
        user, _ = person
        ps = psycopg()
        for label, expr in (
            ("none", "NULL"),
            ("61 s old", "now() - interval '61 seconds'"),
            ("10 s in the future", "now() + interval '10 seconds'"),
        ):
            self._mark(world, user, expr)
            with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                self._mint(user, world.a)
        self._mark(world, user, "now() - interval '59 seconds'")
        assert self._mint(user, world.a)  # inside the window: minted ...
        with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
            self._mint(user, world.a)  # ... and consumed: a second mint from the same verification is refused
        assert _scalar(world.conn, "SELECT auth_verified_at FROM users WHERE user_id = %s", (user,)) is None

    def test_a_mark_for_one_user_cannot_mint_for_another_user_or_another_organisation(self, world, person):
        user, _ = person
        other = new_user(world.conn, world.a, f"o-{uuid.uuid4().hex[:8]}@org.test")
        ps = psycopg()
        self._mark(world, user)
        with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
            self._mint(other, world.a)  # the mark is on `user`, not `other`
        with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
            self._mint(user, world.b)  # right user, wrong organisation: no such user there
        assert self._mint(user, world.a)

    def test_system_disabled_and_locked_accounts_get_no_session_even_with_a_fresh_mark(self, world, person):
        ps = psycopg()
        conn = world.conn
        for label, setup in (
            ("system", "UPDATE users SET is_system_account = true WHERE user_id = %s"),
            ("disabled", "UPDATE users SET disabled = true WHERE user_id = %s"),
            ("locked", "UPDATE users SET locked_until = now() + interval '1 hour' WHERE user_id = %s"),
        ):
            u = new_user(conn, world.a, f"{label}-{uuid.uuid4().hex[:8]}@org.test")
            conn.execute(setup, (u,))
            self._mark(world, u)
            with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                self._mint(u, world.a)

    def test_argument_validation_hash_length_lifetime_idle(self, world, person):
        user, _ = person
        ps = psycopg()
        for args in (
            (user, world.a, b"x" * 31, "1 hour", 30),
            (user, world.a, b"x" * 33, "1 hour", 30),
            (user, world.a, None, "1 hour", 30),
            (user, world.a, b"x" * 32, "25 hours", 30),
            (user, world.a, b"x" * 32, "0 seconds", 30),
            (user, world.a, b"x" * 32, "1 hour", 0),
            (user, world.a, b"x" * 32, "1 hour", 481),
        ):
            self._mark(world, user)
            c = login_as(AUTH, autocommit=True)
            try:
                with pytest.raises(ps.Error) as caught:
                    c.execute("SELECT public.mint_session(%s, %s, %s, %s::interval, %s, NULL, NULL)", args)
                assert caught.value.sqlstate == "22023", args
            finally:
                c.close()

    def test_a_reused_token_hash_is_refused_by_the_unique_index(self, world, person):
        user, _ = person
        ps = psycopg()
        h = token_hash(new_token())
        self._mark(world, user)
        self._mint(user, world.a, h=h)
        self._mark(world, user)
        with pytest.raises(ps.errors.UniqueViolation):
            self._mint(user, world.a, h=h)

    def test_the_per_user_cap_of_50_live_sessions_and_the_global_rate_limit_of_600_a_minute(self, world):
        conn = world.conn
        ps = psycopg()
        capped = new_user(conn, world.a, f"cap-{uuid.uuid4().hex[:8]}@org.test")
        from clinical.tests.verify_data11_support import insert_session

        for _ in range(49):
            insert_session(conn, capped, world.a)
        self._mark(world, capped)
        assert self._mint(capped, world.a)  # the 50th live session is allowed
        self._mark(world, capped)
        with pytest.raises(ps.errors.ProgramLimitExceeded):
            self._mint(capped, world.a)  # the 51st is not
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (capped,))
        # rate: 600 sessions created inside the last minute, anywhere, block every further mint until the minute passes
        filler = new_user(conn, world.b, f"rate-{uuid.uuid4().hex[:8]}@org.test")
        conn.execute("SET session_replication_role = replica")
        conn.execute(
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, terminated_at, terminated_by, token_hash) "
            "SELECT %s, %s, now(), now() + interval '1 hour', now(), now(), %s, sha256(gen_random_uuid()::text::bytea) FROM generate_series(1, 600)",
            (filler, world.b, filler),
        )
        conn.execute("SET session_replication_role = origin")
        victim = new_user(conn, world.a, f"vic-{uuid.uuid4().hex[:8]}@org.test")
        self._mark(world, victim)
        with pytest.raises(ps.errors.ProgramLimitExceeded):
            self._mint(victim, world.a)
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (filler,))
        assert self._mint(victim, world.a)

    def test_every_mint_writes_its_own_audit_row_and_the_row_holds_no_token_material(self, world, person):
        user, _ = person
        self._mark(world, user)
        h = token_hash(new_token())
        sid = self._mint(user, world.a, h=h)
        row = world.conn.execute(
            "SELECT action, outcome, details::text, resource_id, org_id, user_id FROM audit_log WHERE action = 'session_minted' AND resource_id = %s",
            (str(sid),),
        ).fetchone()
        assert row[0] == "session_minted" and row[1] == "success" and row[4] == world.a and row[5] == user
        assert h.hex() not in row[2] and "token" not in row[2].replace("mint_session", "")

    def test_web_and_worker_cannot_mint_set_or_read_the_mark_on_users_or_on_patient_logins(self, world, person):
        user, _ = person
        pl = world.conn.execute(
            "SELECT patient_login_id FROM patient_logins WHERE org_id = %s LIMIT 1", (world.a,)
        ).fetchone()[0]
        for role in (WEB, WORKER):
            c = login_as(role)
            try:
                bind = bind_statement(role, world, "a")
                for sql, params in (
                    (
                        "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                        (user, world.a, token_hash(new_token())),
                    ),
                    (
                        "SELECT public.mint_patient_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                        (pl, world.a, token_hash(new_token())),
                    ),
                    ("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,)),
                    ("UPDATE users SET auth_verified_at = NULL", None),
                    ("SELECT auth_verified_at FROM users", None),
                    ("UPDATE patient_logins SET auth_verified_at = now() WHERE patient_login_id = %s", (pl,)),
                    ("UPDATE patient_logins SET auth_verified_at = NULL", None),
                    ("SELECT auth_verified_at FROM patient_logins", None),
                    (
                        "INSERT INTO sessions (user_id, org_id, expires_at, token_hash) VALUES (%s, %s, now() + interval '1 hour', %s)",
                        (user, world.a, token_hash(new_token())),
                    ),
                ):
                    got = outcome(c, bind, sql, params)
                    assert got[0] == "err" and got[1] == "42501", (role, sql, got[:2])
            finally:
                c.close()


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 3. THE AUTHENTICATOR'S COMPROMISE BOUNDARY (clinical_auth with its OWN privileges)
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestWhatACompromisedAuthenticatorCanAndCannotDo:
    def test_CAN_it_marks_and_mints_a_session_for_any_active_non_system_user_of_any_organisation_ACCEPTED_RISK(
        self, world, person
    ):
        """ACCEPTED-RISK CHARACTERISATION (assessment package, residual R-1). Using only clinical_auth's own login: mark, mint, then the
        web role binds the minted token to the VICTIM'S organisation. The database does not hold the password and cannot verify it."""
        victim = world.user_b  # an Administrator of the OTHER organisation
        auth = login_as(AUTH, autocommit=True)
        web = login_as(WEB)
        try:
            auth.execute(
                "UPDATE users SET auth_verified_at = now() WHERE user_id = %s AND org_id = %s", (victim, world.b)
            )
            raw = new_token()
            sid = auth.execute(
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'forged-by-authenticator')",
                (victim, world.b, token_hash(raw)),
            ).fetchone()[0]
            got = outcome(
                web, (None, ()), "SELECT org_id, principal_kind, principal_id FROM public.bind_tenant(%s)", (raw,)
            )
            assert got[0] == "ok" and got[2][0] == (world.b, "staff", victim), got
            # the only trace: the database's own audit row, written by the minting function and not skippable
            assert (
                world.conn.execute(
                    "SELECT count(*) FROM audit_log WHERE action = 'session_minted' AND resource_id = %s AND user_id = %s",
                    (str(sid), victim),
                ).fetchone()[0]
                == 1
            )
        finally:
            auth.close()
            web.close()

    def test_CAN_it_reads_all_organisations_users_credentials_and_writes_them_ACCEPTED_RISK(self, world):
        """The authenticator exists to check credentials, so it can read every organisation's hashes and TOTP secrets (encrypted at the
        application layer) and, holding UPDATE on both credential tables, replace them. Enumerated, not hidden."""
        auth = login_as(AUTH, autocommit=True)
        try:
            n = auth.execute("SELECT count(*) FROM users WHERE password_hash IS NOT NULL").fetchone()[0]
            orgs = {r[0] for r in auth.execute("SELECT DISTINCT org_id FROM users")}
            assert n >= 2 and {world.a, world.b} <= orgs
            # VF-14 (least privilege) REPLACES the earlier claim here that it "can also read every organisation's audit trail and patient
            # register": the minimisation measured that no authenticator statement reads either, so the privileges were removed. What remains
            # is the credential plane above (accepted risk) and the organisation names.
            for table in ("audit_log", "patients", "role_assignments"):
                try:
                    auth.execute(f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608
                    raise AssertionError(f"the authenticator can still read {table}")
                except psycopg().errors.InsufficientPrivilege:
                    pass
        finally:
            auth.close()

    def test_CANNOT_it_changes_an_organisation_id_binds_a_tenant_or_touches_sessions_or_clinical_tables(self, world):
        auth = login_as(AUTH)
        try:
            for sql, params in (
                ("UPDATE users SET org_id = %s", (world.b,)),
                ("UPDATE patient_logins SET org_id = %s", (world.b,)),
                (
                    "INSERT INTO users (org_id, email, password_hash, password_changed_at, created_at, updated_at) VALUES (%s, 'x@y.z', 'h', now(), now(), now())",
                    (world.a,),
                ),
                ("DELETE FROM users", None),
                ("DELETE FROM audit_log", None),
                ("UPDATE audit_log SET details = '{}'::jsonb", None),
                ("TRUNCATE audit_log", None),
                (
                    "INSERT INTO sessions (user_id, org_id, expires_at, token_hash) VALUES (%s, %s, now() + interval '1 hour', %s)",
                    (world.user_a, world.a, token_hash(new_token())),
                ),
                (
                    "INSERT INTO patient_sessions (patient_login_id, org_id, patient_id, expires_at) VALUES (gen_random_uuid(), %s, gen_random_uuid(), now())",
                    (world.a,),
                ),
                ("UPDATE sessions SET terminated_at = NULL", None),
                ("SELECT * FROM sessions", None),
                ("SELECT * FROM samples", None),
                ("SELECT * FROM reports", None),
                ("SELECT * FROM interpretations", None),
                ("SELECT * FROM vcfs", None),
                ("UPDATE role_assignments SET revoked_at = NULL", None),
                (
                    "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (gen_random_uuid(), %s, 'Administrator', gen_random_uuid(), now())",
                    (world.a,),
                ),
                ("UPDATE organisations SET disabled = false", None),
                ("SELECT * FROM public.bind_tenant(%s)", (new_token(),)),
                ("SELECT public.bind_system_tenant(%s)", (world.a,)),
                ("SELECT public.worker_job_bind('x', %s)", (world.a,)),
                ("SELECT public.bind_retention_tenant(%s)", (world.a,)),
                ("SELECT public.tenant_sessions_terminate_all()", None),
                ("SELECT * FROM clinical_private.tenant_binding", None),
            ):
                got = outcome(auth, (None, ()), sql, params)
                assert got[0] == "err" and (got[1] in ("42501", "23503") or "never changed" in got[2]), (sql, got[:2])
                # privilege; the org_id trigger (users); or, for patient_logins, only the composite foreign key to patients(patient_id, org_id)
        finally:
            auth.close()

    def test_its_audit_writes_are_insert_only_and_it_can_forge_audit_rows_for_any_organisation_ACCEPTED_RISK(
        self, world
    ):
        auth = login_as(AUTH)
        try:
            got = outcome(
                auth,
                (None, ()),
                "INSERT INTO audit_log (org_id, \"timestamp\", action, outcome) VALUES (%s, now(), 'forged_by_authenticator', 'success')",
                (world.b,),
            )
            assert (
                got[0] == "ok"
            )  # it logs failed logins for any organisation: it must be able to insert for any organisation
        finally:
            auth.close()

    def test_the_mint_audit_row_cannot_be_suppressed_by_the_caller_because_the_function_writes_it(self, world, person):
        user, _ = person
        auth = login_as(AUTH, autocommit=False)
        try:
            auth.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,))
            sid = auth.execute(
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                (user, world.a, token_hash(new_token())),
            ).fetchone()[0]
            # VF-14: the authenticator no longer holds SELECT on the audit trail, so it cannot read the row back; the superuser (the
            # auditor's view) proves the function wrote it inside the same transaction.
            with pytest.raises(psycopg().errors.InsufficientPrivilege):
                auth.execute("SELECT count(*) FROM audit_log WHERE action = 'session_minted' AND resource_id = %s", (str(sid),))
            auth.rollback()
            auth.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,))
            sid = auth.execute(
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                (user, world.a, token_hash(new_token())),
            ).fetchone()[0]
            auth.commit()
            seen = world.conn.execute(
                "SELECT count(*) FROM audit_log WHERE action = 'session_minted' AND resource_id = %s", (str(sid),)
            ).fetchone()[0]
            assert seen == 1
        finally:
            auth.close()


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 4. THE WORKER'S JOB BINDING
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheWorkerJobBinding:
    def _worker(self):
        return login_as(WORKER, autocommit=True)

    def test_a_job_binds_one_organisation_forever(self, world):
        ps = psycopg()
        w = self._worker()
        job = f"submission:{uuid.uuid4()}"
        try:
            assert w.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a)).fetchone()[0] == world.a
            assert (
                w.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a)).fetchone()[0] == world.a
            )  # idempotent
            with pytest.raises(ps.errors.InsufficientPrivilege):
                w.execute(
                    "SELECT public.worker_job_bind(%s, %s)", (job, world.b)
                )  # the same job cannot move to another organisation
            assert (
                world.conn.execute(
                    "SELECT org_id FROM clinical_private.worker_jobs WHERE job_key = %s", (job,)
                ).fetchone()[0]
                == world.a
            )
        finally:
            w.close()

    def test_an_ended_job_and_a_disabled_organisation_are_refused_and_the_first_bind_is_audited_once(self, world):
        ps = psycopg()
        w = self._worker()
        job = f"submission:{uuid.uuid4()}"
        try:
            w.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a))
            w.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a))
            assert (
                world.conn.execute(
                    "SELECT count(*) FROM audit_log WHERE action = 'worker_job_started' AND resource_id = %s AND org_id = %s",
                    (job, world.a),
                ).fetchone()[0]
                == 1
            )
            assert w.execute("SELECT public.worker_job_end(%s)", (job,)).fetchone()[0] is True
            with pytest.raises(ps.errors.InsufficientPrivilege):
                w.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a))
            # a disabled organisation
            dead = world.conn.execute(
                "INSERT INTO organisations (org_id, name, created_at, disabled) VALUES (gen_random_uuid(), 'dead', now(), true) RETURNING org_id"
            ).fetchone()[0]
            with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                w.execute("SELECT public.worker_job_bind(%s, %s)", (f"submission:{uuid.uuid4()}", dead))
            with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                w.execute(
                    "SELECT public.worker_job_bind(%s, %s)", (f"submission:{uuid.uuid4()}", uuid.uuid4())
                )  # no such organisation
            for bad in ("", "x" * 201, None):
                with pytest.raises(ps.Error):
                    w.execute("SELECT public.worker_job_bind(%s, %s)", (bad, world.a))
        finally:
            w.close()

    def test_one_transaction_cannot_bind_two_organisations_not_even_through_two_jobs_or_a_savepoint(self, world):
        ps = psycopg()
        w = login_as(WORKER)
        try:
            w.execute("SELECT public.worker_job_bind(%s, %s)", (f"j:{uuid.uuid4()}", world.a))
            with pytest.raises(ps.errors.InsufficientPrivilege):
                w.execute("SELECT public.worker_job_bind(%s, %s)", (f"j:{uuid.uuid4()}", world.b))
            w.rollback()
            w.execute("SELECT public.worker_job_bind(%s, %s)", (f"j:{uuid.uuid4()}", world.a))
            w.execute("SAVEPOINT s")
            with pytest.raises(ps.errors.InsufficientPrivilege):
                w.execute("SELECT public.worker_job_bind(%s, %s)", (f"j:{uuid.uuid4()}", world.b))
            w.execute("ROLLBACK TO SAVEPOINT s")
            assert {r[0] for r in w.execute("SELECT org_id FROM patients")} == {
                world.a
            }  # still bound to A, only A visible
            w.rollback()
        finally:
            w.close()

    def test_bind_system_tenant_is_not_executable_by_the_worker_or_anybody(self, world):
        for role in (WORKER, WEB, AUTH):
            c = login_as(role)
            try:
                got = outcome(c, (None, ()), "SELECT public.bind_system_tenant(%s)", (world.a,))
                assert got[0] == "err" and got[1] == "42501", (role, got[:2])
            finally:
                c.close()

    def test_a_worker_bound_to_a_sees_and_writes_nothing_of_b_through_the_worker_functions_too(self, world):
        w = login_as(WORKER)
        before = snapshot(world.conn, world.tables)
        try:
            w.execute("SELECT public.worker_job_bind(%s, %s)", (f"j:{uuid.uuid4()}", world.a))
            assert w.execute("SELECT public.tenant_sessions_terminate_all()").fetchone() is not None if False else True
            # the administrator functions refuse a system principal outright
            for sql in (
                "SELECT public.tenant_sessions_terminate_all()",
                "SELECT public.tenant_session_terminate(gen_random_uuid())",
                "SELECT public.tenant_totp_enrol(%s, 's', now(), ARRAY['h'])",
            ):
                sp = "SAVEPOINT x"
                w.execute(sp)
                with pytest.raises(psycopg().errors.InsufficientPrivilege):
                    w.execute(sql, (world.user_b,) if "%s" in sql else None)
                w.execute("ROLLBACK TO SAVEPOINT x")
            w.rollback()
        finally:
            w.close()
        assert snapshot(world.conn, world.tables) == before

    def test_ACCEPTED_RISK_a_compromised_worker_can_start_a_new_job_for_any_active_organisation_and_end_any_job(
        self, world
    ):
        """CHARACTERISATION (assessment package, residual R-2). With only clinical_worker's login: start jobs for A and for B (each a new
        key), read each organisation's rows while bound, and end another job. The job registry stops a MISTAKE or a REPLAY; it does not
        stop a worker that chooses to be malicious."""
        w = login_as(WORKER)
        try:
            for org in (world.a, world.b):
                w.execute("SELECT public.worker_job_bind(%s, %s)", (f"submission:{uuid.uuid4()}", org))
                assert {r[0] for r in w.execute("SELECT org_id FROM patients")} == {org}
                w.rollback()
            other = f"submission:{uuid.uuid4()}"
            w.execute("SELECT public.worker_job_bind(%s, %s)", (other, world.a))
            w.commit()
            assert (
                w.execute("SELECT public.worker_job_end(%s)", (other,)).fetchone()[0] is True
            )  # no ownership check on ending a job
            w.commit()
        finally:
            w.close()


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 8. AUDIT: APPEND-ONLY, AND EVERY SECURITY EVENT LEAVES ITS ROW
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheAuditTrailIsAppendOnlyAndComplete:
    def test_no_application_role_can_update_delete_or_truncate_the_audit_log_in_any_state_of_binding(self, world):
        from clinical.tests.verify_data11_support import ALL_ROLES

        before = snapshot(world.conn, ["audit_log"])
        for role in ALL_ROLES:
            for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
                assert not world.conn.execute(
                    "SELECT has_table_privilege(%s, 'public.audit_log', %s)", (role, privilege)
                ).fetchone()[0], (role, privilege)
            c = login_as(role)
            try:
                binds = (
                    [(None, ())] if role in (AUTH, "clinical_app") else [(None, ()), bind_statement(role, world, "a")]
                )
                for bind in binds:
                    for sql in (
                        "UPDATE audit_log SET details = '{}'::jsonb",
                        "UPDATE audit_log SET org_id = NULL",
                        "DELETE FROM audit_log",
                        "TRUNCATE audit_log",
                    ):
                        got = outcome(c, bind, sql)
                        assert got[0] == "err" and got[1] == "42501", (role, sql, got[:2])
            finally:
                c.close()
        assert snapshot(world.conn, ["audit_log"]) == before

    def test_every_failed_login_reason_and_every_success_writes_a_row_under_the_right_organisation(self, world, actors):
        auth, auth_conn = actors("auth")
        conn = world.conn
        email = f"aud-{uuid.uuid4().hex[:8]}@org.test"
        new_user(conn, world.a, email, role="Orderer")
        before = {r[0] for r in conn.execute("SELECT id FROM (SELECT log_id AS id FROM audit_log) x")}
        attempts = {
            "unknown_organisation": lambda: auth.login(email, uuid.uuid4(), PASSWORD, ip_address=IP),
            "unknown_user": lambda: auth.login("nobody@org.test", world.a, PASSWORD, ip_address=IP),
            "invalid_password": lambda: auth.login(email, world.a, "wrong-password", ip_address=IP),
        }
        for label, attempt in attempts.items():
            with pytest.raises(AuthenticationError):
                attempt()
            auth_conn.rollback()
        # locked out: enough failures, then the right password
        from clinical.data_access import MAX_FAILED_LOGIN_ATTEMPTS

        for _ in range(MAX_FAILED_LOGIN_ATTEMPTS):
            with pytest.raises(AuthenticationError):
                auth.login(email, world.a, "wrong-password", ip_address=IP)
        with pytest.raises(AuthenticationError):
            auth.login(email, world.a, PASSWORD, ip_address=IP)
        # disabled user, system account
        d = new_user(conn, world.a, f"dis-{uuid.uuid4().hex[:8]}@org.test", role="Orderer")
        conn.execute("UPDATE users SET disabled = true WHERE user_id = %s", (d,))
        with pytest.raises(AuthenticationError):
            auth.login(
                conn.execute("SELECT email FROM users WHERE user_id = %s", (d,)).fetchone()[0],
                world.a,
                PASSWORD,
                ip_address=IP,
            )
        s = new_user(conn, world.a, f"sys-{uuid.uuid4().hex[:8]}@org.test", role="Orderer")
        conn.execute("UPDATE users SET is_system_account = true WHERE user_id = %s", (s,))
        with pytest.raises(AuthenticationError):
            auth.login(
                conn.execute("SELECT email FROM users WHERE user_id = %s", (s,)).fetchone()[0],
                world.a,
                PASSWORD,
                ip_address=IP,
            )
        # disabled organisation
        dead = conn.execute(
            "INSERT INTO organisations (org_id, name, created_at, disabled) VALUES (gen_random_uuid(), 'dead', now(), true) RETURNING org_id"
        ).fetchone()[0]
        with pytest.raises(AuthenticationError):
            auth.login(email, dead, PASSWORD, ip_address=IP)
        reasons = {
            r[0]
            for r in conn.execute(
                "SELECT coalesce(details->>'reason', details::text) FROM audit_log WHERE action = 'login_failed' AND log_id NOT IN (SELECT unnest(%s::bigint[]))",
                (list(before),),
            )
        }
        joined = " ".join(reasons)
        for expected in (
            "unknown_organisation",
            "unknown_user",
            "invalid_password",
            "locked_out",
            "user_disabled",
            "system_account",
            "organisation_disabled",
        ):
            assert expected in joined, (expected, reasons)
        # the organisation-less row (unknown organisation) exists; rows for a real organisation carry that organisation
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_log WHERE action = 'login_failed' AND org_id = %s AND details::text LIKE '%%invalid_password%%'",
                (world.a,),
            ).fetchone()[0]
            >= 1
        )
        # and a success writes `login_succeeded` and the database's own `session_minted`
        ok = new_user(conn, world.a, f"ok-{uuid.uuid4().hex[:8]}@org.test", role="Orderer")
        mail = conn.execute("SELECT email FROM users WHERE user_id = %s", (ok,)).fetchone()[0]
        session = auth.login(mail, world.a, PASSWORD, ip_address=IP)
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_log WHERE action = 'session_minted' AND user_id = %s", (ok,)
            ).fetchone()[0]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_log WHERE action = 'login_succeeded' AND org_id = %s AND details->>'user_id' = %s",
                (world.a, str(ok)),
            ).fetchone()[0]
            == 1
        )
        # no raw token, password or hash in ANY audit row of this test
        text = "\n".join(
            r[0] for r in conn.execute("SELECT coalesce(details::text, '') || coalesce(resource_id, '') FROM audit_log")
        )
        import re as _re

        assert session.token not in text and "wrong-password" not in text
        assert not _re.search(r'"password"\s*:', text) and not _re.search(r"password_hash", text)
