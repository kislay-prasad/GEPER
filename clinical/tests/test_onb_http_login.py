"""
HOSPITAL ONBOARDING, WP4 (HTTP, migration 0024; design 2c): ORGANISATION-AWARE STAFF LOGIN through the REAL app against a REAL scratch PostgreSQL.

`POST /auth/login` with NO `org_id` resolves the organisation from the verified account; with one it is the legacy path. What is pinned here:

  * the organisation is OPTIONAL and the unchanged legacy contract still works;
  * one account -> 204 + cookie; the same person in two organisations -> 409 `organisation_choice_required` ONLY after the password opened both (no cookie), then
    `org_id` of one of them finishes the login; a password that opens only one account simply logs into it;
  * EVERYTHING ELSE that fails is the ONE 401 (status and bytes): unknown address, wrong password (one or two accounts behind the address), locked, deactivated,
    suspended / pending organisation, an `org_id` that is not the person's;
  * the only other differentiated answer, 403 `second_factor_enrolment_required`, also needs the password;
  * bounded timing: the unknown address, the wrong password and the two-account address cost the same three bcrypt verifications;
  * the lock-out and the per-source throttle are preserved, and a login to one organisation never locks the person's account in another.
"""

from __future__ import annotations

import statistics
import time
import uuid

import pytest

from clinical.tests.onb_http_support import (  # noqa: F401  (fixtures)
    COOKIE,
    GENERIC_401,
    GOOD_PASSWORD,
    OTHER_PASSWORD,
    Hospital,
    app_env,
    env,
    login,
    make_client,
    operator,
    pair,
)

# ruff: noqa: F811  (the repo idiom: fixtures are imported by name and requested by parameter)

pytestmark = [pytest.mark.password_policy, pytest.mark.mandatory_mfa]


def _two_organisation_person(env, password_a=GOOD_PASSWORD, password_b=GOOD_PASSWORD):
    a, b = Hospital(env), Hospital(env)
    email = f"both-{uuid.uuid4().hex[:8]}@hospital.test"
    ua, _e, secret_a = env.user(a.org, email, ("Orderer",), password=password_a)
    ub, _e, secret_b = env.user(b.org, email, ("Orderer",), password=password_b)
    return a, b, email, (ua, secret_a), (ub, secret_b)


class TestTheOrganisationIsOptional:
    def test_one_account_logs_in_with_and_without_an_organisation(self, env, make_client):
        hospital = Hospital(env)
        _u, email, secret = env.user(hospital.org, roles=("Orderer",))
        without = make_client()
        r = login(env, without, email, secret)
        assert r.status_code == 204 and r.content == b"" and without.cookies.get(COOKIE)
        with_org = make_client()
        assert login(env, with_org, email, secret, org=hospital.org).status_code == 204
        assert (
            without.get("/auth/me").json()["org_id"] == str(hospital.org) == with_org.get("/auth/me").json()["org_id"]
        )
        # case of the address does not matter
        assert login(env, make_client(), email.upper(), secret).status_code == 204

    def test_the_address_is_resolved_to_the_one_organisation_whose_password_opened_it(self, env, make_client):
        a, b, email, (ua, sa), (ub, sb) = _two_organisation_person(env, GOOD_PASSWORD, OTHER_PASSWORD)
        c1 = make_client()
        assert login(env, c1, email, sa, password=GOOD_PASSWORD).status_code == 204
        assert c1.get("/auth/me").json()["org_id"] == str(a.org)
        c2 = make_client()
        assert login(env, c2, email, sb, password=OTHER_PASSWORD).status_code == 204
        assert c2.get("/auth/me").json()["org_id"] == str(b.org)


