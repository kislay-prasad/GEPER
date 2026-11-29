"""
DATA-11 independent-verification (V1): WHAT THE RETIRED PROVISIONING CREDENTIAL (`clinical_app`, INSERT-only after 0023) CAN REACH.

The cutover documents say a compromised provisioning credential "can add rows; it cannot read or change any tenant's data". This file runs the
attack with ONLY that credential's own privileges and the application's public HTTP surface, on the production state (mandatory second
factor, bound roles): INSERT a user, an Administrator assignment and a one-time enrolment code into an EXISTING organisation, then enrol and
log in as that Administrator.
"""

import uuid

import pyotp
import pytest

import clinical.data_access as data_access_module
from clinical.data_access import BcryptHasher, DataAccess
from clinical.tests.test_verify_data11_http_surface import KEY, SESSION_COOKIE, app_env, client  # noqa: F401  (fixtures)
from clinical.tests.verify_data11_support import APP, IP, login_as, outcome, psycopg, world  # noqa: F401

# ruff: noqa: F811

pytestmark = pytest.mark.bound_tenancy


def _takeover(world, client, monkeypatch, org):
    """Returns the HTTP status of each step of the attack against `org`."""
    from clinical.auth_endpoints import _LOGIN_THROTTLE

    monkeypatch.setattr(data_access_module, "_STAFF_MFA_MANDATORY", True)
    hasher = BcryptHasher(rounds=4)
    email, password, code = (
        f"intruder-{uuid.uuid4().hex[:8]}@evil.test",
        "intruder-password-1",
        f"code-{uuid.uuid4().hex}",
    )
    user = uuid.uuid4()
    steps = {}
    c = login_as(APP, autocommit=True)
    try:
        try:
            c.execute(
                "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, created_at, updated_at, "
                "mfa_enrolment_code_hash, mfa_enrolment_code_expires_at) VALUES (%s, %s, %s, %s, now(), now(), now(), %s, now() + interval '1 day')",
                (user, org, email, hasher.hash(password), hasher.hash(code)),
            )
            steps["insert user"] = "ok"
            c.execute(
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Administrator', %s, now())",
                (user, org, user),
            )
            steps["insert Administrator assignment"] = "ok"
        except psycopg().Error as exc:
            steps["insert"] = f"refused {exc.sqlstate}: {str(exc)[:120]}"
            return steps
    finally:
        c.close()
    _LOGIN_THROTTLE.reset()
    begin = client.post(
        "/auth/enrol-second-factor/begin",
        json={"email": email, "org_id": str(org), "password": password, "enrolment_code": code},
    )
    steps["enrolment begin"] = begin.status_code
    if begin.status_code != 200:
        return steps
    body = begin.json()
    done = client.post(
        "/auth/enrol-second-factor/complete",
        json={
            "email": email,
            "org_id": str(org),
            "password": password,
            "enrolment_code": code,
            "ticket": body["ticket"],
            "totp_code": pyotp.TOTP(body["secret"]).now(),
        },
    )
    steps["enrolment complete"] = done.status_code
    if done.status_code != 204:
        return steps
    steps["GET /admin/users as the intruder"] = client.get("/admin/users").status_code
    steps["GET /admin/audit as the intruder"] = client.get("/admin/audit").status_code
    return steps


def _set_policy(world, users_check, assignments_check):
    for table, check in (("users", users_check), ("role_assignments", assignments_check)):
        world.conn.execute(f"ALTER POLICY provision_insert ON public.{table} WITH CHECK ({check})")  # noqa: S608


def test_the_provisioning_credential_cannot_enter_an_existing_organisation(world, client, monkeypatch):
    """FINDING R-7, FIXED in 0023: with `WITH CHECK (true)` the same attack ended in an Administrator session of organisation A (the
    negative control below reproduces that). Now the INSERT of a user and of an Administrator assignment into an organisation that already
    has users / assignments is refused by the row policy, and nothing is created."""
    before = world.conn.execute(
        "SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM role_assignments)"
    ).fetchone()
    steps = _takeover(world, client, monkeypatch, world.a)
    assert steps["insert"].startswith("refused 42501") and "row-level security" in steps["insert"], steps
    assert "enrolment begin" not in steps
    assert (
        world.conn.execute("SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM role_assignments)").fetchone()
        == before
    )


