"""
clinical/tests/test_rem_lock_order_contract.py
──────────────────────────────────────────────
THE LOCK ORDER OF MIGRATION 0013, AS A STATIC CONTRACT (no database).

A migration that locks table A then B deadlocks with an application transaction that writes B then A, and no test of the
migration alone would show it. Migration 0013 therefore declares ONE order, and this file pins three things about it:

  1. THE FILE says what its header says: the LOCK TABLE statements, in file order, are exactly EXPECTED_LOCKS; every
     ALTER TABLE / REFERENCES / index target is locked BEFORE it is touched (so no lock is acquired implicitly in some
     other order); and the sessions foreign key and the audit_log step come last.
  2. THE APPLICATION: an AST scan of clinical/data_access.py finds every DataAccess method that writes two or more of the
     migration's tables, in source order. Each such order must agree with the migration's order. If someone adds or
     reorders a multi-table writer, this fails BEFORE the migration is applied somewhere.
  3. THE SCAN SEES WHAT IT SHOULD: the six known writers are found, so the scan cannot pass by finding nothing.

LIMITS, STATED: this is a source-order approximation. It cannot see dynamic SQL built elsewhere, nested method calls,
other services, or owner-run scripts, and a method's textual order is not always its runtime order (branches, loops). It
complements the deterministic PostgreSQL interleavings in test_rem_lock_order_and_concurrency.py; it does not replace them
and it does not prove that no deadlock is possible.
"""

from __future__ import annotations

import ast
import pathlib
import re

from clinical import migrate

CLINICAL = pathlib.Path(__file__).resolve().parents[1]

EXPECTED_LOCKS = [
    (["tests"], "SHARE ROW EXCLUSIVE"),
    (["test_genes"], "ACCESS EXCLUSIVE"),
    (["samples", "orders", "consents"], "SHARE ROW EXCLUSIVE"),
    (["fastq_sets"], "SHARE"),
    (["users", "role_assignments"], "SHARE ROW EXCLUSIVE"),
    (["sessions"], "SHARE ROW EXCLUSIVE"),
]
# the order the migration takes them in; audit_log (adopt or, if empty, build) is last of all
MIGRATION_ORDER = [t for tables, _ in EXPECTED_LOCKS for t in tables] + ["audit_log"]
KNOWN_WRITERS = {
    "create_test": ["tests", "test_genes"],
    "receive_sample": ["samples", "orders"],
    "login": ["users", "sessions"],
    "set_user_disabled": ["users", "sessions"],
    "provision_organisation": ["users", "role_assignments"],
    "_create_system_session": ["users", "role_assignments", "sessions"],
}


def _sql_statements():
    """The migration's statements in file order, comments removed, `$$ ... $$` bodies kept whole."""
    sql = {m.version: m for m in migrate.discover()}[13].sql
    code = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    statements, current, in_body, i = [], [], False, 0
    while i < len(code):
        if code.startswith("$$", i):
            in_body = not in_body
            current.append("$$")
            i += 2
            continue
        char = code[i]
        if char == ";" and not in_body:
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _multi_table_writers():
    tree = ast.parse((CLINICAL / "data_access.py").read_text(encoding="utf-8"))
    pattern = re.compile(r"\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+([a-z_]+)", re.I)
    wanted = set(MIGRATION_ORDER)
    found = {}
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for fn in (n for n in cls.body if isinstance(n, ast.FunctionDef)):
            hits = []
            for node in ast.walk(fn):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    m = pattern.search(node.value)
                    if m and m.group(1).lower() in wanted:
                        hits.append((node.lineno, m.group(1).lower()))
            order = []
            for _, table in sorted(hits):
                if table not in order:
                    order.append(table)
            if len(order) >= 2:
                found[fn.name] = order
    return found


