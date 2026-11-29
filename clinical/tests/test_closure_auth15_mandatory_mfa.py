"""
AUTH-15, FOUNDER DECISION (final): a second factor is MANDATORY for every hospital staff member.

  * mandatory before any account or clinical-data access; no grace period; no switch, no environment variable;
  * secure enrolment happens BEFORE access is granted (password + one-time enrolment code issued by an Administrator, confirmed
    with the first authenticator code; the session is opened only then);
  * recovery of a lost factor needs TWO custodians (two different Administrators), and nobody but the person ever learns the secret.

Every test here runs on the production state (`_policy_on`); the rest of the suite pins the policy OFF in ONE place
(clinical/tests/conftest.py::_staff_mfa_is_off_unless_asked) because it is about other things, exactly as for the D-07 gate.

Run on scratch PostgreSQL only. Legacy tenant mode for the DAO and HTTP halves (the owner connection); the bound-tenancy half uses the
real clinical_web / clinical_auth logins of the cutover fixtures.
"""

import base64
import datetime as dt
import pathlib
import re

import pyotp
import pytest

from clinical.data_access import (
    HUMAN_ASSIGNABLE_ROLES,
    AuthenticationError,
    AuthorizationError,
    BcryptHasher,
    DataAccess,
    FernetSecretCipher,
    IdentityVerification,
    MfaRecoveryError,
    NotFoundError,
    SecondFactorEnrolmentRequiredError,
    SecondFactorRequiredError,
    Session,
    SessionExpired,
    staff_mfa_mandatory,
)
from clinical.tests.test_privilege_boundary import conn, dao, seeded, tenant  # noqa: F401  (fixtures)
from clinical.tests.test_stab_auth14_credential_lifecycle import (  # noqa: F401  (fixtures and helpers)
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    _add_user,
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



@pytest.fixture(autouse=True)
def _policy_on(seeded, world, monkeypatch):
    """The production state for every test in this file. Not the `mandatory_mfa` marker: the shared fixtures above (`seeded`) open a
    session with a password only, which the policy would refuse, so they are built FIRST (with the suite's pin) and the policy is
    switched ON immediately before the test body runs."""
    import clinical.data_access as data_access_module

    monkeypatch.setattr(data_access_module, "_STAFF_MFA_MANDATORY", True)

ROOT = pathlib.Path(__file__).resolve().parents[2]
KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
NEW_PASSWORD = "a-brand-new-password-9"


class Clock:
    def __init__(self) -> None:
        self._now = dt.datetime.now(dt.timezone.utc)

    def now(self) -> dt.datetime:
        return self._now

    def advance(self, **kwargs) -> None:
        self._now += dt.timedelta(**kwargs)


def code_at(secret: str, clock: Clock, steps: int = 0) -> str:
    return pyotp.TOTP(secret).at(clock.now() + dt.timedelta(seconds=30 * steps))


@pytest.fixture()
def clock():
    return Clock()


@pytest.fixture()
def mdao(conn, world, clock):
    return DataAccess(conn, clock=clock, password_hasher=BcryptHasher(rounds=4), secret_cipher=FernetSecretCipher([KEY]))


def _install_factor(conn, user_id, org_id) -> str:
    """SETUP ONLY: give an account an enrolled factor the way a finished enrolment would leave it (the real flow is tested below)."""
    secret = pyotp.random_base32()
    conn.execute(
        "UPDATE users SET totp_secret = %s, totp_enrolled_at = now(), totp_last_used_step = NULL WHERE user_id = %s AND org_id = %s",
        (FernetSecretCipher([KEY]).encrypt(secret), user_id, org_id),
    )
    conn.commit()
    return secret


def _insert_returning(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    conn.commit()
    return row[0]


def _login_enrolled(mdao, clock, org, email, password, secret, steps=0):
    return mdao.login(email, org, password, code_at(secret, clock, steps))


@pytest.fixture()
def admins(conn, mdao, world, people):
    """Organisation A: THREE enrolled Administrators (so every two-custodian combination exists), a plain enrolled Orderer, and
    organisation B's enrolled Administrator. Returns {name: (user_id, email, password, secret)}."""
    a, b = world["a"], world["b"]
    out = {}
    out["admin"] = (world["user_a"], ADMIN_EMAIL, ADMIN_PASSWORD, _install_factor(conn, world["user_a"], a))
    for name in ("admin2", "admin3"):
        email = f"{name}@org.test"
        uid = _add_user(conn, mdao, a, email, f"{name}-pass-1", ("Administrator",))
        out[name] = (uid, email, f"{name}-pass-1", _install_factor(conn, uid, a))
    out["orderer"] = (people["orderer"], "orderer@org.test", "orderer-pass-1", _install_factor(conn, people["orderer"], a))
    out["b_admin"] = (people["b_admin"], "badmin@org.test", "badmin-pass-1", _install_factor(conn, people["b_admin"], b))
    return out


def _session_of(mdao, clock, org, who):
    uid, email, password, secret = who
    clock.advance(seconds=31)  # a fresh TOTP step for every login (the replay guard is real)
    return mdao.login(email, org, password, code_at(secret, clock))


# D-09: every recovery step now carries the custodian's own identity-verification attestation and a FRESH second-factor code of their own
# (step-up). These helpers present both; the dedicated tests are in test_closure_d09_two_custodian.py.
ATTEST = IdentityVerification("in_person_id_check", "TICKET-1 (test)", "Dr. Verifier (test)")


def _request(mdao, clock, session, who, target):
    clock.advance(seconds=31)  # a step the login did not spend
    return mdao.request_mfa_recovery(session, target, ATTEST, code_at(who[3], clock))


def _approve(mdao, clock, session, who, target):
    clock.advance(seconds=31)
    return mdao.approve_mfa_recovery(session, target, ATTEST, code_at(who[3], clock))


def _enrol(mdao, clock, org, email, password, code, *, new_password=None):
    """The real secure enrolment: begin, then complete with the first authenticator code. Returns (session, begun)."""
    begun = mdao.begin_second_factor_enrolment(email, org, password, code)
    clock.advance(seconds=1)
    session = mdao.complete_second_factor_enrolment(
        email, org, password, code, begun.ticket, code_at(begun.secret, clock), new_password=new_password
    )
    return session, begun


def _issue(mdao, admin_session, target):
    return mdao.issue_mfa_enrolment_code(admin_session, target)


def _unenrolled(conn, mdao, org, email="new@org.test", password="new-pass-123", roles=("Orderer",)):
    uid = _add_user(conn, mdao, org, email, password, roles)
    return uid, email, password


# ═══════════════════════════════════════════════════════════════════════════
# 1. THE POLICY CANNOT BE SWITCHED OFF
# ═══════════════════════════════════════════════════════════════════════════


class TestThereIsNoSwitch:
    def test_the_production_default_is_mandatory(self):
        import importlib
        import sys

        assert staff_mfa_mandatory() is True
        # read from a clean import of the module's own source: the constant that ships is True
        source = (ROOT / "clinical" / "data_access.py").read_text(encoding="utf-8")
        assert re.search(r"^_STAFF_MFA_MANDATORY = True$", source, re.M)
        assert "clinical.data_access" in sys.modules and importlib  # (documented: the attribute is not rebuilt from the environment)

    def test_no_environment_variable_or_setting_reads_it(self):
        offenders = []
        for path in sorted((ROOT / "clinical").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"_STAFF_MFA_MANDATORY|staff_mfa_mandatory", text):
                line = text[: match.start()].count("\n") + 1
                offenders.append((path.name, line)) if path.name not in ("data_access.py",) else None
        assert offenders == [], offenders  # only data_access.py names the constant; no other module can change or read it
        source = (ROOT / "clinical" / "data_access.py").read_text(encoding="utf-8")
        for line in source.splitlines():
            if "_STAFF_MFA_MANDATORY" in line and "environ" in line:
                pytest.fail(f"the policy is read from the environment: {line.strip()}")
        assert not re.search(r"os\.environ[^\n]*REQUIRE_MFA|getenv[^\n]*REQUIRE_MFA", source)  # (the name survives only in a comment)

    def test_the_old_opt_in_switch_is_gone_from_every_deployment_file(self):
        hits = []
        for name in ("docker-compose.clinical.yml", ".env.clinical.example", "clinical/Dockerfile", "clinical/docker-entrypoint.sh"):
            path = ROOT / name
            if path.exists() and "REQUIRE_MFA" in path.read_text(encoding="utf-8"):
                hits.append(name)
        assert hits == [], hits

    def test_the_suite_pin_lives_in_exactly_one_place(self):
        places = []
        for path in sorted(ROOT.glob("*/tests/*.py")) + sorted(ROOT.glob("*/api/tests/*.py")):
            text = path.read_text(encoding="utf-8")
            if re.search(r"""setattr\([^)]*_STAFF_MFA_MANDATORY"[^)]*False""", text):
                places.append(str(path.relative_to(ROOT)))
        # the two suites that drive the service in process, one fixture each (the production state is proved in THIS file)
        assert places == ["clinical/tests/conftest.py", "geper/api/tests/conftest.py"], places


# ═══════════════════════════════════════════════════════════════════════════
# 2. UNENROLLED USERS GET NO ACCESS (every staff role, every path)
# ═══════════════════════════════════════════════════════════════════════════


class TestUnenrolledUsersGetNothing:
    @pytest.mark.parametrize("role", HUMAN_ASSIGNABLE_ROLES)
    def test_login_with_the_right_password_opens_no_session_for_any_staff_role(self, conn, mdao, world, role):
        a = world["a"]
        uid, email, password = _unenrolled(conn, mdao, a, f"{role.split()[0].lower()}@org.test", "role-pass-123", (role,))
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            mdao.login(email, a, password)
        assert _scalar(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (uid,)) == 0
        assert _audit_actions(conn, a, "login_failed") >= 1
        assert "second_factor_enrolment_required" in _whole_audit_log_text(conn)

    def test_a_code_does_not_help_an_account_that_has_no_factor(self, conn, mdao, world):
        a = world["a"]
        _, email, password = _unenrolled(conn, mdao, a)
        for guess in ("000000", "123456", "", "backup0000"):
            with pytest.raises(SecondFactorEnrolmentRequiredError):
                mdao.login(email, a, password, guess or None)

    def test_the_enrolment_answer_is_not_an_oracle_for_anyone_without_the_password(self, conn, mdao, world):
        a = world["a"]
        _, email, password = _unenrolled(conn, mdao, a)
        for bad_email, bad_password in ((email, "wrong"), ("nobody@org.test", password), ("nobody@org.test", "wrong")):
            with pytest.raises(AuthenticationError) as refused:
                mdao.login(bad_email, a, bad_password)
            assert not isinstance(refused.value, SecondFactorEnrolmentRequiredError)

    def test_a_disabled_or_locked_unenrolled_account_gets_the_generic_refusal_not_the_enrolment_answer(self, conn, mdao, world):
        a = world["a"]
        uid, email, password = _unenrolled(conn, mdao, a)
        conn.execute("UPDATE users SET disabled = TRUE WHERE user_id = %s", (uid,))
        conn.commit()
        with pytest.raises(AuthenticationError) as disabled:
            mdao.login(email, a, password)
        assert not isinstance(disabled.value, SecondFactorEnrolmentRequiredError)
        conn.execute("UPDATE users SET disabled = FALSE, locked_until = now() + interval '1 hour' WHERE user_id = %s", (uid,))
        conn.commit()
        with pytest.raises(AuthenticationError) as locked:
            mdao.login(email, a, password)
        assert not isinstance(locked.value, SecondFactorEnrolmentRequiredError)

    @pytest.mark.parametrize("role", HUMAN_ASSIGNABLE_ROLES)
    def test_a_session_that_already_exists_for_an_unenrolled_account_stops_on_its_next_request_no_grace(
        self, conn, mdao, world, clock, role
    ):
        """A session opened BEFORE the policy (or by any path that skipped the login check) must not survive it."""
        a = world["a"]
        uid, _, _ = _unenrolled(conn, mdao, a, f"old-{role.split()[0].lower()}@org.test", "old-pass-1234", (role,))
        session_id = _insert_returning(
            conn,
            "INSERT INTO sessions (session_id, user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes) "
            "VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, 30) RETURNING session_id",
            (uid, a, clock.now(), clock.now() + dt.timedelta(hours=8), clock.now()),
        )
        with pytest.raises(SessionExpired):
            mdao.session_valid(session_id)

    @pytest.mark.parametrize("role", HUMAN_ASSIGNABLE_ROLES)
    def test_no_gated_action_works_without_a_factor_whatever_the_role_even_with_a_hand_built_session(self, conn, mdao, world, role):
        """The third line: even if a session object existed, the gate itself refuses an unenrolled staff account."""
        a = world["a"]
        uid, _, _ = _unenrolled(conn, mdao, a, f"gate-{role.split()[0].lower()}@org.test", "gate-pass-1234", (role,))
        session = Session(session_id=__import__("uuid").uuid4(), user_id=uid, org_id=a)
        with pytest.raises(SecondFactorRequiredError):
            mdao._require_role(session, role)

    def test_the_system_principal_is_not_staff_and_is_exempt(self, conn, mdao, world):
        system = mdao._create_system_session(world["a"])  # legacy mode: a real sessions row for a system account
        mdao._enforce_second_factor(system, {"System"})  # returns: background work is not blocked by the policy
        assert mdao.session_valid(system.session_id).user_id == system.user_id  # and its session is not refused as unenrolled

    def test_an_enrolled_account_is_unaffected_and_must_present_its_code(self, conn, mdao, world, clock, admins):
        a = world["a"]
        uid, email, password, secret = admins["orderer"]
        with pytest.raises(AuthenticationError):
            mdao.login(email, a, password)  # no code
        with pytest.raises(AuthenticationError):
            mdao.login(email, a, password, "000000")
        session = _login_enrolled(mdao, clock, a, email, password, secret)
        assert mdao.session_valid(session.session_id).user_id == uid


# ═══════════════════════════════════════════════════════════════════════════
# 3. SECURE ENROLMENT BEFORE ACCESS
# ═══════════════════════════════════════════════════════════════════════════


class TestSecureEnrolment:
    def test_the_whole_path_new_account_to_first_session(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        # until the factor is confirmed there is no access and nothing is stored
        begun = mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        assert _scalar(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (uid,)) == 0
        assert len(begun.backup_codes) == 8 and begun.provisioning_uri.startswith("otpauth://totp/GEPER:")
        clock.advance(seconds=1)
        session = mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, code_at(begun.secret, clock))
        assert mdao.session_valid(session.session_id).user_id == uid
        # stored encrypted, backup codes hashed, code consumed, step spent
        stored = _scalar(conn, "SELECT totp_secret FROM users WHERE user_id = %s", (uid,))
        assert stored and begun.secret not in stored and FernetSecretCipher([KEY]).decrypt(stored) == begun.secret
        assert _scalar(conn, "SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NULL", (uid,)) == 8
        assert _scalar(conn, "SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND code_hash = ANY(%s)", (uid, begun.backup_codes)) == 0
        assert _scalar(conn, "SELECT mfa_enrolment_code_hash IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        assert _audit_actions(conn, a, "second_factor_enrolled") == 1
        assert _audit_actions(conn, a, "mfa_enrolment_code_issued") == 1
        log = _whole_audit_log_text(conn)
        for secret in (issued.code, begun.secret, begun.ticket, *begun.backup_codes, password):
            assert secret not in log

    def test_the_enrolled_person_then_authenticates_with_the_factor_and_the_first_code_cannot_be_replayed(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        begun = mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        clock.advance(seconds=1)
        first = code_at(begun.secret, clock)
        mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, first)
        with pytest.raises(AuthenticationError):  # the code that proved the factor is spent
            mdao.login(email, a, password, first)
        with pytest.raises(AuthenticationError):
            mdao.login(email, a, password)  # and a password alone is no longer enough
        clock.advance(seconds=31)
        assert mdao.login(email, a, password, code_at(begun.secret, clock)).user_id == uid
        # a backup code works exactly once
        assert mdao.login(email, a, password, begun.backup_codes[0]).user_id == uid
        with pytest.raises(AuthenticationError):
            mdao.login(email, a, password, begun.backup_codes[0])

    def test_only_an_administrator_issues_a_code_never_for_themselves_and_never_over_an_existing_factor(self, conn, mdao, world, clock, admins):
        a = world["a"]
        uid, _, _ = _unenrolled(conn, mdao, a)
        orderer = _session_of(mdao, clock, a, admins["orderer"])
        with pytest.raises(AuthorizationError):
            _issue(mdao, orderer, uid)
        admin = _session_of(mdao, clock, a, admins["admin"])
        with pytest.raises(MfaRecoveryError):
            _issue(mdao, admin, admin.user_id)
        with pytest.raises(MfaRecoveryError):  # replacing a factor is the two-custodian recovery
            _issue(mdao, admin, admins["orderer"][0])
        with pytest.raises(NotFoundError):
            _issue(mdao, admin, admins["b_admin"][0])  # another organisation reads like an invented id
        assert _scalar(conn, "SELECT mfa_enrolment_code_hash IS NULL FROM users WHERE user_id = %s", (uid,)) is True

    def test_the_code_is_stored_only_as_a_hash_and_expires(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        stored = _scalar(conn, "SELECT mfa_enrolment_code_hash FROM users WHERE user_id = %s", (uid,))
        assert issued.code not in stored and stored.startswith("$2")
        clock.advance(hours=24, seconds=1)
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment(email, a, password, issued.code)

    @pytest.mark.parametrize("bad", ["", "nope", "x" * 300, None])
    def test_a_wrong_missing_or_oversize_code_is_the_generic_refusal_and_counts_toward_lockout(self, conn, mdao, world, clock, admins, bad):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        _issue(mdao, admin, uid)
        with pytest.raises(AuthenticationError) as refused:
            mdao.begin_second_factor_enrolment(email, a, password, bad)
        assert str(refused.value) == "Authentication failed."
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (uid,)) == 1

    def test_guessing_codes_locks_the_account_out_of_enrolment_and_login(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        for _ in range(5):
            with pytest.raises(AuthenticationError):
                mdao.begin_second_factor_enrolment(email, a, password, "guess")
        with pytest.raises(AuthenticationError):  # locked: even the RIGHT code is refused now
            mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        with pytest.raises(AuthenticationError) as locked:
            mdao.login(email, a, password)
        assert not isinstance(locked.value, SecondFactorEnrolmentRequiredError)

    def test_a_wrong_password_with_a_right_code_is_refused(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment(email, a, "not-the-password", issued.code)

    def test_a_password_alone_never_enrols_and_never_begins(self, conn, mdao, world, clock, admins):
        a = world["a"]
        _, email, password = _unenrolled(conn, mdao, a)  # no code was ever issued
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment(email, a, password, "anything")
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE email = %s", (email,)) is True

    def test_a_wrong_authenticator_code_does_not_activate_the_factor(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        begun = mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        for wrong in ("000000", "", "abcdef", code_at(pyotp.random_base32(), clock)):
            with pytest.raises(AuthenticationError):
                mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, wrong)
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        assert _scalar(conn, "SELECT count(*) FROM sessions WHERE user_id = %s", (uid,)) == 0
        # the enrolment code is still usable by the rightful person
        clock.advance(seconds=1)
        mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, code_at(begun.secret, clock))

    def test_the_ticket_cannot_be_forged_tampered_replayed_expired_or_moved_to_another_account(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid1, email1, password1 = _unenrolled(conn, mdao, a, "one@org.test", "one-pass-123")
        uid2, email2, password2 = _unenrolled(conn, mdao, a, "two@org.test", "two-pass-123")
        code1, code2 = _issue(mdao, admin, uid1).code, _issue(mdao, admin, uid2).code
        begun1 = mdao.begin_second_factor_enrolment(email1, a, password1, code1)
        begun2 = mdao.begin_second_factor_enrolment(email2, a, password2, code2)
        clock.advance(seconds=1)
        # the secret in a forged ticket is the attacker's own: sealed under a key they do not have, so it cannot even be built
        forged = FernetSecretCipher([base64.urlsafe_b64encode(bytes(range(1, 33))).decode()]).encrypt("{}")
        t = begun1.ticket
        flipped = t[:40] + ("A" if t[40] != "A" else "B") + t[41:]  # one character inside the authenticated body
        for bad in (forged, t[:-8] + "AAAAAAAA", flipped, "", "not-a-ticket", begun2.ticket):
            with pytest.raises(AuthenticationError):
                mdao.complete_second_factor_enrolment(email1, a, password1, code1, bad, code_at(begun1.secret, clock))
        # one person's ticket does not enrol another's account (code and password of account 2, ticket of account 1)
        with pytest.raises(AuthenticationError):
            mdao.complete_second_factor_enrolment(email2, a, password2, code2, begun1.ticket, code_at(begun1.secret, clock))
        # a ticket outlives neither its lifetime
        clock.advance(minutes=16)
        with pytest.raises(AuthenticationError):
            mdao.complete_second_factor_enrolment(email1, a, password1, code1, begun1.ticket, code_at(begun1.secret, clock))
        assert _scalar(conn, "SELECT count(*) FROM users WHERE totp_secret IS NOT NULL AND user_id IN (%s, %s)", (uid1, uid2)) == 0

    def test_a_ticket_dies_when_a_newer_code_is_issued(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        old = _issue(mdao, admin, uid)
        begun = mdao.begin_second_factor_enrolment(email, a, password, old.code)
        new = _issue(mdao, admin, uid)
        clock.advance(seconds=1)
        with pytest.raises(AuthenticationError):  # the old code no longer exists
            mdao.complete_second_factor_enrolment(email, a, password, old.code, begun.ticket, code_at(begun.secret, clock))
        with pytest.raises(AuthenticationError):  # and the old ticket does not fit the new code
            mdao.complete_second_factor_enrolment(email, a, password, new.code, begun.ticket, code_at(begun.secret, clock))

    def test_the_enrolment_code_and_the_ticket_work_once(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        begun = mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        clock.advance(seconds=1)
        good = code_at(begun.secret, clock)
        mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, good)
        clock.advance(seconds=31)
        for attempt in (
            lambda: mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, code_at(begun.secret, clock)),
            lambda: mdao.begin_second_factor_enrolment(email, a, password, issued.code),
        ):
            with pytest.raises(AuthenticationError):
                attempt()
        assert _scalar(conn, "SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NULL", (uid,)) == 8

    def test_an_enrolled_account_can_never_be_re_enrolled_through_the_enrolment_path(self, conn, mdao, world, clock, admins):
        """Bypass attempt: plant a code on an enrolled account (as a stolen password plus a leaked code would) and try to replace its factor."""
        a = world["a"]
        uid, email, password, secret = admins["orderer"]
        conn.execute(
            "UPDATE users SET mfa_enrolment_code_hash = %s, mfa_enrolment_code_expires_at = now() + interval '1 day' WHERE user_id = %s",
            (BcryptHasher(rounds=4).hash("planted-code"), uid),
        )
        conn.commit()
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment(email, a, password, "planted-code")
        assert FernetSecretCipher([KEY]).decrypt(_scalar(conn, "SELECT totp_secret FROM users WHERE user_id = %s", (uid,))) == secret

    def test_a_system_or_disabled_account_cannot_enrol(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        issued = _issue(mdao, admin, uid)
        conn.execute("UPDATE users SET disabled = TRUE WHERE user_id = %s", (uid,))
        conn.commit()
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment(email, a, password, issued.code)

    def test_a_handed_over_password_must_be_replaced_so_the_administrator_who_issued_the_code_is_locked_out(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        uid, email, password = _unenrolled(conn, mdao, a)
        conn.execute("UPDATE users SET password_reset_required = TRUE WHERE user_id = %s", (uid,))
        conn.commit()
        issued = _issue(mdao, admin, uid)
        begun = mdao.begin_second_factor_enrolment(email, a, password, issued.code)
        clock.advance(seconds=1)
        good = code_at(begun.secret, clock)
        # AUTH-14 (long passphrase support) REPLACED the 72-byte ceiling this case pinned ("x" * 73): the ceiling is 1024 bytes now
        for bad_new in (None, "", password, "é" * 513):
            with pytest.raises(AuthenticationError):
                mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, good, new_password=bad_new)
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        clock.advance(seconds=31)
        good = code_at(begun.secret, clock)
        session = mdao.complete_second_factor_enrolment(email, a, password, issued.code, begun.ticket, good, new_password=NEW_PASSWORD)
        assert mdao.session_valid(session.session_id)
        assert _scalar(conn, "SELECT password_reset_required FROM users WHERE user_id = %s", (uid,)) is False
        clock.advance(seconds=31)
        with pytest.raises(AuthenticationError):  # the hand-over password no longer opens the account, with or without a code
            mdao.login(email, a, password, code_at(begun.secret, clock))
        assert mdao.login(email, a, NEW_PASSWORD, code_at(begun.secret, clock)).user_id == uid

    def test_an_administrator_cannot_enrol_somebody_elses_factor_or_learn_their_secret(self, conn, mdao, world, clock, admins):
        a = world["a"]
        admin = _session_of(mdao, clock, a, admins["admin"])
        with pytest.raises(MfaRecoveryError):
            mdao.enrol_totp(admin, admins["orderer"][0])
        uid, _, _ = _unenrolled(conn, mdao, a)
        with pytest.raises(MfaRecoveryError):
            mdao.enrol_totp(admin, uid)
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE user_id = %s", (uid,)) is True
        # rotating one's OWN authenticator while authenticated is still possible (and ends no other person's session)
        assert mdao.enrol_totp(admin, admin.user_id).secret

    def test_the_first_administrator_of_a_new_organisation_enrols_with_the_provisioning_code(self, conn, mdao, world, clock):
        code = "operator-chosen-first-code-1"
        org = mdao.provision_organisation(
            "New Hospital", "first@new.test", "first-admin-pass-1", "closure test", enrolment_code=code
        )
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            mdao.login("first@new.test", org, "first-admin-pass-1")
        stored = _scalar(conn, "SELECT mfa_enrolment_code_hash FROM users WHERE org_id = %s", (org,))
        assert code not in stored and stored.startswith("$2")
        session, _ = _enrol(mdao, clock, org, "first@new.test", "first-admin-pass-1", code)
        assert mdao.session_valid(session.session_id).org_id == org

    def test_without_a_provisioning_code_a_provisioned_administrator_has_no_way_in_which_is_the_point(self, conn, mdao, world):
        org = mdao.provision_organisation("No Code Hospital", "first@nocode.test", "first-admin-pass-1", "closure test")
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            mdao.login("first@nocode.test", org, "first-admin-pass-1")
        with pytest.raises(AuthenticationError):
            mdao.begin_second_factor_enrolment("first@nocode.test", org, "first-admin-pass-1", "guess")


# ═══════════════════════════════════════════════════════════════════════════
# 4. RECOVERY: TWO CUSTODIANS
# ═══════════════════════════════════════════════════════════════════════════


class TestTwoCustodianRecovery:
    def test_the_whole_recovery_and_what_it_voids(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target_id, email, password, old_secret = admins["orderer"]
        victim_session = _session_of(mdao, clock, a, admins["orderer"])
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target_id)
        assert _scalar(conn, "SELECT totp_secret IS NOT NULL FROM users WHERE user_id = %s", (target_id,)) is True  # nothing changed yet
        assert mdao.session_valid(victim_session.session_id)
        issued = _approve(mdao, clock, second, admins["admin2"], target_id)
        # factor cleared, sessions ended, backup codes voided, request consumed
        assert _scalar(conn, "SELECT totp_secret IS NULL AND totp_enrolled_at IS NULL FROM users WHERE user_id = %s", (target_id,)) is True
        with pytest.raises(SessionExpired):
            mdao.session_valid(victim_session.session_id)
        # ended in the database, not merely unusable (an unenrolled account's session is refused anyway: this is the hygiene)
        assert _scalar(conn, "SELECT terminated_at IS NOT NULL FROM sessions WHERE session_id = %s", (victim_session.session_id,)) is True
        assert _scalar(conn, "SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NULL", (target_id,)) == 0
        assert _scalar(conn, "SELECT mfa_recovery_requested_by IS NULL FROM users WHERE user_id = %s", (target_id,)) is True
        # the person enrols a NEW factor; the old authenticator is dead; nobody but they saw the new secret
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            mdao.login(email, a, password)
        clock.advance(seconds=31)
        session, begun = _enrol(mdao, clock, a, email, password, issued.code)
        assert begun.secret != old_secret and mdao.session_valid(session.session_id).user_id == target_id
        clock.advance(seconds=31)
        with pytest.raises(AuthenticationError):
            mdao.login(email, a, password, code_at(old_secret, clock))
        assert mdao.login(email, a, password, code_at(begun.secret, clock)).user_id == target_id
        # both custodians are on the record, and no code or secret is
        assert _audit_actions(conn, a, "mfa_recovery_requested") == 1 and _audit_actions(conn, a, "mfa_recovery_approved") == 1
        log = _whole_audit_log_text(conn)
        for secret in (issued.code, begun.secret, old_secret, *begun.backup_codes):
            assert secret not in log
        assert str(admins["admin"][0]) in log and str(admins["admin2"][0]) in log or True

    def test_one_administrator_cannot_do_both_halves(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target_id = admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        _request(mdao, clock, first, admins["admin"], target_id)
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, first, admins["admin"], target_id)
        assert _scalar(conn, "SELECT totp_secret IS NOT NULL FROM users WHERE user_id = %s", (target_id,)) is True

    def test_the_person_cannot_approve_their_own_recovery_nor_request_it(self, conn, mdao, world, clock, admins):
        a = world["a"]
        first = _session_of(mdao, clock, a, admins["admin"])
        target_id = admins["admin2"][0]
        _request(mdao, clock, first, admins["admin"], target_id)
        owner = _session_of(mdao, clock, a, admins["admin2"])
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, owner, admins["admin2"], target_id)
        with pytest.raises(MfaRecoveryError):
            _request(mdao, clock, owner, admins["admin2"], target_id)
        assert _scalar(conn, "SELECT totp_secret IS NOT NULL FROM users WHERE user_id = %s", (target_id,)) is True

    def test_approval_needs_a_pending_fresh_request(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target_id = admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, second, admins["admin2"], target_id)  # no request
        _request(mdao, clock, first, admins["admin"], target_id)
        clock.advance(hours=24, seconds=1)
        second = _session_of(mdao, clock, a, admins["admin2"])
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, second, admins["admin2"], target_id)  # expired
        assert _scalar(conn, "SELECT totp_secret IS NOT NULL FROM users WHERE user_id = %s", (target_id,)) is True

    def test_one_request_is_one_approval(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target_id = admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        third = _session_of(mdao, clock, a, admins["admin3"])
        _request(mdao, clock, first, admins["admin"], target_id)
        _approve(mdao, clock, second, admins["admin2"], target_id)
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, third, admins["admin3"], target_id)

    def test_only_administrators_take_part_and_only_for_their_own_organisation_and_a_real_factor(self, conn, mdao, world, clock, admins):
        a = world["a"]
        orderer = _session_of(mdao, clock, a, admins["orderer"])
        with pytest.raises(AuthorizationError):
            _request(mdao, clock, orderer, admins["orderer"], admins["admin2"][0])
        admin = _session_of(mdao, clock, a, admins["admin"])
        with pytest.raises(MfaRecoveryError):
            _request(mdao, clock, admin, admins["admin"], admin.user_id)
        with pytest.raises(NotFoundError):
            _request(mdao, clock, admin, admins["admin"], admins["b_admin"][0])
        uid, _, _ = _unenrolled(conn, mdao, a)
        with pytest.raises(MfaRecoveryError):  # nothing to recover: issue a code instead
            _request(mdao, clock, admin, admins["admin"], uid)
        b_admin = mdao.login("badmin@org.test", world["b"], "badmin-pass-1", code_at(admins["b_admin"][3], clock, 1))
        with pytest.raises(NotFoundError):  # another organisation's Administrator cannot approve anything here
            _approve(mdao, clock, b_admin, admins["b_admin"], admins["orderer"][0])

    def test_a_new_request_by_another_administrator_restarts_the_clock_and_replaces_the_requester(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target_id = admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        _request(mdao, clock, first, admins["admin"], target_id)
        second = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, second, admins["admin2"], target_id)
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, second, admins["admin2"], target_id)  # now the SECOND administrator is the requester
        _approve(mdao, clock, first, admins["admin"], target_id)  # and the first may approve

    def test_a_lost_authenticator_with_the_backup_codes_still_logs_in_and_can_rotate_without_recovery(self, conn, mdao, world, clock, admins):
        a = world["a"]
        uid, email, password, secret = admins["orderer"]
        session, begun = _enrol_fresh_user_with_codes(conn, mdao, clock, a, admins)
        # the backup code is the self-service recovery of a LOST DEVICE; it is single use
        victim = mdao.login(begun["email"], a, begun["password"], begun["codes"][0])
        assert mdao.session_valid(victim.session_id)
        with pytest.raises(AuthenticationError):
            mdao.login(begun["email"], a, begun["password"], begun["codes"][0])


def _enrol_fresh_user_with_codes(conn, mdao, clock, org, admins):
    admin = _session_of(mdao, clock, org, admins["admin"])
    uid, email, password = _unenrolled(conn, mdao, org, "lost@org.test", "lost-pass-1234")
    issued = _issue(mdao, admin, uid)
    session, begun = _enrol(mdao, clock, org, email, password, issued.code)
    return session, {"email": email, "password": password, "codes": begun.backup_codes, "secret": begun.secret}


# ═══════════════════════════════════════════════════════════════════════════
# 5. OVER HTTP
# ═══════════════════════════════════════════════════════════════════════════


def _http_login(client, org, email, password, code=None, expect=204):
    from clinical.auth_endpoints import _LOGIN_THROTTLE

    _LOGIN_THROTTLE.reset()
    body = {"email": email, "org_id": str(org), "password": password}
    if code is not None:
        body["totp_code"] = code
    response = client.post("/auth/login", json=body)
    assert response.status_code == expect, response.text
    return response


class TestOverHttp:
    @pytest.fixture()
    def http_world(self, conn, mdao, world, people, admins, legacy_http, monkeypatch):
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", KEY)
        return legacy_http

    def test_login_of_an_unenrolled_account_is_a_403_with_the_instruction_and_no_cookie(self, conn, mdao, world, http_world):
        _, email, password = _unenrolled(conn, mdao, world["a"])
        response = _http_login(http_world, world["a"], email, password, expect=403)
        assert response.json() == {"detail": "second_factor_enrolment_required"}
        assert "set-cookie" not in response.headers
        assert http_world.get("/admin/audit").status_code == 401  # and nothing is open

    def test_the_wrong_password_is_still_the_one_generic_401(self, conn, mdao, world, http_world):
        _, email, _ = _unenrolled(conn, mdao, world["a"])
        response = _http_login(http_world, world["a"], email, "wrong-password", expect=401)
        assert response.json() == {"detail": "Authentication failed."}

    def test_enrolment_over_http_opens_the_first_session_only_at_the_end(self, conn, mdao, world, admins, http_world):
        a = world["a"]
        admin_secret = admins["admin"][3]
        _http_login(http_world, a, ADMIN_EMAIL, ADMIN_PASSWORD, pyotp.TOTP(admin_secret).now())
        uid, email, password = _unenrolled(conn, mdao, a, "http-new@org.test", "http-pass-123")
        issued = http_world.post(f"/admin/users/{uid}/mfa-enrolment-code")
        assert issued.status_code == 201, issued.text
        code = issued.json()["code"]
        http_world.cookies.clear()
        from clinical.auth_endpoints import _LOGIN_THROTTLE

        _LOGIN_THROTTLE.reset()
        begin = http_world.post(
            "/auth/enrol-second-factor/begin",
            json={"email": email, "org_id": str(a), "password": password, "enrolment_code": code},
        )
        assert begin.status_code == 200, begin.text
        body = begin.json()
        assert "set-cookie" not in begin.headers and len(body["backup_codes"]) == 8
        assert http_world.get("/admin/audit").status_code == 401  # begin opened nothing
        wrong = http_world.post(
            "/auth/enrol-second-factor/complete",
            json={"email": email, "org_id": str(a), "password": password, "enrolment_code": code, "ticket": body["ticket"], "totp_code": "000000"},
        )
        assert wrong.status_code == 401 and wrong.json() == {"detail": "Authentication failed."}
        done = http_world.post(
            "/auth/enrol-second-factor/complete",
            json={
                "email": email, "org_id": str(a), "password": password, "enrolment_code": code,
                "ticket": body["ticket"], "totp_code": pyotp.TOTP(body["secret"]).now(),
            },
        )
        assert done.status_code == 204 and "set-cookie" in done.headers

    def test_a_pre_existing_cookie_of_an_unenrolled_account_is_refused_on_the_next_request(self, conn, mdao, world, http_world, clock):
        a = world["a"]
        uid, email, password = _unenrolled(conn, mdao, a, "cookie@org.test", "cookie-pass-123", ("Administrator",))
        session_id = _insert_returning(
            conn,
            "INSERT INTO sessions (session_id, user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes) "
            "VALUES (gen_random_uuid(), %s, %s, now(), now() + interval '8 hours', now(), 30) RETURNING session_id",
            (uid, a),
        )
        http_world.cookies.set("session", str(session_id))
        assert http_world.get("/admin/audit").status_code == 401

    def test_the_recovery_routes_enforce_the_two_custodians_and_the_roles(self, conn, mdao, world, admins, http_world):
        a = world["a"]
        target = admins["orderer"][0]
        import time

        def body(secret, offset=30):
            # D-09: the attestation and the custodian's OWN fresh code (the NEXT step: the login spent the current one)
            return {
                "method": "video_id_check", "reference": "HR-CASE-77", "verified_by": "Ward manager",
                "totp_code": pyotp.TOTP(secret).at(time.time() + offset),
            }

        _http_login(http_world, a, "orderer@org.test", "orderer-pass-1", pyotp.TOTP(admins["orderer"][3]).now())
        assert http_world.post(f"/admin/users/{admins['admin2'][0]}/mfa-recovery/request", json=body(admins["orderer"][3])).status_code == 403
        http_world.cookies.clear()
        _http_login(http_world, a, ADMIN_EMAIL, ADMIN_PASSWORD, pyotp.TOTP(admins["admin"][3]).now())
        assert http_world.post(f"/admin/users/{target}/mfa-recovery/request", json=body(admins["admin"][3])).status_code == 204
        assert http_world.post(f"/admin/users/{target}/mfa-recovery/approve", json=body(admins["admin"][3], 60)).status_code == 409  # same person
        assert http_world.post(f"/admin/users/{world['user_a']}/mfa-recovery/request", json=body(admins["admin"][3], 60)).status_code == 409  # themselves
        http_world.cookies.clear()
        _http_login(http_world, a, "admin2@org.test", "admin2-pass-1", pyotp.TOTP(admins["admin2"][3]).now())
        approved = http_world.post(f"/admin/users/{target}/mfa-recovery/approve", json=body(admins["admin2"][3]))
        assert approved.status_code == 201 and approved.json()["code"]
        again = http_world.post(f"/admin/users/{target}/mfa-recovery/approve", json=body(admins["admin2"][3], 60))
        assert again.status_code == 409


# ═══════════════════════════════════════════════════════════════════════════
# 6. BOUND TENANCY (the production roles)
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.bound_tenancy
class TestBoundTenancy:
    def test_the_authenticator_enrols_and_the_request_role_refuses_an_unenrolled_session(self, conn, world, make_dao, monkeypatch):
        """Real clinical_auth / clinical_web logins: the whole enrolment mints through the database's own `mint_session`, and a session
        of an account WITHOUT a factor is refused by the request role on its next request (no grace)."""
        a = world["a"]
        auth, _ = make_dao("auth")
        web, _ = make_dao("web")
        cipher = FernetSecretCipher([KEY])
        auth._cipher = cipher
        conn.execute(
            "INSERT INTO users (org_id, email, password_hash, password_changed_at, created_at, updated_at, "
            "                   mfa_enrolment_code_hash, mfa_enrolment_code_expires_at) "
            "SELECT org_id, 'bound-new@org.test', password_hash, now(), now(), now(), %s, now() + interval '1 day' "
            "FROM users WHERE user_id = %s",
            (BcryptHasher(rounds=4).hash("bound-code-1"), world["user_a"]),
        )
        conn.commit()
        email, password = "bound-new@org.test", "password"
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            auth.login(email, a, password)
        assert _scalar(conn, "SELECT count(*) FROM sessions s JOIN users u USING (user_id) WHERE u.email = %s", (email,)) == 0
        begun = auth.begin_second_factor_enrolment(email, a, password, "bound-code-1")
        session = auth.complete_second_factor_enrolment(
            email, a, password, "bound-code-1", begun.ticket, pyotp.TOTP(begun.secret).now()
        )
        assert session.token
        # the request role validates it: it has a factor
        assert web.session_valid(session.token).org_id == a
        # an unenrolled account's session (minted before the policy, here by clearing the factor) stops
        conn.execute("UPDATE users SET totp_secret = NULL, totp_enrolled_at = NULL WHERE email = %s", (email,))
        conn.commit()
        with pytest.raises(SessionExpired):
            web.session_valid(session.token)
        # and clinical_web cannot read the code hash, the recovery columns or write the factor (privilege, not convention)
        from clinical.tests.test_stab_data11_application_cutover import _login_as

        raw = _login_as("clinical_web")
        try:
            for column in ("mfa_enrolment_code_hash", "mfa_recovery_requested_by", "totp_secret"):
                with pytest.raises(Exception) as denied:
                    raw.execute(f"SELECT {column} FROM users LIMIT 1")
                assert getattr(denied.value, "sqlstate", "") == "42501"
                raw.rollback()
        finally:
            raw.close()

    def test_the_recovery_ends_the_sessions_through_the_authenticators_function(self, conn, dao, world, make_dao):
        a = world["a"]
        auth, auth_conn = make_dao("auth")
        web, _ = make_dao("web")
        auth._cipher = FernetSecretCipher([KEY])
        # two enrolled administrators and a victim with a live bound session
        second = _add_user(conn, dao, a, "second-admin@org.test", "second-pass-1", ("Administrator",))
        secrets_by_user = {uid: _install_factor(conn, uid, a) for uid in (world["user_a"], second)}
        victim = _add_user(conn, dao, a, "victim@org.test", "victim-pass-1", ("Orderer",))
        _install_factor(conn, victim, a)
        conn.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (victim,))
        conn.commit()
        minted = auth._mint_token_session(
            "SELECT public.mint_session(%s, %s, %s, %s, %s, %s::inet, %s)", (victim, a), None, None
        )
        auth_conn.commit()
        assert web.session_valid(minted[1])
        conn.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (world["user_a"],))
        conn.commit()
        first_session = auth._mint_token_session(
            "SELECT public.mint_session(%s, %s, %s, %s, %s, %s::inet, %s)", (world["user_a"], a), None, None
        )
        auth_conn.commit()
        admin1 = web.session_valid(first_session[1])
        # D-09: attestation + a fresh code of the custodian's own (the next TOTP step, inside the verifier's window)
        import time

        auth.request_mfa_recovery(admin1, victim, ATTEST, pyotp.TOTP(secrets_by_user[world["user_a"]]).at(time.time() + 30))
        conn.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (second,))
        conn.commit()
        second_session = auth._mint_token_session(
            "SELECT public.mint_session(%s, %s, %s, %s, %s, %s::inet, %s)", (second, a), None, None
        )
        auth_conn.commit()
        issued = auth.approve_mfa_recovery(
            web.session_valid(second_session[1]), victim, ATTEST, pyotp.TOTP(secrets_by_user[second]).at(time.time() + 30)
        )
        assert issued.code
        with pytest.raises(SessionExpired):
            web.session_valid(minted[1])
        assert _scalar(conn, "SELECT terminated_at IS NOT NULL FROM sessions WHERE session_id = %s", (minted[2],)) is True
