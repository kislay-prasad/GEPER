"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): STAFF INVITATIONS at the `DataAccess` level -- scenario D (an Administrator invites staff) and the
properties of the invitation token (one-time, expiry, revoke, rotate, replay, hostile input). Real PostgreSQL, the real 0024 definer functions, a real
bcrypt hasher / Fernet cipher / TOTP verifier. The SAME file runs in the default mode and under the bound-role harness (`CLINICAL_TEST_BOUND_ROLES=1`, and
`_MFA=1`), where every call below is routed through `clinical_web` / `clinical_auth`.

What it proves, each with its negative twin:
  * the raw token is 256 bits, returned ONCE; only its SHA-256 is stored; neither appears in any audit row, list, repr or exception;
  * exactly ONE audit row per act (the definer function writes it: this layer writes none), naming the real Administrator;
  * the role vocabulary (never `System`), the Approver basis rule and the D5 step-up for an invitation that proposes Approver;
  * one pending invitation per address, an address that is already a user, the 14-day ceiling, an organisation that is not active;
  * revoke and resend (rotation): the old token dies at once, a revoked / accepted invitation cannot be revived, an expired one can be resent;
  * the listing derives `expired`, never shows a token or its hash, and never shows another organisation's invitations;
  * hostile input: NUL, 300 kB strings, wrong types, malformed tokens -- one fixed refusal, no database error text, no echo.
