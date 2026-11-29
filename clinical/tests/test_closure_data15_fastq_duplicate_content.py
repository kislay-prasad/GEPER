# ruff: noqa: F811
"""
Closure sprint, DATA-15: byte-identical FASTQ files under a DIFFERENT sample id.

BEFORE: the scanner's probe was keyed on the checksum pair alone, so a renamed copy of sample S1's reads named for sample S2 was
reported `skipped / already_recorded` with S1's set id, S2 never got a row, and nothing told an operator (a sample mix-up or a
duplicate submission was discarded silently). Two scanners racing could both pass the probe and both insert.

NOW: the probe also asks WHOSE rows hold the pair. The same sample again is still `already_recorded`; another sample of the same
organisation is a `rejected` outcome `duplicate_content_other_sample` naming both samples, nothing is recorded for the new sample,
and ONE exception (reason `fastq_duplicate_content_other_sample`, owner lab_operator) is put on the new sample's order and stays
one however often the file is rescanned. `record_fastq_set` is serialised per checksum pair, so a racing second writer finds the
first one's row instead of adding a duplicate. A symlink in `incoming/` was already refused by name (JOB-07,
`test_stab_job07_scanner_containment.py`); one case is repeated here against the real database.

NOT DECIDED HERE (register): whether identical FASTQ content for two samples is EVER legitimate (re-sequencing), and so whether
the index should become UNIQUE. The scanner treats it as an exception for a person to resolve, not as a final refusal.
"""

import shutil
import threading
import uuid
from datetime import datetime, timezone

import pytest

from clinical.data_access import BcryptHasher, DataAccess, NotFoundError, SystemClock
from clinical.tests.test_fastq_scanner import (  # noqa: F401  (fixtures and helpers)
    DSN,
    _incoming,
    _rows,
    _scan_twice,
    _scanner,
    _write_pair,
    conn,
    dao,
    root,
    two_orgs,
)

NOW = datetime(2026, 9, 8, 12, 0, 0, tzinfo=timezone.utc)
REASON = "fastq_duplicate_content_other_sample"


def _second_sample(conn, org):
    """A second sample on the SAME order as the organisation's first one. Fixture setup only."""
    sample_id = uuid.uuid4()
    with conn.cursor() as cur:
        cur.execute("SELECT order_id, collected_by FROM samples WHERE sample_id = %s", (org["sample_id"],))
        order_id, collected_by = cur.fetchone()
        cur.execute(
            "INSERT INTO samples (sample_id, order_id, org_id, type, collected_at, collected_by, qc_status) "
            "VALUES (%s, %s, %s, 'blood', %s, %s, 'passed')",
            (sample_id, order_id, org["org_id"], NOW, collected_by),
        )
    conn.commit()
    return sample_id, order_id


def _copy_pair(directory, r1, r2, sample_id, tag="S2_L001"):
    """A BYTE-IDENTICAL copy of an existing pair, named for another sample."""
    c1 = directory / f"{sample_id}_{tag}_R1_001.fastq.gz"
    c2 = directory / f"{sample_id}_{tag}_R2_001.fastq.gz"
    shutil.copyfile(r1, c1)
    shutil.copyfile(r2, c2)
    return c1, c2


def _exceptions(conn, org_id, order_id):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, status, owner, category, error_message FROM exceptions "
            "WHERE org_id = %s AND order_id = %s AND reason_code = %s",
            (org_id, order_id, REASON),
        )
        return cur.fetchall()


def _event_count(conn, exc_id):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM exception_events WHERE exception_id = %s", (exc_id,))
        return cur.fetchone()[0]


