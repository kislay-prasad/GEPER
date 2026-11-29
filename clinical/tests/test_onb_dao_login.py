"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): ORGANISATION-AWARE LOGIN (design 2c) at the `DataAccess` level -- `login_resolving`.

The person types an address and a password; the organisation is RESOLVED from the verified account. What this file proves, each against a real database with real
bcrypt hashes and real authenticator codes:

  * one account behind the address: the session is for that account's organisation, with or without `org_id` (the legacy contract is unchanged);
  * the answer to every refusal is ONE generic `AuthenticationError` (unknown address, wrong password, locked, disabled, system account, organisation pending /
    suspended), and the work is CONSTANT: exactly three bcrypt verifications whatever the candidates are (counted, not assumed);
  * `organisation_choice_required` exists ONLY after the password proved accounts in several ACTIVE organisations, names only those, opens no session, and a wrong
    password never gets it; the retry names the organisation;
  * more than three accounts behind an address need `org_id` and the refusal is the generic one;
  * a failed attempt is counted against the accounts whose real hash was compared, only when no account matched: logging into one organisation never locks the
    person's account in another;
  * no user-supplied organisation is trusted without the password proof; a pending or suspended organisation refuses; mandatory MFA is enforced after the proof;
  * hostile input (NUL, 300 kB, wrong types) is the same generic answer with the same work.
