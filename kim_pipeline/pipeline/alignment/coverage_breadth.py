"""
pipeline/alignment/coverage_breadth.py
───────────────────────────────────────
`bases_at_20x`: the PERCENTAGE of the target bases covered by at least `min_depth` (20) reads, measured from the real BAM.
Nothing here estimates, extrapolates or defaults a value: it either measures from alignments or raises.

DEFINITION (also in docs/QC_BRIDGE_CONTRACT.md)
  unit         percent, 0-100 (same scale as q30_score); FLOORED to 4 decimals so rounding can never carry a value over a
               threshold it did not reach.
  numerator    number of target positions whose depth >= `min_depth`.
  denominator  number of target positions. Default target = every NON-N base of every contig in the reference FASTA (an N base
               is not a callable position, so it is excluded from both numerator and denominator). With `target_bed` the target
               is the merged union of the BED intervals (a capture/panel design); intervals are validated against the reference
               and N inside them is NOT removed (the design, not this code, decides the target).
  depth        `samtools depth -s -G 0x704 -q <min_baseq> -Q <min_mapq>`: unmapped, secondary, QC-fail and DUPLICATE reads are
               excluded; reads below the mapping-quality / bases below the base-quality floor are excluded; the overlap of a
               read pair is counted ONCE (`-s`), so a mate overlap never double-counts a base.
  reference    the BAM header (@SQ names and lengths) must equal the reference FASTA's contigs exactly; any difference means the
               BAM was not aligned to this reference and the computation REFUSES (FastqPipelineError) rather than guess.
  min_mapq / min_baseq defaults (20/20) are the same floors Kim's FreeBayes stage uses; they are configuration, not an approved
  clinical definition (docs/CLINICAL_CONFIGURATION_DECISIONS.md).
"""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from geper.pipeline.fastq.pipeline import FastqPipelineError, _require, _run

STAGE = "alignment.coverage_breadth"
EXCLUDED_FLAGS = "0x704"  # UNMAP | SECONDARY | QCFAIL | DUP


@dataclass(frozen=True)
class CoverageBreadth:
    min_depth: int
    value_pct: float
    positions_at_depth: int
    target_bases: int
    min_mapq: int
    min_baseq: int
    target: str
    method: str

    def to_dict(self) -> Dict:
        return asdict(self)


def _fai(reference_fasta: str) -> Dict[str, int]:
    fai = Path(reference_fasta + ".fai")
    if not fai.exists():
        _run([_require("samtools", STAGE), "faidx", reference_fasta], stage=STAGE)
    out: Dict[str, int] = {}
    for line in fai.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    if not out:
        raise FastqPipelineError(f"reference {reference_fasta!r} has no contigs", stage=STAGE)
    return out


def _bam_contigs(bam_path: str) -> Dict[str, int]:
    header = _run([_require("samtools", STAGE), "view", "-H", bam_path], stage=STAGE).stdout
    out: Dict[str, int] = {}
    for line in header.splitlines():
        if line.startswith("@SQ"):
            fields = dict(f.split(":", 1) for f in line.split("\t")[1:] if ":" in f)
            if "SN" in fields and fields.get("LN", "").isdigit():
                out[fields["SN"]] = int(fields["LN"])
    return out


def non_n_intervals(reference_fasta: str) -> List[Tuple[str, int, int]]:
    """0-based half-open intervals of the non-N bases of every contig, in FASTA order."""
    intervals: List[Tuple[str, int, int]] = []
    name: Optional[str] = None
    pos = 0
    run_start: Optional[int] = None

    def close(end: int) -> None:
        nonlocal run_start
        if name is not None and run_start is not None and end > run_start:
            intervals.append((name, run_start, end))
        run_start = None

    with open(reference_fasta, "rb") as fh:
        for raw in fh:
            if raw.startswith(b">"):
                close(pos)
                name = raw[1:].split()[0].decode()
                pos = 0
                run_start = None
                continue
            line = raw.strip()
            if not line:
                continue
            if b"N" not in line and b"n" not in line:
                if run_start is None:
                    run_start = pos
                pos += len(line)
                continue
            for ch in line:
                if ch in (78, 110):  # N / n
                    close(pos)
                elif run_start is None:
                    run_start = pos
                pos += 1
        close(pos)
    return intervals