class TestSameBytesUnderAnotherSample:
    def _setup(self, dao, conn, two_orgs, root):
        a = two_orgs["a"]
        directory = _incoming(root, a["org_id"])
        r1, r2, _, _ = _write_pair(directory, a["sample_id"])
        scanner = _scanner(dao, root)
        _scan_twice(scanner, a["session"])
        conn.commit()
        assert len(_rows(conn, a["org_id"])) == 1
        s2, order_id = _second_sample(conn, a)
        _copy_pair(directory, r1, r2, s2)
        return a, scanner, s2, order_id, directory

    def test_the_copy_is_rejected_naming_both_samples_and_nothing_is_recorded_for_the_new_sample(
        self, dao, conn, two_orgs, root
    ):
        a, scanner, s2, order_id, _ = self._setup(dao, conn, two_orgs, root)
        _, second = _scan_twice(scanner, a["session"])
        conn.commit()
        mismatch = [o for o in second.rejected if o.reason == "duplicate_content_other_sample"]
        assert len(mismatch) == 1, (second.rejected, second.skipped)
        assert mismatch[0].sample_id == str(s2)
        assert str(a["sample_id"]) in mismatch[0].detail
        assert not any(o.sample_id == str(s2) for o in second.skipped + second.ingested)
        rows = _rows(conn, a["org_id"])
        assert [r[1] for r in rows] == [a["sample_id"]], "S2 must not get a FASTQ set"

    def test_an_operator_visible_exception_is_recorded_on_the_new_samples_order(self, dao, conn, two_orgs, root):
        a, scanner, s2, order_id, _ = self._setup(dao, conn, two_orgs, root)
        _scan_twice(scanner, a["session"])
        conn.commit()
        (exc,) = _exceptions(conn, a["org_id"], order_id)
        assert exc[1:4] == ("open", "lab_operator", "validation_failure")
        assert str(s2) in exc[4] and str(a["sample_id"]) in exc[4]
        listed = dao.get_exceptions_for_order(a["session"], order_id)
        assert [e.reason_code for e in listed] == [REASON]
        assert [e.status for e in dao.list_open_exceptions(a["session"])] == ["open"]

    def test_rescanning_every_cycle_does_not_pile_up_exceptions_or_events(self, dao, conn, two_orgs, root):
        a, scanner, s2, order_id, _ = self._setup(dao, conn, two_orgs, root)
        _scan_twice(scanner, a["session"])
        conn.commit()
        (exc,) = _exceptions(conn, a["org_id"], order_id)
        events = _event_count(conn, exc[0])
        for _ in range(4):
            scanner.scan_org(a["session"])
            conn.commit()
        rows = _exceptions(conn, a["org_id"], order_id)
        assert [r[0] for r in rows] == [exc[0]]
        assert _event_count(conn, exc[0]) == events == 1

    def test_the_same_sample_offering_the_same_bytes_is_still_already_recorded(self, dao, conn, two_orgs, root):
        """The positive twin: the fix must not turn ordinary idempotency into an exception."""
        a = two_orgs["a"]
        directory = _incoming(root, a["org_id"])
        r1, r2, _, _ = _write_pair(directory, a["sample_id"])
        scanner = _scanner(dao, root)
        _scan_twice(scanner, a["session"])
        conn.commit()
        _copy_pair(directory, r1, r2, a["sample_id"], tag="S9_L009")
        _, third = _scan_twice(scanner, a["session"])
        conn.commit()
        assert [o.reason for o in third.skipped] == ["already_recorded", "already_recorded"]
        assert third.rejected == []
        assert len(_rows(conn, a["org_id"])) == 1
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM exceptions WHERE org_id = %s", (a["org_id"],))
            assert cur.fetchone()[0] == 0

    def test_a_copy_for_a_sample_that_does_not_exist_is_rejected_with_no_exception(self, dao, conn, two_orgs, root):
        a = two_orgs["a"]
        directory = _incoming(root, a["org_id"])
        r1, r2, _, _ = _write_pair(directory, a["sample_id"])
        scanner = _scanner(dao, root)
        _scan_twice(scanner, a["session"])
        conn.commit()
        ghost = uuid.uuid4()
        _copy_pair(directory, r1, r2, ghost)
        third = scanner.scan_org(a["session"])
        fourth = scanner.scan_org(a["session"])
        conn.commit()
        (outcome,) = [o for o in fourth.rejected if o.sample_id == str(ghost)]
        assert outcome.reason == "duplicate_content_other_sample" and "sample not found" in outcome.detail
        assert [r for r in _rows(conn, a["org_id"])][0][1] == a["sample_id"] and len(_rows(conn, a["org_id"])) == 1
        assert third is not None

    def test_the_other_organisations_identical_bytes_are_not_a_duplicate(self, dao, conn, two_orgs, root):
        """Tenant scope: org B holding the same bytes is not "another sample of this organisation"."""
        a, b = two_orgs["a"], two_orgs["b"]
        r1, r2, _, _ = _write_pair(_incoming(root, a["org_id"]), a["sample_id"])
        _scan_twice(_scanner(dao, root), a["session"])
        conn.commit()
        _copy_pair(_incoming(root, b["org_id"]), r1, r2, b["sample_id"], tag="S1_L001")
        _, second = _scan_twice(_scanner(dao, root), b["session"])
        conn.commit()
        assert [o.reason for o in second.ingested] == ["ingested"] and second.rejected == []
        assert len(_rows(conn, b["org_id"])) == 1


