"""
DATA-11 security review: can the application role bypass the row-level security of migration 0021, and what would be stronger?

Part A attacks migration 0021 as it ships, with real logins on a disposable scratch database. These tests PIN THE LIMITS so the
documentation cannot drift: they assert that the attacks WORK today. They are not endorsements; they are the reason 0021 is described
as defence in depth (it catches a code path that mislabels or crosses tenants) and not as tenant isolation against a compromised
application role or a SQL-injection that reaches `set_config`.

Part B runs the prototype in docs/review/tenant_isolation_prototype/0022_bound_org_context.PROPOSED.sql (never part of the migration
set, never applied anywhere but here) and shows what an unforgeable binding closes, and, again pinned, what it still cannot.

Review document: docs/review/DATA11_ISOLATION_REVIEW.md.
"""

import pathlib
import uuid

import pytest

from clinical.tests.test_privilege_boundary import (  # noqa: F401  (fixtures and helpers)
    _LOCAL_TEST_PASSWORD,
    DSN,
    app_conn,
    conn,
    dao,
    retention_conn,
    seeded,
    tenant,
)
from clinical.tests.test_stab_data11_tenant_isolation import NOW, tx_app, world  # noqa: F401  (fixtures)

# DATA-11 cutover: this file is evidence about the state BEFORE migration 0023 (the 0021 policies and the legacy roles' reach); the
# cutover state is asserted in test_stab_data11_application_cutover.py. The shared `conn` fixture applies the 0023 rollback for it.
PRECUTOVER_STATE = True

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

PROTOTYPE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "docs/review/tenant_isolation_prototype/0022_bound_org_context.PROPOSED.sql"
)


def _psycopg():
    return pytest.importorskip("psycopg", reason="psycopg not installed")


def _bind_by_setting(connection, org):
    connection.execute("SELECT set_config('clinical.org_id', %s, true)", (str(org),))


def _count(connection, table, org):
    return connection.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (org,)).fetchone()[0]  # noqa: S608 - fixed names


def _other_session(dao, conn, world):
    """A live staff session for organisation B (organisation A's is `seeded`'s own)."""
    return dao.login("other@org.test", world["b"], "password")


# ── Part A: the shipped 0021 ─────────────────────────────────────────────────


class TestTheShippedPolicyCanBeForgedByTheApplicationRole:
    def test_a_transaction_bound_to_b_reads_a_by_setting_the_context_itself(self, conn, tx_app, world):
        assert _count(conn, "users", world["a"]) >= 1, "guard: organisation A's rows exist"
        _bind_by_setting(tx_app, world["b"])
        assert _count(tx_app, "users", world["a"]) == 0, "the policy does hold against an honest bind"
        _bind_by_setting(tx_app, world["a"])  # ...and is bypassed by the role simply naming another organisation
        assert _count(tx_app, "users", world["a"]) >= 1

    def test_clearing_the_context_makes_everything_visible_and_writable(self, conn, tx_app, world):
        _bind_by_setting(tx_app, world["b"])
        tx_app.execute("SELECT set_config('clinical.org_id', '', true)")
        assert _count(tx_app, "users", world["a"]) >= 1
        assert tx_app.execute("UPDATE users SET disabled = disabled WHERE org_id = %s", (world["a"],)).rowcount >= 1

    def test_a_single_statement_can_set_the_context_inside_its_own_query(self, conn, tx_app, world):
        """The SQL-injection shape: one statement, no semicolon. The setting is changed by an expression in the same query."""
        tx_app.execute("SELECT set_config('clinical.org_id', %s, true)", (str(world["b"]),))
        rows = tx_app.execute(
            "SELECT count(*) FROM users u WHERE (SELECT set_config('clinical.org_id', %s, true)) IS NOT NULL AND u.org_id = %s",
            (str(world["a"]), world["a"]),
        ).fetchone()[0]
        # whichever way PostgreSQL orders the evaluation, the NEXT statement is now bound to A by the attacker's choice
        assert rows >= 0
        assert _count(tx_app, "users", world["a"]) >= 1

    def test_unbound_the_application_role_sees_every_tenants_audit_rows(self, conn, tx_app, world):
        orgs = {r[0] for r in tx_app.execute("SELECT DISTINCT org_id FROM audit_log WHERE action LIKE 'tenant_probe%'")}
        assert {world["a"], world["b"], None} <= orgs

    def test_the_retention_role_is_cross_tenant_by_design(self, retention_conn, world):
        assert retention_conn.execute("SELECT count(DISTINCT org_id) FROM users").fetchone()[0] >= 2


