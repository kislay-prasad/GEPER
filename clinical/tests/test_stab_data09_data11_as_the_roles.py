"""
DATA-09 and DATA-11 as the roles that were the problem, on all three tables the retention principal can touch.

`test_stab_migrations_0014_0017.py` proves the 0017 behaviour on `reports` and on consents, orders and exception_events, and checks
that the two triggers on `vcfs` and `interpretations` EXIST. It does not execute them. These tests run the original attack
statements against all three retention tables, as `clinical_retention` (the role the finding was about), and replay the DATA-11
statements as `clinical_app`. DISPOSABLE SCRATCH DATABASES ONLY (the shared fixtures refuse anything else).

What this still does not show: PostgreSQL 15 or 17 (only 16 is available here), a hospital database, or the DBA executing 0017.
"""

import uuid

import pytest

from clinical.tests.test_stab_migrations_0014_0017 import (  # noqa: F401  (fixtures and helpers)
    _as,
    connect,
    require_psycopg,
    world,
    world17,
)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811


def _seed_vcf_and_interpretation(connection, ids):
    vcf, interpretation = uuid.uuid4(), uuid.uuid4()
    connection.execute("SET session_replication_role = replica")
    connection.execute(
        "INSERT INTO vcfs (org_id, id, sequencing_run_id, vcf_path, content_hash, created_at, created_by, retention_days) "
        "VALUES (%s, %s, %s, 'p', %s, now(), %s, 365)",
        (ids["report_org"], vcf, uuid.uuid4(), "a" * 64, ids["report_user"]),
    )
    connection.execute(
        "INSERT INTO interpretations (org_id, id, vcf_id, run_document, submission_key, created_at, created_by, retention_days) "
        "VALUES (%s, %s, %s, '{}', 'k', now(), %s, 365)",
        (ids["report_org"], interpretation, vcf, ids["report_user"]),
    )
    connection.execute("SET session_replication_role = DEFAULT")
    connection.commit()
    return vcf, interpretation


@pytest.mark.parametrize("table", ["vcfs", "interpretations", "reports"])
def test_the_retention_principal_can_purge_but_cannot_rewrite_retention_or_restore_a_purged_record(world17, table):
    psycopg = require_psycopg()
    dsn, ids = world17
    with connect(dsn) as c:
        vcf, interpretation = _seed_vcf_and_interpretation(c, ids)
        row = {"vcfs": vcf, "interpretations": interpretation, "reports": ids["draft"]}[table]
        # the original evidence: UPDATE <table> SET retention_days = 1 succeeded for clinical_retention
        for value in ("1", "99999", "NULL"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                _as(c, "clinical_retention", f"UPDATE {table} SET retention_days = {value} WHERE id = %s", (row,))
            c.rollback()
        # the owner cannot either: the trigger applies to every role
        with pytest.raises(psycopg.errors.RaiseException, match="retention_days is set once"):
            c.execute(f"UPDATE {table} SET retention_days = 1 WHERE id = %s", (row,))
        c.rollback()
        # the legitimate act still works
        _as(
            c,
            "clinical_retention",
            f"UPDATE {table} SET tombstoned_at = now(), tombstoned_by = %s WHERE id = %s",
            (ids["report_user"], row),
        )
        c.commit()
        # the original evidence: after a tombstone, SET tombstoned_at = NULL succeeded (an un-purge)
        for sql in (
            f"UPDATE {table} SET tombstoned_at = NULL, tombstoned_by = NULL WHERE id = %s",
            f"UPDATE {table} SET tombstoned_at = now() + interval '1 day' WHERE id = %s",
        ):
            with pytest.raises(psycopg.errors.RaiseException, match="tombstone can be neither removed nor rewritten"):
                _as(c, "clinical_retention", sql, (row,))
            c.rollback()
        assert c.execute(
            f"SELECT tombstoned_at IS NOT NULL, retention_days FROM {table} WHERE id = %s", (row,)
        ).fetchone() == (
            True,
            365,
        )
        # and it still cannot write any content column
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _as(c, "clinical_retention", f"UPDATE {table} SET created_by = created_by WHERE id = %s", (row,))
        c.rollback()


def test_the_original_data11_statements_are_refused_to_the_application(world17):
    psycopg = require_psycopg()
    dsn, ids = world17
    with connect(dsn) as c:
        for sql in (
            "UPDATE consents SET recorded_at = now()",
            "UPDATE exception_events SET action_note = 'x'",
            "UPDATE exception_events SET org_id = org_id",
            "DELETE FROM exception_events",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                _as(c, "clinical_app", sql)
            c.rollback()
        order = ids["order"]
        _as(c, "clinical_app", "UPDATE orders SET state = 'placed' WHERE order_id = %s", (order,))
        c.commit()
        with pytest.raises(psycopg.errors.RaiseException, match="cannot move backwards"):
            _as(c, "clinical_app", "UPDATE orders SET state = 'draft' WHERE order_id = %s", (order,))
        c.rollback()


def test_the_follow_up_migration_0021_narrowed_what_0017_left_and_the_remaining_surface_is_recorded(world17):
    """0017 left table-wide UPDATE on samples, exceptions and users; migration 0021 narrowed them (column-scoped, org_id immutable,
    context-conditional row-level security; see test_stab_data11_tenant_isolation.py for the per-column and per-tenant checks).
    This records what is still true so that a change to it is noticed: `audit_log` still takes an INSERT from the application, and
    row-level security is permissive when no organisation is bound (pre-authentication, system actors)."""
    dsn, ids = world17
    with connect(dsn) as c:
        for table in ("samples", "exceptions", "users", "consents", "orders", "exception_events"):
            assert (
                c.execute("SELECT has_table_privilege('clinical_app', %s, 'UPDATE')", (table,)).fetchone()[0] is False
            ), table
        assert c.execute("SELECT has_table_privilege('clinical_app', 'audit_log', 'INSERT')").fetchone()[0] is True
        assert c.execute("SELECT relrowsecurity FROM pg_class WHERE relname = 'audit_log'").fetchone()[0] is True
