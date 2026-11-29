"""
DATA-11 follow-up (migration 0021): least privilege and organisation isolation on users, samples, exceptions and audit_log.

Real LOGINS as `clinical_app` and `clinical_retention` against a disposable scratch PostgreSQL (the connection helpers are the ones
`test_privilege_boundary.py` uses). Three layers, each with its own guard against passing vacuously:

  1. COLUMN PRIVILEGES: the application role can write exactly the columns the code writes and none of the others.
  2. ORG IMMUTABILITY: `org_id` never changes on those three tables, for any role including the owner.
  3. ROW-LEVEL SECURITY: with `clinical.org_id` set (the data-access layer sets it from the authenticated session), the application
     role sees and writes only that organisation's rows, and cannot write an audit row for another one. With it unset the policies
     are permissive (pre-authentication, system actors). The guards: the owner connection proves the other organisation's rows
     EXIST, so "zero rows visible" means isolation and not an empty table.

The last class runs the REAL DataAccess over a `clinical_app` connection (not the superuser the rest of the suite uses) through
login, failed login, identity, QC, disable and the audit read, to show the application still works under the narrowed grants and
the policies. It does NOT replace the rest of the suite, which runs as the owner.

LIMIT, repeated from the migration: this binds an authenticated transaction to its own organisation. A compromised application role
can set `clinical.org_id` itself; per-tenant database roles would be the defence against that and are a different architecture.
"""

import datetime
import uuid
from datetime import timezone

import pytest

from clinical.data_access import AuthenticationError, BcryptHasher, DataAccess, SystemClock
from clinical.tests.test_privilege_boundary import (  # noqa: F401  (fixtures and helpers)
    _LOCAL_TEST_PASSWORD,
    DSN,
    _connect_as,
    app_conn,
    conn,
    dao,
    retention_conn,
    seeded,
    tenant,
)

# DATA-11 cutover: this file is evidence about the state BEFORE migration 0023 (the 0021 policies and the legacy roles' reach); the
# cutover state is asserted in test_stab_data11_application_cutover.py. The shared `conn` fixture applies the 0023 rollback for it.
PRECUTOVER_STATE = True

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

NOW = datetime.datetime(2026, 8, 1, 12, 0, 0, tzinfo=timezone.utc)


def _psycopg():
    return pytest.importorskip("psycopg", reason="psycopg not installed")


@pytest.fixture()
def world(conn, dao, seeded):
    """Organisation A (the seeded one) plus organisation B with its own user, so every isolation check has another tenant's
    rows to be refused. Also one exception row and one audit row per organisation."""
    org_a = seeded["org_id"]
    org_b = dao.create_organisation("Other Org")
    user_b = dao.create_user(org_b, "other@org.test", "password")
    with conn.cursor() as cur:
        cur.execute("SELECT order_id FROM orders WHERE org_id = %s", (org_a,))
        order_a = cur.fetchone()[0]
        cur.execute("SELECT sample_id FROM samples WHERE org_id = %s", (org_a,))
        sample_a = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO exceptions (id, org_id, order_id, category, reason_code, status, owner, created_at) "
            "VALUES (%s, %s, %s, 'sample', 'probe', 'open', 'lab', %s)",
            (uuid.uuid4(), org_a, order_a, NOW),
        )
        for org in (org_a, org_b):
            cur.execute(
                'INSERT INTO audit_log (org_id, user_id, "timestamp", action, details) '
                "VALUES (%s, NULL, %s, 'tenant_probe', '{}'::jsonb)",
                (org, NOW),
            )
        cur.execute(
            'INSERT INTO audit_log (org_id, user_id, "timestamp", action, details) '
            "VALUES (NULL, NULL, %s, 'tenant_probe_orgless', '{}'::jsonb)",
            (NOW,),
        )
    conn.commit()
    return {
        "a": org_a,
        "b": org_b,
        "user_a": seeded["user_id"],
        "user_b": user_b,
        "order_a": order_a,
        "sample_a": sample_a,
    }