def test_negative_control_with_the_check_removed_the_same_attack_takes_the_organisation_over(
    world, client, monkeypatch
):
    _set_policy(world, "true", "true")
    try:
        steps = _takeover(world, client, monkeypatch, world.b)
        assert steps["insert user"] == "ok" and steps["insert Administrator assignment"] == "ok", steps
        assert (
            steps["enrolment begin"] == 200
            and steps["enrolment complete"] == 204
            and steps["GET /admin/users as the intruder"] == 200
        ), steps
    finally:
        _set_policy(
            world,
            "public.provisioning_may_insert(org_id, 'users')",
            "public.provisioning_may_insert(org_id, 'role_assignments')",
        )
        for table in ("sessions", "totp_backup_codes"):
            world.conn.execute(
                f"DELETE FROM {table} WHERE user_id IN (SELECT user_id FROM users WHERE email LIKE 'intruder-%@evil.test')"
            )  # noqa: S608
        world.conn.execute(
            "DELETE FROM role_assignments WHERE user_id IN (SELECT user_id FROM users WHERE email LIKE 'intruder-%@evil.test')"
        )
        world.conn.execute("DELETE FROM users WHERE email LIKE 'intruder-%@evil.test'")
    assert _takeover(world, client, monkeypatch, world.b)["insert"].startswith("refused 42501")


def test_legitimate_provisioning_of_a_new_organisation_still_works_and_its_second_user_is_refused(world):
    """The first Administrator of a NEW organisation is what provisioning is for; a second user or assignment inserted afterwards through the
    same credential is not."""
    c = login_as(APP)
    try:
        provisioner = DataAccess(c, password_hasher=BcryptHasher(rounds=4), tenant_mode="provision")
        org = provisioner.provision_organisation(
            "V1 Hospital", "first@v1.test", "a-long-enough-password!", "verification", enrolment_code="one-time"
        )
        c.commit()
        assert world.conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (org,)).fetchone()[0] == 1
        assert (
            world.conn.execute(
                "SELECT count(*) FROM role_assignments WHERE org_id = %s AND role = 'Administrator'", (org,)
            ).fetchone()[0]
            == 1
        )
        for sql, params in (
            (
                "INSERT INTO users (org_id, email, password_hash, password_changed_at, created_at, updated_at) VALUES (%s, 'second@v1.test', 'h', now(), now(), now())",
                (org,),
            ),
            (
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (gen_random_uuid(), %s, 'Administrator', gen_random_uuid(), now())",
                (org,),
            ),
        ):
            got = outcome(c, (None, ()), sql, params)
            assert got[0] == "err" and got[1] == "42501", got[:2]
    finally:
        c.close()


def test_the_remaining_reach_is_organisation_creation_and_audit_rows_ACCEPTED_RISK(world):
    """What `clinical_app` can still do (assessment package R-7): create organisations of its own, and write audit rows for ANY organisation
    (forged or misleading audit entries; it cannot alter or delete one)."""
    c = login_as(APP)
    try:
        assert (
            outcome(
                c,
                (None, ()),
                "INSERT INTO organisations (org_id, name, created_at) VALUES (gen_random_uuid(), 'x', now())",
            )[0]
            == "ok"
        )
        assert (
            outcome(
                c,
                (None, ()),
                "INSERT INTO audit_log (org_id, \"timestamp\", action) VALUES (%s, now(), 'forged')",
                (world.a,),
            )[0]
            == "ok"
        )
        assert (
            outcome(
                c,
                (None, ()),
                "INSERT INTO organisations (org_id, name, created_at) VALUES (%s, 'dup', now())",
                (world.a,),
            )[0]
            == "err"
        )  # an existing id is not overwritable
        assert (
            outcome(
                c,
                (None, ()),
                "INSERT INTO organisations (org_id, name, created_at) VALUES (%s, 'dup', now()) ON CONFLICT (org_id) DO UPDATE SET name = 'dup'",
                (world.a,),
            )[1]
            == "42501"
        )
    finally:
        c.close()
