"""
clinical/tests/test_vf07_trusted_proxies.py
───────────────────────────────────────────
VF-07 / B8: the reverse-proxy trust configuration is VALIDATED, and `X-Forwarded-For` is believed only from configured proxies.

Part A needs no database: `clinical/trusted_proxies.py` (what is refused, with the reason), the request-time rule
(`auth_endpoints._effective_client_host`) with the NEGATIVE cases (untrusted peer, spoofed header, garbage, several hops, IPv6)
and the structural wiring (start-up refusal, `/readyz`, compose pass-through, env example).
Part B uses the real database and the real HTTP login route: a spoofed `X-Forwarded-For` cannot change the throttle bucket, the
`sessions.ip_address` or the `audit_log.ip_address`; from a configured proxy it does.

The older AUTH-02 rows live in test_stab_founder_batch3_perimeter_and_privacy.py and are unchanged; this file adds to them.
"""

from __future__ import annotations

import ast
import pathlib
import re
import subprocess
import sys
import uuid

import pytest
import yaml
from starlette.requests import Request

from clinical import auth_endpoints as ae
from clinical import trusted_proxies as tp
from clinical.tests import test_w132_staff_login_route as _login_route

# the fixtures and constants of the real login route (the pattern the processing tests use: re-bind, so pytest finds the fixtures here)
clinical_dsn = _login_route.clinical_dsn
seeded = _login_route.seeded
STAFF_PASSWORD = _login_route.STAFF_PASSWORD
USER_AGENT = _login_route.USER_AGENT

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENV = tp.TRUSTED_PROXIES_ENV


def _request(peer, forwarded=None, *, extra_headers=()):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    headers.extend(extra_headers)
    return Request({"type": "http", "headers": headers, "client": (peer, 40000) if peer else None})


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.delenv(tp.UVICORN_FORWARDED_ALLOW_ENV, raising=False)
    ae._LOGIN_THROTTLE.reset()
    yield
    ae._LOGIN_THROTTLE.reset()


# ── A1. validation ────────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "value",
    ["", "   ", ",", " , ,", "10.0.0.1", "10.0.0.0/24", "10.0.0.5/24", "2001:db8::1", "2001:db8::/32", "10.0.0.1, 192.0.2.0/29 ,2001:db8::/48", "127.0.0.1"],
)
def test_valid_values_are_accepted_and_unset_or_blank_means_nothing_is_trusted(value):
    assert tp.problems(value) == []


@pytest.mark.parametrize(
    "value, fragment",
    [
        ("10.0.0.0/33", "not an IP address or CIDR network"),
        ("10.0.0", "not an IP address or CIDR network"),
        ("999.1.1.1", "not an IP address or CIDR network"),
        ("proxy.example", "not an IP address or CIDR network"),
        ("garbage", "not an IP address or CIDR network"),
        ("2001:db8::/129", "not an IP address or CIDR network"),
        ("10.0.0.1;10.0.0.2", "not an IP address or CIDR network"),
        ("10.0.0.1 10.0.0.2", "not an IP address or CIDR network"),
        ("*", "wildcard"),
        ("10.0.*", "wildcard"),
        ("0.0.0.0/0", "/0"),
        ("::/0", "/0"),
        ("0.0.0.0", "unspecified"),
        ("::", "unspecified"),
        ("10.0.0.1,garbage", "'garbage'"),
    ],
)
def test_each_refusal_names_the_entry_and_the_reason(value, fragment):
    found = tp.problems(value)
    assert found, value
    assert any(fragment in line for line in found), found


def test_one_bad_entry_among_good_ones_is_still_refused_not_silently_dropped():
    assert tp.problems("10.0.0.1, 192.0.2.0/99, 10.0.0.2")  # the old parser would have kept the other two and said nothing


def test_the_message_never_grows_without_bound():
    (line,) = tp.problems("x" * 5000)
    assert len(line) < 400


def test_the_uvicorn_proxy_list_is_held_to_the_same_wildcard_rule():
    assert tp.configuration_problems({"FORWARDED_ALLOW_IPS": "*"})
    assert tp.configuration_problems({"FORWARDED_ALLOW_IPS": "0.0.0.0/0"})
    assert tp.configuration_problems({"FORWARDED_ALLOW_IPS": "127.0.0.1,172.30.0.0/29"}) == []
    assert tp.configuration_problems({"FORWARDED_ALLOW_IPS": ""}) == []


