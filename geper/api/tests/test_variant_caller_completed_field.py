"""
`variant_caller_completed`: the optional, additive submission field that ATTESTS the upstream variant caller ran to
completion. Absent / null / false = NOT attested (fail closed); only a literal `true` is an attestation. Stored in the
geper/api SQLite store (a backward-compatible `ALTER TABLE ... ADD COLUMN`; the CLINICAL PostgreSQL is untouched).
"""

import sqlite3
import tempfile
import uuid
from pathlib import Path

import pytest

from api.submission_store import SubmissionKeyConflictError, SubmissionStore
from api.tests import test_interpretations_api as _base

ORG_A, ORDER, SAMPLE, _body = _base.ORG_A, _base.ORDER, _base.SAMPLE, _base._body

# fixtures shared with the interpretations API tests
db_path = _base.db_path
store = _base.store
keys = _base.keys
client = _base.client
cleanup = _base.cleanup


def _create(store, **kw):
    args = dict(
        org_id=str(ORG_A),
        submission_key="k",
        vcf_path="/v/x.vcf",
        assembly="GRCh38",
        sample_ref="s",
        consent_ref="c",
        order_id=str(ORDER),
        sample_id=str(SAMPLE),
    )
    args.update(kw)
    return store.create_or_replay_submission(**args)


def test_absent_means_not_attested(store):
    submission, replayed = _create(store)
    assert replayed is False and submission.variant_caller_completed is None
    assert store.get_submission(submission.id).variant_caller_completed is None


@pytest.mark.parametrize("value", [True, False])
def test_the_value_round_trips_through_every_read_path(store, value):
    submission, _ = _create(store, variant_caller_completed=value)
    assert submission.variant_caller_completed is value
    assert store.get_submission(submission.id).variant_caller_completed is value
    assert [s.variant_caller_completed for s in store.get_queued_submissions()] == [value]
    store.update_status(submission.id, "failed", error_message="x", failure_code="vcf_no_variants")
    assert [s.variant_caller_completed for s in store.get_submissions_with_status("failed")] == [value]


def test_replay_of_the_same_request_is_a_replay_and_a_changed_attestation_is_a_conflict(store):
    first, _ = _create(store, variant_caller_completed=True)
    again, replayed = _create(store, variant_caller_completed=True)
    assert replayed is True and again.id == first.id and again.variant_caller_completed is True
    with pytest.raises(SubmissionKeyConflictError, match="variant_caller_completed"):
        _create(store, variant_caller_completed=False)


def test_none_and_false_are_the_same_work(store):
    first, _ = _create(store)
    again, replayed = _create(store, variant_caller_completed=False)
    assert replayed is True and again.id == first.id


def test_a_store_file_from_before_the_column_existed_is_upgraded_in_place_and_reads_not_attested():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        conn = sqlite3.connect(path)
        conn.execute(
            """CREATE TABLE submissions (
                id TEXT PRIMARY KEY, org_id TEXT NOT NULL, order_id TEXT, submission_key TEXT NOT NULL,
                vcf_path TEXT NOT NULL, assembly TEXT NOT NULL, sample_ref TEXT NOT NULL, consent_ref TEXT NOT NULL,
                status TEXT NOT NULL, interpretation_id TEXT, run_document_ref TEXT, error_message TEXT,
                hpo_terms TEXT, qc_metrics TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE(org_id, submission_key))"""
        )
        conn.execute(
            "INSERT INTO submissions VALUES ('old-1', ?, NULL, 'k-old', '/v/x.vcf', 'GRCh38', 's', 'c', 'queued', NULL, NULL, "
            "NULL, '{}', '{}', '2026-01-01', '2026-01-01')",
            (str(ORG_A),),
        )
        conn.commit()
        conn.close()
        upgraded = SubmissionStore(path)
        old = upgraded.get_submission("old-1")
        assert old is not None and old.variant_caller_completed is None  # NOT attested: fail closed
        new, _ = _create(upgraded, submission_key="k-new", variant_caller_completed=True)
        assert upgraded.get_submission(new.id).variant_caller_completed is True


# ── the HTTP contract ────────────────────────────────────────────────────────────────────────────────────────────────


def test_api_accepts_the_field_and_stores_it(client, store):
    response = client.post("/interpretations", json=_body(variant_caller_completed=True))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).variant_caller_completed is True


def test_api_without_the_field_is_unchanged_and_not_attested(client, store):
    response = client.post("/interpretations", json=_body(submission_key="plain"))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).variant_caller_completed is None


@pytest.mark.parametrize("bad", ["true", "yes", 1, 0, "1", [], {}])
def test_api_never_coerces_the_attestation(client, bad):
    response = client.post(
        "/interpretations", json=_body(submission_key=f"bad-{uuid.uuid4()}", variant_caller_completed=bad)
    )
    assert response.status_code == 422


def test_api_null_is_accepted_as_not_attested(client, store):
    response = client.post("/interpretations", json=_body(submission_key="n", variant_caller_completed=None))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).variant_caller_completed is None
