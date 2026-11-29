"""
clinical/tests/test_ops_n12_role_password_verifier.py
─────────────────────────────────────────────────────
OPS-N12: role passwords were sent to PostgreSQL as cleartext literals (`ALTER ROLE r WITH LOGIN PASSWORD 'the-password'`). PostgreSQL has
no bind parameter for a role password, so the statement TEXT carried it, and a server that logs statements (`log_statement` = ddl /
all, `log_min_error_statement` after a failed statement, an extension that records query text) wrote it to its log.

`bootstrap.ensure_roles` now sends a client-side SCRAM-SHA-256 verifier (libpq's PQencryptPasswordConn), so the statement, and so any
log, holds a salted hash and never the password. What this does NOT remove: a verifier permits an offline guess (it is what the server
stores in pg_authid anyway). Real server-log evidence is recorded in the closure report, not in this file (it needs a cluster started
with log_statement=ddl).

Needs the disposable database (CLINICAL_TEST_DSN); this file creates and drops the clinical roles, so it is run alone, like the other
bootstrap tests.
"""

from __future__ import annotations

import os

import pytest

from clinical.tests.test_bootstrap_empty_database import _drop_role_if_exists, empty_database  # noqa: F401  (fixture)

DSN = os.getenv("CLINICAL_TEST_DSN")
PASSWORDS = {
    "clinical_app": "n12-app-password-cleartext",
    "clinical_retention": "n12-retention-password-cleartext",
    "clinical_web": "n12-web-password-cleartext",
    "clinical_worker": "n12-worker-password-cleartext",
    "clinical_auth": "n12-auth-password-cleartext",
}


def _bound():
    return {r: PASSWORDS[r] for r in ("clinical_web", "clinical_worker", "clinical_auth")}


@pytest.fixture()
def statements(monkeypatch):
    """Every statement psycopg sends, as text, with the connection's own quoting applied."""
    import psycopg

    seen = []
    original = psycopg.Cursor.execute

    def recording(self, query, params=None, **kwargs):
        text = query.as_string(self.connection) if hasattr(query, "as_string") else str(query)
        seen.append(text)
        return original(self, query, params, **kwargs)

    monkeypatch.setattr(psycopg.Cursor, "execute", recording)
    return seen


def _ensure(connection):
    from clinical.bootstrap import ensure_roles

    return ensure_roles(
        connection,
        app_password=PASSWORDS["clinical_app"],
        retention_password=PASSWORDS["clinical_retention"],
        bound_passwords=_bound(),
    )


def test_no_statement_sent_to_the_server_contains_a_cleartext_password(empty_database, statements):  # noqa: F811
    outcome = _ensure(empty_database)
    # the two legacy roles are dropped by the fixture, the three bound roles survive it (the schema creates them NOLOGIN)
    assert len(outcome) == 5 and outcome["clinical_app"] == outcome["clinical_retention"] == "created"
    role_statements = [s for s in statements if "ROLE" in s and "PASSWORD" in s]
    assert len(role_statements) == 5, role_statements
    for statement in role_statements:
        assert "SCRAM-SHA-256$" in statement, statement[:60]
        for password in PASSWORDS.values():
            assert password not in statement
    # the same on the UPDATE path (a second run), which is what every `docker compose up` takes
    statements.clear()
    assert set(_ensure(empty_database).values()) == {"updated"}
    role_statements = [s for s in statements if "ALTER ROLE" in s]
    assert len(role_statements) == 5
    for statement in role_statements:
        assert "SCRAM-SHA-256$" in statement and not any(p in statement for p in PASSWORDS.values())


def test_the_stored_password_is_a_scram_verifier_and_login_with_the_original_password_works(empty_database):  # noqa: F811
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    _ensure(empty_database)
    empty_database.commit()
    with empty_database.cursor() as cur:
        cur.execute("SELECT rolname, rolpassword, rolcanlogin FROM pg_authid WHERE rolname = ANY(%s)", (list(PASSWORDS),))
        rows = {name: (stored, can_login) for name, stored, can_login in cur.fetchall()}
        cur.execute("SELECT DISTINCT auth_method FROM pg_hba_file_rules WHERE type LIKE 'host%%'")
        methods = {m for (m,) in cur.fetchall()}
    assert set(rows) == set(PASSWORDS)
    for role, (stored, can_login) in rows.items():
        assert stored.startswith("SCRAM-SHA-256$4096:") and can_login, role
        assert PASSWORDS[role] not in stored
    for role, password in PASSWORDS.items():
        params = conninfo_to_dict(DSN)
        params["user"], params["password"] = role, password
        with psycopg.connect(make_conninfo(**params), connect_timeout=10) as login:
            assert login.execute("SELECT current_user").fetchone()[0] == role
    if methods <= {"trust"}:
        pytest.skip("the scratch cluster's pg_hba uses `trust`: a wrong password cannot be shown to fail here")
    params = conninfo_to_dict(DSN)
    params["user"], params["password"] = "clinical_web", "not-the-password"
    with pytest.raises(psycopg.OperationalError):
        psycopg.connect(make_conninfo(**params), connect_timeout=10)


def test_each_run_stores_a_fresh_salt_but_the_same_password_still_logs_in(empty_database):  # noqa: F811
    _ensure(empty_database)
    with empty_database.cursor() as cur:
        cur.execute("SELECT rolpassword FROM pg_authid WHERE rolname = 'clinical_web'")
        first = cur.fetchone()[0]
    _ensure(empty_database)
    with empty_database.cursor() as cur:
        cur.execute("SELECT rolpassword FROM pg_authid WHERE rolname = 'clinical_web'")
        second = cur.fetchone()[0]
    assert first != second and first.startswith("SCRAM-SHA-256$") and second.startswith("SCRAM-SHA-256$")


class _FakePgConn:
    def __init__(self, result=None, error=None):
        self._result, self._error = result, error

    def encrypt_password(self, password, user, algorithm):
        if self._error:
            raise self._error
        return self._result


class _FakeConnection:
    def __init__(self, pgconn):
        self.pgconn = pgconn


def test_it_refuses_rather_than_falling_back_to_the_cleartext_literal():
    from clinical.bootstrap import _password_verifier

    secret = "n12-never-in-a-message"
    for conn in (
        _FakeConnection(_FakePgConn(error=RuntimeError(f"boom {secret}"))),
        _FakeConnection(_FakePgConn(result=b"md5deadbeef")),
        object(),
    ):
        with pytest.raises(RuntimeError) as excinfo:
            _password_verifier(conn, "clinical_web", secret)
        assert secret not in str(excinfo.value) and secret not in repr(excinfo.value.__cause__)


def test_the_cleartext_detector_would_catch_the_old_behaviour(empty_database, statements, monkeypatch):  # noqa: F811
    """NEGATIVE CONTROL for the first test: with the verifier step replaced by the identity (the pre-fix behaviour: the password
    itself is the literal), the very same detector finds every password in the statement text."""
    import clinical.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "_password_verifier", lambda connection, role, password: password)
    bootstrap.ensure_roles(empty_database, app_password=PASSWORDS["clinical_app"], retention_password=PASSWORDS["clinical_retention"])
    leaked = [p for p in (PASSWORDS["clinical_app"], PASSWORDS["clinical_retention"]) if any(p in s for s in statements)]
    assert len(leaked) == 2
