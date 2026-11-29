"""
scripts/migration_rehearsal/rehearsal.py
────────────────────────────────────────
RUNS MIGRATIONS 0012 AND 0013 UNDER SYNTHETIC LOAD AND MEASURES WHAT HAPPENS. Synthetic data only (see generate.py). It
reports numbers and judges them against ACCEPTANCE (below); it does not tune the criteria to the results.

    python scripts/migration_rehearsal/rehearsal.py run \
        --admin-dsn postgresql://USER:PW@HOST:PORT/postgres --template rh_base --scenario migrate --out result.json

Every run clones TEMPLATE into a fresh database (CREATE DATABASE ... TEMPLATE), so runs are independent and the template is
never migrated. The server must be one you may destroy databases on.

WHAT THE LOAD IS. Threads, one connection each (no pooler), open loop at a target rate:
  * auth      -- the REAL `DataAccess.session_valid` (SELECT + UPDATE sessions) + one audit_log insert, committed after a
                 short think time: what every authenticated request does.
  * receive   -- samples THEN orders, then audit_log        (the order `receive_sample` writes in)
  * create_test -- tests THEN test_genes (10 rows), audit   (`create_test`)
  * login     -- users THEN sessions, audit                 (`login`)
  * create_order -- orders, audit
The write shapes are SQL transcriptions of the DAO methods' table order, not calls to them (the DAO methods need a signed-in
role context and, for create_test, a column that exists only after 0013); `test_rem_lock_order_contract.py` ties the
production writers to the same order. This is a limitation, stated in README.md.

HOW LOCK WAITS ARE MEASURED. A sampler polls pg_locks/pg_stat_activity every SAMPLE_S and records, per table, which relation
locks the migration holds (mode that blocks writers) and how many application backends are WAITING for a lock on it. Hold and
wait durations therefore have a resolution of SAMPLE_S and can miss anything shorter; the application-side latencies are
exact. Both are reported.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import statistics
import subprocess
import threading
import time
import uuid

TABLES = (
    "users",
    "sessions",
    "role_assignments",
    "tests",
    "test_genes",
    "orders",
    "samples",
    "consents",
    "fastq_sets",
    "audit_log",
)
SAMPLE_S = 0.1
BLOCKING_MODES = {
    "ShareLock",
    "ShareRowExclusiveLock",
    "ExclusiveLock",
    "AccessExclusiveLock",
    "ShareUpdateExclusiveLock",
}

#: Proposed, engineering-owned acceptance criteria. They are thresholds for judging a rehearsal, NOT approvals: the operations
#: owner must ratify them before any result is read as an authorisation to schedule a window.
ACCEPTANCE = {
    "AC1_completes": "versions 12 and 13 recorded; no uncaught exception (designed refusals excepted where the scenario expects one)",
    "AC2_no_deadlock_victim_among_writers": "0 deadlocks detected by the server during the run (pg_stat_database.deadlocks) and 0 application operations ended with SQLSTATE 40P01; the inverted-control scenario instead MUST detect >= 1 deadlock (proving the harness can see one) and the migration must still complete",
    "AC3_no_unexpected_writer_errors": "0 application errors other than the documented release-pairing error (NOT NULL on test_genes.org_id after 0013 commits)",
    "AC4_auth_availability": "any authenticated request in flight during the migration window finishes in <= 10 s AND the longest gap with no authenticated request completing is <= 10 s",
    "AC5_wall_time": "migration wall time <= 120 s (warm) / 300 s (cold) at scale 1.0",
    "AC6_retry": "if a held transaction blocks the migration, it finishes <= 30 s after the holder releases, and every refused attempt rolled back cleanly (history unchanged between attempts)",
    "AC7_integrity": "all constraints validated, no invalid index, history has 12 and 13, tables the load does not write keep their row counts, audit_log row count did not shrink",
    "AC8_prebuild": "CREATE INDEX CONCURRENTLY of the audit index: 0 writer errors during it and max authenticated latency <= 10 s",
}


def _ms(x: float) -> float:
    return round(x * 1000.0, 1)


def _pct(values, p):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100.0 * (len(values) - 1))))]


# ───────────────────────────── load ─────────────────────────────


class Ctx:
    def __init__(self, dsn: str):
        import psycopg

        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute(
                "UPDATE sessions SET last_activity_at = now(), expires_at = now() + interval '23 hours' "
                "WHERE user_agent = 'rehearsal-live'"
            )
            self.live = [r[0] for r in c.execute("SELECT session_id FROM sessions WHERE user_agent = 'rehearsal-live'")]
            self.users = c.execute(
                "SELECT user_id, org_id FROM (SELECT user_id, org_id, row_number() OVER (PARTITION BY org_id ORDER BY email) rn FROM users) u WHERE rn <= 100"
            ).fetchall()
            self.tests = c.execute("SELECT test_id, org_id FROM tests LIMIT 300").fetchall()
            self.patients = c.execute(
                "SELECT p.patient_id, p.org_id, c.consent_id FROM patients p JOIN consents c ON c.patient_id = p.patient_id "
                "LIMIT 20000"
            ).fetchall()
            rows = c.execute(
                "SELECT sample_id, order_id, org_id FROM samples WHERE received_at IS NULL LIMIT 200000"
            ).fetchall()
            random.shuffle(rows)
            self.receive = collections.deque(rows)
            self.tests_by_org: dict = {}
            for t, o in self.tests:
                self.tests_by_org.setdefault(o, []).append(t)
            self.users_by_org: dict = {}
            for u, o in self.users:
                self.users_by_org.setdefault(o, []).append(u)
        if not self.live or not self.receive:
            raise SystemExit("the database has no live sessions or unreceived samples: generate it with generate.py")


def _audit(conn, org, user, action):
    conn.execute(
        'INSERT INTO audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details) '
        "VALUES (%s, %s, now(), 'Orderer', %s, 'rehearsal', %s, 'success', '{}'::jsonb)",
        (org, user, action, str(uuid.uuid4())),
    )


def op_auth(w):
    from clinical.data_access import DataAccess

    sid = random.choice(w.ctx.live)
    s = DataAccess(w.conn).session_valid(sid)
    time.sleep(0.005)
    _audit(w.conn, s.org_id, s.user_id, "session_validated")


def op_receive(w):
    try:
        sample, order, org = w.ctx.receive.popleft()
    except IndexError:
        return
    user = random.choice(w.ctx.users_by_org[org])
    w.conn.execute(
        "UPDATE samples SET received_at = now(), received_by = %s WHERE sample_id = %s AND org_id = %s",
        (user, sample, org),
    )
    w.conn.execute("UPDATE orders SET state = 'in_progress' WHERE order_id = %s AND org_id = %s", (order, org))
    _audit(w.conn, org, user, "sample_received")


def op_receive_inverted(w):
    """THE NEGATIVE CONTROL: orders THEN samples, against the contract. Used only by the inverted-control scenario."""
    try:
        sample, order, org = w.ctx.receive.popleft()
    except IndexError:
        return
    user = random.choice(w.ctx.users_by_org[org])
    w.conn.execute("UPDATE orders SET state = 'in_progress' WHERE order_id = %s AND org_id = %s", (order, org))
    time.sleep(0.2)  # long enough that some transaction always holds `orders` when the migration asks for it
    w.conn.execute(
        "UPDATE samples SET received_at = now(), received_by = %s WHERE sample_id = %s AND org_id = %s",
        (user, sample, org),
    )
    _audit(w.conn, org, user, "sample_received")


def op_create_test(w):
    test, org = random.choice(w.ctx.tests)
    user = random.choice(w.ctx.users_by_org[org])
    new = uuid.uuid4()
    w.conn.execute(
        "INSERT INTO tests (test_id, org_id, name, assembly, approved_by, approved_at, created_at) VALUES (%s, %s, %s, 'GRCh38', %s, now(), now())",
        (new, org, f"rehearsal {new}", user),
    )
    has_org = w.conn.execute(
        "SELECT 1 FROM pg_attribute WHERE attrelid = 'test_genes'::regclass AND attname = 'org_id' AND NOT attisdropped"
    ).fetchone()
    for g in range(10):
        if has_org:
            w.conn.execute(
                "INSERT INTO test_genes (gene_id, test_id, org_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, %s, %s, now(), %s)",
                (new, org, f"G{g}", user),
            )
        else:
            w.conn.execute(
                "INSERT INTO test_genes (gene_id, test_id, gene, added_at, added_by) VALUES (gen_random_uuid(), %s, %s, now(), %s)",
                (new, f"G{g}", user),
            )
    _audit(w.conn, org, user, "test_created")


def op_login(w):
    user, org = random.choice(w.ctx.users)
    w.conn.execute("UPDATE users SET updated_at = now() WHERE user_id = %s AND org_id = %s", (user, org))
    w.conn.execute(
        "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, user_agent) "
        "VALUES (%s, %s, now(), now() + interval '1 hour', now(), 30, 'rehearsal-login')",
        (user, org),
    )
    _audit(w.conn, org, user, "login")


def op_create_order(w):
    patient, org, consent = random.choice(w.ctx.patients)
    test = random.choice(w.ctx.tests_by_org[org])
    user = random.choice(w.ctx.users_by_org[org])
    w.conn.execute(
        "INSERT INTO orders (order_id, patient_id, org_id, test_id, required_scope, ordered_by, consent_id, created_at) "
        "VALUES (gen_random_uuid(), %s, %s, %s, 'germline', %s, %s, now())",
        (patient, org, test, user, consent),
    )
    _audit(w.conn, org, user, "order_created")


OPS = {
    "auth": op_auth,
    "receive": op_receive,
    "receive_inverted": op_receive_inverted,
    "create_test": op_create_test,
    "login": op_login,
    "create_order": op_create_order,
}
#: (operation, threads, total target ops/s). A busy hospital-lab shape, deliberately heavier on auth than on writes.
DEFAULT_LOAD = (
    ("auth", 16, 200.0),
    ("receive", 4, 20.0),
    ("create_test", 1, 1.0),
    ("login", 2, 5.0),
    ("create_order", 2, 20.0),
)


class Worker(threading.Thread):
    def __init__(self, name, op, rate, run):
        super().__init__(name=name, daemon=True)
        self.opname, self.op, self.rate, self.run_ = name.split("#")[0], OPS[op], rate, run
        self.ctx = run.ctx

    def run(self):
        import psycopg

        self.conn = psycopg.connect(self.run_.dsn, application_name="rehearsal_app", autocommit=False)
        interval = 1.0 / self.rate if self.rate else 0.0
        nxt = time.monotonic()
        try:
            while not self.run_.stop.is_set():
                now = time.monotonic()
                if now < nxt:
                    time.sleep(min(nxt - now, 0.05))
                    continue
                nxt += interval
                t0 = time.monotonic()
                err = None
                try:
                    self.op(self)
                    self.conn.commit()
                except psycopg.Error as exc:
                    err = getattr(exc, "sqlstate", None) or type(exc).__name__
                    detail = str(exc).splitlines()[0][:120]
                    if err == "23502" and "org_id" in str(exc) and "test_genes" in str(exc):
                        err = "PAIRING"
                    try:
                        self.conn.rollback()
                    except Exception:  # noqa: BLE001
                        pass
                    self.run_.error_samples.setdefault((self.opname, err), detail)
                t1 = time.monotonic()
                self.run_.log.append((self.opname, t1 - self.run_.t0, t1 - t0, err))
        finally:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass


# ───────────────────────────── sampler ─────────────────────────────

_SAMPLER_SQL = """
SELECT c.relname, l.mode, l.granted, a.application_name
FROM pg_locks l
JOIN pg_stat_activity a ON a.pid = l.pid
JOIN pg_class c ON c.oid = l.relation AND c.relkind = 'r'
WHERE l.locktype = 'relation' AND c.relname = ANY(%s)
  AND a.application_name IN ('rehearsal_migrator', 'rehearsal_app', 'rehearsal_holder')
