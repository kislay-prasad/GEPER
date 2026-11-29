"""
geper/api/service_health.py
───────────────────────────
What the three processing services (the interpretation API, the submission worker, the exception retry worker) share for
being run as supervised processes: a check of their configuration before they take any work, a heartbeat the supervisor
can read, and a stop signal that lets a worker finish what it is doing.

CONFIGURATION CHECK. `validate(role)` returns the problems found, as `(code, message)` pairs, and nothing else: no
secrets, no DSN, no key. The worker entry points refuse to start (exit 1) on any problem; the API refuses at startup and
reports the CODES ONLY on `/readyz`. Nothing here weakens a security check: the VCF root must be a real, readable,
non-world-writable directory (the storage policy of docs/VCF_STORAGE.md) and there is no switch that turns that off.

HEARTBEAT. A worker that has crashed is restarted by the supervisor; a worker that is alive but has stopped looping is
what a heartbeat catches. Each worker rewrites a small file (`GEPER_HEARTBEAT_FILE`, default under /tmp) on every pass of
its loop, and `python -m api.service_health heartbeat <role>` exits non-zero when that file is missing or older than
`--max-age` (default: the retry worker 300 s, the submission worker one full engine timeout plus 300 s, because it
does not loop while an engine run is in progress).

STOP. `install_stop_handlers(worker)` turns SIGTERM / SIGINT into `worker.request_stop()`: the worker finishes the job it
is on and does not start another. A job still running when the supervisor's grace period ends is killed; its row is left
`running`, is marked `interrupted` by the next start, and is completed only if its clinical record had already been
written (nothing partial is ever published: the record is written in one transaction after the run finishes).
"""

from __future__ import annotations

import argparse
import os
import signal
import sqlite3
import stat
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .vcf_paths import VcfPathError, vcf_root_from_env

ROLES = ("api", "submission_worker", "retry_worker")
HEARTBEAT_ENV = "GEPER_HEARTBEAT_FILE"
POLL_INTERVAL_ENV = "GEPER_WORKER_POLL_INTERVAL"

Problem = Tuple[str, str]  # (stable code, human message with no secret in it)

# JOB-11: what both workers pass to `psycopg.connect` besides the DSN. `connect_timeout` bounds only the connection attempt; once
# connected, a query on a connection whose peer silently disappeared (a firewall that drops idle flows, a failed-over database)
# blocked the worker for as long as the kernel's default allows (hours), and the heartbeat watchdog then only marks the container
# unhealthy. TCP keepalives make the operating system notice the dead peer: after 30 s idle it probes every 10 s and gives up after
# 3 misses, so a wedged read fails within about a minute and the worker's existing exit-and-restart path takes over. These are
# libpq's own connection parameters, they change nothing about what the worker asks the database, and a server-side
# `statement_timeout` (a value that depends on the slowest legitimate query) is deliberately NOT set here.
CLINICAL_CONNECT_KWARGS = {
    "connect_timeout": 10,
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}


def _store_path() -> Path:
    configured = os.getenv("GEPER_SUBMISSION_STORE_PATH")
    return Path(configured) if configured else Path(__file__).parent / ".submissions.db"


def _check_vcf_root() -> List[Problem]:
    try:
        root = vcf_root_from_env()
    except VcfPathError as exc:
        return [("vcf_root_not_configured", f"GEPER_VCF_ROOT must name an existing directory ({exc.code}).")]
    problems: List[Problem] = []
    if not os.access(root, os.R_OK | os.X_OK):
        problems.append(("vcf_root_not_readable", "GEPER_VCF_ROOT is not readable by this process."))
    if os.name == "posix" and root.stat().st_mode & stat.S_IWOTH:
        problems.append(
            (
                "vcf_root_world_writable",
                "GEPER_VCF_ROOT is writable by everyone: anyone who can write there chooses what the engine reads. "
                "Only the platform may write under it.",
            )
        )
    return problems


