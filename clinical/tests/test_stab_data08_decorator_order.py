"""
DATA-08: `@auditable` is the OUTERMOST decorator on every DataAccess method that also carries `@transactional`.
(Stabilisation sprint.)

BEFORE (reproduced by the audit, five methods: resolve_exception, create_or_reopen_exception, retry_scheduler,
requeue_resolved_exceptions, record_unlinked_submission_failure): with `@transactional` outside, the audit wrapper was not the
owner of the transaction, so on a Python-level failure BETWEEN two statements it did not roll back; it wrote its error row and
committed everything done so far. `resolve_exception` with the event INSERT failing left `exceptions.status = 'resolved'` and NO
resolve event in the append-only history.
"""

import ast
import pathlib

import pytest

from clinical.data_access import DataAccess
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "data_access.py"


def _decorator_name(node):
    if isinstance(node, ast.Call):
        node = node.func
    return node.id if isinstance(node, ast.Name) else (node.attr if isinstance(node, ast.Attribute) else None)


class TestStructure:
    def test_auditable_is_outermost_wherever_both_decorators_are_present(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        wrong, both = [], 0
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name == "DataAccess":
                for fn in cls.body:
                    if isinstance(fn, ast.FunctionDef):
                        names = [_decorator_name(d) for d in fn.decorator_list]
                        if "auditable" in names and "transactional" in names:
                            both += 1
                            if names.index("auditable") > names.index("transactional"):
                                wrong.append(fn.name)
        assert both > 100, "the scan found suspiciously few decorated methods"
        assert wrong == [], f"@transactional is outside @auditable on: {wrong}"


class TestTheFailureLeavesNothingBehind:
    def test_a_failure_between_the_update_and_the_event_insert_rolls_the_whole_resolution_back(
        self, dao, world, conn, monkeypatch
    ):
        a = world["a"]
        tid = dao.create_test(a["admin"], "Panel-D8", "GRCh38", ["BRCA1"])
        oid = dao.create_order(a["orderer"], a["patient"], tid, "testing", a["consent"])
        exc = dao.create_or_reopen_exception(
            a["orderer"], oid, "PRECONDITION_FAILURE", "CONSENT_MISSING", "d", "orderer", "o-1"
        )
        conn.commit()

        real = DataAccess._execute

        def failing(self, sql, params=()):
            if sql.lstrip().startswith("INSERT INTO exception_events") and params and "resolve" in params:
                raise RuntimeError("simulated failure after the exceptions UPDATE")
            return real(self, sql, params)

        monkeypatch.setattr(DataAccess, "_execute", failing)
        with pytest.raises(RuntimeError):
            dao.resolve_exception(a["orderer"], exc, "accept_failure", "note", str(a["orderer"].user_id))
        monkeypatch.setattr(DataAccess, "_execute", real)
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT status, resolution_action FROM exceptions WHERE id = %s", (exc,))
            assert cur.fetchone() == ("open", None), "the half-done resolution must not be committed"
            cur.execute("SELECT count(*) FROM exception_events WHERE exception_id = %s AND action = 'resolve'", (exc,))
            assert cur.fetchone()[0] == 0


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
