"""
HOSPITAL ONBOARDING, WP4 (HTTP, migration 0024): SCENARIO F -- Hospital A's staff and Administrators cannot read, write, update, delete or download anything of
Hospital B through ANY route, including by guessing (or knowing) B's identifiers. The real app, a real scratch PostgreSQL, real logins.

Hospital B is not decoration: it holds REAL planted objects (accounts, a pending invitation, a patient with a consent and an order, an organisation profile, administration
history) whose real identifiers Hospital A names. Two random UUIDs never collide, so without the planted rows a handler that dropped its organisation predicate would pass.

  * every NEW and CHANGED onboarding route and the existing ones that name an account, an invitation, a patient, a consent or an order is called by A's Administrator and by
    A's ordinary staff with B's REAL id and with an INVENTED id: never 2xx, the two answers are byte-identical (no existence oracle), and B's rows are unchanged afterwards;
  * the lists (users, directory, invitations, activity, audit) hold none of B;
  * the organisation profile read and edit are the caller's own, whatever the request says;
  * an invitation token issued by A can only ever activate an account in A (even for an address that is also an account in B) and a password-reset token resets only A's account.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid

import pytest

from clinical.tests.onb_http_support import (  # noqa: F401  (fixtures)
    GOOD_PASSWORD,
    OTHER_PASSWORD,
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

B_MARK = "bmarker"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class Worlds:
    pass


@pytest.fixture()
def worlds(env, make_client):
    w = Worlds()
    w.env = env
    w.a, w.b = Hospital(env, "Hospital A"), Hospital(env, "Hospital B")
    # A's people (real factors): an Administrator, an Orderer, an Auditor
    w.a_admin = logged_in(env, make_client, w.a.admin_email, w.a.admin_secret)
    _u, w.a_orderer_email, w.a_orderer_secret = env.user(w.a.org, roles=("Orderer",))
    w.a_orderer = logged_in(env, make_client, w.a_orderer_email, w.a_orderer_secret)
    w.a_auditor_user, a_aud_email, a_aud_secret = env.user(w.a.org, roles=("Auditor",))
    w.a_auditor = logged_in(env, make_client, a_aud_email, a_aud_secret)
    # B's people and objects (all carry the marker)
    w.b_user, w.b_email, w.b_secret = env.user(w.b.org, f"{B_MARK}.staff@b.test", ("Orderer",))
    w.b_orderer_session = env.login(w.b_email, w.b.org, w.b_secret)
    issued = env.dao.invite_staff(w.b.session, f"{B_MARK}.invitee@b.test", ["Interpreter"])
    w.b_invitation, w.b_token = issued.invitation_id, issued.token
    tid = env.dao.create_test(w.b.session, f"{B_MARK}-panel", "GRCh38", ["BRCA1"])
    w.b_patient = env.dao.create_patient(w.b_orderer_session, f"{B_MARK} Patient", dt.date(1990, 1, 1), "F")
    w.b_consent = env.dao.record_consent(w.b_orderer_session, w.b_patient, "testing")
    w.b_order = env.dao.create_order(w.b_orderer_session, w.b_patient, tid, "testing", w.b_consent)
    env.conn.commit()
    w.b_admin = logged_in(env, make_client, w.b.admin_email, w.b.admin_secret, ip="203.0.113.78")
    return w


def _b_digest(env, org) -> dict:
    """Content hash of every table a cross-tenant write could touch, restricted to Hospital B."""
    out = {}
    for table in (
        "users",
        "role_assignments",
        "staff_invitations",
        "sessions",
        "patients",
        "consents",
        "orders",
        "totp_backup_codes",
        "organisations",
    ):
        key = "org_id"
        out[table] = env.scalar(
            f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {table} x WHERE {key} = %s",  # noqa: S608
            (org,),
        )
    return out


class TestTheListsHoldNoneOfTheOtherHospital:
    def test_users_directory_invitations_activity_and_audit(self, worlds):
        w = worlds
        # B has history too: an invitation (created above) and a role grant
        w.b_admin.post(f"/admin/users/{w.b_user}/roles", json={"role": "Interpreter"})
        for path in ("/admin/users", "/admin/staff", "/admin/invitations", "/admin/activity"):
            r = w.a_admin.get(path, params={"limit": "200"})
            assert r.status_code == 200, (path, r.text)
            assert B_MARK not in r.text and str(w.b.org) not in r.text and str(w.b_user) not in r.text, path
            assert str(w.b_invitation) not in r.text and w.b_token not in r.text, path
        audit = w.a_auditor.get("/admin/audit", params={"limit": "1000"})
        assert audit.status_code == 200 and audit.json()
        assert {row["org_id"] for row in audit.json()} == {str(w.a.org)}
        assert B_MARK not in audit.text
        # the other direction too (B's lists hold none of A)
        assert "@hospital.test" not in w.b_admin.get("/admin/staff").text.replace(w.b.admin_email, "")

    def test_a_query_string_cannot_change_whose_data_it_is(self, worlds):
        w = worlds
        for extra in ({"org_id": str(w.b.org)}, {"organisation_id": str(w.b.org)}, {"orgId": str(w.b.org)}):
            for path in (
                "/admin/staff",
                "/admin/invitations",
                "/admin/activity",
                "/admin/organisation",
                "/admin/users",
            ):
                r = w.a_admin.get(path, params=extra)
                assert r.status_code == 200 and str(w.b.org) not in r.text and B_MARK not in r.text, (path, extra)
        assert w.a_admin.get("/admin/organisation", params={"org_id": str(w.b.org)}).json()["org_id"] == str(w.a.org)


class TestTheOrganisationProfileIsTheCallersOwn:
    def test_an_edit_lands_in_the_callers_organisation_only(self, worlds):
        w = worlds
        before = _b_digest(w.env, w.b.org)
        r = w.a_admin.patch("/admin/organisation", json={"city": "Aberdeen", "external_reference": "A-ONLY"})
        assert r.status_code == 200, r.text
        assert _b_digest(w.env, w.b.org) == before
        # nothing in the body can name another organisation
        for field in ("org_id", "organisation_id", "name", "org_code"):
            assert w.a_admin.patch("/admin/organisation", json={field: str(w.b.org)}).status_code == 422
        assert _b_digest(w.env, w.b.org) == before
        # (B's own reads come AFTER the digests: a read refreshes B's session idle clock, which is B's own business)
        assert w.b_admin.get("/admin/organisation").json()["city"] is None
        assert w.a_admin.get("/admin/organisation").json()["city"] == "Aberdeen"

    def test_ordinary_staff_cannot_read_or_edit_it_at_all(self, worlds):
        w = worlds
        assert pair(w.a_orderer.get("/admin/organisation")) == (403, b'{"detail":"Not permitted."}')
        assert pair(w.a_orderer.patch("/admin/organisation", json={"city": "x"})) == (
            403,
            b'{"detail":"Not permitted."}',
        )


def _routes(w, admin_code):
    """(label, method, url-template, body-factory). `{u}` = an account id, `{i}` = an invitation id, `{p}`/`{o}`/`{c}` = patient / order / consent id."""
    code = lambda: {"totp_code": admin_code()}  # noqa: E731  (a fresh code per call)
    return [
        ("roles: grant", "POST", "/admin/users/{u}/roles", lambda: {"role": "Orderer"}),
        (
            "roles: grant approver",
            "POST",
            "/admin/users/{u}/roles",
            lambda: {"role": "Approver", "basis": "b", **code()},
        ),
        ("roles: revoke", "DELETE", "/admin/users/{u}/roles/Orderer", None),
        ("roles: revoke administrator", "DELETE", "/admin/users/{u}/roles/Administrator", lambda: code()),
        ("deactivate", "POST", "/admin/users/{u}/disabled", lambda: {"disabled": True}),
        ("read user", "GET", "/admin/users/{u}", None),
        (
            "identity",
            "PATCH",
            "/admin/users/{u}",
            lambda: {"full_name": "X", "registration_number": "9", "hospital": "H"},
        ),
        ("reset invitation", "POST", "/admin/users/{u}/password-reset-invitation", lambda: code()),
        ("hand-over reset", "POST", "/admin/users/{u}/password", lambda: {"password": GOOD_PASSWORD}),
        ("unlock", "POST", "/admin/users/{u}/unlock", None),
        ("enrol totp", "POST", "/admin/users/{u}/totp", None),
        ("enrolment code", "POST", "/admin/users/{u}/mfa-enrolment-code", None),
        ("invitation: revoke", "POST", "/admin/invitations/{i}/revocation", None),
        ("invitation: resend", "POST", "/admin/invitations/{i}/resend", None),
        ("patient", "GET", "/clinic/patients/{p}", None),
        ("patient consents", "GET", "/clinic/patients/{p}/consents", None),
        ("consent", "GET", "/clinic/consents/{c}", None),
        ("consent withdrawal", "POST", "/clinic/consents/{c}/withdrawal", None),
        ("order", "GET", "/clinic/orders/{o}", None),
        ("order cancel", "POST", "/clinic/orders/{o}/cancellation", lambda: {"reason": "x"}),
        ("order exceptions", "GET", "/exceptions/orders/{o}", None),
    ]


def _shape(response, ids) -> tuple[int, str]:
    text = response.text
    for value in ids:
        text = text.replace(str(value), "<ID>")
    return response.status_code, UUID_RE.sub("<ID>", text)


class TestGuessingOrKnowingAnIdentifierOfTheOtherHospital:
    def _call(self, client, method, url, body):
        kwargs = {}
        if body is not None:
            kwargs["json"] = body()
        return client.request(method, url, **kwargs)

    def test_the_administrator_of_a_gets_the_same_refusal_for_a_real_id_of_b_as_for_an_invented_one(self, worlds):
        w = worlds
        code = lambda: step_up(w.env, w.a.admin, w.a.admin_secret)  # noqa: E731
        before = _b_digest(w.env, w.b.org)
        real = {"u": w.b_user, "i": w.b_invitation, "p": w.b_patient, "o": w.b_order, "c": w.b_consent}
        checked = 0
        for label, method, template, body in _routes(w, code):
            fake = {k: uuid.uuid4() for k in real}
            r_real = self._call(w.a_admin, method, template.format(**real), body)
            r_fake = self._call(w.a_admin, method, template.format(**fake), body)
            checked += 1
            assert r_real.status_code >= 400, (label, r_real.status_code, r_real.text)
            assert _shape(r_real, real.values()) == _shape(r_fake, fake.values()), (label, r_real.text, r_fake.text)
            assert B_MARK not in r_real.text
        assert checked >= 20
        assert _b_digest(w.env, w.b.org) == before, "a request of Hospital A changed a row of Hospital B"

    def test_ordinary_staff_of_a_get_the_one_403_for_the_administrative_routes_and_404_for_the_clinical_ones(
        self, worlds
    ):
        w = worlds
        real = {"u": w.b_user, "i": w.b_invitation, "p": w.b_patient, "o": w.b_order, "c": w.b_consent}
        before = _b_digest(w.env, w.b.org)
        for label, method, template, body in _routes(w, lambda: "000000"):
            fake = {k: uuid.uuid4() for k in real}
            r_real = self._call(w.a_orderer, method, template.format(**real), body)
            r_fake = self._call(w.a_orderer, method, template.format(**fake), body)
            assert r_real.status_code >= 400, (label, r_real.status_code)
            assert _shape(r_real, real.values()) == _shape(r_fake, fake.values()), label
            if template.startswith("/admin/"):
                assert pair(r_real) == (403, b'{"detail":"Not permitted."}'), (label, r_real.text)
        assert _b_digest(w.env, w.b.org) == before

    def test_the_planted_rows_are_real_and_the_other_hospital_does_reach_them(self, worlds):
        """The positive twin: the same requests succeed from B's own principals, so a 404 above is the tenant boundary and not a broken route."""
        w = worlds
        assert w.b_admin.get(f"/admin/users/{w.b_user}").status_code == 200
        listing = w.b_admin.get("/admin/invitations").json()
        assert str(w.b_invitation) in {i["invitation_id"] for i in listing["items"]}
        assert w.b_admin.post(f"/admin/invitations/{w.b_invitation}/resend").status_code == 200

    def test_a_malformed_identifier_is_the_same_answer_as_an_unknown_one(self, worlds):
        w = worlds
        answers = {
            pair(w.a_admin.post(f"/admin/invitations/{x}/revocation"))
            for x in ("nope", "0" * 36, str(uuid.uuid4()), "b" * 500, "%00")
        }
        assert len(answers) == 1 and answers.pop() == (404, b'{"detail":"Not found."}')


