#!/usr/bin/env python3
"""
Disaster-recovery consistency tool for the PAIR "PostgreSQL + final-artefact bucket" (VF-10; B7).

PostgreSQL pins, per final signed report, three object keys + VERSION IDS + SHA-256 + sizes (`report_final_artifacts`). After a
restore of the database and/or the bucket those references must be proven again, and, if the objects were copied to another bucket
(version ids differ), re-pointed. Three subcommands. The first two never write anything; `apply` is the only writer, is refused
without an explicit flag and a plan fingerprint, and rewrites ONLY `*_version_id` (and `store_id`) after re-verifying every hash.

  verify  --dsn DSN --bucket B [--prefix P] [--region R] [--json-out F]
      Every row's key + version id + hash + size is read from the bucket and re-hashed. Reports, in BOTH directions: rows whose object is
      missing / corrupt / unavailable, lock or retention or legal-hold mismatches, and objects under `final/` that no row references
      (ORPHANS, classified: report unknown to the restored database / report known but without a final row / row belongs to another
      store). Read-only database transaction. Exit 0 consistent, 1 inconsistent, 2 refused.

  chain   --dsn DSN
      DATABASE-ONLY chain checks after a restore, per final row (no bucket needed): the final record's seal equals `reports.content_hash`; its
      `document_sha256` equals the canonical hash of the stored `interpretations.run_document` (`clinical.report_binding`); the hashes recorded in
      `report_presented_artifacts` (if any) equal the final record's; the report is in a state that has a final record (approved/released).
      This is NOT `verify_report_integrity`: it does not recompute the approval seal over the claim rows (the application does that at finalise and
      release; there is no bulk route for it, see the runbook). Read-only. Exit 0 consistent, 1 not.

  remap-plan  --dsn DSN --bucket SOURCE_OR_ANY --copy-bucket COPY [--copy-prefix P] [--plan-out F]
      DRY RUN. For every row that does not verify in the COPY bucket, finds the version(s) of the SAME key in the copy whose bytes hash to the
      recorded SHA-256 and size, and proposes the new version ids. A report is proposed only when all three of its objects resolve, the copy
      holds an Object Lock on each, and its retention is not shorter than first release + retention days (or --extend-retention is given).
      Writes a plan file with a fingerprint. Nothing is changed.

  remap-apply --dsn DSN --plan F --confirm-plan-sha256 FINGERPRINT --operator NAME --i-have-a-database-backup --copy-bucket COPY ...
      AUDITED APPLY. Re-verifies every proposed object (hash, size, lock) in the copy immediately before the write; then, in ONE database
      transaction, per report: compare-and-set UPDATE of the three version ids (and store_id) where the row still holds the OLD version ids,
      and one `audit_log` row (action `dr_final_artifact_version_remap`, old and new ids, hashes, operator, plan fingerprint). A mismatch of
      any kind aborts the whole transaction. Keys, sizes and hashes are never changed: an object whose bytes differ can never be adopted.

WHY AN IN-PLACE UPDATE AND NOT A NEW TABLE: `report_final_artifacts` has UNIQUE (org_id, report_id), so a second row cannot be appended, and a
remap table would need a migration (clinical_app has only SELECT/INSERT on the table, so the APPLICATION cannot do this; only the table owner /
DBA can, which is the intended authority). The history is kept in the append-only `audit_log` (the repository's existing mechanism, the same one
the application writes its own events to) plus a JSON remap record written beside the plan. NO MIGRATION IS REQUIRED.

REQUIRED ENVIRONMENT. psycopg (the application's own driver), boto3 (declared dependency); the ordinary AWS credential chain with the READ
actions of docs/review/s3/auditor_doctor_policy.json plus `s3:GetObjectVersion`, `s3:GetObjectRetention`, `s3:GetObjectLegalHold`,
`s3:ListBucketVersions` on the bucket (a DR-reader role; docs/review/DISASTER_RECOVERY_RUNBOOK.md); for `--extend-retention` or
`--mirror-legal-holds` additionally `s3:PutObjectRetention` / `s3:PutObjectLegalHold` on the COPY bucket. AWS_ENDPOINT_URL* must NOT be set
(refused). `--emulated-endpoint http://127.0.0.1:PORT` runs against a loopback emulator and labels the output EMULATED.

The database connection must see EVERY organisation's rows: use the table owner / the administrative DSN (row-level security would otherwise hide
rows; the tool refuses a connection that cannot read the table's row count it expects from the catalogue).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import platform
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parents[1]
KINDS = ("results-json", "full-pdf", "short-pdf")
COLUMN_PREFIX = {"results-json": "results_json", "full-pdf": "full_pdf", "short-pdf": "short_pdf"}
AUDIT_ACTION = "dr_final_artifact_version_remap"
OK, MISSING, CORRUPT, UNAVAILABLE = "OK", "MISSING", "CORRUPT", "UNAVAILABLE"


# ─────────────────────────────────────────────────────────────────────────────
# data
# ─────────────────────────────────────────────────────────────────────────────


def load_rows(conn: Any) -> List[Dict[str, Any]]:
    """Every row of report_final_artifacts (tombstoned ones included: their objects still exist), with the facts the checks need."""
    cols = ", ".join(f"{p}_key, {p}_version_id, {p}_size, {p}_sha256" for p in COLUMN_PREFIX.values())
    rows = conn.execute(
        f"SELECT org_id, report_id, store_id, lock_mode, retain_until_initial, tombstoned_at, {cols} "  # noqa: S608 -- constant names
        "FROM report_final_artifacts ORDER BY org_id, rendered_at, id"
    ).fetchall()
    release = {
        (r[0], r[1]): (r[2], r[3])
        for r in conn.execute(
            "SELECT e.org_id, e.report_id, MIN(e.released_at), MIN(rep.retention_days) FROM release_events e "
            "JOIN reports rep ON rep.org_id = e.org_id AND rep.id = e.report_id GROUP BY e.org_id, e.report_id"
        ).fetchall()
    }
    held = {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT p.org_id, p.report_id FROM report_legal_hold_events p WHERE p.event = 'placed' AND NOT EXISTS ("
            "SELECT 1 FROM report_legal_hold_events r WHERE r.org_id = p.org_id AND r.hold_id = p.hold_id AND r.event = 'released')"
        ).fetchall()
    }
    out = []
    for row in rows:
        refs = {}
        for index, kind in enumerate(KINDS):
            base = 6 + index * 4
            refs[kind] = {"key": row[base], "version_id": row[base + 1], "size": int(row[base + 2]), "sha256": row[base + 3]}
        released_at, retention_days = release.get((row[0], row[1]), (None, None))
        out.append(
            {
                "org_id": str(row[0]), "report_id": str(row[1]), "store_id": row[2], "lock_mode": row[3], "retain_until_initial": row[4],
                "tombstoned": row[5] is not None, "refs": refs, "released_at": released_at, "retention_days": retention_days,
                "hold": (row[0], row[1]) in held,
            }
        )
    return out


def known_report_ids(conn: Any) -> set:
    return {str(r[0]) for r in conn.execute("SELECT id FROM reports").fetchall()}


def required_retain_until(row: Dict[str, Any]) -> Optional[dt.datetime]:
    """First release + retention days, to WHOLE SECONDS: S3 keeps a retain-until date to the second, so a sub-second difference is not a shortfall."""
    if row["released_at"] is not None and row["retention_days"] is not None:
        return (row["released_at"] + dt.timedelta(days=int(row["retention_days"]))).replace(microsecond=0)
    return None


def check_object(store: Any, ref: Dict[str, Any]) -> Tuple[str, str]:
    from clinical import artifact_store as astore

    try:
        data = store.read(ref["key"], ref["version_id"])
    except astore.ArtifactObjectMissing:
        return MISSING, "no such key/version in this bucket"
    except astore.ArtifactStoreError as exc:
        return UNAVAILABLE, type(exc).__name__
    if len(data) != ref["size"] or hashlib.sha256(data).hexdigest() != ref["sha256"]:
        return CORRUPT, "bytes do not match the recorded SHA-256 / size"
    return OK, ""


def verify(rows: List[Dict[str, Any]], store: Any, known_reports: Optional[set] = None, scan_orphans: bool = True) -> Dict[str, Any]:
    from clinical import artifact_store as astore

    report: Dict[str, Any] = {"rows": [], "orphans": [], "counts": {"rows": len(rows), "objects_checked": 0, OK: 0, MISSING: 0, CORRUPT: 0, UNAVAILABLE: 0,
                                                                     "not_locked": 0, "retention_short": 0, "hold_mismatch": 0, "foreign_store_id": 0}}
    referenced = set()
    for row in rows:
        entry: Dict[str, Any] = {"org_id": row["org_id"], "report_id": row["report_id"], "tombstoned": row["tombstoned"], "kinds": {}, "flags": []}
        need = required_retain_until(row)
        if getattr(store, "store_id", None) and row["store_id"] != store.store_id:
            entry["flags"].append(f"store_id_recorded_as {row['store_id']} but verifying against {store.store_id}")
            report["counts"]["foreign_store_id"] += 1
        for kind in KINDS:
            ref = row["refs"][kind]
            referenced.add((ref["key"], ref["version_id"]))
            status, detail = check_object(store, ref)
            report["counts"]["objects_checked"] += 1
            report["counts"][status] += 1
            entry["kinds"][kind] = {"status": status, "detail": detail, "key": ref["key"], "version_id": ref["version_id"]}
            if status != OK:
                continue
            try:
                head = store.head(ref["key"], ref["version_id"])
            except astore.ArtifactStoreError:
                entry["flags"].append(f"{kind}: lock state unreadable")
                continue
            if not head.lock_mode or head.retain_until is None:
                entry["flags"].append(f"{kind}: NOT LOCKED")
                report["counts"]["not_locked"] += 1
            elif need is not None and head.retain_until < need:
                entry["flags"].append(f"{kind}: retention {head.retain_until.isoformat()} shorter than required {need.isoformat()}")
                report["counts"]["retention_short"] += 1
            if head.legal_hold != row["hold"]:
                entry["flags"].append(f"{kind}: legal hold database={row['hold']} store={head.legal_hold}")
                report["counts"]["hold_mismatch"] += 1
        report["rows"].append(entry)
    if scan_orphans:
        orgs = sorted({r["org_id"] for r in rows})
        seen_prefixes = [f"final/{o}/" for o in orgs] or ["final/"]
        listed: Dict[Tuple[str, str], int] = {}
        for prefix in seen_prefixes:
            for key, version_id, size in store.list_versions(prefix):
                listed[(key, version_id)] = size
        # an object under a prefix of an organisation the database does not know at all is also an orphan: scan the whole `final/` too
        for key, version_id, size in store.list_versions("final/"):
            listed[(key, version_id)] = size
        for (key, version_id), size in sorted(listed.items()):
            if (key, version_id) in referenced:
                continue
            parts = key.split("/")
            report_id = parts[2] if len(parts) >= 5 and parts[0] == "final" else None
            if known_reports is None or report_id is None:
                kind_of_orphan = "unclassified"
            elif report_id in known_reports:
                kind_of_orphan = "report_known_without_final_row_or_other_version"
            else:
                kind_of_orphan = "report_unknown_to_restored_database"
            report["orphans"].append({"key": key, "version_id": version_id, "size": size, "class": kind_of_orphan})
    report["counts"]["orphans"] = len(report["orphans"])
    bad = sum(report["counts"][k] for k in (MISSING, CORRUPT, UNAVAILABLE, "not_locked", "retention_short", "hold_mismatch"))
    report["consistent"] = bad == 0 and not any(e["flags"] for e in report["rows"])
    report["orphans_are_informational"] = True  # locked, unreferenced, harmless: reported, never deleted
    return report


def chain_check(conn: Any) -> Dict[str, Any]:
    """Database-only chain checks (see the module docstring). Returns {"rows": n, "problems": [..]}."""
    from clinical.report_binding import document_binding_sha256

    problems: List[Dict[str, str]] = []
    rows = conn.execute(
        "SELECT f.org_id, f.report_id, f.document_sha256, f.content_hash, f.results_json_sha256, f.full_pdf_sha256, f.short_pdf_sha256, "
        "r.content_hash, r.state, i.run_document, p.results_json_sha256, p.full_pdf_sha256, p.short_pdf_sha256, p.document_sha256 "
        "FROM report_final_artifacts f JOIN reports r ON r.org_id = f.org_id AND r.id = f.report_id "
        "JOIN interpretations i ON i.org_id = r.org_id AND i.id = r.interpretation_id "
        "LEFT JOIN report_presented_artifacts p ON p.org_id = f.org_id AND p.report_id = f.report_id AND p.tombstoned_at IS NULL"
    ).fetchall()
    for (org, report, doc_sha, seal, rj, fp, sp, report_seal, state, run_document, prj, pfp, psp, pdoc) in rows:
        label = {"org_id": str(org), "report_id": str(report)}
        if seal != report_seal:
            problems.append({**label, "problem": "final record seal differs from reports.content_hash"})
        if isinstance(run_document, (str, bytes)):
            run_document = json.loads(run_document)
        if document_binding_sha256(run_document) != doc_sha:
            problems.append({**label, "problem": "document_sha256 differs from the canonical hash of the stored run document"})
        if state not in ("approved", "released"):
            problems.append({**label, "problem": f"report state {state!r} cannot have a final record"})
        if prj is not None and (prj, pfp, psp, pdoc) != (rj, fp, sp, doc_sha):
            problems.append({**label, "problem": "recorded presented-artefact hashes differ from the final record"})
    return {"rows": len(rows), "problems": problems}


# ─────────────────────────────────────────────────────────────────────────────
# remap
# ─────────────────────────────────────────────────────────────────────────────


def plan_remap(rows: List[Dict[str, Any]], copy_store: Any, *, extend_retention: bool = False) -> Dict[str, Any]:
    from clinical import artifact_store as astore

    entries: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    unchanged = 0
    versions_by_key: Dict[str, List[str]] = {}
    for key, version_id, _size in copy_store.list_versions("final/"):  # one listing, not one per object
        versions_by_key.setdefault(key, []).append(version_id)
    for row in rows:
        need = required_retain_until(row)
        proposals: Dict[str, Dict[str, Any]] = {}
        reasons: List[str] = []
        all_ok_already = True
        for kind in KINDS:
            ref = row["refs"][kind]
            status, _ = check_object(copy_store, ref)
            if status == OK:
                proposals[kind] = {"old_version_id": ref["version_id"], "new_version_id": ref["version_id"], "unchanged": True}
                continue
            all_ok_already = False
            candidates = [(ref["key"], v) for v in versions_by_key.get(ref["key"], [])]
            good = []
            for _key, version_id in candidates:
                try:
                    data = copy_store.read(ref["key"], version_id)
                except astore.ArtifactStoreError:
                    continue
                if len(data) == ref["size"] and hashlib.sha256(data).hexdigest() == ref["sha256"]:
                    head = copy_store.head(ref["key"], version_id)
                    good.append((head.retain_until or dt.datetime.min.replace(tzinfo=dt.timezone.utc), version_id, head))
            if not good:
                reasons.append(f"{kind}: no version of {ref['key']} in the copy hashes to the recorded SHA-256 ({len(candidates)} version(s) found)")
                continue
            good.sort(key=lambda t: (t[0], t[1]))
            chosen = good[-1]  # the longest retention, then the highest version id: deterministic
            head = chosen[2]
            if not head.lock_mode:
                reasons.append(f"{kind}: the chosen copy version has NO Object Lock; an unlocked copy is not adopted")
                continue
            if need is not None and head.retain_until is not None and head.retain_until < need and not extend_retention:
                reasons.append(f"{kind}: copy retention {head.retain_until.isoformat()} is shorter than required {need.isoformat()} (use --extend-retention)")
                continue
            proposals[kind] = {
                "old_version_id": ref["version_id"], "new_version_id": chosen[1], "unchanged": False, "ambiguous_versions": len(good),
                "key": ref["key"], "sha256": ref["sha256"], "size": ref["size"], "copy_lock_mode": head.lock_mode,
                "copy_retain_until": head.retain_until.isoformat() if head.retain_until else None,
                "required_retain_until": need.isoformat() if need else None,
            }
        if all_ok_already:
            unchanged += 1
        elif len(proposals) == len(KINDS) and not reasons:
            entries.append({"org_id": row["org_id"], "report_id": row["report_id"], "old_store_id": row["store_id"], "new_store_id": copy_store.store_id,
                            "hold": row["hold"], "kinds": proposals})
        else:
            skipped.append({"org_id": row["org_id"], "report_id": row["report_id"], "reasons": reasons})
    body = {"format": 1, "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "copy_store_id": copy_store.store_id, "extend_retention": extend_retention,
            "remap": entries, "skipped": skipped, "already_consistent_reports": unchanged}
    body["fingerprint"] = fingerprint(body)
    return body


def fingerprint(plan: Dict[str, Any]) -> str:
    core = {k: v for k, v in plan.items() if k not in ("fingerprint", "created_utc", "label")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()


class RemapRefused(Exception):
    pass


def apply_plan(conn: Any, plan: Dict[str, Any], copy_store: Any, *, operator: str, mirror_holds: bool = False) -> Dict[str, Any]:
    """Re-verify, then ONE transaction: compare-and-set update + audit row per report. Raises RemapRefused (nothing changed) on any mismatch."""
    from clinical import artifact_store as astore

    if plan.get("fingerprint") != fingerprint(plan):
        raise RemapRefused("the plan file has been altered since it was written (fingerprint mismatch)")
    if plan["copy_store_id"] != copy_store.store_id:
        raise RemapRefused(f"the plan was made for {plan['copy_store_id']} but the target store is {copy_store.store_id}")
    # 1. re-verify every proposed object NOW (hash, size, lock) before touching the database
    for entry in plan["remap"]:
        for kind, p in entry["kinds"].items():
            if p.get("unchanged"):
                continue
            try:
                data = copy_store.read(p["key"], p["new_version_id"])
            except astore.ArtifactStoreError as exc:
                raise RemapRefused(f"{entry['report_id']} {kind}: the proposed version cannot be read now ({type(exc).__name__})") from None
            if len(data) != p["size"] or hashlib.sha256(data).hexdigest() != p["sha256"]:
                raise RemapRefused(f"{entry['report_id']} {kind}: the bytes of the proposed version do not match the recorded hash: NOT adopted")
            head = copy_store.head(p["key"], p["new_version_id"])
            if not head.lock_mode:
                raise RemapRefused(f"{entry['report_id']} {kind}: the proposed version has no Object Lock")
            need = p.get("required_retain_until")
            if need and head.retain_until is not None and head.retain_until < dt.datetime.fromisoformat(need):
                if not plan.get("extend_retention"):
                    raise RemapRefused(f"{entry['report_id']} {kind}: copy retention is shorter than required")
                copy_store.extend_retention(p["key"], p["new_version_id"], dt.datetime.fromisoformat(need))
            if mirror_holds and entry["hold"] and not head.legal_hold:
                copy_store.set_legal_hold(p["key"], p["new_version_id"], True)
    # 2. one transaction
    applied = []
    with conn.transaction():
        for entry in plan["remap"]:
            sets, params = [], []
            for kind, p in entry["kinds"].items():
                if p.get("unchanged"):
                    continue
                col = COLUMN_PREFIX[kind]
                sets.append(f"{col}_version_id = %s")
                params.append(p["new_version_id"])
            if not sets:
                continue
            where = ["org_id = %s", "report_id = %s"]
            wparams: List[Any] = [entry["org_id"], entry["report_id"]]
            for kind, p in entry["kinds"].items():
                col = COLUMN_PREFIX[kind]
                where.append(f"{col}_version_id = %s")
                wparams.append(p["old_version_id"])
                where.append(f"{col}_sha256 = %s")
                wparams.append(p.get("sha256") or _row_sha(conn, entry, kind))
            sets.append("store_id = %s")
            params.append(entry["new_store_id"])
            cur = conn.execute(
                f"UPDATE report_final_artifacts SET {', '.join(sets)} WHERE {' AND '.join(where)}",  # noqa: S608 -- constant column names
                params + wparams,
            )
            if cur.rowcount != 1:
                raise RemapRefused(f"{entry['report_id']}: the row no longer holds the version ids the plan was made from (compare-and-set failed); nothing was changed")
            details = {
                "plan_fingerprint": plan["fingerprint"], "operator": operator, "old_store_id": entry["old_store_id"], "new_store_id": entry["new_store_id"],
                "kinds": {k: {"key": p.get("key"), "sha256": p.get("sha256"), "old_version_id": p["old_version_id"], "new_version_id": p["new_version_id"]}
                          for k, p in entry["kinds"].items() if not p.get("unchanged")},
                "tool": "scripts/dr_verify_artifacts.py remap-apply",
            }
            conn.execute(
                'INSERT INTO audit_log (org_id, user_id, "timestamp", actor_role, action, resource_type, resource_id, outcome, details) '
                "VALUES (%s, NULL, now(), 'dr-operator', %s, 'report', %s, 'success', %s::jsonb)",
                (entry["org_id"], AUDIT_ACTION, entry["report_id"], json.dumps(details)),
            )
            applied.append({"org_id": entry["org_id"], "report_id": entry["report_id"]})
    record = {"applied": applied, "plan_fingerprint": plan["fingerprint"], "operator": operator, "applied_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    return record


def _row_sha(conn: Any, entry: Dict[str, Any], kind: str) -> str:  # pragma: no cover - plans always carry the hash for changed kinds
    col = COLUMN_PREFIX[kind]
    return conn.execute(f"SELECT {col}_sha256 FROM report_final_artifacts WHERE org_id = %s AND report_id = %s", (entry["org_id"], entry["report_id"])).fetchone()[0]  # noqa: S608


# ─────────────────────────────────────────────────────────────────────────────
# command line
# ─────────────────────────────────────────────────────────────────────────────


def connect(dsn: str, *, read_only: bool):
    import psycopg

    conn = psycopg.connect(dsn, prepare_threshold=None, autocommit=False)
    if read_only:
        conn.read_only = True
    # the administrative connection must see every organisation's rows (row-level security would hide them)
    rls = conn.execute(
        "SELECT relrowsecurity AND NOT (SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user) "
        "AND pg_get_userbyid(relowner) <> current_user FROM pg_class WHERE oid = 'report_final_artifacts'::regclass"
    ).fetchone()[0]
    if rls:
        conn.close()
        raise SystemExit("REFUSED: this database role is subject to row-level security on report_final_artifacts and would see only part of it; connect as the table owner or the administrative role.")
    return conn


def make_store(args: argparse.Namespace, bucket: str, prefix: str, lock_mode: str = "GOVERNANCE"):
    from clinical import artifact_store as astore

    client = astore.emulator_client(args.emulated_endpoint, args.region or "us-east-1") if args.emulated_endpoint else None
    store = astore.S3ObjectStore(bucket, lock_mode, prefix=prefix or "", client=client, region=args.region or None)
    if args.emulated_endpoint:
        store.store_id = "s3-emulated:" + store.store_id[len("s3:") :]  # the same marking the application's test-only override uses
    return store


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="DR consistency tool for PostgreSQL + the final-artefact bucket (see the module docstring).")
    sub = p.add_subparsers(dest="command")
    sub.add_parser("chain").add_argument("--dsn", default=os.environ.get("CLINICAL_BOOTSTRAP_DSN"))
    for name in ("verify", "remap-plan", "remap-apply"):
        sp = sub.add_parser(name)
        sp.add_argument("--dsn", default=os.environ.get("CLINICAL_BOOTSTRAP_DSN"))
        sp.add_argument("--region")
        sp.add_argument("--emulated-endpoint")
        sp.add_argument("--json-out")
    for name in ("verify", "remap-plan"):
        sub.choices[name].add_argument("--bucket", required=True)
        sub.choices[name].add_argument("--prefix", default="")
    sub.choices["verify"].add_argument("--no-orphan-scan", action="store_true")
    for name in ("remap-plan", "remap-apply"):
        sub.choices[name].add_argument("--copy-bucket", required=True)
        sub.choices[name].add_argument("--copy-prefix", default="")
        sub.choices[name].add_argument("--extend-retention", action="store_true")
    sub.choices["remap-plan"].add_argument("--plan-out", required=True)
    ap = sub.choices["remap-apply"]
    ap.add_argument("--plan", required=True)
    ap.add_argument("--confirm-plan-sha256", required=True)
    ap.add_argument("--operator", required=True)
    ap.add_argument("--i-have-a-database-backup", action="store_true")
    ap.add_argument("--mirror-legal-holds", action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    sys.path.insert(0, str(ROOT))
    from clinical import artifact_store as astore

    args = build_parser().parse_args(argv)
    if not args.command:
        sys.stderr.write("usage: dr_verify_artifacts.py verify|remap-plan|remap-apply ... (see --help)\n")
        return 2
    problem = astore.ambient_endpoint_problem()
    if problem:
        sys.stderr.write("REFUSED: " + problem + "\n")
        return 2
    if not args.dsn:
        sys.stderr.write("REFUSED: --dsn (or CLINICAL_BOOTSTRAP_DSN) is required.\n")
        return 2
    if args.command == "chain":
        conn = connect(args.dsn, read_only=True)
        result = chain_check(conn)
        conn.rollback()
        for p in result["problems"]:
            print(f"  report {p['report_id']}: {p['problem']}")
        print(f"{result['rows']} final record(s) checked against the database chain; {len(result['problems'])} problem(s)")
        print("RESULT:", "CONSISTENT" if not result["problems"] else "INCONSISTENT")
        return 0 if not result["problems"] else 1
    label = "EMULATED (moto), NOT real S3" if args.emulated_endpoint else "REAL Amazon S3"
    t0 = time.monotonic()
    if args.command == "verify":
        store = make_store(args, args.bucket, args.prefix)
        conn = connect(args.dsn, read_only=True)
        rows = load_rows(conn)
        report = verify(rows, store, known_report_ids(conn), scan_orphans=not args.no_orphan_scan)
        conn.rollback()
        report.update({"label": label, "bucket": args.bucket, "seconds": round(time.monotonic() - t0, 2), "tool": platform.python_version()})
        c = report["counts"]
        print(f"[{label}] {c['rows']} report row(s), {c['objects_checked']} object(s): OK {c[OK]}, MISSING {c[MISSING]}, CORRUPT {c[CORRUPT]}, UNAVAILABLE {c[UNAVAILABLE]}; "
              f"not locked {c['not_locked']}, retention short {c['retention_short']}, hold mismatch {c['hold_mismatch']}; orphan objects {c['orphans']} (informational) in {report['seconds']} s")
        for e in report["rows"]:
            bad = {k: v for k, v in e["kinds"].items() if v["status"] != OK}
            if bad or e["flags"]:
                print(f"  report {e['report_id']}: " + "; ".join([f"{k} {v['status']}" for k, v in bad.items()] + e["flags"]))
        for o in report["orphans"][:20]:
            print(f"  orphan {o['class']}: {o['key']} @ {o['version_id']}")
        if args.json_out:
            pathlib.Path(args.json_out).write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        print("RESULT:", "CONSISTENT" if report["consistent"] else "INCONSISTENT")
        return 0 if report["consistent"] else 1
    copy_store = make_store(args, args.copy_bucket, args.copy_prefix)
    if args.command == "remap-plan":
        conn = connect(args.dsn, read_only=True)
        rows = load_rows(conn)
        conn.rollback()
        plan = plan_remap(rows, copy_store, extend_retention=args.extend_retention)
        plan["label"] = label
        pathlib.Path(args.plan_out).write_text(json.dumps(plan, indent=2, default=str) + "\n", encoding="utf-8")
        print(f"[{label}] DRY RUN: {len(plan['remap'])} report(s) would be remapped, {len(plan['skipped'])} skipped, {plan['already_consistent_reports']} already consistent. "
              f"plan fingerprint {plan['fingerprint']}; nothing was changed.")
        for s in plan["skipped"]:
            print(f"  SKIPPED {s['report_id']}: " + " | ".join(s["reasons"]))
        return 0 if not plan["skipped"] else 1
    # remap-apply
    if not args.i_have_a_database_backup:
        sys.stderr.write("REFUSED: pass --i-have-a-database-backup (take a pg_dump or a snapshot of the restored database first).\n")
        return 2
    plan = json.loads(pathlib.Path(args.plan).read_text(encoding="utf-8"))
    if args.confirm_plan_sha256 != plan.get("fingerprint"):
        sys.stderr.write("REFUSED: --confirm-plan-sha256 does not equal the plan's fingerprint (read the dry run, then repeat its fingerprint).\n")
        return 2
    conn = connect(args.dsn, read_only=False)
    try:
        record = apply_plan(conn, plan, copy_store, operator=args.operator, mirror_holds=args.mirror_legal_holds)
    except RemapRefused as exc:
        conn.rollback()
        sys.stderr.write(f"NOT APPLIED (nothing changed): {exc}\n")
        return 3
    conn.commit()
    print(f"[{label}] APPLIED: {len(record['applied'])} report(s) re-pointed; one audit_log row each (action {AUDIT_ACTION}). Run `verify` now.")
    if args.json_out:
        pathlib.Path(args.json_out).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
