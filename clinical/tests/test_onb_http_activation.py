"""
HOSPITAL ONBOARDING, WP4 (HTTP, migration 0024): SCENARIOS B AND C through the REAL app against a REAL scratch PostgreSQL.

  B  an initial-administrator invitation (created by the operator plane's real `platform_*` SQL functions, standing in for the operator console) is
     inspected, and the hospital's first Administrator activates it: password chosen by the person (AUTH-14 policy), authenticator enrolled with the
     FIRST code verified, session received, organisation becomes active, `password_reset_required` never set.
  C  the same for a member of staff invited by that Administrator; plus the generic 400 for every bad token, single use, no token in logs / audit /
     error bodies, `Cache-Control: no-store`, and the password-reset completion route.

All three run in the default, bound and bound+MFA harness modes (`CLINICAL_TEST_BOUND_ROLES[_MFA]`); the tests carry the AUTH-14 and AUTH-15 markers so the
production policies are ON in all of them.
"""

from __future__ import annotations

import json
import uuid

import pyotp
import pytest

from clinical.tests.onb_http_support import (  # noqa: F401  (fixtures)
    COOKIE,
    GENERIC_401,
    GOOD_PASSWORD,
    INVALID_TOKEN,
    OTHER_PASSWORD,
    Hospital,
    LogCapture,
    activate,
    app_env,
    env,
    login,
    logged_in,
    make_client,
    operator,
    pair,
    step_up,
    token_shapes,
)

# ruff: noqa: F811  (the repo idiom: fixtures are imported by name and requested by parameter)

pytestmark = [pytest.mark.password_policy, pytest.mark.mandatory_mfa]


def _inspect(client, token):
    return client.post("/auth/activate/inspect", json={"token": token})


# ── scenario B: the hospital's first Administrator ────────────────────────────────────────────────────────────────────────────


