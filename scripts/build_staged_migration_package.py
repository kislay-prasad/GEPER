#!/usr/bin/env python3
"""
scripts/build_staged_migration_package.py
─────────────────────────────────────────
B4 / VF-08: builds (and verifies) the STAGED MIGRATION PACKAGE a hospital DBA receives for migrations 0014..0024 (0024 added by the onboarding workstream; 0022/0023 stay frozen).

The package is a directory holding, for each stage, the forward migration, its rollback, and a manifest of SHA-256 digests; it is
generated FROM THE WORKING TREE, so it must be REGENERATED after the last edit of any migration (W5 edited 0022/0023 while this was
written). Nothing is applied by this script and it never opens a database.

    python scripts/build_staged_migration_package.py --out DIR            # build (refuses a non-empty DIR unless --force)
    python scripts/build_staged_migration_package.py --verify DIR         # re-hash DIR and compare with the working tree and with DIR's own manifest
    python scripts/build_staged_migration_package.py --table              # print the per-stage table (Markdown) from the working tree
    python scripts/build_staged_migration_package.py --update-doc MD      # refresh the generated table block of docs/review/B4_STAGED_MIGRATION_PACKAGE.md

What it records, per stage N in FIRST..LAST (default 14..24):
  * `sha256_file`    SHA-256 of the migration file's bytes (what `sha256sum` prints; what a DBA checks after copying the file);
  * `runner_checksum` the checksum `python -m clinical.migrate` stores in schema_migrations.checksum (line-ending normalised, so it
                     is the same on a CRLF and an LF checkout) -- `--status` / `--verify` compare the database to this;
  * `rollback_sha256` SHA-256 of the rollback script;
  * the SHA-256 of `clinical/migrate.py` (the runner that understands `--up-to` / `--only`) and of the git HEAD it was built at.
A locally computed hash proves the files the DBA holds are the files this script saw; it is NOT a signature and not publisher
authentication. Signing the manifest (and where the founder keeps the key) is a separate decision.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
from typing import Dict, List

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clinical import migrate  # noqa: E402  (after the path line)

FIRST_DEFAULT = 14
LAST_DEFAULT = 24
MIGRATIONS = ROOT / "clinical" / "migrations"
ROLLBACKS = ROOT / "clinical" / "migrations_rollback"
MANIFEST_NAME = "MANIFEST.json"
SUMS_NAME = "SHA256SUMS"


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _head() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20, check=True
        ).stdout.strip()
    except Exception:  # noqa: BLE001 -- informational only
        return "unknown"


def _rollback_for(version: int) -> pathlib.Path:
    found = sorted(ROLLBACKS.glob(f"{version:04d}_*.rollback.sql"))
    if len(found) != 1:
        raise SystemExit(f"expected exactly one rollback script for {version:04d}, found {len(found)}")
    return found[0]


def stages(first: int, last: int) -> List[Dict[str, object]]:
    by_version = {m.version: m for m in migrate.discover(MIGRATIONS)}
    rows: List[Dict[str, object]] = []
    for version in range(first, last + 1):
        migration = by_version.get(version)
        if migration is None:
            raise SystemExit(f"migration {version:04d} does not exist in {MIGRATIONS}")
        rollback = _rollback_for(version)
        rows.append(
            {
                "version": version,
                "name": migration.name,
                "file": f"migrations/{migration.path.name}",
                "sha256_file": _sha256(migration.path),
                "runner_checksum": migration.checksum,
                "rollback_file": f"migrations_rollback/{rollback.name}",
                "rollback_sha256": _sha256(rollback),
                "post_conditions": len(migration.assertions),
            }
        )
    return rows


def manifest(first: int, last: int) -> Dict[str, object]:
    return {
        "package": "GEPER clinical staged migration package",
        "stages": stages(first, last),
        "runner": {"file": "clinical/migrate.py", "sha256": _sha256(ROOT / "clinical" / "migrate.py")},
        "schema_sql_sha256": _sha256(ROOT / "clinical" / "schema.sql"),
        "built_from_git_head": _head(),
        "note": (
            "Regenerate after the LAST edit of any migration. Hashes prove file identity only; they are not a signature. "
            "Nothing in this package has been applied to a hospital or production database."
        ),
    }


def table(first: int, last: int) -> str:
    lines = [
        "| Stage | File | SHA-256 of the file | Runner checksum (schema_migrations.checksum) | SHA-256 of the rollback |",
        "|---|---|---|---|---|",
    ]
    for row in stages(first, last):
        lines.append(
            f"| {row['version']:04d} | `{row['file']}` | `{row['sha256_file']}` | `{row['runner_checksum']}` | `{row['rollback_sha256']}` |"
        )
    return "\n".join(lines)


DOC_BEGIN = "<!-- BEGIN GENERATED PACKAGE TABLE -->"
DOC_END = "<!-- END GENERATED PACKAGE TABLE -->"


def update_doc(path: pathlib.Path, first: int, last: int) -> None:
    """Refresh the generated block of a document (the B4 package description) from the working tree."""
    text = path.read_text(encoding="utf-8")
    if DOC_BEGIN not in text or DOC_END not in text:
        raise SystemExit(f"{path} has no {DOC_BEGIN} ... {DOC_END} block")
    head, rest = text.split(DOC_BEGIN, 1)
    _, tail = rest.split(DOC_END, 1)
    data = manifest(first, last)
    block = (
        f"{DOC_BEGIN}\n"
        f"Generated by `scripts/build_staged_migration_package.py --update-doc` from the working tree at git HEAD `{data['built_from_git_head']}` "
        f"(plus the uncommitted work of the closure sprint).\n\n"
        f"{table(first, last)}\n\n"
        f"Runner `clinical/migrate.py` SHA-256: `{data['runner']['sha256']}` (the version that understands `--up-to` / `--only`). "  # type: ignore[index]
        f"`clinical/schema.sql` SHA-256: `{data['schema_sql_sha256']}`.\n"
        f"{DOC_END}"
    )
    path.write_text(head + block + tail, encoding="utf-8")
    print(f"updated {path}")


def build(out: pathlib.Path, first: int, last: int, force: bool) -> None:
    if out.exists() and any(out.iterdir()) and not force:
        raise SystemExit(f"{out} is not empty; use --force to rebuild it")
    if out.exists() and force:
        shutil.rmtree(out)
    (out / "migrations").mkdir(parents=True)
    (out / "migrations_rollback").mkdir()
    data = manifest(first, last)
    for row in data["stages"]:  # type: ignore[union-attr]
        shutil.copyfile(ROOT / "clinical" / str(row["file"]), out / str(row["file"]))
        shutil.copyfile(ROOT / "clinical" / str(row["rollback_file"]), out / str(row["rollback_file"]))
    (out / MANIFEST_NAME).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sums = []
    for path in sorted(p for p in out.rglob("*") if p.is_file() and p.name != SUMS_NAME):
        sums.append(f"{_sha256(path)}  {path.relative_to(out).as_posix()}")
    (out / SUMS_NAME).write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(f"built {out}: {len(data['stages'])} stages ({first:04d}..{last:04d}), {len(sums)} files hashed")  # type: ignore[arg-type]


def verify(package: pathlib.Path) -> int:
    problems: List[str] = []
    manifest_path = package / MANIFEST_NAME
    if not manifest_path.is_file():
        print(f"FAIL: {manifest_path} is missing")
        return 1
    recorded = json.loads(manifest_path.read_text(encoding="utf-8"))
    first = recorded["stages"][0]["version"]
    last = recorded["stages"][-1]["version"]
    # 1. the package's own files against its own SHA256SUMS
    for line in (package / SUMS_NAME).read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        target = package / name
        if not target.is_file() or _sha256(target) != digest:
            problems.append(f"{name}: does not match {SUMS_NAME}")
    # 2. the manifest against the working tree it claims to come from
    current = manifest(first, last)
    for old, new in zip(recorded["stages"], current["stages"]):
        for key in ("sha256_file", "runner_checksum", "rollback_sha256"):
            if old[key] != new[key]:
                problems.append(f"{old['file']}: {key} differs from the working tree (the migration changed after this package was built)")
    if recorded["runner"]["sha256"] != current["runner"]["sha256"]:
        problems.append("clinical/migrate.py differs from the working tree")
    for problem in problems:
        print("FAIL:", problem)
    print("package verified: every file matches its digest and the working tree" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=pathlib.Path, help="build the package into this directory")
    action.add_argument("--verify", type=pathlib.Path, metavar="DIR", help="verify a built package")
    action.add_argument("--table", action="store_true", help="print the per-stage digest table (Markdown)")
    action.add_argument(
        "--update-doc",
        type=pathlib.Path,
        metavar="MD",
        help=f"rewrite the block between {DOC_BEGIN} and {DOC_END} in this Markdown file with the current table and runner/schema digests",
    )
    parser.add_argument("--first", type=int, default=FIRST_DEFAULT)
    parser.add_argument("--last", type=int, default=LAST_DEFAULT)
    parser.add_argument("--force", action="store_true", help="with --out: replace an existing package directory")
    args = parser.parse_args(argv)
    if args.table:
        print(table(args.first, args.last))
        return 0
    if args.update_doc:
        update_doc(args.update_doc, args.first, args.last)
        return 0
    if args.verify:
        return verify(args.verify)
    build(args.out, args.first, args.last, args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