class TestTheDataAccessMethods:
    def test_flag_requires_the_system_role_and_the_sample_must_be_this_organisations(self, dao, conn, two_orgs):
        from clinical.data_access import AuthorizationError

        a, b = two_orgs["a"], two_orgs["b"]
        human = dao.login("admin@scan-A.test", a["org_id"], "password")
        with pytest.raises(AuthorizationError):
            dao.flag_fastq_duplicate_content(human, a["sample_id"], [uuid.uuid4()], [uuid.uuid4()])
        conn.rollback()
        for foreign_or_invented in (b["sample_id"], uuid.uuid4()):
            with pytest.raises(NotFoundError):
                dao.flag_fastq_duplicate_content(a["session"], foreign_or_invented, [uuid.uuid4()], [uuid.uuid4()])
            conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM exceptions")
            assert cur.fetchone()[0] == 0

    def test_list_by_checksums_is_organisation_scoped(self, dao, conn, two_orgs, root):
        a, b = two_orgs["a"], two_orgs["b"]
        _write_pair(_incoming(root, a["org_id"]), a["sample_id"])
        _, _ = _scan_twice(_scanner(dao, root), a["session"])
        conn.commit()
        row = _rows(conn, a["org_id"])[0]
        assert dao.list_fastq_sets_by_checksums(a["session"], row[4], row[5]) == [(row[0], a["sample_id"])]
        assert dao.list_fastq_sets_by_checksums(b["session"], row[4], row[5]) == []

    def test_recording_the_same_observation_twice_returns_the_first_row(self, dao, conn, two_orgs):
        a = two_orgs["a"]
        first = dao.record_fastq_set(a["session"], a["sample_id"], "/x/r1", "/x/r2", "c1", "c2", NOW)
        conn.commit()
        second = dao.record_fastq_set(a["session"], a["sample_id"], "/y/r1", "/y/r2", "c1", "c2", NOW)
        conn.commit()
        assert second == first
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM fastq_sets WHERE org_id = %s", (a["org_id"],))
            assert cur.fetchone()[0] == 1
        # a different checksum pair is still a different observation
        third = dao.record_fastq_set(a["session"], a["sample_id"], "/x/r1", "/x/r2", "c1", "c3", NOW)
        conn.commit()
        assert third != first

    def test_two_writers_racing_on_the_same_observation_insert_one_row(self, dao, conn, two_orgs):
        psycopg = pytest.importorskip("psycopg")
        a = two_orgs["a"]
        results: list = []
        errors: list = []
        barrier = threading.Barrier(2)

        def writer():
            connection = psycopg.connect(DSN, autocommit=False, connect_timeout=10)
            try:
                worker_dao = DataAccess(connection, clock=SystemClock(), password_hasher=BcryptHasher(rounds=4))
                barrier.wait(timeout=10)
                results.append(
                    worker_dao.record_fastq_set(a["session"], a["sample_id"], "/r/1", "/r/2", "race1", "race2", NOW)
                )
                connection.commit()
            except Exception as exc:  # pragma: no cover - reported through the assertion below
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=writer) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert errors == []
        assert len(results) == 2 and results[0] == results[1]
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM fastq_sets WHERE r1_checksum = 'race1'")
            assert cur.fetchone()[0] == 1


class TestSymlinkEscapeStaysRefused:
    def test_a_link_to_another_organisations_reads_is_refused_by_name_and_not_recorded(self, dao, conn, two_orgs, root):
        a, b = two_orgs["a"], two_orgs["b"]
        r1, r2, _, _ = _write_pair(_incoming(root, b["org_id"]), b["sample_id"])
        directory = _incoming(root, a["org_id"])
        (directory / f"{a['sample_id']}_S1_L001_R1_001.fastq.gz").symlink_to(r1)
        (directory / f"{a['sample_id']}_S1_L001_R2_001.fastq.gz").symlink_to(r2)
        _, second = _scan_twice(_scanner(dao, root), a["session"])
        conn.commit()
        assert {o.reason for o in second.rejected} == {"symlink_not_allowed"}
        assert _rows(conn, a["org_id"]) == []