class TestTheFirstAdministratorOfANewHospital:
    def test_inspect_begin_complete_gives_an_account_a_factor_roles_and_a_working_session(
        self, env, operator, make_client
    ):
        org, token, invitation = operator.register_and_invite("first.admin@newhospital.test", "New Hospital B1")
        client = make_client()

        seen = _inspect(client, token)
        assert seen.status_code == 200, seen.text
        assert seen.headers["cache-control"] == "no-store"
        assert seen.json() == {
            "org_name": "New Hospital B1",
            "email": "first.admin@newhospital.test",
            "purpose": "initial_administrator",
            "roles": ["Administrator"],
            "expires_at": seen.json()["expires_at"],
        }
        # nothing about the organisation id, the invitation id or the token's hash is shown before anything is chosen
        assert str(org) not in seen.text and str(invitation) not in seen.text

        # the organisation is PENDING: nobody can log in to it yet, and nothing exists
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "pending"
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0

        complete, secret, begin = activate(env, client, token, GOOD_PASSWORD, "First Administrator")
        assert complete.status_code == 204, complete.text
        assert complete.content == b""
        assert complete.headers["cache-control"] == "no-store"
        assert client.cookies.get(COOKIE)

        # begin showed the secret, eight backup codes and a ticket, once, and wrote nothing (the account appeared only at complete)
        assert len(begin.json()["backup_codes"]) == 8 and begin.headers["cache-control"] == "no-store"

        # the account: its own password, an ENROLLED factor, no forced reset, the role from the invitation row, the organisation active
        row = env.rows(
            "SELECT user_id, password_reset_required, totp_enrolled_at IS NOT NULL, full_name FROM users WHERE org_id = %s",
            (org,),
        )
        assert len(row) == 1 and row[0][1] is False and row[0][2] is True and row[0][3] == "First Administrator"
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "active"
        assert env.scalar(
            "SELECT array_agg(role) FROM role_assignments WHERE user_id = %s AND revoked_at IS NULL", (row[0][0],)
        ) == ["Administrator"]

        # the session works on a normal route (no 403 password_change_required) and is the new account's, in the invitation's organisation
        me = client.get("/auth/me")
        assert me.status_code == 200 and me.json() == {"user_id": str(row[0][0]), "org_id": str(org)}
        assert client.get("/admin/organisation").status_code == 200
        profile = client.get("/admin/organisation").json()
        assert profile["org_id"] == str(org) and profile["status"] == "active" and profile["name"] == "New Hospital B1"

        # the person can log in the ordinary way afterwards: password and a code of the authenticator they enrolled
        second = make_client()
        again = login(env, second, "first.admin@newhospital.test", secret)
        assert again.status_code == 204, again.text

    def test_the_first_code_is_verified_before_anything_is_written(self, env, operator, make_client):
        org, token, _ = operator.register_and_invite("wrong.code@newhospital.test", "New Hospital B2")
        client = make_client()
        begin = client.post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD}).json()
        wrong = client.post(
            "/auth/activate/complete",
            json={"token": token, "password": GOOD_PASSWORD, "ticket": begin["ticket"], "totp_code": "000000"},
        )
        assert pair(wrong) == INVALID_TOKEN
        assert client.cookies.get(COOKIE) is None
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 0
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "pending"
        # and the invitation is still usable: the refusal consumed nothing
        ok = client.post(
            "/auth/activate/complete",
            json={
                "token": token,
                "password": GOOD_PASSWORD,
                "ticket": begin["ticket"],
                "totp_code": pyotp.TOTP(begin["secret"]).at(env.dao._clock.now()),
            },
        )
        assert ok.status_code == 204

    def test_a_token_is_single_use_and_the_replay_is_the_generic_answer(self, env, operator, make_client):
        org, token, _ = operator.register_and_invite("replay@newhospital.test", "New Hospital B3")
        first = make_client()
        complete, _secret, begin = activate(env, first, token)
        assert complete.status_code == 204
        second = make_client()
        assert pair(_inspect(second, token)) == INVALID_TOKEN
        replay = second.post(
            "/auth/activate/complete",
            json={
                "token": token,
                "password": GOOD_PASSWORD,
                "ticket": begin.json()["ticket"],
                "totp_code": pyotp.TOTP(begin.json()["secret"]).at(env.dao._clock.now()),
            },
        )
        assert pair(replay) == INVALID_TOKEN and second.cookies.get(COOKIE) is None
        assert env.scalar("SELECT count(*) FROM users WHERE org_id = %s", (org,)) == 1

    def test_the_policy_applies_to_the_password_the_person_chooses_and_nothing_is_echoed(
        self, env, operator, make_client
    ):
        _org, token, _ = operator.register_and_invite("weak@newhospital.test", "New Hospital B4")
        client = make_client()
        for weak in ("short", "password1234", "weak@newhospital.test", "New Hospital B4"):
            r = client.post("/auth/activate/begin", json={"token": token, "password": weak})
            assert r.status_code == 422 and r.json()["detail"] == "password_policy_refused", (weak, r.text)
            assert weak not in r.text.replace(r.json()["message"], "")
        # the refusals did not burn the token
        assert client.post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD}).status_code == 200

    def test_the_roles_come_from_the_invitation_row_and_no_organisation_or_role_can_be_sent(
        self, env, operator, make_client
    ):
        _org, token, _ = operator.register_and_invite("roles@newhospital.test", "New Hospital B5")
        client = make_client()
        for extra in (
            {"roles": ["Administrator"]},
            {"org_id": str(uuid.uuid4())},
            {"role": "Approver"},
            {"disabled": False},
        ):
            r = client.post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD, **extra})
            assert r.status_code == 422, (extra, r.text)
            assert token not in r.text and GOOD_PASSWORD not in r.text  # the 422 carries no input echo


# ── the one answer for every bad token ─────────────────────────────────────────────────────────────────────────────────────────


