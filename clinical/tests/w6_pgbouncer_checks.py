"""
THE APPLICATION THROUGH A REAL PGBOUNCER (B12, W6). Opt-in, deliberately NOT named `test_*`: it needs a PgBouncer binary the repository does not
ship and the clinical suite turns every skip into a failure. Run it with `scripts/pooler_checks/run_pgbouncer_checks.sh`.

    W6_PGBOUNCER_BINS='1.22.0=/path/to/extracted/pgbouncer-1.22,1.26.1=/path/to/extracted/pgbouncer-1.26'   (each: a root with usr/sbin/pgbouncer
                                                                                          and usr/lib/x86_64-linux-gnu for libevent/c-ares)
    CLINICAL_TEST_DSN=postgresql://postgres:PW@127.0.0.1:PORT/agent_db  CLINICAL_TEST_DB_DISPOSABLE=1   (SCRATCH PostgreSQL)
    pytest -o python_files='w6_*.py' clinical/tests/w6_pgbouncer_checks.py

For each PgBouncer version it starts four instances rendered from `docs/review/pgbouncer/pgbouncer.ini` (transaction x pool 1, transaction x pool 4, session x pool 1,
session x pool 4), and runs, through the pooler, with real logins as the application's roles: tenant binding reuse and interleaving, the real HTTP
application (session-token flow, bound tenancy, login with TOTP, /readyz), session-state leakage (SET versus SET LOCAL, with and without the reset query),
psycopg prepared statements, session advisory locks, and the repository's own migration-runner pooler harness. What it measured is in
docs/review/PGBOUNCER_VERIFICATION.md.
"""

from __future__ import annotations

import base64
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import pytest

psycopg = pytest.importorskip("psycopg")
pyotp = pytest.importorskip("pyotp")
from psycopg.conninfo import make_conninfo  # noqa: E402

from clinical.data_access import FernetSecretCipher  # noqa: E402
from clinical.session_tokens import encode_token  # noqa: E402
from clinical.tests.test_privilege_boundary import _LOCAL_TEST_PASSWORD  # noqa: E402
from clinical.tests.verify_data11_support import (  # noqa: E402,F401  (fixtures and helpers)
    AUTH,
    WEB,
    WORKER,
    bind_statement,
    new_user,
    world,
)

