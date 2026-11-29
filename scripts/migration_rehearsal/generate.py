"""
scripts/migration_rehearsal/generate.py
───────────────────────────────────────
SYNTHETIC DATA ONLY. Builds a database at schema version 11 (migrations 0001-0011 applied by the repository's own runner)
and fills it with generated rows at a chosen scale, so migrations 0012 and 0013 can be rehearsed against realistic table
sizes. Nothing here reads, copies or resembles patient data: every name, email and path is a counter or a random hex string.

    python scripts/migration_rehearsal/generate.py --dsn postgresql://USER:PW@HOST:PORT/DBNAME --scale 1.0

The target database must already exist and be EMPTY, and must be on a server you are free to destroy (the script refuses
anything that is not empty). `--scale 1.0` is the profile in README.md (about 2 M sessions, 1 M orders, 10 M audit rows).
Row counts are a pure function of --scale, so a rehearsal can be reproduced.
"""

from __future__ import annotations

import argparse
import sys
import time

PROFILE = {  # rows at scale 1.0
    "users": 6000,  # multiple of 3 (three organisations)
    "patients": 600000,
    "tests": 3000,  # multiple of 3
    "genes_per_test": 50,
    "orders": 1000000,
    "samples": 1200000,
    "fastq_sets": 600000,
    "sessions": 2000000,
    "live_sessions": 3000,
    "audit_log": 10000000,
}
ORGS = 3


