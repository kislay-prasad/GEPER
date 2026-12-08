# ruff: noqa: F811, F401, F403, E402, E731, E741, PGH004, B018
"""QA area 4: FASTQ validation (Kim stage). Run: cd kim_pipeline && PYTHONPATH=. python -m pytest ../qa/pipeline/test_qa_fastq.py -p no:cacheprovider"""

import gzip
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "kim_pipeline"))
from pipeline.fastq.validator import FastqValidator, FastqValidationError  # noqa: E402


def w(path, text, gz=False):
    data = text.encode()
    (gzip.open(path, "wb") if gz else open(path, "wb")).write(data) if False else None
    if gz:
        with gzip.open(path, "wb") as f:
            f.write(data)
    else:
        with open(path, "wb") as f:
            f.write(data)
    return str(path)


def rec(name, seq="ACGTACGTAC", qual=None, plus="+"):
    return f"@{name}\n{seq}\n{plus}\n{qual if qual is not None else 'I' * len(seq)}\n"


GOOD = "".join(rec(f"r{i}/1") for i in range(20))
GOOD2 = "".join(rec(f"r{i}/2") for i in range(20))
V = FastqValidator


def test_valid_single_and_gz(tmp_path):
    s = V().validate_single(w(tmp_path / "a.fastq", GOOD))
    assert s.to_dict()
    V().validate_single(w(tmp_path / "a.fastq.gz", GOOD, gz=True))


def test_valid_paired(tmp_path):
    V().validate_paired(w(tmp_path / "1.fastq", GOOD), w(tmp_path / "2.fastq", GOOD2))


BAD = {
    "empty": "",
    "no_header_at": "r1\nACGT\n+\nIIII\n",
    "len_mismatch": "@r1\nACGTACGT\n+\nIIII\n",
    "bad_plus": "@r1\nACGT\nX\nIIII\n",
    "truncated_record": GOOD + "@r99\nACGT\n+\n",
    "non_acgt": "@r1\nACGT!!ZZ\n+\nIIIIIIII\n",
    "qual_out_of_range": "@r1\nACGT\n+\n\x01\x01\x01\x01\n",
    "binary_garbage": "\x00\x01\x02\xff" * 50,
    "only_header": "@r1\n",
    "blank_lines": "\n\n\n",
}


@pytest.mark.parametrize("case", sorted(BAD))
def test_invalid_single_rejected_cleanly(tmp_path, case):
    p = tmp_path / f"{case}.fastq"
    with open(p, "wb") as f:
        f.write(BAD[case].encode("latin-1"))
    with pytest.raises(FastqValidationError):
        V().validate_single(str(p))


def test_corrupt_gzip(tmp_path):
    p = tmp_path / "c.fastq.gz"
    raw = gzip.compress(GOOD.encode())
    with open(p, "wb") as f:
        f.write(raw[: len(raw) // 2])
    with pytest.raises((FastqValidationError, EOFError, OSError)):
        V().validate_single(str(p))


def test_missing_file(tmp_path):
    with pytest.raises((FastqValidationError, FileNotFoundError)):
        V().validate_single(str(tmp_path / "nope.fastq"))


def test_paired_mismatch_count(tmp_path):
    with pytest.raises(FastqValidationError):
        V().validate_paired(w(tmp_path / "1.fastq", GOOD), w(tmp_path / "2.fastq", GOOD2 + rec("extra/2")))


def test_paired_name_mismatch(tmp_path):
    other = "".join(rec(f"zz{i}/2") for i in range(20))
    with pytest.raises(FastqValidationError):
        V().validate_paired(w(tmp_path / "1.fastq", GOOD), w(tmp_path / "2.fastq", other))


def test_paired_same_file_twice_rejected(tmp_path):
    p = w(tmp_path / "1.fastq", GOOD)
    with pytest.raises(FastqValidationError):
        V().validate_paired(p, p)


def test_paired_both_mates_are_R1(tmp_path):
    with pytest.raises(FastqValidationError):
        V().validate_paired(w(tmp_path / "1.fastq", GOOD), w(tmp_path / "2.fastq", GOOD))


def test_paired_swapped_mates(tmp_path):
    with pytest.raises(FastqValidationError):
        V().validate_paired(w(tmp_path / "1.fastq", GOOD2), w(tmp_path / "2.fastq", GOOD))
