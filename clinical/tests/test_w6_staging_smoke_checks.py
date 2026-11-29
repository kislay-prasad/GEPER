"""
B12 (W6): `scripts/staging_smoke_checks.py`, the read-only smoke checks of a staging deployment: the HTTP part against scripted responses (no network),
and the database part against the scratch PostgreSQL. A scripted response is a SIMULATION of a deployment: this proves the checks discriminate, not that any
staging environment passes.
"""

import ast
import importlib.util
import json
import pathlib


from clinical.tests.verify_data11_support import psycopg, superuser, world  # noqa: F401  (fixtures)

# ruff: noqa: F811
ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "staging_smoke_checks.py"
spec = importlib.util.spec_from_file_location("staging_smoke_checks", SCRIPT)
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

GOOD_HEADERS = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "x-frame-options": "DENY",
}


def scripted(overrides=None, headers=None):
    table = {
        "/healthz": (200, headers or GOOD_HEADERS, b'{"status":"alive"}'),
        "/readyz": (200, headers or GOOD_HEADERS, b'{"status":"ready","database":"ok","schema":"ok"}'),
        "/auth/me": (401, headers or GOOD_HEADERS, b'{"detail":"Authentication failed."}'),
        "/docs": (404, headers or GOOD_HEADERS, b"{}"),
        "/redoc": (404, headers or GOOD_HEADERS, b"{}"),
        "/openapi.json": (404, headers or GOOD_HEADERS, b"{}"),
    }
    table.update(overrides or {})
    seen = []

    def fetch(url):
        seen.append(url)
        return table[url[url.index("/", 8):]]

    fetch.seen = seen
    return fetch


def by_key(rows):
    return {k: s for k, s, _d in rows}


class TestTheHttpPart:
    def test_a_conforming_deployment_passes_everything(self):
        rows = smoke.http_checks("https://staging.example", scripted())
        assert set(by_key(rows).values()) <= {"PASS"}, by_key(rows)

    def test_each_defect_is_a_named_failure(self):
        rows = by_key(smoke.http_checks("https://staging.example", scripted({"/readyz": (503, GOOD_HEADERS, b'{"status":"not_ready","reason":"schema_drift"}')})))
        assert rows["http.readyz"] == "FAIL"
        rows = by_key(smoke.http_checks("https://staging.example", scripted(headers={"cache-control": "no-store"})))
        assert rows["headers.proxy_set"] == "FAIL" and rows["headers.on_readyz"] == "FAIL"
        rows = by_key(smoke.http_checks("https://staging.example", scripted({"/docs": (200, GOOD_HEADERS, b"<html>")})))
        assert rows["surface.docs"] == "FAIL"
        rows = by_key(smoke.http_checks("https://staging.example", scripted({"/auth/me": (500, GOOD_HEADERS, b"Traceback psycopg")})))
        assert rows["auth.unauthenticated_me"] == "FAIL"
        rows = by_key(smoke.http_checks("http://staging.example", scripted()))
        assert rows["transport.https"] == "FAIL"
        assert by_key(smoke.http_checks("http://localhost:8000", scripted(), allow_http=True))["transport.https"] == "WARN"

    def test_it_only_ever_sends_get_requests_with_no_body_and_no_credential(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        source = SCRIPT.read_text(encoding="utf-8")
        assert 'method="GET"' in source and "data=" not in source and "Authorization" not in source and "Cookie" not in source
        fetch = scripted()
        smoke.http_checks("https://staging.example", fetch)
        assert fetch.seen and all(u.startswith("https://staging.example/") for u in fetch.seen)
        sql = [n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "execute" and n.args and isinstance(n.args[0], ast.Constant)]
        assert sql and all(s.lstrip().upper().startswith("SELECT") for s in sql)

    def test_the_cli_exit_codes_and_json(self, capsys):
        assert smoke.main(["--base-url", "https://staging.example", "--json"], fetch=scripted()) == 0
        out = json.loads(capsys.readouterr().out)
        assert all(r["status"] == "PASS" for r in out)
        assert smoke.main(["--base-url", "https://staging.example"], fetch=scripted({"/readyz": (503, GOOD_HEADERS, b"{}")})) == 1

        def unreachable(url):
            raise OSError("no route")

        assert smoke.main(["--base-url", "https://nowhere.invalid"], fetch=unreachable) == 2


class TestTheDatabasePart:
    def test_a_correct_database_passes_and_a_privileged_application_role_fails(self, world):
        from clinical.tests.test_privilege_boundary import DSN

        rows = by_key(smoke.database_checks(DSN))
        assert rows["db.rls_on_tenant_tables"] == "PASS" and rows["db.application_roles_unprivileged"] == "PASS" and rows["db.application_roles_own_nothing"] == "PASS"
        world.conn.execute("ALTER ROLE clinical_worker BYPASSRLS")
        try:
            assert by_key(smoke.database_checks(DSN))["db.application_roles_unprivileged"] == "FAIL"
        finally:
            world.conn.execute("ALTER ROLE clinical_worker NOBYPASSRLS")

    def test_a_table_without_row_level_security_fails(self, world):
        from clinical.tests.test_privilege_boundary import DSN

        world.conn.execute("ALTER TABLE patients DISABLE ROW LEVEL SECURITY")
        try:
            assert by_key(smoke.database_checks(DSN))["db.rls_on_tenant_tables"] == "FAIL"
        finally:
            world.conn.execute("ALTER TABLE patients ENABLE ROW LEVEL SECURITY")
