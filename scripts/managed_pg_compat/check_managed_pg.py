"""
scripts/managed_pg_compat/check_managed_pg.py
─────────────────────────────────────────────
PROVIDER-NEUTRAL COMPATIBILITY PROBE for running GEPER's migrations (0012/0013) and bootstrap on a PostgreSQL service whose
administrator privileges are limited. For a DBA or operator to run against a DISPOSABLE database on the target service,
with the role they intend to run migrations as.

    GEPER_COMPAT_DSN=postgresql://MIGRATION_ROLE:PW@HOST:PORT/SCRATCH_DB  \\
        python scripts/managed_pg_compat/check_managed_pg.py --yes-create-and-drop-a-scratch-schema

WHAT IT DOES. Reads settings and catalogues; creates ONE scratch schema (`geper_compat_<random>`) with two tiny tables,
works on them, and drops the schema at the end (also on failure). It never touches `public`, any existing object, or any
data, and prints no password and no query text from other sessions. Point it at a throwaway database anyway.

WHAT A RESULT MEANS. PASS: the capability works as the migration needs it, for THIS role on THIS service. FAIL: a migration
step would fail or be unsafe; the detail says why and what to ask the provider/administrator. WARN: works but with a caveat
(e.g. a low statement_timeout). NOT APPLICABLE: the probe cannot test it here (stated). A probe run against a LOCAL simulation
is a SIMULATION and proves nothing about a provider: only a run against the provider's own service is provider verification.
Exit 0 only if nothing FAILED.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import time

PASS, FAIL, WARN, NA = "PASS", "FAIL", "WARN", "NOT APPLICABLE"


class Report:
    def __init__(self):
        self.rows = []

    def add(self, key, status, detail):
        self.rows.append((key, status, detail))
        print(f"{status:<15} {key:<34} {detail}", flush=True)

    @property
    def failed(self):
        return [r for r in self.rows if r[1] == FAIL]


def probe(dsn: str, rep: Report) -> None:
    import psycopg

    schema = "geper_compat_" + secrets.token_hex(4)
    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as c:
        # ── identity and version ─────────────────────────────────────────────
        ver, vnum, enc, me = c.execute(
            "SELECT version(), current_setting('server_version_num')::int, current_setting('server_encoding'), current_user"
        ).fetchone()
        rep.add(
            "server.version", PASS if vnum >= 150000 else FAIL, f"{ver.split(',')[0]} (tested versions: 15, 16, 17)"
        )
        rep.add(
            "server.encoding",
            PASS if enc == "UTF8" else FAIL,
            f"server_encoding={enc} (the schema and tests assume UTF8)",
        )
        sup, createrole, createdb, repl = c.execute(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        rep.add("role.attributes", PASS, f"superuser={sup} createrole={createrole} createdb={createdb}")
        owns_db = c.execute(
            "SELECT pg_catalog.pg_get_userbyid(datdba) = current_user FROM pg_database WHERE datname = current_database()"
        ).fetchone()[0]
        rep.add(
            "database.ownership",
            PASS if (owns_db or sup) else WARN,
            "role owns the database"
            if owns_db
            else "role does NOT own the database: migration 0010 (REVOKE TEMPORARY ON DATABASE) and "
            "ownership-dependent statements need the owner or a member of the owner role",
        )
        can_create_schema = c.execute(
            "SELECT has_database_privilege(current_user, current_database(), 'CREATE')"
        ).fetchone()[0]
        rep.add(
            "database.create_schema_privilege",
            PASS if can_create_schema else FAIL,
            "needed for this probe and for objects migrations create",
        )

        # ── bootstrap privilege model (the repository's own preflight) ───────
        try:
            from clinical import bootstrap

            with psycopg.connect(dsn, prepare_threshold=None) as bc:
                a = bootstrap.check_privileges(bc, roles_managed_externally=False)
                b = bootstrap.check_privileges(bc, roles_managed_externally=True)
            rep.add(
                "bootstrap.model_A_create_roles",
                PASS if not a else FAIL,
                "ok" if not a else "; ".join(p[:140] for p in a),
            )
            rep.add(
                "bootstrap.model_B_roles_external",
                PASS if not b else WARN,
                "ok (roles clinical_app and clinical_retention exist with LOGIN)"
                if not b
                else "needs the two roles created by an administrator first: " + "; ".join(p[:120] for p in b),
            )
        except ImportError:
            rep.add(
                "bootstrap.preflight",
                NA,
                "run from the repository root with PYTHONPATH set to import clinical.bootstrap",
            )

        if not can_create_schema:
            rep.add("probe.stopped", FAIL, "cannot create a scratch schema; remaining probes need it")
            return
        c.execute(f'CREATE SCHEMA "{schema}"')
        try:
            c.execute(f'CREATE TABLE "{schema}".a (id int PRIMARY KEY, v int)')
            c.execute(f'CREATE TABLE "{schema}".b (id int PRIMARY KEY, a_id int)')
            c.execute(f'INSERT INTO "{schema}".a SELECT g, g FROM generate_series(1, 1000) g')

            # ── transactions and DDL ─────────────────────────────────────────
            with psycopg.connect(dsn, prepare_threshold=None) as t:
                t.execute(f'CREATE TABLE "{schema}".tx (x int)')
                t.rollback()
            exists = c.execute("SELECT to_regclass(%s)", (f'"{schema}".tx',)).fetchone()[0]
            rep.add(
                "transaction.ddl_is_transactional",
                PASS if exists is None else FAIL,
                "a rolled-back CREATE TABLE left nothing" if exists is None else "DDL was not rolled back",
            )

            # ── index creation and validation ────────────────────────────────
            try:
                c.execute(f'CREATE INDEX CONCURRENTLY a_v ON "{schema}".a (v)')
                valid = c.execute(
                    "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = %s AND c.relname = 'a_v'",
                    (schema,),
                ).fetchone()
                rep.add(
                    "index.create_concurrently",
                    PASS if valid and valid[0] else FAIL,
                    "built outside a transaction and valid (the audit-index prerequisite)",
                )
            except psycopg.Error as e:
                rep.add(
                    "index.create_concurrently",
                    FAIL,
                    f"{type(e).__name__} {getattr(e, 'sqlstate', '')}: {str(e).splitlines()[0][:120]}",
                )
            try:
                c.execute(
                    f'ALTER TABLE "{schema}".b ADD CONSTRAINT b_fk FOREIGN KEY (a_id) REFERENCES "{schema}".a (id)'
                )
                conval = c.execute(
                    "SELECT convalidated FROM pg_constraint WHERE conname = 'b_fk' AND connamespace = %s::regnamespace",
                    (f'"{schema}"',),
                ).fetchone()
                rep.add("constraint.add_foreign_key", PASS if conval and conval[0] else FAIL, "added and validated")
            except psycopg.Error as e:
                rep.add("constraint.add_foreign_key", FAIL, f"{type(e).__name__}: {str(e).splitlines()[0][:120]}")

            # ── lock timeout semantics ───────────────────────────────────────
            holder = psycopg.connect(dsn, prepare_threshold=None)
            waiter = psycopg.connect(dsn, prepare_threshold=None)
            result: dict = {}
            try:
                holder.execute(f'UPDATE "{schema}".a SET v = v WHERE id = 1')  # ROW EXCLUSIVE held, uncommitted

                def contend():
                    t0 = time.monotonic()
                    try:
                        waiter.execute("SELECT set_config('lock_timeout', '1s', true)")
                        waiter.execute(f'LOCK TABLE "{schema}".a IN SHARE ROW EXCLUSIVE MODE')
                        result["state"] = "no error"
                    except psycopg.Error as e:
                        result["state"] = getattr(e, "sqlstate", "?")
                    result["dt"] = time.monotonic() - t0

                th = threading.Thread(target=contend, daemon=True)
                th.start()
                th.join(8)
                if th.is_alive():
                    rep.add(
                        "lock_timeout.transaction_local",
                        NA,
                        "a second concurrent transaction could not even start within 8 s: this endpoint serves one server connection at a time "
                        "(a pool of one?). Lock waits are then queued by the pooler, not by PostgreSQL, so lock_timeout cannot be exercised here",
                    )
                else:
                    state, dt = result.get("state"), result.get("dt", 0.0)
                    rep.add(
                        "lock_timeout.transaction_local",
                        PASS if state == "55P03" and 0.8 <= dt <= 3.0 else FAIL,
                        f"SET LOCAL via set_config -> SQLSTATE {state} after {dt:.1f}s (expected 55P03 near 1s)",
                    )
            finally:
                holder.rollback()
                holder.close()
                try:
                    waiter.rollback()
                except Exception:  # noqa: BLE001
                    pass
                waiter.close()

            # ── advisory locks ───────────────────────────────────────────────
            key = 0x6E70_0001
            a_conn = psycopg.connect(dsn, prepare_threshold=None)
            b_conn = psycopg.connect(dsn, prepare_threshold=None)
            outcome: dict = {}
            try:
                a_conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))

                def second():
                    try:
                        outcome["got"] = b_conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (key,)).fetchone()[0]
                    except Exception as e:  # noqa: BLE001
                        outcome["err"] = str(e).splitlines()[0][:100]

                th = threading.Thread(target=second)
                th.start()
                th.join(6)
                if th.is_alive():
                    verdict = (
                        PASS,
                        "second client QUEUED behind the first (a pooler with a pool of one holds it): exclusion holds",
                    )
                elif outcome.get("got") is False:
                    verdict = (PASS, "second client was refused the transaction-scoped lock while the first held it")
                elif outcome.get("got") is True:
                    verdict = (
                        FAIL,
                        "BOTH clients obtained the same transaction advisory lock: the runner's mutual exclusion would be silently absent (a pooler is sharing one server session)",
                    )
                else:
                    verdict = (FAIL, f"unexpected: {outcome}")
                rep.add("advisory_lock.transaction_exclusion", *verdict)
            finally:
                a_conn.rollback()
                if outcome.get("got") is not None or True:
                    b_conn.rollback()
                a_conn.close()
                b_conn.close()

            # ── connection pooling ───────────────────────────────────────────
            try:
                mode = c.execute("SHOW pool_mode").fetchone()[0]
                rep.add(
                    "pooler.detected",
                    PASS if mode in ("session", "transaction", "statement") else WARN,
                    f"PgBouncer-style pooler, pool_mode={mode}",
                )
                if mode == "statement":
                    rep.add(
                        "pooler.mode_supported",
                        FAIL,
                        "statement pooling cannot hold a transaction: migrations cannot run through it",
                    )
            except psycopg.Error:
                rep.add(
                    "pooler.detected",
                    NA,
                    "no PgBouncer-style `SHOW pool_mode` answer: direct connection, or a pooler this probe cannot identify",
                )
            try:
                with psycopg.connect(dsn) as p:  # default prepared statements ON
                    for _ in range(7):  # psycopg prepares after 5 executions
                        p.execute("SELECT 1").fetchone()
                rep.add(
                    "pooler.prepared_statements_default",
                    PASS,
                    "server-side prepared statements work on this path (the runner disables them anyway: prepare_threshold=None)",
                )
            except psycopg.Error as e:
                rep.add(
                    "pooler.prepared_statements_default",
                    WARN,
                    f"fail with default settings ({str(e).splitlines()[0][:80]}): the repository's migration/bootstrap commands already connect with prepare_threshold=None; check the APPLICATION's DSN path",
                )

            # ── visibility, session limits ───────────────────────────────────
            vis = c.execute(
                "SELECT pg_has_role(current_user, 'pg_read_all_stats', 'MEMBER') OR (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)"
            ).fetchone()[0]
            rep.add(
                "diagnostics.see_other_sessions",
                PASS if vis else WARN,
                "can see other roles' sessions (blocker diagnostics complete)"
                if vis
                else "cannot see other roles' sessions: the runner's blocker report and --preflight will say so and be incomplete",
            )
            for guc in (
                "statement_timeout",
                "idle_in_transaction_session_timeout",
                "lock_timeout",
                "transaction_timeout",
            ):
                try:
                    val = c.execute(f"SHOW {guc}").fetchone()[0]
                except psycopg.Error:
                    continue
                low = val not in ("0", "0ms")
                rep.add(
                    f"setting.{guc}",
                    WARN
                    if (
                        low
                        and guc in ("statement_timeout", "idle_in_transaction_session_timeout", "transaction_timeout")
                    )
                    else PASS,
                    f"{guc}={val}"
                    + (
                        " (a low value can cancel a long migration step such as an index build or FK validation)"
                        if low and guc != "lock_timeout"
                        else ""
                    ),
                )
            # ── temp privilege (migration 0010) ──────────────────────────────
            if owns_db or sup:
                rep.add("privilege.revoke_temporary", PASS, "role can REVOKE on the database it owns (migration 0010)")
            else:
                rep.add(
                    "privilege.revoke_temporary",
                    WARN,
                    "role does not own the database: run migrations as the owner (or a member of its owner role)",
                )
        finally:
            c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            gone = c.execute("SELECT to_regnamespace(%s)", (f'"{schema}"',)).fetchone()[0]
            rep.add(
                "cleanup.scratch_schema_dropped",
                PASS if gone is None else FAIL,
                "scratch schema removed" if gone is None else f"schema {schema} remains: drop it by hand",
            )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--yes-create-and-drop-a-scratch-schema", action="store_true")
    ap.add_argument("--dsn", default=os.environ.get("GEPER_COMPAT_DSN"))
    args = ap.parse_args(argv)
    if not args.yes_create_and_drop_a_scratch_schema:
        sys.exit("refusing: pass --yes-create-and-drop-a-scratch-schema to confirm the target is disposable")
    if not args.dsn:
        sys.exit("set GEPER_COMPAT_DSN (or --dsn)")
    rep = Report()
    probe(args.dsn, rep)
    print(
        f"\n{len(rep.rows)} probes: "
        + ", ".join(f"{s}={sum(1 for r in rep.rows if r[1] == s)}" for s in (PASS, WARN, FAIL, NA))
    )
    return 1 if rep.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
