"""
D-09, FOUNDER DECISION (final): two DISTINCT custodians for MFA recovery and for key access, neither acting alone, with INDEPENDENT
IDENTITY VERIFICATION and AUDIT.

This file is the MFA-RECOVERY half (the key-access half is test_closure_d09_key_custody.py):

  * both the request and the approval carry a structured identity-verification attestation (method from a fixed vocabulary, a bounded
    reference, who verified) and are REFUSED without it;
  * each acting Administrator presents a FRESH second-factor code of their OWN at the moment of the act (the login's replay guard: a
    spent step, a backup code, another person's code, a wrong code are all refused and counted);
  * the audit rows record both custodians' account ids and both attestations, and no code or secret;
  * the target can be neither custodian.

WHAT SOFTWARE CANNOT ENFORCE (stated in docs/CLINICAL_DEPLOYMENT.md and in `IdentityVerification`): that the two accounts are two
different PEOPLE, and that the verification the attestation names really took place. These tests show what it DOES enforce and what the
audit evidence then proves: two different authenticated accounts, each holding its own second factor, each bound to a recorded claim.

Run on scratch PostgreSQL only.
"""

import json

import pytest

from clinical.data_access import (
    IDENTITY_VERIFICATION_METHODS,
    AuthorizationError,
    IdentityVerification,
    IdentityVerificationError,
    MfaRecoveryError,
    StepUpVerificationError,
)
from clinical.tests.test_closure_auth15_mandatory_mfa import (  # noqa: F401  (fixtures and helpers)
    ATTEST,
    KEY,
    Clock,
    _session_of,
    admins,
    clock,
    code_at,
    mdao,
)
from clinical.tests.test_privilege_boundary import conn, dao, seeded, tenant  # noqa: F401  (fixtures)
from clinical.tests.test_stab_auth14_credential_lifecycle import (  # noqa: F401  (fixtures and helpers)
    _audit_actions,
    _scalar,
    _whole_audit_log_text,
    legacy_http,
    people,
)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811


@pytest.fixture(autouse=True)
def _policy_on(seeded, world, monkeypatch):
    """The production second-factor state, switched on after the shared fixtures (which log in with a password only) are built."""
    import clinical.data_access as data_access_module

    monkeypatch.setattr(data_access_module, "_STAFF_MFA_MANDATORY", True)


VIDEO = IdentityVerification("video_id_check", "VIDEO-CALL-2026-11-29-09:30", "Ward manager J. Smith")
HR = IdentityVerification("hospital_hr_confirmation", "HR-CASE-8841", "HR officer P. Jones")


def _step(clock, seconds=31):
    clock.advance(seconds=seconds)


def _request(mdao, clock, session, who, target, verification=ATTEST, code="auto"):
    _step(clock)
    return mdao.request_mfa_recovery(session, target, verification, code_at(who[3], clock) if code == "auto" else code)


def _approve(mdao, clock, session, who, target, verification=HR, code="auto"):
    _step(clock)
    return mdao.approve_mfa_recovery(session, target, verification, code_at(who[3], clock) if code == "auto" else code)


def _pending(conn, target):
    return _scalar(conn, "SELECT mfa_recovery_requested_by FROM users WHERE user_id = %s", (target,))


def _factor_intact(conn, target):
    return _scalar(conn, "SELECT totp_secret IS NOT NULL FROM users WHERE user_id = %s", (target,)) is True


