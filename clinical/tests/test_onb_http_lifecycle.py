"""
HOSPITAL ONBOARDING, WP4 (HTTP, migration 0024): SCENARIO G -- deactivated users and suspended organisations LOSE ACCESS IMMEDIATELY, through the REAL app against a real
scratch PostgreSQL. "Immediately" means: the very next request made with a session that was valid a moment ago is the one generic 401, on every kind of route, whether the
credential is presented as the cookie or as a bearer header; nothing waits for an idle timeout. The operator's suspension is performed by the real `platform_*` SQL
functions (standing in for the operator console); the Administrator's deactivation is a real HTTP request.
"""

from __future__ import annotations

import pytest

from clinical.tests.onb_http_support import (  # noqa: F401  (fixtures)
    COOKIE,
    GENERIC_401,
    INVALID_TOKEN,
    GOOD_PASSWORD,
    Hospital,
    activate,
    app_env,
    env,
    login,
    logged_in,
    make_client,
    operator,
    pair,
    step_up,
)

# ruff: noqa: F811  (the repo idiom: fixtures are imported by name and requested by parameter)

pytestmark = [pytest.mark.password_policy, pytest.mark.mandatory_mfa]

# a sample of every KIND of staff route: identity, a clinical read, an exception read, an administrative read and an administrative write
PROBES = (
    ("GET", "/auth/me", None),
    ("GET", "/clinic/patients", None),
    ("GET", "/exceptions/worklist", None),
    ("GET", "/admin/users", None),
    ("GET", "/admin/staff", None),
    ("POST", "/admin/invitations", {"email": "late@hospital.test", "roles": ["Orderer"]}),
    ("PATCH", "/admin/organisation", {"city": "late"}),
    ("POST", "/auth/logout", None),
)


def _probe(client, headers=None):
    answers = {}
    for method, path, body in PROBES:
        kwargs = {"headers": headers} if headers else {}
        if body is not None:
            kwargs["json"] = body
        answers[f"{method} {path}"] = pair(client.request(method, path, **kwargs))
    return answers


class TestADeactivatedUserLosesAccessAtOnce:
    def test_the_very_next_request_is_the_one_generic_401_on_every_kind_of_route(self, env, make_client):
        hospital = Hospital(env)
        user, email, secret = env.user(hospital.org, roles=("Administrator", "Orderer"))
        admin = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        person = logged_in(env, make_client, email, secret)
        # a bearer-header credential too (the cookie value is the whole credential)
        token = person.cookies.get(COOKIE)
        assert (
            person.get("/auth/me").status_code == 200
            and make_client().get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        )
        assert admin.post(f"/admin/users/{user}/disabled", json={"disabled": True}).status_code == 204
        for name, answer in _probe(person).items():
            assert answer == GENERIC_401, (name, answer)
        for name, answer in _probe(make_client(), headers={"Authorization": f"Bearer {token}"}).items():
            assert answer == GENERIC_401, (name, answer)
        assert pair(login(env, make_client(), email, secret)) == GENERIC_401
        # reactivation does not resurrect the old session: the person logs in again
        assert admin.post(f"/admin/users/{user}/disabled", json={"disabled": False}).status_code == 204
        assert pair(person.get("/auth/me")) == GENERIC_401
        assert login(env, make_client(), email, secret).status_code == 204

    def test_an_administrator_deactivated_by_a_colleague_cannot_do_one_more_administrative_thing(
        self, env, make_client
    ):
        hospital = Hospital(env)
        second, email, secret = env.user(hospital.org, roles=("Administrator",))
        first = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        other = logged_in(env, make_client, email, secret)
        assert other.get("/admin/users").status_code == 200
        assert first.post(f"/admin/users/{second}/disabled", json={"disabled": True}).status_code == 204
        for name, answer in _probe(other).items():
            assert answer == GENERIC_401, (name, answer)
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE email = 'late@hospital.test'") == 0

    def test_a_pending_invitation_of_a_deactivated_inviter_can_no_longer_be_activated(self, env, make_client):
        hospital = Hospital(env)
        inviter, email, secret = env.user(hospital.org, roles=("Administrator",))
        inviting = logged_in(env, make_client, email, secret)
        token = inviting.post("/admin/invitations", json={"email": "after@hospital.test", "roles": ["Orderer"]}).json()[
            "activation_token"
        ]
        first = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        assert first.post(f"/admin/users/{inviter}/disabled", json={"disabled": True}).status_code == 204
        # the inviter is no longer an active Administrator: the invitation they issued can no longer be turned into an account (the generic 400)
        anon = make_client()
        begin = anon.post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD})
        if begin.status_code == 200:  # (the data layer re-checks the inviter at the moment of activation)
            data = begin.json()
            import pyotp

            done = anon.post(
                "/auth/activate/complete",
                json={
                    "token": token,
                    "password": GOOD_PASSWORD,
                    "ticket": data["ticket"],
                    "totp_code": pyotp.TOTP(data["secret"]).at(env.dao._clock.now()),
                },
            )
            assert pair(done) == INVALID_TOKEN
        else:
            assert pair(begin) == INVALID_TOKEN
        assert anon.cookies.get(COOKIE) is None
        assert (
            env.scalar(
                "SELECT count(*) FROM users WHERE org_id = %s AND lower(email) = 'after@hospital.test'", (hospital.org,)
            )
            == 0
        )


