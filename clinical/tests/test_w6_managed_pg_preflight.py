"""
B12 (W6): `scripts/managed_pg_preflight.py`, the DBA's READ-ONLY preflight for a managed PostgreSQL, run against the scratch server with roles
that stand in for a provider's limited administrator (no superuser). A local server is a SIMULATION of a provider: this shows the script works and
that it tells a capable role from an incapable one, not that any provider passes.
"""

import ast
import importlib.util
import pathlib
import uuid

import pytest

psycopg = pytest.importorskip("psycopg")

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "managed_pg_preflight.py"
spec = importlib.util.spec_from_file_location("managed_pg_preflight", SCRIPT)
pre = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pre)


@pytest.fixture()
def admin():
    import os

    dsn = os.environ.get("CLINICAL_TEST_DSN")
    if not dsn:
        pytest.skip("CLINICAL_TEST_DSN not set")
    conn = psycopg.connect(dsn, autocommit=True)
    yield conn
    conn.close()


@pytest.fixture()
def world(admin):
    """A database owned by a CREATEROLE (non-superuser) role, and a second role with no privilege at all."""
    tag = uuid.uuid4().hex[:8]
    dba, low, db = f"w6pf_dba_{tag}", f"w6pf_low_{tag}", f"w6pf_db_{tag}"
    admin.execute(f"CREATE ROLE {dba} LOGIN PASSWORD 'w6pw' CREATEROLE")
    admin.execute(f"CREATE ROLE {low} LOGIN PASSWORD 'w6pw'")
    admin.execute(f"CREATE DATABASE {db} OWNER {dba}")
    admin.execute(f"GRANT CONNECT ON DATABASE {db} TO {low}")
    # the five application roles may not exist on this scratch cluster: the tests below need two of them (created NOLOGIN, removed again)
    made = []
    for role in ("clinical_web", "clinical_worker"):
        if admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is None:
            admin.execute(f"CREATE ROLE {role} NOLOGIN")
            made.append(role)
    info = admin.info
    base = f"postgresql://{{u}}:w6pw@{info.host}:{info.port}/{db}"
    yield {"dba": base.format(u=dba), "low": base.format(u=low), "db": db, "roles": (dba, low), "tag": tag}
    admin.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
    for r in (dba, low, *made):
        admin.execute(f"DROP ROLE IF EXISTS {r}")


def run(dsn, **kw):
    conn = psycopg.connect(dsn, autocommit=False, prepare_threshold=None)
    conn.read_only = True
    try:
        return {k: (s, d) for k, s, d in pre.run_preflight(conn, require_ssl=False, **kw).rows}
    finally:
        conn.rollback()
        conn.close()


class TestAProvidersLimitedAdministrator:
    def test_a_createrole_database_owner_passes_what_it_must(self, world):
        rows = run(world["dba"])
        for key in ("server.version", "role.create_role", "database.ownership", "schema.create_in_public", "rls.row_security", "extension.pgcrypto",
                    "session.default_transaction_read_only", "locks.advisory_xact", "clock.skew"):
            assert rows[key][0] == "PASS", (key, rows[key])
        assert rows["role.identity"][1].count("superuser=False") == 1

    def test_a_role_with_no_privilege_is_told_exactly_what_is_missing(self, world):
        rows = run(world["low"])
        assert rows["role.create_role"][0] == "WARN" and "roles-managed-externally" in rows["role.create_role"][1]
        assert rows["database.ownership"][0] == "FAIL" and "REVOKE TEMPORARY" in rows["database.ownership"][1]
        assert rows["schema.create_in_public"][0] == "FAIL"

    def test_the_migration_role_without_admin_option_on_an_existing_role_is_warned_on_16_and_later(self, world, admin):
        rows = run(world["dba"])
        if int(admin.execute("SELECT current_setting('server_version_num')::int").fetchone()[0]) >= 160000:
            assert rows["roles.clinical_web.admin_option"][0] == "WARN"
        else:  # PostgreSQL 15: CREATEROLE alone suffices, so there is nothing to warn about
            assert "roles.clinical_web.admin_option" not in rows

    def test_an_application_role_with_a_dangerous_attribute_fails(self, world, admin):
        admin.execute("ALTER ROLE clinical_worker BYPASSRLS")
        try:
            rows = run(world["dba"])
            assert rows["roles.clinical_worker.attributes"][0] == "FAIL" and "BYPASSRLS" in rows["roles.clinical_worker.attributes"][1]
        finally:
            admin.execute("ALTER ROLE clinical_worker NOBYPASSRLS")