def test_require_valid_configuration_raises_with_a_message_that_names_the_setting():
    with pytest.raises(tp.TrustedProxiesConfigError) as caught:
        tp.require_valid_configuration({ENV: "10.0.0.0/33"})
    message = str(caught.value)
    assert ENV in message and "Refusing to start" in message and "10.0.0.0/33" in message
    tp.require_valid_configuration({ENV: "10.0.0.1"})
    tp.require_valid_configuration({})


def test_there_is_no_override_that_allows_a_wildcard():
    source = (ROOT / "clinical" / "trusted_proxies.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    tree = ast.parse(source)
    # no environment variable other than the two settings is read, so nothing can switch the refusal off
    reads = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.isupper() and "_" in n.value]
    assert set(reads) <= {"CLINICAL_TRUSTED_PROXIES", "FORWARDED_ALLOW_IPS"}, reads
    assert "ALLOW_ANY" not in code and "OVERRIDE" not in code.upper().replace("NO OVERRIDE", "")


# ── A2. start-up refusal and /readyz ────────────────────────────────────────────────────────────────────────────────────


def _import_app(env_value):
    return subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r); import clinical.app" % str(ROOT)],
        env={"PATH": "/usr/bin:/bin", "CLINICAL_TRUSTED_PROXIES": env_value, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("bad", ["10.0.0.0/33", "*", "0.0.0.0/0", "::/0", "nonsense"])
def test_the_service_refuses_to_start_on_an_invalid_value(bad):
    """A real process importing the application object (what uvicorn does) fails with the reason, not later and not silently."""
    done = _import_app(bad)
    assert done.returncode != 0
    assert "TrustedProxiesConfigError" in done.stderr and "Refusing to start" in done.stderr, done.stderr[-600:]
    assert "CLINICAL_TRUSTED_PROXIES" in done.stderr


def test_the_service_starts_on_a_valid_value_and_on_none():
    for value in ("", "172.30.0.0/29,192.0.2.10"):
        done = _import_app(value)
        assert done.returncode == 0, done.stderr[-800:]


def test_readyz_fails_by_name_on_an_invalid_value_before_it_touches_the_database(monkeypatch):
    from fastapi.testclient import TestClient

    from clinical.app import app

    monkeypatch.setenv(ENV, "10.0.0.0/33")
    response = TestClient(app).get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["reason"] == "trusted_proxies_invalid", body
    assert "CLINICAL_TRUSTED_PROXIES" in body["detail"]


def test_the_startup_check_is_called_before_the_application_object_is_created():
    tree = ast.parse((ROOT / "clinical" / "app.py").read_text(encoding="utf-8"))
    call_line = next(
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "require_valid_configuration"
    )
    app_line = next(
        n.lineno for n in tree.body if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "app" for t in n.targets)
    )
    assert call_line < app_line


# ── A3. the request-time rule: negative cases ────────────────────────────────────────────────────────────────────────────


def test_a_wide_open_value_that_somehow_reaches_the_parser_still_trusts_nobody(monkeypatch):
    # The hop is of the OTHER address family than the wide network, so a /0 that were accepted would not swallow it ("every hop trusted"
    # falls back to the peer, which would make this row vacuous): an accepted 0.0.0.0/0 would believe the IPv6 hop, an accepted ::/0 the IPv4 one.
    cases = (
        ("0.0.0.0/0", "198.51.100.7", "2001:db8::9"),
        ("::/0", "2001:db8::1", "203.0.113.9"),
        ("0.0.0.0", "198.51.100.7", "2001:db8::9"),
        ("::", "2001:db8::1", "203.0.113.9"),
        ("*", "198.51.100.7", "203.0.113.9"),
    )
    for value, peer, forged in cases:
        monkeypatch.setenv(ENV, value)
        assert ae._effective_client_host(_request(peer, forged)) == peer, value


