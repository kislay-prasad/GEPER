"""
TST-N09: a MECHANICAL cross-tenant check over every route that takes an identifier in its path.

Organisation A owns real objects (patient, consent, order, exception, test, users). A principal of organisation B -- as an
Administrator, an Orderer and an Approver -- calls every `GET/POST/PATCH/PUT/DELETE` route that has a path parameter, naming A's
real id. The census is built from the app's own OpenAPI document, so a route added later is covered without anybody remembering to
write its "other tenant" twin.

Two properties, both required:
  1. NO 2xx: B never reads or changes A's object.
  2. NO EXISTENCE ORACLE: the answer for A's REAL id is byte-identical to the answer for an id that exists nowhere.
"""

import re
import uuid

from clinical.app import app
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    STAFF_COOKIE,
    _staff_cookie,
    client,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)

SKIP_PREFIXES = ("/docs", "/redoc", "/openapi", "/healthz", "/readyz")
PARAM = re.compile(r"\{([^}:]+)(?::[^}]+)?\}")


def _a_objects(world, dao, conn):
    a = world["a"]
    tid = dao.create_test(a["admin"], f"P-{uuid.uuid4().hex[:6]}", "GRCh38", ["BRCA1"])
    oid = dao.create_order(a["orderer"], a["patient"], tid, "testing", a["consent"])
    exc = dao.create_or_reopen_exception(
        a["orderer"], oid, "PRECONDITION_FAILURE", "CONSENT_MISSING", "detail", "orderer", "orderer-1"
    )
    # HOSPITAL ONBOARDING (migration 0024, WP4): organisation A also holds a REAL pending invitation, so the census names it from B on the two routes that take
    # an `invitation_id` (revocation, resend) -- extended, never loosened: without a planted row a missing organisation predicate there would be invisible.
    invitation = dao.invite_staff(a["admin"], "census.invitee@a.example", ["Orderer"])
    conn.commit()
    return {
        "invitation_id": str(invitation.invitation_id),
        "patient_id": str(a["patient"]),
        "consent_id": str(a["consent"]),
        "order_id": str(oid),
        "exception_id": str(exc),
        "test_id": str(tid),
        "user_id": str(a["approver_id"]),
        "target_user_id": str(a["approver_id"]),
    }


def _fill(path, ids, default):
    return PARAM.sub(lambda m: ids.get(m.group(1), default), path)


def _operations():
    document = app.openapi()
    for path, operations in document["paths"].items():
        if path.startswith(SKIP_PREFIXES) or not PARAM.search(path):
            continue
        for method in operations:
            if method.upper() in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
                yield path, method.upper()


def test_organisation_b_cannot_reach_organisation_as_objects_and_cannot_tell_they_exist(client, world, dao, conn):
    ids = _a_objects(world, dao, conn)
    b = world["b"]
    principals = {
        who: {STAFF_COOKIE: _staff_cookie(client, b["org_id"], b[who])}
        for who in ("admin_email", "orderer_email", "approver_email")
    }
    invented = {key: str(uuid.uuid4()) for key in ids}
    checked = 0
    problems = []
    for path, method in _operations():
        known_params = set(PARAM.findall(path))
        if not known_params <= set(ids):
            continue  # the route names an object kind the fixture does not create; covered by the 5xx census
        real_url, fake_url = _fill(path, ids, str(uuid.uuid4())), _fill(path, invented, str(uuid.uuid4()))
        for who, cookies in principals.items():
            kwargs = {"cookies": cookies}
            if method in {"POST", "PATCH", "PUT", "DELETE"}:
                kwargs["json"] = {
                    "resolution_action": "accept_failure",
                    "resolution_note": "x",
                    "reason": "x",
                    "role": "Orderer",
                }
            real = client.request(method, real_url, **kwargs)
            fake = client.request(method, fake_url, **kwargs)
            checked += 1
            if real.status_code < 300:
                problems.append(("2xx on another tenant's id", method, path, who, real.status_code))

            # a 404 may legitimately echo the id the caller itself sent; that is not information about the other tenant
            def _shape(response, url_ids):
                text = response.text
                for value in url_ids:
                    text = text.replace(value, "<ID>")
                return response.status_code, text

            if _shape(real, [*ids.values()]) != _shape(fake, [*invented.values()]):
                problems.append(("existence oracle", method, path, who, real.status_code, fake.status_code))
    assert checked >= 15, f"the census only covered {checked} calls -- it is not covering the app"
    covered = {path for path, _method in _operations() if set(PARAM.findall(path)) <= set(ids)}
    assert "/admin/invitations/{invitation_id}/revocation" in covered and "/admin/invitations/{invitation_id}/resend" in covered, covered
    assert not problems, problems[:10]


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