class TestTheAttestationIsRequired:
    def test_the_vocabulary_is_fixed(self):
        assert IDENTITY_VERIFICATION_METHODS == ("in_person_id_check", "video_id_check", "hospital_hr_confirmation")

    @pytest.mark.parametrize(
        "verification",
        [
            None,
            "in_person_id_check",
            IdentityVerification("i recognised their voice", "ref", "me"),
            IdentityVerification("", "ref", "me"),
            IdentityVerification("in_person_id_check", "", "me"),
            IdentityVerification("in_person_id_check", "   ", "me"),
            IdentityVerification("in_person_id_check", "ref", ""),
            IdentityVerification("in_person_id_check", "r" * 201, "me"),
            IdentityVerification("in_person_id_check", "ref", "v" * 121),
            IdentityVerification("in_person_id_check", "line\nbreak", "me"),
            IdentityVerification("in_person_id_check", "ref", "nul\x00"),
        ],
    )
    def test_a_request_without_a_well_formed_attestation_is_refused_and_changes_nothing(self, conn, mdao, world, clock, admins, verification):
        target = admins["orderer"][0]
        first = _session_of(mdao, clock, world["a"], admins["admin"])
        with pytest.raises(IdentityVerificationError):
            _request(mdao, clock, first, admins["admin"], target, verification)
        assert _pending(conn, target) is None and _factor_intact(conn, target)
        # the failed attestation did not spend the custodian's code: a correct request with the SAME step still works
        mdao.request_mfa_recovery(first, target, ATTEST, code_at(admins["admin"][3], clock))
        assert _pending(conn, target) == admins["admin"][0]

    def test_the_old_call_shape_without_arguments_is_a_refusal_not_a_bypass(self, conn, mdao, world, clock, admins):
        target = admins["orderer"][0]
        first = _session_of(mdao, clock, world["a"], admins["admin"])
        with pytest.raises(IdentityVerificationError):
            mdao.request_mfa_recovery(first, target)
        assert _pending(conn, target) is None
        second = _session_of(mdao, clock, world["a"], admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target)
        with pytest.raises(IdentityVerificationError):
            mdao.approve_mfa_recovery(second, target)
        assert _factor_intact(conn, target) and _pending(conn, target) == admins["admin"][0]

    def test_an_approval_without_a_well_formed_attestation_is_refused_and_the_factor_stays(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target)
        for bad in (None, IdentityVerification("nonsense", "ref", "me"), IdentityVerification("video_id_check", "", "me")):
            with pytest.raises(IdentityVerificationError):
                _approve(mdao, clock, second, admins["admin2"], target, bad)
        assert _factor_intact(conn, target) and _pending(conn, target) == admins["admin"][0]

    def test_the_two_attestations_are_independent_claims_recorded_separately(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target, VIDEO)
        issued = _approve(mdao, clock, second, admins["admin2"], target, HR)
        rows = conn.execute(
            "SELECT action, user_id, details FROM audit_log WHERE org_id = %s AND action IN ('mfa_recovery_requested', 'mfa_recovery_approved') "
            "AND outcome = 'success' ORDER BY log_id",
            (a,),
        ).fetchall()
        assert [r[0] for r in rows] == ["mfa_recovery_requested", "mfa_recovery_approved"]
        requested, approved = rows[0], rows[1]
        assert requested[1] == admins["admin"][0] and approved[1] == admins["admin2"][0] and requested[1] != approved[1]
        assert requested[2]["identity_verification"] == {"method": "video_id_check", "reference": VIDEO.reference, "verified_by": VIDEO.verified_by}
        assert approved[2]["approver_identity_verification"] == {"method": "hospital_hr_confirmation", "reference": HR.reference, "verified_by": HR.verified_by}
        custody = approved[2]["custody"]
        assert custody["custodian_requested"]["user_id"] == str(admins["admin"][0])
        assert custody["custodian_requested"]["identity_verification"]["method"] == "video_id_check"
        assert custody["custodian_approved"]["user_id"] == str(admins["admin2"][0])
        assert custody["custodian_approved"]["identity_verification"]["method"] == "hospital_hr_confirmation"
        assert issued.custody == custody
        # the target is neither custodian
        assert str(target) not in (custody["custodian_requested"]["user_id"], custody["custodian_approved"]["user_id"])
        # and nothing secret is in the whole log
        log = _whole_audit_log_text(conn)
        for secret in (issued.code, *[a_[3] for a_ in admins.values()]):
            assert secret not in log