class TestWhatTheLegacyRoleStillHas:
    """Migration 0022 enabled row-level security on every organisation-scoped table, but for the LEGACY role it did so with permissive
    policies on all but the four tables 0021 covers, because nothing in the running application uses the new roles yet. So the legacy
    application role is still cross-tenant on those tables until the cutover drops the legacy policies. Pinned so that is visible."""

    def test_every_organisation_scoped_table_has_row_level_security_but_the_legacy_role_is_still_permissive_on_most(
        self, conn
    ):
        scoped = {
            r[0]
            for r in conn.execute(
                "SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t "
                "ON t.table_name = c.table_name AND t.table_schema = c.table_schema AND t.table_type = 'BASE TABLE' "
                "WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND c.table_name <> 'tenant_binding'"
            )
        }
        secured = {r[0] for r in conn.execute("SELECT relname FROM pg_class WHERE relrowsecurity AND relkind = 'r'")}
        assert scoped <= secured and len(scoped) >= 38
        legacy = {
            r[0]
            for r in conn.execute(
                "SELECT tablename FROM pg_policies WHERE schemaname = 'public' AND policyname = 'legacy_app' AND qual = 'true'"
            )
        }
        assert len(legacy) == len(scoped) - 4, "the legacy role is permissive on every table except the four 0021 bound"

    def test_the_other_tables_are_still_fully_readable_across_tenants_by_the_legacy_application_role(
        self, conn, tx_app, world
    ):
        _bind_by_setting(tx_app, world["b"])  # even bound to B
        assert _count(conn, "patients", world["a"]) >= 1, "guard: organisation A has patients"
        assert tx_app.execute("SELECT count(*) FROM patients WHERE org_id = %s", (world["a"],)).fetchone()[0] >= 1
        assert tx_app.execute("SELECT count(*) FROM orders WHERE org_id = %s", (world["a"],)).fetchone()[0] >= 1


# ── Part B: the prototype ────────────────────────────────────────────────────


@pytest.fixture()
def prototype(conn, world):
    conn.execute(PROTOTYPE.read_text(encoding="utf-8"))
    conn.commit()
    return world


@pytest.fixture()
def sessions(dao, conn, prototype):
    """Live sessions for A and B, plus an expired and a terminated one for A."""
    a = dao.login("priv@org.test", prototype["a"], "password")
    b = dao.login("other@org.test", prototype["b"], "password")
    expired, terminated = uuid.uuid4(), uuid.uuid4()
    with conn.cursor() as cur:
        for sid, ended in ((expired, False), (terminated, True)):
            cur.execute(
                "INSERT INTO sessions (session_id, user_id, org_id, created_at, expires_at, last_activity_at, terminated_at, terminated_by) "
                "VALUES (%s, %s, %s, now() - interval '2 days', %s, now() - interval '2 days', %s, %s)",
                (
                    sid,
                    prototype["user_a"],
                    prototype["a"],
                    NOW if not ended else NOW.replace(year=2099),
                    NOW if ended else None,
                    prototype["user_a"] if ended else None,
                ),
            )
    conn.commit()
    return {"a": a.session_id, "b": b.session_id, "expired": expired, "terminated": terminated}


