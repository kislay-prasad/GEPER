"""
DATA-11 independent-verification (V1): THE APPLICATION'S OWN SQL IS RUNNABLE BY THE ROLES IT RUNS AS.

FINDING FIXED HERE. `SELECT ... FOR UPDATE / FOR SHARE` needs the UPDATE privilege on the locked table. `report_retractions` and
`retraction_notifications` are append-only for the request role (no UPDATE), yet the retraction review routes (RPT-04) and the notification
event route (RPT-11) locked those rows with FOR UPDATE: every such request answered 500 (`permission denied for table ...`) under the bound
roles. The ~4,000 pre-cutover tests run as the database owner, which holds every privilege, so nothing had exercised this. The two sites now
take a transaction advisory lock keyed on the row (no table privilege) before reading it.

  * a STATIC census: every locking clause in the clinical code names tables on which `clinical_web` AND `clinical_worker` hold UPDATE
    (so a future FOR UPDATE on an append-only table fails here, before deployment);
  * a DYNAMIC proof as `clinical_web`: the old statement is refused, the new locking path works, serialises two concurrent callers, and the
    two routes answer correctly on real rows.

Scratch PostgreSQL only.
"""

import pathlib
import re
import threading
import time
import uuid

import pytest

from clinical.data_access import BcryptHasher, DataAccess, NotFoundError
from clinical.session_tokens import encode_token
from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    WEB,
    WORKER,
    bind_statement,
    insert_session,
    login_as,
    new_user,
    outcome,
    psycopg,
    world,
)

# ruff: noqa: F811

ROOT = pathlib.Path(__file__).resolve().parents[2]
LOCK = re.compile(r"FOR\s+(?:NO\s+KEY\s+)?(?:UPDATE|SHARE)|FOR\s+KEY\s+SHARE", re.IGNORECASE)
RELATION = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)


def locking_statements():
    """(file, line, [tables]) for each SQL string in clinical/*.py that carries a locking clause: the tables are the relations named by
    FROM / JOIN in the same statement (the adjacent string literals up to the clause)."""
    out = []
    for path in sorted((ROOT / "clinical").glob("*.py")):
        if path.name in ("migrate.py", "bootstrap.py", "maintenance.py", "migration_preflight.py"):
            continue  # operator tooling running as the migration/administrative role, not as an application role
        out.extend((path.name, number, tables) for number, tables in scan_source(path.read_text(encoding="utf-8")))
    return out


def scan_source(text):
    out = []
    if True:
        lines = text.splitlines()
        for number, line in enumerate(lines, 1):
            code = line.split("#")[0]
            if '"' not in code or not LOCK.search(code):
                continue  # comments and docstrings mention the clause; a statement carries it inside a string literal on a code line
            if (
                code.strip().startswith(('"""', "'''"))
                or "SELECT" not in "".join(lines[max(0, number - 6) : number]).upper()
            ):
                continue
            window = " ".join(
                re.sub(r'^\s*[a-z_]*\(?\s*f?"', "", row).rstrip('",)') for row in lines[max(0, number - 6) : number]
            )
            window = window[window.upper().rfind("SELECT") :]
            tables = sorted({m.lower() for m in RELATION.findall(window)} - {"unnest", "select"})
            out.append((number, tables))
    return out


class TestEveryLockingClauseIsWithinTheRolesPrivileges:
    def test_the_census_finds_the_locking_statements(self):
        found = locking_statements()
        assert len(found) >= 15, found
        names = {t for _f, _n, tables in found for t in tables}
        assert {"orders", "reports", "consents", "exceptions"} <= names

    def test_every_table_a_locking_clause_names_is_one_the_request_and_worker_roles_may_update(self, world):
        conn = world.conn
        offenders = []
        for filename, number, tables in locking_statements():
            for table in tables:
                if table in ("schema_migrations",):
                    continue
                for role in (WEB, WORKER):
                    may = conn.execute(
                        "SELECT EXISTS (SELECT 1 FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
                        "WHERE c.relnamespace = 'public'::regnamespace AND c.relname = %s AND "
                        "(has_table_privilege(%s, c.oid, 'UPDATE') OR has_column_privilege(%s, c.oid, a.attnum, 'UPDATE')))",
                        (table, role, role),
                    ).fetchone()[0]
                    if not may:
                        offenders.append((filename, number, table, role))
        assert offenders == [], offenders

    def test_negative_control_the_census_would_have_caught_the_two_original_sites(self, world):
        """The fixed sites no longer carry the clause; prove the CHECK works by running the scanner on the original statements."""
        original = (
            "        row = self._query_one(\n"
            '            "SELECT retracted_by FROM report_retractions WHERE org_id = %s AND id = %s AND tombstoned_at IS NULL FOR UPDATE",\n'
            "            (session.org_id, retraction_id),\n"
            "        )\n"
            "        if not self._query_one(\n"
            '            "SELECT 1 FROM retraction_notifications WHERE org_id = %s AND id = %s AND tombstoned_at IS NULL FOR UPDATE",\n'
            "            (session.org_id, notification_id),\n"
            "        ):\n"
        )
        assert [t for _n, tables in scan_source(original) for t in tables] == [
            "report_retractions",
            "retraction_notifications",
        ]
        conn = world.conn
        for table in ("report_retractions", "retraction_notifications"):
            may = conn.execute(
                "SELECT has_table_privilege('clinical_web', %s, 'UPDATE') OR EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped AND has_column_privilege('clinical_web', a.attrelid, a.attnum, 'UPDATE'))",
                (f"public.{table}", f"public.{table}"),
            ).fetchone()[0]
            assert may is False, table