def _check_store() -> List[Problem]:
    store = _store_path()
    parent = store.parent
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        return [("store_dir_not_writable", "The directory for GEPER_SUBMISSION_STORE_PATH is missing or not writable.")]
    if store.exists():
        # A store that exists must open and answer. Read-only, so a probe never creates or changes anything. (A store
        # that does not exist yet is fine: the first use creates it.)
        try:
            with closing(sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True, timeout=5)) as conn:
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.Error:
            return [("store_unreadable", "The submission store exists but cannot be opened as a SQLite database.")]
    return []


# OPS-N01: the clinical-database credential can be delivered as a FILE (a Compose / Docker secret under /run/secrets) instead of a
# plain environment variable, which `docker inspect` shows. Same contract as clinical/docker-entrypoint.sh, for the two variables
# the workers read: the file's contents (trailing newlines stripped) become the variable; both set, an unreadable file or an empty
# one is a refusal; only these names are ever followed; the value is never reported.
SECRET_FILE_VARIABLES = ("CLINICAL_WORKER_DSN", "CLINICAL_DSN")


def load_secret_files(environ=None) -> List[Problem]:
    """Read `NAME_FILE` into `NAME` for the listed variables. Returns the problems found (none carries a value)."""
    env = os.environ if environ is None else environ
    problems: List[Problem] = []
    for name in SECRET_FILE_VARIABLES:
        file_var = f"{name}_FILE"
        path = env.get(file_var, "")
        if not path:
            continue
        if env.get(name):
            problems.append(("secret_file_conflict", f"both {name} and {file_var} are set; set exactly one."))
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                value = fh.read().rstrip("\r\n")
        except PermissionError:
            # VF-16: the containers run as an unprivileged uid with every capability dropped, so a secret file that belongs to another
            # uid is unreadable even when its mode is 0600. Name the uid (never the file's content) so the fix is obvious.
            uid = os.getuid() if hasattr(os, "getuid") else "?"
            problems.append(
                (
                    "secret_file_unreadable",
                    f"{file_var} points at a file that is missing or unreadable: permission denied for uid {uid}. "
                    f"Give the secret file to that uid (chown {uid} <file>) or set GEPER_UID/GEPER_GID to its owner "
                    "(docs/PROCESSING_DEPLOYMENT.md, 'Container user, filesystem and mounts').",
                )
            )
            continue
        except (OSError, UnicodeDecodeError):
            problems.append(("secret_file_unreadable", f"{file_var} points at a file that is missing or unreadable."))
            continue
        if not value.strip():
            problems.append(("secret_file_empty", f"the file named by {file_var} is empty."))
            continue
        env[name] = value
        del env[file_var]
    return problems


def _check_clinical_dsn() -> List[Problem]:
    # DATA-11 cutover: the workers connect as `clinical_worker` through CLINICAL_WORKER_DSN (CLINICAL_DSN only in the explicit
    # legacy tenant mode); the shared DSN is not accepted in its place.
    from clinical import tenancy

    if not (tenancy.dsn_for("worker") or "").strip():
        return [
            (
                "clinical_dsn_missing",
                f"{tenancy.dsn_env_name('worker')} is not set (the clinical database both workers write to).",
            )
        ]
    return []


def _check_engine_and_output() -> List[Problem]:
    from .submission_worker import _DEFAULT_GEPER_MAIN_PATH, _DEFAULT_OUTPUT_ROOT

    problems: List[Problem] = []
    engine = os.getenv("BIJ_AI_CLI_PATH", _DEFAULT_GEPER_MAIN_PATH)
    if not Path(engine).is_file():
        problems.append(("engine_not_found", "BIJ_AI_CLI_PATH (or the default geper/main.py) is not a file."))
    elif "tests" in Path(engine).resolve().parts and (
        os.getenv("GEPER_ALLOW_STANDIN_ENGINE") or ""
    ).strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        # OPS-N08: the test stand-in engine writes a VALID-looking results document with gene "STANDIN". Pointing the worker at it
        # in a real deployment would produce plausible, empty "interpretations". Refused unless this is explicitly a smoke test.
        problems.append(
            (
                "standin_engine_refused",
                "BIJ_AI_CLI_PATH points into a tests directory (the stand-in engine, which fabricates a placeholder result). "
                "Set GEPER_ALLOW_STANDIN_ENGINE=1 only for a smoke test.",
            )
        )
    output_root = Path(os.getenv("GEPER_SUBMISSION_OUTPUT_ROOT", _DEFAULT_OUTPUT_ROOT))
    try:
        output_root.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if not output_root.is_dir() or not os.access(output_root, os.W_OK | os.X_OK):
        problems.append(("output_root_not_writable", "GEPER_SUBMISSION_OUTPUT_ROOT is missing or not writable."))
    return problems