def counts(scale: float) -> dict:
    out = {}
    for key, base in PROFILE.items():
        n = max(int(base * scale), 3 if key in ("users", "tests") else 1)
        if key in ("users", "tests"):
            n = max(3, (n // 3) * 3)
        out[key] = n
    out["live_sessions"] = min(out["live_sessions"], out["users"] * 2)
    return out


def _timed(label: str, connection, sql: str, params=()) -> None:
    t0 = time.monotonic()
    connection.execute(sql, params)
    connection.commit()
    print(f"  {label:<28} {time.monotonic() - t0:7.1f}s", flush=True)


def build(dsn: str, scale: float) -> dict:
    import psycopg

    from clinical import migrate

    c = counts(scale)
    with psycopg.connect(dsn) as conn:
        if conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0]:
            sys.exit("refusing: the target database is not empty")
        missing = [
            r
            for r in ("clinical_app", "clinical_retention")
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()
        ]
        if missing:
            sys.exit(
                f"roles {missing} do not exist: run `python -m clinical.bootstrap` against this database first (README.md)"
            )
        migrations = tuple(m for m in migrate.discover() if m.version <= 11)
        migrate.migrate(conn, migrations)
        conn.commit()
        conn.execute("SET synchronous_commit = off")
        conn.execute("SET maintenance_work_mem = '512MB'")
        conn.execute("SET temp_file_limit = '12GB'")  # a bad plan must fail loudly, not fill the disk
        print(f"schema at 0011 built; generating {c}", flush=True)

        _timed(
            "organisations",
            conn,
            "INSERT INTO organisations (org_id, name, created_at) SELECT gen_random_uuid(), 'synthetic org ' || g, now() FROM generate_series(0, %s) g",
            (ORGS - 1,),
        )
        conn.execute(
            "CREATE TEMP TABLE _o AS SELECT (row_number() OVER (ORDER BY name) - 1)::int AS o, org_id FROM organisations"
        )
        _timed(
            "users",
            conn,
            "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, created_at, updated_at) "
            "SELECT gen_random_uuid(), _o.org_id, 'user' || g || '@synthetic.invalid', 'x', now(), now(), now() "
            "FROM generate_series(0, %s) g JOIN _o ON _o.o = g %% %s",
            (c["users"] - 1, ORGS),
        )
        # idx -> (user_id, org): users are numbered so that org index = idx % 3
        conn.execute(
            "CREATE TEMP TABLE _u AS SELECT (row_number() OVER (ORDER BY o.o, u.email) - 1)::int AS k, u.user_id, u.org_id, o.o AS o "
            "FROM users u JOIN _o o USING (org_id)"
        )
        conn.execute("CREATE INDEX ON _u (o, k)")
        conn.execute("ANALYZE _u")
        per_org = c["users"] // ORGS
        # an admin per user, so the table sizes match
        _timed(
            "role_assignments",
            conn,
            "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) "
            "SELECT u.user_id, u.org_id, 'Orderer', first.user_id, now() FROM _u u "
            "JOIN LATERAL (SELECT user_id FROM _u f WHERE f.o = u.o ORDER BY k LIMIT 1) first ON true",
        )
        conn.execute("CREATE TEMP TABLE _uo AS SELECT o, array_agg(user_id ORDER BY k) AS ids FROM _u GROUP BY o")
        conn.execute("ANALYZE _uo")
        conn.execute("ANALYZE _o")
        _timed(
            "patients",
            conn,
            "INSERT INTO patients (patient_id, org_id, name, dob, sex, created_at) "
            "SELECT gen_random_uuid(), _o.org_id, 'Synthetic Patient ' || g, date '1950-01-01' + (g %% 25000), "
            "(ARRAY['M','F','O','U'])[1 + g %% 4], now() - (g %% 900) * interval '1 day' FROM generate_series(0, %s) g JOIN _o ON _o.o = g %% %s",
            (c["patients"] - 1, ORGS),
        )
        conn.execute(
            "CREATE TEMP TABLE _p AS SELECT (row_number() OVER (ORDER BY created_at, name) - 1)::int AS k, patient_id, org_id "
            "FROM patients"
        )
        conn.execute("CREATE INDEX ON _p (k)")
        conn.execute("ANALYZE _p")
        # one active consent per patient
        _timed(
            "consents",
            conn,
            "INSERT INTO consents (consent_id, patient_id, org_id, scope, recorded_by, recorded_at) "
            "SELECT gen_random_uuid(), p.patient_id, p.org_id, 'germline', uo.ids[1 + (p.k %% %s)], now() "
            "FROM _p p JOIN _o ON _o.org_id = p.org_id JOIN _uo uo ON uo.o = _o.o",
            (per_org,),
        )
        conn.execute("CREATE TEMP TABLE _c AS SELECT consent_id, patient_id FROM consents")
        conn.execute("CREATE INDEX ON _c (patient_id)")
        conn.execute("ANALYZE _c")
        _timed(
            "tests",
            conn,
            "INSERT INTO tests (test_id, org_id, name, assembly, approved_by, approved_at, created_at) "
            "SELECT gen_random_uuid(), _o.org_id, 'Synthetic panel ' || g, 'GRCh38', uo.ids[1], now(), now() "
            "FROM generate_series(0, %s) g JOIN _o ON _o.o = g %% %s JOIN _uo uo ON uo.o = _o.o",
            (c["tests"] - 1, ORGS),
        )
        conn.execute(
            "CREATE TEMP TABLE _t AS SELECT (row_number() OVER (PARTITION BY org_id ORDER BY name) - 1)::int AS k, test_id, org_id FROM tests"
        )
        conn.execute("CREATE INDEX ON _t (org_id, k)")
        conn.execute("CREATE TEMP TABLE _tn AS SELECT org_id, count(*)::int AS n FROM tests GROUP BY org_id")
        conn.execute("ANALYZE _t")
        conn.execute("ANALYZE _tn")
        _timed(
            "test_genes",
            conn,
            "INSERT INTO test_genes (gene_id, test_id, gene, added_at, added_by) "
            "SELECT gen_random_uuid(), t.test_id, 'GENE' || g, now(), uo.ids[1] FROM tests t "
            "JOIN _o ON _o.org_id = t.org_id JOIN _uo uo ON uo.o = _o.o CROSS JOIN generate_series(1, %s) g",
            (PROFILE["genes_per_test"],),
        )
        _timed(
            "orders",
            conn,
            "INSERT INTO orders (order_id, patient_id, org_id, test_id, required_scope, ordered_by, consent_id, state, created_at) "
            "SELECT gen_random_uuid(), p.patient_id, p.org_id, t.test_id, 'germline', uo.ids[1 + (g %% %s)], c.consent_id, "
            "(ARRAY['draft','placed','sample_awaited','in_progress','reported','closed'])[1 + g %% 6], now() - (g %% 700) * interval '1 hour' "
            "FROM generate_series(0, %s) g "
            "JOIN _p p ON p.k = g %% (SELECT count(*) FROM _p) "
            "JOIN _c c ON c.patient_id = p.patient_id "
            "JOIN _o ON _o.org_id = p.org_id JOIN _uo uo ON uo.o = _o.o "
            "JOIN _tn ON _tn.org_id = p.org_id "
            "JOIN _t t ON t.org_id = p.org_id AND t.k = (g / %s) %% _tn.n",
            (per_org, c["orders"] - 1, ORGS),
        )
        conn.execute(
            "CREATE TEMP TABLE _ord AS SELECT (row_number() OVER (ORDER BY created_at, order_id) - 1)::int AS k, order_id, org_id, ordered_by FROM orders"
        )
        conn.execute("CREATE INDEX ON _ord (k)")
        conn.execute("ANALYZE _ord")
        _timed(
            "samples",
            conn,
            "INSERT INTO samples (sample_id, order_id, org_id, type, collected_at, collected_by, created_at) "
            "SELECT gen_random_uuid(), o.order_id, o.org_id, (ARRAY['blood','saliva','tissue','dna'])[1 + g %% 4], now(), o.ordered_by, now() "
            "FROM generate_series(0, %s) g JOIN _ord o ON o.k = g %% (SELECT count(*) FROM _ord)",
            (c["samples"] - 1,),
        )
        conn.execute(
            "CREATE TEMP TABLE _s AS SELECT (row_number() OVER (ORDER BY sample_id) - 1)::int AS k, sample_id, org_id FROM samples"
        )
        conn.execute("CREATE INDEX ON _s (k)")
        conn.execute("ANALYZE _s")
        _timed(
            "fastq_sets",
            conn,
            "INSERT INTO fastq_sets (org_id, sample_id, r1_path, r2_path, r1_checksum, r2_checksum, detected_at) "
            "SELECT s.org_id, s.sample_id, '/synthetic/' || g || '_R1.fastq.gz', '/synthetic/' || g || '_R2.fastq.gz', "
            "md5('a' || g), md5('b' || g), now() FROM generate_series(0, %s) g JOIN _s s ON s.k = g %% (SELECT count(*) FROM _s)",
            (c["fastq_sets"] - 1,),
        )
        _timed(
            "sessions (history)",
            conn,
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, ip_address, user_agent) "
            "SELECT u.user_id, u.org_id, now() - (g %% 900 + 2) * interval '1 day', now() - (g %% 900 + 1) * interval '1 day', "
            "now() - (g %% 900 + 1) * interval '1 day', 30, '10.0.0.1', 'synthetic' FROM generate_series(0, %s) g JOIN _u u ON u.k = g %% %s",
            (c["sessions"] - 1, c["users"]),
        )
        _timed(
            "sessions (live)",
            conn,
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, user_agent) "
            "SELECT u.user_id, u.org_id, now(), now() + interval '23 hours', now(), 30, 'rehearsal-live' "
            "FROM generate_series(0, %s) g JOIN _u u ON u.k = g %% %s",
            (c["live_sessions"] - 1, c["users"]),
        )
        _timed(
            "audit_log",
            conn,
            'INSERT INTO audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details) '
            "SELECT u.org_id, u.user_id, now() - (g %% 730) * interval '1 day' - (g %% 86400) * interval '1 second', 'Orderer', "
            "(ARRAY['session_validated','order_created','sample_received','report_viewed','login'])[1 + g %% 5], 'order', md5(g::text), 'success', "
            "jsonb_build_object('n', g) FROM generate_series(0, %s) g JOIN _u u ON u.k = g %% %s",
            (c["audit_log"] - 1, c["users"]),
        )
        conn.execute("SET synchronous_commit = on")
        conn.commit()
        t0 = time.monotonic()
        conn.autocommit = True
        conn.execute("ANALYZE")
        print(f"  ANALYZE                      {time.monotonic() - t0:7.1f}s", flush=True)
        sizes = conn.execute(
            "SELECT relname, reltuples::bigint, pg_size_pretty(pg_total_relation_size(oid)) FROM pg_class "
            "WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND relname IN "
            "('users','sessions','orders','samples','tests','test_genes','audit_log','fastq_sets','patients','consents') ORDER BY relname"
        ).fetchall()
    return {"counts": c, "tables": [(r[0], r[1], r[2]) for r in sizes]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--scale", type=float, default=1.0)
    args = ap.parse_args(argv)
    info = build(args.dsn, args.scale)
    print(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
