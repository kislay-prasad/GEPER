"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): ACTIVATION AND PASSWORD RESET at the `DataAccess` level.

  Scenario B  an operator-created invitation activates the hospital's FIRST ADMINISTRATOR: the person (never the operator) chooses the password and enrols the
              second factor, the first authenticator code is verified BEFORE anything is written, the organisation becomes active, the roles come from the
              invitation ROW, a session is minted through the existing path, and the Administrator can do administrator things.
  Scenario C  an Administrator's invitation activates a member of staff: the same flow, the roles fixed by the invitation, the inviter recorded as the assigner.
  Reset       a password-reset invitation lets the person set their OWN password, ends their sessions, leaves the factor alone.

Every step is the real function on real PostgreSQL (the operator plane's steps are WP1's `platform_*` functions). The SAME file runs in the default mode and
under the bound-role harness (`CLINICAL_TEST_BOUND_ROLES=1`, `_MFA=1`), where activation runs as `clinical_auth` and the follow-up reads as `clinical_web`.
"""

import hashlib
import inspect
import uuid

import pyotp
import pytest

import clinical.data_access as da
from clinical.data_access import (
    AuthenticationError,
    AuthorizationError,
    InvalidInvitationError,
    InvalidPasswordError,
    OnboardingConflictError,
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


def _user(env, org, email):
    return env.rows(
        "SELECT user_id, password_hash, password_reset_required, totp_secret, totp_enrolled_at, totp_last_used_step, full_name FROM users WHERE org_id = %s AND lower(email) = lower(%s)",
        (org, email),
    )


class TestTheFirstAdministratorOfANewHospital:
    """Scenario B."""

    @pytest.fixture()
    def fresh(self, env, operator):
        email = f"first.admin.{uuid.uuid4().hex[:6]}@newhospital.test"
        org, token, invitation = operator.register_and_invite(email)
        return org, email, token, invitation

    def test_the_organisation_is_pending_and_has_no_user_until_the_person_activates(self, env, fresh):
        org, email, token, _ = fresh
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "pending"
        assert env.scalar("SELECT disabled FROM organisations WHERE org_id = %s", (org,)) is True
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0
        seen = env.dao.inspect_invitation(token)
        assert (seen.email, seen.purpose, seen.roles) == (email, "initial_administrator", ["Administrator"])

    def test_begin_writes_nothing_and_shows_the_secret_and_codes_once(self, env, fresh):
        org, email, token, invitation = fresh
        since = env.last_log()
        begin = env.dao.begin_invitation_activation(token, GOOD_PASSWORD, "Dr First Admin", "203.0.113.5")
        assert (
            len(begin.backup_codes) == 8
            and begin.provisioning_uri.startswith("otpauth://totp/GEPER:")
            and begin.secret in begin.provisioning_uri
        )
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0
        assert env.scalar("SELECT status FROM staff_invitations WHERE invitation_id = %s", (invitation,)) == "pending"
        assert env.scalar("SELECT count(*) FROM audit_log WHERE log_id > %s AND org_id = %s", (since, org)) == 0
        for secret_value in (begin.secret, begin.ticket, *begin.backup_codes):
            assert secret_value not in repr(begin) and secret_value not in env.whole_audit_text()

    def test_a_wrong_first_code_is_the_generic_refusal_and_nothing_is_written_then_the_right_code_works(
        self, env, fresh
    ):
        org, email, token, invitation = fresh
        begin = env.dao.begin_invitation_activation(token, GOOD_PASSWORD)
        right = pyotp.TOTP(begin.secret).at(env.dao._clock.now())
        wrong = str((int(right) + 1) % 1_000_000).zfill(6)
        for bad in (wrong, "", None, 123456, "0" * 5000):
            with pytest.raises(InvalidInvitationError):
                env.dao.complete_invitation_activation(token, GOOD_PASSWORD, begin.ticket, bad)
        assert (
            env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0
        )  # the code was checked BEFORE any write
        assert env.scalar("SELECT status FROM staff_invitations WHERE invitation_id = %s", (invitation,)) == "pending"
        assert env.audit(None, "invitation_refused")[-1][5] == {
            "stage": "activation_complete",
            "reason": "invalid_first_code",
        }
        result = env.dao.complete_invitation_activation(token, GOOD_PASSWORD, begin.ticket, right)
        assert result.purpose == "initial_administrator" and result.org_id == org

    def test_the_whole_activation(self, env, fresh):
        org, email, token, invitation = fresh
        since = env.last_log()
        result, secret = complete_activation(env, token, GOOD_PASSWORD, "Dr First Admin")
        ((user_id, password_hash, reset_required, stored_secret, enrolled_at, last_step, full_name),) = _user(
            env, org, email
        )
        assert user_id == result.user_id and full_name == "Dr First Admin"
        # the password is the one the PERSON chose; nothing forces a change, nobody else ever knew it
        assert reset_required is False and password_hash.startswith("$2") and GOOD_PASSWORD not in password_hash
        # the factor is enrolled, the secret is stored ENCRYPTED, and the code that proved it cannot be replayed
        assert (
            enrolled_at is not None
            and stored_secret != secret
            and secret not in stored_secret
            and env.cipher.decrypt(stored_secret) == secret
        )
        assert last_step is not None
        assert (
            env.scalar("SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NULL", (user_id,)) == 8
        )
        # the organisation is active, the invitation consumed, the role is the row's and the person is the assigner
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "active"
        assert env.rows(
            "SELECT status, accepted_user_id FROM staff_invitations WHERE invitation_id = %s", (invitation,)
        ) == [("accepted", user_id)]
        assert env.rows(
            "SELECT role, assigned_by FROM role_assignments WHERE user_id = %s AND revoked_at IS NULL", (user_id,)
        ) == [("Administrator", user_id)]
        # the four audit rows of the activation, once each, naming the new user; no secret in any of them
        for action in ("role_assigned", "invitation_accepted", "user_activated", "second_factor_enrolled"):
            rows = env.audit(org, action, since)
            assert len(rows) == 1 and rows[0][1] in (user_id,), (action, rows)
        blob = env.whole_audit_text()
        for forbidden in (token, secret, GOOD_PASSWORD, password_hash, hashlib.sha256(token.encode()).hexdigest()):
            assert forbidden not in blob
        # a session exists and it is an ADMINISTRATOR's: the directory reads
        directory = env.dao.list_staff_directory(result.session)
        assert [(i["email"], i["state"], i["roles"]) for i in directory["items"]] == [
            (email, "active", ["Administrator"])
        ]

    def test_the_token_is_single_use_and_the_first_code_cannot_be_replayed_at_login(self, env, fresh):
        org, email, token, invitation = fresh
        result, secret = complete_activation(env, token)
        for call in (
            lambda: env.dao.inspect_invitation(token),
            lambda: env.dao.begin_invitation_activation(token, OTHER_PASSWORD),
            lambda: complete_activation(env, token, OTHER_PASSWORD),
        ):
            with pytest.raises(InvalidInvitationError):
                call()
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 1
        # the code that opened the activation is spent: a login with it is refused, the next step's code opens
        with pytest.raises(AuthenticationError):
            env.dao.login(email, org, GOOD_PASSWORD, env.code(secret))
        assert env.dao.login(email, org, GOOD_PASSWORD, env.code(secret, 1)).user_id == result.user_id
        with pytest.raises(AuthenticationError):
            env.dao.login(email, org, OTHER_PASSWORD, env.code(secret, 1))

    def test_a_ticket_belongs_to_one_invitation_and_one_token_and_expires(self, env, operator, fresh, monkeypatch):
        org, email, token, _ = fresh
        other_org, other_token, _ = operator.register_and_invite(f"someone.{uuid.uuid4().hex[:6]}@other.test")
        begin_other = env.dao.begin_invitation_activation(other_token, GOOD_PASSWORD)
        begin = env.dao.begin_invitation_activation(token, GOOD_PASSWORD)
        code = pyotp.TOTP(begin.secret).at(env.dao._clock.now())
        with pytest.raises(InvalidInvitationError):  # another invitation's ticket
            env.dao.complete_invitation_activation(token, GOOD_PASSWORD, begin_other.ticket, code)
        with pytest.raises(InvalidInvitationError):  # a tampered ticket
            env.dao.complete_invitation_activation(
                token,
                GOOD_PASSWORD,
                begin.ticket[:-4] + ("AAAA" if not begin.ticket.endswith("AAAA") else "BBBB"),
                code,
            )
        for junk in (None, "", "x" * 10, "x" * 100_000, 5):
            with pytest.raises(InvalidInvitationError):
                env.dao.complete_invitation_activation(token, GOOD_PASSWORD, junk, code)
        monkeypatch.setattr(da, "ENROLMENT_TICKET_MINUTES", -1)
        stale = env.dao.begin_invitation_activation(token, GOOD_PASSWORD)  # born expired
        monkeypatch.undo()
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_invitation_activation(
                token, GOOD_PASSWORD, stale.ticket, pyotp.TOTP(stale.secret).at(env.dao._clock.now())
            )
        assert env.scalar("SELECT count(*) FROM users WHERE org_id IN (%s, %s)", (org, other_org)) == 0

    def test_an_expired_revoked_or_suspended_invitation_activates_nobody(self, env, operator):
        # expired
        org1, token1, inv1 = operator.register_and_invite(f"e.{uuid.uuid4().hex[:6]}@x.test")
        begin1 = env.dao.begin_invitation_activation(token1, GOOD_PASSWORD)
        env.expire_invitation(inv1)
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_invitation_activation(
                token1, GOOD_PASSWORD, begin1.ticket, pyotp.TOTP(begin1.secret).at(env.dao._clock.now())
            )
        # suspended before the person arrives
        org2, token2, _ = operator.register_and_invite(f"s.{uuid.uuid4().hex[:6]}@x.test")
        operator.set_status(org2, "suspended")
        for call in (
            lambda: env.dao.inspect_invitation(token2),
            lambda: env.dao.begin_invitation_activation(token2, GOOD_PASSWORD),
        ):
            with pytest.raises(InvalidInvitationError):
                call()
        assert env.scalar("SELECT count(*) FROM users WHERE org_id IN (%s, %s)", (org1, org2)) == 0

    @pytest.mark.password_policy
    @pytest.mark.parametrize(
        "password",
        [
            "short1",
            "a" * 11,
            "password1234",
            "x",
            "",
            None,
            "p" * 2000,
            "aaaaaaaaaaaaaaaa",
            "{email}",
            "{local}",
            "{org}",
        ],
    )
    def test_the_password_policy_applies_at_both_steps_with_the_address_and_the_organisation_as_context(
        self, env, operator, password
    ):
        email = f"local.part.{uuid.uuid4().hex[:6]}@policy.test"
        name = f"Policyhospital{uuid.uuid4().hex[:8]}"
        org, token, _ = operator.register_and_invite(email, name=name)
        if isinstance(password, str):
            password = password.replace("{email}", email).replace("{local}", email.split("@")[0]).replace("{org}", name)
        with pytest.raises(InvalidPasswordError):
            env.dao.begin_invitation_activation(token, password)
        # a weak password slipped in at the SECOND step (with a ticket obtained for a good one) is refused too, and the invitation is not spent
        begin = env.dao.begin_invitation_activation(token, GOOD_PASSWORD)
        with pytest.raises(InvalidPasswordError):
            env.dao.complete_invitation_activation(
                token, password, begin.ticket, pyotp.TOTP(begin.secret).at(env.dao._clock.now())
            )
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0
        assert env.scalar("SELECT status FROM staff_invitations WHERE org_id = %s", (org,)) == "pending"

    def test_nothing_an_activator_sends_can_choose_the_roles_or_the_organisation(self, env):
        for method in (
            env.dao.begin_invitation_activation,
            env.dao.complete_invitation_activation,
            env.dao.inspect_invitation,
        ):
            parameters = set(inspect.signature(inspect.unwrap(method)).parameters)
            assert not parameters & {"roles", "role", "org_id", "organisation", "user_id", "status"}, parameters

    def test_two_activations_for_one_token_make_exactly_one_account(self, env, fresh):
        org, email, token, _ = fresh
        outcomes: list = []
        begin = env.dao.begin_invitation_activation(token, GOOD_PASSWORD)
        code = pyotp.TOTP(begin.secret).at(env.dao._clock.now())
        # the second attempt runs after the first has committed (one connection): it must meet the single-use compare-and-set, not a duplicate account
        for _ in range(2):
            try:
                outcomes.append(env.dao.complete_invitation_activation(token, GOOD_PASSWORD, begin.ticket, code))
            except InvalidInvitationError as refused:
                outcomes.append(refused)
        assert [type(o).__name__ for o in outcomes] == ["ActivationResult", "InvalidInvitationError"]
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 1


class TestAMemberOfStaff:
    """Scenario C."""

    def test_the_invited_person_gets_exactly_the_invited_roles_assigned_by_the_inviter(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "Interp.Reter@hospital.test", ["Interpreter", "Orderer"])
        result, secret = complete_activation(env, issued.token, full_name="Ida Interpreter")
        assert result.purpose == "staff_member" and result.org_id == hospital.org
        roles = env.dao.get_user_roles(result.session)
        assert sorted(r.role for r in roles) == ["Interpreter", "Orderer"] and {r.assigned_by for r in roles} == {
            hospital.admin
        }
        # not an Administrator: the administrator functions refuse them
        with pytest.raises(AuthorizationError):
            env.dao.list_staff_directory(result.session)
        with pytest.raises(AuthorizationError):
            env.dao.invite_staff(result.session, "friend@hospital.test", ["Interpreter"])
        # the account is complete: the person can log in with the password they chose and the factor they enrolled
        assert (
            env.dao.login("Interp.Reter@hospital.test", hospital.org, GOOD_PASSWORD, env.code(secret, 1)).user_id
            == result.user_id
        )
        entry = [
            i
            for i in env.dao.list_staff_directory(hospital.session)["items"]
            if i["email"] == "Interp.Reter@hospital.test"
        ]
        assert [(i["kind"], i["state"], i["roles"]) for i in entry] == [("user", "active", ["Interpreter", "Orderer"])]

    def test_an_approver_invitation_carries_its_basis_into_the_assignment(self, env, hospital):
        ticket = hospital.ticket("approver_grant", "appr@hospital.test")
        issued = env.dao.invite_staff(
            hospital.session,
            "appr@hospital.test",
            ["Approver"],
            approver_basis="Consultant, GMC 7654321",
            step_up_ticket=ticket,
        )
        result, _ = complete_activation(env, issued.token)
        assert [(r.role, r.basis, r.assigned_by) for r in env.dao.get_user_roles(result.session)] == [
            ("Approver", "Consultant, GMC 7654321", hospital.admin)
        ]

    def test_the_directory_shows_the_person_as_invited_until_they_activate(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "pending.person@hospital.test", ["Auditor"])
        before = [
            i
            for i in env.dao.list_staff_directory(hospital.session)["items"]
            if i["email"] == "pending.person@hospital.test"
        ]
        assert [(i["kind"], i["state"], i["roles"]) for i in before] == [("invitation", "invited", ["Auditor"])]
        complete_activation(env, issued.token)
        after = [
            i
            for i in env.dao.list_staff_directory(hospital.session)["items"]
            if i["email"] == "pending.person@hospital.test"
        ]
        assert [(i["kind"], i["state"]) for i in after] == [("user", "active")]

    def test_an_inviter_who_is_no_longer_an_administrator_cannot_have_their_invitation_used(self, env, hospital):
        second, _, second_secret, second_session = hospital.staff("Administrator")
        issued = env.dao.invite_staff(second_session, "orphan@hospital.test", ["Interpreter"])
        env.dao.revoke_role(hospital.session, second, "Administrator")  # another Administrator exists, so D6 allows it
        with pytest.raises(InvalidInvitationError):
            complete_activation(env, issued.token)
        assert (
            env.scalar(
                "SELECT count(*) FROM users WHERE org_id = %s AND email = 'orphan@hospital.test'", (hospital.org,)
            )
            == 0
        )

    def test_an_address_that_became_a_user_in_the_meantime_is_a_conflict_not_a_second_account(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "race@hospital.test", ["Interpreter"])
        env.user(
            hospital.org, "Race@Hospital.test", ()
        )  # somebody created the account by another route before the person arrived
        with pytest.raises(OnboardingConflictError) as refused:
            complete_activation(env, issued.token)
        assert refused.value.reason == "user_email_in_use"
        assert (
            env.scalar("SELECT status FROM staff_invitations WHERE invitation_id = %s", (issued.invitation_id,))
            == "pending"
        )


class TestAPasswordResetTheAdministratorNeverSees:
    def _target(self, hospital):
        user, email, secret, session = hospital.staff("Interpreter")
        return user, email, secret, session

    def test_the_whole_flow(self, env, hospital):
        user, email, secret, session = self._target(hospital)
        ticket = hospital.ticket("password_reset_invite", str(user))
        since = env.last_log()
        issued = env.dao.invite_password_reset(hospital.session, user, ticket)
        assert (issued.purpose, issued.roles, issued.email) == ("password_reset", [], email)
        assert [r[3] for r in env.audit(hospital.org, "password_reset_invited", since)] == ["success"]
        shown = [i for i in env.dao.list_staff_directory(hospital.session)["items"] if i["id"] == user][0]
        assert shown["password_reset_pending"] is True
        seen = env.dao.inspect_invitation(issued.token)
        assert (seen.purpose, seen.email) == ("password_reset", email)
        before_hash = _user(env, hospital.org, email)[0][1]
        done = env.dao.complete_password_reset(issued.token, OTHER_PASSWORD, "203.0.113.8")
        assert (done.user_id, done.org_id) == (user, hospital.org)
        after = _user(env, hospital.org, email)[0]
        assert (
            after[1] != before_hash and after[2] is False and after[3] is not None
        )  # new hash, no forced change, the factor is untouched
        # the person's sessions ended; the old password is dead and the new one opens (the factor is the same)
        assert env.scalar("SELECT count(*) FROM sessions WHERE user_id = %s AND terminated_at IS NULL", (user,)) == 0
        with pytest.raises(AuthenticationError):
            env.dao.login(email, hospital.org, GOOD_PASSWORD, env.code(secret, 1))
        env.clear_replay_guard(user)
        assert env.dao.login(email, hospital.org, OTHER_PASSWORD, env.code(secret)).user_id == user
        # one row for the completion, naming the person; the password and the token are in no audit row
        assert len(env.audit(hospital.org, "password_reset_completed", since)) == 1
        assert OTHER_PASSWORD not in env.whole_audit_text() and issued.token not in env.whole_audit_text()
        assert env.dao.list_staff_directory(hospital.session)["items"][0]["password_reset_pending"] in (True, False)
        with pytest.raises(InvalidInvitationError):  # single use
            env.dao.complete_password_reset(issued.token, GOOD_PASSWORD)

    def test_the_administrator_needs_a_fresh_confirmation_and_cannot_reset_themselves_or_the_disabled(
        self, env, hospital
    ):
        user, email, _, _ = self._target(hospital)
        from clinical.data_access import StepUpVerificationError

        with pytest.raises(StepUpVerificationError):
            env.dao.invite_password_reset(hospital.session, user, None)
        with pytest.raises(StepUpVerificationError):  # a ticket for another person
            env.dao.invite_password_reset(
                hospital.session, user, hospital.ticket("password_reset_invite", str(uuid.uuid4()))
            )
        with pytest.raises(OnboardingConflictError) as own:
            env.dao.invite_password_reset(
                hospital.session, hospital.admin, hospital.ticket("password_reset_invite", str(hospital.admin))
            )
        assert own.value.reason == "user_not_resettable"
        env.dao.set_user_disabled(hospital.session, user, True)
        with pytest.raises(OnboardingConflictError) as dead:
            env.dao.invite_password_reset(hospital.session, user, hospital.ticket("password_reset_invite", str(user)))
        assert dead.value.reason == "user_not_resettable"

    def test_a_reset_token_is_not_an_activation_token_and_the_other_way_round(self, env, hospital):
        user, email, _, _ = self._target(hospital)
        reset = env.dao.invite_password_reset(
            hospital.session, user, hospital.ticket("password_reset_invite", str(user))
        )
        with pytest.raises(InvalidInvitationError):
            env.dao.begin_invitation_activation(reset.token, OTHER_PASSWORD)
        staff = env.dao.invite_staff(hospital.session, "other.person@hospital.test", [])
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_password_reset(staff.token, OTHER_PASSWORD)
        assert env.dao.inspect_invitation(staff.token).purpose == "staff_member"

    def test_one_pending_reset_at_a_time_and_a_revoked_reset_is_dead(self, env, hospital):
        user, _, _, _ = self._target(hospital)
        first = env.dao.invite_password_reset(
            hospital.session, user, hospital.ticket("password_reset_invite", str(user))
        )
        with pytest.raises(OnboardingConflictError) as twice:
            env.dao.invite_password_reset(hospital.session, user, hospital.ticket("password_reset_invite", str(user)))
        assert twice.value.reason == "invitation_already_pending"
        env.dao.revoke_invitation(hospital.session, first.invitation_id)
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_password_reset(first.token, OTHER_PASSWORD)
        rotated = env.dao.invite_password_reset(
            hospital.session, user, hospital.ticket("password_reset_invite", str(user))
        )
        # WP9 (founder decision 2026-11-29): the resend of a password-reset invitation needs the Administrator's own fresh confirmation, like its creation
        resent = env.dao.resend_invitation(
            hospital.session,
            rotated.invitation_id,
            None,
            hospital.ticket("privileged_invitation_resend", str(rotated.invitation_id)),
        )
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_password_reset(rotated.token, OTHER_PASSWORD)
        assert env.dao.complete_password_reset(resent.token, OTHER_PASSWORD).user_id == user

    @pytest.mark.password_policy
    @pytest.mark.parametrize("password", ["short", "p" * 3000, "", None, "password1234"])
    def test_the_policy_applies_and_a_refused_password_does_not_spend_the_token(self, env, hospital, password):
        user, _, _, _ = self._target(hospital)
        issued = env.dao.invite_password_reset(
            hospital.session, user, hospital.ticket("password_reset_invite", str(user))
        )
        with pytest.raises(InvalidPasswordError):
            env.dao.complete_password_reset(issued.token, password)
        assert env.dao.complete_password_reset(issued.token, OTHER_PASSWORD).user_id == user

    def test_a_disabled_user_or_a_suspended_organisation_cannot_complete_a_reset(self, env, hospital):
        user, _, _, _ = self._target(hospital)
        issued = env.dao.invite_password_reset(
            hospital.session, user, hospital.ticket("password_reset_invite", str(user))
        )
        env.dao.set_user_disabled(hospital.session, user, True)
        with pytest.raises(InvalidInvitationError):
            env.dao.complete_password_reset(issued.token, OTHER_PASSWORD)
        env.dao.set_user_disabled(hospital.session, user, False)
        env.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (hospital.org,))
        try:
            with pytest.raises(InvalidInvitationError):
                env.dao.complete_password_reset(issued.token, OTHER_PASSWORD)
        finally:
            env.execute("UPDATE organisations SET status = 'active' WHERE org_id = %s", (hospital.org,))
        assert env.dao.complete_password_reset(issued.token, OTHER_PASSWORD).user_id == user