class TestTheChoiceAppearsOnlyAfterThePasswordWasProven:
    def test_two_organisations_with_one_password_is_a_409_naming_only_those_two_and_no_cookie(self, env, make_client):
        a, b, email, (ua, sa), (ub, sb) = _two_organisation_person(env)
        client = make_client()
        r = login(env, client, email, sa)
        assert r.status_code == 409, r.text
        assert r.headers["cache-control"] == "no-store"
        body = r.json()
        assert set(body) == {"detail", "organisations"} and body["detail"] == "organisation_choice_required"
        names = {(o["org_id"], o["name"]) for o in body["organisations"]}
        assert names == {
            (str(a.org), env.scalar("SELECT name FROM organisations WHERE org_id = %s", (a.org,))),
            (str(b.org), env.scalar("SELECT name FROM organisations WHERE org_id = %s", (b.org,))),
        }
        assert all(set(o) == {"org_id", "name"} for o in body["organisations"]) and client.cookies.get(COOKIE) is None
        # the choice is finished with the organisation id AND that account's own factor
        chosen = make_client()
        done = login(env, chosen, email, sb, org=b.org)
        assert done.status_code == 204 and chosen.get("/auth/me").json()["org_id"] == str(b.org)
        # the wrong factor for the chosen organisation is the generic refusal
        assert pair(login(env, make_client(), email, sa, org=b.org)) == GENERIC_401

    def test_without_the_password_nobody_learns_that_two_organisations_exist(self, env, make_client):
        _a, _b, email, (_ua, sa), _ = _two_organisation_person(env)
        solo = Hospital(env)
        _u, solo_email, solo_secret = env.user(solo.org, roles=("Orderer",))
        answers = {
            pair(login(env, make_client(), email, sa, password="a wrong password entirely 99")),
            pair(login(env, make_client(), solo_email, solo_secret, password="a wrong password entirely 99")),
            pair(
                login(
                    env,
                    make_client(),
                    f"nobody-{uuid.uuid4().hex[:6]}@hospital.test",
                    None,
                    password="a wrong password entirely 99",
                    code="123456",
                )
            ),
        }
        assert answers == {GENERIC_401}

    def test_an_organisation_claimed_by_the_client_is_never_trusted_without_the_password(self, env, make_client):
        a, b, _email, _x, _y = _two_organisation_person(env)
        _u, other_email, other_secret = env.user(b.org, roles=("Orderer",))
        # right password, an organisation the person is NOT in
        assert pair(login(env, make_client(), other_email, other_secret, org=a.org)) == GENERIC_401
        assert pair(login(env, make_client(), other_email, other_secret, org=uuid.uuid4())) == GENERIC_401


class TestEveryOtherFailureIsTheOneAnswer:
    def test_unknown_wrong_locked_deactivated_suspended_and_pending_are_a_set_of_size_one(
        self, env, operator, make_client
    ):
        ips = iter(range(1, 250))

        def fresh():  # one source address per attempt: the throttle (tested separately) must not be what is compared
            return make_client(f"198.51.100.{next(ips)}")

        answers = {}
        hospital = Hospital(env)
        _u, email, secret = env.user(hospital.org, roles=("Orderer",))
        answers["unknown"] = pair(login(env, fresh(), "nobody@hospital.test", None, code="123456"))
        answers["wrong password"] = pair(login(env, fresh(), email, secret, password="not the password at all 11"))
        answers["wrong code"] = pair(login(env, fresh(), email, secret, code="000000"))
        # locked: five wrong passwords, then the RIGHT one
        locked_user, locked_email, locked_secret = env.user(hospital.org, roles=("Orderer",))
        for _ in range(5):
            login(env, fresh(), locked_email, locked_secret, org=hospital.org, password="wrong wrong wrong 123")
        answers["locked, right password"] = pair(login(env, fresh(), locked_email, locked_secret))
        # deactivated
        gone, gone_email, gone_secret = env.user(hospital.org, roles=("Orderer",))
        env.execute("UPDATE users SET disabled = true WHERE user_id = %s", (gone,))
        answers["deactivated, right password"] = pair(login(env, fresh(), gone_email, gone_secret))
        # suspended organisation, right password
        s_hospital = Hospital(env)
        _s, s_email, s_secret = env.user(s_hospital.org, roles=("Orderer",))
        operator.set_status(s_hospital.org, "suspended")
        answers["suspended organisation"] = pair(login(env, fresh(), s_email, s_secret))
        answers["suspended organisation with org_id"] = pair(login(env, fresh(), s_email, s_secret, org=s_hospital.org))
        # pending organisation (registered, never activated) cannot even have a user through the platform; make one the way the owner could
        p_org, _token, _inv = operator.register_and_invite("pending.admin@pending.test", "Pending Hospital")
        assert env.scalar("SELECT status FROM organisations WHERE org_id = %s", (p_org,)) == "pending"
        answers["pending organisation (no account)"] = pair(
            login(env, fresh(), "pending.admin@pending.test", None, code="123456")
        )
        assert set(answers.values()) == {GENERIC_401}, {k: v for k, v in answers.items() if v != GENERIC_401}

    def test_the_organisation_status_follows_the_operator_and_the_person_logs_in_again_after_reactivation(
        self, env, operator, make_client
    ):
        hospital = Hospital(env)
        _u, email, secret = env.user(hospital.org, roles=("Orderer",))
        assert login(env, make_client(), email, secret).status_code == 204
        operator.set_status(hospital.org, "suspended")
        assert pair(login(env, make_client(), email, secret)) == GENERIC_401
        operator.reactivate(hospital.org)
        assert login(env, make_client(), email, secret).status_code == 204

    def test_more_than_three_accounts_behind_one_address_need_the_organisation(self, env, make_client):
        email = f"many-{uuid.uuid4().hex[:6]}@hospital.test"
        people = []
        for _ in range(4):
            hospital = Hospital(env)
            _u, _e, secret = env.user(hospital.org, email, ("Orderer",))
            people.append((hospital, secret))
        assert pair(login(env, make_client(), email, people[0][1])) == GENERIC_401
        ok = make_client()
        assert login(env, ok, email, people[0][1], org=people[0][0].org).status_code == 204


