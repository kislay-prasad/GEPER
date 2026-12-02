"""
ONB-64: Origin and `Sec-Fetch-Site` protection of the tenant application, tested on the REAL application object (`clinical.app.app`) and its real
routes, with real HTTP requests through Starlette's TestClient. No database is needed: the guard is an application-level dependency that answers
BEFORE any route dependency (session lookup) or handler runs, which is itself one of the properties pinned here.

What is pinned:
  * the guard is installed once, as an application dependency, and the application still has NO middleware (AUTH-11);
  * EVERY state-changing route of the application (POST, PUT, PATCH, DELETE, found by walking `app.routes`) refuses a cross-site request with the one
    fixed 403 body, before authentication (so a refusal is the same for an existing and for an invented path parameter, and no 401 oracle exists);
  * the rule matrix: same-origin, cross-origin, same-site, cross-site, `Origin: null`, a non-http scheme, no headers (non-browser clients), safe
    methods, the additive allow-list (case, trailing slash, an allow-listed origin that the browser labels cross-site), and a reverse proxy that
    rewrites `Host`;
  * non-browser compatibility: a request with credentials and neither header is NOT refused by the guard.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from clinical import origin_guard
from clinical.app import app

STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
LOGIN = "/auth/login"
HOST = "clinic.test"
BODY = {}  # an invalid body: a request that passes the guard is answered 422 (validation) with no database involved


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv(origin_guard.ALLOWED_ORIGINS_ENV, raising=False)
    return TestClient(app, base_url=f"http://{HOST}", raise_server_exceptions=False)


def _post(client, headers=None, path=LOGIN):
    return client.post(path, json=BODY, headers=headers or {})


def _refused(res) -> bool:
    return res.status_code == 403 and res.json() == {"detail": origin_guard.REFUSAL_DETAIL}


def _walk(routes):
    """Every APIRoute, with included routers flattened (newer FastAPI wraps an included router in `_IncludedRouter`; older versions inline its routes)."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _walk(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def _state_changing_routes():
    """(method, path) of every state-changing route, read from the OpenAPI document (what the application serves, whatever the FastAPI version)."""
    schema = app.openapi()
    for path, item in sorted(schema["paths"].items()):
        for method in sorted(m.upper() for m in item if m.upper() in STATE_CHANGING):
            yield method, path


def _fill(path: str) -> str:
    out = path
    while "{" in out:
        start = out.index("{")
        end = out.index("}", start)
        out = out[:start] + str(uuid.uuid4()) + out[end + 1 :]
    return out


class TestInstallation:
    def test_the_guard_is_one_application_dependency_and_there_is_still_no_middleware(self):
        calls = [d.dependency for d in app.router.dependencies]
        assert calls.count(origin_guard.require_same_origin) == 1
        assert app.user_middleware == []  # AUTH-11 stays true

    def test_the_census_finds_the_state_changing_routes(self):
        routes = list(_state_changing_routes())
        assert len(routes) > 50, "the census must find the real routes, not an empty list"
        for known in (("POST", LOGIN), ("POST", "/portal/login"), ("POST", "/auth/logout")):
            assert known in routes, known
        # the OpenAPI census equals a structural walk of the routers: no state-changing route is hidden from the schema
        walked = sorted((m, r.path) for r in _walk(app.routes) if r.include_in_schema for m in r.methods & STATE_CHANGING)
        assert walked == sorted(routes)
        assert [r.path for r in _walk(app.routes) if (r.methods & STATE_CHANGING) and not r.include_in_schema] == []


