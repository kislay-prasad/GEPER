"""Build a REAL caller manifest (shared/caller_manifest.py) for a VCF on disk, for tests that exercise the negative-result pathway.

The manifest is sealed and hashes the actual VCF bytes, so it validates against that file and fails against any other. Reference and
alignment inputs are small placeholder files in a scratch directory (the checks that need real BAMs/FASTAs are in
kim_pipeline/tests/test_freebayes_real.py and bridge/tests/test_e2e_real_components.py). Not a stand-in for the validation itself.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, Optional, Tuple
from unittest import mock

from shared import caller_manifest as cm


def vcf_sample(vcf_path: str) -> str:
    try:
        samples = cm.vcf_header_samples(vcf_path)
    except (OSError, EOFError, ValueError, UnicodeDecodeError):
        samples = []
    return samples[0] if samples else "S1"


def make_manifest(
    vcf_path: str,
    scratch_dir: str,
    *,
    sample: Optional[str] = None,
    run_id: str = "test-run-0001",
    assembly: Optional[str] = None,
) -> Dict[str, Any]:
    os.makedirs(scratch_dir, exist_ok=True)
    ref = os.path.join(scratch_dir, "manifest_ref.fa")
    bam = os.path.join(scratch_dir, "manifest_in.bam")
    with open(ref, "w") as fh:
        fh.write(">chr1\n" + "ACGT" * 50 + "\n")
    with open(ref + ".fai", "w") as fh:
        fh.write("chr1\t200\t6\t200\t201\n")
    with open(bam, "wb") as fh:
        fh.write(b"BAM\x01placeholder")
    kwargs = dict(
        run_id=run_id,
        sample_id=sample or vcf_sample(vcf_path),
        caller_name="freebayes",
        caller_version="v1.3.10",
        caller_binary_path=None,
        reference_fasta=ref,
        alignment_path=bam,
        alignment_header_sha256=hashlib.sha256(b"@HD").hexdigest(),
        command=["freebayes", "-f", ref],
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:00:05Z",
        exit_code=0,
        vcf_path=vcf_path,
        assembly=assembly,
    )
    try:
        return cm.build_manifest(**kwargs)
    except (OSError, EOFError, ValueError, UnicodeDecodeError):
        # a deliberately broken VCF (truncated gzip, garbage): the manifest still describes its bytes; the engine's own parser
        # is what refuses such a file, and that refusal is what the test is about
        with mock.patch.object(cm, "count_vcf_records", return_value=0):
            return cm.build_manifest(**kwargs)


def write_manifest_for(vcf_path: str, scratch_dir: str, **kw: Any) -> Tuple[str, Dict[str, Any]]:
    manifest = make_manifest(vcf_path, scratch_dir, **kw)
    path = os.path.join(scratch_dir, cm.MANIFEST_FILENAME)
    cm.write_manifest(manifest, path)
    return path, manifest
