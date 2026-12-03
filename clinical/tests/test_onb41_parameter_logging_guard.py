"""
ONB-41: the platform service must not send a credential into a statement the database would log (clinical/parameter_logging_guard.py).
Unit tests use a fake connection that answers `current_setting`; the DB tests apply the REAL settings to a scratch session and read them back.
Measured exposure on PostgreSQL 15/16/17: docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md.
"""
from __future__ import annotations

import os

import pytest

from clinical import parameter_logging_guard as guard


class _Conn:
    def __init__(self, settings):
        self.settings = settings

    def execute(self, sql, params=None):
        name = params[0]
        value = self.settings.get(name)
        return type("R", (), {"fetchone": lambda _self: (value,)})()


SAFE = {"log_statement": "none", "log_min_duration_statement": "-1", "log_parameter_max_length": "-1", "log_parameter_max_length_on_error": "0"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    guard._cache.clear()
    monkeypatch.delenv("CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING", raising=False)
    yield
    guard._cache.clear()


@pytest.mark.parametrize(
    "override, expected",
    [
        ({}, []),
        ({"log_statement": "all"}, ["log_statement"]),
        ({"log_statement": "mod"}, []),
        ({"log_statement": "ddl"}, []),
        ({"log_min_duration_statement": "0"}, ["log_min_duration_statement"]),
        ({"log_min_duration_statement": "250ms"}, ["log_min_duration_statement"]),
        ({"log_parameter_max_length_on_error": "-1"}, ["log_parameter_max_length_on_error"]),
        ({"log_parameter_max_length_on_error": "64"}, ["log_parameter_max_length_on_error"]),
        # the pin a DBA applies: no parameter is ever written, whatever else is logged
        ({"log_statement": "all", "log_min_duration_statement": "0", "log_parameter_max_length": "0"}, []),
        ({"log_statement": "all", "log_parameter_max_length": "0", "log_parameter_max_length_on_error": "-1"}, ["log_parameter_max_length_on_error"]),
        ({"auto_explain.log_min_duration": "0", "auto_explain.log_parameter_max_length": "-1"}, ["auto_explain.log_parameter_max_length"]),
        ({"auto_explain.log_min_duration": "0", "auto_explain.log_parameter_max_length": "0"}, []),
        ({"auto_explain.log_min_duration": "0"}, []),                     # PostgreSQL 15: the setting does not exist, parameters are never logged
        ({"auto_explain.log_min_duration": "-1", "auto_explain.log_parameter_max_length": "-1"}, []),
    ],
)
def test_exposure_matrix(override, expected):
    assert guard.exposures(_Conn({**SAFE, **override})) == expected


def test_a_server_without_log_parameter_max_length_is_treated_as_unbounded():
    settings = {k: v for k, v in SAFE.items() if k != "log_parameter_max_length"}
    settings["log_statement"] = "all"
    assert guard.exposures(_Conn(settings)) == ["log_statement"]


def test_the_operator_opt_out_is_explicit(monkeypatch):
    exposed = _Conn({**SAFE, "log_statement": "all"})
    assert guard.require_safe(exposed) == ["log_statement"]
    guard._cache.clear()
    monkeypatch.setenv("CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING", "1")
    assert guard.require_safe(exposed) is None
    monkeypatch.setenv("CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING", "yes")   # anything but "1" is not an opt-out
    guard._cache.clear()
    assert guard.require_safe(exposed) == ["log_statement"]


def test_the_verdict_is_cached_briefly_then_rechecked():
    conn = _Conn({**SAFE})
    assert guard.require_safe(conn, now=1000.0) is None
    conn.settings["log_statement"] = "all"
    assert guard.require_safe(conn, now=1100.0) is None          # within the TTL
    assert guard.require_safe(conn, now=1000.0 + guard._TTL_SECONDS + 1) == ["log_statement"]


# ── against a real server ───────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def conn():
    dsn = os.environ.get("CLINICAL_TEST_DSN")
    if not dsn:
        pytest.skip("CLINICAL_TEST_DSN not set")
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as c:
        yield c


def test_real_server_defaults_are_safe_and_the_dangerous_settings_are_detected(conn):
    assert guard.exposures(conn) == []
    conn.execute("SET log_statement = 'all'")
    assert guard.exposures(conn) == ["log_statement"]
    conn.execute("SET log_parameter_max_length = 0")
    assert guard.exposures(conn) == []                              # the DBA pin
    conn.execute("SET log_parameter_max_length_on_error = -1")
    assert guard.exposures(conn) == ["log_parameter_max_length_on_error"]
    conn.execute("RESET ALL")
    conn.execute("SET log_min_duration_statement = 0")
    assert guard.exposures(conn) == ["log_min_duration_statement"]


def test_platform_access_refuses_to_send_a_password_when_parameters_would_be_logged(conn, monkeypatch):
    from clinical.platform_access import PlatformAccess, PlatformUnavailableError

    conn.execute("SET log_statement = 'all'")
    access = PlatformAccess.__new__(PlatformAccess)
    access._conn = conn
    for call in (
        lambda: access.login("a@b.test", "secret-pw", None),
        lambda: access.activation_begin("a@b.test", "code", "pw-long-enough-12345"),
        lambda: access.activation_complete("a@b.test", "code", "pw-long-enough-12345", "ticket", "000000"),
    ):
        with pytest.raises(PlatformUnavailableError):
            call()
    conn.execute("RESET ALL")
