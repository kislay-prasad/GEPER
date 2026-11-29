"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): SCENARIO E -- INTERPRETER / APPROVER SEPARATION over accounts that came into being through the NEW
path (an Administrator's invitation and the person's own activation), on the real report chain (`test_phase_6_approval_release` fixtures; nothing mocked).

  * a person invited as Interpreter cannot approve (they do not hold Approver) and cannot grant it to themselves;
  * a person who holds BOTH roles (invited with Interpreter and Approver, the Approver part confirmed by a fresh second-factor code) cannot approve a report they
    prepared (`TwoPersonApprovalError`), and the refusal leaves the report untouched;
  * a separately invited Approver can approve it, and the audit row names that Approver;
  * the Administrator who invited them holds neither role and cannot approve.

This file builds its OWN database per test (the `conn` fixture of the phase-6 suite rebuilds the schema), so it never shares a module with the scratch-world
fixtures of the other `test_onb_dao_*` files.
"""

import pyotp
import pytest

from clinical.data_access import (
    AuthorizationError,
    FernetSecretCipher,
    PyOtpVerifier,
    SelfRoleGrantError,
    TwoPersonApprovalError,
)
from clinical.tests.onb_dao_support import GOOD_PASSWORD, KEY
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    conn,
    dao,
    interp_a,
    org_a,
    session_a,
)
from clinical.tests.test_stab_founder_batch2_two_person import _prepared_report, _row

# ruff: noqa: F811

BASIS = "Board-certified clinical geneticist, licence #B-002"


@pytest.fixture()
def onboarding(dao, conn, session_a):
    """The Administrator of the fixture organisation with a real second factor, and the helpers to invite and activate people."""
    dao._cipher = FernetSecretCipher([KEY])
    dao._totp = PyOtpVerifier()
    secret = pyotp.random_base32()
    conn.execute(
        "UPDATE users SET totp_secret = %s, totp_enrolled_at = now(), totp_last_used_step = NULL WHERE user_id = %s",
        (dao._cipher.encrypt(secret), session_a.user_id),
    )
    conn.commit()

    class Helpers:
        admin = session_a

        @staticmethod
        def ticket(purpose, target):
            conn.execute("UPDATE users SET totp_last_used_step = NULL WHERE user_id = %s", (session_a.user_id,))
            conn.commit()
            return dao.issue_admin_step_up(session_a, pyotp.TOTP(secret).at(dao._clock.now()), purpose, target)

        @staticmethod
        def person(email, roles):
            """Invite `email` with `roles`, then the PERSON activates (their own password, their own factor). Returns the session they were given."""
            ticket = Helpers.ticket("approver_grant", email.lower()) if "Approver" in roles else None
            issued = dao.invite_staff(
                session_a, email, roles, approver_basis=BASIS if "Approver" in roles else None, step_up_ticket=ticket
            )
            begin = dao.begin_invitation_activation(issued.token, GOOD_PASSWORD, "Invited Person")
            result = dao.complete_invitation_activation(
                issued.token, GOOD_PASSWORD, begin.ticket, pyotp.TOTP(begin.secret).at(dao._clock.now())
            )
            return result.session

    return Helpers


def test_an_invited_interpreter_cannot_approve_and_cannot_grant_themselves_the_right_to(
    dao, conn, interp_a, onboarding
):
    interpreter = onboarding.person("interp@org-a.test", ["Interpreter"])
    approver = onboarding.person("approver@org-a.test", ["Approver"])
    report_id = _prepared_report(dao, conn, interpreter, interpreter, interp_a)
    with pytest.raises(AuthorizationError):
        dao.approve_report(interpreter, report_id)
    with pytest.raises(AuthorizationError):  # not an Administrator: cannot grant at all
        dao.assign_role(interpreter, interpreter.user_id, "Approver", basis=BASIS)
    assert _row(conn, report_id)[0] == "under_review"
    # the Administrator who invited them holds neither role: cannot approve, cannot grant THEMSELVES Approver
    with pytest.raises(AuthorizationError):
        dao.approve_report(onboarding.admin, report_id)
    with pytest.raises(SelfRoleGrantError):
        dao.assign_role(onboarding.admin, onboarding.admin.user_id, "Approver", basis=BASIS)
    # and the separately invited Approver can: the report moves and the row names THEM
    dao.approve_report(approver, report_id)
    state, approver_id, _ = _row(conn, report_id)
    assert (state, approver_id) == ("approved", approver.user_id)


def test_a_person_holding_both_roles_cannot_approve_what_they_prepared_and_the_report_is_untouched(
    dao, conn, interp_a, onboarding
):
    both = onboarding.person("both@org-a.test", ["Interpreter", "Approver"])
    report_id = _prepared_report(dao, conn, both, both, interp_a)
    with pytest.raises(TwoPersonApprovalError, match="prepared it"):
        dao.approve_report(both, report_id)
    assert _row(conn, report_id) == ("under_review", None, None)
    # a different person who prepared nothing is not blocked
    other = onboarding.person("other.approver@org-a.test", ["Approver"])
    dao.approve_report(other, report_id)
    assert _row(conn, report_id)[0] == "approved"


def test_the_approver_invitation_alone_is_not_enough_it_needs_the_fresh_confirmation_and_a_basis(dao, conn, onboarding):
    from clinical.data_access import OnboardingInputError, StepUpVerificationError

    with pytest.raises(StepUpVerificationError):
        dao.invite_staff(onboarding.admin, "no.ticket@org-a.test", ["Approver"], approver_basis=BASIS)
    with pytest.raises(OnboardingInputError):
        dao.invite_staff(
            onboarding.admin,
            "no.basis@org-a.test",
            ["Approver"],
            approver_basis=None,
            step_up_ticket=onboarding.ticket("approver_grant", "no.basis@org-a.test"),
        )
