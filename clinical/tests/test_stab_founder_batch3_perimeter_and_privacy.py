"""
Founder decisions, batch 3 (see GEPER_DECISION_RECONCILIATION.md):

  AUTH-02  trust ONLY explicitly configured proxies for the forwarded client address
  AUTH-07  no patient name or date of birth in NEW audit entries (identifiers instead; existing rows untouched)
  AUTH-13  keep the system-principal session behaviour; keep its id out of logs; no schema change
  AUTH-11  security headers are set at the hospital reverse proxy, with NO application middleware (documented, guarded)

The AUTH-02 rows need no database. The AUTH-07 and AUTH-13 rows use the real schema.
"""

import ast
import pathlib

import pytest
from starlette.requests import Request

from clinical import auth_endpoints as ae
from clinical.data_access import scrub_audit_details
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    session_a,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _request(peer, forwarded=None):
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "headers": headers, "client": (peer, 40000) if peer else None})


@pytest.fixture(autouse=True)
def _clean_throttle(monkeypatch):
    monkeypatch.delenv(ae._TRUSTED_PROXIES_ENV, raising=False)
    ae._LOGIN_THROTTLE.reset()
    yield
    ae._LOGIN_THROTTLE.reset()


# ── AUTH-02 ──


def test_by_default_nothing_is_trusted_and_the_header_is_ignored():
    assert ae._effective_client_host(_request("10.0.0.1", "203.0.113.9")) == "10.0.0.1"
    assert ae._throttle_source(_request("10.0.0.1", "203.0.113.9")) == "10.0.0.1"


