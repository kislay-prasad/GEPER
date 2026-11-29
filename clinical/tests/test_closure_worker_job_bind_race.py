"""
Closure mission: `public.worker_job_bind` must not fail when two workers bind the SAME NEW job key at the same moment.

DEFECT FOUND by the bound-role run of geper/api/tests (W9): the function SELECTed the job row FOR UPDATE and, finding none, INSERTed it. A row lock cannot
lock a row that does not exist, so two transactions binding the same new key both saw "no row"; the second INSERT waited for the first to commit and
then failed with 23505 on the primary key. Job keys such as `org:<org>:<UTC date>` are SHARED BY DESIGN (every worker loop of an organisation uses
one per day), so two worker processes making their first pass at the same moment collided. FIX (migration 0023): INSERT ... ON CONFLICT DO NOTHING first.

What must still hold (the refusals the function exists for): another organisation's key, an ended job, a disabled organisation.
"""

import threading
import time
import uuid

import pytest

from clinical.tests.verify_data11_support import WORKER, login_as, new_user, build_world  # noqa: F401

pytestmark = pytest.mark.bound_tenancy


@pytest.fixture(scope="module")
def two_orgs():
    from clinical.tests.verify_data11_support import World  # noqa: F401

    w = build_world()
    yield w
    w.conn.close()


def _bind(conn, job, org):
    return conn.execute("SELECT public.worker_job_bind(%s, %s)", (job, org)).fetchone()[0]


class TestTwoWorkersBindingTheSameNewJob:
    def test_the_second_binder_waits_then_joins_the_job_instead_of_failing(self, two_orgs):
        w = two_orgs
        job = f"org:{w.a}:race-{uuid.uuid4().hex[:8]}"
        a, b = login_as(WORKER), login_as(WORKER)
        try:
            assert _bind(a, job, w.a) == w.a  # transaction A has created the job, NOT committed
            out = {}

            def second():
                try:
                    out["b"] = _bind(b, job, w.a)
                    b.commit()
                except Exception as exc:  # noqa: BLE001
                    out["b"] = f"{type(exc).__name__}: {exc}"
                    b.rollback()

            t = threading.Thread(target=second)
            t.start()
            time.sleep(1.0)  # B is now waiting on A's uncommitted row
            a.commit()
            t.join(30)
            assert out["b"] == w.a, out
            assert w.conn.execute("SELECT count(*) FROM clinical_private.worker_jobs WHERE job_key = %s", (job,)).fetchone()[0] == 1
            # ONE start audit row, written by the transaction that created the job
            assert (
                w.conn.execute(
                    "SELECT count(*) FROM audit_log WHERE action = 'worker_job_started' AND resource_id = %s", (job,)
                ).fetchone()[0]
                == 1
            )
        finally:
            a.close()
            b.close()

    def test_many_concurrent_first_binds_all_succeed_and_share_one_job(self, two_orgs):
        w = two_orgs
        job = f"org:{w.a}:burst-{uuid.uuid4().hex[:8]}"
        results = []

        def run():
            c = login_as(WORKER)
            try:
                results.append(_bind(c, job, w.a))
                c.commit()
            except Exception as exc:  # noqa: BLE001
                results.append(f"{type(exc).__name__}: {exc}")
            finally:
                c.close()

        threads = [threading.Thread(target=run) for _ in range(8)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        assert results == [w.a] * 8, results
        assert w.conn.execute("SELECT count(*) FROM clinical_private.worker_jobs WHERE job_key = %s", (job,)).fetchone()[0] == 1


class TestTheRefusalsTheFunctionExistsForAreUnchanged:
    def test_another_organisations_job_key_is_refused_even_when_it_arrives_second(self, two_orgs):
        w = two_orgs
        job = f"org:{w.a}:own-{uuid.uuid4().hex[:8]}"
        c = login_as(WORKER)
        try:
            _bind(c, job, w.a)
            c.commit()
            with pytest.raises(Exception) as refused:
                _bind(c, job, w.b)
            assert getattr(refused.value, "sqlstate", "") == "42501"
            c.rollback()
        finally:
            c.close()

    def test_an_ended_job_is_refused_and_a_disabled_organisation_is_refused(self, two_orgs):
        w = two_orgs
        job = f"org:{w.a}:end-{uuid.uuid4().hex[:8]}"
        c = login_as(WORKER)
        try:
            _bind(c, job, w.a)
            assert c.execute("SELECT public.worker_job_end(%s)", (job,)).fetchone()[0] is True
            c.commit()
            with pytest.raises(Exception) as ended:
                _bind(c, job, w.a)
            assert getattr(ended.value, "sqlstate", "") == "42501"
            c.rollback()
            w.conn.execute("UPDATE organisations SET disabled = TRUE WHERE org_id = %s", (w.b,))
            try:
                with pytest.raises(Exception) as disabled:
                    _bind(c, f"org:{w.b}:x-{uuid.uuid4().hex[:6]}", w.b)
                assert getattr(disabled.value, "sqlstate", "") == "28000"
                c.rollback()
            finally:
                w.conn.execute("UPDATE organisations SET disabled = FALSE WHERE org_id = %s", (w.b,))
        finally:
            c.close()
