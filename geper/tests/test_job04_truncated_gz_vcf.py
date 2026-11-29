"""JOB-04 (engine part): a truncated or corrupt .vcf.gz is a named input error, not a raw EOFError. (Stabilisation sprint.)

NOT covered here, by design: a plain-text VCF cut at a line boundary is indistinguishable from a complete shorter file without a
manifest/checksum from whatever placed it -- that is a storage-contract decision (register: REQUIRES MY DECISION)."""

import gzip

import pytest

from pipeline.vcf_parser import VCFParser
from utils.exceptions import VCFParsingError

HEADER = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"


def _lines(n):
    return "".join(f"1\t{100 + i}\t.\tA\tG\t50\tPASS\t.\n" for i in range(n))


def test_a_complete_gz_still_parses(tmp_path):
    p = tmp_path / "ok.vcf.gz"
    with gzip.open(p, "wt") as fh:
        fh.write(HEADER + _lines(500))
    assert len(VCFParser(str(p)).parse()) == 500


def test_a_truncated_gz_raises_a_named_input_error(tmp_path):
    full = tmp_path / "full.vcf.gz"
    with gzip.open(full, "wt") as fh:
        fh.write(HEADER + _lines(20000))
    cut = tmp_path / "cut.vcf.gz"
    cut.write_bytes(full.read_bytes()[: full.stat().st_size // 2])
    with pytest.raises(VCFParsingError) as ctx:
        VCFParser(str(cut)).parse()
    assert "truncated or corrupt gzip" in str(ctx.value) and "cut.vcf.gz" in str(ctx.value)


def test_a_corrupt_gz_member_raises_a_named_input_error(tmp_path):
    p = tmp_path / "bad.vcf.gz"
    with gzip.open(p, "wt") as fh:
        fh.write(HEADER + _lines(20000))
    raw = bytearray(p.read_bytes())
    for i in range(len(raw) // 2, len(raw) // 2 + 64):
        raw[i] ^= 0xFF
    p.write_bytes(bytes(raw))
    with pytest.raises(VCFParsingError):
        VCFParser(str(p)).parse()
