"""
scripts/pooler_checks/pgcat_harness.py
──────────────────────────────────────
OPT-IN: the repository's pooler checks (clinical/tests/rem_pooler_harness.py) run through PgCat, a different pooler from
PgBouncer. PgCat has no wildcard database, so this runs each check against one pre-created database per pool (`pc1`..`pc8`)
and restarts the PgCat container after re-creating a database (PgCat opens server connections to every configured database at
start-up; dropping one under it leaves dead connections: an artefact of the test, not of the migrations; the first attempt at this
check failed for exactly that reason).

Needs: a throwaway PostgreSQL, Docker, `ghcr.io/postgresml/pgcat:latest` (1.2.0 when measured) and three containers named
`pgcat_txn1` (transaction pool of ONE, port 6443), `pgcat_txn4` (pool of 4, port 6445) and `pgcat_sess` (session mode, port 6444),
each with pools pc1..pc8 (database pcN) pointing at the server as user postgres. Not run in CI.

    CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_TEST_DSN=postgresql://USER:PW@HOST:PORT/postgres \\
    PGCAT_PASSWORD=PW  python scripts/pooler_checks/pgcat_harness.py
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import traceback

import psycopg

from clinical.tests import rem_pooler_harness as h

ADMIN = os.environ["CLINICAL_TEST_DSN"]
PORTS = {"txn1": 6443, "txn4": 6445, "sess": 6444}
BASE = "postgresql://postgres:" + os.environ.get("PGCAT_PASSWORD", "") + "@127.0.0.1:{port}/postgres"
checks = [
    (
        "txn4",
        "PgCat transaction pool of 4: a runner refuses while another holds the lock",
        h.check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "txn4",
        "PgCat transaction pool of 4: 6 concurrent runners, each migration exactly once",
        h.check_concurrent_runners_apply_each_migration_once,
    ),
    ("txn4", "PgCat transaction pool of 4: the repeat run applies nothing", h.check_repeat_applies_nothing),
    (
        "txn1",
        "PgCat transaction pool of ONE: a runner refuses while another holds the lock",
        h.check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "txn1",
        "PgCat transaction pool of ONE: 6 concurrent runners, each migration exactly once",
        h.check_concurrent_runners_apply_each_migration_once,
    ),
    (
        "txn1",
        "PgCat transaction pool of ONE: the LEGACY session lock admits two runners (characterisation)",
        h.check_legacy_session_lock_lets_two_runners_in,
    ),
    (
        "sess",
        "PgCat session pool: a runner refuses while another holds the lock",
        h.check_refuses_while_another_runner_holds_the_lock,
    ),
    (
        "sess",
        "PgCat session pool: 6 concurrent runners, each migration exactly once",
        h.check_concurrent_runners_apply_each_migration_once,
    ),
]
rows = []
for i, (pool, label, fn) in enumerate(checks, start=1):
    name = f"pc{i}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    # PgCat opens server connections to every configured database at start-up; dropping a database under it leaves it holding
    # dead connections (an artefact of THIS test, not of the migrations). Restart the pooler after (re)creating the database.
    subprocess.run(["docker", "restart", f"pgcat_{pool}"], check=True, capture_output=True)
    time.sleep(2.5)
    try:
        ok, detail = fn(BASE.format(port=PORTS[pool]), name)
    except Exception:
        ok, detail = False, traceback.format_exc(limit=4)[-600:]
    rows.append({"check": label, "result": "PASS" if ok else "FAIL", "detail": str(detail)[:160]})
print(json.dumps(rows, indent=1))