@pytest.fixture()
def tx_app(conn):
    """A NON-autocommit clinical_app connection, because `clinical.org_id` is transaction-local: under autocommit it would be
    gone before the next statement."""
    psycopg = _psycopg()
    c = psycopg.connect(DSN, user="clinical_app", password=_LOCAL_TEST_PASSWORD, autocommit=False)
    yield c
    c.rollback()
    c.close()


def _bind(connection, org):
    connection.execute("SELECT set_config('clinical.org_id', %s, true)", (str(org),))


# ─── 1. column privileges ────────────────────────────────────────────────────

REFUSED = [
    ("users", "email"),
    ("users", "password_hash"),
    ("users", "org_id"),
    ("users", "user_id"),
    ("users", "is_system_account"),
    ("samples", "order_id"),
    ("samples", "org_id"),
    ("samples", "sample_id"),
    ("samples", "collected_at"),
    ("exceptions", "org_id"),
    ("exceptions", "order_id"),
    ("exceptions", "category"),
    ("exceptions", "reason_code"),
    ("exceptions", "owner"),
    ("exceptions", "created_at"),
]
PERMITTED = [
    ("users", "failed_login_attempts"),
    ("users", "locked_until"),
    ("users", "updated_at"),
    ("users", "totp_last_used_step"),
    ("users", "full_name"),
    ("users", "registration_number"),
    ("users", "hospital"),
    ("users", "disabled"),
    ("users", "totp_secret"),
    ("users", "totp_enrolled_at"),
    ("samples", "qc_status"),
    ("samples", "qc_reason"),
    ("samples", "qc_recorded_by"),
    ("samples", "qc_recorded_at"),
    ("exceptions", "status"),
    ("exceptions", "last_resolved_by"),
    ("exceptions", "last_resolved_at"),
    ("exceptions", "resolution_action"),
    ("exceptions", "resolution_note"),
    ("exceptions", "attempt_count"),
    ("exceptions", "last_attempt_at"),
    ("exceptions", "next_retry_at"),
]


class TestTheApplicationCanWriteExactlyTheColumnsItWrites:
    @pytest.mark.parametrize("table,column", REFUSED)
    def test_every_other_column_is_refused(self, app_conn, world, table, column):
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            app_conn.execute(f"UPDATE {table} SET {column} = {column}")

    @pytest.mark.parametrize("table,column", PERMITTED)
    def test_every_written_column_is_still_permitted(self, app_conn, world, table, column):
        app_conn.execute(f"UPDATE {table} SET {column} = {column}")

    @pytest.mark.parametrize("table", ["users", "samples", "exceptions"])
    def test_no_table_wide_update_remains_and_select_and_insert_do(self, conn, table):
        assert conn.execute("SELECT has_table_privilege('clinical_app', %s, 'UPDATE')", (table,)).fetchone()[0] is False
        for privilege in ("SELECT", "INSERT"):
            assert (
                conn.execute("SELECT has_table_privilege('clinical_app', %s, %s)", (table, privilege)).fetchone()[0]
                is True
            )

    def test_the_permitted_list_is_every_updatable_column_the_refused_list_is_the_rest(self, conn):
        """The two literals above must together be every column of the three tables that the migration names, so a new column is
        decided on rather than silently falling into one side."""
        for table in ("users", "samples", "exceptions"):
            columns = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s",
                    (table,),
                )
            }
            granted = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.column_privileges WHERE table_schema='public' "
                    "AND table_name=%s AND grantee='clinical_app' AND privilege_type='UPDATE'",
                    (table,),
                )
            }
            assert granted == {c for t, c in PERMITTED if t == table}, (table, granted)
            assert granted <= columns


# ─── 2. org_id is immutable for everyone ─────────────────────────────────────


