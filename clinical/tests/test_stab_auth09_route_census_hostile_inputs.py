"""
AUTH-09 follow-up, as a CENSUS rather than a list of cases: every route the clinical app mounts is sent hostile values -- a NUL byte
in every path/query/body string, an over-long string, an out-of-range integer -- as three different staff principals, and NONE may
answer 5xx. (A 4xx -- 400, 403, 404, 405, 422 -- is correct; what must not happen is a server error, or a stored giant value.)

The census is built from `app.routes`, so a route added later is covered without anyone remembering to add a case (the gap TST-N09
describes). Tenant/role behaviour is unchanged: each route is answered by its own gates first.
"""

import itertools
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

NUL = "ab\x00cd"
BIG = "x" * 300_000
UUID = "11111111-1111-4111-8111-111111111111"
SKIP_PREFIXES = ("/docs", "/redoc", "/openapi", "/healthz", "/readyz")
# login / logout are exercised by their own tests (throttle state); everything else is in the census.
SKIP_EXACT = {"/auth/login", "/portal/login"}


def _resolve(schema, components):
    ref = schema.get("$ref")
    return components[ref.rsplit("/", 1)[-1]] if ref else schema


def _body_for(operation, hostile, components):
    content = (operation.get("requestBody") or {}).get("content", {})
    spec = (content.get("application/json") or {}).get("schema")
    if spec is None:
        return None
    schema = _resolve(spec, components)
    body = {}
    for name, prop in (schema.get("properties") or {}).items():
        prop = _resolve(prop, components)
        kind = prop.get("type") or next(
            (
                _resolve(x, components).get("type")
                for x in prop.get("anyOf", [])
                if _resolve(x, components).get("type") != "null"
            ),
            None,
        )
        if kind == "string":
            body[name] = hostile
        elif kind == "integer":
            body[name] = 2**70
        elif kind == "array":
            body[name] = [hostile]
        elif kind == "object":
            body[name] = {"k": hostile}
    return body


def _routes():
    """(path template, method, operation) for everything the app mounts, from its own OpenAPI document (FastAPI wraps included
    routers lazily, so `app.routes` no longer lists them one by one)."""
    document = app.openapi()
    components = document.get("components", {}).get("schemas", {})
    for path, operations in document["paths"].items():
        if path.startswith(SKIP_PREFIXES) or path in SKIP_EXACT:
            continue
        for method, operation in operations.items():
            if method.upper() in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
                yield path, method.upper(), operation, components


def _fill(path, value):
    return re.sub(r"\{[^}:]+(?::[^}]+)?\}", lambda _m: value, path)


def test_no_route_answers_5xx_to_hostile_input(client, world):
    a = world["a"]
    principals = {
        who: {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a[who])}
        for who in ("admin_email", "orderer_email", "approver_email")
    }
    failures = []
    seen = 0
    for (path, method, operation, components), (who, cookies), hostile in itertools.product(
        list(_routes()), principals.items(), (NUL, BIG)
    ):
        for path_value in (UUID, "ab%00cd"):  # a path cannot carry a raw NUL: it arrives percent-encoded
            url = _fill(path, path_value)
            qv = (
                hostile if hostile == NUL else "x" * 5000
            )  # a URL has a length limit of its own; the body carries the 300 KB case
            query = {"q": qv, "state": qv, "owner": qv, "scope": qv, "status": qv, "offset": "9" * 30}
            kwargs = {"cookies": cookies, "params": query}
            body = _body_for(operation, hostile, components) if method in {"POST", "PATCH", "PUT", "DELETE"} else None
            if body is not None:
                kwargs["json"] = body
            response = client.request(method, url, **kwargs)
            seen += 1
            if response.status_code >= 500:
                failures.append(
                    (method, path, who, "NUL" if hostile == NUL else "BIG", path_value != UUID, response.status_code)
                )
    assert seen > 200, f"the census saw only {seen} requests -- it is not covering the app"
    assert not failures, failures[:15]


# ── the specific fields and filters the audit follow-up named: invalid / oversized / NUL are 400, nothing is stored ──


def _cookies(client, world, who="orderer_email"):
    a = world["a"]
    return {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a[who])}


