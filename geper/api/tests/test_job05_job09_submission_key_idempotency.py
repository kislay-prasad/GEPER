"""
JOB-05 / JOB-09: `submission_key` idempotency is real. (Stabilisation sprint.)

JOB-05 BEFORE (reproduced by the audit): the same key sent with a different VCF, build, order and sample returned the FIRST
submission with `replayed=True` (HTTP 200): the caller was told its new work was accepted, attributed to the first sample.
NOW: the same key with different work is refused (HTTP 409); the same work still replays (200); another organisation's identical
key is still its own submission.

JOB-09 BEFORE (40 trials of 8 simultaneous identical requests): 55 unhandled IntegrityErrors and 7 `database is locked`. The
existence check ran outside the write transaction. NOW: 1 created + 7 replayed in every trial, no exception.
"""

import tempfile
import threading
from pathlib import Path

import pytest

from api.submission_store import SubmissionKeyConflictError, SubmissionStore

BASE = dict(
    org_id="org-1",
    submission_key="key-1",
    vcf_path="/v/A.vcf",
    assembly="GRCh38",
    sample_ref="smp-A",
    consent_ref="consent-A",
    order_id="ord-A",
    sample_id="sample-A",
    hpo_terms={"HP:0000001": 1},
    qc_metrics={"q": 1},
)


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        yield SubmissionStore(Path(tmp) / "s.db")


class TestADifferentRequestUnderTheSameKeyIsRefused:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("vcf_path", "/v/B.vcf"),
            ("assembly", "GRCh37"),
            ("sample_ref", "smp-B"),
            ("consent_ref", "consent-B"),
            ("order_id", "ord-B"),
            ("sample_id", "sample-B"),
            ("hpo_terms", {"HP:0000002": 1}),
            ("qc_metrics", {"q": 2}),
        ],
    )
    def test_each_field_difference_is_a_conflict_and_the_stored_row_is_unchanged(self, store, field, value):
        first, replayed = store.create_or_replay_submission(**BASE)
        assert replayed is False
        with pytest.raises(SubmissionKeyConflictError) as ctx:
            store.create_or_replay_submission(**dict(BASE, **{field: value}))
        assert field in str(ctx.value)
        stored = store.get_submission(first.id)
        assert getattr(stored, field) == BASE[field], "the original submission must be untouched"

    def test_the_same_request_is_still_an_ordinary_replay_returning_the_stored_work(self, store):
        first, _ = store.create_or_replay_submission(**BASE)
        again, replayed = store.create_or_replay_submission(**BASE)
        assert replayed is True and again.id == first.id
        assert (again.vcf_path, again.assembly, again.sample_id) == ("/v/A.vcf", "GRCh38", "sample-A")

    def test_another_organisation_with_the_same_key_is_not_a_replay_and_not_a_conflict(self, store):
        first, _ = store.create_or_replay_submission(**BASE)
        other, replayed = store.create_or_replay_submission(**dict(BASE, org_id="org-2", vcf_path="/v/Z.vcf"))
        assert replayed is False and other.id != first.id


class TestSimultaneousIdenticalRequests:
    def test_eight_at_once_make_one_row_and_no_exception(self, store):
        for trial in range(10):
            key = f"race-{trial}"
            barrier = threading.Barrier(8)
            outcomes = []

            def go():
                barrier.wait(30)
                try:
                    outcomes.append(store.create_or_replay_submission(**dict(BASE, submission_key=key)))
                except Exception as exc:  # noqa: BLE001 -- the observation
                    outcomes.append(exc)

            threads = [threading.Thread(target=go) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(120)
            errors = [o for o in outcomes if isinstance(o, Exception)]
            assert not errors, (trial, [repr(e) for e in errors])
            assert len(outcomes) == 8
            assert sum(1 for _, replayed in outcomes if not replayed) == 1, "exactly one request creates the submission"
            assert len({sub.id for sub, _ in outcomes}) == 1, "and all eight name the same submission"