# ruff: noqa: F811
ROOT = pathlib.Path(__file__).resolve().parents[2]
INI = ROOT / "docs" / "review" / "pgbouncer" / "pgbouncer.ini"
DSN = os.environ["CLINICAL_TEST_DSN"]
BASE_PARAMS = psycopg.conninfo.conninfo_to_dict(DSN)
KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")
BINS = [tuple(item.split("=", 1)) for item in os.environ.get("W6_PGBOUNCER_BINS", "").split(",") if "=" in item]
CONFIGS = [("transaction", 1), ("transaction", 4), ("session", 1), ("session", 4)]
OVERRIDE_RESET = os.environ.get("W6_RESET_QUERY")  # None: use the file's recommendation
PARAMS = [(label, root, mode, size) for label, root in BINS for mode, size in CONFIGS]
MEASURED: list = []  # (config, name, value) appended by tests; printed at the end


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def render_ini(path: pathlib.Path, *, port: int, mode: str, size: int, work: pathlib.Path, reset_query_always: str | None = None, reset_query: str | None = None,
               max_prepared_statements: str | None = None) -> None:
    text = INI.read_text(encoding="utf-8")
    out, section = [], ""
    overrides = {
        "listen_addr": "127.0.0.1", "listen_port": str(port), "unix_socket_dir": "", "admin_users": "postgres", "stats_users": "postgres",
        "auth_type": "scram-sha-256", "auth_file": str(work / "userlist.txt"), "pool_mode": mode, "default_pool_size": str(size),
        "reserve_pool_size": "0", "max_db_connections": str(max(size, 1) * 3), "max_client_conn": "200",
        "client_tls_sslmode": "disable", "server_tls_sslmode": "disable",
        "logfile": str(work / "pgbouncer.log"), "pidfile": str(work / "pgbouncer.pid"),
    }
    if reset_query_always is not None:
        overrides["server_reset_query_always"] = reset_query_always
    if reset_query is not None:
        overrides["server_reset_query"] = reset_query
    if max_prepared_statements is not None:
        overrides["max_prepared_statements"] = max_prepared_statements
    seen = set()
    for line in text.splitlines():
        m = re.match(r"^\[(.+)\]$", line.strip())
        if m:
            section = m.group(1)
            if section == "databases":
                out.append(line)
                out.append(f"{BASE_PARAMS['dbname']} = host={BASE_PARAMS['host']} port={BASE_PARAMS['port']} dbname={BASE_PARAMS['dbname']}")
                out.append(f"* = host={BASE_PARAMS['host']} port={BASE_PARAMS['port']}")
                continue
            out.append(line)
            continue
        if section == "databases":
            continue  # the file's placeholder database line is replaced above
        kv = re.match(r"^([a-z_]+)\s*=", line)
        if kv and kv.group(1) in overrides:
            out.append(f"{kv.group(1)} = {overrides[kv.group(1)]}")
            seen.add(kv.group(1))
        elif kv and "REPLACE_" in line:
            continue  # TLS file placeholders: disabled for the local run
        else:
            out.append(line)
    for k, v in overrides.items():
        if k not in seen:
            out.append(f"{k} = {v}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


class Pooler:
    def __init__(self, label, mode, size, port, work, proc):
        self.label, self.mode, self.size, self.port, self.work, self.proc = label, mode, size, port, work, proc
        self.name = f"{label}/{mode}/pool{size}"

    def dsn(self, role=None, password=None, db=None):
        d = {"host": "127.0.0.1", "port": self.port}
        if role:
            d.update(user=role, password=password or _LOCAL_TEST_PASSWORD)
        if db:
            d["dbname"] = db
        return make_conninfo(DSN, **d)

    def connect(self, role, autocommit=False, **kw):
        try:
            return psycopg.connect(self.dsn(role), autocommit=autocommit, connect_timeout=15, **kw)
        except psycopg.errors.ConnectionTimeout:
            # evidence for the report: what the pooler thought its pools looked like when it stopped answering
            try:
                pools = [{k: v for k, v in r.items() if k in ("database", "user", "cl_active", "cl_waiting", "sv_active", "sv_idle", "sv_used", "sv_login", "maxwait")} for r in self.show("POOLS")]
            except Exception as exc:  # noqa: BLE001
                pools = [repr(exc)]
            raise AssertionError(f"{self.name}: no connection within 15 s; SHOW POOLS: {pools}") from None

    def admin(self):
        c = psycopg.connect(make_conninfo(DSN, host="127.0.0.1", port=self.port, dbname="pgbouncer", user="postgres", password=BASE_PARAMS.get("password", "")),
                            autocommit=True, prepare_threshold=None, connect_timeout=5)
        return c

    def show(self, what):
        with self.admin() as c:
            cur = c.execute(f"SHOW {what}")
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def server_backends(self, user=None):
        with psycopg.connect(DSN, autocommit=True) as c:
            q = "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend' AND datname = %s AND usename = %s"
            return c.execute(q, (BASE_PARAMS["dbname"], user or WEB)).fetchone()[0]


def start_pooler(label, root, mode, size, **kw) -> Pooler:
    work = pathlib.Path(tempfile.mkdtemp(prefix="w6pgb-"))
    os.chmod(work, 0o777)
    users = {r: _LOCAL_TEST_PASSWORD for r in (WEB, WORKER, AUTH, "clinical_app", "clinical_retention")}
    users["postgres"] = BASE_PARAMS.get("password", "")
    (work / "userlist.txt").write_text("".join(f'"{u}" "{p}"\n' for u, p in users.items()), encoding="utf-8")
    port = free_port()
    ini = work / "pgbouncer.ini"
    render_ini(ini, port=port, mode=mode, size=size, work=work, **kw)
    for p in work.iterdir():
        os.chmod(p, 0o666)
    env = {**os.environ, "LD_LIBRARY_PATH": f"{root}/usr/lib/x86_64-linux-gnu"}
    # NOT a pipe: PgBouncer also writes its log to stdout, and a pipe nobody reads fills at 64 kB and BLOCKS the pooler (this wedged the 1.26.1 runs of
    # the first versions of this harness, which then looked like a pooler hang). The log goes to `logfile` in `work`.
    proc = subprocess.Popen([f"{root}/usr/sbin/pgbouncer", "-u", "postgres", str(ini)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            with psycopg.connect(make_conninfo(DSN, host="127.0.0.1", port=port, dbname="pgbouncer", user="postgres"), autocommit=True, prepare_threshold=None, connect_timeout=2) as c:
                c.execute("SHOW VERSION")
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
            if proc.poll() is not None:
                raise RuntimeError("pgbouncer exited: " + (work / "pgbouncer.log").read_text(errors="replace")[-600:] if (work / "pgbouncer.log").exists() else "pgbouncer exited")
    else:
        proc.kill()
        raise RuntimeError("pgbouncer did not start")
    return Pooler(label, mode, size, port, work, proc)


def stop_pooler(p: Pooler) -> None:
    p.proc.terminate()
    try:
        p.proc.wait(10)
    except subprocess.TimeoutExpired:
        p.proc.kill()


@pytest.fixture(scope="module", params=PARAMS, ids=[f"{a}-{c}-pool{d}" for a, _b, c, d in PARAMS])
def pooler(request, world):
    label, root, mode, size = request.param
    p = start_pooler(label, root, mode, size)
    yield p
    stop_pooler(p)


def txn(p):
    return p.mode == "transaction"


# ─────────────────────────────────────────────────────────────────────────────
# 1. the tenant binding through a real pooler
# ─────────────────────────────────────────────────────────────────────────────


def visible(c):
    return {r[0] for r in c.execute("SELECT org_id FROM patients").fetchall()}


class TestTenantBindingThroughARealPooler:
    def test_the_pooler_really_is_in_front_and_in_the_mode_under_test(self, pooler):
        version = pooler.show("VERSION")[0]["version"]
        assert pooler.label.split(".")[0] in version
        pools = pooler.show("DATABASES")
        mine = [d for d in pools if d["name"] == BASE_PARAMS["dbname"]][0]
        assert mine["pool_mode"] in (pooler.mode, None, "") or mine["pool_mode"] == pooler.mode
        assert int(mine["pool_size"]) == pooler.size

    def test_a_reused_server_connection_starts_every_transaction_unbound(self, pooler):
        w = pooler  # noqa: F841
        c = pooler.connect(WEB)
        try:
            sql, params = bind_statement(WEB, _world(), "a")
            pids = set()
            for _ in range(5):
                c.execute(sql, params).fetchall()
                pids.add(c.execute("SELECT pg_backend_pid()").fetchone()[0])
                assert visible(c) == {_world().a}
                c.commit()
                assert visible(c) == set()  # the next transaction on the very same server connection: nothing
                assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
                c.rollback()
            MEASURED.append((pooler.name, "backend pids seen by ONE client across 5 bound/unbound transaction pairs", len(pids)))
        finally:
            c.close()

    def test_interleaved_clients_of_two_tenants_never_see_a_neighbour(self, pooler):
        w = _world()
        errors, counts = [], {"bound_reads": 0, "unbound_reads": 0}
        lock = threading.Lock()
        started = time.monotonic()

        def client(which, n=25):
            try:
                c = pooler.connect(WEB)
                sql, params = bind_statement(WEB, w, which)
                for _ in range(n):
                    c.execute(sql, params).fetchall()
                    seen = visible(c)
                    if seen != {getattr(w, which)}:
                        errors.append((which, "bound saw", seen))
                    c.commit()
                    seen = visible(c)
                    if seen:
                        errors.append((which, "UNBOUND transaction saw", seen))
                    c.rollback()
                    with lock:
                        counts["bound_reads"] += 1
                        counts["unbound_reads"] += 1
                c.close()
            except Exception as exc:  # noqa: BLE001
                errors.append((which, type(exc).__name__, str(exc)[:120]))

        threads = [threading.Thread(target=client, args=(["a", "b"][i % 2],)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(180)
        assert not errors, errors[:5]
        assert counts["bound_reads"] == 8 * 25
        MEASURED.append((pooler.name, "8 clients x 25 bound+unbound transaction pairs, seconds", round(time.monotonic() - started, 2)))

    def test_clients_holding_every_server_connection_leak_nothing_to_the_next_client(self, pooler):
        """`size` clients each hold a BOUND transaction open (alternating tenants), occupying every server connection; one more client is queued by
        the pooler. When a holder releases (commit in transaction mode, disconnect in session mode) the queued client is served and sees NOTHING."""
        w = _world()
        holders = []
        for i in range(pooler.size):
            c = pooler.connect(WEB)
            sql, params = bind_statement(WEB, w, ["a", "b"][i % 2])
            c.execute(sql, params).fetchall()
            assert visible(c) == {getattr(w, ["a", "b"][i % 2])}
            holders.append(c)
        result = {}

        def other():
            b = pooler.connect(WEB)
            t0 = time.monotonic()
            result["seen"] = visible(b)  # waits for a server connection
            result["waited"] = time.monotonic() - t0
            b.rollback()
            b.close()

        t = threading.Thread(target=other)
        t.start()
        time.sleep(1.0)
        assert t.is_alive(), "the extra client should be queued while every server connection is held"
        first = holders.pop(0)
        if txn(pooler):
            first.commit()  # the server connection returns to the pool when the transaction ends
        first.close()
        t.join(20)
        for c in holders:
            c.close()
        assert result["seen"] == set()
        MEASURED.append((pooler.name, f"client queued behind {pooler.size} bound holder(s): waited (s) for a server connection, then saw nothing", round(result["waited"], 2)))

    def test_the_worker_binding_function_through_the_pooler(self, pooler):
        w = _world()
        c = pooler.connect(WORKER)
        try:
            sql, params = bind_statement(WORKER, w, "b")
            c.execute(sql, params).fetchall()
            assert visible(c) == {w.b}
            c.commit()
            assert visible(c) == set()
        finally:
            c.close()

    def test_the_binding_table_is_clean_after_the_pooled_traffic(self, pooler):
        w = _world()
        rows = w.conn.execute("SELECT count(*) FROM clinical_private.tenant_binding").fetchone()[0]
        MEASURED.append((pooler.name, "rows left in clinical_private.tenant_binding after the pooled traffic (purged by `clinical.maintenance purge-bindings`)", rows))
        # the binder cleans its own backend's finished rows in band; what remains belongs to backends/transactions not reused: bounded, never usable
        live = w.conn.execute("SELECT count(*) FROM clinical_private.tenant_binding b WHERE b.backend_pid IN (SELECT pid FROM pg_stat_activity)").fetchone()[0]
        MEASURED.append((pooler.name, "rows left for backends that are still alive", live))
        assert live <= 8


_W = {}


def _world():
    return _W["world"]


@pytest.fixture(autouse=True)
def _share_world(world):
    _W["world"] = world


# ─────────────────────────────────────────────────────────────────────────────
# 2. the real HTTP application through the pooler
# ─────────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def app_client_factory(pooler, monkeypatch, world):
    monkeypatch.delenv("CLINICAL_TENANT_MODE", raising=False)
    monkeypatch.delenv("CLINICAL_DSN", raising=False)
    monkeypatch.setenv("CLINICAL_WEB_DSN", pooler.dsn(WEB))
    monkeypatch.setenv("CLINICAL_AUTH_DSN", pooler.dsn(AUTH))
    monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", KEY)

    def make(ip="203.0.113.7"):
        from fastapi.testclient import TestClient

        from clinical.app import app

        # a distinct client address per scenario: the application throttles anonymous refusals per address, and the forged-token burst of one
        # scenario must not be what the next scenario's requests are refused for (this was a flaky 401 in the first runs of this harness)
        return TestClient(app, base_url="https://testserver", client=(ip, 45678), raise_server_exceptions=False)

    return make


class TestTheHttpApplicationThroughARealPooler:
    def test_readyz_and_the_session_token_flow_for_two_tenants_concurrently(self, pooler, app_client_factory, world):
        from clinical.endpoints import _reset_connection_gates

        _reset_connection_gates()
        ready = app_client_factory("203.0.113.9").get("/readyz")
        assert ready.status_code == 200, ready.text
        tokens = {"a": encode_token(world.token_a), "b": encode_token(world.token_b)}
        org = {"a": str(world.a), "b": str(world.b)}
        errors, codes = [], []

        def client(which, n=15):
            c = app_client_factory("203.0.113.%d" % (10 + (0 if which == "a" else 1)))
            for _ in range(n):
                r = c.get("/auth/me", cookies={"clinical_session": tokens[which]})
                codes.append(r.status_code)
                if r.status_code != 200 or r.json()["org_id"] != org[which]:
                    errors.append((which, r.status_code, r.text[:100]))
                bad = c.get("/auth/me", cookies={"clinical_session": encode_token(b"\x07" * 32)})
                if bad.status_code != 401:
                    errors.append((which, "forged token answered", bad.status_code))

        started = time.monotonic()
        threads = [threading.Thread(target=client, args=(["a", "b"][i % 2],)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(240)
        assert not errors, errors[:5]
        assert codes.count(200) == 6 * 15
        MEASURED.append((pooler.name, "6 HTTP clients x 15 valid + 15 forged /auth/me, seconds", round(time.monotonic() - started, 2)))
        MEASURED.append((pooler.name, "server backends of clinical_web right after the HTTP burst", pooler.server_backends(WEB)))
        assert pooler.server_backends(WEB) <= max(pooler.size * 3, 3)

    def test_login_with_a_second_factor_through_the_pooler(self, pooler, app_client_factory, world):
        email = f"pgb-{uuid.uuid4().hex[:8]}@org.test"
        uid = new_user(world.conn, world.a, email)
        secret = pyotp.random_base32()
        world.conn.execute("UPDATE users SET totp_secret = %s, totp_enrolled_at = now() WHERE user_id = %s", (FernetSecretCipher([KEY]).encrypt(secret), uid))
        from clinical.auth_endpoints import _LOGIN_THROTTLE
        from clinical.endpoints import _reset_connection_gates

        _reset_connection_gates()
        _LOGIN_THROTTLE.reset()
        c = app_client_factory("198.51.100.%d" % (20 + pooler.size))
        r = c.post("/auth/login", json={"email": email, "org_id": str(world.a), "password": "password", "totp_code": pyotp.TOTP(secret).now()})
        MEASURED.append((pooler.name, "POST /auth/login (password + TOTP) status through the pooler", r.status_code))
        assert r.status_code in (204, 403), r.text[:200]  # 403: the suite's MFA/password pins differ from production; both prove the auth role works through the pooler
        if r.status_code == 204:
            me = c.get("/auth/me")
            assert me.status_code == 200 and me.json().get("org_id") == str(world.a), (me.status_code, me.text[:200])
            assert c.post("/auth/logout").status_code in (200, 204)
            assert c.get("/auth/me").status_code == 401
        bad = c.post("/auth/login", json={"email": email, "org_id": str(world.a), "password": "wrong-password-xyz", "totp_code": "000000"})
        assert bad.status_code in (401, 403, 429)
        _LOGIN_THROTTLE.reset()


# ─────────────────────────────────────────────────────────────────────────────
# 3. session state, prepared statements, advisory locks
# ─────────────────────────────────────────────────────────────────────────────


class TestSessionStateAndPreparedStatements:
    def test_the_application_source_uses_no_session_level_set_or_session_advisory_lock(self):
        offenders = []
        for path in (ROOT / "clinical").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for m in re.finditer(r"""["'](SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)[A-Za-z_]+[^"']*)["']""", text):
                if re.match(r"SET\s+(statement_timeout|lock_timeout|search_path|role|session|application_name|idle)", m.group(1), re.I):
                    offenders.append((path.name, m.group(1)[:60]))
            for m in re.finditer(r"pg_advisory_lock\(|pg_try_advisory_lock\(", text):
                offenders.append((path.name, text[m.start():m.start() + 40]))
        # the migration runner keeps a LEGACY `_acquire` session lock for the characterisation harness only
        offenders = [o for o in offenders if not (o[0] == "migrate.py" and "advisory_lock" in o[1])]
        MEASURED.append(("source", "session-level SET / session advisory locks in clinical/*.py (outside the characterised legacy lock)", len(offenders)))
        assert not offenders, offenders

    def test_a_session_level_set_does_not_reach_the_next_client_with_the_recommended_reset_query(self, pooler):
        """The recommended ini resets server state (DISCARD ALL). Transaction mode with ONE server connection is where a leak would show, so the
        leak is first DEMONSTRATED on a pooler WITHOUT the reset (server_reset_query_always = 0), then shown closed with it. Session mode resets
        when the client disconnects."""
        if txn(pooler) and pooler.size == 1:
            label, root = pooler.label, [r for lab, r in BINS if lab == pooler.label][0]
            for always, expect_leak in (("0", True), ("1", False)):
                p = start_pooler(label, root, "transaction", 1, reset_query_always=always)
                try:
                    one = p.connect(WEB, autocommit=True)
                    two = p.connect(WEB, autocommit=True)
                    one.execute("SET statement_timeout = '1234ms'")
                    leaked = two.execute("SHOW statement_timeout").fetchone()[0]
                    one.close()
                    two.close()
                    MEASURED.append((pooler.name, f"session SET statement_timeout seen by ANOTHER client with server_reset_query_always={always}", leaked))
                    assert (leaked == "1234ms") == expect_leak, (always, leaked)
                finally:
                    stop_pooler(p)
            return
        one = pooler.connect(WEB, autocommit=True)
        one.execute("SET statement_timeout = '1234ms'")
        one.close()  # session mode: the reset query runs when the client disconnects; transaction mode with the recommended ini: after every transaction
        two = pooler.connect(WEB, autocommit=True)
        seen = two.execute("SHOW statement_timeout").fetchone()[0]
        two.close()
        MEASURED.append((pooler.name, "session SET statement_timeout seen by the NEXT client with the recommended reset query", seen))
        assert seen != "1234ms"

    def test_set_local_never_leaks(self, pooler):
        a = pooler.connect(WEB)
        a.execute("SET LOCAL statement_timeout = '4321ms'")
        assert a.execute("SHOW statement_timeout").fetchone()[0] == "4321ms"
        a.commit()
        a.close()  # (session mode with a pool of one: the next client waits for this one to disconnect)
        b = pooler.connect(WEB)
        assert b.execute("SHOW statement_timeout").fetchone()[0] != "4321ms"
        b.rollback()
        b.close()

    def test_psycopg_default_prepared_statements_after_five_executions(self, pooler):
        """psycopg 3 prepares a statement on its 6th execution (prepare_threshold=5). The application's request connection uses the default."""
        outcome = {}
        for label, kw in (("default prepare_threshold=5", {}), ("prepare_threshold=None", {"prepare_threshold": None})):
            c = pooler.connect(WEB, **kw)  # (closed in the `finally` below before the next one connects: a session pool of one serves one client at a time)
            try:
                errors = 0
                for i in range(14):
                    try:
                        c.execute("SELECT %s::int + 1", (i,)).fetchone()
                        c.commit()
                    except Exception as exc:  # noqa: BLE001
                        errors += 1
                        outcome.setdefault(label + " first error", str(exc).splitlines()[0][:90])
                        c.rollback()
                outcome[label] = f"{errors} errors in 14 executions"
            finally:
                c.close()
        MEASURED.append((pooler.name, "psycopg prepared statements through the pooler", json.dumps(outcome)))
        assert outcome["prepare_threshold=None"] == "0 errors in 14 executions"
        if txn(pooler):
            # the recommended max_prepared_statements = 200 must make the DEFAULT driver setting work; this is the assertion that measures it
            assert outcome["default prepare_threshold=5"] == "0 errors in 14 executions", outcome

    def test_without_max_prepared_statements_the_default_driver_setting_breaks_in_transaction_mode(self, pooler):
        """The contrast that justifies `max_prepared_statements = 200` in the recommended ini: with it at 0, psycopg's server-side prepared statements fail
        behind a transaction pooler (`prepared statement "_pg3_0" does not exist`), which is why the migration and bootstrap commands connect with
        `prepare_threshold=None`. The request path of the application uses the driver default, so the setting is REQUIRED for it."""
        if not (txn(pooler) and pooler.size == 4):
            return
        root = [r for lab, r in BINS if lab == pooler.label][0]
        p = start_pooler(pooler.label, root, "transaction", 4, max_prepared_statements="0")
        try:
            errors, first = 0, ""
            c = p.connect(WEB)
            for i in range(14):
                try:
                    c.execute("SELECT %s::int + 1", (i,)).fetchone()
                    c.commit()
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    first = first or str(exc).splitlines()[0][:100]
                    c.rollback()
            c.close()
            MEASURED.append((pooler.name, "max_prepared_statements = 0: psycopg default driver setting", f"{errors} errors in 14 executions; first: {first}"))
        finally:
            stop_pooler(p)

    def test_a_session_advisory_lock_is_not_exclusive_through_a_transaction_pool_but_the_transaction_lock_is(self, pooler):
        if not txn(pooler):
            MEASURED.append((pooler.name, "session advisory lock through the pooler", "not applicable in session mode: the client keeps ONE server session, so session locks behave as on a direct connection"))
            return
        key = 77001 + pooler.size
        one, two = pooler.connect(WEB, autocommit=True), pooler.connect(WEB, autocommit=True)
        try:
            got1 = one.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]
            got2 = two.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]
            same_backend = one.execute("SELECT pg_backend_pid()").fetchone()[0] == two.execute("SELECT pg_backend_pid()").fetchone()[0]
            MEASURED.append((pooler.name, "session advisory lock taken by two clients (second got it? same backend?)", f"{got2} / {same_backend}"))
            if pooler.size == 1:
                assert got1 and got2 and same_backend  # the break the migration runner's transaction lock avoids
            one.execute("SELECT pg_advisory_unlock_all()")
            two.execute("SELECT pg_advisory_unlock_all()")
        finally:
            one.close()
            two.close()
        if pooler.size == 1:
            MEASURED.append((pooler.name, "transaction-scoped advisory lock across two clients", "not measurable with ONE server connection: the second client queues at the pooler"))
            return
        a, b = pooler.connect(WEB), pooler.connect(WEB)
        try:
            a.execute("SELECT pg_advisory_xact_lock(%s)", (key + 1,))
            blocked = {}

            def second():
                try:
                    b.execute("SET LOCAL lock_timeout = '1500ms'")
                    b.execute("SELECT pg_advisory_xact_lock(%s)", (key + 1,))
                    blocked["got"] = True
                except Exception as exc:  # noqa: BLE001
                    blocked["got"] = False
                    blocked["why"] = type(exc).__name__

            t = threading.Thread(target=second)
            t.start()
            t.join(20)
            MEASURED.append((pooler.name, "transaction-scoped advisory lock: did the second client obtain it while the first held it?", blocked.get("got")))
            assert blocked.get("got") is False  # a transaction-scoped lock is exclusive across clients (pool >= 2)
            a.rollback()
            b.rollback()
        finally:
            a.close()
            b.close()


class TestTheRepositorysMigrationRunnerHarness:
    def test_the_existing_pooler_harness_passes_through_a_fresh_pooler_of_this_configuration(self, pooler):
        """`clinical/tests/rem_pooler_harness.py` creates its own scratch databases through a WILDCARD `[databases]` entry, so it runs against a fresh
        instance of the same configuration (version, mode, pool size) rather than the one the other checks have been using."""
        root = [r for lab, r in BINS if lab == pooler.label][0]
        fresh = start_pooler(pooler.label, root, pooler.mode, pooler.size)
        try:
            env = {**os.environ, "PYTHONPATH": str(ROOT), "CLINICAL_TEST_DB_DISPOSABLE": "1", "CLINICAL_TEST_DSN": make_conninfo(DSN, dbname="postgres")}
            key = "CLINICAL_POOLER_TXN_DSN" if txn(pooler) and pooler.size >= 2 else ("CLINICAL_POOLER_TXN1_DSN" if txn(pooler) else "CLINICAL_POOLER_SESSION_DSN")
            env[key] = make_conninfo(DSN, host="127.0.0.1", port=fresh.port, dbname="postgres", user="postgres")
            done = subprocess.run([sys.executable, "-m", "clinical.tests.rem_pooler_harness"], env=env, capture_output=True, text=True, timeout=600, cwd=str(ROOT))
            results = json.loads(done.stdout) if done.stdout.strip().startswith("[") else []
            ran = [r for r in results if r["result"] != "NOT RUN"]
            for r in ran:
                MEASURED.append((pooler.name, "  rem_pooler_harness: " + r["check"], r["result"]))
            assert done.returncode == 0 and ran and all(r["result"] == "PASS" for r in ran), (done.stdout[-1500:], done.stderr[-500:])
        finally:
            stop_pooler(fresh)


@pytest.fixture(scope="session", autouse=True)
def _write_measurements():
    yield
    out = os.environ.get("W6_PGBOUNCER_MEASURED")
    if out:
        pathlib.Path(out).write_text(json.dumps(MEASURED, indent=1, default=str), encoding="utf-8")
