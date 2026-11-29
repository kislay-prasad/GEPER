"""
Shared support for the hospital-onboarding HTTP tests `test_onb_http_*.py` (work package WP4; migration 0024; design docs/review/ONBOARDING_DESIGN.md
sections 2c, 2d, 2g and 9). NOT a test module.

THE REAL APP, THE REAL DATABASE. Every request goes through `clinical.app.app` (a `TestClient` over the real ASGI application), which opens its own
connections exactly as in production: in the default run as the explicit legacy mode over the scratch owner DSN, under `CLINICAL_TEST_BOUND_ROLES=1`
(and `_MFA=1`) as the production default, `clinical_web` for requests and `clinical_auth` for credential checks (the conftest installs the environment).
The scratch database, the organisations, the accounts, the factors and the operator-created initial invitations are built by the WP3 support module
(`onb_dao_support`) and its operator plane, i.e. through the data layer and the real `platform_*` SQL functions: nothing in the platform app is imported.
Every SESSION an assertion relies on is obtained the way a person gets one (`POST /auth/login`, or `POST /auth/activate/complete`).
"""

# ruff: noqa: F811  (fixtures are re-exported by name and the helpers take a parameter called `env`, the repo idiom)
from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any, Optional

import pyotp
import pytest

from clinical.tests.onb_dao_support import (  # noqa: F401  (fixtures and helpers re-exported to the test modules)
    GOOD_PASSWORD,
    KEY,
    OTHER_PASSWORD,
    Env,
    Hospital,
    Operator,
    env,
    operator,
)

COOKIE = "clinical_session"
IP = "203.0.113.77"
GENERIC_401 = (401, b'{"detail":"Authentication failed."}')
INVALID_TOKEN = (400, b'{"detail":"invalid_or_expired_invitation"}')
DSN = os.environ.get("CLINICAL_TEST_DSN", "")


def pair(response) -> tuple[int, bytes]:
    """(status, raw body): both channels of a refusal as ONE value, so a set of refusals can be asserted to have size one."""
    return (response.status_code, response.content)


@pytest.fixture()
def app_env(monkeypatch):
    """The environment the app reads per request: the legacy owner DSN (ignored in the bound modes, whose DSNs the conftest sets) and the TOTP key."""
    monkeypatch.setenv("CLINICAL_DSN", DSN)
    monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", KEY)
    monkeypatch.delenv("CLINICAL_TRUSTED_PROXIES", raising=False)
    yield


@pytest.fixture()
def make_client(app_env):
    """A factory of independent HTTP clients (one cookie jar each) over the REAL application."""
    from fastapi.testclient import TestClient

    from clinical.app import app
    from clinical.auth_endpoints import _ACTIVATION_THROTTLE, _LOGIN_THROTTLE

    _LOGIN_THROTTLE.reset()
    _ACTIVATION_THROTTLE.reset()
    made = []

    def build(ip: str = IP) -> Any:
        client = TestClient(
            app,
            base_url="https://testserver",
            client=(ip, 45678),
            headers={"User-Agent": "onb-http-tests"},
            raise_server_exceptions=False,
        )
        made.append(client)
        return client

    yield build
    _LOGIN_THROTTLE.reset()
    _ACTIVATION_THROTTLE.reset()
    for client in made:
        client.close()


def now_code(env: Env, secret: str, step_offset: int = 0) -> str:
    return env.code(secret, step_offset)


def login(
    env: Env,
    client,
    email: str,
    secret: Optional[str],
    org: Optional[uuid.UUID] = None,
    password: str = GOOD_PASSWORD,
    *,
    clear_guard: bool = True,
    code: Optional[str] = None,
):
    """`POST /auth/login`. The replay guard of the account is cleared first (the suite logs one account in many times inside one 30-second step);
    that SETUP statement is the only liberty taken. `org=None` is the organisation-less login."""
    if clear_guard:
        env.execute("UPDATE users SET totp_last_used_step = NULL WHERE lower(email) = lower(%s)", (email,))
    body: dict[str, Any] = {"email": email, "password": password}
    if org is not None:
        body["org_id"] = str(org)
    if code is not None:
        body["totp_code"] = code
    elif secret:
        body["totp_code"] = env.code(secret)
    return client.post("/auth/login", json=body)


def logged_in(
    env: Env,
    make_client,
    email: str,
    secret: Optional[str],
    org: Optional[uuid.UUID] = None,
    ip: str = IP,
    password: str = GOOD_PASSWORD,
):
    """A client that holds a session obtained through the real login (asserted)."""
    client = make_client(ip)
    response = login(env, client, email, secret, org, password)
    assert response.status_code == 204, response.text
    assert client.cookies.get(COOKIE), "no session cookie after a 204 login"
    return client


def step_up(env: Env, user_id: uuid.UUID, secret: str) -> str:
    """A FRESH authenticator code of the account (the replay guard is cleared by a setup statement: the suite uses one account many times per step)."""
    env.clear_replay_guard(user_id)
    return env.code(secret)


def activate(
    env: Env, client, token: str, password: str = GOOD_PASSWORD, full_name: Optional[str] = "Activated Person"
):
    """The person's three calls. Returns (complete-response, authenticator secret, begin-response)."""
    begin = client.post("/auth/activate/begin", json={"token": token, "password": password, "full_name": full_name})
    assert begin.status_code == 200, begin.text
    data = begin.json()
    complete = client.post(
        "/auth/activate/complete",
        json={
            "token": token,
            "password": password,
            "full_name": full_name,
            "ticket": data["ticket"],
            "totp_code": pyotp.TOTP(data["secret"]).at(env.dao._clock.now()),
        },
    )
    return complete, data["secret"], begin


class LogCapture:
    """Everything the process logs during a flow, at DEBUG, from every logger (to prove no secret is ever written to a log line)."""

    def __init__(self, caplog) -> None:
        self.caplog = caplog
        caplog.set_level(logging.DEBUG)

    @property
    def text(self) -> str:
        return "\n".join(r.getMessage() + " " + str(getattr(r, "args", "")) for r in self.caplog.records)


def token_shapes(text: str) -> list[str]:
    """Every 43-character URL-safe run in `text` (the shape of an invitation token or a session token)."""
    return re.findall(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])", text)
