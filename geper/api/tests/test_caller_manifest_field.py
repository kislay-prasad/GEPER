"""
`caller_manifest`: the optional, additive submission field carrying the variant caller's completion MANIFEST
(schema geper-caller-manifest/1, shared/caller_manifest.py). It is EVIDENCE the worker validates against the submitted VCF, not a
verdict. The earlier boolean `variant_caller_completed` (a self-declaration) is REMOVED: the API refuses any value for it. Stored in
the geper/api SQLite store (a backward-compatible `ALTER TABLE ... ADD COLUMN`; the CLINICAL PostgreSQL is untouched).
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

M1 = {"schema_version": "geper-caller-manifest/1", "run_id": "r1", "sample_id": "S1", "marker": 1}
M2 = {**M1, "marker": 2}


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


def test_absent_means_no_manifest(store):
    submission, replayed = _create(store)
    assert replayed is False and submission.caller_manifest is None
    assert store.get_submission(submission.id).caller_manifest is None


def test_the_manifest_round_trips_through_every_read_path(store):
    submission, _ = _create(store, caller_manifest=M1)
    assert submission.caller_manifest == M1
    assert store.get_submission(submission.id).caller_manifest == M1
    assert [s.caller_manifest for s in store.get_queued_submissions()] == [M1]
    store.update_status(submission.id, "failed", error_message="x", failure_code="vcf_no_variants")
    assert [s.caller_manifest for s in store.get_submissions_with_status("failed")] == [M1]


def test_replay_of_the_same_request_is_a_replay_and_a_changed_manifest_is_a_conflict(store):
    first, _ = _create(store, caller_manifest=M1)
    again, replayed = _create(store, caller_manifest=dict(M1))
    assert replayed is True and again.id == first.id and again.caller_manifest == M1
    with pytest.raises(SubmissionKeyConflictError, match="caller_manifest"):
        _create(store, caller_manifest=M2)
    with pytest.raises(SubmissionKeyConflictError, match="caller_manifest"):
        _create(store)  # dropping the manifest is different work too


def test_a_store_file_from_before_the_column_existed_is_upgraded_in_place_and_reads_no_manifest():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "old.db"
        conn = sqlite3.connect(path)
        conn.execute(
            """CREATE TABLE submissions (
                id TEXT PRIMARY KEY, org_id TEXT NOT NULL, order_id TEXT, submission_key TEXT NOT NULL,
                vcf_path TEXT NOT NULL, assembly TEXT NOT NULL, sample_ref TEXT NOT NULL, consent_ref TEXT NOT NULL,
                status TEXT NOT NULL, interpretation_id TEXT, run_document_ref TEXT, error_message TEXT,
                hpo_terms TEXT, qc_metrics TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                variant_caller_completed INTEGER,
                UNIQUE(org_id, submission_key))"""
        )
        # a row written under the old contract: a bare boolean `1` is NOT evidence and is not read as a manifest
        conn.execute(
            "INSERT INTO submissions VALUES ('old-1', ?, NULL, 'k-old', '/v/x.vcf', 'GRCh38', 's', 'c', 'queued', NULL, NULL, "
            "NULL, '{}', '{}', '2026-01-01', '2026-01-01', 1)",
            (str(ORG_A),),
        )
        conn.commit()
        conn.close()
        upgraded = SubmissionStore(path)
        old = upgraded.get_submission("old-1")
        assert old is not None and old.caller_manifest is None  # not attested: fail closed
        new, _ = _create(upgraded, submission_key="k-new", caller_manifest=M1)
        assert upgraded.get_submission(new.id).caller_manifest == M1


# ── the HTTP contract ────────────────────────────────────────────────────────────────────────────────────────────────


def test_api_accepts_a_manifest_object_and_stores_it(client, store):
    response = client.post("/interpretations", json=_body(caller_manifest=M1))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).caller_manifest == M1


def test_api_without_a_manifest_is_unchanged_and_not_attested(client, store):
    response = client.post("/interpretations", json=_body(submission_key="plain"))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).caller_manifest is None


@pytest.mark.parametrize("bad", ["true", True, 1, [], "x"])
def test_api_refuses_a_manifest_that_is_not_an_object(client, bad):
    response = client.post("/interpretations", json=_body(submission_key=f"bad-{uuid.uuid4()}", caller_manifest=bad))
    assert response.status_code == 422


def test_api_refuses_an_oversized_manifest(client):
    huge = {**M1, "padding": "x" * 300_000}
    response = client.post("/interpretations", json=_body(submission_key=f"huge-{uuid.uuid4()}", caller_manifest=huge))
    assert response.status_code == 422


@pytest.mark.parametrize("value", [True, False, "true", 1, 0, [], {}])
def test_the_removed_boolean_attestation_is_refused_with_a_pointer_to_the_manifest(client, value):
    response = client.post(
        "/interpretations", json=_body(submission_key=f"bool-{uuid.uuid4()}", variant_caller_completed=value)
    )
    assert response.status_code == 422
    assert "caller_manifest" in response.text


def test_api_null_boolean_is_accepted_and_means_nothing(client, store):
    response = client.post("/interpretations", json=_body(submission_key="n", variant_caller_completed=None))
    assert response.status_code == 202
    assert store.get_submission(response.json()["id"]).caller_manifest is None