class TestTheSecondFactorAnswersNeedThePassword:
    def test_an_account_with_no_factor_is_a_403_only_after_the_password_and_never_has_a_session(self, env, make_client):
        hospital = Hospital(env)
        _u, email, _s = env.user(hospital.org, roles=("Orderer",), factor=False)
        right = make_client()
        r = login(env, right, email, None)
        assert (r.status_code, r.json()) == (403, {"detail": "second_factor_enrolment_required"}) and right.cookies.get(
            COOKIE
        ) is None
        assert pair(login(env, make_client(), email, None, password="wrong wrong wrong 123")) == GENERIC_401
        # the same with the organisation named
        assert login(env, make_client(), email, None, org=hospital.org).status_code == 403

    def test_a_missing_code_for_an_enrolled_account_is_the_generic_refusal(self, env, make_client):
        hospital = Hospital(env)
        _u, email, secret = env.user(hospital.org, roles=("Orderer",))
        assert pair(login(env, make_client(), email, None, code=None)) == GENERIC_401


class TestLockoutAndThrottleArePreserved:
    def test_five_wrong_passwords_lock_the_account_and_the_right_one_is_then_refused(self, env, make_client):
        hospital = Hospital(env)
        user, email, secret = env.user(hospital.org, roles=("Orderer",))
        for _ in range(5):
            assert pair(login(env, make_client(), email, secret, password="wrong wrong wrong 123")) == GENERIC_401
        assert env.scalar("SELECT locked_until IS NOT NULL FROM users WHERE user_id = %s", (user,)) is True
        assert pair(login(env, make_client(), email, secret)) == GENERIC_401

    def test_a_login_to_one_organisation_never_counts_against_the_same_person_in_another(self, env, make_client):
        a, b, email, (ua, sa), (ub, sb) = _two_organisation_person(env, GOOD_PASSWORD, OTHER_PASSWORD)
        for _ in range(3):
            assert login(env, make_client(), email, sa, password=GOOD_PASSWORD).status_code == 204
        assert env.scalar("SELECT failed_login_attempts FROM users WHERE user_id = %s", (ub,)) == 0
        # a wrong password counts ONCE against each account the address names (no candidate matched)
        login(env, make_client(), email, sa, password="wrong wrong wrong 123")
        assert env.scalar("SELECT failed_login_attempts FROM users WHERE user_id = %s", (ua,)) == 1
        assert env.scalar("SELECT failed_login_attempts FROM users WHERE user_id = %s", (ub,)) == 1

    def test_the_source_throttle_still_answers_429_with_retry_after(self, env, make_client):
        client = make_client("198.51.100.99")
        codes = [client.post("/auth/login", json={"email": "x@y.test", "password": "p"}).status_code for _ in range(12)]
        assert codes[:10] == [401] * 10 and codes[10:] == [429, 429], codes
        assert "retry-after" in client.post("/auth/login", json={"email": "x@y.test", "password": "p"}).headers


class TestBoundedTiming:
    def test_the_unknown_address_the_wrong_password_and_the_two_account_address_cost_the_same(self, env, make_client):
        """Each refusal spends three bcrypt verifications at the production cost; the accounts here carry production-cost hashes so the comparison is real."""
        from clinical.data_access import BcryptHasher

        real_hash = BcryptHasher().hash(GOOD_PASSWORD)
        a, b, email2, (ua, _sa), (ub, _sb) = _two_organisation_person(env)
        solo = Hospital(env)
        su, solo_email, solo_secret = env.user(solo.org, roles=("Orderer",))
        for user in (ua, ub, su):
            env.execute("UPDATE users SET password_hash = %s WHERE user_id = %s", (real_hash, user))
        samples = {"unknown": [], "wrong-one": [], "wrong-two": []}
        for i in range(4):
            for name, address in (
                ("unknown", f"nobody-{i}@hospital.test"),
                ("wrong-one", solo_email),
                ("wrong-two", email2),
            ):
                client = make_client(f"198.51.100.{10 + i}")
                started = time.perf_counter()
                r = client.post(
                    "/auth/login", json={"email": address, "password": "wrong wrong wrong 123", "totp_code": "000000"}
                )
                samples[name].append(time.perf_counter() - started)
                assert pair(r) == GENERIC_401
        medians = {k: statistics.median(v) for k, v in samples.items()}
        assert max(medians.values()) / min(medians.values()) < 1.6, medians


class TestTheRequestShape:
    def test_org_id_stays_accepted_as_a_uuid_only_and_nothing_else_is_an_organisation(self, env, make_client):
        client = make_client()
        assert (
            client.post("/auth/login", json={"email": "a@b.test", "password": "p", "org_id": "not-a-uuid"}).status_code
            == 422
        )
        assert (
            client.post("/auth/login", json={"email": "a@b.test", "password": "p", "org_id": None}).status_code == 401
        )
        assert client.post("/auth/login", json={"password": "p"}).status_code == 422
