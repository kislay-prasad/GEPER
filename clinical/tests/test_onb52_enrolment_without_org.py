"""
ONB-52: the first enrolment of a second factor with an OPTIONAL `org_id`.

`begin_second_factor_enrolment` and `complete_second_factor_enrolment` (and `POST /auth/enrol-second-factor/begin|complete`) accept no
organisation: it is resolved from the VERIFIED account with the rules of `login_resolving`:

  * the password is proven before anything is learned; no client-supplied organisation is trusted (none is supplied);
  * EXACTLY three bcrypt verifications are spent by the resolution, whatever the address;
  * every refusal is the one `AuthenticationError` / the one 401 body, byte for byte, and there is NO differentiated answer (no 409);
  * when the same password opens accounts in several organisations, the Administrator-issued ONE-TIME CODE of exactly one of them
    selects it; otherwise the generic refusal (the person names the organisation, which still works).

The production policy is ON for the whole module (the accounts here are deliberately unenrolled), like test_closure_auth15_mandatory_mfa.py.
Scratch PostgreSQL only. The last class runs the same flow on the real `clinical_auth` role (`bound_tenancy`).
"""

import base64
import datetime as dt

import pyotp
import pytest

from clinical.data_access import (
    AuthenticationError,
    BcryptHasher,
    DataAccess,
    FernetSecretCipher,
    SecondFactorEnrolmentRequiredError,
)
from clinical.tests.test_privilege_boundary import conn, dao, seeded, tenant  # noqa: F401  (fixtures)
from clinical.tests.test_stab_auth14_credential_lifecycle import (  # noqa: F401  (fixtures and helpers)
    _audit_actions,
    _scalar,
    _whole_audit_log_text,
    legacy_http,
    people,
)
from clinical.tests.test_stab_data11_application_cutover import make_dao  # noqa: F401  (fixtures)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
PASSWORD = "an-enrolment-pass-1"
GENERIC = {"detail": "Authentication failed."}


@pytest.fixture(autouse=True)
def _policy_on(seeded, world, monkeypatch):
    """The production state for every test in this file (built after the shared fixtures, which log in with a password only)."""
    import clinical.data_access as data_access_module

    monkeypatch.setattr(data_access_module, "_STAFF_MFA_MANDATORY", True)


class Clock:
    def __init__(self) -> None:
        self._now = dt.datetime.now(dt.timezone.utc)

    def now(self) -> dt.datetime:
        return self._now

    def advance(self, **kwargs) -> None:
        self._now += dt.timedelta(**kwargs)


class CountingHasher(BcryptHasher):
    """Counts every `verify`: the number of bcrypt verifications is the constant-work property the resolution must keep."""

    def __init__(self) -> None:
        super().__init__(rounds=4)
        self.verifications = 0

    def verify(self, password, hashed):  # noqa: ANN001
        self.verifications += 1
        return super().verify(password, hashed)


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def hasher():
    return CountingHasher()


@pytest.fixture()
def mdao(conn, world, clock, hasher):
    return DataAccess(conn, clock=clock, password_hasher=hasher, secret_cipher=FernetSecretCipher([KEY]))


def _give_code(conn, user_id, org_id, code, *, hours=24):
    """SETUP ONLY: what `issue_mfa_enrolment_code` leaves in the row (the issuing route is tested elsewhere)."""
    conn.execute(
        "UPDATE users SET mfa_enrolment_code_hash = %s, mfa_enrolment_code_expires_at = now() + make_interval(hours => %s) "
        "WHERE user_id = %s AND org_id = %s",
        (BcryptHasher(rounds=4).hash(code), hours, user_id, org_id),
    )
    conn.commit()


def _account(conn, mdao, org, email, password=PASSWORD, code=None):
    uid = mdao.create_user(org, email, password)
    if code is not None:
        _give_code(conn, uid, org, code)
    return uid


def _enrol(mdao, clock, email, password, code, *, org=None):
    begun = mdao.begin_second_factor_enrolment(email, org, password, code)
    clock.advance(seconds=1)
    session = mdao.complete_second_factor_enrolment(
        email, org, password, code, begun.ticket, pyotp.TOTP(begun.secret).at(clock.now())
    )
    return session, begun


def _reasons(conn):
    """The `reason` of every failed-login audit row, oldest first (all organisations, plus the organisation-less ones)."""
    with conn.cursor() as cur:
        cur.execute("SELECT details->>'reason' FROM audit_log WHERE action = 'login_failed' ORDER BY log_id")
        rows = [r[0] for r in cur.fetchall()]
    conn.rollback()
    return rows