def test_an_untrusted_peer_sending_x_forwarded_for_is_ignored_in_every_form(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    for header in ("203.0.113.9", "203.0.113.9, 10.0.0.1", "10.0.0.1", "::1", "unknown", "", "203.0.113.9,203.0.113.10"):
        assert ae._effective_client_host(_request("198.51.100.7", header)) == "198.51.100.7", header


def test_the_header_is_not_read_when_nothing_is_configured(monkeypatch):
    for header in ("203.0.113.9", "203.0.113.9, 10.0.0.1"):
        assert ae._effective_client_host(_request("10.0.0.1", header)) == "10.0.0.1"


def test_a_trusted_peer_is_honoured(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    assert ae._effective_client_host(_request("10.0.0.1", "203.0.113.9")) == "203.0.113.9"


def test_several_hops_the_rightmost_hop_that_is_not_a_trusted_proxy_wins(monkeypatch):
    """Documented rule: `client, proxy1, proxy2` with proxy1/proxy2 configured -> client; an address a caller prepends at the
    LEFT of the header (before the client) is never chosen."""
    monkeypatch.setenv(ENV, "10.0.0.0/24")
    # nginx appends the address it saw to whatever the caller sent: caller wrote 1.1.1.1, nginx saw 203.0.113.9
    assert ae._effective_client_host(_request("10.0.0.1", "1.1.1.1, 203.0.113.9")) == "203.0.113.9"
    # a chain of two trusted proxies
    assert ae._effective_client_host(_request("10.0.0.1", "203.0.113.9, 10.0.0.2")) == "203.0.113.9"
    assert ae._effective_client_host(_request("10.0.0.1", "1.1.1.1, 203.0.113.9, 10.0.0.2")) == "203.0.113.9"
    # an untrusted hop in the middle stops the walk: the hops to its left are the caller's claims
    assert ae._effective_client_host(_request("10.0.0.1", "1.1.1.1, 198.51.100.50, 10.0.0.2")) == "198.51.100.50"
    # every hop trusted: there is no client to name, so the peer
    assert ae._effective_client_host(_request("10.0.0.1", "10.0.0.2, 10.0.0.3")) == "10.0.0.1"


@pytest.mark.parametrize(
    "header",
    ["garbage", "203.0.113.9, garbage", "garbage, 203.0.113.9", "203.0.113.9:443", "[2001:db8::1]:443", "999.999.1.1", ",", " , ", "203.0.113.9;x", "'; DROP TABLE sessions;--", "\x00", "a" * 4000],
)
def test_a_garbage_header_from_a_trusted_peer_falls_back_to_the_peer_never_to_a_guess(monkeypatch, header):
    monkeypatch.setenv(ENV, "10.0.0.1")
    # the rightmost hop is read first; a hop that is not an address ends the walk at the peer
    expected = "203.0.113.9" if header == "garbage, 203.0.113.9" else "10.0.0.1"
    assert ae._effective_client_host(_request("10.0.0.1", header)) == expected


def test_a_hop_name_cannot_be_smuggled_through_a_second_header_line(monkeypatch):
    """Two X-Forwarded-For lines: Starlette's `headers.get` returns the first only. The proxy must append to a single line
    (docs/DEPLOYMENT_SECURITY_HEADERS.md); this pins that the application reads exactly one value and never invents a join."""
    monkeypatch.setenv(ENV, "10.0.0.1")
    request = _request("10.0.0.1", "203.0.113.9", extra_headers=[(b"x-forwarded-for", b"1.2.3.4")])
    assert ae._effective_client_host(request) == "203.0.113.9"  # the FIRST line only; the second is never merged or preferred


def test_ipv6_peers_hops_and_networks(monkeypatch):
    monkeypatch.setenv(ENV, "2001:db8::/32, 10.0.0.1")
    assert ae._effective_client_host(_request("2001:db8::5", "2001:4860:4860::8888")) == "2001:4860:4860::8888"
    assert ae._effective_client_host(_request("2001:db8::5", "203.0.113.9")) == "203.0.113.9"  # IPv4 client behind an IPv6 proxy
    assert ae._effective_client_host(_request("10.0.0.1", "2001:4860:4860::8888")) == "2001:4860:4860::8888"
    # a peer outside every network is not believed, IPv6 or not
    assert ae._effective_client_host(_request("2001:4860::1", "203.0.113.9")) == "2001:4860::1"
    # every hop inside a trusted network: there is no client to name, so the peer
    assert ae._effective_client_host(_request("2001:db8::5", "2001:db8::9")) == "2001:db8::5"  # all hops trusted -> peer


def test_ipv6_is_normalised_so_one_client_cannot_split_its_bucket_by_spelling(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    first = ae._client_ip(_request("10.0.0.1", "2001:DB8:0:0:0:0:0:1"))
    second = ae._client_ip(_request("10.0.0.1", "2001:db8::1"))
    assert first == second == "2001:db8::1"


def test_a_spoofed_header_cannot_choose_the_throttle_key(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    for forged in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
        assert ae._throttle_source(_request("198.51.100.7", forged)) == "198.51.100.7"
    # and from a trusted peer the key is the proxy-observed client, not the leftmost claim
    assert ae._throttle_source(_request("10.0.0.1", "1.1.1.1, 203.0.113.9")) == "203.0.113.9"


def test_a_spoofed_header_cannot_choose_the_recorded_address(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    assert ae._client_ip(_request("198.51.100.7", "1.1.1.1")) == "198.51.100.7"
    assert ae._client_ip(_request("198.51.100.7", "'; DROP TABLE audit_log;--")) == "198.51.100.7"
    assert ae._client_ip(_request("10.0.0.1", "1.1.1.1, 203.0.113.9")) == "203.0.113.9"


def test_the_login_throttle_bucket_is_not_resettable_by_rotating_the_header(monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    limit = ae._LOGIN_THROTTLE._max_attempts
    for i in range(limit):
        ae._rate_limit_login(_request("198.51.100.7", f"1.1.1.{i}"))
    with pytest.raises(Exception):
        ae._rate_limit_login(_request("198.51.100.7", "9.9.9.9"))


# ── A4. configuration plumbing ───────────────────────────────────────────────────────────────────────────────────────────


def test_the_clinical_compose_file_passes_the_variable_through_with_an_empty_default():
    compose = yaml.safe_load((ROOT / "docker-compose.clinical.yml").read_text(encoding="utf-8"))
    environment = compose["services"]["clinical-api"]["environment"]
    assert environment["CLINICAL_TRUSTED_PROXIES"] == "${CLINICAL_TRUSTED_PROXIES:-}"
    assert environment["FORWARDED_ALLOW_IPS"] == "${CLINICAL_FORWARDED_ALLOW_IPS:-127.0.0.1}"
    for name, service in compose["services"].items():
        if name == "clinical-platform":
            # MIGRATION 0024 / WP2: the platform plane (a second service, behind ITS OWN proxy, not the hospitals') takes the same application setting
            # from its OWN variables, with the same empty default (nothing trusted) and the same start-up validation (platform_app imports the same check)
            env = service["environment"]
            assert env["CLINICAL_TRUSTED_PROXIES"] == "${CLINICAL_PLATFORM_TRUSTED_PROXIES:-}"
            assert env["FORWARDED_ALLOW_IPS"] == "${CLINICAL_PLATFORM_FORWARDED_ALLOW_IPS:-127.0.0.1}"
        elif name != "clinical-api":
            assert "CLINICAL_TRUSTED_PROXIES" not in (service.get("environment") or {}), name


def test_the_env_example_documents_the_variable_and_never_a_wildcard():
    text = (ROOT / ".env.clinical.example").read_text(encoding="utf-8")
    assert re.search(r"^# CLINICAL_TRUSTED_PROXIES=\s*$", text, re.M), "the commented, empty example line is missing"
    assert not re.search(r"^\s*CLINICAL_TRUSTED_PROXIES\s*=\s*\S*[*]", text, re.M)
    assert not re.search(r"^\s*CLINICAL_TRUSTED_PROXIES\s*=\s*0\.0\.0\.0/0", text, re.M)


def test_the_processing_stack_does_not_use_the_forwarded_address():
    """The processing API authenticates with an API key bound to an organisation and records no client address, so the setting
    does not apply there: no module of geper/api reads the peer address or X-Forwarded-For."""
    for path in (ROOT / "geper" / "api").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "x-forwarded-for" not in text.lower(), path.name
        assert "request.client" not in text, path.name


def test_the_security_headers_document_names_the_real_probe_routes_and_the_validation():
    text = (ROOT / "docs" / "DEPLOYMENT_SECURITY_HEADERS.md").read_text(encoding="utf-8")
    assert "/healthz" in text
    assert not re.search(r"/health(?![a-z])", text), "the document names a /health route that does not exist"
    for needle in ("CLINICAL_TRUSTED_PROXIES", "trusted_proxies_invalid", "Refusing to start"):
        assert needle in text, needle


# ── B. through the real HTTP login route and the real database ──────────────────────────────────────────────────────────


def _client(peer, **headers):
    from fastapi.testclient import TestClient

    from clinical.app import app

    return TestClient(app, client=(peer, 45678), headers={"User-Agent": USER_AGENT, **headers})


def _login(client, seeded, password=STAFF_PASSWORD, email="staff@a.example", **extra_headers):
    return client.post(
        "/auth/login", json={"email": email, "org_id": seeded["org_id"], "password": password}, headers=extra_headers
    )


def _session_ip(clinical_dsn, response):
    import psycopg

    cookie = response.headers.get_list("set-cookie")[0]
    session_id = uuid.UUID(cookie.split("=", 1)[1].split(";", 1)[0])
    with psycopg.connect(clinical_dsn, autocommit=True, connect_timeout=10) as connection:
        row = connection.execute("SELECT ip_address FROM sessions WHERE session_id = %s", (session_id,)).fetchone()
    return str(row[0])


def _failed_login_addresses(clinical_dsn):
    import psycopg

    with psycopg.connect(clinical_dsn, autocommit=True, connect_timeout=10) as connection:
        rows = connection.execute(
            "SELECT ip_address FROM audit_log WHERE action ILIKE '%fail%' AND ip_address IS NOT NULL ORDER BY log_id"
        ).fetchall()
    return [str(r[0]) for r in rows]


def test_through_the_route_an_untrusted_peer_cannot_write_its_own_address_into_the_session_or_the_audit(
    clinical_dsn, seeded, monkeypatch
):
    monkeypatch.setenv(ENV, "10.0.0.1")
    client = _client("198.51.100.7")
    bad = _login(client, seeded, password="not the password", **{"X-Forwarded-For": "1.2.3.4"})
    assert bad.status_code == 401
    good = _login(client, seeded, **{"X-Forwarded-For": "1.2.3.4"})
    assert good.status_code == 204, good.text
    assert _session_ip(clinical_dsn, good) == "198.51.100.7"
    addresses = _failed_login_addresses(clinical_dsn)
    assert addresses and set(addresses) == {"198.51.100.7"}, addresses


def test_through_the_route_a_configured_proxy_names_the_client_and_a_spoofed_left_hop_is_ignored(
    clinical_dsn, seeded, monkeypatch
):
    monkeypatch.setenv(ENV, "10.0.0.1")
    client = _client("10.0.0.1")
    bad = _login(client, seeded, password="not the password", **{"X-Forwarded-For": "6.6.6.6, 203.0.113.9"})
    assert bad.status_code == 401
    good = _login(client, seeded, **{"X-Forwarded-For": "6.6.6.6, 203.0.113.9"})
    assert good.status_code == 204, good.text
    assert _session_ip(clinical_dsn, good) == "203.0.113.9"
    assert set(_failed_login_addresses(clinical_dsn)) == {"203.0.113.9"}


def test_through_the_route_with_nothing_configured_the_header_is_ignored_even_from_a_proxy_address(
    clinical_dsn, seeded, monkeypatch
):
    client = _client("10.0.0.1")
    good = _login(client, seeded, **{"X-Forwarded-For": "203.0.113.9"})
    assert good.status_code == 204, good.text
    assert _session_ip(clinical_dsn, good) == "10.0.0.1"


def test_through_the_route_rotating_a_forged_header_does_not_escape_the_throttle(clinical_dsn, seeded, monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    client = _client("198.51.100.7")
    limit = ae._LOGIN_THROTTLE._max_attempts
    statuses = [
        _login(client, seeded, password="wrong", email=f"nobody{i}@a.example", **{"X-Forwarded-For": f"1.1.1.{i}"}).status_code
        for i in range(limit + 3)
    ]
    assert 429 in statuses, statuses
    assert statuses.index(429) <= limit, statuses


def test_through_the_route_two_clients_behind_one_trusted_proxy_have_separate_buckets(clinical_dsn, seeded, monkeypatch):
    monkeypatch.setenv(ENV, "10.0.0.1")
    client = _client("10.0.0.1")
    limit = ae._LOGIN_THROTTLE._max_attempts
    for i in range(limit + 1):
        _login(client, seeded, password="wrong", email=f"nobody{i}@a.example", **{"X-Forwarded-For": "203.0.113.9"})
    assert _login(client, seeded, password="wrong", email="x@a.example", **{"X-Forwarded-For": "203.0.113.9"}).status_code == 429
    other = _login(client, seeded, **{"X-Forwarded-For": "203.0.113.10"})
    assert other.status_code == 204, other.text
