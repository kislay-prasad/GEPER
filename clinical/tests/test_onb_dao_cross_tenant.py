"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): SCENARIO F -- CROSS-TENANT, for staff who came into being through the NEW path.

Hospital A's Administrator invites a person; the person activates (their own password and second factor, a real `mint_session` token); the person is given every
human role. They then act as REAL `clinical_web` / `clinical_auth` logins -- the restricted roles the product connects as -- against the V1 `world` (two
organisations, a row in each of the organisation-scoped tables, including `staff_invitations`):

  1. THE ONBOARDING SURFACE. A cannot list, revoke, resend, reset, read the profile of, change the profile of, read the activity of, or find in the directory
     anything of B; every id of B's is the same `NotFoundError` as an invented one; B's rows are byte-identical afterwards.
  2. THE WHOLE DATA-ACCESS LAYER. The census of `test_b11_dao_cross_tenant_census.py` (every public method that takes an id, called with B's identifiers: users,
     organisations, invitations, patients, samples, orders, runs, exceptions, interpretations, reports, audit, configuration) is run AGAIN, now as this
     activated person: nothing of B is returned, nothing of B changes, no path errors.
  3. Hospital B's staff see none of A's. (The mirror image.)
"""

import uuid

import pyotp
import pytest

from clinical.data_access import (
    AuthorizationError,
    BcryptHasher,
    DataAccess,
    FernetSecretCipher,
    NotFoundError,
    PyOtpVerifier,
    Session,
)
from clinical.session_tokens import encode_token
from clinical.tests.onb_dao_support import GOOD_PASSWORD, KEY
from clinical.tests.test_b11_dao_cross_tenant_census import (
    ALLOWED_REFUSALS,
    ID_SOURCES,
    SCALARS,
    _call,
    _foreign_value,
    _markers,
    _methods,
    _org_snapshot,
)
from clinical.tests.verify_data11_support import AUTH, WEB, insert_session, login_as, world  # noqa: F401  (fixtures and helpers)

# ruff: noqa: F811


def _session_of(world, user, org, raw):
    sid = world.conn.execute(
        "SELECT session_id FROM sessions WHERE user_id = %s ORDER BY created_at DESC LIMIT 1", (user,)
    ).fetchone()[0]
    return Session(session_id=sid, user_id=user, org_id=org, token=encode_token(raw))


class Tenant:
    """Real restricted-role data-access objects and an ADMINISTRATOR session of one organisation of the world."""

    def __init__(self, world, org, admin_user):
        cipher = FernetSecretCipher([KEY])
        self.world, self.org = world, org
        self.web_connection, self.auth_connection = login_as(WEB), login_as(AUTH)
        kwargs = dict(password_hasher=BcryptHasher(rounds=4), secret_cipher=cipher, totp_verifier=PyOtpVerifier())
        self.web = DataAccess(self.web_connection, tenant_mode="web", **kwargs)
        self.auth = DataAccess(self.auth_connection, tenant_mode="auth", **kwargs)
        self.web.auth = self.auth  # type: ignore[attr-defined]
        self.cipher = cipher
        secret = pyotp.random_base32()
        world.conn.execute(
            "UPDATE users SET totp_secret = %s, totp_enrolled_at = now(), totp_last_used_step = NULL WHERE user_id = %s",
            (cipher.encrypt(secret), admin_user),
        )
        self.admin_secret = secret
        self.admin = _session_of(world, admin_user, org, insert_session(world.conn, admin_user, org))

    def close(self):
        self.web_connection.close()
        self.auth_connection.close()

    def activate_person(self, email, roles):
        """The Administrator invites, the PERSON activates (restricted roles throughout). Returns the person's real session."""
        issued = self.web.invite_staff(self.admin, email, ["Orderer"])
        begin = self.auth.begin_invitation_activation(issued.token, GOOD_PASSWORD, "Census Person")
        result = self.auth.complete_invitation_activation(
            issued.token,
            GOOD_PASSWORD,
            begin.ticket,
            pyotp.TOTP(begin.secret).at(self.auth._clock.now()),
            "Census Person",
            "203.0.113.4",
            "pytest",
        )
        for role in roles:
            self.world.conn.execute(
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) VALUES (%s, %s, %s, %s, now(), %s)",
                (result.user_id, self.org, role, result.user_id, "census basis" if role == "Approver" else None),
            )
        return result.session


@pytest.fixture(scope="module")
def tenants(world):
    a, b = Tenant(world, world.a, world.user_a), Tenant(world, world.b, world.user_b)
    yield a, b
    a.close()
    b.close()


@pytest.fixture(scope="module")
def person_a(tenants):
    a, _ = tenants
    session = a.activate_person(
        f"census.{uuid.uuid4().hex[:6]}@org-a.test",
        ("Administrator", "Interpreter", "Approver", "Lab technician", "Auditor", "Legal and Privacy"),
    )
    return session


def _b_state(world):
    """Everything of organisation B's, hashed: every organisation-scoped table, plus the organisation row itself."""
    return _org_snapshot(world, world.b)