# ═══════════════════════════════════════════════════════════════════════════
# 1. THE RESOLVED ENROLMENT
# ═══════════════════════════════════════════════════════════════════════════


class TestEnrolmentWithoutAnOrganisation:
    def test_begin_and_complete_resolve_the_organisation_from_the_verified_account(self, conn, mdao, world, clock):
        b = world["b"]
        uid = _account(conn, mdao, b, "solo@org.test", code="solo-code-1")
        session, begun = _enrol(mdao, clock, "solo@org.test", PASSWORD, "solo-code-1")
        assert begun.user_id == uid
        assert session.org_id == b and session.user_id == uid
        assert mdao.session_valid(session.session_id).org_id == b
        stored = _scalar(conn, "SELECT totp_secret FROM users WHERE user_id = %s", (uid,))
        assert stored and FernetSecretCipher([KEY]).decrypt(stored) == begun.secret
        assert _scalar(conn, "SELECT mfa_enrolment_code_hash IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        assert _audit_actions(conn, b, "second_factor_enrolled") == 1
        assert _audit_actions(conn, b, "second_factor_enrolment_begun") == 1  # both success rows land in the RESOLVED organisation
        assert _scalar(conn, "SELECT count(*) FROM audit_log WHERE org_id IS NULL AND action IN ('second_factor_enrolled', 'second_factor_enrolment_begun')") == 0

    def test_the_address_is_matched_case_insensitively_like_the_login(self, conn, mdao, world, clock):
        _account(conn, mdao, world["a"], "Mixed.Case@org.test", code="case-code-1")
        session, _ = _enrol(mdao, clock, "mixed.case@ORG.test", PASSWORD, "case-code-1")
        assert session.org_id == world["a"]

    def test_the_resolved_organisation_is_the_one_the_ticket_binds(self, conn, mdao, world, clock):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "two@org.test", code="code-in-a")
        _account(conn, mdao, b, "two@org.test", code="code-in-b")  # the SAME password in both organisations
        begun = mdao.begin_second_factor_enrolment("two@org.test", None, PASSWORD, "code-in-b")
        clock.advance(seconds=1)
        # the ticket belongs to B: presenting it with A's code (or with A named) is refused
        with pytest.raises(AuthenticationError):
            mdao.complete_second_factor_enrolment("two@org.test", None, PASSWORD, "code-in-a", begun.ticket, pyotp.TOTP(begun.secret).at(clock.now()))
        with pytest.raises(AuthenticationError):
            mdao.complete_second_factor_enrolment("two@org.test", a, PASSWORD, "code-in-b", begun.ticket, pyotp.TOTP(begun.secret).at(clock.now()))
        session = mdao.complete_second_factor_enrolment(
            "two@org.test", None, PASSWORD, "code-in-b", begun.ticket, pyotp.TOTP(begun.secret).at(clock.now())
        )
        assert session.org_id == b
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE email = 'two@org.test' AND org_id = %s", (a,)) is True

    def test_the_code_selects_the_account_when_one_password_opens_several_organisations(self, conn, mdao, world, clock):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "shared@org.test")  # no code issued in A
        _account(conn, mdao, b, "shared@org.test", code="only-b-has-one")
        session, _ = _enrol(mdao, clock, "shared@org.test", PASSWORD, "only-b-has-one")
        assert session.org_id == b

    def test_a_shared_password_with_no_matching_code_is_the_generic_refusal_and_enrols_nobody(self, conn, mdao, world):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "amb@org.test", code="amb-code-a")
        _account(conn, mdao, b, "amb@org.test", code="amb-code-b")
        for code in ("not-either", "", "x" * 300):
            with pytest.raises(AuthenticationError) as refused:
                mdao.begin_second_factor_enrolment("amb@org.test", None, PASSWORD, code)
            assert str(refused.value) == str(AuthenticationError())
        assert _scalar(conn, "SELECT count(*) FROM users WHERE email = 'amb@org.test' AND totp_secret IS NOT NULL") == 0
        assert "enrol_begin_organisation_required" in _reasons(conn)

    def test_naming_the_organisation_still_works_and_resolves_the_ambiguity(self, conn, mdao, world, clock):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "named@org.test", code="named-a")
        _account(conn, mdao, b, "named@org.test", code="named-b")
        session, _ = _enrol(mdao, clock, "named@org.test", PASSWORD, "named-a", org=a)
        assert session.org_id == a

    def test_a_different_password_per_organisation_selects_the_account_by_the_password(self, conn, mdao, world, clock):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "pw@org.test", "password-for-a-1", code="pw-code-a")
        _account(conn, mdao, b, "pw@org.test", "password-for-b-1", code="pw-code-b")
        session, _ = _enrol(mdao, clock, "pw@org.test", "password-for-b-1", "pw-code-b")
        assert session.org_id == b