def _count(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        n = cur.fetchone()[0]
    conn.commit()
    return n


def _order_body(world, dao, conn, **over):
    a = world["a"]
    tid = dao.create_test(a["admin"], f"P-{uuid.uuid4().hex[:6]}", "GRCh38", ["BRCA1"])
    conn.commit()
    body = {
        "patient_id": str(a["patient"]),
        "test_id": str(tid),
        "consent_id": str(a["consent"]),
        "required_scope": "testing",
        "priority": "routine",
    }
    body.update(over)
    return body


def test_order_text_fields_ordinary_values_are_unchanged(client, world, dao, conn):
    ok = client.post(
        "/clinic/orders",
        json=_order_body(world, dao, conn, clinical_indication="Family history of early-onset breast cancer. " * 20),
        cookies=_cookies(client, world),
    )
    assert ok.status_code == 201, ok.text


def test_order_oversized_and_nul_text_fields_are_400_and_nothing_is_stored(client, world, dao, conn):
    cookies = _cookies(client, world)
    before = _count(conn, "SELECT count(*) FROM orders")
    for over in (
        {"clinical_indication": "x" * 300_000},
        {"clinical_indication": "ab\x00cd"},
        {"required_scope": "s" * 201},
        {"required_scope": "te\x00st"},
        {"priority": "p" * 300},
    ):
        response = client.post("/clinic/orders", json=_order_body(world, dao, conn, **over), cookies=cookies)
        assert response.status_code == 400, (list(over), response.status_code, response.text[:200])
    assert _count(conn, "SELECT count(*) FROM orders") == before


def test_consent_scope_oversized_and_nul_are_400(client, world, conn):
    a = world["a"]
    cookies = _cookies(client, world)
    before = _count(conn, "SELECT count(*) FROM consents")
    for scope in ("s" * 201, "re\x00search"):
        response = client.post(f"/clinic/patients/{a['patient']}/consents", json={"scope": scope}, cookies=cookies)
        assert response.status_code == 400, (len(scope), response.status_code, response.text[:200])
    assert _count(conn, "SELECT count(*) FROM consents") == before


def test_list_filters_and_the_worklist_owner_reject_nul_and_over_long_values(client, world):
    cookies = _cookies(client, world)
    for url in (
        "/clinic/orders?state=%00",
        "/clinic/orders?priority=%00",
        "/clinic/orders?state=" + "s" * 201,
        "/exceptions/worklist?owner=%00",
        "/exceptions/worklist?owner=" + "o" * 201,
    ):
        response = client.get(url, cookies=cookies)
        assert response.status_code == 400, (url[:60], response.status_code, response.text[:200])
    # and an ordinary filter still works
    assert client.get("/clinic/orders?state=draft", cookies=cookies).status_code == 200
    assert client.get("/exceptions/worklist?owner=lab_operator", cookies=cookies).status_code == 200


def test_an_oversized_resolution_note_is_400_and_the_exception_stays_open(client, world, dao, conn):
    a = world["a"]
    tid = dao.create_test(a["admin"], f"P-{uuid.uuid4().hex[:6]}", "GRCh38", ["BRCA1"])
    oid = dao.create_order(a["orderer"], a["patient"], tid, "testing", a["consent"])
    exc = dao.create_or_reopen_exception(
        a["orderer"], oid, "PRECONDITION_FAILURE", "CONSENT_MISSING", "detail", "orderer", "orderer-1"
    )
    conn.commit()
    cookies = _cookies(client, world)
    for note in ("n" * 20_000, "no\x00te"):
        response = client.patch(
            f"/exceptions/{exc}", json={"resolution_action": "accept_failure", "resolution_note": note}, cookies=cookies
        )
        assert response.status_code == 400, (len(note), response.status_code, response.text[:200])
    assert _count(conn, "SELECT count(*) FROM exceptions WHERE id = %s AND status = 'open'", (exc,)) == 1
    ok = client.patch(
        f"/exceptions/{exc}",
        json={"resolution_action": "accept_failure", "resolution_note": "reviewed"},
        cookies=cookies,
    )
    assert ok.status_code == 200, ok.text


def test_patient_login_enrolment_and_identity_text_are_bounded(client, world, dao, conn):
    a = world["a"]
    cookies = _cookies(client, world, "admin_email")
    before = _count(conn, "SELECT count(*) FROM patient_logins")
    for body in (
        {"email": "e" * 321 + "@x.example", "password": "a-long-enough-passphrase-1"},
        {"email": "a\x00b@x.example", "password": "a-long-enough-passphrase-1"},
        {"email": "ok@x.example", "password": "p" * 2000},
    ):
        response = client.post(f"/admin/patients/{a['patient']}/logins", json=body, cookies=cookies)
        assert response.status_code == 400, (list(body), response.status_code, response.text[:200])
    assert _count(conn, "SELECT count(*) FROM patient_logins") == before
    import pytest

    for field in ("n" * 301, "n\x00n"):
        with pytest.raises(ValueError):
            dao.set_clinician_identity(a["admin"], a["approver_id"], field, "REG-1", "Hospital")
    dao.set_clinician_identity(
        a["admin"], a["approver_id"], "Dr Ordinary", "REG-ORD", "Hospital"
    )  # unchanged for real values


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
