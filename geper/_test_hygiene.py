"""
Opt-in test-hygiene hooks for the geper suite (TST-07 network hermeticity, TST-12 silent skips). Both are OFF unless an
environment variable asks for them, so a developer's run and the CI run are unchanged until someone decides to switch them on.

  GEPER_BLOCK_NETWORK=1   every test refuses non-loopback socket connections and name lookups; an attempt is recorded and the
                          test FAILS at teardown even if the code under test swallowed the error (most providers catch
                          broad exceptions and degrade, which would otherwise hide an un-mocked network call). Tests marked
                          `live_network` or `real_pip` are exempt (they exist to touch the network).
  GEPER_REQUIRE_DEPS=1    a SKIPPED test fails unless its skip reason matches an allow-list pattern (genuinely optional
                          integrations). `GEPER_ALLOWED_SKIP_PATTERNS` adds comma-separated substrings. Skips for a missing
                          REQUIRED package are exactly what this exists to make loud.

Imported into `geper/conftest.py`, which exposes the fixtures and hooks to pytest. Pure helpers are unit-tested.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from typing import Iterable, Optional

import pytest

BLOCK_NETWORK_ENV = "GEPER_BLOCK_NETWORK"
# B2 (CI readiness): the geper CI job runs inside a container and reaches its PostgreSQL SERVICE by its service NAME (`postgres`), not
# by a loopback address. With the guard on, psycopg's lookup of that name was refused and every database-backed test errored (762 of
# them in a reproduction that used the real service name; an earlier reproduction used 127.0.0.1 and could not see it). The
# workflow names that ONE host here; nothing else is allowed, the lookup is still recorded as a non-attempt only for that exact name,
# and the addresses it resolves to are allowed for connections (so a Python-level connection to the service works too).
ALLOWED_HOSTS_ENV = "GEPER_NETWORK_ALLOWED_HOSTS"
REQUIRE_DEPS_ENV = "GEPER_REQUIRE_DEPS"
ALLOWED_SKIP_ENV = "GEPER_ALLOWED_SKIP_PATTERNS"
EXEMPT_MARKERS = ("live_network", "real_pip", "real_model")

# Skips that are legitimate: an OPTIONAL, config-gated integration or a model checkpoint that is deliberately not
# downloaded by a unit test. A missing REQUIRED package is not on this list.
DEFAULT_ALLOWED_SKIP_PATTERNS = (
    "optional, config-gated",
    "checkpoint not present",
    "live_network",
    "real_pip",
)


class NetworkBlocked(ConnectionError):
    """Raised for a non-loopback connection or lookup while GEPER_BLOCK_NETWORK=1."""


def is_loopback_host(host) -> bool:
    """True for the empty host, `localhost`, a loopback IP literal or a loopback address tuple element."""
    if host in (None, "", "localhost", "ip6-localhost"):
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    try:
        return ipaddress.ip_address(str(host).split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def allowed_hosts(environ=None) -> frozenset:
    """Exact host NAMES the guard lets through (comma-separated in GEPER_NETWORK_ALLOWED_HOSTS; case-insensitive; no wildcard, no CIDR)."""
    environ = os.environ if environ is None else environ
    return frozenset(
        h.strip().lower() for h in environ.get(ALLOWED_HOSTS_ENV, "").split(",") if h.strip() and "*" not in h and "/" not in h
    )


def skip_is_allowed(reason: str, extra: Optional[Iterable[str]] = None) -> bool:
    patterns = list(DEFAULT_ALLOWED_SKIP_PATTERNS) + [p for p in (extra or ()) if p]
    return any(p.lower() in (reason or "").lower() for p in patterns)


def extra_skip_patterns(environ=None) -> list:
    environ = os.environ if environ is None else environ
    return [p.strip() for p in environ.get(ALLOWED_SKIP_ENV, "").split(",") if p.strip()]


def _enabled(name: str, environ=None) -> bool:
    environ = os.environ if environ is None else environ
    return environ.get(name) == "1"


# ───────────────────────────── network guard (TST-07) ──────────────────────────────────────────────────────────────────
_ATTEMPTS: list = []


def install_network_guard(attempts: list):
    """Patch the socket module so a non-loopback connect or lookup is recorded in `attempts` and refused. Returns the undo."""
    original = {
        "connect": socket.socket.connect,
        "connect_ex": socket.socket.connect_ex,
        "create_connection": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo,
        "gethostbyname": socket.gethostbyname,
    }

    named = allowed_hosts()
    resolved: set = set()  # addresses the allowed names resolved to (filled by the lookups below)

    def permitted(host) -> bool:
        if is_loopback_host(host):
            return True
        text = host.decode("ascii", "ignore") if isinstance(host, bytes) else str(host)
        return text.lower() in named or text.split("%", 1)[0] in resolved

    def refuse(what):
        attempts.append(what)
        raise NetworkBlocked(f"network access outside loopback blocked by GEPER_BLOCK_NETWORK: {what}")

    def connect(sock, address, *a, **k):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not permitted(address[0] if address else ""):
            refuse(f"connect {address!r}")
        return original["connect"](sock, address, *a, **k)

    def connect_ex(sock, address, *a, **k):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not permitted(address[0] if address else ""):
            refuse(f"connect_ex {address!r}")
        return original["connect_ex"](sock, address, *a, **k)

    def create_connection(address, *a, **k):
        if not permitted(address[0]):
            refuse(f"create_connection {address!r}")
        return original["create_connection"](address, *a, **k)

    def getaddrinfo(host, *a, **k):
        if not permitted(host):
            refuse(f"getaddrinfo {host!r}")
        result = original["getaddrinfo"](host, *a, **k)
        if not is_loopback_host(host):
            resolved.update(str(entry[4][0]) for entry in result)
        return result

    def gethostbyname(host, *a, **k):
        if not permitted(host):
            refuse(f"gethostbyname {host!r}")
        address = original["gethostbyname"](host, *a, **k)
        if not is_loopback_host(host):
            resolved.add(address)
        return address

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.create_connection, socket.getaddrinfo, socket.gethostbyname = create_connection, getaddrinfo, gethostbyname

    def undo():
        socket.socket.connect, socket.socket.connect_ex = original["connect"], original["connect_ex"]
        socket.create_connection = original["create_connection"]
        socket.getaddrinfo, socket.gethostbyname = original["getaddrinfo"], original["gethostbyname"]

    return undo


@pytest.fixture(autouse=True)
def _geper_block_network(request):
    """Autouse; does nothing unless GEPER_BLOCK_NETWORK=1 and the test is not marked live_network / real_pip."""
    if not _enabled(BLOCK_NETWORK_ENV) or any(request.node.get_closest_marker(m) for m in EXEMPT_MARKERS):
        yield
        return
    attempts: list = []
    undo = install_network_guard(attempts)
    try:
        yield
    finally:
        undo()
    if attempts:
        pytest.fail(
            f"{len(attempts)} non-loopback network attempt(s) during this test (blocked): {attempts[:3]}. Mock the client, "
            "or mark the test `live_network` if it is meant to touch the network (TST-07).",
            pytrace=False,
        )


# ───────────────────────────── skip guard (TST-12) ─────────────────────────────────────────────────────────────────────
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not _enabled(REQUIRE_DEPS_ENV) or not report.skipped or hasattr(report, "wasxfail"):
        return
    longrepr = report.longrepr
    reason = longrepr[2] if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr)
    if skip_is_allowed(reason, extra_skip_patterns()):
        return
    report.outcome = "failed"
    report.longrepr = (
        f"{REQUIRE_DEPS_ENV}=1: this test was SKIPPED for a reason that is not on the allow-list: {reason!r}. A skip for a "
        "missing required package hides a real import defect (TST-12); install it, or, if the dependency is genuinely "
        f"optional, add a pattern to {ALLOWED_SKIP_ENV}."
    )