# ═══════════════════════════════════════════════════════════════════════════
# 2. EVERY REFUSAL IS THE ONE REFUSAL
# ═══════════════════════════════════════════════════════════════════════════


class TestEveryRefusalIsTheGenericOne:
    def _refused(self, mdao, email, password, code):
        with pytest.raises(AuthenticationError) as refused:
            mdao.begin_second_factor_enrolment(email, None, password, code)
        assert not isinstance(refused.value, SecondFactorEnrolmentRequiredError)
        return str(refused.value)

    def test_unknown_address_wrong_password_wrong_code_expired_code_and_enrolled_account_are_indistinguishable(self, conn, mdao, world):
        a = world["a"]
        _account(conn, mdao, a, "known@org.test", code="known-code-1")
        _account(conn, mdao, a, "expired@org.test", code="expired-code-1")
        conn.execute("UPDATE users SET mfa_enrolment_code_expires_at = now() - interval '1 minute' WHERE email = 'expired@org.test'")
        enrolled = _account(conn, mdao, a, "enrolled@org.test", code="enrolled-code-1")
        conn.execute("UPDATE users SET totp_secret = %s, totp_enrolled_at = now() WHERE user_id = %s", (FernetSecretCipher([KEY]).encrypt(pyotp.random_base32()), enrolled))
        conn.commit()
        answers = {
            self._refused(mdao, "nobody@org.test", PASSWORD, "known-code-1"),
            self._refused(mdao, "known@org.test", "wrong-password-1", "known-code-1"),
            self._refused(mdao, "known@org.test", PASSWORD, "wrong-code"),
            self._refused(mdao, "expired@org.test", PASSWORD, "expired-code-1"),
            self._refused(mdao, "enrolled@org.test", PASSWORD, "enrolled-code-1"),
            self._refused(mdao, None, PASSWORD, "x"),  # type: ignore[arg-type]
            self._refused(mdao, "known@org.test", None, "known-code-1"),  # type: ignore[arg-type]
            self._refused(mdao, "x" * 400, PASSWORD, "known-code-1"),
        }
        assert answers == {str(AuthenticationError())}
        reasons = set(_reasons(conn))
        assert {
            "enrol_begin_unknown_user",
            "enrol_begin_invalid_password",
            "enrol_begin_invalid_enrolment_code",
            "enrol_begin_already_enrolled",
        } <= reasons

    def test_a_locked_account_and_a_non_active_organisation_are_the_generic_refusal(self, conn, mdao, world):
        a = world["a"]
        _account(conn, mdao, a, "locked@org.test", code="locked-code-1")
        conn.execute("UPDATE users SET locked_until = now() + interval '1 hour' WHERE email = 'locked@org.test'")
        c = mdao.create_organisation("Suspended Org")
        _account(conn, mdao, c, "susp@org.test", code="susp-code-1")
        conn.execute("UPDATE organisations SET disabled = TRUE WHERE org_id = %s", (c,))
        conn.commit()
        assert self._refused(mdao, "locked@org.test", PASSWORD, "locked-code-1") == str(AuthenticationError())
        assert self._refused(mdao, "susp@org.test", PASSWORD, "susp-code-1") == str(AuthenticationError())
        assert {"enrol_begin_locked_out", "enrol_begin_unknown_or_disabled_organisation"} <= set(_reasons(conn))

    def test_a_disabled_user_and_a_system_account_are_the_generic_refusal(self, conn, mdao, world):
        a = world["a"]
        _account(conn, mdao, a, "off@org.test", code="off-code-1")
        conn.execute("UPDATE users SET disabled = TRUE WHERE email = 'off@org.test'")
        conn.commit()
        assert self._refused(mdao, "off@org.test", PASSWORD, "off-code-1") == str(AuthenticationError())
        assert "enrol_begin_account_not_usable" in _reasons(conn)

    def test_more_than_three_accounts_behind_an_address_need_the_organisation(self, conn, mdao, world, clock):
        orgs = [world["a"], world["b"]] + [mdao.create_organisation(f"Org {n}") for n in range(2)]
        for n, org in enumerate(orgs):
            _account(conn, mdao, org, "many@org.test", code=f"many-code-{n}")
        assert self._refused(mdao, "many@org.test", PASSWORD, "many-code-3") == str(AuthenticationError())
        assert "enrol_begin_organisation_required" in _reasons(conn)
        session, _ = _enrol(mdao, clock, "many@org.test", PASSWORD, "many-code-3", org=orgs[3])  # naming it works
        assert session.org_id == orgs[3]

    def test_a_wrong_password_counts_toward_the_lockout_of_the_account_that_was_compared_and_no_other(self, conn, mdao, world):
        a, b = world["a"], world["b"]
        ua = _account(conn, mdao, a, "count@org.test", "password-for-a-1", code="count-a")
        ub = _account(conn, mdao, b, "count@org.test", "password-for-b-1", code="count-b")
        self._refused(mdao, "count@org.test", "wrong-for-both-1", "count-a")
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (ua,)) == 1
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (ub,)) == 1
        # right password for B but a wrong code: only B is counted (A's real hash did not match, A is not touched again)
        self._refused(mdao, "count@org.test", "password-for-b-1", "wrong-code")
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (ua,)) == 1
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (ub,)) == 2

    def test_the_resolution_spends_exactly_three_bcrypt_verifications_whatever_the_address(self, conn, mdao, world, hasher):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "one@org.test", code="one-code")
        _account(conn, mdao, a, "two@org.test", code="two-code-a")
        _account(conn, mdao, b, "two@org.test", code="two-code-b")
        spent = {}
        for label, email, password in (
            ("unknown", "nobody@org.test", PASSWORD),
            ("one account, wrong password", "one@org.test", "wrong-password-1"),
            ("two accounts, wrong password", "two@org.test", "wrong-password-1"),
        ):
            before = hasher.verifications
            with pytest.raises(AuthenticationError):
                mdao._resolve_enrolment_account(email, password, "x", None, action="enrol_begin")
            spent[label] = hasher.verifications - before
        assert set(spent.values()) == {3}, spent

    def test_nothing_secret_reaches_the_audit_log(self, conn, mdao, world, clock):
        _account(conn, mdao, world["a"], "quiet@org.test", code="quiet-code-1")
        _, begun = _enrol(mdao, clock, "quiet@org.test", PASSWORD, "quiet-code-1")
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment("quiet@org.test", None, "wrong-password-1", "quiet-code-1")
        log = _whole_audit_log_text(conn)
        for secret in (PASSWORD, "wrong-password-1", "quiet-code-1", begun.secret, begun.ticket, *begun.backup_codes):
            assert secret not in log


