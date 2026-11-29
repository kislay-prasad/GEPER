"""
JOB-02: the automatic-retry bound holds. (Stabilisation sprint.)

BEFORE (reproduced by the audit against real PostgreSQL): with six retries used and the sixth still RUNNING, the scheduler
escalated the exception anyway; when that run failed, `create_or_reopen_exception` found no open exception and created a new one
at attempt 0, which the scheduler retried six more times -- for ever, for any VCF that always hits the engine time limit, and each
cycle held the single worker's queue head.
NOW: (1) a due exception whose last retry is still queued/running is not escalated (it is looked at again after the backoff);
(2) a fresh failure of an order whose exception is ESCALATED attaches to it (an event, no new retryable exception), so the case
stays with a person.
"""

from api.tests import test_processing_handoff as _h

api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
engine = _h.engine
worker = _h.worker
org_a = _h.org_a
vcf_path = _h.vcf_path
_cleanup_overrides = _h._cleanup_overrides
process = _h.process
schedule_rows = _h.schedule_rows


def _set(conn, order_id, attempts, due=True):
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE exceptions SET attempt_count = %s, next_retry_at = now() - interval '1 minute' "
            "WHERE order_id = %s AND reason_code = 'bij_ai_timeout'",
            (attempts, order_id),
        )
    conn.commit()


def _rows(conn, org):
    return [(r[2], r[3]) for r in schedule_rows(conn, org["order_id"])]  # (status, attempt_count)


def test_a_due_exception_at_the_bound_is_not_escalated_while_its_last_retry_is_running(
    api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
):
    sub_id = _h._make_transient_failure(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
    _set(clinical_conn, org_a["order_id"], 6)
    store.requeue(sub_id)
    assert store.claim(sub_id, "w-test") is not None  # the sixth retry is running
    system = dao._create_system_session(org_a["org_id"])

    dao.retry_scheduler(system, store)

    assert _rows(clinical_conn, org_a) == [("open", 6)], "escalated while a retry was still in flight"
    ((_, _, _, _, next_retry_at, _),) = schedule_rows(clinical_conn, org_a["order_id"])
    assert next_retry_at is not None


def test_at_the_bound_with_nothing_in_flight_escalation_still_happens(
    api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
):
    _h._make_transient_failure(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
    _set(clinical_conn, org_a["order_id"], 6)
    dao.retry_scheduler(dao._create_system_session(org_a["org_id"]), store)
    assert _rows(clinical_conn, org_a) == [("escalated", 6)]


def test_a_failure_after_escalation_attaches_to_the_escalated_exception_and_never_restarts_the_cycle(
    api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
):
    sub_id = _h._make_transient_failure(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
    _set(clinical_conn, org_a["order_id"], 6)
    system = dao._create_system_session(org_a["org_id"])
    dao.retry_scheduler(system, store)
    assert _rows(clinical_conn, org_a) == [("escalated", 6)]

    for _ in range(3):  # the job keeps timing out (an operator requeued it, or it was running)
        store.requeue(sub_id)
        assert process(worker, store, sub_id).status == "failed"
        dao.retry_scheduler(system, store)

    assert _rows(clinical_conn, org_a) == [("escalated", 6)], "a fresh retryable exception was opened at attempt 0"
    events = _h.q(
        clinical_conn,
        "SELECT count(*) FROM exception_events e JOIN exceptions x ON x.id = e.exception_id WHERE x.order_id = %s AND e.action = 'reopen'",
        (org_a["order_id"],),
    )
    assert events[0][0] >= 3, "each further failure is recorded on the escalated exception"
    assert store.get_submission(sub_id).status == "failed", "and nothing re-queued it"


def test_once_an_operator_resolves_the_escalated_exception_a_later_failure_is_a_new_exception(
    api, worker, store, dao, clinical_conn, org_a, vcf_path, engine, monkeypatch
):
    """The attachment is not a permanent mute: after the person acts, the next failure is a new case."""
    sub_id = _h._make_transient_failure(api, worker, store, clinical_conn, org_a, vcf_path, engine, monkeypatch)
    _set(clinical_conn, org_a["order_id"], 6)
    dao.retry_scheduler(dao._create_system_session(org_a["org_id"]), store)
    with clinical_conn.cursor() as cur:
        cur.execute("UPDATE exceptions SET status = 'resolved' WHERE order_id = %s", (org_a["order_id"],))
    clinical_conn.commit()
    store.requeue(sub_id)
    assert process(worker, store, sub_id).status == "failed"
    assert sorted(_rows(clinical_conn, org_a)) == [("open", 0), ("resolved", 6)]
