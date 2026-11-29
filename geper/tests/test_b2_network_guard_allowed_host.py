"""
geper/tests/test_b2_network_guard_allowed_host.py
─────────────────────────────────────────────────
B2 (CI readiness). Found by running the geper job with the REAL service host name: the job runs in a container and reaches PostgreSQL as
`postgres`, while the TST-07 network guard (GEPER_BLOCK_NETWORK=1) refused every non-loopback lookup, so every database-backed test errored
(762 errors). An earlier local reproduction pointed the DSN at 127.0.0.1 and could not see it. The guard now accepts ONE explicitly named host
(GEPER_NETWORK_ALLOWED_HOSTS=postgres in the workflow) and nothing else. These rows pin that the exemption is exact, that it is set only where it is needed,
and that every other lookup and connection is still refused.
"""

from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest
import yaml

import _test_hygiene as hygiene

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = REPO / ".github" / "workflows" / "pytest.yml"
SERVICE_ADDRESS = "10.9.8.7"


@pytest.fixture
def guard(monkeypatch):
    """The guard installed over STUBS of the real socket calls (nothing touches a network), with `postgres` allowed."""
    calls = []
    monkeypatch.setenv(hygiene.ALLOWED_HOSTS_ENV, "postgres")
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (SERVICE_ADDRESS, 5432))])
    monkeypatch.setattr(socket, "gethostbyname", lambda host, *a, **k: SERVICE_ADDRESS)
    monkeypatch.setattr(socket.socket, "connect", lambda self, address, *a, **k: calls.append(("connect", address)))
    monkeypatch.setattr(socket, "create_connection", lambda address, *a, **k: calls.append(("create_connection", address)))
    attempts: list = []
    undo = hygiene.install_network_guard(attempts)
    yield attempts, calls
    undo()


def test_the_named_service_host_may_be_looked_up_and_its_address_connected_to(guard):
    attempts, calls = guard
    assert socket.getaddrinfo("postgres", 5432)[0][4][0] == SERVICE_ADDRESS
    socket.create_connection((SERVICE_ADDRESS, 5432))
    sock = socket.socket(socket.AF_INET)
    sock.connect((SERVICE_ADDRESS, 5432))
    sock.close()
    assert attempts == []
    assert [c[0] for c in calls] == ["create_connection", "connect"]


def test_every_other_name_and_address_is_still_refused(guard):
    attempts, calls = guard
    for host in ("postgres2", "evil.example", "rest.ensembl.org", "10.9.8.8", "raw.githubusercontent.com"):
        with pytest.raises(hygiene.NetworkBlocked):
            socket.getaddrinfo(host, 443)
    with pytest.raises(hygiene.NetworkBlocked):
        socket.create_connection(("10.9.8.8", 5432))
    sock = socket.socket(socket.AF_INET)
    with pytest.raises(hygiene.NetworkBlocked):
        sock.connect(("203.0.113.5", 80))
    sock.close()
    assert len(attempts) == 7 and calls == []


def test_the_address_is_allowed_only_after_the_name_resolved(monkeypatch):
    """No lookup of the allowed name, no exemption for its address."""
    monkeypatch.setenv(hygiene.ALLOWED_HOSTS_ENV, "postgres")
    monkeypatch.setattr(socket.socket, "connect", lambda self, address, *a, **k: None)
    attempts: list = []
    undo = hygiene.install_network_guard(attempts)
    try:
        sock = socket.socket(socket.AF_INET)
        with pytest.raises(hygiene.NetworkBlocked):
            sock.connect((SERVICE_ADDRESS, 5432))
        sock.close()
    finally:
        undo()


@pytest.mark.parametrize("value", ["*", "10.0.0.0/8", "pg*", "*.example.com", "", "  ,  "])
def test_wildcards_networks_and_blanks_allow_nothing(value):
    assert hygiene.allowed_hosts({hygiene.ALLOWED_HOSTS_ENV: value}) == frozenset()


def test_names_are_exact_trimmed_and_case_insensitive():
    assert hygiene.allowed_hosts({hygiene.ALLOWED_HOSTS_ENV: " Postgres , db-1 "}) == frozenset({"postgres", "db-1"})


def test_the_workflow_names_exactly_the_service_in_the_geper_job_and_nowhere_else():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = workflow["jobs"]["geper-tests"]
    assert job["env"][hygiene.ALLOWED_HOSTS_ENV] == "postgres"
    assert job["env"]["GEPER_BLOCK_NETWORK"] == "1"
    # the DSN host is the service name the exemption names (a different host would be refused again)
    assert re.search(r"@postgres:5432/", job["env"]["CLINICAL_TEST_DSN"])
    for name, other in workflow["jobs"].items():
        if name != "geper-tests":
            assert hygiene.ALLOWED_HOSTS_ENV not in (other.get("env") or {}), name
