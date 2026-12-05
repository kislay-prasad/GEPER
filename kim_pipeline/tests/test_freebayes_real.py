"""REAL FreeBayes variant calling on deterministic synthetic data (no stand-in caller).

Real here: Kim's AlignmentStage (bwa + samtools), Kim's VariantCallingStage (the real `freebayes` binary, bcftools norm/filter),
and the VCF validator. Simulated: only the READS - pseudo-random bases from a fixed seed with transitions substituted at known
positions, so the exact expected call set is known. Not real patient data; not a clinical validation of the caller.

Skipped (with the reason) only when `freebayes`, `bwa`, `samtools` or `bcftools` is not on PATH. Build the pinned, checksum-verified
FreeBayes with `scripts/build_freebayes.sh <prefix>` (docs/FREEBAYES_PIN.md).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_REQUIRED = ("freebayes", "bwa", "samtools", "bcftools")
_MISSING = [t for t in _REQUIRED if shutil.which(t) is None]
if _MISSING:
    pytest.skip(f"real-caller tests need {', '.join(_MISSING)} on PATH", allow_module_level=True)

from bridge.tests import e2e_synthetic as syn  # noqa: E402
from geper.pipeline.fastq.pipeline import FastqPipelineError  # noqa: E402
from pipeline.alignment.stage import AlignmentStage  # noqa: E402
from pipeline.variant_calling import freebayes_runner  # noqa: E402
from pipeline.variant_calling.stage import VariantCallingStage  # noqa: E402
from pipeline.variant_calling.vcf_validation import read_fai_lengths, validate_caller_vcf  # noqa: E402

SNVS = [300, 900, 1500]  # 1-based positions on syn.CONTIG; ALT = transition of the reference base
SAMPLE = "REAL-FB-01"


def _records(vcf: str):
    out = []
    for line in Path(vcf).read_text().splitlines():
        if line and not line.startswith("#"):
            f = line.split("\t")
            out.append((f[0], int(f[1]), f[3], f[4], f[9].split(":")[0]))
    return out


def _align(tmp: Path, snvs, sample=SAMPLE, tag="a", **indels):
    d = tmp / tag
    d.mkdir(parents=True)
    ref = syn.write_reference(d)
    r1, r2 = syn.write_paired_fastq(d, n_pairs=400, snv_positions=snvs, **indels)
    res = AlignmentStage({"alignment": {"aligner": "bwa", "threads": 2}}).run(
        r1, ref, str(d / "aln"), fastq_r2=r2, sample_id=sample
    )
    return ref, res.sorted_bam_path


def test_real_freebayes_recovers_exactly_the_injected_snvs(tmp_path):
    ref, bam = _align(tmp_path, SNVS)
    res = VariantCallingStage({"variant_calling": {"threads": 1}}).run(bam, ref, str(tmp_path / "vc"), sample_id=SAMPLE)
    seq = syn.reference_sequence()
    expected = [(syn.CONTIG, p, seq[p - 1], syn._TRANSITION[seq[p - 1]], "1/1") for p in SNVS]
    assert _records(res.filtered_vcf_path) == expected  # no missed call, no extra call, hom-alt genotype
    assert res.caller == "freebayes" and res.pass_variants == 3 and res.snvs_pass == 3 and res.indels_pass == 0
    text = Path(res.filtered_vcf_path).read_text()
    assert "##source=freeBayes" in text and "##samtoolsVersion=" in text and "##alignerVersion=" in text
    # sample identity: the VCF names the run's sample, taken by FreeBayes from the BAM read group
    assert f"\tFORMAT\t{SAMPLE}\n" in text


def test_real_freebayes_on_a_reference_identical_sample_is_a_valid_empty_result(tmp_path):
    ref, bam = _align(tmp_path, [])
    res = VariantCallingStage().run(bam, ref, str(tmp_path / "vc"), sample_id=SAMPLE)
    assert res.total_variants == 0 and res.pass_variants == 0
    assert _records(res.filtered_vcf_path) == []
    summary = validate_caller_vcf(res.filtered_vcf_path, SAMPLE, read_fai_lengths(ref))
    assert summary.records == 0 and summary.sample == SAMPLE  # empty is valid output, not a failure


def test_bam_of_another_sample_is_refused_not_reported_as_this_sample(tmp_path):
    ref, bam = _align(tmp_path, SNVS, sample="SOMEONE-ELSE")
    with pytest.raises(FastqPipelineError) as exc:
        VariantCallingStage().run(bam, ref, str(tmp_path / "vc"), sample_id=SAMPLE)
    assert "sample identity mismatch" in str(exc.value)


def test_corrupt_bam_fails_loudly_and_writes_no_completion(tmp_path):
    ref, bam = _align(tmp_path, SNVS)
    bad = tmp_path / "bad.bam"
    bad.write_bytes(b"not a bam")
    with pytest.raises(FastqPipelineError):
        VariantCallingStage().run(str(bad), ref, str(tmp_path / "vc"), sample_id=SAMPLE)
    assert not (tmp_path / "vc" / "filtered_variants.vcf").exists()


def test_missing_reference_and_missing_bam_fail_before_any_caller_runs(tmp_path):
    with pytest.raises(FastqPipelineError):
        freebayes_runner.run_freebayes(str(tmp_path / "no.bam"), str(tmp_path / "no.fa"), str(tmp_path / "o.vcf"))


def test_freebayes_nonzero_exit_is_an_error_never_an_empty_vcf(tmp_path, monkeypatch):
    ref, bam = _align(tmp_path, SNVS)
    real = shutil.which("freebayes")
    shim = tmp_path / "bin"
    shim.mkdir()
    (shim / "freebayes").write_text(f"#!/bin/sh\n{real} --no-such-flag \"$@\" >/dev/null 2>&1\nexit 3\n")
    (shim / "freebayes").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    with pytest.raises(FastqPipelineError):
        VariantCallingStage().run(bam, ref, str(tmp_path / "vc"), sample_id=SAMPLE)
    assert not (tmp_path / "vc" / "filtered_variants.vcf").exists()


# ── the validator on malformed output ─────────────────────────────────────────

_HDR = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"
_REC = "chr17\t100\t.\tA\tG\t50\tPASS\t.\tGT\t1/1\n"
_LEN = {"chr17": 2000}


@pytest.mark.parametrize(
    "content,why",
    [
        (b"", "empty"),
        (b"\x00\x01binary", "not UTF-8|does not end"),
        (_HDR.encode() + _REC.encode()[:-1], "does not end with a newline"),
        (b"chr17\t100\n", "fileformat"),
        (("##fileformat=VCFv4.2\n" + _REC).encode(), "#CHROM"),
        ((_HDR + _REC.replace("100", "ten")).encode(), "POS"),
        ((_HDR + _REC.replace("\tA\t", "\tXYZ\t")).encode(), "REF"),
        ((_HDR + "chr17\t100\t.\tA\n").encode(), "fields"),
        ((_HDR + _REC.replace("chr17", "chrZ")).encode(), "not in the reference"),
        ((_HDR + _REC.replace("100", "5000")).encode(), "past the contig end"),
        ((_HDR.replace("\tS1", "\tS1\tS2") + _REC).encode(), "exactly one sample"),
        ((_HDR.replace("S1", "OTHER") + _REC).encode(), "sample identity mismatch"),
    ],
)
def test_validator_rejects_malformed_output(tmp_path, content, why):
    p = tmp_path / "x.vcf"
    p.write_bytes(content)
    with pytest.raises(FastqPipelineError, match=why):
        validate_caller_vcf(str(p), "S1", _LEN)


def test_validator_accepts_header_only_and_well_formed_files(tmp_path):
    p = tmp_path / "x.vcf"
    p.write_text(_HDR)
    assert validate_caller_vcf(str(p), "S1", _LEN).records == 0
    p.write_text(_HDR + _REC)
    assert validate_caller_vcf(str(p), "S1", _LEN).records == 1
    with pytest.raises(FastqPipelineError, match="does not exist"):
        validate_caller_vcf(str(tmp_path / "missing.vcf"), "S1", _LEN)


# ─── the caller manifest (shared/caller_manifest.py, docs/CALLER_MANIFEST.md) written by the REAL stage ───

import json  # noqa: E402

from shared import caller_manifest as cm  # noqa: E402

RUN_ID = "run-real-0001"


def _call(tmp_path, snvs=SNVS, sample=SAMPLE, **indels):
    ref, bam = _align(tmp_path, snvs, sample=sample, **indels)
    res = VariantCallingStage({"variant_calling": {"threads": 1}}).run(
        bam, ref, str(tmp_path / "vc"), sample_id=sample, run_id=RUN_ID
    )
    return ref, bam, res


def test_the_real_stage_writes_a_manifest_that_validates_against_its_own_output(tmp_path):
    ref, bam, res = _call(tmp_path)
    assert res.run_id == RUN_ID and Path(res.caller_manifest_path).name == cm.MANIFEST_FILENAME
    manifest = cm.load_manifest(res.caller_manifest_path)
    verdict = cm.validate_manifest(
        manifest, vcf_path=res.filtered_vcf_path, expected_sample_id=SAMPLE, expected_run_id=RUN_ID, reference_fasta=ref
    )
    assert verdict.valid, verdict.reasons
    assert manifest["caller"]["name"] == "freebayes" and manifest["caller"]["version"] == freebayes_runner.installed_version()
    assert manifest["caller"]["binary_sha256"], "the binary that ran is identified by its checksum"
    assert manifest["completion"]["status"] == "completed" and manifest["execution"]["exit_code"] == 0
    assert manifest["output"]["record_count"] == 3
    assert manifest["output"]["vcf_sha256"] == cm.sha256_file(res.filtered_vcf_path)


def test_the_real_manifest_is_refused_for_another_run_sample_reference_or_an_edited_vcf(tmp_path):
    ref, bam, res = _call(tmp_path)
    manifest = cm.load_manifest(res.caller_manifest_path)
    vcf = res.filtered_vcf_path
    assert "run_mismatch" in cm.validate_manifest(manifest, vcf_path=vcf, expected_run_id="another-run").reasons
    assert "sample_mismatch" in cm.validate_manifest(manifest, vcf_path=vcf, expected_sample_id="SOMEONE-ELSE").reasons
    other_ref = tmp_path / "other.fa"
    other_ref.write_text(">chr17\nACGTACGT\n")
    (tmp_path / "other.fa.fai").write_text("chr17\t8\t7\t8\t9\n")
    assert not cm.validate_manifest(manifest, vcf_path=vcf, reference_fasta=str(other_ref)).valid
    Path(vcf).write_text(Path(vcf).read_text() + "chr17\t1\t.\tA\tG\t50\tPASS\t.\tGT\t1/1\n")  # edited after completion
    edited = cm.validate_manifest(manifest, vcf_path=vcf)
    assert not edited.valid and "vcf_checksum_mismatch" in edited.reasons
    # a self-edited manifest (claims a different run) breaks its own seal
    forged = json.loads(json.dumps(manifest))
    forged["run_id"] = "forged"
    assert "integrity_digest_mismatch" in cm.validate_manifest(forged, vcf_path=vcf).reasons


def test_real_freebayes_calls_a_deletion_and_an_insertion_as_indels(tmp_path):
    """Indels, not only SNVs: one base deleted at 600 and one inserted after 1200, homozygous in every read. The real caller
    must report each as an indel (left-aligned by bcftools norm, so the exact position may shift in repeats: the test pins the
    TYPE and COUNT, and that the VCF validates)."""
    ref, bam, res = _call(tmp_path, snvs=[], deletions=[600], insertions=[1200])
    recs = _records(res.filtered_vcf_path)
    assert res.indels_pass == 2 and res.snvs_pass == 0, recs
    lengths = sorted(len(a) - len(r) for _c, _p, r, a, _g in recs)
    assert lengths == [-1, 1], recs
    summary = validate_caller_vcf(res.filtered_vcf_path, SAMPLE, read_fai_lengths(ref))
    assert summary.records == 2


def test_real_freebayes_output_is_deterministic_for_identical_input(tmp_path):
    first = _call(tmp_path / "one")[2]
    second = _call(tmp_path / "two")[2]
    body = lambda p: [ln for ln in Path(p).read_text().splitlines() if not ln.startswith("##") or ln.startswith("##contig")]  # noqa: E731
    assert body(first.filtered_vcf_path) == body(second.filtered_vcf_path)  # records and header, excluding path/time stamped lines