def test_a_configured_proxy_may_name_the_client(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.1")
    assert ae._effective_client_host(_request("10.0.0.1", "203.0.113.9")) == "203.0.113.9"


def test_a_peer_that_is_not_a_configured_proxy_cannot_choose_its_address(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.1")
    assert ae._effective_client_host(_request("198.51.100.7", "203.0.113.9")) == "198.51.100.7"


def test_the_rightmost_untrusted_hop_wins_so_a_spoofed_left_entry_is_ignored(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.0/8")
    request = _request("10.0.0.1", "6.6.6.6, 203.0.113.9, 10.0.0.2")
    assert ae._effective_client_host(request) == "203.0.113.9"


@pytest.mark.parametrize("forwarded", [None, "", "not-an-address", "203.0.113.9, garbage", "10.0.0.2, 10.0.0.3"])
def test_a_missing_malformed_or_all_trusted_header_falls_back_to_the_peer(monkeypatch, forwarded):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.0/8")
    assert ae._effective_client_host(_request("10.0.0.1", forwarded)) == "10.0.0.1"


def test_an_unparseable_configuration_entry_is_dropped_never_guessed(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "garbage, 10.0.0.1 ,")
    assert ae._effective_client_host(_request("10.0.0.1", "203.0.113.9")) == "203.0.113.9"
    assert ae._effective_client_host(_request("10.0.0.2", "203.0.113.9")) == "10.0.0.2"


def test_ipv6_proxies_and_clients(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "2001:db8::/32")
    assert ae._effective_client_host(_request("2001:db8::1", "198.51.100.9")) == "198.51.100.9"
    assert ae._effective_client_host(_request("2001:4860::1", "198.51.100.9")) == "2001:4860::1"


def test_the_address_recorded_on_a_session_follows_the_same_rule(monkeypatch):
    assert ae._client_ip(_request("10.0.0.1", "203.0.113.9")) == "10.0.0.1"
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.1")
    assert ae._client_ip(_request("10.0.0.1", "203.0.113.9")) == "203.0.113.9"
    assert ae._client_ip(_request(None)) is None


def _spend_the_window(request):
    refused = 0
    for _ in range(ae._LOGIN_THROTTLE._max_attempts + 1):
        try:
            ae._rate_limit_login(request)
        except Exception:  # HTTPException 429
            refused += 1
    return refused


def test_behind_a_trusted_proxy_each_client_has_its_own_login_bucket(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.1")
    assert _spend_the_window(_request("10.0.0.1", "203.0.113.9")) == 1  # client A is throttled
    ae._rate_limit_login(_request("10.0.0.1", "203.0.113.10"))  # client B behind the same proxy is NOT


def test_with_nothing_configured_the_proxy_is_one_global_bucket_as_before():
    assert _spend_the_window(_request("10.0.0.1", "203.0.113.9")) == 1
    with pytest.raises(Exception):
        ae._rate_limit_login(_request("10.0.0.1", "203.0.113.10"))  # same peer, so the same bucket


def test_a_caller_cannot_reset_its_own_bucket_by_rewriting_the_header(monkeypatch):
    monkeypatch.setenv(ae._TRUSTED_PROXIES_ENV, "10.0.0.1")
    _spend_the_window(_request("198.51.100.7", "1.1.1.1"))
    with pytest.raises(Exception):
        ae._rate_limit_login(_request("198.51.100.7", "2.2.2.2"))  # untrusted peer: header ignored, same bucket


# ── AUTH-07 ──


def _audit_rows(conn, action):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT resource_id, outcome, details::text FROM audit_log WHERE action = %s ORDER BY log_id", (action,)
        )
        rows = cur.fetchall()
    conn.commit()
    return rows


def test_a_new_patient_audit_entry_names_the_patient_by_identifier_only(dao, conn, session_a):
    import datetime

    patient_id = dao.create_patient(session_a, "Ada Lovelace", datetime.date(1990, 12, 10), "F")
    rows = _audit_rows(conn, "patient_created")
    assert len(rows) == 1
    resource_id, outcome, details = rows[0]
    assert outcome == "success" and resource_id == str(patient_id)
    for forbidden in ("Ada", "Lovelace", "1990", "12-10", '"name"', '"dob"'):
        assert forbidden not in details, forbidden


def test_a_refused_patient_creation_leaves_no_name_or_date_in_its_audit_row_either(dao, conn, session_a, org_a):
    import datetime

    from clinical.data_access import AuthorizationError

    nobody = dao.create_user(org_a, "no-roles@org-a.test", "password")
    no_roles = dao.login("no-roles@org-a.test", org_a, "password")
    with pytest.raises(AuthorizationError):
        dao.create_patient(no_roles, "Grace Hopper", datetime.date(1985, 3, 3), "F")
    rows = _audit_rows(conn, "patient_created")
    assert rows and all("Grace" not in r[2] and "Hopper" not in r[2] and "1985" not in r[2] for r in rows)
    assert nobody


# ── AUTH-13 ──

_LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "log"}
_SCANNED = [
    "clinical/data_access.py",
    "clinical/endpoints.py",
    "clinical/app.py",
    "geper/api/submission_worker.py",
    "geper/api/exception_retry_worker.py",
]


def _mentions_a_session_id(node):
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and child.attr in {"session_id", "_session_id"}:
            return True
        if isinstance(child, ast.Name) and child.id in {"session_id", "system_session_id"}:
            return True
    return False


@pytest.mark.parametrize("relative", _SCANNED)
def test_no_log_statement_carries_a_session_id(relative):
    """AUTH-13: the system-principal session id is a bearer credential. No logging call in the modules that mint or use it may
    take a session id as an argument (the audit log has its own reference form, `session_audit_ref`)."""
    path = ROOT / relative
    if not path.exists():
        pytest.skip(f"{relative} not present")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _LOG_METHODS:
            receiver = ast.unparse(node.func.value)
            if ("log" in receiver.lower()) and any(_mentions_a_session_id(a) for a in [*node.args, *node.keywords]):
                offenders.append((relative, node.lineno))
    assert offenders == [], offenders


def test_the_scan_can_actually_fail():
    bad = ast.parse("logger.warning(f'minted {session.session_id}')")
    (call,) = [n for n in ast.walk(bad) if isinstance(n, ast.Call)]
    assert _mentions_a_session_id(call.args[0])


def test_the_audit_writer_turns_a_session_id_into_a_reference_and_the_system_session_id_reaches_no_audit_row(
    dao, conn, org_a
):
    system = dao._create_system_session(org_a)
    cleaned = scrub_audit_details({"session_id": str(system.session_id), "x": 1})
    assert str(system.session_id) not in str(cleaned)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM audit_log WHERE details::text LIKE %s OR resource_id = %s",
            (f"%{system.session_id}%", str(system.session_id)),
        )
        assert cur.fetchone()[0] == 0
    conn.commit()


# ── AUTH-11 ──


def test_the_clinical_app_has_no_application_middleware_and_the_proxy_headers_are_documented():
    from clinical.app import app

    assert list(app.user_middleware) == [], "AUTH-11: the security headers are set at the reverse proxy, not here"
    text = (ROOT / "docs" / "DEPLOYMENT_SECURITY_HEADERS.md").read_text(encoding="utf-8")
    for header in (
        "Cache-Control",
        "no-store",
        "X-Content-Type-Options",
        "nosniff",
        "Strict-Transport-Security",
        "DENY",
    ):
        assert header in text, header
    assert "CLINICAL_TRUSTED_PROXIES" in text


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
