"""JOB-13: a status update that does not repeat the interpretation/run-document references no longer erases them."""

import tempfile
from pathlib import Path

import pytest

from api.submission_store import SubmissionStore


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        yield SubmissionStore(Path(tmp) / "s.db")


def _complete(store):
    sub = store.create_submission(
        org_id="o", submission_key="k", vcf_path="/v", assembly="GRCh38", sample_ref="s", consent_ref="c"
    )
    store.update_status(sub.id, "complete", interpretation_id="I1", run_document_ref="R1")
    return sub.id


@pytest.mark.parametrize("later", ["queued", "failed", "interrupted", "running"])
def test_a_later_status_keeps_the_links_to_the_clinical_record(store, later):
    sid = _complete(store)
    store.update_status(
        sid, later, force=True
    )  # the guard (below) forbids this without the override; here the subject is the references
    row = store.get_submission(sid)
    assert row.status == later
    assert (row.interpretation_id, row.run_document_ref) == ("I1", "R1")


def test_the_references_can_still_be_set_and_replaced(store):
    sid = _complete(store)
    store.update_status(sid, "complete", interpretation_id="I2", run_document_ref="R2")
    row = store.get_submission(sid)
    assert (row.interpretation_id, row.run_document_ref) == ("I2", "R2")


def test_the_failure_fields_still_reset_on_the_next_transition(store):
    sid = _complete(store)
    store.update_status(sid, "failed", error_message="boom", failure_code="x", force=True)
    store.update_status(sid, "queued", force=True)
    row = store.get_submission(sid)
    assert row.error_message is None


# ── JOB-13: `complete` is terminal ──


def test_a_completed_submission_cannot_be_moved_back_without_the_override(store):
    from api.submission_store import InvalidStatusTransition

    sid = _complete(store)
    for later in ("queued", "running", "failed", "interrupted"):
        with pytest.raises(InvalidStatusTransition):
            store.update_status(sid, later)
        row = store.get_submission(sid)
        assert (row.status, row.interpretation_id, row.run_document_ref) == ("complete", "I1", "R1"), later


def test_recording_complete_again_is_idempotent_and_the_override_exists(store):
    sid = _complete(store)
    store.update_status(sid, "complete", interpretation_id="I1")
    assert store.get_submission(sid).status == "complete"
    store.update_status(sid, "interrupted", force=True)
    assert store.get_submission(sid).status == "interrupted"


def test_every_non_terminal_transition_the_worker_uses_is_unchanged(store):
    sub = store.create_submission(
        org_id="o", submission_key="k9", vcf_path="/v", assembly="GRCh38", sample_ref="s", consent_ref="c"
    )
    assert store.claim(sub.id, "w") == 1
    store.update_status(sub.id, "failed", error_message="x", failure_code="y")
    assert store.requeue(sub.id) is True
    store.claim(sub.id, "w")
    store.update_status(sub.id, "interrupted")
    store.update_status(sub.id, "complete", interpretation_id="I9")
    assert store.get_submission(sub.id).status == "complete"