class TestATokenBelongsToTheHospitalThatIssuedIt:
    def test_an_invitation_of_a_activates_an_account_in_a_even_when_the_address_is_an_account_in_b(
        self, worlds, make_client
    ):
        w = worlds
        shared = f"shared-{uuid.uuid4().hex[:6]}@hospital.test"
        b_user, _e, _s = w.env.user(w.b.org, shared, ("Orderer",))
        invited = w.a_admin.post("/admin/invitations", json={"email": shared, "roles": ["Interpreter"]})
        assert invited.status_code == 201
        person = make_client()
        complete, _secret, _ = activate(w.env, person, invited.json()["activation_token"])
        assert complete.status_code == 204, complete.text
        assert person.get("/auth/me").json()["org_id"] == str(w.a.org)
        roles = w.env.rows("SELECT role FROM role_assignments WHERE user_id = %s AND revoked_at IS NULL", (b_user,))
        assert [r[0] for r in roles] == ["Orderer"], "B's account of the same address was touched"
        # B's own invitation token activates into B
        other = make_client()
        done, _s2, _ = activate(w.env, other, w.b_token)
        assert done.status_code == 204 and other.get("/auth/me").json()["org_id"] == str(w.b.org)

    def test_a_password_reset_token_of_a_resets_only_the_account_of_a(self, worlds, make_client):
        w = worlds
        shared = f"reset-{uuid.uuid4().hex[:6]}@hospital.test"
        a_user, _e, a_secret = w.env.user(w.a.org, shared, ("Orderer",))
        b_user, _e2, b_secret = w.env.user(w.b.org, shared, ("Orderer",), password=OTHER_PASSWORD)
        b_client = logged_in(
            w.env, make_client, shared, b_secret, org=w.b.org, ip="203.0.113.90", password=OTHER_PASSWORD
        )
        b_hash = w.env.scalar("SELECT password_hash FROM users WHERE user_id = %s", (b_user,))
        reset = w.a_admin.post(
            f"/admin/users/{a_user}/password-reset-invitation",
            json={"totp_code": step_up(w.env, w.a.admin, w.a.admin_secret)},
        )
        assert reset.status_code == 201, reset.text
        done = make_client().post(
            "/auth/password-reset/complete",
            json={"token": reset.json()["activation_token"], "new_password": "a brand new passphrase 77"},
        )
        assert done.status_code == 204
        assert w.env.scalar("SELECT password_hash FROM users WHERE user_id = %s", (b_user,)) == b_hash
        assert b_client.get("/auth/me").status_code == 200, "B's live session was ended by A's reset"
        assert w.env.scalar("SELECT password_hash FROM users WHERE user_id = %s", (a_user,)) != w.env.scalar(
            "SELECT password_hash FROM users WHERE user_id = %s", (b_user,)
        )

    def test_the_other_hospitals_invitation_id_in_a_resend_or_revocation_does_not_kill_its_token(
        self, worlds, make_client
    ):
        w = worlds
        assert w.a_admin.post(f"/admin/invitations/{w.b_invitation}/revocation").status_code == 404
        assert w.a_admin.post(f"/admin/invitations/{w.b_invitation}/resend").status_code == 404
        assert make_client().post("/auth/activate/inspect", json={"token": w.b_token}).status_code == 200