"""


class Sampler(threading.Thread):
    def __init__(self, run):
        super().__init__(daemon=True)
        self.run_ = run
        self.samples = []

    def run(self):
        import psycopg

        with psycopg.connect(self.run_.dsn, application_name="rehearsal_sampler", autocommit=True) as c:
            while not self.run_.stop.is_set():
                t0 = time.monotonic()
                try:
                    rows = c.execute(_SAMPLER_SQL, (list(TABLES),)).fetchall()
                except Exception:  # noqa: BLE001
                    rows = []
                self.samples.append((t0 - self.run_.t0, rows))
                time.sleep(max(0.0, SAMPLE_S - (time.monotonic() - t0)))

    def summarise(self):
        hold: dict = {}
        wait: dict = {}
        for t, rows in self.samples:
            waiting = collections.Counter()
            for rel, mode, granted, app in rows:
                if app == "rehearsal_migrator" and granted and mode in BLOCKING_MODES:
                    h = hold.setdefault(rel, {"first": t, "last": t, "mode": mode})
                    h["last"] = t
                    if mode == "AccessExclusiveLock":
                        h["mode"] = mode
                if app == "rehearsal_app" and not granted:
                    waiting[rel] += 1
            for rel, n in waiting.items():
                w = wait.setdefault(rel, {"first": t, "last": t, "backend_seconds": 0.0, "max_waiters": 0})
                w["last"] = t
                w["backend_seconds"] += n * SAMPLE_S
                w["max_waiters"] = max(w["max_waiters"], n)
        return {
            "migration_blocking_lock_held": {
                k: {
                    "mode": v["mode"],
                    "seen_for_s": round(v["last"] - v["first"] + SAMPLE_S, 2),
                    "from_s": round(v["first"], 1),
                    "to_s": round(v["last"], 1),
                }
                for k, v in sorted(hold.items())
            },
            "app_backends_waiting_for_a_lock": {
                k: {
                    "first_s": round(v["first"], 1),
                    "last_s": round(v["last"], 1),
                    "backend_seconds": round(v["backend_seconds"], 1),
                    "max_concurrent": v["max_waiters"],
                }
                for k, v in sorted(wait.items())
            },
            "resolution_s": SAMPLE_S,
            "samples": len(self.samples),
        }


# ───────────────────────────── a run ─────────────────────────────


class Run:
    def __init__(self, dsn, load):
        self.dsn = dsn
        self.load = load
        self.stop = threading.Event()
        self.log: list = []
        self.error_samples: dict = {}
        self.events: list = []
        self.t0 = time.monotonic()
        self.ctx = Ctx(dsn)
        self.workers = []
        self.sampler = Sampler(self)

    def event(self, label, **kw):
        self.events.append({"t": round(time.monotonic() - self.t0, 2), "event": label, **kw})
        print(f"  [{self.events[-1]['t']:7.1f}s] {label} {kw if kw else ''}", flush=True)

    def start(self):
        self.t0 = time.monotonic()
        for opname, threads, rate in self.load:
            for i in range(threads):
                w = Worker(f"{opname}#{i}", opname, rate / threads, self)
                self.workers.append(w)
                w.start()
        self.sampler.start()

    def finish(self):
        self.stop.set()
        for w in self.workers:
            w.join(60)
        self.sampler.join(10)


def window_stats(log, t_from, t_to):
    out = {}
    by_op = collections.defaultdict(list)
    for op, t_end, lat, err in log:
        if t_from <= t_end <= t_to:
            by_op[op].append((t_end, lat, err))
    for op, rows in by_op.items():
        ok = [r for r in rows if r[2] is None]
        lat = [r[1] for r in ok]
        ends = sorted(r[0] for r in ok)
        gap = 0.0
        prev = t_from
        for e in ends + [t_to]:
            gap = max(gap, e - prev)
            prev = e
        errs = collections.Counter(r[2] for r in rows if r[2] is not None)
        out[op] = {
            "n_ok": len(ok),
            "errors": dict(errs),
            "p50_ms": _ms(_pct(lat, 50)) if lat else None,
            "p95_ms": _ms(_pct(lat, 95)) if lat else None,
            "p99_ms": _ms(_pct(lat, 99)) if lat else None,
            "max_ms": _ms(max(lat)) if lat else None,
            "longest_gap_without_completion_s": round(gap, 2),
        }
    return out


def overlap_stats(log, t_from, t_to):
    """Operations that were IN FLIGHT at any moment of [t_from, t_to]: they started before t_to and finished after t_from.
    A request blocked by the migration completes after the migration ends, so a window of completions alone would hide it."""
    rows = [(op, t_end, lat, err) for op, t_end, lat, err in log if t_end - lat <= t_to and t_end >= t_from]
    out = window_stats(rows, -1e9, 1e9)
    for op, st in out.items():
        lats = [lat for o, e, lat, err in rows if o == op and err is None]
        st["max_ms_in_flight_overlap"] = _ms(max(lats)) if lats else None
        st.pop("longest_gap_without_completion_s", None)
    return out


# ───────────────────────────── database helpers ─────────────────────────────


def _admin(dsn):
    import psycopg

    return psycopg.connect(dsn, autocommit=True)


def _swap_db(dsn, name):
    # replace the database name in a libpq URL
    base, _, _ = dsn.rpartition("/")
    return f"{base}/{name}"


def clone(admin_dsn, template, name):
    with _admin(admin_dsn) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        t0 = time.monotonic()
        c.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    return time.monotonic() - t0


def prepare_cache(mode, restart_cmd, run_dsn):
    import psycopg

    if mode == "cold":
        if not restart_cmd:
            return "NOT DONE: --cache cold needs --restart-cmd (a command that restarts the server and drops the OS cache if permitted)"
        subprocess.run(restart_cmd, shell=True, check=True)
        time.sleep(3)
        return "server restarted (shared_buffers cold); OS page cache dropped only if the restart command did so"
    with psycopg.connect(run_dsn, autocommit=True) as c:
        for t in TABLES:
            c.execute(f"SELECT count(*) FROM {t}")
    return "tables scanned once (warm)"


def integrity(dsn, before):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as c:
        hist = [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")]
        notval = c.execute("SELECT count(*) FROM pg_constraint WHERE NOT convalidated").fetchone()[0]
        invalid = c.execute("SELECT count(*) FROM pg_index WHERE NOT indisvalid").fetchone()[0]
        fks = c.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname LIKE '%\\_user\\_fk' AND contype = 'f'"
        ).fetchone()[0]
        genes_org = bool(
            c.execute(
                "SELECT 1 FROM pg_attribute WHERE attrelid='test_genes'::regclass AND attname='org_id' AND attnotnull"
            ).fetchone()
        )
        idx = [
            r[0]
            for r in c.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname='public' AND indexname IN ('orders_org_created','fastq_sets_org_sample','fastq_sets_org_checksums','audit_org_timestamp','report_retractions_one_per_report','amendments_one_successor','amendments_one_first_per_original') ORDER BY 1"
            )
        ]
        counts = {
            t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in (
                "users",
                "patients",
                "consents",
                "role_assignments",
                "fastq_sets",
                "audit_log",
                "orders",
                "samples",
                "sessions",
            )
        }
    stable = ("users", "patients", "consents", "role_assignments", "fastq_sets")
    return {
        "history": hist,
        "constraints_not_validated": notval,
        "invalid_indexes": invalid,
        "actor_fk_constraints_named_*_user_fk": fks,
        "test_genes.org_id_not_null": genes_org,
        "expected_indexes_present": idx,
        "row_counts": counts,
        "unwritten_tables_unchanged": all(counts[t] == before.get(t) for t in stable) if before else None,
        "audit_log_not_shrunk": counts["audit_log"] >= (before or {}).get("audit_log", 0),
    }


def server_deadlocks(dsn):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as c:
        return c.execute("SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()").fetchone()[0]


def counts_before(dsn):
    import psycopg

    with psycopg.connect(dsn, autocommit=True) as c:
        return {
            t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("users", "patients", "consents", "role_assignments", "fastq_sets", "audit_log")
        }


QUERIES = {
    "orders_list_keyset": (
        "SELECT order_id FROM orders WHERE org_id = %(o)s ORDER BY created_at DESC, order_id DESC LIMIT 50",
        "o",
    ),
    "audit_read_keyset": (
        'SELECT log_id FROM audit_log WHERE org_id = %(o)s AND "timestamp" >= now() - interval \'30 days\' ORDER BY "timestamp", log_id LIMIT 100',
        "o",
    ),
    "fastq_by_sample": ("SELECT fastq_set_id FROM fastq_sets WHERE org_id = %(o)s AND sample_id = %(s)s", "os"),
    "fastq_by_checksums": (
        "SELECT fastq_set_id FROM fastq_sets WHERE org_id = %(o)s AND r1_checksum = %(r1)s AND r2_checksum = %(r2)s",
        "oc",
    ),
}


def bench_queries(dsn):
    import psycopg

    out = {}
    with psycopg.connect(dsn, autocommit=True) as c:
        org = c.execute("SELECT org_id FROM organisations ORDER BY name LIMIT 1").fetchone()[0]
        s = c.execute("SELECT sample_id FROM fastq_sets WHERE org_id = %s LIMIT 1 OFFSET 1000", (org,)).fetchone()
        r = c.execute(
            "SELECT r1_checksum, r2_checksum FROM fastq_sets WHERE org_id = %s LIMIT 1 OFFSET 2000", (org,)
        ).fetchone()
        params = {"o": org, "s": s[0] if s else None, "r1": r[0] if r else "", "r2": r[1] if r else ""}
        for name, (sql, _) in QUERIES.items():
            times = []
            for _ in range(5):
                t0 = time.monotonic()
                c.execute(sql, params).fetchall()
                times.append(time.monotonic() - t0)
            plan = [x[0] for x in c.execute("EXPLAIN " + sql, params).fetchall()][:1]
            out[name] = {"median_ms": _ms(statistics.median(times)), "plan_head": plan[0][:110]}
    return out


# ───────────────────────────── scenarios ─────────────────────────────


def prebuild_audit_index(run):
    import psycopg

    run.event("audit-index prebuild START (CREATE INDEX CONCURRENTLY)")
    t0 = time.monotonic()
    with psycopg.connect(run.dsn, autocommit=True, application_name="rehearsal_holder") as c:
        c.execute(
            'CREATE INDEX CONCURRENTLY IF NOT EXISTS audit_org_timestamp ON audit_log (org_id, "timestamp", log_id)'
        )
    d = time.monotonic() - t0
    run.event("audit-index prebuild END", seconds=round(d, 1))
    return d


class Holder(threading.Thread):
    """A long-running application transaction that holds a conflicting row-level write lock (and so a ROW EXCLUSIVE table
    lock) for `hold_s` seconds: stands for an idle-in-transaction session or a slow report."""

    def __init__(self, run, table, hold_s):
        super().__init__(daemon=True)
        self.run_, self.table, self.hold_s = run, table, hold_s
        self.started = threading.Event()
        self.released_at = None

    def run(self):
        import psycopg

        with psycopg.connect(self.run_.dsn, application_name="rehearsal_holder", autocommit=False) as c:
            if self.table == "sessions":
                c.execute(
                    "UPDATE sessions SET last_activity_at = now() WHERE session_id = (SELECT session_id FROM sessions WHERE user_agent = 'synthetic' LIMIT 1)"
                )
            elif self.table == "orders":
                c.execute(
                    "UPDATE orders SET priority = priority WHERE order_id = (SELECT order_id FROM orders LIMIT 1)"
                )
            elif self.table == "users":
                c.execute("UPDATE users SET updated_at = now() WHERE user_id = (SELECT user_id FROM users LIMIT 1)")
            self.run_.event(f"holder: write transaction open on {self.table}", hold_s=self.hold_s)
            self.started.set()
            time.sleep(self.hold_s)
            c.commit()
            self.released_at = time.monotonic() - self.run_.t0
            self.run_.event(f"holder: released {self.table}")


class InvertedTxn(threading.Thread):
    """THE DETERMINISTIC DEADLOCK CONTROL. One transaction that takes `orders` and then, after the migration has had time to take
    `samples`, asks for `samples`: the opposite of the contract. It must produce a deadlock the SERVER detects, and the migration
    must still end up applied (retrying if it was the victim)."""

    def __init__(self, run, go):
        super().__init__(daemon=True)
        self.run_, self.go = run, go
        self.outcome = None

    def run(self):
        import psycopg

        self.go.wait(60)
        time.sleep(
            0.5
        )  # the migration is in its first step (tests/test_genes); it has not asked for samples or orders yet
        with psycopg.connect(self.run_.dsn, application_name="rehearsal_holder", autocommit=False) as c:
            c.execute("UPDATE orders SET priority = priority WHERE order_id = (SELECT order_id FROM orders LIMIT 1)")
            self.run_.event("inverted transaction: holds orders, will ask for samples in 4 s")
            time.sleep(4.0)
            try:
                c.execute(
                    "UPDATE samples SET qc_reason = qc_reason WHERE sample_id = (SELECT sample_id FROM samples LIMIT 1)"
                )
                c.commit()
                self.outcome = "completed"
            except psycopg.Error as exc:
                self.outcome = getattr(exc, "sqlstate", None) or type(exc).__name__
                c.rollback()
            self.run_.event("inverted transaction ended", outcome=self.outcome)


def run_migrators(run, n):
    import psycopg

    from clinical import migrate

    attempts = []
    results: dict = {}
    real = migrate._apply_one

    def traced(connection, migration, **kw):
        t0 = time.monotonic() - run.t0
        who = threading.current_thread().name
        try:
            r = real(connection, migration, **kw)
            attempts.append(
                {
                    "runner": who,
                    "version": migration.version,
                    "start_s": round(t0, 2),
                    "end_s": round(time.monotonic() - run.t0, 2),
                    "result": "applied" if r else "already applied by another runner",
                }
            )
            return r
        except Exception as exc:  # noqa: BLE001
            attempts.append(
                {
                    "runner": who,
                    "version": migration.version,
                    "start_s": round(t0, 2),
                    "end_s": round(time.monotonic() - run.t0, 2),
                    "result": "FAILED " + (getattr(exc, "sqlstate", None) or type(exc).__name__),
                }
            )
            raise

    def one(i):
        with psycopg.connect(run.dsn, application_name="rehearsal_migrator", autocommit=False) as c:
            try:
                results[f"runner{i}"] = list(migrate.migrate(c, migrate.discover(), lock_timeout="120s"))
            except Exception as exc:  # noqa: BLE001
                results[f"runner{i}"] = "EXCEPTION " + type(exc).__name__ + ": " + str(exc).splitlines()[0][:200]

    migrate._apply_one = traced
    try:
        ts = [threading.Thread(target=one, args=(i,), name=f"runner{i}") for i in range(n)]
        run.event("migration START", runners=n)
        t0 = time.monotonic()
        for t in ts:
            t.start()
        for t in ts:
            t.join(900)
        d = time.monotonic() - t0
        run.event("migration END", seconds=round(d, 1))
    finally:
        migrate._apply_one = real
    return {"wall_s": round(d, 2), "results": results, "attempts": attempts}


def scenario(args) -> dict:
    run_db = f"rh_run_{args.scenario.replace('-', '_')}_{int(time.time())}"
    clone_s = clone(args.admin_dsn, args.template, run_db)
    dsn = _swap_db(args.admin_dsn, run_db)
    cache_note = prepare_cache(args.cache, args.restart_cmd, dsn)
    print(f"scenario {args.scenario}: database {run_db} (clone {clone_s:.1f}s); cache: {cache_note}", flush=True)
    before_q = bench_queries(dsn)
    before = counts_before(dsn)
    deadlocks0 = server_deadlocks(dsn)
    load = [
        (op, int(threads * (args.auth_scale if op == "auth" else 1)), rate * (args.auth_scale if op == "auth" else 1))
        for op, threads, rate in DEFAULT_LOAD
    ]
    run = Run(dsn, tuple(load))
    report: dict = {
        "scenario": args.scenario,
        "database": run_db,
        "cache": args.cache,
        "cache_note": cache_note,
        "load": run.load,
        "clone_s": round(clone_s, 1),
        "queries_before": before_q,
    }
    run.start()
    warm = args.warmup
    time.sleep(warm)
    mig = None
    holder = None
    pre = {}
    if args.scenario != "baseline":
        pre["audit_prebuild_s"] = prebuild_audit_index(run)
        pre_end = time.monotonic() - run.t0
        time.sleep(3)
        if args.scenario in ("held-orders", "held-sessions", "held-users"):
            table = args.scenario.split("-")[1]
            holder = Holder(run, table, args.hold)
            holder.start()
            holder.started.wait(30)
            time.sleep(2)
        m_from = time.monotonic() - run.t0
        inv = None
        go = threading.Event()
        if args.scenario == "inverted-control":
            inv = InvertedTxn(run, go)
            inv.start()
        go.set()
        mig = run_migrators(run, 3 if args.scenario == "concurrent-runners" else 1)
        if inv:
            inv.join(60)
            report["inverted_txn_outcome"] = inv.outcome
        m_to = time.monotonic() - run.t0
        if holder:
            holder.join(args.hold + 30)
        time.sleep(args.tail)
    else:
        time.sleep(args.duration)
        m_from = m_to = None
        pre_end = None
    run.finish()
    t_end = time.monotonic() - run.t0
    report["server_deadlocks_detected_during_run"] = server_deadlocks(dsn) - deadlocks0
    report["events"] = run.events
    report["pre"] = pre
    if mig:
        report["migration"] = mig
        report["window_s"] = [round(m_from, 1), round(m_to, 1)]
        report["stats_before_migration"] = window_stats(run.log, warm, (pre_end or m_from) - 3.5 if pre_end else m_from)
        report["stats_during_prebuild"] = window_stats(run.log, warm, pre_end)
        report["stats_during_migration"] = window_stats(run.log, m_from, m_to)
        report["stats_overlapping_migration"] = overlap_stats(run.log, m_from, m_to)
        report["stats_after_migration"] = window_stats(run.log, m_to, t_end)
        report["integrity"] = integrity(dsn, before)
        report["queries_after"] = bench_queries(dsn)
        if holder:
            report["holder_released_at_s"] = round(holder.released_at or -1, 1)
    else:
        report["stats_baseline"] = window_stats(run.log, warm, t_end)
    report["raw_operations"] = [(op, round(t, 3), round(lat, 4), err) for op, t, lat, err in run.log]
    report["lock_sampler"] = run.sampler.summarise()
    report["error_samples"] = {f"{k[0]}/{k[1]}": v for k, v in run.error_samples.items()}
    report["verdicts"] = judge(report, args)
    if not args.keep_db:
        with _admin(args.admin_dsn) as c:  # the template is never touched; the run database is disposable
            c.execute(f'DROP DATABASE IF EXISTS "{run_db}" WITH (FORCE)')
    return report


def judge(rep, args) -> dict:
    v: dict = {}
    sc = rep["scenario"]
    mig = rep.get("migration")
    if sc == "baseline":
        return {"note": "baseline only: no criteria apply"}
    hist = (rep.get("integrity") or {}).get("history", [])
    v["AC1_completes"] = (
        "PASS" if (12 in hist and 13 in hist) else "FAIL",
        f"history={hist[-3:]}; results={mig['results'] if mig else None}",
    )
    all_errs = collections.Counter()
    for sect in ("stats_before_migration", "stats_during_prebuild", "stats_during_migration", "stats_after_migration"):
        for op, st in rep.get(sect, {}).items():
            for e, n in st["errors"].items():
                all_errs[(op, e)] += n
    dead = sum(n for (op, e), n in all_errs.items() if e == "40P01")
    server_dl = rep.get("server_deadlocks_detected_during_run", 0)
    if sc == "inverted-control":
        survived = 12 in hist and 13 in hist
        fired = server_dl >= 1
        v["AC2_control_deadlock_detected_and_survived"] = (
            "PASS" if (fired and survived) else ("FAIL" if fired else "CONTROL DID NOT FIRE"),
            f"server-detected deadlocks={server_dl}; inverted transaction ended {rep.get('inverted_txn_outcome')}; 40P01 among app ops={dead}; migration attempts={[a['result'] for a in mig['attempts']]}; migration applied={survived}",
        )
    else:
        v["AC2_no_deadlock_victim_among_writers"] = (
            "PASS" if (dead == 0 and server_dl == 0) else "FAIL",
            f"40P01 among app ops={dead}; deadlocks the SERVER detected during the run={server_dl}",
        )
    other = {
        f"{op}/{e}": n
        for (op, e), n in all_errs.items()
        if e not in ("PAIRING",) and not (sc == "inverted-control" and e == "40P01")
    }
    v["AC3_no_unexpected_writer_errors"] = (
        "PASS" if not other else "FAIL",
        f"errors={other}; pairing errors={sum(n for (op, e), n in all_errs.items() if e == 'PAIRING')}",
    )
    st = rep.get("stats_overlapping_migration", {}).get("auth", {})
    mx = (st.get("max_ms") or 0) / 1000.0
    gap = rep.get("stats_during_migration", {}).get("auth", {}).get("longest_gap_without_completion_s", 0)
    v["AC4_auth_availability"] = (
        "PASS" if (mx <= 10 and gap <= 10) else "FAIL",
        f"max latency of any auth request in flight during the migration {mx:.2f}s, longest gap with none completing {gap}s",
    )
    wall = mig["wall_s"] if mig else None
    limit = 300 if rep["cache"] == "cold" else 120
    if sc.startswith("held-"):
        v["AC5_wall_time"] = ("EXEMPT", f"includes the deliberate hold ({args.hold}s); wall {wall}s")
    else:
        v["AC5_wall_time"] = (
            "PASS" if wall is not None and wall <= limit else "FAIL",
            f"wall {wall}s (limit {limit}s at scale 1.0; this DB may be smaller)",
        )
    if sc.startswith("held-"):
        rel = rep.get("holder_released_at_s", 0)
        end = rep["window_s"][1]
        v["AC6_retry"] = (
            "PASS" if (end - rel) <= 30 and 12 in hist and 13 in hist else "FAIL",
            f"holder released {rel}s, migration ended {end}s; attempts={[(a['version'], a['result']) for a in mig['attempts']]}",
        )
    else:
        v["AC6_retry"] = ("N/A", "no holder in this scenario")
    ig = rep.get("integrity", {})
    ok = (
        ig.get("constraints_not_validated") == 0
        and ig.get("invalid_indexes") == 0
        and ig.get("unwritten_tables_unchanged")
        and ig.get("audit_log_not_shrunk")
        and 12 in hist
        and 13 in hist
    )
    v["AC7_integrity"] = (
        "PASS" if ok else "FAIL",
        {
            k: ig.get(k)
            for k in (
                "constraints_not_validated",
                "invalid_indexes",
                "unwritten_tables_unchanged",
                "audit_log_not_shrunk",
            )
        },
    )
    pb = rep.get("stats_during_prebuild", {})
    pb_err = sum(sum(s["errors"].values()) for s in pb.values())
    pb_max = ((pb.get("auth") or {}).get("max_ms") or 0) / 1000.0
    v["AC8_prebuild"] = (
        "PASS" if pb_err == 0 and pb_max <= 10 else "FAIL",
        f"errors {pb_err}, max auth latency {pb_max:.2f}s, build {rep['pre'].get('audit_prebuild_s', 0):.1f}s",
    )
    return v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--admin-dsn", required=True)
    r.add_argument("--template", required=True)
    r.add_argument(
        "--scenario",
        required=True,
        choices=[
            "baseline",
            "migrate",
            "held-orders",
            "held-sessions",
            "held-users",
            "concurrent-runners",
            "inverted-control",
        ],
    )
    r.add_argument("--cache", choices=["warm", "cold"], default="warm")
    r.add_argument("--restart-cmd")
    r.add_argument("--warmup", type=float, default=10.0)
    r.add_argument("--tail", type=float, default=10.0)
    r.add_argument("--duration", type=float, default=40.0, help="baseline only")
    r.add_argument(
        "--hold", type=float, default=12.0, help="held-* scenarios: seconds the conflicting transaction stays open"
    )
    r.add_argument(
        "--auth-scale",
        type=float,
        default=1.0,
        help="multiply the authenticated-request threads and rate (stress test)",
    )
    r.add_argument("--keep-db", action="store_true", help="do not drop the run database afterwards")
    r.add_argument("--out")
    sub.add_parser("criteria")
    args = ap.parse_args(argv)
    if args.cmd == "criteria":
        print(json.dumps(ACCEPTANCE, indent=1))
        return 0
    rep = scenario(args)
    text = json.dumps(rep, indent=1, default=str)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text)
    print(json.dumps({"scenario": rep["scenario"], "verdicts": rep["verdicts"]}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
