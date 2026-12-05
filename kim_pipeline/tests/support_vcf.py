"""Test doubles for tests that replace the caller / filter subprocesses to check *other* behaviour (command routing, argv).

The stage validates what the caller wrote (pipeline/variant_calling/vcf_validation.py), so a double that writes nothing is - correctly -
refused. These doubles write a minimal, VALID, zero-record single-sample VCF instead."""

from __future__ import annotations

from pathlib import Path


def valid_vcf_text(sample: str) -> str:
    return "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t" + sample + "\n"


def fake_run_freebayes(bam_path, reference_fasta, output_vcf_path, sample_id="SAMPLE", **_kw):
    Path(output_vcf_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_vcf_path).write_text(valid_vcf_text(sample_id))
    return output_vcf_path


def fake_apply_pass_filter_factory(summary, sample_id):
    def _fake(input_vcf, output_vcf, thresholds=None):
        Path(output_vcf).parent.mkdir(parents=True, exist_ok=True)
        Path(output_vcf).write_text(valid_vcf_text(sample_id))
        return summary

    return _fake
