"""
pipeline/variant_calling/vcf_validation.py
───────────────────────────────────────────
Structural validation of the VCF a variant caller wrote, before anything downstream may treat the run as "caller completed".

A zero-record VCF is VALID output (a caller that ran and found nothing). A missing/garbled/truncated/foreign-sample file is NOT
valid and raises `FastqPipelineError`; nothing here repairs, pads or defaults a file.

Checks:
  * the file exists and is non-empty, ends with a newline (a cut-off write does not), and has a `##fileformat=VCF` first line;
  * exactly one `#CHROM` header line, with the 8 fixed columns, before any record;
  * sample identity: exactly one sample column and its name equals `expected_sample` (FreeBayes takes it from the BAM `@RG SM`,
    so a BAM of another sample - or one without a read group, which FreeBayes labels `unknown` - is caught here);
  * every record has >= 8 tab-separated fields, an integer POS >= 1, a non-empty REF of A/C/G/T/N, ALT of bases or symbolic alleles;
  * with `contig_lengths` (from the reference `.fai`): every CHROM is a reference contig and POS lies within it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from geper.pipeline.fastq.pipeline import FastqPipelineError

_BASES = re.compile(r"^[ACGTNacgtn]+$")
_ALT = re.compile(r"^([ACGTNacgtn]+|\*|<[^<>\s]+>|[ACGTNacgtn]*[\[\]][^\s]+[\[\]][ACGTNacgtn]*)$")
_FIXED = ["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO"]


@dataclass(frozen=True)
class VcfSummary:
    path: str
    sample: str
    records: int


def read_fai_lengths(fasta: str) -> Dict[str, int]:
    fai = Path(fasta + ".fai")
    if not fai.exists():
        return {}
    out: Dict[str, int] = {}
    for line in fai.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


def _fail(path: str, why: str, stage: str) -> "FastqPipelineError":
    return FastqPipelineError(f"Variant-caller VCF {path!r} is not valid: {why}", stage=stage)


def validate_caller_vcf(
    path: str,
    expected_sample: Optional[str],
    contig_lengths: Optional[Dict[str, int]] = None,
    stage: str = "variant_calling.vcf_validation",
) -> VcfSummary:
    p = Path(path)
    if not p.is_file():
        raise _fail(path, "file does not exist", stage)
    data = p.read_bytes()
    if not data.strip():
        raise _fail(path, "file is empty (a completed caller always writes a header)", stage)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _fail(path, f"not UTF-8 text ({exc.reason})", stage) from exc
    if not text.endswith("\n"):
        raise _fail(path, "file does not end with a newline (truncated write)", stage)
    lines = text.split("\n")[:-1]
    if not lines[0].startswith("##fileformat=VCF"):
        raise _fail(path, "first line is not a ##fileformat=VCF line", stage)

    header_idx = [i for i, ln in enumerate(lines) if ln.startswith("#CHROM")]
    if len(header_idx) != 1:
        raise _fail(path, f"expected exactly one #CHROM line, found {len(header_idx)}", stage)
    h = header_idx[0]
    if any(not ln.startswith("#") for ln in lines[:h]):
        raise _fail(path, "a record appears before the #CHROM line", stage)
    cols = lines[h].split("\t")
    if cols[:8] != _FIXED:
        raise _fail(path, "#CHROM line does not carry the 8 fixed VCF columns", stage)
    samples = cols[9:] if len(cols) > 8 and cols[8] == "FORMAT" else []
    if len(cols) > 8 and cols[8] != "FORMAT":
        raise _fail(path, "9th header column is not FORMAT", stage)
    if len(samples) != 1:
        raise _fail(path, f"expected exactly one sample column, found {len(samples)}", stage)
    if expected_sample is not None and samples[0] != expected_sample:
        raise _fail(
            path,
            f"sample identity mismatch: VCF sample is {samples[0]!r}, run sample is {expected_sample!r} "
            "(wrong BAM, or the BAM has no @RG SM tag)",
            stage,
        )

    n = 0
    for lineno, ln in enumerate(lines[h + 1 :], start=h + 2):
        if not ln or ln.startswith("#"):
            if ln.startswith("#"):
                continue
            raise _fail(path, f"blank line at {lineno}", stage)
        f = ln.split("\t")
        if len(f) < 10:
            raise _fail(path, f"line {lineno}: {len(f)} fields (need 10 with a sample column)", stage)
        chrom, pos, ref, alt = f[0], f[1], f[3], f[4]
        if not pos.isdigit() or int(pos) < 1:
            raise _fail(path, f"line {lineno}: POS {pos!r} is not a positive integer", stage)
        if not _BASES.match(ref):
            raise _fail(path, f"line {lineno}: REF {ref!r} is not a base string", stage)
        if not all(_ALT.match(a) for a in alt.split(",")):
            raise _fail(path, f"line {lineno}: ALT {alt!r} is not a valid allele list", stage)
        if contig_lengths:
            if chrom not in contig_lengths:
                raise _fail(path, f"line {lineno}: contig {chrom!r} is not in the reference", stage)
            if int(pos) + len(ref) - 1 > contig_lengths[chrom]:
                raise _fail(path, f"line {lineno}: {chrom}:{pos} extends past the contig end", stage)
        n += 1
    return VcfSummary(path=path, sample=samples[0], records=n)