def validate(role: str) -> List[Problem]:
    """Every configuration problem that would stop `role` from doing its job safely. Empty list = fit to start."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    problems: List[Problem] = []
    if role in ("api", "submission_worker"):
        problems += _check_vcf_root()
    problems += _check_store()
    if role in ("submission_worker", "retry_worker"):
        problems += load_secret_files()  # OPS-N01: CLINICAL_WORKER_DSN_FILE -> CLINICAL_WORKER_DSN, before the DSN is checked
        problems += _check_clinical_dsn()
    if role == "submission_worker":
        problems += _check_engine_and_output()
    return problems


def require_valid(role: str) -> None:
    """Worker entry points: print every problem and exit 1, before the process takes any work."""
    problems = validate(role)
    if problems:
        for code, message in problems:
            sys.stderr.write(f"ERROR: refusing to start ({role}) -- {code}: {message}\n")
        sys.exit(1)


# ── heartbeat ────────────────────────────────────────────────────────────────


def heartbeat_path(role: str) -> Path:
    return Path(os.getenv(HEARTBEAT_ENV) or f"/tmp/geper-{role}.heartbeat")  # noqa: S108 -- a per-container tmpfs file


def make_heartbeat(role: str) -> Callable[[], None]:
    """A callable that records 'alive now'. Failure to write is never allowed to stop the worker."""
    path = heartbeat_path(role)
    last_store_write = [0.0]

    def beat() -> None:
        try:
            path.write_text(repr(time.time()), encoding="utf-8")
        except OSError:
            pass
        # JOB-11: the file above is readable only inside this container; the API (another container) reads the same beat from
        # the shared submission store. At most one write per STORE_BEAT_MIN_INTERVAL, and never allowed to stop the worker.
        now = time.monotonic()
        if now - last_store_write[0] >= STORE_BEAT_MIN_INTERVAL:
            last_store_write[0] = now
            record_store_heartbeat(role)

    return beat


def default_max_age(role: str) -> float:
    if role == "submission_worker":
        from .submission_worker import INTERPRETATION_TIMEOUT_SECONDS

        return INTERPRETATION_TIMEOUT_SECONDS + 300.0
    return 300.0


def heartbeat_age(role: str) -> Optional[float]:
    """Seconds since the last beat, or None if there has never been one."""
    try:
        return max(0.0, time.time() - float(heartbeat_path(role).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


WATCHDOG_ENV = "GEPER_WORKER_WATCHDOG"


def watchdog_enabled() -> bool:
    return (os.getenv(WATCHDOG_ENV) or "").strip().lower() in {"1", "true", "yes", "on"}


def watchdog_should_exit(age: Optional[float], max_age: float, seconds_since_start: float) -> bool:
    """
    OPS-N06. True when the worker's main loop has stopped beating for longer than `max_age`. A heartbeat that has NEVER been
    written counts only after the same allowance has passed since the watchdog started (start-up, a long first job).
    """
    if age is None:
        return seconds_since_start > max_age
    return age > max_age


def start_watchdog(
    role: str,
    *,
    max_age: Optional[float] = None,
    check_every: float = 30.0,
    exit_fn: Callable[[int], None] = os._exit,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
):
    """
    OPS-N06. Under plain Docker Compose a failing HEALTHCHECK only marks a container `unhealthy`; `restart: unless-stopped` reacts
    to EXIT, never to health, so a worker wedged in a database call stayed wedged and nothing said so. With
    `GEPER_WORKER_WATCHDOG=1` a daemon thread watches the worker's own heartbeat and, when the main loop has been silent longer than
    the role's allowed age (for the submission worker: the engine timeout + 300 s, so a legitimate long run never trips it), logs and
    exits with status 1 so `restart:` takes over. The interrupted job is recovered by the existing stale-claim / interrupted-row
    reconciliation (WRK-07). OFF by default: killing a process is a deployment choice. Returns the thread (None when disabled).
    """
    if not watchdog_enabled():
        return None
    import logging
    import threading

    limit = max_age if max_age is not None else default_max_age(role)
    started = monotonic()

    def watch() -> None:
        while True:
            sleep_fn(check_every)
            if watchdog_should_exit(heartbeat_age(role), limit, monotonic() - started):
                logging.getLogger(__name__).critical(
                    "%s main loop has not beaten for more than %.0f s; exiting so the supervisor restarts it.",
                    role,
                    limit,
                )
                exit_fn(1)
                return

    thread = threading.Thread(target=watch, name=f"{role}-watchdog", daemon=True)
    thread.start()
    return thread


def poll_interval(default: int) -> int:
    try:
        value = int(os.getenv(POLL_INTERVAL_ENV, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


# ── queue and worker visibility (JOB-11) ───────────────────────────────────────
#
# `/readyz` used to be configuration only: with no worker running it said "ready", the API kept answering 202, and rows sat
# `queued` with nothing reporting their age. The workers now record a heartbeat in the SHARED submission store (the only state the
# API container and the worker container have in common), and readiness reads it together with the age of the oldest queued row and
# the free space of the volumes. Everything an unauthenticated caller sees is a stable CODE; the numbers (depth, ages) are available
# only to an operator, through `python -m api.service_health queue-status`, which prints no row, id, path or organisation.

STORE_BEAT_MIN_INTERVAL = 15.0
QUEUE_MAX_AGE_ENV = "GEPER_QUEUE_MAX_AGE_SECONDS"
QUEUE_GRACE_ENV = "GEPER_QUEUE_WORKER_GRACE_SECONDS"
MIN_FREE_BYTES_ENV = "GEPER_MIN_FREE_BYTES"
_DEFAULT_QUEUE_MAX_AGE = 4 * 3600.0  # operational: a job may legitimately wait behind others; 0 turns the age check off
_DEFAULT_QUEUE_GRACE = 120.0  # a freshly queued row is not yet evidence of a missing worker
_DEFAULT_MIN_FREE_BYTES = 256 * 1024 * 1024  # operational; 0 turns the disk check off


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value >= 0 else default


def record_store_heartbeat(role: str, *, now: Optional[float] = None) -> bool:
    """Upsert this role's last-seen time in the submission store. True if written; False (and silent) when it could not be."""
    try:
        with closing(sqlite3.connect(_store_path(), timeout=2)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS worker_heartbeats (role TEXT PRIMARY KEY, beat_at REAL NOT NULL, pid INTEGER)"
            )
            conn.execute(
                "INSERT INTO worker_heartbeats (role, beat_at, pid) VALUES (?, ?, ?) "
                "ON CONFLICT(role) DO UPDATE SET beat_at = excluded.beat_at, pid = excluded.pid",
                (role, time.time() if now is None else now, os.getpid()),
            )
        return True
    except (sqlite3.Error, OSError):
        return False