class TestEachCustodianPresentsAFreshSecondFactorOfTheirOwn:
    def test_no_code_a_wrong_code_a_malformed_code_are_all_refused_and_counted(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        for bad in (None, "", "   ", "000000", "abcdef", "1" * 40, 123456):
            _step(clock)
            with pytest.raises(StepUpVerificationError) as refused:
                mdao.request_mfa_recovery(first, target, ATTEST, bad)
            assert str(refused.value) == "A fresh second-factor code of your own is required for this action."
            assert str(bad) not in str(refused.value) or str(bad) == ""
        assert _pending(conn, target) is None and _factor_intact(conn, target)
        # the three WRONG codes ("000000", "abcdef", forty ones) counted toward the custodian's own lockout, exactly as at login; an absent,
        # blank or non-text code is refused before any verification and guesses nothing, so it is not counted
        assert _scalar(conn, "SELECT failed_login_attempts FROM users WHERE user_id = %s", (admins["admin"][0],)) == 3
        assert _audit_actions(conn, a, "mfa_step_up_failed") == 3

    def test_a_code_that_was_already_used_is_refused_the_login_code_cannot_be_reused_as_a_step_up(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        clock.advance(seconds=31)
        used = code_at(admins["admin"][3], clock)
        first = mdao.login(admins["admin"][1], a, admins["admin"][2], used)  # the login spends this step
        with pytest.raises(StepUpVerificationError):
            mdao.request_mfa_recovery(first, target, ATTEST, used)
        assert _pending(conn, target) is None
        assert "replayed_code" in _whole_audit_log_text(conn)
        clock.advance(seconds=31)  # the next step is fresh
        mdao.request_mfa_recovery(first, target, ATTEST, code_at(admins["admin"][3], clock))
        # and the SAME fresh code cannot be presented twice (a second act needs another step)
        second = _session_of(mdao, clock, a, admins["admin2"])
        clock.advance(seconds=31)
        fresh = code_at(admins["admin2"][3], clock)
        mdao.approve_mfa_recovery(second, target, HR, fresh)
        with pytest.raises(StepUpVerificationError):
            mdao.request_mfa_recovery(second, admins["admin3"][0], HR, fresh)

    def test_another_persons_code_is_refused_a_custodian_cannot_borrow_a_colleagues_authenticator(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        _step(clock)
        with pytest.raises(StepUpVerificationError):
            mdao.request_mfa_recovery(first, target, ATTEST, code_at(admins["admin2"][3], clock))
        assert _pending(conn, target) is None

    def test_a_backup_code_is_not_a_fresh_second_factor(self, conn, mdao, world, clock, admins):
        """A printed backup code is single-use and not "fresh"; step-up accepts the authenticator's current code only."""
        a, target = world["a"], admins["orderer"][0]
        uid = admins["admin"][0]
        from clinical.data_access import BcryptHasher

        conn.execute(
            "INSERT INTO totp_backup_codes (code_id, user_id, org_id, code_hash, created_at) VALUES (gen_random_uuid(), %s, %s, %s, now())",
            (uid, a, BcryptHasher(rounds=4).hash("backup-code-1")),
        )
        conn.commit()
        first = _session_of(mdao, clock, a, admins["admin"])
        _step(clock)
        with pytest.raises(StepUpVerificationError):
            mdao.request_mfa_recovery(first, target, ATTEST, "backup-code-1")
        assert _scalar(conn, "SELECT used_at IS NULL FROM totp_backup_codes WHERE user_id = %s", (uid,)) is True  # not consumed either

    def test_the_approver_needs_their_own_fresh_code_too_and_a_refusal_leaves_the_request_pending(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        second = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target)
        for bad in (None, "000000"):
            _step(clock)
            with pytest.raises(StepUpVerificationError):
                mdao.approve_mfa_recovery(second, target, HR, bad)
        _step(clock)
        with pytest.raises(StepUpVerificationError):  # the REQUESTER's code does not approve for the approver
            mdao.approve_mfa_recovery(second, target, HR, code_at(admins["admin"][3], clock))
        assert _factor_intact(conn, target) and _pending(conn, target) == admins["admin"][0]
        _approve(mdao, clock, second, admins["admin2"], target)
        assert _scalar(conn, "SELECT totp_secret IS NULL FROM users WHERE user_id = %s", (target,)) is True

    def test_a_locked_custodian_cannot_step_up_even_with_a_correct_code(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        conn.execute("UPDATE users SET locked_until = now() + interval '1 hour' WHERE user_id = %s", (admins["admin"][0],))
        conn.commit()
        _step(clock)
        with pytest.raises(StepUpVerificationError):
            mdao.request_mfa_recovery(first, target, ATTEST, code_at(admins["admin"][3], clock))
        assert _pending(conn, target) is None

    def test_the_step_up_code_is_in_no_audit_row_and_no_exception(self, conn, mdao, world, clock, admins):
        a, target = world["a"], admins["orderer"][0]
        first = _session_of(mdao, clock, a, admins["admin"])
        _step(clock)
        code = code_at(admins["admin"][3], clock)
        mdao.request_mfa_recovery(first, target, ATTEST, code)
        assert code not in _whole_audit_log_text(conn)
        _step(clock)
        wrong = "246810"
        with pytest.raises(StepUpVerificationError) as refused:
            mdao.request_mfa_recovery(first, target, ATTEST, wrong)
        assert wrong not in str(refused.value) and wrong not in _whole_audit_log_text(conn)


class TestTheTargetAndTheCustodians:
    def test_the_target_is_neither_custodian(self, conn, mdao, world, clock, admins):
        a = world["a"]
        target = admins["admin2"][0]  # an Administrator being recovered
        first = _session_of(mdao, clock, a, admins["admin"])
        owner = _session_of(mdao, clock, a, admins["admin2"])
        _request(mdao, clock, first, admins["admin"], target)
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, owner, admins["admin2"], target)  # the target approving their own recovery
        with pytest.raises(MfaRecoveryError):
            _request(mdao, clock, owner, admins["admin2"], target)  # nor requesting it
        with pytest.raises(MfaRecoveryError):
            _approve(mdao, clock, first, admins["admin"], target)  # the requester cannot also be the second custodian
        assert _factor_intact(conn, target) and _pending(conn, target) == admins["admin"][0]
        third = _session_of(mdao, clock, a, admins["admin3"])
        issued = _approve(mdao, clock, third, admins["admin3"], target)  # a third, distinct Administrator is the second custodian
        assert issued.custody["custodian_requested"]["user_id"] != issued.custody["custodian_approved"]["user_id"]
        assert str(target) not in (issued.custody["custodian_requested"]["user_id"], issued.custody["custodian_approved"]["user_id"])

    def test_a_pending_request_with_no_recorded_attestation_cannot_be_approved(self, conn, mdao, world, clock, admins):
        """A request recorded before this decision (or written by hand) carries no attestation in the audit log: it is refused, a new
        request is needed. Nothing is approved on the strength of a claim nobody made."""
        a, target = world["a"], admins["orderer"][0]
        second = _session_of(mdao, clock, a, admins["admin2"])
        conn.execute(
            "UPDATE users SET mfa_recovery_requested_by = %s, mfa_recovery_requested_at = %s WHERE user_id = %s",
            (admins["admin"][0], clock.now(), target),
        )
        conn.commit()
        with pytest.raises(IdentityVerificationError):
            _approve(mdao, clock, second, admins["admin2"], target)
        assert _factor_intact(conn, target)

    def test_only_administrators_and_only_of_this_organisation(self, conn, mdao, world, clock, admins):
        a = world["a"]
        orderer = _session_of(mdao, clock, a, admins["orderer"])
        with pytest.raises(AuthorizationError):
            _request(mdao, clock, orderer, admins["orderer"], admins["admin2"][0])
        assert _pending(conn, admins["admin2"][0]) is None


class TestOverHttp:
    @pytest.fixture()
    def http_world(self, conn, mdao, world, people, admins, legacy_http, monkeypatch):
        monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", KEY)
        return legacy_http

    @staticmethod
    def _login(client, org, email, password, secret):
        import pyotp

        from clinical.auth_endpoints import _LOGIN_THROTTLE

        _LOGIN_THROTTLE.reset()
        response = client.post(
            "/auth/login", json={"email": email, "org_id": str(org), "password": password, "totp_code": pyotp.TOTP(secret).now()}
        )
        assert response.status_code == 204, response.text

    @staticmethod
    def _body(secret, method="video_id_check", offset=30, **over):
        import time

        import pyotp

        body = {"method": method, "reference": "TICKET-9", "verified_by": "Ward manager", "totp_code": pyotp.TOTP(secret).at(time.time() + offset)}
        body.update(over)
        return body

    def test_the_routes_refuse_without_the_attestation_or_the_code_with_fixed_texts_and_never_echo(self, conn, world, admins, http_world):
        a, target = world["a"], admins["orderer"][0]
        self._login(http_world, a, "priv@org.test", "password", admins["admin"][3])
        url = f"/admin/users/{target}/mfa-recovery/request"
        none = http_world.post(url)
        assert none.status_code == 409 and "identity verification is required" in none.json()["detail"]
        for bad in ({"method": "nonsense"}, {"reference": ""}, {"verified_by": " "}):
            body = self._body(admins["admin"][3], **bad)
            r = http_world.post(url, json=body)
            assert r.status_code == 409 and "identity verification is required" in r.json()["detail"], (bad, r.text)
            assert body["totp_code"] not in r.text
        wrong = self._body(admins["admin"][3], totp_code="135790")
        r = http_world.post(url, json=wrong)
        assert r.status_code == 403 and r.json() == {"detail": "A fresh second-factor code of your own is required for this action."}
        assert "135790" not in r.text
        assert _pending(conn, target) is None
        assert http_world.post(url, json={**self._body(admins["admin"][3]), "extra": 1}).status_code == 422
        ok = http_world.post(url, json=self._body(admins["admin"][3]))
        assert ok.status_code == 204, ok.text
        assert _pending(conn, target) == admins["admin"][0]

    def test_the_whole_flow_over_http_records_both_custodians(self, conn, world, admins, http_world):
        a, target = world["a"], admins["orderer"][0]
        self._login(http_world, a, "priv@org.test", "password", admins["admin"][3])
        assert http_world.post(f"/admin/users/{target}/mfa-recovery/request", json=self._body(admins["admin"][3], "in_person_id_check")).status_code == 204
        http_world.cookies.clear()
        self._login(http_world, a, "admin2@org.test", "admin2-pass-1", admins["admin2"][3])
        approved = http_world.post(f"/admin/users/{target}/mfa-recovery/approve", json=self._body(admins["admin2"][3], "hospital_hr_confirmation"))
        assert approved.status_code == 201 and approved.json()["code"]
        row = conn.execute(
            "SELECT details FROM audit_log WHERE org_id = %s AND action = 'mfa_recovery_approved' AND outcome = 'success'", (a,)
        ).fetchone()[0]
        assert row["custody"]["custodian_requested"]["identity_verification"]["method"] == "in_person_id_check"
        assert row["custody"]["custodian_approved"]["identity_verification"]["method"] == "hospital_hr_confirmation"
        assert approved.json()["code"] not in json.dumps(row) and "totp_code" not in json.dumps(row)
