"""`bases_at_20x` measured from real alignments (bwa + samtools). Expected values are computed INDEPENDENTLY, in Python, from the
known positions of the synthetic reads - not by re-running the tool under test.

Synthetic reads only (pseudo-random reference from a fixed seed). Not a clinical validation; no threshold is asserted as clinical.
"""

from __future__ import annotations

import math
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_MISSING = [t for t in ("bwa", "samtools") if shutil.which(t) is None]
if _MISSING:
    pytest.skip(f"needs {', '.join(_MISSING)} on PATH", allow_module_level=True)

from bridge.tests import e2e_synthetic as syn  # noqa: E402
from geper.pipeline.fastq.pipeline import FastqPipelineError  # noqa: E402
from pipeline.alignment import coverage_breadth as cb  # noqa: E402
from pipeline.alignment.stage import AlignmentStage  # noqa: E402

_COMP = str.maketrans("ACGT", "TGCA")
RL = 100


def _pairs_fastq(d: Path, ref_seq: str, specs, qual="I"):
    """specs: [(fragment_start, insert_size)] 0-based; read1 = fragment start forward, read2 = fragment end reverse."""
    r1, r2 = d / "r1.fq", d / "r2.fq"
    with open(r1, "w") as f1, open(r2, "w") as f2:
        for i, (start, insert) in enumerate(specs):
            fwd = ref_seq[start : start + RL]
            rev = ref_seq[start + insert - RL : start + insert].translate(_COMP)[::-1]
            f1.write(f"@p{i}/1\n{fwd}\n+\n{qual * RL}\n")
            f2.write(f"@p{i}/2\n{rev}\n+\n{qual * RL}\n")
    return str(r1), str(r2)


def _align(d: Path, ref: str, r1: str, r2: str):
    return AlignmentStage({"alignment": {"aligner": "bwa", "threads": 2}}).run(
        r1, ref, str(d / "aln"), fastq_r2=r2, sample_id="COV"
    )


def _expected_pct(ref_len, specs, min_depth=20, region=None, n_mask=()):
    depth = [0] * ref_len
    for start, insert in specs:
        for p in range(start, start + RL):
            depth[p] += 1
        for p in range(start + insert - RL, start + insert):
            depth[p] += 1
    positions = [p for p in range(ref_len) if (region is None or region[0] <= p < region[1]) and p not in n_mask]
    at = sum(1 for p in positions if depth[p] >= min_depth)
    return math.floor(100.0 * at / len(positions) * 1e4) / 1e4, at, len(positions)


@pytest.fixture
def world(tmp_path):
    ref = syn.write_reference(tmp_path)
    return tmp_path, ref, syn.reference_sequence()


def test_value_equals_an_independent_computation_from_the_read_layout(world):
    d, ref, seq = world
    # the standard synthetic layout: 400 distinct fragments of 200 bp -> ~40x in the middle, less at the ends
    specs = [((i * 37) % (syn.REF_LEN - 2 * RL), 2 * RL) for i in range(400)]
    r1, r2 = _pairs_fastq(d, seq, specs)
    res = _align(d, ref, r1, r2)
    out = cb.compute_bases_at_depth(res.sorted_bam_path, ref)
    pct, at, n = _expected_pct(syn.REF_LEN, specs)
    assert (out.positions_at_depth, out.target_bases, out.value_pct) == (at, n, pct)
    assert 0 < out.value_pct < 100  # ends of the contig are under-covered: a real, non-trivial number
    assert out.min_depth == 20 and out.target == "non-N bases of all reference contigs"
    # the alignment stage recorded the same measurement, status found
    rec = res.metrics.coverage_breadth
    assert rec["status"] == "found" and rec["value"] == pct and rec["min_depth"] == 20


def test_overlapping_mates_are_counted_once(world):
    d, ref, seq = world
    # 15 fragments of 100 bp: read2 lies exactly over read1. Counting both mates would give depth 30 (>=20); counted once it is 15.
    specs = [(500, RL)] * 15
    # identical fragments are duplicates and would be excluded -> shift starts by one base so none are duplicates
    specs = [(500 + i, RL) for i in range(15)]
    r1, r2 = _pairs_fastq(d, seq, specs)
    res = _align(d, ref, r1, r2)
    out = cb.compute_bases_at_depth(res.sorted_bam_path, ref)
    assert out.positions_at_depth == 0  # max depth is 15 < 20 when each pair's overlap counts once
    assert _expected_pct(syn.REF_LEN, [(500 + i, RL) for i in range(15)], 15)[1] > 0  # but at a 15x floor positions exist


def test_duplicates_do_not_inflate_coverage(world):
    d, ref, seq = world
    specs = [(800, 2 * RL)] * 40  # 40 identical fragments = 1 molecule + 39 duplicates
    r1, r2 = _pairs_fastq(d, seq, specs)
    res = _align(d, ref, r1, r2)
    out = cb.compute_bases_at_depth(res.sorted_bam_path, ref)
    assert out.positions_at_depth == 0 and out.value_pct == 0.0