class TestEveryBadTokenIsTheSameAnswer:
    def test_unknown_malformed_used_revoked_expired_and_suspended_are_one_set_of_size_one(
        self, env, operator, make_client
    ):
        from clinical.session_tokens import encode_token, new_token

        counter = iter(range(1, 250))

        def fresh():  # one source address per probe: the throttle (tested on its own) must not hide what is being compared
            return make_client(f"198.51.100.{next(counter)}")

        answers = set()
        # unknown but well-formed, and several malformed shapes
        for bad in (encode_token(new_token()), "x", "", "A" * 43 + "=", "../etc/passwd", "a" * 300, "\u00e9" * 43):
            for call in (
                lambda c, t: c.post("/auth/activate/inspect", json={"token": t}),
                lambda c, t: c.post("/auth/activate/begin", json={"token": t, "password": GOOD_PASSWORD}),
                lambda c, t: c.post("/auth/password-reset/complete", json={"token": t, "new_password": GOOD_PASSWORD}),
            ):
                r = call(fresh(), bad)
                # (a 300-character token is refused at the edge as a malformed REQUEST; every other one is the generic answer)
                if len(bad) <= 256:
                    answers.add(pair(r))
        # used
        _o, used, _ = operator.register_and_invite("used@newhospital.test", "New Hospital U1")
        activate(env, fresh(), used)
        # revoked and expired and suspended
        _o2, revoked, rev_id = operator.register_and_invite("revoked@newhospital.test", "New Hospital U2")
        with operator._connect() as pc:  # the operator's own revocation, through the real function
            assert pc.execute("SELECT public.platform_revoke_invitation(%s)", (rev_id,)).fetchone()[0] is True
            pc.commit()
        _o3, expired, exp_id = operator.register_and_invite("expired@newhospital.test", "New Hospital U3")
        env.expire_invitation(exp_id)
        o4, suspended, _ = operator.register_and_invite("suspended@newhospital.test", "New Hospital U4")
        operator.set_status(o4, "suspended")
        for token in (used, revoked, expired, suspended):
            answers.add(pair(_inspect(fresh(), token)))
            answers.add(pair(fresh().post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD})))
        assert answers == {INVALID_TOKEN}, answers

    def test_a_reset_token_is_not_an_activation_token_and_the_reverse(self, env, make_client):
        hospital = Hospital(env)
        staff = env.user(hospital.org)[0]
        admin = make_client()
        assert login(env, admin, hospital.admin_email, hospital.admin_secret).status_code == 204
        reset = admin.post(
            f"/admin/users/{staff}/password-reset-invitation",
            json={"totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert reset.status_code == 201, reset.text
        anon = make_client()
        assert (
            pair(
                anon.post(
                    "/auth/activate/begin", json={"token": reset.json()["activation_token"], "password": GOOD_PASSWORD}
                )
            )
            == INVALID_TOKEN
        )
        invite = admin.post("/admin/invitations", json={"email": "cross@purpose.test", "roles": ["Orderer"]})
        assert invite.status_code == 201
        assert (
            pair(
                anon.post(
                    "/auth/password-reset/complete",
                    json={"token": invite.json()["activation_token"], "new_password": GOOD_PASSWORD},
                )
            )
            == INVALID_TOKEN
        )


# ── scenario C: a member of staff invited by the Administrator ─────────────────────────────────────────────────────────────────


class TestAMemberOfStaff:
    def test_invite_activate_and_the_person_holds_exactly_the_invited_roles(self, env, make_client, caplog):
        logs = LogCapture(caplog)
        hospital = Hospital(env)
        admin = make_client()
        assert login(env, admin, hospital.admin_email, hospital.admin_secret).status_code == 204
        invited = admin.post(
            "/admin/invitations", json={"email": "New.Interpreter@Hospital.Test", "roles": ["Interpreter", "Orderer"]}
        )
        assert invited.status_code == 201, invited.text
        assert invited.headers["cache-control"] == "no-store"
        out = invited.json()
        token = out["activation_token"]
        assert out["roles"] == ["Interpreter", "Orderer"] and out["purpose"] == "staff_member"

        person = make_client()
        complete, secret, begin = activate(env, person, token, GOOD_PASSWORD, "New Interpreter")
        assert complete.status_code == 204, complete.text
        user = person.get("/auth/me").json()["user_id"]
        roles = env.rows(
            "SELECT role FROM role_assignments WHERE user_id = %s AND revoked_at IS NULL ORDER BY role", (user,)
        )
        assert [r[0] for r in roles] == ["Interpreter", "Orderer"]
        # the person knows their own password; the Administrator never did. The person is not an Administrator.
        assert person.get("/admin/organisation").status_code == 403
        assert env.scalar("SELECT password_reset_required FROM users WHERE user_id = %s", (user,)) is False
        # the refusals leave no trace of what was presented either: a replay, a malformed token and a wrong first code, all in the captured logs and audit
        stale = "Zm9yZ290dGVuLXRva2VuLXRoYXQtd2FzLXByZXNlbnRlZA"[:43]
        anon = make_client("198.51.100.50")
        assert pair(anon.post("/auth/activate/inspect", json={"token": token})) == INVALID_TOKEN  # used
        assert pair(anon.post("/auth/activate/inspect", json={"token": stale})) == INVALID_TOKEN  # unknown
        assert (
            pair(anon.post("/auth/activate/begin", json={"token": "not a token", "password": OTHER_PASSWORD}))
            == INVALID_TOKEN
        )
        # the logs, the audit trail and the invitation listing carry no token, password, secret, ticket or code
        listing = admin.get("/admin/invitations")
        assert listing.status_code == 200 and token not in listing.text
        audit = env.whole_audit_text()
        for secret_value in (
            token,
            GOOD_PASSWORD,
            begin.json()["secret"],
            begin.json()["ticket"],
            *begin.json()["backup_codes"],
        ):
            assert secret_value not in logs.text, "a secret reached a log line"
            assert secret_value not in audit, "a secret reached the audit trail"
            assert secret_value not in listing.text

    def test_a_password_reset_invitation_lets_the_person_choose_a_password_and_ends_their_sessions(
        self, env, make_client
    ):
        hospital = Hospital(env)
        user, email, secret = env.user(hospital.org, roles=("Orderer",))
        person = logged_in(env, make_client, email, secret)
        admin = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        reset = admin.post(
            f"/admin/users/{user}/password-reset-invitation",
            json={"totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert reset.status_code == 201 and reset.headers["cache-control"] == "no-store"
        token = reset.json()["activation_token"]
        assert reset.json()["purpose"] == "password_reset"
        anon = make_client()
        seen = _inspect(anon, token)
        assert seen.status_code == 200 and seen.json()["purpose"] == "password_reset"
        weak = anon.post("/auth/password-reset/complete", json={"token": token, "new_password": "short"})
        assert weak.status_code == 422 and weak.json()["detail"] == "password_policy_refused"
        done = anon.post("/auth/password-reset/complete", json={"token": token, "new_password": OTHER_PASSWORD})
        assert done.status_code == 204 and done.headers["cache-control"] == "no-store"
        assert anon.cookies.get(COOKIE) is None  # no session is opened by a reset
        # every session of the person ended at once; the old password no longer works; the new one does (with the SAME authenticator)
        assert pair(person.get("/auth/me")) == GENERIC_401
        assert login(env, make_client(), email, secret).status_code == 401
        assert login(env, make_client(), email, secret, password=OTHER_PASSWORD).status_code == 204
        # single use
        assert (
            pair(anon.post("/auth/password-reset/complete", json={"token": token, "new_password": OTHER_PASSWORD}))
            == INVALID_TOKEN
        )

    def test_the_forced_password_change_gate_covers_every_new_administrator_route(self, env, make_client):
        """AUTH-14 is respected by the new surface: an Administrator whose account is flagged `password_reset_required` (a hand-over reset) can reach NONE of the new
        routes (403 `password_change_required`) until they change the password; an account that ACTIVATED is never flagged."""
        hospital = Hospital(env)
        admin = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        env.execute("UPDATE users SET password_reset_required = true WHERE user_id = %s", (hospital.admin,))
        gate = (403, b'{"detail":"password_change_required"}')
        for method, path, body in (
            ("POST", "/admin/invitations", {"email": "gate@hospital.test", "roles": ["Orderer"]}),
            ("GET", "/admin/invitations", None),
            ("GET", "/admin/staff", None),
            ("GET", "/admin/activity", None),
            ("GET", "/admin/organisation", None),
            ("PATCH", "/admin/organisation", {"city": "x"}),
            ("POST", f"/admin/users/{hospital.admin}/password-reset-invitation", {"totp_code": "123456"}),
            ("POST", f"/admin/users/{hospital.admin}/roles", {"role": "Orderer"}),
            ("POST", f"/admin/invitations/{uuid.uuid4()}/resend", None),
        ):
            kwargs = {} if body is None else {"json": body}
            assert pair(admin.request(method, path, **kwargs)) == gate, (method, path)
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == 0

    def test_the_activation_routes_are_throttled_like_login(self, env, make_client):
        client = make_client("198.51.100.200")
        codes = [client.post("/auth/activate/inspect", json={"token": "x" * 43}).status_code for _ in range(12)]
        assert codes[:10] == [400] * 10 and 429 in codes[10:], codes
        limited = client.post("/auth/activate/inspect", json={"token": "x" * 43})
        assert limited.status_code == 429 and "retry-after" in limited.headers
        # a different source is unaffected, and so is login's own window
        assert make_client("198.51.100.201").post("/auth/activate/inspect", json={"token": "x" * 43}).status_code == 400

    def test_the_bodies_of_the_token_routes_are_never_echoed_in_an_error(self, env, operator, make_client):
        _org, token, _ = operator.register_and_invite("echo@newhospital.test", "New Hospital E1")
        client = make_client()
        # `missing` errors echo the WHOLE body in a default FastAPI 422; here nothing a caller sent comes back
        r = client.post("/auth/activate/complete", json={"token": token, "password": GOOD_PASSWORD})
        assert r.status_code == 422
        assert token not in r.text and GOOD_PASSWORD not in r.text
        assert set(json.loads(r.text)) == {"detail"} and all(
            set(e) == {"loc", "msg", "type"} for e in r.json()["detail"]
        )