def _parse_utc(text: str) -> Optional[float]:
    from datetime import datetime, timezone

    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def queue_status(*, now: Optional[float] = None) -> dict:
    """
    Operator view of the processing queue, read-only: `{"queued": n, "oldest_queued_age_seconds": x|None,
    "worker_heartbeat_age_seconds": x|None, "store": "ok"|"absent"|"unreadable"}`. Numbers only, no row content.
    """
    store = _store_path()
    moment = time.time() if now is None else now
    result: dict = {
        "queued": 0,
        "oldest_queued_age_seconds": None,
        "worker_heartbeat_age_seconds": None,
        "store": "absent",
    }
    if not store.exists():
        return result
    try:
        with closing(sqlite3.connect(f"file:{store.resolve().as_posix()}?mode=ro", uri=True, timeout=5)) as conn:
            count, oldest = conn.execute("SELECT count(*), min(created_at) FROM submissions WHERE status = 'queued'").fetchone()
            result["queued"] = int(count)
            stamp = _parse_utc(oldest) if oldest else None
            result["oldest_queued_age_seconds"] = None if stamp is None else max(0.0, moment - stamp)
            try:
                row = conn.execute("SELECT beat_at FROM worker_heartbeats WHERE role = 'submission_worker'").fetchone()
            except sqlite3.OperationalError:  # no heartbeat table yet: no worker has ever beaten against this store
                row = None
            result["worker_heartbeat_age_seconds"] = None if row is None else max(0.0, moment - float(row[0]))
            result["store"] = "ok"
    except sqlite3.Error:
        result["store"] = "unreadable"
    return result