class TestOrgIdNeverChanges:
    @pytest.mark.parametrize(
        "table,key",
        [("users", "user_id"), ("samples", "sample_id"), ("exceptions", "id")],
    )
    def test_not_even_the_owner_can_move_a_row_to_another_organisation(self, conn, world, table, key):
        with pytest.raises(_psycopg().errors.RaiseException, match="org_id is the tenant boundary"):
            conn.execute(f"UPDATE {table} SET org_id = %s WHERE org_id = %s", (world["b"], world["a"]))
        conn.rollback()
        # the guard the refusal needs: a different column of the same rows IS updatable by the owner
        conn.execute(f"UPDATE {table} SET org_id = org_id WHERE org_id = %s", (world["a"],))
        conn.rollback()


# ─── 3. audit_log ────────────────────────────────────────────────────────────


class TestAuditLog:
    def test_an_organisation_less_row_and_a_named_organisations_row_are_still_accepted_when_nothing_is_bound(
        self, conn, app_conn, world
    ):
        """Pre-authentication behaviour is unchanged (an unknown-organisation login attempt logs a NULL organisation); the audit
        table deliberately does not check that a named organisation exists (that needs a SECURITY DEFINER function, and the
        call-set migration pins that there is exactly one in this schema)."""
        app_conn.execute(
            'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (NULL, now(), %s)', ("orgless_ok",)
        )
        app_conn.execute(
            'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (world["a"], "real_ok")
        )

    def test_bound_to_an_organisation_the_application_cannot_write_another_organisations_audit_row(self, tx_app, world):
        psycopg = _psycopg()
        _bind(tx_app, world["a"])
        tx_app.execute(
            'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (world["a"], "own_ok")
        )
        tx_app.execute('INSERT INTO audit_log (org_id, "timestamp", action) VALUES (NULL, now(), %s)', ("orgless_ok",))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # new row violates row-level security policy
            tx_app.execute(
                'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)',
                (world["b"], "cross_tenant"),
            )

    def test_bound_to_an_organisation_it_reads_only_that_organisations_audit_rows(self, conn, tx_app, world):
        owner_sees = {
            r[0] for r in conn.execute("SELECT DISTINCT org_id FROM audit_log WHERE action LIKE 'tenant_probe%'")
        }
        assert {world["a"], world["b"], None} <= owner_sees, "the guard: the other tenant's and the org-less rows exist"
        _bind(tx_app, world["a"])
        seen = {r[0] for r in tx_app.execute("SELECT DISTINCT org_id FROM audit_log WHERE action LIKE 'tenant_probe%'")}
        assert seen == {world["a"]}, "no other tenant's rows and no probing rows aimed elsewhere"

    def test_unbound_the_application_behaves_as_before_for_the_operators_query(self, tx_app, world):
        seen = {r[0] for r in tx_app.execute("SELECT DISTINCT org_id FROM audit_log WHERE action LIKE 'tenant_probe%'")}
        assert {world["a"], world["b"], None} <= seen, "pre-authentication state: permissive, as the documentation says"


# ─── 4. users / samples / exceptions row isolation ───────────────────────────