class TestEveryStateChangingRoute:
    def test_every_route_refuses_a_cross_site_request_before_authentication(self, client):
        refused = []
        for method, path in _state_changing_routes():
            res = client.request(method, _fill(path), json=BODY, headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
            assert _refused(res), (method, path, res.status_code, res.text[:120])
            refused.append((method, path))
        assert len(refused) == len(list(_state_changing_routes()))

    def test_a_refusal_is_the_same_whatever_the_path_parameter_or_session_is(self, client):
        paths = [p for _, p in _state_changing_routes() if "{" in p][:5]
        assert paths
        bodies = set()
        for path in paths:
            for ident in (str(uuid.uuid4()), "not-a-uuid", "0"):
                filled = path
                while "{" in filled:
                    s = filled.index("{")
                    e = filled.index("}", s)
                    filled = filled[:s] + ident + filled[e + 1 :]
                res = client.post(filled, json=BODY, headers={"Sec-Fetch-Site": "cross-site"})
                assert res.status_code == 403
                bodies.add(res.text)
        assert len(bodies) == 1

    def test_without_the_headers_the_guard_does_not_answer(self, client):
        # the same routes WITHOUT the browser headers are not answered by the guard (they are 401, 422, 404... as before)
        # the guard's own body never appears for a request without the browser headers, on any state-changing route
        for method, path in _state_changing_routes():
            res = client.request(method, _fill(path), json=BODY)
            assert not _refused(res), (method, path)


class TestTheRuleMatrix:
    @pytest.mark.parametrize(
        "headers",
        [
            {"Origin": f"http://{HOST}"},
            {"Origin": f"https://{HOST}"},  # the scheme is not compared (TLS is terminated before the app), the host is
            {"Origin": f"HTTP://{HOST.upper()}"},
            {"Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Site": "none"},
            {"Origin": f"https://{HOST}", "Sec-Fetch-Site": "same-origin"},
            {},  # a non-browser client
        ],
    )
    def test_same_origin_and_non_browser_requests_pass(self, client, headers):
        assert not _refused(_post(client, headers))

    @pytest.mark.parametrize(
        "headers",
        [
            {"Origin": "https://evil.example"},
            {"Origin": f"https://sub.{HOST}"},
            {"Origin": f"https://{HOST}:8443"},
            {"Origin": "null"},
            {"Origin": "ftp://clinic.test"},
            {"Origin": ""},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Sec-Fetch-Site": "Cross-Site"},
            {"Sec-Fetch-Site": "anything"},
            {"Origin": f"https://{HOST}", "Sec-Fetch-Site": "same-site"},
            {"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"},
        ],
    )
    def test_cross_origin_and_cross_site_requests_are_refused(self, client, headers):
        assert _refused(_post(client, headers))

    @pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
    def test_safe_methods_are_never_refused_by_the_guard(self, client, method):
        res = client.request(method, "/healthz", headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
        assert not _refused(res)

    @pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
    def test_every_state_changing_method_is_covered_by_the_real_dependency(self, method):
        # the application serves only some of these methods, so the REAL dependency is also mounted on a probe application with a route for each
        probe = FastAPI(dependencies=[Depends(origin_guard.require_same_origin)])
        probe.add_api_route("/probe", lambda: {"ok": True}, methods=[method, "GET"])
        c = TestClient(probe, base_url=f"http://{HOST}")
        assert _refused(c.request(method, "/probe", headers={"Sec-Fetch-Site": "cross-site"}))
        assert _refused(c.request(method, "/probe", headers={"Origin": "https://evil.example"}))
        assert c.request(method, "/probe").status_code == 200
        assert c.request(method, "/probe", headers={"Origin": f"http://{HOST}"}).status_code == 200
        assert c.get("/probe", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200  # a safe method is never refused

    def test_the_methods_the_application_really_serves_are_all_covered(self, client):
        methods = {m for m, _ in _state_changing_routes()}
        assert "POST" in methods
        for method in methods:
            for m, p in (x for x in _state_changing_routes() if x[0] == method):
                assert _refused(client.request(m, _fill(p), json=BODY, headers={"Sec-Fetch-Site": "same-site"})), (m, p)


class TestTheAllowList:
    def test_an_allow_listed_origin_passes_even_when_the_browser_says_cross_site(self, client, monkeypatch):
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, "https://app.hospital.example")
        res = _post(client, {"Origin": "https://app.hospital.example", "Sec-Fetch-Site": "cross-site"})
        assert not _refused(res)
        res = _post(client, {"Origin": "https://app.hospital.example", "Sec-Fetch-Site": "same-site"})
        assert not _refused(res)

    def test_the_list_is_case_and_trailing_slash_tolerant_and_holds_several_entries(self, client, monkeypatch):
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, " HTTPS://App.Hospital.example/ , https://other.example ")
        assert not _refused(_post(client, {"Origin": "https://app.hospital.example"}))
        assert not _refused(_post(client, {"Origin": "https://OTHER.example/", "Sec-Fetch-Site": "cross-site"}))

    def test_the_list_only_adds_an_origin(self, client, monkeypatch):
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, "https://app.hospital.example")
        assert _refused(_post(client, {"Origin": "https://evil.example"}))
        assert _refused(_post(client, {"Sec-Fetch-Site": "cross-site"}))  # no Origin to match: still refused
        assert not _refused(_post(client, {"Origin": f"https://{HOST}"}))  # the own host still passes

    @pytest.mark.parametrize("value", ["", "   ", ",,,"])
    def test_an_empty_list_changes_nothing(self, client, monkeypatch, value):
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, value)
        assert _refused(_post(client, {"Origin": "https://evil.example"}))

    def test_a_substring_or_prefix_of_an_entry_does_not_match(self, client, monkeypatch):
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, "https://app.hospital.example")
        for origin in ("https://app.hospital.example.evil.example", "https://hospital.example", "https://xapp.hospital.example"):
            assert _refused(_post(client, {"Origin": origin}))


class TestBehindAReverseProxy:
    def test_a_proxy_that_rewrites_host_breaks_browser_writes_unless_the_public_origin_is_listed(self, client, monkeypatch):
        internal = {"Host": "clinical-api:8000", "Origin": "https://clinic.example.org"}
        assert _refused(_post(client, internal))  # the documented day-one failure mode
        monkeypatch.setenv(origin_guard.ALLOWED_ORIGINS_ENV, "https://clinic.example.org")
        assert not _refused(_post(client, internal))

    def test_a_proxy_that_preserves_host_needs_no_configuration(self, client):
        assert not _refused(_post(client, {"Host": "clinic.example.org", "Origin": "https://clinic.example.org"}))

    def test_x_forwarded_host_is_not_trusted(self, client):
        res = _post(client, {"Origin": "https://evil.example", "X-Forwarded-Host": "evil.example"})
        assert _refused(res)


class TestNonBrowserCompatibility:
    def test_a_service_client_with_credentials_and_no_browser_headers_is_not_refused(self, client):
        res = client.post(LOGIN, json=BODY, headers={"Authorization": "Bearer service-token", "User-Agent": "curl/8"}, cookies={"x": "y"})
        assert not _refused(res)
