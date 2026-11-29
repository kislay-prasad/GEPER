"""
B11 -- turn a bound-role run into the numbers of `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md`.

    python -m clinical.tests.bound_roles_report --junit a.xml b.xml --stats stats_a.jsonl stats_b.jsonl [--default-junit d1.xml ...]

`--junit`   the JUnit files of runs made with CLINICAL_TEST_BOUND_ROLES=1 (outcome per test)
`--stats`   the JSONL files those runs wrote (CLINICAL_TEST_BOUND_ROLES_STATS): per test, the data-access calls the harness routed to a
            restricted role (`web:`, `worker:`, `auth:`, `provision:`, `retention:`) or ran as the owner (`owner:`: fixture builders)
Not a test module; imports nothing from the application.
"""

from __future__ import annotations

import argparse
import collections
import json
import xml.etree.ElementTree as ET
from pathlib import Path


def load_junit(paths: list[str]) -> dict[str, str]:
    """canonical test key -> outcome. The key is `<dotted module path>.<Class>.<test>[params]` (JUnit's classname + name)."""
    outcome: dict[str, str] = {}
    for path in paths:
        for case in ET.parse(path).getroot().iter("testcase"):
            key = f"{case.get('classname', '')}.{case.get('name')}"
            state = "passed"
            for child in case:
                if child.tag in ("failure", "error", "skipped"):
                    state = {"failure": "failed", "error": "error", "skipped": "skipped"}[child.tag]
                    break
            outcome[key] = state
    return outcome


def load_stats(paths: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            out[key_of(record["nodeid"])] = record
    return out


def key_of(nodeid: str) -> str:
    """`clinical/tests/test_x.py::TestC::test_y[p]` -> `clinical.tests.test_x.TestC.test_y[p]` (the JUnit spelling)."""
    path, _, rest = nodeid.partition("::")
    return path.removesuffix(".py").replace("/", ".") + ("." + rest.replace("::", ".") if rest else "")


def module_of(key: str) -> str:
    parts = key.split(".")
    for part in parts:
        if part.startswith("test_") or part.startswith("verify_"):
            return part
    return parts[2] if len(parts) > 2 else key


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--junit", nargs="+", required=True)
    parser.add_argument("--stats", nargs="+", required=True)
    parser.add_argument(
        "--default-junit",
        nargs="*",
        default=[],
        help="JUnit files of the SAME tree run WITHOUT the option (to separate pre-existing failures)",
    )
    args = parser.parse_args()
    default = load_junit(args.default_junit) if args.default_junit else {}
    junit = load_junit(args.junit)
    by_key = load_stats(args.stats)

    per_module: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    role_calls: collections.Counter = collections.Counter()
    for key, state in junit.items():
        record = by_key.get(key)
        module = module_of(key)
        c = per_module[module]
        c["total"] += 1
        c[state] += 1
        if record is None:
            c["no_stats"] += 1
            continue
        if record.get("exempt"):
            c["exempt"] += 1
            continue
        routed = {k: v for k, v in record["calls"].items() if not k.startswith(("owner:", "adapt:", "http5xx:"))}
        if routed:
            c["routed"] += 1
        if any(k.startswith("adapt:") for k in record["calls"]):
            c["adapted"] += 1
        if state in ("failed", "error") and default.get(key) in ("failed", "error"):
            c["also_fails_in_default_run"] += 1
        for k, v in record["calls"].items():
            role_calls[k] += v
    total = sum(c["total"] for c in per_module.values())
    exempt = sum(c["exempt"] for c in per_module.values())
    routed = sum(c["routed"] for c in per_module.values())
    passed = sum(c["passed"] for c in per_module.values())
    print(
        f"TOTAL tests in the bound-role runs: {total}; passed {passed}; failed {sum(c['failed'] for c in per_module.values())}; "
        f"errors {sum(c['error'] for c in per_module.values())}; skipped {sum(c['skipped'] for c in per_module.values())}"
    )
    print(
        f"exempt (harness off): {exempt}; run with the harness on: {total - exempt}; of those, tests that routed at least one call to a "
        f"restricted role: {routed}"
    )
    print()
    adapted = sum(c["adapted"] for c in per_module.values())
    both = sum(c["also_fails_in_default_run"] for c in per_module.values())
    print(
        f"tests that needed an adaptation (token registry / adoption / cookie translation): {adapted}; failing here AND in the default run (not caused by the roles): {both}"
    )
    print()
    print(
        "| module | class | tests | passed | failed+error | of which also fail in the default run | exempt | adapted | >=1 routed call |"
    )
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for module in sorted(per_module):
        c = per_module[module]
        klass = (
            "EXEMPT-WITH-REASON"
            if c["exempt"] == c["total"]
            else ("ADAPTED" if c["adapted"] or c["exempt"] else "RUN-BOUND-OK")
        )
        print(
            f"| {module} | {klass} | {c['total']} | {c['passed']} | {c['failed'] + c['error']} | {c['also_fails_in_default_run']} | {c['exempt']} | {c['adapted']} | {c['routed']} |"
        )
    print()
    by_role: collections.Counter = collections.Counter()
    for k, v in role_calls.items():
        by_role[k.split(":", 1)[0]] += v
    print("calls by role:", dict(by_role))
    print()
    print("| role | method | calls |")
    print("|---|---|---:|")
    for k, v in sorted(role_calls.items(), key=lambda kv: (kv[0].split(":")[0], -kv[1])):
        role, method = k.split(":", 1)
        print(f"| {role} | {method} | {v} |")


if __name__ == "__main__":
    main()