def runtime_problems(*, now: Optional[float] = None) -> List[str]:
    """
    JOB-11: stable CODES (nothing else) for the failures configuration checks cannot see. Used by `/readyz`.

      queue_stalled          the oldest queued job has waited longer than GEPER_QUEUE_MAX_AGE_SECONDS (default 4 h; 0 = off)
      worker_not_beating     jobs are queued past the grace period (GEPER_QUEUE_WORKER_GRACE_SECONDS, default 120 s) and the
                             submission worker has not beaten for longer than its allowed age (or never has)
      disk_low:<volume>      free space on the submission store / VCF root volume is below GEPER_MIN_FREE_BYTES (default
                             256 MiB; 0 = off); `<volume>` is `store` or `vcf_root`, never a path
    """
    codes: List[str] = []
    status = queue_status(now=now)
    if status["queued"]:
        age = status["oldest_queued_age_seconds"]
        max_age = _env_number(QUEUE_MAX_AGE_ENV, _DEFAULT_QUEUE_MAX_AGE)
        if max_age and age is not None and age > max_age:
            codes.append("queue_stalled")
        grace = _env_number(QUEUE_GRACE_ENV, _DEFAULT_QUEUE_GRACE)
        beat_age = status["worker_heartbeat_age_seconds"]
        if age is not None and age > grace and (beat_age is None or beat_age > default_max_age("submission_worker")):
            codes.append("worker_not_beating")
    minimum = int(_env_number(MIN_FREE_BYTES_ENV, _DEFAULT_MIN_FREE_BYTES))
    if minimum:
        import shutil

        probes = [("store", _store_path().parent)]
        try:
            probes.append(("vcf_root", vcf_root_from_env()))
        except VcfPathError:
            pass  # already reported, by code, as a configuration problem
        for volume, path in probes:
            try:
                if shutil.disk_usage(path).free < minimum:
                    codes.append(f"disk_low:{volume}")
            except OSError:
                pass
    return codes


# ── stop signals ─────────────────────────────────────────────────────────────


def install_stop_handlers(worker) -> None:
    """SIGTERM and SIGINT ask the worker to stop after its current job (see the module docstring)."""

    def handle(signum, _frame) -> None:
        worker.request_stop()

    for name in (
        "SIGTERM",
        "SIGINT",
        "SIGBREAK",
    ):  # SIGBREAK: Windows' CTRL_BREAK, how a console process is asked to stop
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), handle)


# ── command line (used by the compose health checks) ─────────────────────────


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m api.service_health")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check-config", help="print configuration problems for a role; exit 1 if any")
    check.add_argument("role", choices=ROLES)
    beat = sub.add_parser("heartbeat", help="exit 1 unless the role's heartbeat is recent")
    beat.add_argument("role", choices=ROLES)
    beat.add_argument("--max-age", type=float, default=None)
    sub.add_parser("queue-status", help="print queue depth, oldest queued age and worker heartbeat age (numbers only) as JSON")
    args = parser.parse_args(argv)

    if args.command == "queue-status":
        import json

        print(json.dumps({**queue_status(), "problems": runtime_problems()}, sort_keys=True))
        return 0

    if args.command == "check-config":
        problems = validate(args.role)
        for code, message in problems:
            print(f"{code}: {message}")
        return 1 if problems else 0

    age = heartbeat_age(args.role)
    limit = args.max_age if args.max_age is not None else default_max_age(args.role)
    if age is None or age > limit:
        print(f"heartbeat for {args.role} is {'missing' if age is None else f'{age:.0f}s old'} (limit {limit:.0f}s)")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