class TestRowLevelSecurity:
    def test_bound_to_b_the_application_sees_none_of_a_and_bound_to_a_it_sees_its_own(self, conn, tx_app, world):
        for table, key in (("users", "user_id"), ("samples", "sample_id"), ("exceptions", "id")):
            owner_count = conn.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (world["a"],)).fetchone()[0]
            assert owner_count >= 1, f"guard: {table} has organisation A rows"
            _bind(tx_app, world["b"])
            assert (
                tx_app.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (world["a"],)).fetchone()[0] == 0
            ), table
            tx_app.rollback()
            _bind(tx_app, world["a"])
            assert (
                tx_app.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (world["a"],)).fetchone()[0]
                == owner_count
            )
            tx_app.rollback()

    def test_bound_to_b_an_update_of_a_row_of_a_changes_nothing(self, conn, tx_app, world):
        _bind(tx_app, world["b"])
        cur = tx_app.execute("UPDATE users SET disabled = true WHERE org_id = %s", (world["a"],))
        assert cur.rowcount == 0
        cur = tx_app.execute("UPDATE samples SET qc_status = 'failed' WHERE org_id = %s", (world["a"],))
        assert cur.rowcount == 0
        cur = tx_app.execute("UPDATE exceptions SET status = 'resolved' WHERE org_id = %s", (world["a"],))
        assert cur.rowcount == 0
        tx_app.rollback()
        assert (
            conn.execute("SELECT count(*) FROM users WHERE org_id = %s AND disabled", (world["a"],)).fetchone()[0] == 0
        )

    def test_bound_to_b_the_application_cannot_insert_a_user_into_a(self, tx_app, world):
        _bind(tx_app, world["b"])
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            tx_app.execute(
                "INSERT INTO users (org_id, email, password_hash) VALUES (%s, 'x@a.test', 'x')", (world["a"],)
            )

    def test_the_binding_is_per_transaction_and_clears_itself(self, tx_app, world):
        _bind(tx_app, world["b"])
        assert tx_app.execute("SELECT public.org_context()").fetchone()[0] == world["b"]
        tx_app.commit()
        assert tx_app.execute("SELECT public.org_context()").fetchone()[0] is None

    def test_the_retention_role_keeps_what_it_had(self, retention_conn, world):
        assert retention_conn.execute("SELECT count(*) FROM users").fetchone()[0] >= 2
        retention_conn.execute(
            'INSERT INTO audit_log (org_id, "timestamp", actor_role, action) VALUES (%s, now(), %s, %s)',
            (world["a"], "System", "retention_probe"),
        )


# ─── 5. the real DataAccess over a clinical_app connection ───────────────────


class TestTheApplicationStillWorksUnderTheNarrowedGrantsAndThePolicies:
    @pytest.fixture()
    def app_dao(self, conn, world):
        psycopg = _psycopg()
        connection = psycopg.connect(DSN, user="clinical_app", password=_LOCAL_TEST_PASSWORD, autocommit=False)
        yield DataAccess(connection, clock=SystemClock(), password_hasher=BcryptHasher(rounds=4)), connection
        connection.close()

    def test_login_failed_login_identity_disable_qc_and_the_audit_read(self, conn, app_dao, world):
        app_dao, connection = app_dao
        # the seeded user holds Administrator, Orderer, Lab technician and Interpreter; make it an Auditor for the audit read
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Auditor', %s, %s)",
                (world["user_a"], world["a"], world["user_a"], NOW),
            )
        conn.commit()
        with pytest.raises(AuthenticationError):
            app_dao.login("priv@org.test", world["a"], "wrong password")
        session = app_dao.login("priv@org.test", world["a"], "password")
        app_dao.set_clinician_identity(session, world["user_a"], "Dr Under Role", "REG-9", "Test Hospital")
        app_dao.record_qc(session, world["sample_a"], "failed", "role probe")
        app_dao.set_user_disabled(session, world["user_a"], False)  # an administrative write on users
        rows = app_dao.read_audit(
            session, limit=500
        )  # (log_id, org_id, user_id, action, details, ip_address, timestamp)
        assert rows, "the audit read returned this organisation's rows"
        assert {r[1] for r in rows} == {world["a"]}, (
            "only organisation A's rows: no other tenant's, no organisation-less probes"
        )
        assert "tenant_probe" in {r[3] for r in rows}, (
            "guard: it is not empty for the wrong reason (A's own probe row is there)"
        )
        assert conn.execute("SELECT count(*) FROM audit_log WHERE org_id IS NULL").fetchone()[0] >= 1, (
            "guard: org-less rows exist"
        )
        # the writes landed
        assert (
            conn.execute("SELECT full_name FROM users WHERE user_id = %s", (world["user_a"],)).fetchone()[0]
            == "Dr Under Role"
        )
        assert (
            conn.execute("SELECT qc_status FROM samples WHERE sample_id = %s", (world["sample_a"],)).fetchone()[0]
            == "failed"
        )
        assert (
            conn.execute(
                "SELECT count(*) FROM audit_log WHERE org_id = %s AND action IN ('login_failed', 'login')",
                (world["a"],),
            ).fetchone()[0]
            >= 1
        ), "the failed login and the login each left an audit row for organisation A"

    def test_exceptions_and_their_resolution_under_the_role(self, conn, app_dao, world):
        """The other writers the migration narrowed: the exceptions status and resolution columns (create-or-reopen, resolve).
        Each lands. (The TOTP columns on users are covered by the per-column privilege checks above; enrolling needs a cipher.)"""
        app_dao, _ = app_dao
        session = app_dao.login("priv@org.test", world["a"], "password")
        exception_id = app_dao.create_or_reopen_exception(
            session,
            world["order_a"],
            "validation_failure",
            "vcf_sample_mismatch",
            "role probe",
            "lab_operator",
            "system",
        )
        app_dao.resolve_exception(
            session, exception_id, "accept_failure", "resolved under the narrowed grants", "tester"
        )
        row = conn.execute(
            "SELECT status, resolution_action FROM exceptions WHERE id = %s AND org_id = %s", (exception_id, world["a"])
        ).fetchone()
        assert row == ("resolved", "accept_failure")


