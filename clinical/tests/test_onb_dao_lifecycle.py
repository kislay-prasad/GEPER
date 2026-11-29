"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): SCENARIO G -- DEACTIVATED USERS AND SUSPENDED ORGANISATIONS LOSE ACCESS, at the `DataAccess` level.

  * a deactivated user: the live sessions end at once, the login is the generic refusal (with or without an organisation), an invitation they issued dies with
    their Administrator status, reactivation restores the account;
  * an organisation SUSPENDED by the operator (the real `platform_set_organisation_status`): every live session of every member ends in the same transaction, the
    login is the generic refusal, a pending invitation cannot be inspected or activated, a reset cannot be completed, nothing new is written by its Administrator;
    the organisation returns only by the operator's two-person reactivation (D4), and the dead sessions stay dead;
  * the Administrator's own `disable_organisation` (self-suspension) has the same effect and cannot be undone by the organisation.
Real PostgreSQL, the real functions; the SAME file runs in the default mode and under the bound-role harness.
"""

import pytest

from clinical.data_access import (
    AuthenticationError,
    InvalidInvitationError,
    OnboardingConflictError,
    SessionExpired,
)
from clinical.tests.onb_dao_support import (  # noqa: F401  (fixtures and helpers)
    GOOD_PASSWORD,
    OTHER_PASSWORD,
    complete_activation,
    env,
    hospital,
    operator,
)

# ruff: noqa: F811


def _alive(env, session) -> bool:
    try:
        env.dao.session_valid(session.token or session.session_id)
        return True
    except SessionExpired:
        return False


class TestADeactivatedUserLosesAccess:
    def test_their_sessions_end_login_is_refused_everywhere_and_reactivation_restores_them(self, env, hospital):
        user, email, secret, session = hospital.staff("Interpreter")
        other_user, other_email, other_secret, other_session = hospital.staff("Orderer")
        assert _alive(env, session) and _alive(env, other_session)
        env.dao.set_user_disabled(hospital.session, user, True)
        assert not _alive(env, session) and _alive(env, other_session)  # only the target's sessions end
        for attempt in (
            lambda: env.dao.login(email, hospital.org, GOOD_PASSWORD, env.code(secret, 1)),
            lambda: env.dao.login_resolving(email, GOOD_PASSWORD, None, env.code(secret, 1)),
            lambda: env.dao.login_resolving(email, GOOD_PASSWORD, hospital.org, env.code(secret, 1)),
        ):
            env.clear_replay_guard(user)
            with pytest.raises(AuthenticationError):
                attempt()
        assert [i["state"] for i in env.dao.list_staff_directory(hospital.session, user_id=user)["items"]] == [
            "deactivated"
        ]
        env.dao.set_user_disabled(hospital.session, user, False)
        env.clear_replay_guard(user)
        assert env.dao.login_resolving(email, GOOD_PASSWORD, None, env.code(secret)).user_id == user
        assert not _alive(env, session)  # a reactivated account does not resurrect the sessions that ended

    def test_an_invitation_issued_by_a_deactivated_administrator_cannot_be_used(self, env, hospital):
        second, _, _, second_session = hospital.staff("Administrator")
        issued = env.dao.invite_staff(second_session, "orphaned@hospital.test", ["Interpreter"])
        env.dao.set_user_disabled(hospital.session, second, True)
        assert not _alive(env, second_session)
        for attempt in (lambda: complete_activation(env, issued.token),):
            with pytest.raises(InvalidInvitationError):
                attempt()
        assert (
            env.scalar(
                "SELECT count(*) FROM users WHERE org_id = %s AND email = 'orphaned@hospital.test'", (hospital.org,)
            )
            == 0
        )
        env.dao.set_user_disabled(
            hospital.session, second, False
        )  # an active Administrator again: the invitation lives
        assert complete_activation(env, issued.token)[0].org_id == hospital.org

    def test_a_deactivated_person_cannot_be_the_target_of_a_password_reset_invitation(self, env, hospital):
        user, _, _, _ = hospital.staff("Interpreter")
        env.dao.set_user_disabled(hospital.session, user, True)
        with pytest.raises(OnboardingConflictError) as refused:
            env.dao.invite_password_reset(hospital.session, user, hospital.ticket("password_reset_invite", str(user)))
        assert refused.value.reason == "user_not_resettable"


class TestASuspendedOrganisationLosesAccess:
    def test_suspension_ends_every_session_refuses_every_door_and_only_the_operator_can_undo_it(
        self, env, hospital, operator
    ):
        _, member_email, member_secret, member = hospital.staff("Interpreter")
        pending_invite = env.dao.invite_staff(hospital.session, "waiting@hospital.test", ["Auditor"])
        reset_target, _, _, _ = hospital.staff("Orderer")
        reset_invite = env.dao.invite_password_reset(
            hospital.session, reset_target, hospital.ticket("password_reset_invite", str(reset_target))
        )
        assert _alive(env, hospital.session) and _alive(env, member)

        assert (
            operator.set_status(hospital.org, "suspended") >= 2
        )  # the sessions of the Administrator and the member (and any other live one)
        assert not _alive(env, hospital.session) and not _alive(env, member)
        assert (
            env.scalar("SELECT count(*) FROM sessions WHERE org_id = %s AND terminated_at IS NULL", (hospital.org,))
            == 0
        )
        # no door opens: login with and without the organisation, the invitation, the reset
        for attempt in (
            lambda: env.dao.login(member_email, hospital.org, GOOD_PASSWORD, env.code(member_secret, 1)),
            lambda: env.dao.login_resolving(member_email, GOOD_PASSWORD, None, env.code(member_secret, 1)),
            lambda: env.dao.login_resolving(
                hospital.admin_email, GOOD_PASSWORD, hospital.org, env.code(hospital.admin_secret, 1)
            ),
        ):
            env.execute("UPDATE users SET totp_last_used_step = NULL WHERE org_id = %s", (hospital.org,))
            with pytest.raises(AuthenticationError):
                attempt()
        for attempt in (
            lambda: env.dao.inspect_invitation(pending_invite.token),
            lambda: complete_activation(env, pending_invite.token),
            lambda: env.dao.complete_password_reset(reset_invite.token, OTHER_PASSWORD),
        ):
            with pytest.raises(InvalidInvitationError):
                attempt()
        # the Administrator's old session object writes nothing
        since = env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,))
        with pytest.raises((SessionExpired, OnboardingConflictError)):
            env.dao.invite_staff(hospital.session, "late@hospital.test", [])
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == since

        # D4: reactivation is a request by one operator and the act of ANOTHER; the dead sessions stay dead, the doors open again
        operator.reactivate(hospital.org)
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (hospital.org,)) == "active"
        assert not _alive(env, hospital.session) and not _alive(env, member)
        env.execute("UPDATE users SET totp_last_used_step = NULL WHERE org_id = %s", (hospital.org,))
        assert (
            env.dao.login_resolving(member_email, GOOD_PASSWORD, None, env.code(member_secret)).org_id == hospital.org
        )
        assert env.dao.inspect_invitation(pending_invite.token).email == "waiting@hospital.test"

    def test_a_suspended_organisation_cannot_be_logged_into_even_by_the_database_minting_path(
        self, env, hospital, operator
    ):
        """Defence in depth (migration 0024's trigger): a session row for a suspended organisation cannot be INSERTED by an application role, so even a
        bug in the application's own check could not open one."""
        from clinical.tests.onb_db_support import run
        from clinical.tests.verify_data11_support import AUTH, login_as

        operator.set_status(hospital.org, "suspended")
        auth = login_as(AUTH)
        try:
            auth.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (hospital.admin,))
            got = run(
                auth,
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                (hospital.admin, hospital.org, b"\x01" * 32),
            )
        finally:
            auth.rollback()
            auth.close()
        assert got[0] == "err" and got[1] in ("42501", "28000"), (
            got
        )  # refused by the session trigger (42501) or the minting rules (28000); never a session
        operator.reactivate(hospital.org)

    def test_the_organisations_own_self_suspension_has_the_same_effect_and_the_organisation_cannot_undo_it(
        self, env, hospital, operator
    ):
        user, email, secret, member = hospital.staff("Interpreter")
        env.dao.disable_organisation(hospital.session)
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (hospital.org,)) == "suspended"
        assert not _alive(env, hospital.session) and not _alive(env, member)
        with pytest.raises(AuthenticationError):
            env.dao.login_resolving(email, GOOD_PASSWORD, None, env.code(secret, 1))
        # nothing in the data-access layer reactivates an organisation: only the operator can
        names = [n for n in dir(type(env.dao)) if "reactivat" in n.lower() or "enable_organisation" in n.lower()]
        assert names == []
        operator.reactivate(hospital.org)
        env.clear_replay_guard(user)
        assert env.dao.login_resolving(email, GOOD_PASSWORD, None, env.code(secret)).user_id == user
