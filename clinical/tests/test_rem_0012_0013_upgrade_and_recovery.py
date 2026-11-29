"""
clinical/tests/test_rem_0012_0013_upgrade_and_recovery.py
─────────────────────────────────────────────────────────
THE UPGRADE PATH, END TO END, AND THE DOCUMENTED WAY BACK, against real PostgreSQL scratch databases built THROUGH THE
MIGRATIONS (never from schema.sql, so a runner that did nothing would fail every row).

  1. A database built through migration 11, holding rows, is upgraded to 13 and then driven by the APPLICATION as the
     restricted `clinical_app` role: `create_test` writes `test_genes.org_id`, `retract_report` retracts once and refuses
     a second time, two amendments chain linearly, `list_tests` still lists. The database-level backstop is then shown
     directly: a raw second retraction is refused by the new unique index, by name.
  2. The CLI (`--migrate`) applies once and repeating it applies nothing; each refusal exits 2 with its reason.
  3. THE ROLLBACK BLOCK PRINTED IN docs/CLINICAL_DEPLOYMENT.md IS EXECUTED, not trusted: extracted from the document, run
     against a version-13 database with data, then the database is at version 11 with no trace of the new objects, every
     pre-existing row intact, and a fresh `migrate` applies 12 and 13 again.
"""

from __future__ import annotations

import pathlib
import re
import uuid

import pytest

from clinical import migrate
from clinical.data_access import BcryptHasher, DataAccess, Session
from clinical.tests import bound_roles
from clinical.tests import test_dbp11_migration_0012_report_chain_uniqueness as t12
from clinical.tests import test_dbp32_migration_0013_actor_integrity_and_indexes as t13
from clinical.tests.migration_db import connect, require_psycopg, scratch_database

DOC = pathlib.Path(__file__).resolve().parents[2] / "docs" / "CLINICAL_DEPLOYMENT.md"
NEW_OBJECTS = (
    "report_retractions_one_per_report",
    "amendments_one_successor",
    "amendments_one_first_per_original",
    "orders_org_created",
    "fastq_sets_org_sample",
    "fastq_sets_org_checksums",
    "audit_org_timestamp",
)


def _seed_at_11(dsn):
    """Built through the migrations to 11; one organisation with the full chain of actor rows and six approved reports."""
    t13._at(dsn, 11)
    with connect(dsn) as c:
        with c.cursor() as cur:
            ids = t13._world(cur, genes_have_org=False)
            org, user, reports = t12._world(cur, reports=6)
            cur.execute(
                "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) "
                "VALUES (%s, %s, 'Approver', %s, %s, 'upgrade-path test fixture')",
                (user, org, user, t12.T),
            )
        c.commit()
    return ids, org, user, reports


def _digest(connection, tables):
    return {
        t: connection.execute(
            f"SELECT md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {t} x"
        ).fetchone()[0]
        for t in tables
    }


def _indexes(connection):
    return {r[0] for r in connection.execute("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'").fetchall()}