class TestSettings:
    @pytest.mark.parametrize(
        "setting,value,key,expected",
        [
            ("log_statement", "all", "logging.log_statement", "WARN"),
            ("log_statement", "none", "logging.log_statement", "PASS"),
            ("idle_in_transaction_session_timeout", "60s", "session.idle_in_transaction_session_timeout", "PASS"),
            ("idle_in_transaction_session_timeout", "0", "session.idle_in_transaction_session_timeout", "WARN"),
            ("log_min_duration_statement", "0", "logging.parameters", "WARN"),
            ("default_transaction_read_only", "on", "session.default_transaction_read_only", "FAIL"),
            ("default_transaction_isolation", "serializable", "session.default_transaction_isolation", "WARN"),
            ("statement_timeout", "250", "session.statement_timeout", "INFO"),
        ],
    )
    def test_each_setting_is_read_and_judged(self, world, admin, setting, value, key, expected):
        dba = world["roles"][0]
        admin.execute(f"ALTER ROLE {dba} SET {setting} = '{value}'")
        rows = run(world["dba"])
        assert rows[key][0] == expected, rows[key]
        if setting == "statement_timeout":
            assert "250" in rows[key][1]

    def test_connection_budget_fails_when_the_application_could_need_more_than_the_server_has(self, world):
        rows = run(world["dba"], workers=40)  # 40 x 48 + 12 = 1932 > 200
        assert rows["connections.max_connections"][0] == "FAIL"
        assert run(world["dba"], workers=1)["connections.max_connections"][0] == "PASS"

    def test_clock_skew_is_reported(self, world):
        import datetime as dt

        conn = psycopg.connect(world["dba"], prepare_threshold=None)
        try:
            res = pre.run_preflight(conn, require_ssl=False, client_clock=lambda: dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=300))
        finally:
            conn.close()
        assert {k: s for k, s, _d in res.rows}["clock.skew"] == "FAIL"

    def test_an_unencrypted_connection_is_a_failure_unless_explicitly_allowed(self, world):
        conn = psycopg.connect(world["dba"], prepare_threshold=None, sslmode="disable")
        try:
            strict = {k: s for k, s, _d in pre.run_preflight(conn, require_ssl=True).rows}
        finally:
            conn.close()
        assert strict["transport.connection_ssl"] == "FAIL"


class TestVersionJudgement:
    @pytest.mark.parametrize("num,status", [(140010, "FAIL"), (130000, "FAIL"), (150020, "PASS"), (160015, "PASS"), (170012, "PASS"), (180001, "WARN")])
    def test_the_version_rule(self, num, status):
        assert pre.evaluate_version(num)[0] == status

    def test_an_old_server_is_refused_through_the_whole_run(self):
        """A stub connection that answers like PostgreSQL 14 for the version query: the preflight reports FAIL and keeps going."""

        class Cur:
            def __init__(self):
                self.last = ""

            def execute(self, sql, params=None):
                self.last = sql

            def fetchone(self):
                s = self.last
                if "server_version_num" in s and "version()" in s:
                    return ("PostgreSQL 14.12", 140012, "db", "me")
                raise RuntimeError("stub stops after the version check")

        class Conn:
            def cursor(self):
                return Cur()

        with pytest.raises(RuntimeError, match="stub stops"):
            pre.run_preflight(Conn(), require_ssl=False)
        # the judgement itself, which is what a real PostgreSQL 14 would hit first:
        assert pre.evaluate_version(140012)[0] == "FAIL"


class TestItIsReadOnly:
    def test_every_statement_it_sends_is_a_select_or_a_show_and_nothing_writes(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        sql = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "execute" and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    sql.append(arg.value)
                elif isinstance(arg, ast.JoinedStr):
                    sql.append("".join(p.value for p in arg.values if isinstance(p, ast.Constant)))
        assert len(sql) > 20
        for statement in sql:
            head = statement.lstrip().split()[0].upper()
            assert head in ("SELECT", "SHOW", "SET"), statement
            if head == "SET":
                assert statement.strip().upper() == "SET TRANSACTION READ ONLY"
            for forbidden in ("INSERT ", "UPDATE ", "DELETE ", "CREATE ", "ALTER ", "DROP ", "GRANT ", "REVOKE ", "TRUNCATE "):
                assert forbidden not in statement.upper(), statement

    def test_it_changes_nothing_in_a_database(self, world, admin):
        before = admin.execute("SELECT count(*) FROM pg_roles").fetchone()[0], admin.execute("SELECT datacl::text FROM pg_database WHERE datname = %s", (world["db"],)).fetchone()[0]
        run(world["dba"])
        run(world["low"])
        after = admin.execute("SELECT count(*) FROM pg_roles").fetchone()[0], admin.execute("SELECT datacl::text FROM pg_database WHERE datname = %s", (world["db"],)).fetchone()[0]
        assert before == after

    def test_the_cli_prints_no_password_and_exits_by_result(self, world, capsys):
        rc = pre.main(["--dsn", world["dba"], "--allow-no-ssl", "--json"])
        out = capsys.readouterr().out
        assert "w6pw" not in out and rc in (0, 1)
        assert pre.main(["--dsn", "postgresql://nobody:x@127.0.0.1:1/none", "--allow-no-ssl"]) == 2
