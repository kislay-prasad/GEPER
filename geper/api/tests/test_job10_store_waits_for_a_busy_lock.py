"""JOB-10: every store connection waits up to 30 s for the SQLite write lock, so a writer holding the file for >5 s no longer
makes the worker's terminal status write (or the API insert) fail with "database is locked"."""

import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import pytest

from api.submission_store import SubmissionStore

HOLD_SECONDS = 6.5  # longer than the old 5 s default


@pytest.fixture
def store():
    with tempfile.TemporaryDirectory() as tmp:
        yield SubmissionStore(Path(tmp) / "s.db")


def _hold_the_write_lock(path, seconds, ready):
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    ready.set()
    time.sleep(seconds)
    conn.execute("ROLLBACK")
    conn.close()


def _with_a_held_lock(store, action):
    ready = threading.Event()
    holder = threading.Thread(target=_hold_the_write_lock, args=(store.db_path, HOLD_SECONDS, ready))
    holder.start()
    assert ready.wait(10)
    started = time.monotonic()
    try:
        return action(), time.monotonic() - started
    finally:
        holder.join(30)


def test_the_finish_write_waits_for_the_lock_instead_of_failing_after_five_seconds(store):
    sub = store.create_submission(
        org_id="o", submission_key="k", vcf_path="/v", assembly="GRCh38", sample_ref="s", consent_ref="c"
    )
    _, waited = _with_a_held_lock(store, lambda: store.update_status(sub.id, "complete", interpretation_id="I1"))
    assert waited >= HOLD_SECONDS - 1.0, "it must actually have waited for the holder"
    assert store.get_submission(sub.id).status == "complete"


def test_the_api_insert_waits_too(store):
    (result, replayed), waited = _with_a_held_lock(
        store,
        lambda: store.create_or_replay_submission(
            org_id="o", submission_key="k2", vcf_path="/v", assembly="GRCh38", sample_ref="s", consent_ref="c"
        ),
    )
    assert replayed is False and result.id
