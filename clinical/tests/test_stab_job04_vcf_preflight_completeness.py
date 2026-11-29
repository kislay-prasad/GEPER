"""
JOB-04 (preflight half): a truncated or corrupt compressed VCF is refused at preflight as `vcf_unreadable`.

BEFORE (reproduced by the audit): every validator read only the first lines, so a `.vcf.gz` cut off mid-stream passed
vcf_file_ok / header_ok / variants_ok / build_ok and the engine later died on a raw EOFError (or, for a plain VCF cut at a line
boundary, "completed" a half file). NOT covered, by design: the plain-text case needs a completeness contract from whatever
places the file (manifest / expected checksum) -- a register decision.
"""

import gzip

import pytest

from clinical.tests.test_clinical_domain import conn, dao  # noqa: F401  (fixtures)

HEADER = "##fileformat=VCFv4.2\n##assembly=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"


def _body(n):
    return "".join(f"1\t{100 + i}\t.\tA\tG\t50\tPASS\t.\tGT\t0/1\n" for i in range(n))


def _write_gz(path, n=30000):
    with gzip.open(path, "wt") as fh:
        fh.write(HEADER + _body(n))


def test_a_complete_gz_is_ok(dao, tmp_path):
    p = tmp_path / "ok.vcf.gz"
    _write_gz(p)
    assert dao.validate_vcf_file(str(p)) == "vcf_file_ok"


def test_a_truncated_gz_is_unreadable_and_every_later_validator_would_have_passed_it(dao, tmp_path):
    full = tmp_path / "full.vcf.gz"
    _write_gz(full)
    cut = tmp_path / "cut.vcf.gz"
    cut.write_bytes(full.read_bytes()[: full.stat().st_size // 2])
    # the premise of the defect: the head-only validators are happy with it
    assert dao.validate_vcf_header(str(cut)) == "header_ok"
    assert dao.validate_vcf_variant_count(str(cut)) == "variants_ok"
    # the fix
    assert dao.validate_vcf_file(str(cut)) == "vcf_unreadable"


def test_a_corrupt_deflate_member_is_unreadable(dao, tmp_path):
    p = tmp_path / "bad.vcf.gz"
    _write_gz(p)
    raw = bytearray(p.read_bytes())
    for i in range(len(raw) // 2, len(raw) // 2 + 64):
        raw[i] ^= 0xFF
    p.write_bytes(bytes(raw))
    assert dao.validate_vcf_file(str(p)) == "vcf_unreadable"


@pytest.mark.parametrize(
    "name,content,expected",
    [("a.vcf", HEADER + _body(3), "vcf_file_ok"), ("n.vcf", "NOT A VCF\n", "vcf_format_invalid")],
)
def test_plain_text_behaviour_is_unchanged(dao, tmp_path, name, content, expected):
    p = tmp_path / name
    p.write_text(content)
    assert dao.validate_vcf_file(str(p)) == expected


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