def read_target_bed(bed_path: str, contigs: Dict[str, int]) -> List[Tuple[str, int, int]]:
    """Validated, sorted, MERGED intervals (overlaps counted once). Any malformed line raises."""
    p = Path(bed_path)
    if not p.is_file():
        raise FastqPipelineError(f"target BED not found: {bed_path!r}", stage=STAGE)
    raw: List[Tuple[str, int, int]] = []
    for n, line in enumerate(p.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith(("#", "track", "browser")):
            continue
        f = line.split("\t")
        if len(f) < 3 or not f[1].isdigit() or not f[2].isdigit():
            raise FastqPipelineError(f"target BED line {n} is malformed: {line[:80]!r}", stage=STAGE)
        chrom, start, end = f[0], int(f[1]), int(f[2])
        if chrom not in contigs:
            raise FastqPipelineError(f"target BED line {n}: contig {chrom!r} is not in the reference", stage=STAGE)
        if not (0 <= start < end <= contigs[chrom]):
            raise FastqPipelineError(f"target BED line {n}: interval {start}-{end} is invalid for {chrom}", stage=STAGE)
        raw.append((chrom, start, end))
    if not raw:
        raise FastqPipelineError("target BED contains no intervals", stage=STAGE)
    order = {c: i for i, c in enumerate(contigs)}
    raw.sort(key=lambda t: (order[t[0]], t[1], t[2]))
    merged: List[Tuple[str, int, int]] = []
    for chrom, start, end in raw:
        if merged and merged[-1][0] == chrom and start <= merged[-1][2]:
            merged[-1] = (chrom, merged[-1][1], max(merged[-1][2], end))
        else:
            merged.append((chrom, start, end))
    return merged


def compute_bases_at_depth(
    bam_path: str,
    reference_fasta: str,
    min_depth: int = 20,
    min_mapq: int = 20,
    min_baseq: int = 20,
    target_bed: Optional[str] = None,
) -> CoverageBreadth:
    if not Path(bam_path).is_file():
        raise FastqPipelineError(f"BAM not found: {bam_path!r}", stage=STAGE)
    if not Path(reference_fasta).is_file():
        raise FastqPipelineError(f"reference FASTA not found: {reference_fasta!r}", stage=STAGE)
    if min_depth < 1 or min_mapq < 0 or min_baseq < 0:
        raise FastqPipelineError("min_depth must be >= 1 and quality floors >= 0", stage=STAGE)
    samtools = _require("samtools", STAGE)

    ref_contigs = _fai(reference_fasta)
    bam_contigs = _bam_contigs(bam_path)
    if bam_contigs != ref_contigs:
        raise FastqPipelineError(
            "BAM header contigs differ from the reference FASTA (names or lengths): the BAM was not aligned to this "
            "reference; coverage breadth is not computed",
            stage=STAGE,
        )

    if target_bed:
        regions = read_target_bed(target_bed, ref_contigs)
        target_desc = f"BED:{os.path.basename(target_bed)}"
    else:
        regions = non_n_intervals(reference_fasta)
        target_desc = "non-N bases of all reference contigs"
    target_bases = sum(e - s for _, s, e in regions)
    if target_bases <= 0:
        raise FastqPipelineError("target has zero bases; coverage breadth is undefined", stage=STAGE)

    with tempfile.TemporaryDirectory(prefix="cov_bed_") as tmp:
        bed = os.path.join(tmp, "target.bed")
        with open(bed, "w") as fh:
            fh.writelines(f"{c}\t{s}\t{e}\n" for c, s, e in regions)
        cmd = [
            samtools, "depth", "-s", "-G", EXCLUDED_FLAGS, "-q", str(min_baseq), "-Q", str(min_mapq), "-b", bed, bam_path,
        ]
        counted = 0
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert proc.stdout is not None and proc.stderr is not None
        try:
            for line in proc.stdout:
                cols = line.rstrip("\n").split("\t")
                if len(cols) != 3 or not cols[2].isdigit():
                    proc.kill()
                    raise FastqPipelineError(f"unparseable samtools depth line: {line[:80]!r}", stage=STAGE)
                if int(cols[2]) >= min_depth:
                    counted += 1
            err = proc.stderr.read()
            rc = proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
    if rc != 0:
        raise FastqPipelineError(f"samtools depth failed (exit {rc}): {err.strip()[:500]}", stage=STAGE)
    if counted > target_bases:
        raise FastqPipelineError("internal inconsistency: positions at depth exceed target size", stage=STAGE)

    value = math.floor(100.0 * counted / target_bases * 1e4) / 1e4
    return CoverageBreadth(
        min_depth=min_depth,
        value_pct=value,
        positions_at_depth=counted,
        target_bases=target_bases,
        min_mapq=min_mapq,
        min_baseq=min_baseq,
        target=target_desc,
        method=f"samtools depth -s -G {EXCLUDED_FLAGS} -q {min_baseq} -Q {min_mapq}",
    )