class TestTheRetractionRoutesRunAsTheRequestRole:
    def _session(self, world):
        user = world.__dict__.setdefault("_approver", None)
        if user is None:
            user = new_user(world.conn, world.a, f"appr-{uuid.uuid4().hex[:8]}@org.test", role="Administrator")
            for role in ("Approver", "Auditor"):
                world.conn.execute(
                    "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) VALUES (%s, %s, %s, %s, now(), %s)",
                    (user, world.a, role, user, "scratch" if role == "Approver" else None),
                )
            world.__dict__["_approver"] = user
        raw = insert_session(world.conn, user, world.a)
        c = login_as(WEB)
        dao = DataAccess(c, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
        return dao, dao.session_valid(encode_token(raw)), c

    def test_the_old_statement_is_refused_to_the_request_role_and_the_new_lock_is_not(self, world):
        c = login_as(WEB)
        try:
            bind = bind_statement(WEB, world, "a")
            for table in ("report_retractions", "retraction_notifications"):
                got = outcome(c, bind, f"SELECT 1 FROM {table} WHERE org_id = %s FOR UPDATE", (world.a,))  # noqa: S608
                assert got[0] == "err" and got[1] == "42501", (table, got[:2])  # the defect
            got = outcome(c, bind, "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("retraction-review:x",))
            assert got[0] == "ok"  # the replacement needs no privilege
        finally:
            c.close()

    def test_the_review_lock_and_the_notification_event_work_for_the_request_role_on_real_rows(self, world):
        dao, session, c = self._session(world)
        try:
            retraction = world.conn.execute(
                "SELECT id, retracted_by FROM report_retractions WHERE org_id = %s", (world.a,)
            ).fetchone()
            foreign = world.conn.execute("SELECT id FROM report_retractions WHERE org_id = %s", (world.b,)).fetchone()[
                0
            ]
            bind = bind_statement(WEB, world, "a")

            def locked(retraction_id):
                c.rollback()
                c.execute(
                    *bind
                ).fetchall()  # the public methods bind per call; the private helper runs inside a bound transaction
                try:
                    return dao._lock_retraction_for_review(session, retraction_id)
                finally:
                    c.rollback()

            assert locked(retraction[0]) == retraction[1]  # no permission error, the right row
            with pytest.raises(NotFoundError):
                locked(uuid.uuid4())  # an unknown id and ...
            with pytest.raises(NotFoundError):
                locked(foreign)  # ... another organisation's are the same refusal
            notification = world.conn.execute(
                "SELECT id FROM retraction_notifications WHERE org_id = %s", (world.a,)
            ).fetchone()[0]
            event_id = dao.record_retraction_notification_event(session, notification, "delivered", "verified")
            assert event_id
            assert (
                world.conn.execute(
                    "SELECT count(*) FROM retraction_notification_events WHERE notification_id = %s AND event = 'delivered' AND org_id = %s",
                    (notification, world.a),
                ).fetchone()[0]
                >= 1
            )
            with pytest.raises(NotFoundError):
                dao.record_retraction_notification_event(session, uuid.uuid4(), "delivered")
        finally:
            c.close()

    def test_the_lock_still_serialises_two_concurrent_review_acts_on_one_retraction(self, world):
        retraction = world.conn.execute("SELECT id FROM report_retractions WHERE org_id = %s", (world.a,)).fetchone()[0]
        first = self._session(world)
        second = self._session(world)
        try:
            bind = bind_statement(WEB, world, "a")
            first[2].execute(*bind).fetchall()
            first[0]._lock_retraction_for_review(
                first[1], retraction
            )  # holds the lock until `first` ends its transaction
            released = {}

            def contender():
                started = time.monotonic()
                second[2].execute(*bind).fetchall()
                second[0]._lock_retraction_for_review(second[1], retraction)
                released["after"] = time.monotonic() - started

            t = threading.Thread(target=contender)
            t.start()
            time.sleep(1.0)
            assert t.is_alive(), "the second review act did not wait for the first"
            first[2].commit()
            t.join(10)
            assert released["after"] >= 0.9
        finally:
            for item in (first, second):
                item[2].rollback()
                item[2].close()