class TestTheOnboardingSurfaceRefusesTheOtherHospital:
    def test_the_activated_person_reads_and_writes_only_their_own_hospital(self, world, tenants, person_a):
        a, b = tenants
        b_invitation = world.conn.execute(
            "SELECT invitation_id FROM staff_invitations WHERE org_id = %s LIMIT 1", (world.b,)
        ).fetchone()[0]
        b_user = world.user_b
        before = _b_state(world)
        # the lists: only A's
        listed = a.web.list_invitations(person_a)
        assert b_invitation not in {i["invitation_id"] for i in listed["items"]}
        directory = a.web.list_staff_directory(person_a)
        assert b_user not in {i["id"] for i in directory["items"]}
        for item in directory["items"]:  # every entry, user or invitation, is organisation A's own row
            table, key = ("users", "user_id") if item["kind"] == "user" else ("staff_invitations", "invitation_id")
            assert (
                world.conn.execute(f"SELECT org_id FROM {table} WHERE {key} = %s", (item["id"],)).fetchone()[0]
                == world.a
            )  # noqa: S608
        profile = a.web.read_organisation_profile(person_a)
        assert (
            profile["org_id"] == world.a
            and profile["name"]
            != world.conn.execute("SELECT name FROM organisations WHERE org_id = %s", (world.b,)).fetchone()[0]
        )
        activity = a.web.read_administration_activity(person_a)
        assert all(
            world.conn.execute("SELECT org_id FROM audit_log WHERE log_id = %s", (row["log_id"],)).fetchone()[0]
            == world.a
            for row in activity["items"]
        )
        # B's identifiers are the same NotFound as an invented one, for every act that takes one
        for ident in (b_invitation, uuid.uuid4()):
            for act in (a.web.revoke_invitation, a.web.resend_invitation):
                with pytest.raises(NotFoundError):
                    act(person_a, ident)
        for act in (
            lambda: a.web.invite_password_reset(person_a, b_user, "ticket"),
            lambda: a.web.assign_role(person_a, b_user, "Orderer"),
            lambda: a.web.revoke_role(person_a, b_user, "Administrator"),
            lambda: a.web.set_user_disabled(person_a, b_user, True),
        ):
            with pytest.raises((NotFoundError, AuthorizationError)):
                act()
        # writes aimed at "the organisation" can only reach the caller's own
        a.web.update_organisation_profile(person_a, {"city": "Alphaville"})
        assert (
            world.conn.execute("SELECT city FROM organisations WHERE org_id = %s", (world.a,)).fetchone()[0]
            == "Alphaville"
        )
        assert _b_state(world) == before

    def test_an_organisation_id_inside_a_profile_patch_changes_nothing_of_anyones(self, world, tenants, person_a):
        a, _ = tenants
        from clinical.data_access import OnboardingInputError

        before = _b_state(world)
        for forbidden in (
            {"org_id": str(world.b)},
            {"name": "Hijacked"},
            {"status": "suspended"},
            {"org_code": "org-hijack"},
            {"authorised_contact_email": "x@y.test"},
        ):
            with pytest.raises(OnboardingInputError):
                a.web.update_organisation_profile(person_a, forbidden)
        assert _b_state(world) == before
        assert (
            world.conn.execute("SELECT name FROM organisations WHERE org_id = %s", (world.a,)).fetchone()[0] == "Org A"
        )

    def test_the_mirror_image_b_sees_none_of_a(self, world, tenants):
        _, b = tenants
        a_invitation = world.conn.execute(
            "SELECT invitation_id FROM staff_invitations WHERE org_id = %s LIMIT 1", (world.a,)
        ).fetchone()[0]
        assert a_invitation not in {i["invitation_id"] for i in b.web.list_invitations(b.admin)["items"]}
        with pytest.raises(NotFoundError):
            b.web.revoke_invitation(b.admin, a_invitation)
        assert b.web.read_organisation_profile(b.admin)["org_id"] == world.b


class TestTheWholeLayerAsTheActivatedPerson:
    def test_with_the_other_hospitals_identifiers_nothing_is_returned_nothing_is_changed_and_no_path_errors(
        self, world, tenants, person_a
    ):
        a, _ = tenants
        marker_b = _markers(world, world.b)
        before = _b_state(world)
        results = {"refused": [], "ok_empty": [], "ok_data": [], "ERROR": [], "not_covered": []}
        onboarding = set()
        for name, required in _methods():
            if not (
                required
                and all(p in ID_SOURCES or p in SCALARS for p in required)
                and any(p in ID_SOURCES for p in required)
            ):
                results["not_covered"].append(name)
                continue
            try:
                kwargs = {p: _foreign_value(world, p, world.b) for p in required}
            except KeyError:
                results["not_covered"].append(name)
                continue
            status, value = _call(a.web, person_a, name, kwargs)
            if name in (
                "revoke_invitation",
                "resend_invitation",
                "invite_password_reset",
                "assign_role_confirmed",
                "revoke_role_confirmed",
            ):
                onboarding.add(name)
            if status == "ERROR":
                results["ERROR"].append((name, f"{type(value).__name__}: {str(value)[:140]}"))
            elif status == "refused":
                results["refused"].append(name)
            elif any(m in repr(value) for m in marker_b):
                results["ok_data"].append(name)
            else:
                results["ok_empty"].append(name)
        assert not results["ok_data"], ("DATA OF ANOTHER ORGANISATION RETURNED", results["ok_data"])
        assert not results["ERROR"], results["ERROR"]
        assert _b_state(world) == before
        assert onboarding == {
            "revoke_invitation",
            "resend_invitation",
            "invite_password_reset",
            "assign_role_confirmed",
            "revoke_role_confirmed",
        }, (
            "the census must exercise every new id-taking method of the onboarding layer",
            onboarding,
        )
        assert len(results["refused"]) + len(results["ok_empty"]) >= 70
        assert ALLOWED_REFUSALS  # (the census's own vocabulary of refusals)