"""

import uuid

import pytest

from clinical.data_access import (
    GENERIC_AUTH_ERROR,
    AuthenticationError,
    BcryptHasher,
    OrganisationChoiceRequiredError,
    SecondFactorEnrolmentRequiredError,
)
from clinical.tests.onb_dao_support import GOOD_PASSWORD, OTHER_PASSWORD, env, operator  # noqa: F401  (fixtures)

# ruff: noqa: F811


class Counting:
    """Counts bcrypt verifications; everything else is the real hasher."""

    def __init__(self, inner):
        self.inner, self.verifies = inner, 0

    def hash(self, plaintext):
        return self.inner.hash(plaintext)

    def verify(self, plaintext, hashed):
        self.verifies += 1
        return self.inner.verify(plaintext, hashed)


@pytest.fixture()
def counting(env, monkeypatch):
    counter = Counting(env.dao._hasher)
    monkeypatch.setattr(env.dao, "_hasher", counter)
    return counter


def _address() -> str:
    return f"person.{uuid.uuid4().hex[:8]}@shared.test"


def _account(env, org, email, password=GOOD_PASSWORD, roles=("Administrator",), factor=True):
    return env.user(org, email, roles, password=password, factor=factor)


def _attempts(env, org, email):
    return env.rows(
        "SELECT failed_login_attempts, locked_until IS NOT NULL FROM users WHERE org_id = %s AND lower(email) = lower(%s)",
        (org, email),
    )[0]


def _login(env, email, password, secret, org_id=None, step=0, **kw):
    """`login_resolving` with a fresh code of the account (the replay guard cleared first: the SAME account logs in many times in one 30-second step)."""
    if secret:
        env.execute("UPDATE users SET totp_last_used_step = NULL WHERE lower(email) = lower(%s)", (email,))
    return env.dao.login_resolving(email, password, org_id, env.code(secret, step) if secret else None, **kw)


class TestOneAccountBehindTheAddress:
    def test_the_organisation_is_resolved_from_the_verified_account(self, env):
        org = env.org()
        email = _address()
        user, _, secret = _account(env, org, email)
        session = _login(env, email.upper(), GOOD_PASSWORD, secret)  # the address is matched case-insensitively
        assert (session.user_id, session.org_id) == (user, org)
        assert env.dao.list_staff_directory(session)["total"] == 1  # a real, usable Administrator session
        since_rows = env.audit(org, "login_succeeded")
        assert len(since_rows) >= 1 and since_rows[-1][1] == user and GOOD_PASSWORD not in env.whole_audit_text()

    def test_with_an_org_id_it_is_exactly_the_old_login(self, env):
        org, other = env.org(), env.org()
        email = _address()
        user, _, secret = _account(env, org, email)
        _account(env, other, email, password=OTHER_PASSWORD)
        assert _login(env, email, GOOD_PASSWORD, secret, org_id=org).user_id == user
        with pytest.raises(AuthenticationError) as wrong:
            _login(
                env, email, OTHER_PASSWORD, secret, org_id=org
            )  # the OTHER organisation's password does not open this one
        assert str(wrong.value) == GENERIC_AUTH_ERROR

    def test_an_organisation_id_nobody_proved_is_not_trusted(self, env):
        org, other = env.org(), env.org()
        email = _address()
        _, _, secret = _account(env, org, email)
        with pytest.raises(AuthenticationError):
            _login(env, email, GOOD_PASSWORD, secret, org_id=other)  # right credentials, someone else's organisation
        with pytest.raises(AuthenticationError):
            _login(env, email, GOOD_PASSWORD, secret, org_id=uuid.uuid4())

    def test_the_second_factor_is_enforced_wrong_missing_and_replayed_codes_are_the_generic_refusal(self, env):
        org = env.org()
        email = _address()
        user, _, secret = _account(env, org, email)
        for code in (None, "000000", "12345", "x" * 500):
            with pytest.raises(AuthenticationError):
                env.dao.login_resolving(email, GOOD_PASSWORD, None, code)
        # ONE code, computed once: recomputing it for the replay straddled a 30-second boundary about 3 times in 100 runs (final campaign F1), and then
        # the second code is a NEW step's code, not a replay. The replay guard is cleared first, as `_login` does.
        spent = env.code(secret)
        env.execute("UPDATE users SET totp_last_used_step = NULL WHERE lower(email) = lower(%s)", (email,))
        session = env.dao.login_resolving(email, GOOD_PASSWORD, None, spent)
        assert session.user_id == user
        with pytest.raises(AuthenticationError):  # the code that just opened a session is spent
            env.dao.login_resolving(email, GOOD_PASSWORD, None, spent)

    @pytest.mark.mandatory_mfa
    def test_an_account_with_no_second_factor_gets_the_enrolment_answer_only_after_the_password(self, env):
        org = env.org()
        email = _address()
        _account(env, org, email, factor=False)
        with pytest.raises(SecondFactorEnrolmentRequiredError):
            env.dao.login_resolving(email, GOOD_PASSWORD)
        with pytest.raises(AuthenticationError) as wrong:
            env.dao.login_resolving(email, OTHER_PASSWORD)
        assert (
            type(wrong.value) is AuthenticationError and str(wrong.value) == GENERIC_AUTH_ERROR
        )  # the wrong password learns nothing of the factor


class TestEveryRefusalIsOneAnswerAndOneAmountOfWork:
    def _scenarios(self, env, operator):
        """(label, callable) for every way the login can be refused; the callable raises."""
        out = []
        org = env.org()
        email = _address()
        user, _, secret = _account(env, org, email)
        out.append(("unknown address", lambda: env.dao.login_resolving(_address(), GOOD_PASSWORD)))
        out.append(("wrong password", lambda: env.dao.login_resolving(email, OTHER_PASSWORD)))
        disabled_org, disabled_email = env.org(), _address()
        disabled_user, _, disabled_secret = _account(env, disabled_org, disabled_email)
        env.execute("UPDATE users SET disabled = true WHERE user_id = %s", (disabled_user,))
        out.append(("disabled user", lambda: _login(env, disabled_email, GOOD_PASSWORD, disabled_secret)))
        suspended_org, suspended_email = env.org(), _address()
        _, _, suspended_secret = _account(env, suspended_org, suspended_email)
        env.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (suspended_org,))
        out.append(("suspended organisation", lambda: _login(env, suspended_email, GOOD_PASSWORD, suspended_secret)))
        pending_email = _address()
        pending_org, _, _ = operator.register_and_invite(pending_email)
        out.append(("pending organisation", lambda: env.dao.login_resolving(pending_email, GOOD_PASSWORD)))
        system_email = _address()
        env.execute(
            "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, is_system_account, created_at, updated_at) VALUES (%s, %s, %s, %s, now(), true, now(), now())",
            (uuid.uuid4(), org, system_email, BcryptHasher(rounds=4).hash(GOOD_PASSWORD)),
        )
        out.append(("system account", lambda: env.dao.login_resolving(system_email, GOOD_PASSWORD)))
        locked_org, locked_email = env.org(), _address()
        locked_user, _, locked_secret = _account(env, locked_org, locked_email)
        env.execute("UPDATE users SET locked_until = now() + interval '1 hour' WHERE user_id = %s", (locked_user,))
        out.append(("locked account", lambda: _login(env, locked_email, GOOD_PASSWORD, locked_secret)))
        for _ in range(2):  # a password right for none of two organisations
            pass
        a, b, shared = env.org(), env.org(), _address()
        _account(env, a, shared)
        _account(env, b, shared)
        out.append(("wrong password, two accounts", lambda: env.dao.login_resolving(shared, OTHER_PASSWORD)))
        return out

    def test_every_refusal_is_the_same_class_the_same_text_and_exactly_three_bcrypt_verifications(
        self, env, operator, counting
    ):
        seen = set()
        for label, attempt in self._scenarios(env, operator):
            counting.verifies = 0
            with pytest.raises(AuthenticationError) as refused:
                attempt()
            assert type(refused.value) is AuthenticationError, label
            seen.add(str(refused.value))
            assert counting.verifies == 3, (label, counting.verifies)
        assert seen == {GENERIC_AUTH_ERROR}

    def test_a_successful_resolution_spends_the_same_three(self, env, counting):
        org = env.org()
        email = _address()
        _, _, secret = _account(env, org, email)
        counting.verifies = 0
        _login(env, email, GOOD_PASSWORD, secret)
        assert counting.verifies == 3

    @pytest.mark.parametrize("email", [None, "", "x" * 300_000, "a\x00b@c.test", 5, b"a@b.test", ["a@b.test"]])
    def test_a_hostile_address_is_the_same_generic_answer_with_the_same_work(self, env, counting, email):
        with pytest.raises(AuthenticationError) as refused:
            env.dao.login_resolving(email, GOOD_PASSWORD)
        assert type(refused.value) is AuthenticationError and str(refused.value) == GENERIC_AUTH_ERROR
        assert counting.verifies == 3

    @pytest.mark.parametrize("password", [None, "", 12345, "p" * 300_000, "pa\x00ss", b"bytes"])
    def test_a_hostile_password_is_the_same_generic_answer_with_the_same_work(self, env, counting, password):
        org = env.org()
        email = _address()
        _account(env, org, email)
        with pytest.raises(AuthenticationError) as refused:
            env.dao.login_resolving(email, password)
        assert type(refused.value) is AuthenticationError and str(refused.value) == GENERIC_AUTH_ERROR
        assert counting.verifies == 3


class TestSeveralOrganisations:
    def test_the_choice_is_offered_only_after_the_password_proved_several_active_accounts_and_names_only_those(
        self, env, counting
    ):
        a, b, c = env.org("Alpha Hospital"), env.org("Beta Hospital"), env.org("Gamma Hospital")
        email = _address()
        _, _, secret_a = _account(env, a, email)
        _, _, secret_b = _account(env, b, email)
        _account(env, c, email, password=OTHER_PASSWORD)  # a third account with ANOTHER password: not offered
        sessions_before = env.scalar("SELECT count(*) FROM sessions WHERE org_id IN (%s, %s, %s)", (a, b, c))
        with pytest.raises(OrganisationChoiceRequiredError) as choice:
            env.dao.login_resolving(email, GOOD_PASSWORD)
        assert {(o["org_id"], o["name"]) for o in choice.value.organisations} == {
            (a, "Alpha Hospital"),
            (b, "Beta Hospital"),
        }
        assert choice.value.reason == "organisation_choice_required" and not isinstance(
            choice.value, AuthenticationError
        )
        assert counting.verifies == 3
        assert (
            env.scalar("SELECT count(*) FROM sessions WHERE org_id IN (%s, %s, %s)", (a, b, c)) == sessions_before
        )  # no session opened
        assert env.audit(None, "login_failed")[-1][5]["reason"] == "organisation_choice_required"
        # the retry names the organisation; the account's own factor then applies
        assert _login(env, email, GOOD_PASSWORD, secret_a, org_id=a).org_id == a
        assert _login(env, email, GOOD_PASSWORD, secret_b, org_id=b).org_id == b

    def test_a_wrong_password_never_gets_the_choice_and_is_indistinguishable_from_an_unknown_address(
        self, env, counting
    ):
        a, b = env.org(), env.org()
        email = _address()
        _account(env, a, email)
        _account(env, b, email)
        for password in (OTHER_PASSWORD, "", GOOD_PASSWORD + " "):
            with pytest.raises(AuthenticationError) as refused:
                env.dao.login_resolving(email, password)
            assert type(refused.value) is AuthenticationError
        with pytest.raises(AuthenticationError) as unknown:
            env.dao.login_resolving(_address(), OTHER_PASSWORD)
        assert str(unknown.value) == str(refused.value)

    def test_the_password_of_one_organisation_logs_into_that_one_without_a_choice_and_punishes_nobody(self, env):
        a, b = env.org(), env.org()
        email = _address()
        user_a, _, secret_a = _account(env, a, email, password=GOOD_PASSWORD)
        _account(env, b, email, password=OTHER_PASSWORD)
        assert _login(env, email, GOOD_PASSWORD, secret_a).user_id == user_a
        assert _attempts(env, a, email) == (0, False) and _attempts(env, b, email) == (
            0,
            False,
        )  # B's account was not counted against

    def test_when_no_account_matches_each_account_whose_hash_was_compared_counts_one_failure(self, env):
        a, b = env.org(), env.org()
        email = _address()
        _account(env, a, email)
        _account(env, b, email, password=OTHER_PASSWORD)
        with pytest.raises(AuthenticationError):
            env.dao.login_resolving(email, "a password that is right for neither 123")
        assert _attempts(env, a, email) == (1, False) and _attempts(env, b, email) == (1, False)

    def test_five_failures_lock_the_account_and_a_locked_account_gets_the_generic_answer_even_with_the_right_password(
        self, env, counting
    ):
        org = env.org()
        email = _address()
        _, _, secret = _account(env, org, email)
        for _ in range(5):
            with pytest.raises(AuthenticationError):
                env.dao.login_resolving(email, OTHER_PASSWORD)
        assert _attempts(env, org, email) == (5, True)
        counting.verifies = 0
        with pytest.raises(AuthenticationError) as locked:
            _login(env, email, GOOD_PASSWORD, secret)
        assert type(locked.value) is AuthenticationError and counting.verifies == 3
        assert _attempts(env, org, email)[0] == 5  # a locked account is not driven deeper

    def test_a_suspended_organisations_account_is_not_offered_and_does_not_block_the_other(self, env, operator):
        a, b = env.org(), env.org()
        email = _address()
        user_a, _, secret_a = _account(env, a, email)
        _account(env, b, email)
        operator.set_status(b, "suspended")
        assert (
            _login(env, email, GOOD_PASSWORD, secret_a).user_id == user_a
        )  # one eligible account: no choice screen, nothing said about B
        operator.reactivate(b)
        with pytest.raises(OrganisationChoiceRequiredError):  # reactivated: both are eligible again
            env.dao.login_resolving(email, GOOD_PASSWORD)

    def test_a_disabled_account_in_one_organisation_does_not_block_the_other(self, env):
        a, b = env.org(), env.org()
        email = _address()
        _, _, _ = _account(env, a, email)
        user_b, _, secret_b = _account(env, b, email)
        env.execute("UPDATE users SET disabled = true WHERE org_id = %s AND lower(email) = lower(%s)", (a, email))
        assert _login(env, email, GOOD_PASSWORD, secret_b).user_id == user_b

    def test_more_than_three_accounts_need_an_org_id_and_the_refusal_is_the_generic_one(self, env, counting):
        orgs = [env.org() for _ in range(4)]
        email = _address()
        secrets_ = [_account(env, org, email)[2] for org in orgs]
        counting.verifies = 0
        with pytest.raises(AuthenticationError) as refused:
            env.dao.login_resolving(email, GOOD_PASSWORD)
        assert (
            type(refused.value) is AuthenticationError
            and str(refused.value) == GENERIC_AUTH_ERROR
            and counting.verifies == 3
        )
        assert (
            _login(env, email, GOOD_PASSWORD, secrets_[2], org_id=orgs[2]).org_id == orgs[2]
        )  # with the organisation it works

    def test_three_accounts_are_resolved_without_one(self, env):
        orgs = [env.org() for _ in range(3)]
        email = _address()
        for org in orgs:
            _account(env, org, email)
        with pytest.raises(OrganisationChoiceRequiredError) as choice:
            env.dao.login_resolving(email, GOOD_PASSWORD)
        assert {o["org_id"] for o in choice.value.organisations} == set(orgs)