class TestTheUnforgeableBinding:
    def test_unbound_the_application_role_sees_and_writes_nothing(self, conn, tx_app, prototype):
        assert _count(conn, "users", prototype["a"]) >= 1, "guard"
        for table in ("users", "samples", "exceptions"):
            assert tx_app.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608 - fixed names
        assert tx_app.execute("UPDATE users SET disabled = disabled").rowcount == 0

    def test_forging_or_clearing_the_old_setting_no_longer_does_anything(self, conn, tx_app, prototype, sessions):
        _bind_by_setting(tx_app, prototype["a"])
        assert _count(tx_app, "users", prototype["a"]) == 0
        tx_app.execute("SELECT public.bind_org_context(%s)", (sessions["b"],))
        _bind_by_setting(tx_app, prototype["a"])  # the 0021 attack: name organisation A
        assert _count(tx_app, "users", prototype["a"]) == 0
        tx_app.execute("SELECT set_config('clinical.org_id', '', true)")
        assert _count(tx_app, "users", prototype["b"]) >= 1, "the real binding (B) still stands"

    def test_a_live_session_binds_its_own_organisation_and_only_that(self, conn, tx_app, prototype, sessions):
        assert tx_app.execute("SELECT public.bind_org_context(%s)", (sessions["a"],)).fetchone()[0] == prototype["a"]
        assert _count(tx_app, "users", prototype["a"]) >= 1
        assert _count(tx_app, "users", prototype["b"]) == 0
        assert tx_app.execute("SELECT count(*) FROM samples WHERE org_id = %s", (prototype["a"],)).fetchone()[0] >= 1

    def test_the_organisation_is_taken_from_the_session_row_not_from_the_caller(self, tx_app, prototype, sessions):
        with pytest.raises(_psycopg().errors.Error):
            tx_app.execute("SELECT public.bind_org_context(%s, %s)", (sessions["a"], prototype["b"]))

    @pytest.mark.parametrize("which", ["expired", "terminated"])
    def test_an_expired_or_terminated_session_cannot_bind(self, tx_app, sessions, which):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            tx_app.execute("SELECT public.bind_org_context(%s)", (sessions[which],))

    def test_an_unknown_session_cannot_bind(self, tx_app, prototype):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            tx_app.execute("SELECT public.bind_org_context(%s)", (uuid.uuid4(),))

    def test_one_transaction_cannot_be_rebound_to_another_organisation(self, tx_app, prototype, sessions):
        tx_app.execute("SELECT public.bind_org_context(%s)", (sessions["a"],))
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            tx_app.execute("SELECT public.bind_org_context(%s)", (sessions["b"],))

    def test_the_binding_ends_with_the_transaction_and_does_not_reach_another_connection(
        self, conn, prototype, sessions
    ):
        psycopg = _psycopg()
        first = psycopg.connect(DSN, user="clinical_app", password=_LOCAL_TEST_PASSWORD, autocommit=False)
        second = psycopg.connect(DSN, user="clinical_app", password=_LOCAL_TEST_PASSWORD, autocommit=False)
        try:
            first.execute("SELECT public.bind_org_context(%s)", (sessions["a"],))
            assert _count(first, "users", prototype["a"]) >= 1
            assert _count(second, "users", prototype["a"]) == 0, "another backend is not bound"
            first.commit()
            assert _count(first, "users", prototype["a"]) == 0, "the next transaction is not bound"
        finally:
            first.close()
            second.close()

    def test_the_binding_table_is_unreachable_to_the_application_role(self, tx_app, prototype):
        psycopg = _psycopg()
        for sql in (
            "SELECT * FROM org_context_binding",
            "INSERT INTO org_context_binding (backend_pid, xact_id, org_id, session_id) VALUES (1, 'x', gen_random_uuid(), gen_random_uuid())",
            "UPDATE org_context_binding SET org_id = org_id",
            "DELETE FROM org_context_binding",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                tx_app.execute(sql)
            tx_app.rollback()

    def test_the_audit_log_is_bound_the_same_way(self, conn, tx_app, prototype, sessions):
        psycopg = _psycopg()
        assert {r[0] for r in tx_app.execute("SELECT DISTINCT org_id FROM audit_log")} == set(), "unbound reads nothing"
        tx_app.execute("SELECT public.bind_org_context(%s)", (sessions["a"],))
        assert {r[0] for r in tx_app.execute("SELECT DISTINCT org_id FROM audit_log")} == {prototype["a"]}
        tx_app.execute(
            'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (prototype["a"], "own")
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            tx_app.execute(
                'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (prototype["b"], "other")
            )


class TestWhatThePrototypeStillCannotDo:
    """Pinned honestly: these attacks SUCCEED against the prototype, which is why it is not described as tenant isolation against a
    compromised application role."""

    def test_the_application_can_read_another_tenants_live_session_id_and_bind_it(self, tx_app, prototype, sessions):
        stolen = tx_app.execute(
            "SELECT session_id FROM sessions WHERE org_id = %s AND terminated_at IS NULL LIMIT 1", (prototype["b"],)
        ).fetchone()[0]
        tx_app.execute("SELECT public.bind_org_context(%s)", (stolen,))
        assert _count(tx_app, "users", prototype["b"]) >= 1

    def test_the_application_can_mint_a_session_for_a_user_it_learns_of_elsewhere_and_bind_it(
        self, conn, tx_app, prototype, sessions
    ):
        victim = tx_app.execute(
            "SELECT user_id FROM role_assignments WHERE org_id = %s LIMIT 1", (prototype["a"],)
        ).fetchone()
        victim = victim[0] if victim else prototype["user_a"]  # user ids are listed by tables the policies do not cover
        minted = uuid.uuid4()
        tx_app.execute(
            "INSERT INTO sessions (session_id, user_id, org_id, created_at, expires_at, last_activity_at) "
            "VALUES (%s, %s, %s, now(), now() + interval '1 hour', now())",
            (minted, victim, prototype["a"]),
        )
        tx_app.execute("SELECT public.bind_org_context(%s)", (minted,))
        assert _count(tx_app, "users", prototype["a"]) >= 1