class TestUpgradeThenTheApplicationWorks:
    def test_from_11_with_data_to_13_then_create_test_retract_amend_and_list_work_as_clinical_app(self):
        psycopg = require_psycopg()
        with scratch_database("rem_up") as dsn:
            ids, org, user, reports = _seed_at_11(dsn)
            with connect(dsn) as c:
                with (
                    c.cursor() as cur
                ):  # the amended report needs its interpretation row (FK checks bypassed for the stub vcf)
                    interp = c.execute("SELECT interpretation_id FROM reports WHERE id = %s", (reports[2],)).fetchone()[
                        0
                    ]
                    cur.execute("SET session_replication_role = replica")
                    cur.execute(
                        "INSERT INTO interpretations (org_id, id, vcf_id, run_document, submission_key, created_at, created_by) "
                        "VALUES (%s, %s, %s, '{}'::jsonb, %s, %s, %s)",
                        (org, interp, uuid.uuid4(), f"upgrade-{uuid.uuid4()}", t12.T, user),
                    )
                    cur.execute("SET session_replication_role = DEFAULT")
                c.commit()
            admin_session = Session(uuid.uuid4(), ids["ua"], ids["org_a"])
            approver = Session(uuid.uuid4(), user, org)
            with connect(dsn) as c:
                before = _digest(c, ("organisations", "users", "patients", "orders", "samples", "consents", "reports"))
                assert migrate.migrate(c, tuple(m for m in migrate.discover() if m.version <= 13)) == (12, 13)
                c.commit()
                assert _digest(c, tuple(before)) == before, "the upgrade must not alter an existing row"
                assert migrate.inspect_state(c, tuple(m for m in migrate.discover() if m.version <= 13)).ok
                # THIS RELEASE of the application also writes the tables of the later migrations (for example `retract_report`
                # opens a clinical review, migration 0018), and `/readyz` would not call a database that lacks them ready. The
                # 12/13 behaviour is what is asserted below, so the remaining migrations are applied before the app runs.
                migrate.migrate(c)
                from clinical.tests import precutover

                precutover.apply(c)  # DATA-11 cutover: this test is about the legacy application role's grants (see precutover.py)
                # With the mandatory second factor ON (CLINICAL_TEST_BOUND_ROLES_MFA=1) the DAO below refuses a gated act by an account with no
                # enrolled factor. The two accounts never log in and this DAO is built over the test's OWN role connection, so the harness
                # never sees them: enrol them here (a no-op in every run without that option). Nothing about the upgrade assertions changes.
                bound_roles.enrol_accounts_when_mfa_is_on(c, ids["ua"], user)
                c.commit()

            with connect(dsn) as c:
                c.execute("SET ROLE clinical_app")
                dao = DataAccess(c, password_hasher=BcryptHasher(rounds=4))
                # test_genes now carries its organisation, written by the application
                test_id = dao.create_test(admin_session, "Upgrade panel", "GRCh38", ["BRCA2", "TP53"])
                c.commit()
                c.execute("RESET ROLE")
                rows = c.execute(
                    "SELECT org_id, gene FROM test_genes WHERE test_id = %s ORDER BY gene", (test_id,)
                ).fetchall()
                assert rows == [(ids["org_a"], "BRCA2"), (ids["org_a"], "TP53")], rows
                c.execute("SET ROLE clinical_app")
                assert test_id in {t["test_id"] if isinstance(t, dict) else t[0] for t in _listed(dao, admin_session)}
                # exactly one retraction; the second is the existing refusal
                retraction = dao.retract_report(approver, reports[0], "upgrade check")
                c.commit()
                assert retraction is not None
                with pytest.raises(ValueError, match="already retracted"):
                    dao.retract_report(approver, reports[0], "again")
                c.rollback()
                # two amendments of one original form one chain
                first = dao.create_amendment(approver, reports[2], "first")
                second = dao.create_amendment(approver, reports[2], "second")
                c.commit()
                c.execute("RESET ROLE")
                chain = c.execute(
                    "SELECT amendment_report_id, supersedes_amendment_id, id FROM amendments WHERE original_report_id = %s",
                    (reports[2],),
                ).fetchall()
                assert len(chain) == 2 and {r[0] for r in chain} == {first[0], second[0]}
                by_report = {r[0]: r for r in chain}
                assert by_report[first[0]][1] is None and by_report[second[0]][1] == by_report[first[0]][2]
                # the DATABASE-LEVEL BACKSTOP, by name: a raw second retraction is refused
                with pytest.raises(psycopg.errors.UniqueViolation) as info:
                    c.execute(
                        "INSERT INTO report_retractions (org_id, report_id, retracted_at, retracted_by, reason, retracted_from_state) "
                        "VALUES (%s, %s, now(), %s, 'raw', 'approved')",
                        (org, reports[0], user),
                    )
                assert info.value.diag.constraint_name == "report_retractions_one_per_report"
                c.rollback()

    def test_repeating_the_command_applies_nothing_and_verifies(self, monkeypatch, capsys):
        with scratch_database("rem_up") as dsn:
            t13._at(dsn, 11)
            monkeypatch.setenv("CLINICAL_BOOTSTRAP_DSN", dsn)
            assert migrate.main(["--migrate"]) == 0
            first = capsys.readouterr().out
            assert "applied: 12, 13" in first and "verdict       : OK" in first, first
            assert migrate.main(["--migrate"]) == 0
            second = capsys.readouterr().out
            assert "(nothing pending)" in second and "verdict       : OK" in second, second

    def test_a_fresh_database_reaches_13_through_the_migrations_alone(self):
        with scratch_database("rem_up") as dsn:
            with connect(dsn) as c:
                assert migrate.migrate(c) == tuple(m.version for m in migrate.discover())
                assert migrate.inspect_state(c).ok
                assert set(NEW_OBJECTS) <= _indexes(c)


def _listed(dao, session):
    result = dao.list_tests(session)
    return result if isinstance(result, (list, tuple)) else list(result)


def _documented_rollback_sql() -> str:
    text = DOC.read_text(encoding="utf-8")
    after = text.split("**Rollback** is restoring the backup", 1)[1]
    return re.search(r"```sql\n(.*?)```", after, re.S).group(1)


class TestTheDocumentedRollbackBlockWorks:
    def test_it_returns_a_version_13_database_with_data_to_version_11_and_it_can_be_upgraded_again(self):
        sql = _documented_rollback_sql()
        assert "lock_timeout = '5s'" in sql and "30s" not in sql, "the manual reversal must not carry the 30 s wait"
        with scratch_database("rem_up") as dsn:
            ids, org, user, reports = _seed_at_11(dsn)
            with connect(dsn) as c:
                shared = ("organisations", "users", "patients", "orders", "samples", "consents", "reports")
                before = _digest(c, shared)
                indexes_at_11 = _indexes(c)
                assert migrate.migrate(c, tuple(m for m in migrate.discover() if m.version <= 13)) == (12, 13)
                c.commit()
                assert set(NEW_OBJECTS) <= _indexes(c)
            with connect(dsn, autocommit=True) as c:
                c.execute(sql)
            with connect(dsn) as c:
                assert c.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 11
                assert not (set(NEW_OBJECTS) & _indexes(c))
                assert _indexes(c) == indexes_at_11
                assert _digest(c, shared) == before, "every pre-existing row is intact after the reversal"
                cols = {
                    r[0]
                    for r in c.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_name='test_genes'"
                    )
                }
                assert "org_id" not in cols
                leftover = c.execute(
                    "SELECT conname FROM pg_constraint WHERE conname = ANY(%s) OR conname = 'test_genes_test_org_fk'",
                    (list(t13.FK_NAMES.values()),),
                ).fetchall()
                assert leftover == [], leftover
                assert migrate.inspect_state(c).pending == tuple(
                    range(12, max(m.version for m in migrate.discover()) + 1)
                )
                assert migrate.migrate(c) == tuple(range(12, max(m.version for m in migrate.discover()) + 1)), (
                    "and the same database can be upgraded again"
                )
                assert migrate.inspect_state(c).ok
