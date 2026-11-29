"""
AUTH-08 (founder decision): disabling an account, revoking a patient credential or disabling an organisation TERMINATES the
sessions it covers, transactionally, in the state-changing operation itself. Session VALIDATION is untouched (w133 ruling: it
reads only the sessions tables), so the guarantee lives in the writers, and a structural test makes it impossible to add a
disable/revoke writer that forgets the termination.
"""

import ast
import datetime
import pathlib
import re

import pytest

from clinical.data_access import AuthorizationError, SessionExpired
from clinical.tests.test_phase_5d_orchestration import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    session_admin,
)

CLINICAL = pathlib.Path(__file__).resolve().parents[1]

# which sessions table(s) must be terminated by a writer that sets `disabled` on a given principal table
REQUIRED_TERMINATION = {
    "users": ("sessions",),
    "patient_logins": ("patient_sessions",),
    "patients": ("patient_sessions",),
    "organisations": ("sessions", "patient_sessions"),
}
_DISABLE = re.compile(r"UPDATE\s+(users|patient_logins|patients|organisations)\s+SET\s+disabled\b", re.I)


def disable_writers_missing_termination(source: str):
    """Every function that writes `disabled` on a principal table, and the sessions tables it does NOT also terminate."""
    problems, seen = [], []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        texts = [c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        joined = " ".join(texts)
        for table in {m.group(1).lower() for m in _DISABLE.finditer(joined)}:
            seen.append((node.name, table))
            for sessions in REQUIRED_TERMINATION[table]:
                if not re.search(rf"UPDATE\s+{sessions}\s+SET\s+terminated_at\b", joined, re.I):
                    problems.append((node.name, table, sessions))
    return seen, problems


def test_every_writer_of_a_disabled_flag_terminates_the_sessions_it_covers():
    seen, problems = [], []
    for path in sorted(CLINICAL.glob("*.py")) + sorted((CLINICAL / "genome_analysis").glob("*.py")):
        s, p = disable_writers_missing_termination(path.read_text(encoding="utf-8"))
        seen += [(path.name, *x) for x in s]
        problems += [(path.name, *x) for x in p]
    assert not problems, f"disable/revoke writers that do not terminate sessions in the same body: {problems}"
    # not vacuous: the three real writers were found
    assert {(n, t) for _, n, t in seen} >= {
        ("set_user_disabled", "users"),
        ("set_patient_login_disabled", "patient_logins"),
        ("disable_organisation", "organisations"),
    }, seen


def test_the_structural_scan_can_actually_fail():
    bad = (
        "def revoke(self):\n"
        "    self._execute('UPDATE patient_logins SET disabled = true WHERE x = 1')\n"
        "def half(self):\n"
        "    self._execute('UPDATE organisations SET disabled = true')\n"
        "    self._execute('UPDATE sessions SET terminated_at = now()')\n"
        "def good(self):\n"
        "    self._execute('UPDATE users SET disabled = %s')\n"
        "    self._execute('UPDATE sessions SET terminated_at = %s')\n"
    )
    _, problems = disable_writers_missing_termination(bad)
    assert sorted(problems) == [
        ("half", "organisations", "patient_sessions"),
        ("revoke", "patient_logins", "patient_sessions"),
    ]


def _sql(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() if cur.description else None
    conn.commit()
    return rows


def test_disabling_an_organisation_ends_every_staff_and_patient_session_of_it_and_only_of_it(
    dao, conn, session_admin, org_a
):
    other_org = dao.create_organisation("Org B")
    other_user = dao.create_user(other_org, "admin@org-b.test", "password")
    _sql(
        conn,
        "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Administrator', %s, now())",
        (other_user, other_org, other_user),
    )
    other_session = dao.login("admin@org-b.test", other_org, "password")

    colleague = dao.create_user(org_a, "colleague@org-a.test", "password")
    colleague_session = dao.login("colleague@org-a.test", org_a, "password")
    patient_id = dao.create_patient(session_admin, "Portal Patient", datetime.date(1990, 1, 1), "F")
    dao.enrol_patient_login(session_admin, patient_id, "portal@example.test", "a-long-enough-password-1")
    patient_session = dao.patient_login("portal@example.test", org_a, "a-long-enough-password-1")
    assert dao.session_valid(colleague_session.session_id) and dao.patient_session_valid(patient_session.session_id)

    assert dao.disable_organisation(session_admin) == org_a

    for gone in (session_admin.session_id, colleague_session.session_id):
        with pytest.raises(SessionExpired):
            dao.session_valid(gone)
    with pytest.raises(SessionExpired):
        dao.patient_session_valid(patient_session.session_id)
    assert dao.session_valid(other_session.session_id), "another organisation's sessions are untouched"
    assert _sql(conn, "SELECT disabled FROM organisations WHERE org_id = %s", (org_a,)) == [(True,)]
    assert _sql(conn, "SELECT count(*) FROM sessions WHERE org_id = %s AND terminated_at IS NULL", (org_a,)) == [(0,)]
    assert _sql(
        conn, "SELECT count(*) FROM patient_sessions WHERE org_id = %s AND terminated_at IS NULL", (org_a,)
    ) == [(0,)]
    rows = _sql(conn, "SELECT outcome, resource_id FROM audit_log WHERE action = 'organisation_disabled'")
    assert rows == [("success", str(org_a))]
    assert colleague  # created
    with pytest.raises(Exception):  # a disabled organisation cannot be logged into
        dao.login("colleague@org-a.test", org_a, "password")


def test_only_an_administrator_may_disable_an_organisation_and_a_refusal_changes_nothing(
    dao, conn, session_admin, org_a
):
    dao.create_user(org_a, "nobody@org-a.test", "password")
    nobody = dao.login("nobody@org-a.test", org_a, "password")
    with pytest.raises(AuthorizationError):
        dao.disable_organisation(nobody)
    assert _sql(conn, "SELECT disabled FROM organisations WHERE org_id = %s", (org_a,)) == [(False,)]
    assert dao.session_valid(session_admin.session_id) and dao.session_valid(nobody.session_id)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
