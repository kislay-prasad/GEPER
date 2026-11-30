"""
CI-safe way to run the two tests that need the PostgreSQL SERVER'S OWN LOG (what the server logs when told to log every statement with its
parameters in full): `test_closure_data11_residual_risks.py::TestTheServerLogHoldsNoUsableToken` and the "server logging every statement" test of
`test_verify_data11_http_surface.py`. They read the log back to prove no usable session token ever reaches it.

A CI service container cannot hand a test its log file, so those tests used to skip (and a skip is a failure under CLINICAL_REQUIRE_DB). Now:

  1. `CLINICAL_TEST_PG_LOG` set (an operator pointing at the scratch server's log): the test runs as before, against that server.
  2. NOT set: `run_on_throwaway_instance(nodeid)` starts its OWN throw-away PostgreSQL (`initdb` into a temporary directory, a free local port,
     trust auth, logging to a file the test controls), runs exactly the same test node in a child pytest process against it, and asserts the child
     passed. Nothing is weakened: the child runs the unchanged test body, with the same statement logging, the same read-back and the same leak scan.
     It needs the PostgreSQL SERVER binaries (`initdb`, `pg_ctl`, `postgres`), which the GitHub `ubuntu-latest` runner image ships under
     /usr/lib/postgresql/*/bin and which this repository's scratch servers use.
  3. No server binaries and no log: the property cannot be checked here. The test SKIPS with a reason that begins `LOCAL-ONLY:`; the
     fail-not-skip guard in conftest.py lets exactly that prefix through (and nothing else), and docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md
     states that the property is then verified on the assessor's / developer's machine only.
"""

from __future__ import annotations

import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

LOCAL_ONLY_PREFIX = "LOCAL-ONLY:"


def _binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates = sorted(glob.glob(f"/usr/lib/postgresql/*/bin/{name}"), reverse=True)
    return candidates[0] if candidates else None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_on_throwaway_instance(nodeid: str) -> None:
    """Run test `nodeid` in a child pytest against a private PostgreSQL started here; assert it passed. Skips LOCAL-ONLY when impossible."""
    initdb, pg_ctl = _binary("initdb"), _binary("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip(
            f"{LOCAL_ONLY_PREFIX} no PostgreSQL server binaries (initdb / pg_ctl) on this machine and CLINICAL_TEST_PG_LOG is not set: "
            "the server-log property is verified on a machine that has them (docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md)"
        )
    if os.geteuid() == 0:
        pytest.skip(
            f"{LOCAL_ONLY_PREFIX} PostgreSQL refuses to run as root; run the suite as an unprivileged user or set CLINICAL_TEST_PG_LOG"
        )
    root = Path(tempfile.mkdtemp(prefix="clinical-pg-log-"))
    data, log, port = root / "data", root / "server.log", _free_port()
    try:
        subprocess.run(
            [initdb, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"],
            check=True,
            capture_output=True,
            timeout=120,
        )
        subprocess.run(
            [
                pg_ctl,
                "-D",
                str(data),
                "-l",
                str(log),
                "-w",
                "-o",
                f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories={root} -c fsync=off",
                "start",
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        try:
            psql_dsn = f"postgresql://postgres@127.0.0.1:{port}/postgres"
            import psycopg

            with psycopg.connect(psql_dsn, autocommit=True, connect_timeout=10) as c:
                c.execute("CREATE DATABASE agent_db")
            env = {k: v for k, v in os.environ.items() if k != "CLINICAL_TEST_BOUND_ROLES"}
            env.update(
                CLINICAL_TEST_DSN=f"postgresql://postgres@127.0.0.1:{port}/agent_db",
                CLINICAL_TEST_DB_DISPOSABLE="1",
                CLINICAL_REQUIRE_DB="1",
                CLINICAL_TEST_PG_LOG=str(log),
            )
            # The node id is relative to pytest's rootdir (the repository root). CI runs the suite with `working-directory: clinical`, so the child must
            # not inherit that cwd or it cannot find `clinical/tests/...` (first real CI run, 2026-11-30: "file or directory not found"): start it at the root.
            repo_root = Path(__file__).resolve().parents[2]
            child = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    "-p",
                    "no:cacheprovider",
                    "-q",
                    "--no-header",
                    "-W",
                    "ignore",
                    "--tb=short",
                    nodeid,
                ],
                env=env,
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=900,
            )
            assert child.returncode == 0, child.stdout[-3000:] + child.stderr[-1000:]
        finally:
            subprocess.run([pg_ctl, "-D", str(data), "-m", "immediate", "stop"], capture_output=True, timeout=60)
    finally:
        shutil.rmtree(root, ignore_errors=True)