def test_low_base_quality_bases_are_excluded(world):
    d, ref, seq = world
    specs = [((i * 37) % (syn.REF_LEN - 2 * RL), 2 * RL) for i in range(400)]
    r1, r2 = _pairs_fastq(d, seq, specs, qual="+")  # Q10 < the 20 floor: no base is countable
    res = _align(d, ref, r1, r2)
    assert cb.compute_bases_at_depth(res.sorted_bam_path, ref).value_pct == 0.0
    assert cb.compute_bases_at_depth(res.sorted_bam_path, ref, min_baseq=5).value_pct > 0.0  # the floor is configuration


def test_target_bed_restricts_numerator_and_denominator_and_merges_overlaps(world, tmp_path):
    d, ref, seq = world
    specs = [((i * 37) % (syn.REF_LEN - 2 * RL), 2 * RL) for i in range(400)]
    r1, r2 = _pairs_fastq(d, seq, specs)
    res = _align(d, ref, r1, r2)
    bed = tmp_path / "t.bed"
    bed.write_text(f"{syn.CONTIG}\t500\t1000\n{syn.CONTIG}\t900\t1200\n")  # overlap 900-1000 must count once -> 500..1200
    out = cb.compute_bases_at_depth(res.sorted_bam_path, ref, target_bed=str(bed))
    pct, at, n = _expected_pct(syn.REF_LEN, specs, region=(500, 1200))
    assert (out.target_bases, out.positions_at_depth, out.value_pct) == (700, at, pct)
    assert out.target == "BED:t.bed"


@pytest.mark.parametrize(
    "bed_text,why",
    [
        ("", "no intervals"),
        (f"{syn.CONTIG}\tabc\t10\n", "malformed"),
        (f"{syn.CONTIG}\t10\n", "malformed"),
        ("chrZ\t1\t10\n", "not in the reference"),
        (f"{syn.CONTIG}\t100\t50\n", "invalid"),
        (f"{syn.CONTIG}\t0\t99999\n", "invalid"),
    ],
)
def test_bad_target_bed_raises(world, tmp_path, bed_text, why):
    d, ref, seq = world
    r1, r2 = _pairs_fastq(d, seq, [(100, 2 * RL)] * 2)
    res = _align(d, ref, r1, r2)
    bed = tmp_path / "bad.bed"
    bed.write_text(bed_text)
    with pytest.raises(FastqPipelineError, match=why):
        cb.compute_bases_at_depth(res.sorted_bam_path, ref, target_bed=str(bed))


def test_n_bases_are_excluded_from_the_denominator(tmp_path):
    seq = list(syn.reference_sequence())
    for p in range(1000, 1200):  # a 200-base N gap
        seq[p] = "N"
    ref = tmp_path / "n.fa"
    ref.write_text(f">{syn.CONTIG}\n" + "".join(seq) + "\n")
    iv = cb.non_n_intervals(str(ref))
    assert iv == [(syn.CONTIG, 0, 1000), (syn.CONTIG, 1200, syn.REF_LEN)]


def test_reference_mismatch_refuses_to_compute(world, tmp_path):
    d, ref, seq = world
    r1, r2 = _pairs_fastq(d, seq, [(100, 2 * RL)] * 2)
    res = _align(d, ref, r1, r2)
    other = tmp_path / "other.fa"
    other.write_text(">chrOTHER\n" + seq + "\n")
    with pytest.raises(FastqPipelineError, match="differ from the reference"):
        cb.compute_bases_at_depth(res.sorted_bam_path, str(other))


def test_missing_and_corrupt_inputs_raise_and_never_return_a_number(world, tmp_path):
    d, ref, seq = world
    with pytest.raises(FastqPipelineError, match="BAM not found"):
        cb.compute_bases_at_depth(str(tmp_path / "nope.bam"), ref)
    bad = tmp_path / "bad.bam"
    bad.write_bytes(b"not a bam")
    with pytest.raises(FastqPipelineError):
        cb.compute_bases_at_depth(str(bad), ref)
    with pytest.raises(FastqPipelineError, match="reference FASTA not found"):
        cb.compute_bases_at_depth(str(bad), str(tmp_path / "nope.fa"))
    with pytest.raises(FastqPipelineError):
        cb.compute_bases_at_depth(str(bad), ref, min_depth=0)


def test_stage_records_a_failed_measurement_as_error_not_a_value(world, monkeypatch):
    d, ref, seq = world
    r1, r2 = _pairs_fastq(d, seq, [(100, 2 * RL)] * 3)

    def boom(*a, **k):
        raise FastqPipelineError("samtools depth failed (exit 1): simulated", stage="alignment.coverage_breadth")

    monkeypatch.setattr(cb, "compute_bases_at_depth", boom)
    res = _align(d, ref, r1, r2)
    rec = res.metrics.coverage_breadth
    assert rec["status"] == "error" and rec["value"] is None and "simulated" in rec["reason"]
    assert res.metrics.mean_depth is not None  # the alignment itself is unaffected
