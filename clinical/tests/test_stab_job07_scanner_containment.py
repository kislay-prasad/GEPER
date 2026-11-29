"""
JOB-07: the FASTQ scanner does not follow symlinks and one bad file does not abort an organisation's scan. (Stabilisation sprint.)

BEFORE (reproduced by the audit): org A's `incoming/` held two symlinks named like A's sample's reads that pointed at org B's real
FASTQ pair. The second scan ingested them: the path and the checksums recorded against org A's sample were org B's reads.
NOW: a symlink (file, or the `incoming` directory itself) is refused by name; a file that vanishes or grows during the scan defers
that one set instead of aborting the scan or recording a fragment checksum.

No database: the DAO is a recording fake, because what is under test is which files the scanner is willing to hand to it.
"""

import gzip
import os
import uuid
from types import SimpleNamespace

import pytest

from clinical.ingestion import FastqScanner


class RecordingDao:
    def __init__(self):
        self.recorded = []

    def find_fastq_set_by_checksums(self, session, r1, r2):
        return None

    def record_fastq_set(self, session, **kwargs):
        self.recorded.append(kwargs)
        return uuid.uuid4()


def _gz(path, payload: bytes):
    with gzip.open(path, "wb") as fh:
        fh.write(payload)


def _pair(directory, sample, payload=b"@r\nACGT\n+\nIIII\n"):
    r1 = directory / f"{sample}_S1_L001_R1_001.fastq.gz"
    r2 = directory / f"{sample}_S1_L001_R2_001.fastq.gz"
    _gz(r1, payload)
    _gz(r2, payload)
    return r1, r2


@pytest.fixture
def world(tmp_path):
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    for org in (org_a, org_b):
        (tmp_path / str(org) / "incoming").mkdir(parents=True)
    dao = RecordingDao()
    scanner = FastqScanner(dao, tmp_path)
    return SimpleNamespace(
        root=tmp_path,
        a=org_a,
        b=org_b,
        dao=dao,
        scanner=scanner,
        inc_a=tmp_path / str(org_a) / "incoming",
        inc_b=tmp_path / str(org_b) / "incoming",
    )


def _scan_twice(world, org):
    session = SimpleNamespace(org_id=org)
    first = world.scanner.scan_org(session)
    second = world.scanner.scan_org(session)  # the stability window needs two sightings
    return first, second


def test_an_ordinary_pair_is_still_deferred_then_ingested(world):
    sample = str(uuid.uuid4())
    _pair(world.inc_a, sample)
    first, second = _scan_twice(world, world.a)
    assert [o.reason for o in first.deferred] == ["awaiting_size_stability"]
    assert [o.reason for o in second.ingested] == ["ingested"] and len(world.dao.recorded) == 1


def test_symlinks_to_another_organisations_reads_are_refused_by_name_and_never_recorded(world):
    b_sample = str(uuid.uuid4())
    b1, b2 = _pair(world.inc_b, b_sample)
    a_sample = str(uuid.uuid4())
    os.symlink(b1, world.inc_a / f"{a_sample}_S1_L001_R1_001.fastq.gz")
    os.symlink(b2, world.inc_a / f"{a_sample}_S1_L001_R2_001.fastq.gz")

    first, second = _scan_twice(world, world.a)

    assert world.dao.recorded == [], "org B's reads must never be recorded against org A's sample"
    assert sorted(o.reason for o in second.rejected) == ["symlink_not_allowed", "symlink_not_allowed"]
    assert not second.ingested and not second.deferred


def test_a_symlink_to_a_file_outside_the_root_is_refused(world, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    o1, o2 = _pair(outside, str(uuid.uuid4()))
    a_sample = str(uuid.uuid4())
    os.symlink(o1, world.inc_a / f"{a_sample}_S1_L001_R1_001.fastq.gz")
    os.symlink(o2, world.inc_a / f"{a_sample}_S1_L001_R2_001.fastq.gz")
    _, second = _scan_twice(world, world.a)
    assert world.dao.recorded == [] and len(second.rejected) == 2


def test_a_symlinked_incoming_directory_reads_nothing(world):
    _pair(world.inc_b, str(uuid.uuid4()))
    org_c = uuid.uuid4()
    (world.root / str(org_c)).mkdir()
    os.symlink(world.inc_b, world.root / str(org_c) / "incoming")
    _, second = _scan_twice(world, org_c)
    assert world.dao.recorded == []
    assert [o.reason for o in second.rejected] == ["incoming_directory_outside_organisation"]


def test_a_real_pair_beside_a_symlink_is_still_ingested(world):
    """The symlink refusal is per file: it must not take the organisation's good files down with it."""
    good = str(uuid.uuid4())
    _pair(world.inc_a, good)
    b1, _ = _pair(world.inc_b, str(uuid.uuid4()))
    os.symlink(b1, world.inc_a / f"{uuid.uuid4()}_S1_L001_R1_001.fastq.gz")
    _, second = _scan_twice(world, world.a)
    assert [o.sample_id for o in second.ingested] == [good]
    assert [o.reason for o in second.rejected] == ["symlink_not_allowed"]


def test_a_file_that_vanishes_between_scans_does_not_abort_the_scan(world):
    keep, gone = str(uuid.uuid4()), str(uuid.uuid4())
    _pair(world.inc_a, keep)
    g1, g2 = _pair(world.inc_a, gone)
    session = SimpleNamespace(org_id=world.a)
    world.scanner.scan_org(session)
    g1.unlink()  # between the first sighting and the second
    second = world.scanner.scan_org(session)  # used to raise FileNotFoundError out of the whole scan
    assert [o.sample_id for o in second.ingested] == [keep]


def test_a_file_that_grows_while_it_is_hashed_is_deferred_not_recorded(world, monkeypatch):
    sample = str(uuid.uuid4())
    r1, r2 = _pair(world.inc_a, sample)
    session = SimpleNamespace(org_id=world.a)
    world.scanner.scan_org(session)

    original = FastqScanner._checksum

    def growing(self, path):
        digest = original(self, path)
        with open(r2, "ab") as fh:  # the writer is still going
            fh.write(b"more")
        return digest

    monkeypatch.setattr(FastqScanner, "_checksum", growing)
    second = world.scanner.scan_org(session)
    assert world.dao.recorded == []
    assert [o.reason for o in second.deferred] == ["changed_during_scan"]
