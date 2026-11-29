"""
clinical/tests/idn08_load_harness.py
────────────────────────────────────

OPT-IN benchmark for IDN-08 (route handlers run in FastAPI's thread pool instead of blocking the event loop). It is NOT a
pytest module (no `test_` prefix, never collected) and it is NEVER to be pointed at a real deployment: it DROPS the `public`
schema of the database it is given and floods the login route.

WHAT IT MEASURES (the same methodology before and after a change, so two runs are comparable):
  * `/healthz` latency (p50 / p99) sampled every 100 ms while N concurrent clients flood `POST /auth/login` with unknown
    accounts (the anonymous-flood path: one bcrypt verify at the production cost of 12 per request, no database lock);
  * login throughput under that flood;
  * login timing parity (single client, sequential): unknown account, wrong password, locked account, successful login:
    median and p95, and the spread of the three REFUSAL medians.

ACCEPTANCE THRESHOLDS (approved with IDN-08, option A; not to be weakened):
  /healthz p99 < 25 ms at 4 clients;  < 100 ms at 16 clients;  login throughput at 8 clients >= 2.5x the single-client rate;
  refusal medians within 20% of each other.

USAGE (throwaway database only; the server is started and stopped by this script):
    CLINICAL_TEST_DB_DISPOSABLE=1 python clinical/tests/idn08_load_harness.py \\
        --dsn postgresql://USER:PASSWORD@127.0.0.1:PORT/DBNAME [--duration 15] [--levels 0,1,4,8,16] [--port 8780]
Needs: a Python with the clinical requirements installed (fastapi, uvicorn, psycopg, bcrypt) and 4 or more CPU cores to
reproduce the published numbers; fewer cores lowers the throughput ratio, not the latency thresholds.
Exit status: 0 when every threshold holds, 1 otherwise (the numbers are printed either way).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

PASSWORD = "a good password"
USERS_PER_PATH = 30


def _seed(dsn: str) -> str:
    import psycopg

    from clinical.bootstrap import apply_schema, ensure_roles
    from clinical.data_access import BcryptHasher, DataAccess

    connection = psycopg.connect(dsn, autocommit=False)
    with connection.cursor() as cur:
        cur.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    ensure_roles(connection, app_password="load-app", retention_password="load-ret")
    apply_schema(connection)
    connection.commit()
    dao = DataAccess(connection, password_hasher=BcryptHasher())  # production cost
    org = dao.create_organisation("Load Org")
    uid = dao.create_user(org, "staff@load.test", PASSWORD)
    with connection.cursor() as cur:
        cur.execute(
            "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) "
            "VALUES (%s, %s, 'Administrator', %s, %s)",
            (uid, org, uid, datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)),
        )
    for prefix in ("wp", "ok", "lk"):
        for i in range(USERS_PER_PATH):
            dao.create_user(org, f"{prefix}{i}@load.test", PASSWORD)
    connection.commit()
    connection.close()
    return str(org)


def _login(base: str, org: str, email: str, password: str):
    body = json.dumps({"email": email, "org_id": org, "password": password}).encode()
    request = urllib.request.Request(base + "/auth/login", data=body, headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    try:
        urllib.request.urlopen(request, timeout=60).read()
        code = 200
    except urllib.error.HTTPError as error:
        error.read()
        code = error.code
    return code, (time.perf_counter() - started) * 1000


def _health(base: str):
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(base + "/healthz", timeout=60) as response:
            response.read()
            code = response.status
    except Exception:  # noqa: BLE001
        code = -1
    return code, (time.perf_counter() - started) * 1000


def _flood(base: str, org: str, clients: int, duration: float) -> dict:
    stop = time.time() + duration
    logins, health = [], []

    def flood():
        while time.time() < stop:
            logins.append(_login(base, org, f"{uuid.uuid4().hex}@nobody.test", "wrong password"))

    def probe():
        while time.time() < stop:
            health.append(_health(base))
            time.sleep(0.1)

    threads = [threading.Thread(target=flood) for _ in range(clients)] + [threading.Thread(target=probe)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    latencies = sorted(ms for code, ms in health if code == 200)
    pick = lambda q: latencies[min(len(latencies) - 1, int(q * len(latencies)))] if latencies else float("nan")  # noqa: E731
    return {
        "clients": clients,
        "health_samples": len(latencies),
        "health_p50_ms": round(pick(0.5), 1),
        "health_p99_ms": round(pick(0.99), 1),
        "logins_per_s": round(len(logins) / duration, 2),
        "server_errors": sum(1 for code, _ in logins if code >= 500) + sum(1 for code, _ in health if code != 200),
    }


def _parity(base: str, org: str) -> dict:
    paths = {
        "unknown_account": [
            _login(base, org, f"{uuid.uuid4().hex}@nobody.test", "wrong password") for _ in range(USERS_PER_PATH)
        ],
        "wrong_password": [_login(base, org, f"wp{i}@load.test", "wrong password") for i in range(USERS_PER_PATH)],
    }
    for i in range(USERS_PER_PATH):  # lock each account with five wrong attempts, then time the sixth
        for _ in range(5):
            _login(base, org, f"lk{i}@load.test", "wrong password")
    paths["locked_account"] = [_login(base, org, f"lk{i}@load.test", "wrong password") for i in range(USERS_PER_PATH)]
    paths["successful_login"] = [_login(base, org, f"ok{i}@load.test", PASSWORD) for i in range(USERS_PER_PATH)]
    out = {}
    for name, samples in paths.items():
        ms = sorted(m for _, m in samples)
        out[name] = {
            "codes": sorted({c for c, _ in samples}),
            "median_ms": round(statistics.median(ms), 1),
            "p95_ms": round(ms[int(0.95 * (len(ms) - 1))], 1),
        }
    refusal = [out[k]["median_ms"] for k in ("unknown_account", "wrong_password", "locked_account")]
    out["refusal_median_spread_pct"] = round((max(refusal) - min(refusal)) / min(refusal) * 100, 1)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dsn", required=True)
    parser.add_argument("--duration", type=float, default=15.0)
    parser.add_argument("--levels", default="0,1,4,8,16")
    parser.add_argument("--port", type=int, default=8780)
    args = parser.parse_args()
    if os.environ.get("CLINICAL_TEST_DB_DISPOSABLE") != "1":
        print(
            "refusing to run: this DROPS the public schema of the given database; set CLINICAL_TEST_DB_DISPOSABLE=1",
            file=sys.stderr,
        )
        return 2
    org = _seed(args.dsn)
    env = dict(os.environ, CLINICAL_DSN=args.dsn, CLINICAL_LOGIN_MAX_ATTEMPTS_PER_WINDOW="1000000")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "clinical.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(args.port),
            "--workers",
            "1",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{args.port}"
    try:
        for _ in range(60):
            if _health(base)[0] == 200:
                break
            time.sleep(0.5)
        levels = [int(x) for x in args.levels.split(",")]
        flood = {n: _flood(base, org, n, args.duration) for n in levels}
        parity = _parity(base, org)
    finally:
        server.terminate()
        server.wait(timeout=30)
    verdicts = {}
    if 4 in flood:
        verdicts["healthz_p99_below_25ms_at_4_clients"] = flood[4]["health_p99_ms"] < 25
    if 16 in flood:
        verdicts["healthz_p99_below_100ms_at_16_clients"] = flood[16]["health_p99_ms"] < 100
    if 1 in flood and 8 in flood:
        verdicts["throughput_at_8_clients_at_least_2.5x_single"] = (
            flood[8]["logins_per_s"] >= 2.5 * flood[1]["logins_per_s"]
        )
    verdicts["refusal_medians_within_20_percent"] = parity["refusal_median_spread_pct"] <= 20
    verdicts["no_server_errors"] = all(row["server_errors"] == 0 for row in flood.values())
    print(json.dumps({"flood": list(flood.values()), "parity": parity, "verdicts": verdicts}, indent=2))
    return 0 if all(verdicts.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