class TestASuspendedOrganisationLosesAccessAtOnce:
    def test_every_live_session_of_the_hospital_is_refused_on_its_next_request_and_the_other_hospital_is_unaffected(
        self, env, operator, make_client
    ):
        a, b = Hospital(env), Hospital(env)
        _u, a_email, a_secret = env.user(a.org, roles=("Orderer",))
        a_admin = logged_in(env, make_client, a.admin_email, a.admin_secret)
        a_staff = logged_in(env, make_client, a_email, a_secret)
        b_admin = logged_in(env, make_client, b.admin_email, b.admin_secret, ip="203.0.113.91")
        token = a_staff.cookies.get(COOKIE)
        assert all(r[0] == 200 for r in (pair(a_admin.get("/admin/users")), pair(a_staff.get("/auth/me"))))

        ended = operator.set_status(a.org, "suspended")
        assert ended >= 2
        for client in (a_admin, a_staff):
            for name, answer in _probe(client).items():
                assert answer == GENERIC_401, (name, answer)
        for name, answer in _probe(make_client(), headers={"Authorization": f"Bearer {token}"}).items():
            assert answer == GENERIC_401, (name, answer)
        # login is refused (the same generic answer), with and without the organisation named
        assert pair(login(env, make_client(), a_email, a_secret)) == GENERIC_401
        assert pair(login(env, make_client(), a_email, a_secret, org=a.org)) == GENERIC_401
        assert pair(login(env, make_client(), a.admin_email, a.admin_secret)) == GENERIC_401
        # the other hospital never noticed
        assert b_admin.get("/admin/users").status_code == 200

    def test_an_invitation_of_a_suspended_hospital_cannot_be_activated_until_it_is_reactivated(
        self, env, operator, make_client
    ):
        hospital = Hospital(env)
        admin = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        token = admin.post("/admin/invitations", json={"email": "pause@hospital.test", "roles": ["Orderer"]}).json()[
            "activation_token"
        ]
        operator.set_status(hospital.org, "suspended")
        anon = make_client()
        assert pair(anon.post("/auth/activate/inspect", json={"token": token})) == INVALID_TOKEN
        assert (
            pair(anon.post("/auth/activate/begin", json={"token": token, "password": GOOD_PASSWORD})) == INVALID_TOKEN
        )
        # D4: reactivation by a DIFFERENT operator than the one who requested it; the Administrator's old session stays dead
        operator.reactivate(hospital.org)
        assert pair(admin.get("/auth/me")) == GENERIC_401
        assert make_client().post("/auth/activate/inspect", json={"token": token}).status_code == 200
        complete, _secret, _begin = activate(env, make_client(), token)
        assert complete.status_code == 204
        assert login(env, make_client(), hospital.admin_email, hospital.admin_secret).status_code == 204

    def test_a_password_reset_token_of_a_suspended_hospital_is_refused(self, env, operator, make_client):
        hospital = Hospital(env)
        user, _email, _secret = env.user(hospital.org, roles=("Orderer",))
        admin = logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)
        reset = admin.post(
            f"/admin/users/{user}/password-reset-invitation",
            json={"totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert reset.status_code == 201
        operator.set_status(hospital.org, "suspended")
        done = make_client().post(
            "/auth/password-reset/complete",
            json={"token": reset.json()["activation_token"], "new_password": "another good passphrase 12"},
        )
        assert pair(done) == INVALID_TOKEN

    def test_a_pending_hospital_has_no_session_and_no_login_until_its_first_administrator_activates(
        self, env, operator, make_client
    ):
        org, token, _inv = operator.register_and_invite("opening@pending.test", "Opening Hospital")
        assert pair(login(env, make_client(), "opening@pending.test", None, code="123456")) == GENERIC_401
        complete, secret, _begin = activate(env, make_client(), token)
        assert complete.status_code == 204
        assert login(env, make_client(), "opening@pending.test", secret).status_code == 204
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (org,)) == "active"