def _lock_of(statement):
    """(tables, mode) if the statement takes a table lock: a plain LOCK TABLE, or the DO block that takes the `sessions` lock
    with NOWAIT in a polling loop (so authenticated requests never queue behind a waiting lock request)."""
    m = re.match(r"LOCK TABLE\s+(.+?)\s+IN\s+(.+?)\s+MODE$", statement, re.S | re.I)
    if m:
        return [t.strip() for t in m.group(1).split(",")], m.group(2).strip().upper()
    if statement.upper().startswith("DO"):
        m = re.search(r"LOCK TABLE\s+(\w+)\s+IN\s+(.+?)\s+MODE\s+NOWAIT;", statement, re.S | re.I)
        if m:
            return [m.group(1)], m.group(2).strip().upper()
    return None


class TestTheMigrationFileKeepsItsDeclaredOrder:
    def test_the_lock_statements_are_exactly_the_declared_sequence(self):
        locks = [lock for lock in map(_lock_of, _sql_statements()) if lock]
        assert locks == EXPECTED_LOCKS, locks

    def test_only_the_sessions_lock_is_taken_without_queueing_and_it_raises_lock_not_available_when_it_gives_up(self):
        statements = _sql_statements()
        nowait = [s for s in statements if s.upper().startswith("DO") and "NOWAIT" in s.upper()]
        assert len(nowait) == 1 and _lock_of(nowait[0]) == (["sessions"], "SHARE ROW EXCLUSIVE")
        assert "lock_not_available" in nowait[0] and "pg_sleep" in nowait[0] and "EXIT;" in nowait[0]
        # no other statement may hide a lock inside a DO block, where the order test could not see it
        others = [
            s
            for s in statements
            if s.upper().startswith("DO") and s != nowait[0] and re.search(r"\bLOCK TABLE\b", s, re.I)
        ]
        assert others == [], others

    def test_every_table_is_locked_before_it_is_altered_or_referenced(self):
        locked = set()
        for statement in _sql_statements():
            lock = _lock_of(statement)
            if lock:
                locked.update(lock[0])
                continue
            for table in re.findall(r"\bALTER TABLE\s+([a-z_]+)", statement, re.I):
                assert table in locked, f"{table} is altered before it is locked: {statement[:80]!r}"
            for table in re.findall(r"\bREFERENCES\s+([a-z_]+)", statement, re.I):
                assert table in locked, f"{table} is referenced before it is locked: {statement[:80]!r}"

    def test_the_sessions_foreign_key_and_the_audit_step_come_last(self):
        statements = _sql_statements()
        sessions_fk = next(i for i, s in enumerate(statements) if "sessions_terminated_by_user_fk" in s)
        audit_step = next(i for i, s in enumerate(statements) if "'audit_org_timestamp'" in s and s.startswith("DO"))
        orders_index = next(i for i, s in enumerate(statements) if "'orders_org_created'" in s and s.startswith("DO"))
        other_fks = [i for i, s in enumerate(statements) if "_user_fk" in s and i != sessions_fk]
        assert orders_index < min(other_fks), "the slow index builds come before any lock on users"
        assert max(other_fks) < sessions_fk < audit_step == len(statements) - 1

    def test_the_refusal_check_comes_before_the_first_write_lock(self):
        statements = _sql_statements()
        refusal = next(i for i, s in enumerate(statements) if "migration 0013 refused: actor column" in s)
        first_lock = next(i for i, s in enumerate(statements) if s.upper().startswith("LOCK TABLE"))
        assert refusal < first_lock


class TestTheApplicationAgreesWithIt:
    def test_the_scan_finds_the_known_multi_table_writers(self):
        found = _multi_table_writers()
        for name, order in KNOWN_WRITERS.items():
            assert name in found, f"the scan no longer finds {name}: review the lock order"
            assert [t for t in found[name] if t in order] == order, (name, found[name])

    def test_no_multi_table_writer_writes_against_the_migrations_order(self):
        position = {table: i for i, table in enumerate(MIGRATION_ORDER)}
        offenders = {}
        for name, order in _multi_table_writers().items():
            positions = [position[t] for t in order]
            if positions != sorted(positions):
                offenders[name] = order
        assert not offenders, (
            "These DataAccess methods write tables in an order that inverts migration 0013's lock order, so the migration "
            f"could deadlock with them. Reorder the writes or change the migration BEFORE applying it: {offenders}"
        )