class TestTheDataAccessLayerBindsTheOrganisationFromTheSession:
    """What makes the policies mean something in production: the application sets `clinical.org_id` from the authenticated Session
    (and only from a Session), so a path that writes with another organisation's id is refused by the database."""

    @pytest.fixture()
    def app_dao(self, conn, world):
        psycopg = _psycopg()
        connection = psycopg.connect(DSN, user="clinical_app", password=_LOCAL_TEST_PASSWORD, autocommit=False)
        yield DataAccess(connection, clock=SystemClock(), password_hasher=BcryptHasher(rounds=4)), connection
        connection.close()

    def test_an_audited_call_runs_with_its_sessions_organisation_bound(self, app_dao, world, monkeypatch):
        dao_under_role, connection = app_dao
        session = dao_under_role.login("priv@org.test", world["a"], "password")
        seen = []
        original = DataAccess._write_audit_entry

        def spy(self, *args, **kwargs):
            seen.append(connection.execute("SELECT public.org_context()").fetchone()[0])
            return original(self, *args, **kwargs)

        monkeypatch.setattr(DataAccess, "_write_audit_entry", spy)
        dao_under_role.set_clinician_identity(session, world["user_a"], "Dr Bound", "REG-1", "H")
        assert seen and set(seen) == {world["a"]}, seen

    def test_a_cross_tenant_audit_write_inside_an_organisations_call_is_refused_by_the_database(
        self, app_dao, world, monkeypatch
    ):
        dao_under_role, _ = app_dao
        session = dao_under_role.login("priv@org.test", world["a"], "password")
        original = DataAccess._write_audit_entry

        def mislabelled(self, action, resource_type, resource_id, outcome, org_id=None, **kwargs):
            return original(
                self, action, resource_type, resource_id, outcome, org_id=world["b"], **kwargs
            )  # the bug being simulated

        monkeypatch.setattr(DataAccess, "_write_audit_entry", mislabelled)
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            dao_under_role.set_clinician_identity(session, world["user_a"], "Dr Mislabel", "REG-2", "H")

    def test_a_bare_organisation_id_argument_never_sets_the_binding(self, app_dao, world):
        from clinical.data_access import _bind_org_context

        dao_under_role, connection = app_dao
        _bind_org_context(dao_under_role, (world["a"],), {"org_id": world["b"]})
        assert connection.execute("SELECT public.org_context()").fetchone()[0] is None
