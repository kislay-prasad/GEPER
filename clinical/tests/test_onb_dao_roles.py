"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): ROLES, SEPARATION OF DUTIES AND THE LAST ADMINISTRATOR, at the `DataAccess` level.

  Scenario D/E  an Administrator grants and removes roles; nobody grants themselves Approver (not even with a fresh second-factor confirmation); a role cannot
                be given across organisations or to a person who is not a member; `System` is not assignable; the D5 step-up for an Approver grant and an
                Administrator revocation.
  D6            an organisation is never left without an ACTIVE Administrator: revoking the role from, or deactivating, the last one is refused (and the
                refusal changes nothing); a disabled Administrator does not count; two Administrators cannot remove each other at once (advisory lock).
  Deactivation  deactivating a user ends their sessions; reactivating restores the account (the existing `set_user_disabled`, now with the D6 guard).

The two-person REPORT rules (the preparer cannot approve) over invited and activated accounts are in `test_onb_dao_two_person.py`. Real PostgreSQL; the SAME file
runs in the default mode and under the bound-role harness.
"""

import uuid

import pytest

from clinical.data_access import (
    HUMAN_ASSIGNABLE_ROLES,
    AuthorizationError,
    LastAdministratorError,
    NotFoundError,
    SelfRoleGrantError,
    SessionExpired,
    StepUpVerificationError,
)
from clinical.tests.onb_dao_support import Hospital, complete_activation, env, hospital, two_hospitals  # noqa: F401  (fixtures and helpers)

# ruff: noqa: F811

BASIS = "Consultant clinical geneticist, licence B-4411"


def _roles(env, session, user_id):
    return sorted(r.role for r in env.dao.get_user_roles(session, user_id))


class TestGrantingRoles:
    def test_an_administrator_grants_and_removes_roles_for_a_member_of_their_organisation(self, env, hospital):
        user, _, _, session = hospital.staff()
        env.dao.assign_role(hospital.session, user, "Interpreter")
        env.dao.assign_role(hospital.session, user, "Orderer")
        assert _roles(env, hospital.session, user) == ["Interpreter", "Orderer"]
        assert env.dao.revoke_role(hospital.session, user, "Orderer") == 1
        assert _roles(env, hospital.session, user) == ["Interpreter"]
        assert env.dao.revoke_role(hospital.session, user, "Orderer") == 0  # nothing to revoke is not a refusal

    def test_system_is_not_assignable_to_a_person_by_anybody(self, env, hospital):
        user, _, _, _ = hospital.staff()
        with pytest.raises(ValueError, match="internal system principal"):
            env.dao.assign_role(hospital.session, user, "System")
        with pytest.raises(ValueError):
            env.dao.assign_role_confirmed(hospital.session, user, "System", None, None)
        assert "System" not in HUMAN_ASSIGNABLE_ROLES

    def test_a_non_administrator_cannot_grant_anything(self, env, hospital):
        user, _, _, _ = hospital.staff()
        _, _, _, interpreter = hospital.staff("Interpreter")
        for call in (
            lambda: env.dao.assign_role(interpreter, user, "Orderer"),
            lambda: env.dao.assign_role_confirmed(interpreter, user, "Orderer", None, None),
            lambda: env.dao.revoke_role_confirmed(interpreter, user, "Orderer", None),
        ):
            with pytest.raises(AuthorizationError):
                call()
        assert _roles(env, hospital.session, user) == []

    def test_nothing_crosses_the_organisation_boundary(self, env, two_hospitals):
        a, b = two_hospitals
        foreign, _, _, _ = b.staff("Interpreter")
        for call in (
            lambda: env.dao.assign_role(a.session, foreign, "Orderer"),
            lambda: env.dao.assign_role_confirmed(
                a.session, foreign, "Approver", BASIS, a.ticket("approver_grant", str(foreign))
            ),
            lambda: env.dao.revoke_role(a.session, foreign, "Interpreter"),
            lambda: env.dao.revoke_role_confirmed(
                a.session, foreign, "Administrator", a.ticket("administrator_revoke", str(foreign))
            ),
            lambda: env.dao.set_user_disabled(a.session, foreign, True),
        ):
            with pytest.raises(NotFoundError):
                call()
        assert _roles(env, b.session, foreign) == ["Interpreter"]
        assert env.scalar("SELECT disabled FROM users WHERE user_id = %s", (foreign,)) is False

    def test_a_platform_operator_cannot_be_given_a_tenant_role(self, env, hospital):
        operator_id = env.scalar("SELECT operator_id FROM platform_operators LIMIT 1") or uuid.uuid4()
        # WP9 (founder decision 2026-11-29): an Administrator grant needs the step-up ticket, so the not-found refusal is asserted through the confirmed method
        # with a valid ticket (the plain `assign_role` now refuses Administrator before it looks at the target: test_onb_stepup_admin_grant_dao.py)
        with pytest.raises(NotFoundError):
            env.dao.assign_role_confirmed(
                hospital.session, operator_id, "Administrator", None, hospital.ticket("administrator_grant", str(operator_id))
            )
        with pytest.raises(NotFoundError):
            env.dao.assign_role(hospital.session, uuid.uuid4(), "Orderer")


class TestNobodyApprovesTheirOwnWorkOrGrantsThemselvesTheRightToDoIt:
    def test_an_administrator_cannot_grant_themselves_approver_with_or_without_the_confirmation(self, env, hospital):
        with pytest.raises(SelfRoleGrantError):
            env.dao.assign_role(hospital.session, hospital.admin, "Approver", BASIS)
        for ticket in (
            None,
            hospital.ticket("approver_grant", str(hospital.admin)),
        ):  # the confirmation cannot override the rule
            with pytest.raises((SelfRoleGrantError, StepUpVerificationError)):
                env.dao.assign_role_confirmed(hospital.session, hospital.admin, "Approver", BASIS, ticket)
        assert "Approver" not in _roles(env, hospital.session, hospital.admin)
        # with the valid ticket the refusal is exactly the self-grant rule
        with pytest.raises(SelfRoleGrantError):
            env.dao.assign_role_confirmed(
                hospital.session,
                hospital.admin,
                "Approver",
                BASIS,
                hospital.ticket("approver_grant", str(hospital.admin)),
            )

    def test_a_different_administrator_can_grant_it_with_a_confirmation_for_that_person(self, env, hospital):
        person, _, _, _ = hospital.staff("Interpreter")
        with pytest.raises(StepUpVerificationError):
            env.dao.assign_role_confirmed(hospital.session, person, "Approver", BASIS, None)
        with pytest.raises(StepUpVerificationError):  # a confirmation for ANOTHER person's grant is not this one
            env.dao.assign_role_confirmed(
                hospital.session, person, "Approver", BASIS, hospital.ticket("approver_grant", str(uuid.uuid4()))
            )
        assert _roles(env, hospital.session, person) == ["Interpreter"]
        env.dao.assign_role_confirmed(
            hospital.session, person, "Approver", BASIS, hospital.ticket("approver_grant", str(person))
        )
        assert _roles(env, hospital.session, person) == ["Approver", "Interpreter"]
        assert (
            env.scalar("SELECT basis FROM role_assignments WHERE user_id = %s AND role = 'Approver'", (person,))
            == BASIS
        )

    def test_an_approver_grant_needs_a_basis_even_when_confirmed(self, env, hospital):
        person, _, _, _ = hospital.staff()
        with pytest.raises(ValueError, match="qualification basis"):
            env.dao.assign_role_confirmed(
                hospital.session, person, "Approver", None, hospital.ticket("approver_grant", str(person))
            )

    def test_the_other_roles_need_no_confirmation(self, env, hospital):
        person, _, _, _ = hospital.staff()
        env.dao.assign_role_confirmed(hospital.session, person, "Interpreter", None, None)
        assert env.dao.revoke_role_confirmed(hospital.session, person, "Interpreter", None) == 1

    def test_the_database_backstop_refuses_a_self_approver_even_if_this_layer_were_bypassed(self, env, hospital):
        """WP1's trigger, seen from the data layer: an Approver assignment whose assigner is the assignee, written as an application role, is `42501`.
        (Only meaningful on a restricted role, so it asks the database as `clinical_web`.)"""
        from clinical.tests.onb_db_support import run, web_conn
        from clinical.tests.verify_data11_support import insert_session

        raw = insert_session(env.conn, hospital.admin, hospital.org)
        env.conn.commit()
        with web_conn(raw) as web:
            got = run(
                web,
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) VALUES (%s, %s, 'Approver', %s, now(), 'x')",
                (hospital.admin, hospital.org, hospital.admin),
            )
        assert got[0] == "err" and got[1] == "42501"


class TestTheLastAdministrator:
    def test_the_only_administrator_cannot_revoke_their_own_role_nor_be_deactivated_and_nothing_changes(
        self, env, hospital
    ):
        since = env.last_log()
        for act in (
            lambda: env.dao.revoke_role(hospital.session, hospital.admin, "Administrator"),
            lambda: env.dao.set_user_disabled(hospital.session, hospital.admin, True),
        ):
            with pytest.raises(LastAdministratorError) as refused:
                act()
            assert (refused.value.reason, refused.value.sqlstate) == ("last_administrator", "55000")
        assert _roles(env, hospital.session, hospital.admin) == ["Administrator"]
        assert env.scalar("SELECT disabled FROM users WHERE user_id = %s", (hospital.admin,)) is False
        assert (
            env.scalar("SELECT count(*) FROM sessions WHERE user_id = %s AND terminated_at IS NULL", (hospital.admin,))
            >= 1
        )
        assert all(
            r[3] != "success" for r in env.audit(hospital.org, "role_revoked", since)
        )  # a refusal is recorded as a refusal, never as an act
        assert all(r[3] != "success" for r in env.audit(hospital.org, "user_disabled", since))

    def test_the_confirmed_revocation_is_refused_for_the_last_administrator_too(self, env, hospital):
        with pytest.raises(LastAdministratorError):
            env.dao.revoke_role_confirmed(
                hospital.session,
                hospital.admin,
                "Administrator",
                hospital.ticket("administrator_revoke", str(hospital.admin)),
            )

    def test_with_a_second_active_administrator_either_may_go_but_not_both(self, env, hospital):
        second, _, _, second_session = hospital.staff("Administrator")
        # the second one is removed by the first (a confirmed revocation of the Administrator role)
        with pytest.raises(StepUpVerificationError):
            env.dao.revoke_role_confirmed(hospital.session, second, "Administrator", None)
        assert (
            env.dao.revoke_role_confirmed(
                hospital.session, second, "Administrator", hospital.ticket("administrator_revoke", str(second))
            )
            == 1
        )
        with pytest.raises(LastAdministratorError):  # now the first is the last
            env.dao.revoke_role(hospital.session, hospital.admin, "Administrator")
        # the removed one is refused at their next administrative request, and cannot revoke the remaining one either
        with pytest.raises(AuthorizationError):
            env.dao.revoke_role(second_session, hospital.admin, "Administrator")
        assert _roles(env, hospital.session, hospital.admin) == ["Administrator"]

    def test_an_administrator_may_remove_themselves_while_another_active_one_exists(self, env, hospital):
        second, _, _, second_session = hospital.staff("Administrator")
        assert env.dao.revoke_role(hospital.session, hospital.admin, "Administrator") == 1
        assert _roles(env, second_session, second) == ["Administrator"]
        with pytest.raises(AuthorizationError):  # the first is no longer one
            env.dao.list_staff_directory(hospital.session)

    def test_a_disabled_administrator_does_not_count_as_active(self, env, hospital):
        second, _, _, _ = hospital.staff("Administrator")
        env.dao.set_user_disabled(hospital.session, second, True)
        for act in (
            lambda: env.dao.revoke_role(hospital.session, hospital.admin, "Administrator"),
            lambda: env.dao.set_user_disabled(hospital.session, hospital.admin, True),
        ):
            with pytest.raises(LastAdministratorError):
                act()
        env.dao.set_user_disabled(hospital.session, second, False)  # reactivated: now they count again
        assert env.dao.set_user_disabled(hospital.session, hospital.admin, True) is None

    def test_a_system_account_does_not_count_and_other_roles_and_other_people_are_unaffected(self, env, hospital):
        env.execute(
            "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, is_system_account, created_at, updated_at) VALUES (%s, %s, %s, 'x', now(), true, now(), now())",
            (uuid.uuid4(), hospital.org, f"system-{uuid.uuid4().hex[:6]}@system.local"),
        )
        person, _, _, _ = hospital.staff("Interpreter", "Orderer")
        assert env.dao.revoke_role(hospital.session, person, "Interpreter") == 1
        env.dao.set_user_disabled(hospital.session, person, True)
        env.dao.set_user_disabled(hospital.session, person, False)
        with pytest.raises(LastAdministratorError):
            env.dao.revoke_role(hospital.session, hospital.admin, "Administrator")

    def test_the_rule_is_per_organisation(self, env, two_hospitals):
        a, b = two_hospitals
        with pytest.raises(LastAdministratorError):
            env.dao.revoke_role(a.session, a.admin, "Administrator")
        b2, _, _, _ = b.staff("Administrator")
        assert (
            env.dao.revoke_role(b.session, b.admin, "Administrator") == 1
        )  # B has a second one; A's single one is irrelevant
        assert _roles(env, a.session, a.admin) == ["Administrator"]

    def test_two_administrators_removing_each_other_at_once_are_serialised_by_the_organisations_lock(
        self, env, hospital
    ):
        """The check and the act are one critical section: while another transaction holds the organisation's last-Administrator lock the act WAITS (it
        times out here instead of racing past the count), and once the lock is released exactly one of the two removals can win."""
        import psycopg

        second, _, _, second_session = hospital.staff("Administrator")
        from clinical.tests.verify_data11_support import superuser

        with superuser(autocommit=False) as other:
            other.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"last-administrator:{hospital.org}",)
            )
            env.conn.execute("SET lock_timeout = '300ms'")
            try:
                with pytest.raises(psycopg.errors.LockNotAvailable):
                    env.dao.revoke_role(hospital.session, second, "Administrator")
            finally:
                env.conn.rollback()
                env.conn.execute("RESET lock_timeout")
                env.conn.commit()
            assert _roles(env, hospital.session, second) == ["Administrator"]  # the refused attempt changed nothing
            other.rollback()  # the lock is released
        assert env.dao.revoke_role(hospital.session, second, "Administrator") == 1
        with pytest.raises(LastAdministratorError):
            env.dao.revoke_role(hospital.session, hospital.admin, "Administrator")


class TestDeactivationAndReactivation:
    def test_deactivating_ends_the_sessions_and_blocks_login_and_reactivating_restores_the_account(self, env, hospital):
        user, email, secret, session = hospital.staff("Interpreter")
        assert env.dao.set_user_disabled(hospital.session, user, True) is None
        assert env.scalar("SELECT count(*) FROM sessions WHERE user_id = %s AND terminated_at IS NULL", (user,)) == 0
        with pytest.raises(SessionExpired):
            env.dao.session_valid(session.session_id if session.token is None else session.token)
        from clinical.data_access import AuthenticationError

        with pytest.raises(AuthenticationError):
            env.login(email, hospital.org, secret)
        state = [i["state"] for i in env.dao.list_staff_directory(hospital.session, user_id=user)["items"]]
        assert state == ["deactivated"]
        env.dao.set_user_disabled(hospital.session, user, False)
        assert env.login(email, hospital.org, secret).user_id == user
        assert [i["state"] for i in env.dao.list_staff_directory(hospital.session, user_id=user)["items"]] == ["active"]
