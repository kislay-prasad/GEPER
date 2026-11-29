"""
JOB-02 (remainder): (1) a submission cannot be handed to the engine more than GEPER_MAX_ENGINE_ATTEMPTS times;
(2) the worker takes queued jobs round-robin across organisations, so one organisation's backlog does not block the others.
"""

import tempfile
import time
from pathlib import Path

import pytest

from api.submission_store import SubmissionStore


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        yield SubmissionStore(Path(tmp) / "s.db")


def _make(store, org, key):
    return store.create_submission(
        org_id=org, submission_key=key, vcf_path="/v", assembly="GRCh38", sample_ref="s", consent_ref="c"
    )


# ── attempt limit ──


def test_requeue_stops_at_the_attempt_limit_and_the_row_stays_failed(store, monkeypatch):
    monkeypatch.setenv("GEPER_MAX_ENGINE_ATTEMPTS", "3")
    sub = _make(store, "o", "k")
    for attempt in (1, 2, 3):
        assert store.claim(sub.id, "w") == attempt
        store.update_status(sub.id, "failed", error_message="timeout", failure_code="bij_ai_timeout")
        requeued = store.requeue(sub.id)
        assert requeued is (attempt < 3), attempt
    row = store.get_submission(sub.id)
    assert row.status == "failed" and row.error_message == "timeout", "the reason survives and nothing is queued"
    assert store.get_queued_submissions() == []


def test_the_default_limit_leaves_room_for_the_scheduled_retries(store, monkeypatch):
    monkeypatch.delenv("GEPER_MAX_ENGINE_ATTEMPTS", raising=False)
    assert SubmissionStore.max_engine_attempts() >= 7  # 1 first run + 6 scheduled retries


@pytest.mark.parametrize("value", ["0", "-1", "many"])
def test_an_invalid_limit_is_an_error_not_unbounded(monkeypatch, value):
    monkeypatch.setenv("GEPER_MAX_ENGINE_ATTEMPTS", value)
    with pytest.raises(ValueError):
        SubmissionStore.max_engine_attempts()


# ── fairness ──


def test_one_organisations_backlog_does_not_hold_the_head_of_the_line(store):
    big = [_make(store, "org-big", f"b{i}") for i in range(6)]
    time.sleep(0.01)
    small = _make(store, "org-small", "s0")
    time.sleep(0.01)
    other = _make(store, "org-other", "o0")
    order = [s.id for s in store.get_queued_submissions(limit=10)]
    # strictly oldest-first would put every org-big job ahead of org-small / org-other
    assert order.index(small.id) < order.index(big[1].id)
    assert order.index(other.id) < order.index(big[1].id)
    assert order[0] == big[0].id, "each organisation's OLDEST job still goes first within its turn"


def test_within_one_organisation_it_is_still_oldest_first(store):
    ids = []
    for i in range(4):
        ids.append(_make(store, "o", f"k{i}").id)
        time.sleep(0.005)
    assert [s.id for s in store.get_queued_submissions(limit=10)] == ids


def test_the_limit_argument_is_respected_and_only_queued_rows_are_returned(store):
    a = _make(store, "o1", "a")
    _make(store, "o2", "b")
    store.claim(a.id, "w")
    queued = store.get_queued_submissions(limit=1)
    assert len(queued) == 1 and queued[0].id != a.id
