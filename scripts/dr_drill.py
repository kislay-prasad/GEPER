#!/usr/bin/env python3
"""
A REHEARSAL of the disaster-recovery procedure (docs/review/DISASTER_RECOVERY_RUNBOOK.md) on SCRATCH infrastructure, with timings.

    CLINICAL_TEST_DSN=postgresql://postgres:PW@127.0.0.1:PORT/postgres  (a SCRATCH PostgreSQL superuser; the drill creates and drops databases
                                                                       named agent_db* or dr_drill*; it DROPS and restores --source-db)
    DR_DRILL_EMULATOR=http://127.0.0.1:PORT                             (a LOOPBACK moto server; AWS_* = the dummy value `testing`)
    python scripts/dr_drill.py --reports 200 --json-out drill.json

Everything it touches is synthetic: random identifiers, a few bytes per object, rows written with session_replication_role = replica so no
clinical data, user or report is needed. It labels every result EMULATED. It rehearses: build -> verify -> logical backup -> restore (pg_restore
--create) -> `clinical.migrate --verify` -> verify against the ORIGINAL bucket -> database restored to an EARLIER point than the bucket
(orphans) -> a bucket COPY with new version ids -> verify fails -> remap dry run -> audited apply -> verify clean. It does not touch the Docker
daemon, a hospital database or real S3.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

FAR = dt.datetime(2040, 1, 1, tzinfo=dt.timezone.utc)
KINDS = (("results-json", "results_json"), ("full-pdf", "full_pdf"), ("short-pdf", "short_pdf"))


def timed(results, name, fn):
    t0 = time.monotonic()
    value = fn()
    results["timings_s"][name] = round(time.monotonic() - t0, 2)
    return value


def sh(cmd, env=None, check=True):
    done = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, **(env or {})})
    if check and done.returncode != 0:
        raise SystemExit(f"command failed ({done.returncode}): {' '.join(cmd[:4])}...\n{done.stderr[-600:]}")
    return done


def dsn_for(base: str, db: str) -> str:
    import psycopg.conninfo as ci

    return ci.make_conninfo(base, dbname=db)


def find_parents(conn_dsn):
    """The seeded database (see `W6_DR_SEED` in clinical/tests/w6_dr_checks.py) holds one organisation, users and a report created through the
    data layer; further reports are CLONES of that report row, so every foreign key of a restore holds without hand-built parents."""
    import psycopg

    with psycopg.connect(conn_dsn) as c:
        row = c.execute("SELECT r.org_id, r.id, r.created_by FROM reports r ORDER BY r.created_at LIMIT 1").fetchone()
    if row is None:
        raise SystemExit("the source database holds no report: seed it first (W6_DR_SEED=1 pytest -o python_files='w6_*.py' clinical/tests/w6_dr_checks.py -k seed)")
    return row


def add_reports(parents, conn_dsn, store, n):
    import psycopg

    from clinical import artifact_store as astore

    org, base_report, user = parents
    made = []
    with psycopg.connect(conn_dsn, autocommit=True) as c:
        for _ in range(n):
            report = uuid.uuid4()
            c.execute("CREATE TEMP TABLE IF NOT EXISTS drill_clone AS SELECT * FROM reports WHERE false")
            c.execute("TRUNCATE drill_clone")
            c.execute("INSERT INTO drill_clone SELECT * FROM reports WHERE id = %s", (base_report,))
            c.execute("UPDATE drill_clone SET id = %s", (report,))
            c.execute("INSERT INTO reports SELECT * FROM drill_clone")
            cols = {}
            for kind, prefix in KINDS:
                body = f"%PDF drill {kind} {report}".encode()
                digest = hashlib.sha256(body).hexdigest()
                key = f"final/{org}/{report}/{kind}/{digest}"
                ref = astore.verified_put(store, key, body, FAR)
                cols[prefix] = (key, ref.version_id, len(body), digest)
            c.execute(
                "INSERT INTO report_final_artifacts (org_id, report_id, document_sha256, content_hash, store_id, lock_mode, retain_until_initial, "
                "results_json_key, results_json_version_id, results_json_size, results_json_sha256, "
                "full_pdf_key, full_pdf_version_id, full_pdf_size, full_pdf_sha256, "
                "short_pdf_key, short_pdf_version_id, short_pdf_size, short_pdf_sha256, "
                "renderer_version, rendered_by, rendered_at, verified_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now(),now())",
                (org, report, "d" * 64, "c" * 64, store.store_id, "GOVERNANCE", FAR, *cols["results_json"], *cols["full_pdf"], *cols["short_pdf"], "drill/1", user),
            )
            made.append(str(report))
    return made


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", type=int, default=200)
    ap.add_argument("--newer", type=int, default=20, help="reports written AFTER the backup (objects the restored database does not know)")
    ap.add_argument("--source-db", default="agent_db", help="a SCRATCH database seeded with one report; the drill DROPS and RESTORES it")
    ap.add_argument("--json-out")
    args = ap.parse_args()
    if os.environ.get("CLINICAL_TEST_DB_DISPOSABLE") != "1" or not (args.source_db.startswith("agent_db") or args.source_db.startswith("dr_drill")):
        raise SystemExit("REFUSED: the drill drops and restores its source database; set CLINICAL_TEST_DB_DISPOSABLE=1 and use a scratch database (agent_db*, dr_drill*).")
    base = os.environ["CLINICAL_TEST_DSN"]
    emulator = os.environ["DR_DRILL_EMULATOR"]
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
    for name in ("AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3", "AWS_CA_BUNDLE"):
        os.environ.pop(name, None)
    import boto3
    import psycopg

    from clinical import artifact_store as astore
    import dr_verify_artifacts as dr

    results = {"label": "EMULATED (moto) + scratch PostgreSQL; synthetic objects (parents created through the data layer)", "reports": args.reports, "newer_reports": args.newer, "timings_s": {}, "steps": {}}
    s3 = astore.emulator_client(emulator)
    suffix = uuid.uuid4().hex[:6]
    src_bucket, copy_bucket = f"drill-src-{suffix}", f"drill-copy-{suffix}"
    s3.create_bucket(Bucket=src_bucket, ObjectLockEnabledForBucket=True)
    s3.create_bucket(Bucket=copy_bucket, ObjectLockEnabledForBucket=True)
    store = astore.S3ObjectStore(src_bucket, "GOVERNANCE", client=s3)
    store.store_id = f"s3-emulated:{src_bucket}"
    db = args.source_db
    admin = psycopg.connect(base, autocommit=True)
    db_dsn = dsn_for(base, db)
    tool = [sys.executable, str(ROOT / "scripts" / "dr_verify_artifacts.py")]
    common = ["--emulated-endpoint", emulator, "--region", "us-east-1"]
    env = {"PYTHONPATH": str(ROOT), "CLINICAL_BOOTSTRAP_DSN": db_dsn}

    def cli(*extra, check=False):
        return sh(tool + list(extra), env=env, check=check)

    try:
        parents = find_parents(db_dsn)
        made = timed(results, f"02_write_{args.reports}_reports_x3_objects", lambda: add_reports(parents, db_dsn, store, args.reports))
        done = timed(results, "03_verify_original_bucket", lambda: cli("verify", "--bucket", src_bucket, *common))
        results["steps"]["verify_original"] = {"exit": done.returncode, "summary": done.stdout.splitlines()[0]}
        dump = f"/tmp/{db}.drill.dump"
        timed(results, "04_pg_dump_Fc", lambda: sh(["pg_dump", "-Fc", "--create", "-f", dump, db_dsn]))
        results["steps"]["dump_bytes"] = os.path.getsize(dump)
        t_backup = dt.datetime.now(dt.timezone.utc)
        newer = add_reports(parents, db_dsn, store, args.newer)

        results["steps"]["rows_after_backup_lost_by_the_restore"] = len(newer)
        # DISASTER: the database is lost
        admin.execute(f'DROP DATABASE "{db}" WITH (FORCE)')
        timed(results, "05_pg_restore_create", lambda: sh(["pg_restore", "--create", "--exit-on-error", "-d", base, dump]))
        mig = timed(results, "06_migrate_verify_hard_step", lambda: sh([sys.executable, "-m", "clinical.migrate", "--verify"], env=env, check=False))
        results["steps"]["migrate_verify"] = {"exit": mig.returncode, "tail": (mig.stdout or mig.stderr).strip().splitlines()[-1:]}
        done = timed(results, "07_verify_restored_db_vs_original_bucket", lambda: cli("verify", "--bucket", src_bucket, *common, "--json-out", "/tmp/dr_orphans.json"))
        results["steps"]["verify_after_restore"] = {"exit": done.returncode, "summary": done.stdout.splitlines()[0]}
        rep = json.loads(pathlib.Path("/tmp/dr_orphans.json").read_text())
        classes = {}
        for o in rep["orphans"]:
            classes[o["class"]] = classes.get(o["class"], 0) + 1
        results["steps"]["orphan_classes"] = classes
        # a COPY of the bucket: same keys and bytes, new version ids
        def copy_all():
            n = 0
            for key, vid, _s in store.list_versions("final/"):
                data = store.read(key, vid)
                s3.put_object(Bucket=copy_bucket, Key=key, Body=data, ObjectLockMode="GOVERNANCE", ObjectLockRetainUntilDate=FAR)
                n += 1
            return n

        results["steps"]["objects_copied"] = timed(results, "08_copy_bucket_objects", copy_all)
        done = timed(results, "09_verify_against_the_copy", lambda: cli("verify", "--bucket", copy_bucket, *common, "--no-orphan-scan"))
        results["steps"]["verify_vs_copy"] = {"exit": done.returncode, "summary": done.stdout.splitlines()[0]}
        plan = f"/tmp/{db}.drill.plan.json"
        done = timed(results, "10_remap_dry_run", lambda: cli("remap-plan", "--bucket", src_bucket, "--copy-bucket", copy_bucket, "--plan-out", plan, *common))
        pl = json.loads(pathlib.Path(plan).read_text())
        results["steps"]["remap_plan"] = {"exit": done.returncode, "reports": len(pl["remap"]), "skipped": len(pl["skipped"]), "fingerprint": pl["fingerprint"][:16]}
        done = timed(results, "11_remap_apply", lambda: cli("remap-apply", "--plan", plan, "--confirm-plan-sha256", pl["fingerprint"], "--operator", "drill", "--i-have-a-database-backup",
                                                            "--copy-bucket", copy_bucket, *common))
        results["steps"]["remap_apply"] = {"exit": done.returncode, "out": done.stdout.strip().splitlines()[-1:], "err": done.stderr.strip().splitlines()[-2:]}
        done = timed(results, "12_verify_after_remap", lambda: cli("verify", "--bucket", copy_bucket, *common, "--no-orphan-scan"))
        results["steps"]["verify_after_remap"] = {"exit": done.returncode, "summary": done.stdout.splitlines()[0]}
        with psycopg.connect(db_dsn) as c:
            results["steps"]["audit_rows_written"] = c.execute("SELECT count(*) FROM audit_log WHERE action = %s", (dr.AUDIT_ACTION,)).fetchone()[0]
        results["rpo_note"] = f"logical backup taken {t_backup.isoformat()}; {len(newer)} report rows written after it were lost by the restore (their objects remain, locked)"
        results["total_rto_s_logical_path"] = round(sum(results["timings_s"][k] for k in ("05_pg_restore_create", "06_migrate_verify_hard_step", "07_verify_restored_db_vs_original_bucket")), 2)
        results["total_rto_s_with_bucket_copy_remap"] = round(results["total_rto_s_logical_path"] + sum(results["timings_s"][k] for k in ("09_verify_against_the_copy", "10_remap_dry_run", "11_remap_apply", "12_verify_after_remap")), 2)
    finally:
        for p in (f"/tmp/{db}.drill.dump", f"/tmp/{db}.drill.plan.json", "/tmp/dr_orphans.json"):
            pathlib.Path(p).unlink(missing_ok=True)
    out = json.dumps(results, indent=2, default=str)
    print(out)
    if args.json_out:
        pathlib.Path(args.json_out).write_text(out + "\n", encoding="utf-8")
    del boto3, made
    return 0


if __name__ == "__main__":
    sys.exit(main())