"""

import hashlib
import re
import uuid

import pytest

import clinical.data_access as da
from clinical.data_access import (
    AuthorizationError,
    InvalidInvitationError,
    InvitationIssued,
    NotFoundError,
    OnboardingConflictError,
    OnboardingError,
    OnboardingInputError,
    StepUpVerificationError,
)
from clinical.session_tokens import parse_token, token_hash
from clinical.tests.onb_dao_support import Hospital, complete_activation, env, hospital, operator, two_hospitals  # noqa: F401  (fixtures and helpers)

# ruff: noqa: F811

TOKEN_TEXT = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _digest(token: str) -> bytes:
    return token_hash(parse_token(token))


def _row(env, invitation_id):
    return env.rows(
        "SELECT status, purpose, proposed_roles, approver_basis, resend_count, token_hash FROM staff_invitations WHERE invitation_id = %s",
        (invitation_id,),
    )[0]


class TestTheTokenAndWhatIsStored:
    def test_the_token_is_256_bits_returned_once_and_only_its_sha256_is_stored(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "Nurse.One@Hospital.test", ["Interpreter"])
        assert isinstance(issued, InvitationIssued) and TOKEN_TEXT.match(issued.token)
        assert len(parse_token(issued.token)) == 32  # 256 bits
        status, purpose, roles, basis, resends, stored = _row(env, issued.invitation_id)
        assert (status, purpose, list(roles), basis, resends) == ("pending", "staff_member", ["Interpreter"], None, 0)
        assert bytes(stored) == hashlib.sha256(parse_token(issued.token)).digest()
        # the raw token is in no stored text: not the invitation row, not any audit row, not the listing, not the repr
        row_text = env.rows(
            "SELECT row_to_json(i)::text FROM staff_invitations i WHERE invitation_id = %s", (issued.invitation_id,)
        )[0][0]
        assert issued.token not in row_text and issued.token not in env.whole_audit_text()
        assert issued.token not in repr(issued) and issued.token not in repr(env.dao.list_invitations(hospital.session))

    def test_two_invitations_never_share_a_token(self, env, hospital):
        a = env.dao.invite_staff(hospital.session, "a1@hospital.test", [])
        b = env.dao.invite_staff(hospital.session, "a2@hospital.test", [])
        assert a.token != b.token

    def test_the_invitee_sees_the_organisation_name_and_the_roles_and_nothing_else(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "seen@hospital.test", ["Orderer", "Lab technician"])
        seen = env.dao.inspect_invitation(issued.token)
        assert (seen.email, seen.purpose, seen.roles, seen.invitation_id) == (
            "seen@hospital.test",
            "staff_member",
            ["Orderer", "Lab technician"],
            issued.invitation_id,
        )
        assert seen.org_name == env.scalar("SELECT name FROM organisations WHERE org_id = %s", (hospital.org,))
        assert not hasattr(seen, "org_id") and not hasattr(seen, "token_hash")


class TestOneAuditRowPerAct:
    def test_the_invitation_is_one_row_naming_the_real_administrator_and_no_secret(self, env, hospital):
        since = env.last_log()
        issued = env.dao.invite_staff(hospital.session, "audited@hospital.test", ["Auditor"])
        rows = env.audit(hospital.org, "staff_invited", since)
        assert len(rows) == 1  # the function wrote it; this layer wrote no second one
        _, user_id, actor_role, outcome, resource_id, details = rows[0]
        assert (user_id, actor_role, outcome, resource_id) == (
            hospital.admin,
            "Administrator",
            "success",
            str(issued.invitation_id),
        )
        assert details["roles"] == ["Auditor"] and details["purpose"] == "staff_member"
        blob = repr(rows) + env.whole_audit_text()
        assert issued.token not in blob and hashlib.sha256(parse_token(issued.token)).hexdigest() not in blob

    def test_revoke_and_resend_are_one_row_each(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "twice@hospital.test", [])
        since = env.last_log()
        resent = env.dao.resend_invitation(hospital.session, issued.invitation_id)
        assert [r[3] for r in env.audit(hospital.org, "invitation_resent", since)] == ["success"]
        assert env.dao.revoke_invitation(hospital.session, issued.invitation_id) is True
        assert len(env.audit(hospital.org, "invitation_revoked", since)) == 1
        assert resent.token not in env.whole_audit_text()

    def test_a_refusal_of_the_role_gate_is_one_denied_row_and_writes_nothing_else(self, env, hospital):
        _, _, _, interpreter = hospital.staff("Interpreter")
        since = env.last_log()
        before = env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,))
        with pytest.raises(AuthorizationError):
            env.dao.invite_staff(interpreter, "nope@hospital.test", ["Interpreter"])
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == before
        denied = env.audit(hospital.org, "staff_invited", since)
        assert [r[3] for r in denied] == ["denied"] and denied[0][1] == interpreter.user_id


class TestTheRolesAndTheStepUp:
    @pytest.mark.parametrize(
        "roles",
        [
            ["System"],
            ["Nonsense"],
            ["administrator"],
            "Interpreter",
            None,
            [3],
            [["Interpreter"]],
            ["Interpreter"] * 40,
        ],
    )
    def test_a_role_that_is_not_assignable_to_a_person_is_refused_before_the_database(self, env, hospital, roles):
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.invite_staff(hospital.session, "role@hospital.test", roles)
        assert refused.value.reason == "invalid_role" and refused.value.sqlstate == "22023"
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == 0

    def test_an_approver_invitation_needs_a_basis(self, env, hospital):
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.invite_staff(hospital.session, "ap@hospital.test", ["Approver"])
        assert refused.value.reason == "approver_basis_required"
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.invite_staff(
                hospital.session, "ap@hospital.test", ["Interpreter"], approver_basis="a basis for nobody"
            )
        assert refused.value.reason == "approver_basis_not_applicable"

    def test_an_approver_invitation_needs_a_fresh_second_factor_confirmation_for_that_address(self, env, hospital):
        with pytest.raises(StepUpVerificationError):
            env.dao.invite_staff(
                hospital.session, "Ap@Hospital.test", ["Approver"], approver_basis="Consultant geneticist, GMC 1234567"
            )
        ticket = hospital.ticket("approver_grant", "ap@hospital.test")  # bound to the LOWER-CASED address
        issued = env.dao.invite_staff(
            hospital.session,
            "Ap@Hospital.test",
            ["Approver"],
            approver_basis="Consultant geneticist, GMC 1234567",
            step_up_ticket=ticket,
        )
        assert _row(env, issued.invitation_id)[3] == "Consultant geneticist, GMC 1234567"
        # the same ticket does not serve another address, another purpose, or another person's session
        for other in ("someone.else@hospital.test",):
            with pytest.raises(StepUpVerificationError):
                env.dao.invite_staff(hospital.session, other, ["Approver"], approver_basis="x", step_up_ticket=ticket)
        with pytest.raises(StepUpVerificationError):
            env.dao.invite_staff(
                hospital.session,
                "ap3@hospital.test",
                ["Approver"],
                approver_basis="x",
                step_up_ticket=hospital.ticket("contact_change", "ap3@hospital.test"),
            )

    @pytest.mark.parametrize("ticket", [None, "", "x" * 10, "x" * 9000, 12345, b"bytes"])
    def test_a_missing_or_malformed_ticket_is_the_fixed_refusal(self, env, hospital, ticket):
        with pytest.raises(StepUpVerificationError):
            env.dao.invite_staff(
                hospital.session, "t@hospital.test", ["Approver"], approver_basis="x", step_up_ticket=ticket
            )

    def test_a_ticket_is_the_issuers_own_and_short_lived(self, env, hospital, monkeypatch):
        other = Hospital(env)
        ticket_of_other_org = other.ticket("approver_grant", "z@hospital.test")
        with pytest.raises(StepUpVerificationError):
            env.dao.invite_staff(
                hospital.session,
                "z@hospital.test",
                ["Approver"],
                approver_basis="x",
                step_up_ticket=ticket_of_other_org,
            )
        _, _, _, _ = hospital.staff("Administrator")  # a second Administrator of the SAME organisation
        second = hospital.staff("Administrator")
        ticket_of_second = hospital.ticket("approver_grant", "z@hospital.test", session=second[3], secret=second[2])
        with pytest.raises(StepUpVerificationError):  # same organisation, different person
            env.dao.invite_staff(
                hospital.session, "z@hospital.test", ["Approver"], approver_basis="x", step_up_ticket=ticket_of_second
            )
        monkeypatch.setattr(da, "STEP_UP_TICKET_SECONDS", -5)  # a ticket that is already expired when issued
        expired = hospital.ticket("approver_grant", "z@hospital.test")
        monkeypatch.undo()
        with pytest.raises(StepUpVerificationError):
            env.dao.invite_staff(
                hospital.session, "z@hospital.test", ["Approver"], approver_basis="x", step_up_ticket=expired
            )

    def test_the_step_up_itself_refuses_a_wrong_replayed_or_missing_code(self, env, hospital):
        with pytest.raises(StepUpVerificationError):
            env.dao.issue_admin_step_up(hospital.session, "000000", "approver_grant", "x")
        env.clear_replay_guard(hospital.admin)
        code = env.code(hospital.admin_secret)
        assert env.dao.issue_admin_step_up(hospital.session, code, "approver_grant", "x")
        with pytest.raises(StepUpVerificationError):  # the replay guard: a code is spent once
            env.dao.issue_admin_step_up(hospital.session, code, "approver_grant", "x")
        for bad in (None, "", 123456, "1" * 5000):
            with pytest.raises(StepUpVerificationError):
                env.dao.issue_admin_step_up(hospital.session, bad, "approver_grant", "x")
        with pytest.raises(ValueError):
            env.dao.issue_admin_step_up(hospital.session, code, "make_me_king", "x")
        failed = env.audit(hospital.org, "mfa_step_up_failed")
        assert failed and {r[5]["reason"] for r in failed} <= {
            "invalid_code",
            "replayed_code",
            "no_factor",
            "locked_out",
        }  # a fixed vocabulary
        assert (
            all(set(r[5]) == {"reason"} for r in failed) and code not in env.whole_audit_text()
        )  # never the code itself

    def test_only_an_administrator_can_obtain_a_ticket(self, env, hospital):
        _, _, secret, interpreter = hospital.staff("Interpreter")
        env.clear_replay_guard(interpreter.user_id)
        with pytest.raises(AuthorizationError):
            env.dao.issue_admin_step_up(interpreter, env.code(secret), "approver_grant", "x")


class TestDuplicatesAndLimits:
    def test_one_pending_invitation_per_address_whatever_its_case(self, env, hospital):
        env.dao.invite_staff(hospital.session, "Dup@Hospital.test", [])
        for again in ("dup@hospital.test", "DUP@HOSPITAL.TEST"):
            with pytest.raises(OnboardingConflictError) as refused:
                env.dao.invite_staff(hospital.session, again, ["Auditor"])
            assert (refused.value.reason, refused.value.sqlstate) == ("invitation_already_pending", "23505")

    def test_an_address_that_is_already_a_user_of_the_organisation_cannot_be_invited(self, env, hospital):
        _, address, _, _ = hospital.staff("Interpreter")
        with pytest.raises(OnboardingConflictError) as refused:
            env.dao.invite_staff(hospital.session, address.upper(), [])
        assert refused.value.reason == "user_email_in_use"

    def test_the_same_address_may_be_invited_by_another_hospital(self, env, two_hospitals):
        a, b = two_hospitals
        env.dao.invite_staff(a.session, "shared@elsewhere.test", [])
        assert env.dao.invite_staff(b.session, "shared@elsewhere.test", []).email == "shared@elsewhere.test"

    @pytest.mark.parametrize("ttl", [0, -1, 337, 10**9, True, "72", float("nan"), None.__class__])
    def test_the_lifetime_is_bounded_to_14_days(self, env, hospital, ttl):
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.invite_staff(hospital.session, "ttl@hospital.test", [], ttl_hours=ttl)
        assert refused.value.reason == "invalid_expiry"

    def test_the_default_lifetime_is_72_hours_and_the_longest_is_14_days(self, env, hospital):
        default = env.dao.invite_staff(hospital.session, "d72@hospital.test", [])
        longest = env.dao.invite_staff(hospital.session, "d336@hospital.test", [], ttl_hours=336)

        def hours(inv):
            return env.scalar(
                "SELECT extract(epoch FROM (expires_at - last_sent_at)) / 3600 FROM staff_invitations WHERE invitation_id = %s",
                (inv.invitation_id,),
            )

        assert round(float(hours(default)), 1) == 72.0 and round(float(hours(longest)), 1) == 336.0

    def test_an_organisation_that_is_not_active_cannot_invite(self, env, hospital):
        env.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (hospital.org,))
        try:
            with pytest.raises(OnboardingConflictError) as refused:
                env.dao.invite_staff(hospital.session, "late@hospital.test", [])
            assert refused.value.reason == "organisation_not_active"
        finally:
            env.execute("UPDATE organisations SET status = 'active' WHERE org_id = %s", (hospital.org,))


class TestHostileInput:
    @pytest.mark.parametrize(
        "email",
        [
            "",
            " ",
            "no-at-sign",
            "a@b",
            "a b@c.test",
            "a@b.test\x00",
            "a\x00@b.test",
            "@b.test",
            "a@.test",
            "x" * 300_000,
            "a@" + "b" * 400 + ".test",
            None,
            5,
            b"a@b.test",
            ["a@b.test"],
        ],
    )
    def test_a_malformed_address_is_one_fixed_refusal_and_nothing_is_written(self, env, hospital, email):
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.invite_staff(hospital.session, email, [])
        assert refused.value.reason == "invalid_email"
        assert "x" * 100 not in str(refused.value) and "\x00" not in str(refused.value)
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == 0

    @pytest.mark.parametrize("basis", ["b" * 501, "n\x00ul", 5, ["x"]])
    def test_an_over_long_or_malformed_basis_is_refused(self, env, hospital, basis):
        with pytest.raises(ValueError):
            env.dao.invite_staff(hospital.session, "basis@hospital.test", ["Approver"], approver_basis=basis)

    @pytest.mark.parametrize(
        "token",
        [
            None,
            "",
            " ",
            "A",
            "A" * 42,
            "A" * 44,
            "A" * 5000,
            "\x00" * 43,
            "é" * 43,
            str(uuid.uuid4()),
            b"A" * 43,
            12345,
            ["A" * 43],
            "A" * 42 + "B",
        ],
    )
    def test_a_presented_token_that_is_not_a_token_is_the_one_generic_refusal(self, env, token):
        messages = set()
        for call in (
            lambda: env.dao.inspect_invitation(token),
            lambda: env.dao.begin_invitation_activation(token, "correct horse battery staple 41"),
            lambda: env.dao.complete_invitation_activation(token, "correct horse battery staple 41", "t", "123456"),
            lambda: env.dao.complete_password_reset(token, "correct horse battery staple 41"),
        ):
            with pytest.raises(InvalidInvitationError) as refused:
                call()
            messages.add((str(refused.value), refused.value.sqlstate, refused.value.reason))
        assert len(messages) == 1  # identical text, SQLSTATE and reason on every call and every kind of non-token

    def test_an_unknown_but_well_formed_token_is_indistinguishable_from_a_malformed_one(self, env):
        from clinical.session_tokens import encode_token, new_token

        with pytest.raises(InvalidInvitationError) as unknown:
            env.dao.inspect_invitation(encode_token(new_token()))
        with pytest.raises(InvalidInvitationError) as malformed:
            env.dao.inspect_invitation("not a token")
        assert (str(unknown.value), unknown.value.sqlstate) == (str(malformed.value), malformed.value.sqlstate)

    def test_the_refusals_of_an_unauthenticated_caller_are_audited_with_a_stage_and_never_a_token(self, env):
        from clinical.session_tokens import encode_token, new_token

        since = env.last_log()
        token = encode_token(new_token())
        with pytest.raises(InvalidInvitationError):
            env.dao.inspect_invitation(token)
        rows = env.audit(None, "invitation_refused", since)
        assert len(rows) == 1 and rows[0][5] == {"stage": "inspect", "reason": "no_such_open_invitation"}
        assert token not in env.whole_audit_text()


class TestRevokeAndResend:
    def test_revoking_kills_the_token_at_once_and_a_second_revoke_is_a_no_op(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "rev@hospital.test", ["Interpreter"])
        assert env.dao.inspect_invitation(issued.token).email == "rev@hospital.test"
        assert env.dao.revoke_invitation(hospital.session, issued.invitation_id) is True
        assert env.dao.revoke_invitation(hospital.session, issued.invitation_id) is False
        with pytest.raises(InvalidInvitationError):
            env.dao.inspect_invitation(issued.token)
        with pytest.raises(InvalidInvitationError):
            complete_activation(env, issued.token)
        assert (
            env.scalar("SELECT count(*) FROM users WHERE org_id = %s AND email = 'rev@hospital.test'", (hospital.org,))
            == 0
        )
        assert _row(env, issued.invitation_id)[0] == "revoked"

    def test_a_revoked_address_can_be_invited_again(self, env, hospital):
        first = env.dao.invite_staff(hospital.session, "again@hospital.test", [])
        env.dao.revoke_invitation(hospital.session, first.invitation_id)
        second = env.dao.invite_staff(hospital.session, "again@hospital.test", [])
        assert second.invitation_id != first.invitation_id and second.token != first.token

    def test_resending_rotates_the_token_the_old_one_is_dead_the_new_one_works_and_the_expiry_moves(
        self, env, hospital
    ):
        issued = env.dao.invite_staff(hospital.session, "rot@hospital.test", ["Auditor"], ttl_hours=2)
        resent = env.dao.resend_invitation(hospital.session, issued.invitation_id, ttl_hours=100)
        assert (
            resent.invitation_id == issued.invitation_id
            and resent.token != issued.token
            and resent.expires_at > issued.expires_at
        )
        assert (resent.email, resent.purpose, resent.roles) == ("rot@hospital.test", "staff_member", ["Auditor"])
        with pytest.raises(InvalidInvitationError):
            env.dao.inspect_invitation(issued.token)
        assert env.dao.inspect_invitation(resent.token).roles == ["Auditor"]
        assert _row(env, issued.invitation_id)[4] == 1

    def test_an_expired_invitation_is_dead_listed_as_expired_and_can_be_revived_by_a_resend(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "old@hospital.test", [])
        env.expire_invitation(issued.invitation_id)
        with pytest.raises(InvalidInvitationError):
            env.dao.inspect_invitation(issued.token)
        with pytest.raises(InvalidInvitationError):
            complete_activation(env, issued.token)
        listed = env.dao.list_invitations(hospital.session, status="expired")
        assert [i["invitation_id"] for i in listed["items"]] == [issued.invitation_id]
        revived = env.dao.resend_invitation(hospital.session, issued.invitation_id)
        assert env.dao.inspect_invitation(revived.token).email == "old@hospital.test"
        assert [i["status"] for i in env.dao.list_invitations(hospital.session)["items"]] == ["pending"]

    def test_an_accepted_or_revoked_invitation_cannot_be_resent(self, env, hospital):
        used = env.dao.invite_staff(hospital.session, "used@hospital.test", ["Interpreter"])
        complete_activation(env, used.token)
        with pytest.raises(OnboardingConflictError) as refused:
            env.dao.resend_invitation(hospital.session, used.invitation_id)
        assert refused.value.reason == "invitation_not_open"
        dead = env.dao.invite_staff(hospital.session, "dead@hospital.test", [])
        env.dao.revoke_invitation(hospital.session, dead.invitation_id)
        with pytest.raises(OnboardingConflictError) as refused:
            env.dao.resend_invitation(hospital.session, dead.invitation_id)
        assert refused.value.reason == "invitation_not_open"

    @pytest.mark.parametrize("bad", ["not-a-uuid", "", None, 7, "00000000-0000-0000-0000-000000000000", "x" * 5000])
    def test_an_id_that_names_nothing_is_not_found(self, env, hospital, bad):
        with pytest.raises(NotFoundError):
            env.dao.revoke_invitation(hospital.session, bad)
        with pytest.raises(NotFoundError):
            env.dao.resend_invitation(hospital.session, bad)

    def test_only_an_administrator_may_revoke_or_resend(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "guard@hospital.test", [])
        _, _, _, nurse = hospital.staff("Orderer")
        for act in (env.dao.revoke_invitation, env.dao.resend_invitation):
            with pytest.raises(AuthorizationError):
                act(nurse, issued.invitation_id)
        assert _row(env, issued.invitation_id)[0] == "pending" and env.dao.inspect_invitation(issued.token)


class TestTheListing:
    def test_the_states_are_derived_and_filterable_and_a_token_is_never_shown(self, env, hospital):
        pending = env.dao.invite_staff(hospital.session, "p@hospital.test", [])
        revoked = env.dao.invite_staff(hospital.session, "r@hospital.test", [])
        env.dao.revoke_invitation(hospital.session, revoked.invitation_id)
        expired = env.dao.invite_staff(hospital.session, "e@hospital.test", [])
        env.expire_invitation(expired.invitation_id)
        accepted = env.dao.invite_staff(hospital.session, "a@hospital.test", ["Interpreter"])
        complete_activation(env, accepted.token)
        by_status = {
            s: {i["invitation_id"] for i in env.dao.list_invitations(hospital.session, status=s)["items"]}
            for s in ("pending", "expired", "accepted", "revoked")
        }
        assert by_status == {
            "pending": {pending.invitation_id},
            "expired": {expired.invitation_id},
            "accepted": {accepted.invitation_id},
            "revoked": {revoked.invitation_id},
        }
        everything = env.dao.list_invitations(hospital.session)
        assert everything["total"] == 4
        blob = repr(everything)
        for token in (pending.token, revoked.token, expired.token, accepted.token):
            assert token not in blob
        assert {"token", "token_hash"}.isdisjoint(everything["items"][0])
        assert hashlib.sha256(parse_token(pending.token)).hexdigest() not in blob and "\\x" not in blob

    @pytest.mark.parametrize(
        "kwargs",
        [{"status": "bogus"}, {"limit": 0}, {"limit": 100000}, {"offset": -1}, {"status": "x" * 500}, {"limit": "NaN"}],
    )
    def test_a_bad_filter_or_page_is_a_validation_error(self, env, hospital, kwargs):
        with pytest.raises(ValueError):
            env.dao.list_invitations(hospital.session, **kwargs)

    def test_paging(self, env, hospital):
        for i in range(5):
            env.dao.invite_staff(hospital.session, f"pg{i}@hospital.test", [])
        page = env.dao.list_invitations(hospital.session, limit=2, offset=2)
        assert (page["total"], len(page["items"]), page["limit"], page["offset"]) == (5, 2, 2, 2)

    def test_an_administrator_of_another_hospital_sees_none_of_it(self, env, two_hospitals):
        a, b = two_hospitals
        env.dao.invite_staff(a.session, "only.a@elsewhere.test", [])
        assert env.dao.list_invitations(b.session)["total"] == 0
        assert env.dao.list_invitations(a.session)["total"] == 1

    def test_only_an_administrator_may_list(self, env, hospital):
        _, _, _, auditor = hospital.staff("Auditor")
        with pytest.raises(AuthorizationError):
            env.dao.list_invitations(auditor)


def test_every_refusal_carries_its_sqlstate_and_a_reason():
    for cls in (
        da.InvalidInvitationError,
        da.OnboardingInputError,
        da.OnboardingConflictError,
        da.LastAdministratorError,
        da.OrganisationChoiceRequiredError,
    ):
        assert (
            issubclass(cls, OnboardingError)
            and isinstance(cls.sqlstate, str)
            and isinstance(cls.reason, str)
            and cls.reason
        )
    assert da.LastAdministratorError.sqlstate == "55000" and issubclass(
        da.LastAdministratorError, OnboardingConflictError
    )
    assert da.InvalidInvitationError.sqlstate == "28000" and issubclass(da.OnboardingInputError, ValueError)
