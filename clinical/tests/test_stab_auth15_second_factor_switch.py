"""
AUTH-15 (the session-ending half; the opt-in switch that used to be here is gone).

HISTORY. This file used to prove an OFF-BY-DEFAULT switch (`CLINICAL_REQUIRE_MFA_ROLES`) because whether a second factor is required was
undecided. The founder decided: it is MANDATORY for every staff member, with no switch (see `test_closure_auth15_mandatory_mfa.py`,
which proves the policy, enrolment, authentication, recovery and bypass attempts). The classes that proved the switch were removed WITH
the switch; what remains proves that replacing a factor ends the target's live sessions. These tests run with the suite's explicit
policy pin OFF (they exercise the pre-existing Administrator-enrols-another-user method, which the mandatory policy refuses in
production in favour of enrolment codes and the two-custodian recovery); the recovery path ends sessions too and is proved there.
"""

import base64

import pytest

from clinical.data_access import (
    BcryptHasher,
    ConfigurationError,
    DataAccess,
    FernetSecretCipher,
    SessionExpired,
)
from clinical.tests.test_privilege_boundary import DSN, conn, dao, seeded, tenant  # noqa: F401  (fixtures and helpers)
from clinical.tests.test_stab_auth14_credential_lifecycle import (  # noqa: F401  (fixtures and helpers)
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    _add_user,
    _audit_actions,
    _login,
    _scalar,
    legacy_http,
    people,
)
from clinical.tests.test_stab_data11_application_cutover import (  # noqa: F401  (fixtures)
    _login_as,
    http,
    make_dao,
    sessions_a,
)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")


def _code(secret: str) -> str:
    import pyotp

    return pyotp.TOTP(secret).now()


@pytest.fixture()
def mfa_dao(conn, world):
    return DataAccess(conn, password_hasher=BcryptHasher(rounds=4), secret_cipher=FernetSecretCipher([KEY]))


class TestEnrolmentEndsTheTargetsSessions:
    def test_enrolling_or_replacing_somebody_elses_factor_ends_their_live_sessions_in_the_same_transaction(
        self, conn, mfa_dao, world, people
    ):
        a = world["a"]
        admin = mfa_dao.login(ADMIN_EMAIL, a, ADMIN_PASSWORD)
        victim_1 = mfa_dao.login("target@org.test", a, "target-pass-1")
        victim_2 = mfa_dao.login("target@org.test", a, "target-pass-1")
        bystander = mfa_dao.login("orderer@org.test", a, "orderer-pass-1")
        mfa_dao.enrol_totp(admin, people["target"])
        for dead in (victim_1, victim_2):
            with pytest.raises(SessionExpired):
                mfa_dao.session_valid(dead.session_id)
        assert mfa_dao.session_valid(bystander.session_id) and mfa_dao.session_valid(admin.session_id)
        # a replacement ends the sessions opened under the factor being replaced
        enrolment = mfa_dao.enrol_totp(admin, people["target"])
        opened = mfa_dao.login("target@org.test", a, "target-pass-1", _code(enrolment.secret))
        mfa_dao.enrol_totp(admin, people["target"])
        with pytest.raises(SessionExpired):
            mfa_dao.session_valid(opened.session_id)

    def test_enrolling_ones_own_factor_does_not_end_the_session_that_receives_the_secret(
        self, conn, mfa_dao, world, people
    ):
        admin = mfa_dao.login(ADMIN_EMAIL, world["a"], ADMIN_PASSWORD)
        other = mfa_dao.login(ADMIN_EMAIL, world["a"], ADMIN_PASSWORD)
        mfa_dao.enrol_totp(admin, people["admin"])
        assert mfa_dao.session_valid(admin.session_id)  # the acting session survives
        assert mfa_dao.session_valid(
            other.session_id
        )  # (a limit, recorded in the report: it cannot be told from the acting one)

    def test_a_failed_enrolment_ends_nothing(self, conn, world, people):
        no_cipher = DataAccess(conn, password_hasher=BcryptHasher(rounds=4))
        admin = no_cipher.login(ADMIN_EMAIL, world["a"], ADMIN_PASSWORD)
        victim = no_cipher.login("target@org.test", world["a"], "target-pass-1")
        with pytest.raises(ConfigurationError):
            no_cipher.enrol_totp(admin, people["target"])
        assert no_cipher.session_valid(victim.session_id)


@pytest.mark.bound_tenancy
class TestBoundTenancy:
    def test_the_request_role_reads_the_enrolment_marker_and_enrolment_ends_the_targets_sessions(
        self, conn, world, make_dao, sessions_a, monkeypatch
    ):
        auth, _ = make_dao("auth")
        web_raw = _login_as("clinical_web")
        try:
            web = DataAccess(
                web_raw,
                password_hasher=BcryptHasher(rounds=4),
                tenant_mode="web",
                secret_cipher=FernetSecretCipher([KEY]),
            )
            admin = web.session_valid(sessions_a["a"].token)
            # (the mandatory-policy refusals are proved in test_closure_auth15_mandatory_mfa.py; this test runs with the suite's pin OFF
            # and proves the session-ending half of enrolment on the request role)
            # enrolment of another user; that user's live session (minted by the authenticator) ends
            from clinical.tests.test_stab_data11_application_cutover import EMAIL_B

            target_email = "second@org.test"
            conn.execute(
                "INSERT INTO users (org_id, email, password_hash, password_changed_at, created_at, updated_at) "
                "SELECT org_id, %s, password_hash, now(), now(), now() FROM users WHERE user_id = %s",
                (target_email, world["user_a"]),
            )
            conn.commit()
            victim = auth.login(target_email, world["a"], "password")
            assert web.session_valid(victim.token)
            target_id = _scalar(conn, "SELECT user_id FROM users WHERE email = %s", (target_email,))
            web.enrol_totp(admin, target_id)
            with pytest.raises(SessionExpired):
                web.session_valid(victim.token)
            assert web.session_valid(admin.token)
            assert EMAIL_B  # (imported only to document that organisation B's account is not involved)
        finally:
            web_raw.close()