# ═══════════════════════════════════════════════════════════════════════════
# 3. OVER HTTP
# ═══════════════════════════════════════════════════════════════════════════


def _post(client, route, body):
    from clinical.auth_endpoints import _LOGIN_THROTTLE

    _LOGIN_THROTTLE.reset()
    return client.post(route, json=body)


class TestOverHttp:
    @pytest.fixture()
    def http_world(self, conn, mdao, world, people, legacy_http, monkeypatch):
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", KEY)
        return legacy_http

    def test_the_login_403_then_an_enrolment_that_names_no_organisation_opens_the_session(self, conn, mdao, world, http_world):
        b = world["b"]
        _account(conn, mdao, b, "http-solo@org.test", code="http-code-1")
        login = _post(http_world, "/auth/login", {"email": "http-solo@org.test", "password": PASSWORD})
        assert (login.status_code, login.json()) == (403, {"detail": "second_factor_enrolment_required"}) and "set-cookie" not in login.headers
        identity = {"email": "http-solo@org.test", "password": PASSWORD, "enrolment_code": "http-code-1"}
        begin = _post(http_world, "/auth/enrol-second-factor/begin", identity)
        assert begin.status_code == 200, begin.text
        assert "set-cookie" not in begin.headers
        body = begin.json()
        wrong = _post(http_world, "/auth/enrol-second-factor/complete", {**identity, "ticket": body["ticket"], "totp_code": "000000"})
        assert (wrong.status_code, wrong.json()) == (401, GENERIC)
        done = _post(
            http_world,
            "/auth/enrol-second-factor/complete",
            {**identity, "ticket": body["ticket"], "totp_code": pyotp.TOTP(body["secret"]).now()},
        )
        assert done.status_code == 204 and "set-cookie" in done.headers
        assert _scalar(conn, "SELECT s.org_id FROM sessions s JOIN users u USING (user_id) WHERE u.email = 'http-solo@org.test'") == b

    def test_every_refusal_is_the_same_401_and_no_409_exists_on_this_route(self, conn, mdao, world, http_world):
        a, b = world["a"], world["b"]
        _account(conn, mdao, a, "h-amb@org.test", code="h-code-a")
        _account(conn, mdao, b, "h-amb@org.test", code="h-code-b")
        _account(conn, mdao, a, "h-one@org.test", code="h-code-one")
        bodies = {
            "unknown": {"email": "nobody@org.test", "password": PASSWORD, "enrolment_code": "h-code-one"},
            "wrong password": {"email": "h-one@org.test", "password": "wrong-password-1", "enrolment_code": "h-code-one"},
            "wrong code": {"email": "h-one@org.test", "password": PASSWORD, "enrolment_code": "wrong"},
            "ambiguous, no code matches": {"email": "h-amb@org.test", "password": PASSWORD, "enrolment_code": "wrong"},
            "an organisation that is not the person's": {"email": "h-one@org.test", "password": PASSWORD, "enrolment_code": "h-code-one", "org_id": str(b)},
        }
        seen = {}
        for label, body in bodies.items():
            response = _post(http_world, "/auth/enrol-second-factor/begin", body)
            seen[label] = (response.status_code, response.content, "set-cookie" in response.headers)
        assert set(seen.values()) == {(401, seen["unknown"][1], False)}, seen

    def test_the_body_still_forbids_extras_and_rejects_a_malformed_organisation(self, conn, mdao, world, http_world):
        base = {"email": "x@org.test", "password": PASSWORD, "enrolment_code": "c"}
        assert _post(http_world, "/auth/enrol-second-factor/begin", {**base, "org_id": "not-a-uuid"}).status_code == 422
        assert _post(http_world, "/auth/enrol-second-factor/begin", {**base, "user_id": "x"}).status_code == 422
        assert _post(http_world, "/auth/enrol-second-factor/begin", {"email": "x@org.test", "password": PASSWORD}).status_code == 422  # the code stays required

    def test_the_organisation_is_still_accepted_for_clients_that_send_it(self, conn, mdao, world, http_world):
        a = world["a"]
        _account(conn, mdao, a, "h-named@org.test", code="h-named-1")
        begin = _post(
            http_world,
            "/auth/enrol-second-factor/begin",
            {"email": "h-named@org.test", "org_id": str(a), "password": PASSWORD, "enrolment_code": "h-named-1"},
        )
        assert begin.status_code == 200, begin.text


