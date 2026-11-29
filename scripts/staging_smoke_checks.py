#!/usr/bin/env python3
"""
READ-ONLY smoke checks of a staging (or any) GEPER clinical deployment (B12, W6). Stdlib for the HTTP part; psycopg for the optional database part.

    python scripts/staging_smoke_checks.py --base-url https://staging.example.hospital [--dsn 'postgresql://reader:...@db/clinical?sslmode=verify-full'] [--json]

It sends only GET requests, never a credential, never a body, and creates, changes and deletes nothing. The database part (optional) runs in a READ ONLY
transaction as the role you give it: the migration role or a read-only role. It prints no secret and no row of data (counts and verdicts only).
Exit codes: 0 every check passed (warnings allowed), 1 a check failed, 2 usage or the target could not be reached.

WHAT IT CHECKS (each is PASS / WARN / FAIL):
  HTTP:  /healthz is 200 and says alive; /readyz is 200 and says ready (a 503 prints its reason class); the four proxy headers of docs/DEPLOYMENT_SECURITY_HEADERS.md
         are on the responses; an unauthenticated /auth/me is 401 with no detail; /docs, /redoc and /openapi.json are not mounted (404); the response carries no
         version-revealing Server header; the scheme is https (a plain-http URL is a FAIL unless --allow-http, for a local scratch stack).
  DATABASE (--dsn): `python -m clinical.migrate --verify` verdict (the runner's own read-only inspection) is OK and every migration file is applied with its
         checksum; row-level security is on for every organisation-scoped table; PUBLIC does not hold TEMPORARY on the database; no application role is a superuser,
         BYPASSRLS or owns a table.
It is a SMOKE test of a staging environment. It does not prove isolation (that is the DATA-11 suite), performance, or anything about production.
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
REQUIRED_HEADERS = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "strict-transport-security": "max-age=",
    "x-frame-options": "DENY",
}
Fetch = Callable[[str], Tuple[int, Dict[str, str], bytes]]


def http_fetch(url: str, timeout: float = 15.0) -> Tuple[int, Dict[str, str], bytes]:
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "geper-staging-smoke/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=ssl.create_default_context()) as response:
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read(65536)


def http_checks(base: str, fetch: Fetch, allow_http: bool = False) -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    base = base.rstrip("/")
    out.append(("transport.https", PASS if base.startswith("https://") else (WARN if allow_http else FAIL),
                "the URL is https" if base.startswith("https://") else "the URL is plain http: patient data would cross the network in clear"))
    status, headers, body = fetch(base + "/healthz")
    out.append(("http.healthz", PASS if status == 200 and b"alive" in body else FAIL, f"GET /healthz -> {status}"))
    missing = [h for h, v in REQUIRED_HEADERS.items() if v.lower() not in headers.get(h, "").lower()]
    out.append(("headers.proxy_set", PASS if not missing else FAIL,
                "the four proxy headers are present" if not missing else "missing or wrong on /healthz: " + ", ".join(missing) + " (set at the reverse proxy, docs/DEPLOYMENT_SECURITY_HEADERS.md)"))
    server = headers.get("server", "")
    out.append(("headers.server_banner", PASS if not any(c.isdigit() for c in server) else WARN, f"Server header: {server or '(none)'}"))
    status, headers, body = fetch(base + "/readyz")
    try:
        parsed = json.loads(body or b"{}")
    except ValueError:
        parsed = {}
    if status == 200 and parsed.get("status") == "ready":
        out.append(("http.readyz", PASS, "GET /readyz -> 200 ready"))
    else:
        out.append(("http.readyz", FAIL, f"GET /readyz -> {status}; reason class: {parsed.get('reason', parsed.get('status', 'unreadable'))}"))
    miss = [h for h, v in REQUIRED_HEADERS.items() if v.lower() not in headers.get(h, "").lower()]
    out.append(("headers.on_readyz", PASS if not miss else FAIL, "the four headers are on /readyz too" if not miss else "missing on /readyz: " + ", ".join(miss)))
    status, headers, body = fetch(base + "/auth/me")
    leak = any(k in body.decode("utf-8", "replace").lower() for k in ("traceback", "psycopg", "postgres", "sql"))
    out.append(("auth.unauthenticated_me", PASS if status == 401 and not leak else FAIL, f"GET /auth/me with no cookie -> {status}" + (" (the body leaks internals)" if leak else "")))
    for path in ("/docs", "/redoc", "/openapi.json"):
        status, _h, _b = fetch(base + path)
        out.append((f"surface.{path.strip('/')}", PASS if status in (404, 401, 403) else FAIL, f"GET {path} -> {status} (the documentation routes must not be mounted)"))
    return out


def database_checks(dsn: str) -> List[Tuple[str, str, str]]:
    import psycopg

    from clinical import migrate

    out: List[Tuple[str, str, str]] = []
    with psycopg.connect(dsn, connect_timeout=15, autocommit=False, prepare_threshold=None) as conn:
        conn.read_only = True
        state = migrate.inspect_state(conn)
        out.append(("db.migrations_verdict", PASS if state.ok else FAIL,
                    f"migration verdict {'OK' if state.ok else state.reason}; pending {list(state.pending) or 'none'}"))
        tenant_tables = [r[0] for r in conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attname = 'org_id' AND NOT a.attisdropped").fetchall()]
        no_rls = [r[0] for r in conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = ANY(%s) AND NOT c.relrowsecurity",
            (tenant_tables,)).fetchall()]
        out.append(("db.rls_on_tenant_tables", PASS if tenant_tables and not no_rls else FAIL,
                    f"{len(tenant_tables)} organisation-scoped tables; without row-level security: {no_rls or 'none'}"))
        temp = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_database d, aclexplode(COALESCE(d.datacl, acldefault('d', d.datdba))) a "
            "WHERE d.datname = current_database() AND a.grantee = 0 AND a.privilege_type = 'TEMPORARY')").fetchone()[0]
        out.append(("db.public_temporary_revoked", PASS if not temp else FAIL, "PUBLIC does not hold TEMPORARY" if not temp else "PUBLIC still holds TEMPORARY on the database (migration 0010's post-condition)"))
        bad = conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname LIKE 'clinical\\_%' AND (rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb)").fetchall()
        out.append(("db.application_roles_unprivileged", PASS if not bad else FAIL, "no clinical_* role is superuser/BYPASSRLS/CREATEROLE/CREATEDB" if not bad else "privileged: " + ", ".join(r[0] for r in bad)))
        owns = conn.execute(
            "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname LIKE 'clinical\\_%' AND c.relkind = 'r'").fetchone()[0]
        out.append(("db.application_roles_own_nothing", PASS if owns == 0 else FAIL, f"tables owned by a clinical_* role: {owns}"))
        conn.rollback()
    return out


def main(argv: Optional[List[str]] = None, fetch: Fetch = http_fetch) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--dsn", help="optional: a read-only (or migration-role) DSN for the database part")
    ap.add_argument("--allow-http", action="store_true", help="a local scratch stack only")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        rows = http_checks(args.base_url, fetch, allow_http=args.allow_http)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"cannot reach the target ({type(exc).__name__}): check the URL, the proxy and the certificate\n")
        return 2
    if args.dsn:
        sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))
        try:
            rows += database_checks(args.dsn)
        except Exception as exc:  # noqa: BLE001
            rows.append(("db.connect", FAIL, f"the database part failed ({type(exc).__name__})"))
    if args.json:
        print(json.dumps([{"check": k, "status": s, "detail": d} for k, s, d in rows], indent=2))
    else:
        for k, s, d in rows:
            print(f"{s:<5} {k:<36} {d}")
        print("SUMMARY:", ", ".join(f"{s} {sum(1 for _k, x, _d in rows if x == s)}" for s in (PASS, WARN, FAIL)))
    return 1 if any(s == FAIL for _k, s, _d in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
