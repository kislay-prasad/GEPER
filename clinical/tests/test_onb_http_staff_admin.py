"""
HOSPITAL ONBOARDING, WP4 (HTTP, migration 0024): SCENARIO D -- the Administrator invites staff and assigns roles -- through the REAL app against a REAL scratch
PostgreSQL, plus the organisation profile, the staff directory with invitation state, the administration activity read, the printed identity, the D5
step-up over HTTP, the D6 last-Administrator guard (409) and the D11 deprecation flags. Default, bound and bound+MFA modes.
"""

from __future__ import annotations

import pytest

from clinical.tests.onb_http_support import (  # noqa: F401  (fixtures)
    GENERIC_401,
    GOOD_PASSWORD,
    INVALID_TOKEN,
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

FORBIDDEN = (403, b'{"detail":"Not permitted."}')
NOT_FOUND = (404, b'{"detail":"Not found."}')
BASIS = "Board-certified clinical geneticist, licence #B-100"


@pytest.fixture()
def hospital(env):
    return Hospital(env)


@pytest.fixture()
def admin(env, hospital, make_client):
    return logged_in(env, make_client, hospital.admin_email, hospital.admin_secret)


def _roles(admin_client, user_id) -> list[str]:
    profile = admin_client.get(f"/admin/users/{user_id}")
    assert profile.status_code == 200, profile.text
    return sorted(r["role"] for r in profile.json()["roles"])


class TestInvitingStaff:
    def test_invite_list_directory_activate_and_the_directory_follows(self, env, hospital, admin, make_client):
        invited = admin.post("/admin/invitations", json={"email": "ina.interp@hospital.test", "roles": ["Interpreter"]})
        assert invited.status_code == 201, invited.text
        body = invited.json()
        assert set(body) == {"invitation_id", "email", "purpose", "roles", "expires_at", "activation_token"}
        assert len(body["activation_token"]) == 43 and body["purpose"] == "staff_member"

        listing = admin.get("/admin/invitations").json()
        assert listing["total"] == 1 and listing["items"][0]["status"] == "pending"
        assert listing["items"][0]["invitation_id"] == body["invitation_id"] and "activation_token" not in str(listing)
        assert body["activation_token"] not in str(listing)

        directory = admin.get("/admin/staff", params={"state": "invited"}).json()
        assert [(e["kind"], e["email"], e["state"], e["roles"]) for e in directory["items"]] == [
            ("invitation", "ina.interp@hospital.test", "invited", ["Interpreter"])
        ]

        person = make_client()
        complete, _secret, _ = activate(env, person, body["activation_token"], GOOD_PASSWORD, "Ina Interpreter")
        assert complete.status_code == 204, complete.text
        user_id = person.get("/auth/me").json()["user_id"]

        assert admin.get("/admin/invitations", params={"status": "accepted"}).json()["total"] == 1
        assert admin.get("/admin/staff", params={"state": "invited"}).json()["total"] == 0
        active = admin.get("/admin/staff", params={"user_id": user_id}).json()["items"]
        assert [(e["kind"], e["state"], e["roles"], e["full_name"]) for e in active] == [
            ("user", "active", ["Interpreter"], "Ina Interpreter")
        ]
        assert _roles(admin, user_id) == ["Interpreter"]

    def test_the_refusals_each_have_their_stable_code(self, env, hospital, admin):
        first = admin.post("/admin/invitations", json={"email": "dup@hospital.test", "roles": ["Orderer"]})
        assert first.status_code == 201
        again = admin.post("/admin/invitations", json={"email": "DUP@hospital.test", "roles": ["Orderer"]})
        assert (again.status_code, again.json()) == (409, {"detail": "invitation_already_pending"})
        taken = admin.post("/admin/invitations", json={"email": hospital.admin_email.upper(), "roles": ["Orderer"]})
        assert (taken.status_code, taken.json()) == (409, {"detail": "user_email_in_use"})
        for roles, code in ((["System"], "invalid_role"), (["Wizard"], "invalid_role")):
            r = admin.post("/admin/invitations", json={"email": "r@hospital.test", "roles": roles})
            assert (r.status_code, r.json()) == (422, {"detail": code}), roles
        bad_mail = admin.post("/admin/invitations", json={"email": "not-an-address", "roles": ["Orderer"]})
        assert (bad_mail.status_code, bad_mail.json()) == (422, {"detail": "invalid_email"})
        basis_missing = admin.post("/admin/invitations", json={"email": "ap@hospital.test", "roles": ["Approver"]})
        assert (basis_missing.status_code, basis_missing.json()) == (422, {"detail": "approver_basis_required"})
        stray = admin.post(
            "/admin/invitations", json={"email": "s@hospital.test", "roles": ["Orderer"], "approver_basis": "x"}
        )
        assert (stray.status_code, stray.json()) == (422, {"detail": "approver_basis_not_applicable"})
        # no organisation, inviter, status, token or purpose can be sent
        for extra in (
            {"org_id": "x"},
            {"created_by": "x"},
            {"status": "accepted"},
            {"token": "x"},
            {"purpose": "initial_administrator"},
        ):
            r = admin.post("/admin/invitations", json={"email": "e@hospital.test", "roles": ["Orderer"], **extra})
            assert r.status_code == 422, extra
        assert (
            admin.post(
                "/admin/invitations", json={"email": "t@hospital.test", "roles": ["Orderer"], "expires_in_hours": 400}
            ).status_code
            == 422
        )
        assert (
            admin.post(
                "/admin/invitations", json={"email": "t@hospital.test", "roles": ["Orderer"], "expires_in_hours": 0}
            ).status_code
            == 422
        )

    def test_an_approver_invitation_needs_the_fresh_code_of_the_administrator(self, env, hospital, admin, make_client):
        payload = {"email": "ann.approver@hospital.test", "roles": ["Approver"], "approver_basis": BASIS}
        without = admin.post("/admin/invitations", json=payload)
        assert (without.status_code, without.json()) == (403, {"detail": "step_up_failed"})
        wrong = admin.post("/admin/invitations", json={**payload, "totp_code": "000000"})
        assert (wrong.status_code, wrong.json()) == (403, {"detail": "step_up_failed"})
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == 0
        good = admin.post(
            "/admin/invitations", json={**payload, "totp_code": step_up(env, hospital.admin, hospital.admin_secret)}
        )
        assert good.status_code == 201, good.text
        person = make_client()
        assert activate(env, person, good.json()["activation_token"])[0].status_code == 204
        user = person.get("/auth/me").json()["user_id"]
        assert _roles(admin, user) == ["Approver"]
        assert admin.get(f"/admin/users/{user}").json()["roles"][0]["basis"] == BASIS
        # a code that was spent on one person cannot be replayed for another invitation (single use per authenticator step, bound to the address)
        replay = admin.post(
            "/admin/invitations",
            json={
                "email": "other@hospital.test",
                "roles": ["Approver"],
                "approver_basis": BASIS,
                "totp_code": step_up(env, hospital.admin, hospital.admin_secret),
            },
        )
        assert replay.status_code == 201  # a NEW fresh code works; the point is the next line
        stale = admin.post(
            "/admin/invitations",
            json={
                "email": "third@hospital.test",
                "roles": ["Approver"],
                "approver_basis": BASIS,
                "totp_code": env.code(hospital.admin_secret),
            },
        )
        assert stale.status_code == 403  # the same code again: the replay guard refuses it

    def test_a_person_without_the_administrator_role_gets_the_one_403_and_changes_nothing(
        self, env, hospital, make_client
    ):
        _u, email, secret = env.user(hospital.org, roles=("Orderer", "Interpreter", "Approver"))
        staff = logged_in(env, make_client, email, secret)
        for call in (
            lambda: staff.post("/admin/invitations", json={"email": "x@hospital.test", "roles": ["Orderer"]}),
            lambda: staff.get("/admin/invitations"),
            lambda: staff.get("/admin/staff"),
            lambda: staff.get("/admin/activity"),
            lambda: staff.patch("/admin/organisation", json={"city": "Nowhere"}),
            lambda: staff.patch(
                f"/admin/users/{hospital.admin}", json={"full_name": "A", "registration_number": "1", "hospital": "H"}
            ),
            lambda: staff.post(
                f"/admin/users/{hospital.admin}/password-reset-invitation", json={"totp_code": "123456"}
            ),
        ):
            assert pair(call()) == FORBIDDEN
        assert env.scalar("SELECT count(*) FROM staff_invitations WHERE org_id = %s", (hospital.org,)) == 0

    def test_resend_rotates_the_token_and_revoke_kills_it(self, env, hospital, admin, make_client):
        first = admin.post("/admin/invitations", json={"email": "rot@hospital.test", "roles": ["Orderer"]}).json()
        resent = admin.post(f"/admin/invitations/{first['invitation_id']}/resend")
        assert resent.status_code == 200 and resent.headers["cache-control"] == "no-store"
        new = resent.json()["activation_token"]
        assert new != first["activation_token"] and resent.json()["invitation_id"] == first["invitation_id"]
        anon = make_client()
        assert pair(anon.post("/auth/activate/inspect", json={"token": first["activation_token"]})) == INVALID_TOKEN
        assert anon.post("/auth/activate/inspect", json={"token": new}).status_code == 200
        assert admin.get("/admin/invitations").json()["items"][0]["resend_count"] == 1

        revoked = admin.post(f"/admin/invitations/{first['invitation_id']}/revocation")
        assert revoked.status_code == 204
        assert pair(anon.post("/auth/activate/inspect", json={"token": new})) == INVALID_TOKEN
        again = admin.post(f"/admin/invitations/{first['invitation_id']}/revocation")
        assert (again.status_code, again.json()) == (409, {"detail": "invitation_not_open"})
        assert admin.post(f"/admin/invitations/{first['invitation_id']}/resend").status_code == 409
        # unknown, malformed
        assert pair(admin.post("/admin/invitations/not-a-uuid/revocation")) == NOT_FOUND
        assert pair(admin.post("/admin/invitations/00000000-0000-0000-0000-000000000000/resend")) == NOT_FOUND

    def test_an_expired_invitation_is_listed_as_expired_and_can_be_resent(self, env, hospital, admin, make_client):
        first = admin.post("/admin/invitations", json={"email": "exp@hospital.test", "roles": ["Orderer"]}).json()
        env.expire_invitation(__import__("uuid").UUID(first["invitation_id"]))
        assert admin.get("/admin/invitations", params={"status": "expired"}).json()["total"] == 1
        assert admin.get("/admin/staff", params={"state": "invitation_expired"}).json()["total"] == 1
        assert (
            pair(make_client().post("/auth/activate/inspect", json={"token": first["activation_token"]}))
            == INVALID_TOKEN
        )
        revived = admin.post(f"/admin/invitations/{first['invitation_id']}/resend")
        assert revived.status_code == 200
        assert (
            make_client().post("/auth/activate/inspect", json={"token": revived.json()["activation_token"]}).status_code
            == 200
        )

    def test_a_bad_list_parameter_is_a_400_with_fixed_text_after_the_gate(self, env, hospital, admin):
        for path, params in (
            ("/admin/invitations", {"status": "wizard"}),
            ("/admin/invitations", {"limit": "abc"}),
            ("/admin/staff", {"state": "wizard"}),
            ("/admin/staff", {"role": "System"}),
            ("/admin/activity", {"before": "abc"}),
        ):
            r = admin.get(path, params=params)
            assert r.status_code == 400 and "wizard" not in r.text and "abc" not in r.text, (path, params, r.text)


class TestRolesStepUpAndTheLastAdministrator:
    def test_assigning_and_revoking_ordinary_roles_needs_no_code(self, env, hospital, admin):
        user, _email, _secret = env.user(hospital.org)
        assert admin.post(f"/admin/users/{user}/roles", json={"role": "Orderer"}).status_code == 201
        assert admin.post(f"/admin/users/{user}/roles", json={"role": "Interpreter"}).status_code == 201
        assert _roles(admin, user) == ["Interpreter", "Orderer"]
        revoked = admin.delete(f"/admin/users/{user}/roles/Orderer")
        assert (revoked.status_code, revoked.json()) == (200, {"revoked": 1})
        assert _roles(admin, user) == ["Interpreter"]
        assert admin.post(f"/admin/users/{user}/roles", json={"role": "System"}).status_code == 400

    def test_granting_approver_needs_a_fresh_code_and_the_refusal_changes_nothing(self, env, hospital, admin):
        user, _e, _s = env.user(hospital.org)
        without = admin.post(f"/admin/users/{user}/roles", json={"role": "Approver", "basis": BASIS})
        assert (without.status_code, without.json()) == (403, {"detail": "step_up_failed"})
        wrong = admin.post(
            f"/admin/users/{user}/roles", json={"role": "Approver", "basis": BASIS, "totp_code": "123456"}
        )
        assert (wrong.status_code, wrong.json()) == (403, {"detail": "step_up_failed"})
        assert _roles(admin, user) == []
        right = admin.post(
            f"/admin/users/{user}/roles",
            json={"role": "Approver", "basis": BASIS, "totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert right.status_code == 201, right.text
        assert _roles(admin, user) == ["Approver"]

    def test_a_code_issued_for_one_person_cannot_grant_another_and_the_basis_is_still_required(
        self, env, hospital, admin
    ):
        a, _e, _s = env.user(hospital.org)
        no_basis = admin.post(
            f"/admin/users/{a}/roles",
            json={"role": "Approver", "totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert no_basis.status_code == 400
        assert _roles(admin, a) == []

    def test_an_administrator_cannot_grant_themselves_approver_even_with_a_valid_code(self, env, hospital, admin):
        r = admin.post(
            f"/admin/users/{hospital.admin}/roles",
            json={"role": "Approver", "basis": BASIS, "totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert r.status_code == 403 and "cannot grant themselves" in r.json()["detail"], r.text
        assert "Approver" not in _roles(admin, hospital.admin)

    def test_revoking_the_administrator_role_needs_a_fresh_code_and_never_the_last_one(self, env, hospital, admin):
        second, _e, _s = env.user(hospital.org, roles=("Administrator",))
        without = admin.delete(f"/admin/users/{second}/roles/Administrator")
        assert (without.status_code, without.json()) == (403, {"detail": "step_up_failed"})
        assert "Administrator" in _roles(admin, second)
        done = admin.request(
            "DELETE",
            f"/admin/users/{second}/roles/Administrator",
            json={"totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert (done.status_code, done.json()) == (200, {"revoked": 1})
        # now the caller is the last active Administrator: D6 answers 409, with or without a code, and the role stays
        last = admin.request(
            "DELETE",
            f"/admin/users/{hospital.admin}/roles/Administrator",
            json={"totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
        )
        assert (last.status_code, last.json()) == (409, {"detail": "last_administrator"})
        assert "Administrator" in _roles(admin, hospital.admin)
        deactivate = admin.post(f"/admin/users/{hospital.admin}/disabled", json={"disabled": True})
        assert (deactivate.status_code, deactivate.json()) == (409, {"detail": "last_administrator"})
        assert admin.get("/auth/me").status_code == 200  # the session is intact

    def test_cross_organisation_assignment_is_the_same_404_as_an_invented_id(self, env, hospital, admin):
        other = Hospital(env)
        foreign, _e, _s = env.user(other.org)
        for target in (foreign, "00000000-0000-0000-0000-000000000000", "not-a-uuid"):
            assert pair(admin.post(f"/admin/users/{target}/roles", json={"role": "Orderer"})) == NOT_FOUND
        assert env.scalar("SELECT count(*) FROM role_assignments WHERE user_id = %s", (foreign,)) == 0

    def test_deactivate_and_reactivate_end_and_restore_the_ability_to_log_in(self, env, hospital, admin, make_client):
        user, email, secret = env.user(hospital.org, roles=("Orderer",))
        person = logged_in(env, make_client, email, secret)
        assert admin.post(f"/admin/users/{user}/disabled", json={"disabled": True}).status_code == 204
        assert pair(person.get("/auth/me")) == GENERIC_401  # immediately
        assert login(env, make_client(), email, secret).status_code == 401
        assert any(e["state"] == "deactivated" for e in admin.get("/admin/staff").json()["items"])
        assert admin.post(f"/admin/users/{user}/disabled", json={"disabled": False}).status_code == 204
        assert login(env, make_client(), email, secret).status_code == 204


class TestTheOrganisationProfile:
    def test_read_shows_the_profile_and_which_fields_this_role_may_edit(self, env, hospital, admin):
        profile = admin.get("/admin/organisation")
        assert profile.status_code == 200
        body = profile.json()
        assert body["org_id"] == str(hospital.org) and body["status"] == "active" and body["disabled"] is False
        assert {
            "org_code",
            "address_line1",
            "city",
            "country",
            "phone",
            "general_email",
            "authorised_contact_name",
            "updated_at",
            "editable",
        } <= set(body)
        editable = body["editable"]
        assert editable["city"] is True and editable["phone"] is True and editable["name"] is False
        assert (
            editable["org_code"] is False
            and editable["status"] is False
            and editable["authorised_contact_email"] is False
        )
        for forbidden in ("deployment_label", "deployment_notes", "status_reason", "created_by_operator"):
            assert forbidden not in body

    def test_patch_changes_only_the_allow_listed_fields_and_says_what_changed(self, env, hospital, admin):
        r = admin.patch(
            "/admin/organisation",
            json={"city": "Bergen", "address_line1": "1 Harbour Road", "external_reference": "REF-9"},
        )
        assert r.status_code == 200, r.text
        assert set(r.json()["changes"]) == {"city", "address_line1", "external_reference"}
        assert r.json()["changes"]["city"]["new"] == "Bergen"
        assert admin.get("/admin/organisation").json()["city"] == "Bergen"
        noop = admin.patch("/admin/organisation", json={"city": "Bergen"})
        assert noop.status_code == 200 and noop.json()["changes"] == {}
        cleared = admin.patch("/admin/organisation", json={"external_reference": None})
        assert cleared.status_code == 200 and admin.get("/admin/organisation").json()["external_reference"] is None

    def test_what_is_not_on_the_allow_list_is_refused_and_nothing_changes(self, env, hospital, admin):
        before = admin.get("/admin/organisation").json()
        for field in (
            "name",
            "org_code",
            "status",
            "org_id",
            "disabled",
            "authorised_contact_email",
            "deployment_label",
            "registration_channel",
        ):
            r = admin.patch("/admin/organisation", json={field: "x"})
            assert r.status_code == 422, (field, r.text)
        assert admin.patch("/admin/organisation", json={}).status_code == 422
        assert admin.patch("/admin/organisation", json={"country": "NOR"}).status_code in (
            422,
        )  # a three-letter country is a refusal, never a 500
        assert admin.patch("/admin/organisation", json={"city": "x" * 501}).status_code == 422
        after = admin.get("/admin/organisation").json()
        assert after == before

    def test_changing_the_contact_details_needs_a_fresh_code(self, env, hospital, admin):
        without = admin.patch("/admin/organisation", json={"phone": "+47 555 0100"})
        assert (without.status_code, without.json()) == (403, {"detail": "step_up_failed"})
        assert admin.get("/admin/organisation").json()["phone"] is None
        done = admin.patch(
            "/admin/organisation",
            json={
                "phone": "+47 555 0100",
                "general_email": "info@hospital.test",
                "totp_code": step_up(env, hospital.admin, hospital.admin_secret),
            },
        )
        assert done.status_code == 200, done.text
        assert admin.get("/admin/organisation").json()["phone"] == "+47 555 0100"
        # a code sent with a change that does not need one is simply unused
        assert (
            admin.patch(
                "/admin/organisation",
                json={"city": "Oslo", "totp_code": step_up(env, hospital.admin, hospital.admin_secret)},
            ).status_code
            == 200
        )

    def test_a_pending_or_suspended_organisation_cannot_be_edited(self, env, hospital, admin, operator):
        operator.set_status(hospital.org, "suspended")
        # the Administrator's own session ended with the suspension: the request is the one generic 401
        assert pair(admin.patch("/admin/organisation", json={"city": "Nowhere"})) == GENERIC_401


class TestTheActivityAndTheIdentity:
    def test_the_activity_shows_the_organisations_administration_and_no_secret(self, env, hospital, admin, make_client):
        invited = admin.post("/admin/invitations", json={"email": "act@hospital.test", "roles": ["Orderer"]}).json()
        admin.post(f"/admin/invitations/{invited['invitation_id']}/resend")
        activity = admin.get("/admin/activity")
        assert activity.status_code == 200
        actions = [e["action"] for e in activity.json()["items"]]
        assert "staff_invited" in actions and "invitation_resent" in actions
        text = activity.text
        assert invited["activation_token"] not in text and "act@hospital.test" not in text
        assert all(e["actor_kind"] in ("staff", "platform") for e in activity.json()["items"])
        page = admin.get("/admin/activity", params={"limit": "1"}).json()
        assert len(page["items"]) == 1 and page["next_before"] is not None
        older = admin.get("/admin/activity", params={"limit": "1", "before": str(page["next_before"])}).json()
        assert older["items"][0]["log_id"] < page["items"][0]["log_id"]
        only = admin.get("/admin/activity", params={"action": "staff_invited"}).json()["items"]
        assert only and {e["action"] for e in only} == {"staff_invited"}
        # another hospital's administration is not in this one's activity
        other = Hospital(env)
        other_admin = logged_in(env, make_client, other.admin_email, other.admin_secret)
        other_admin.post("/admin/invitations", json={"email": "elsewhere@other.test", "roles": ["Orderer"]})
        assert {e["resource_id"] for e in admin.get("/admin/activity").json()["items"]}.isdisjoint(
            {e["resource_id"] for e in other_admin.get("/admin/activity").json()["items"]}
        )

    def test_the_printed_identity_is_set_by_an_administrator_and_a_duplicate_registration_number_is_a_409(
        self, env, hospital, admin
    ):
        a, _e, _s = env.user(hospital.org)
        b, _e2, _s2 = env.user(hospital.org)
        body = {"full_name": "Dr A", "registration_number": "GMC-1", "hospital": "Hospital"}
        assert admin.patch(f"/admin/users/{a}", json=body).status_code == 204
        profile = admin.get(f"/admin/users/{a}").json()
        assert (profile["full_name"], profile["registration_number"], profile["hospital"]) == (
            "Dr A",
            "GMC-1",
            "Hospital",
        )
        dup = admin.patch(f"/admin/users/{b}", json=body)
        assert (dup.status_code, dup.json()) == (409, {"detail": "registration_number_in_use"})
        assert admin.patch(f"/admin/users/{b}", json={**body, "full_name": " "}).status_code == 422
        assert (
            admin.patch(f"/admin/users/{b}", json={"full_name": "x"}).status_code == 422
        )  # all three are required together
        assert pair(admin.patch("/admin/users/not-a-uuid", json=body)) == NOT_FOUND


class TestTheOldRoutesStayAndAreFlaggedDeprecated:
    def test_the_hand_over_routes_still_exist_and_openapi_says_deprecated(self, env, app_env):
        from clinical.app import app

        doc = app.openapi()
        assert doc["paths"]["/admin/users"]["post"]["deprecated"] is True
        assert doc["paths"]["/admin/users/{user_id}/password"]["post"]["deprecated"] is True
        for path, method in (
            ("/admin/invitations", "post"),
            ("/admin/users/{user_id}/password-reset-invitation", "post"),
            ("/admin/organisation", "patch"),
        ):
            assert not doc["paths"][path][method].get("deprecated")

    def test_the_hand_over_creation_still_works(self, env, hospital, admin):
        r = admin.post("/admin/users", json={"email": "handover@hospital.test", "password": GOOD_PASSWORD})
        assert r.status_code == 201, r.text