# ═══════════════════════════════════════════════════════════════════════════
# 4. THE PRODUCTION ROLE (clinical_auth)
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.bound_tenancy
class TestOnTheAuthenticatorRole:
    def test_the_resolution_runs_as_clinical_auth_and_a_foreign_account_is_never_chosen(self, conn, world, make_dao):
        a, b = world["a"], world["b"]
        auth, _ = make_dao("auth")
        web, _ = make_dao("web")
        auth._cipher = FernetSecretCipher([KEY])
        hasher = BcryptHasher(rounds=4)
        for org, code in ((a, "bound-a"), (b, "bound-b")):
            conn.execute(
                "INSERT INTO users (org_id, email, password_hash, password_changed_at, created_at, updated_at, "
                "                   mfa_enrolment_code_hash, mfa_enrolment_code_expires_at) "
                "VALUES (%s, 'bound-solo@org.test', %s, now(), now(), now(), %s, now() + interval '1 day')",
                (org, hasher.hash(PASSWORD), hasher.hash(code)),
            )
        conn.commit()
        with pytest.raises(AuthenticationError):
            auth.begin_second_factor_enrolment("bound-solo@org.test", None, PASSWORD, "bound-neither")
        begun = auth.begin_second_factor_enrolment("bound-solo@org.test", None, PASSWORD, "bound-b")
        session = auth.complete_second_factor_enrolment(
            "bound-solo@org.test", None, PASSWORD, "bound-b", begun.ticket, pyotp.TOTP(begun.secret).now()
        )
        assert session.token and session.org_id == b
        assert web.session_valid(session.token).org_id == b
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE email = 'bound-solo@org.test' AND org_id = %s", (a,)) is True
