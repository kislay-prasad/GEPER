"""
Checkpoint output binding (final gap audit).

Existing tests bind a resume to R1/R2/reference/config/pipeline version. A reused BAM or VCF was only checked for EXISTENCE, so a
truncated, replaced or hand-edited intermediate fed every later stage. The checkpoint now records path, size and SHA-256 of the
alignment BAM and the filtered VCF when their stages complete, and a resume refuses to reuse either if it changed or if no digest was
recorded (a checkpoint from before this binding). Tool versions (samtools, FreeBayes) are part of the compared manifest.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.fastq.errors import FastqPipelineError  # noqa: E402
from pipeline.orchestration import runner as runner_module  # noqa: E402
from pipeline.orchestration.runner import (  # noqa: E402
    NO_KILL_TRACKING,
    PipelineRunner,
    _build_input_manifest,
    _hash_inputs,
    _record_artifact_digest,
    _save_checkpoint,
    _verify_artifact_digest,
    _verify_input_manifest,
)

CFG = {"qc": {"min_depth": 30}}


def _artifact(tmp_path: Path, name="a.bam", payload=b"BAM\x01" + b"x" * 64) -> str:
    p = tmp_path / name
    p.write_bytes(payload)
    return str(p)


def _recorded(tmp_path, stage="alignment"):
    path = _artifact(tmp_path)
    cp: dict = {}
    _record_artifact_digest(cp, stage, path)
    return cp, path


def test_an_unchanged_artifact_is_accepted(tmp_path):
    cp, path = _recorded(tmp_path)
    assert len(cp["artifact_digests"]["alignment"]["sha256"]) == 64
    _verify_artifact_digest(cp, "alignment", path, "S01")


def test_a_replaced_artifact_of_identical_size_is_refused(tmp_path):
    cp, path = _recorded(tmp_path)
    Path(path).write_bytes(b"BAM\x01" + b"y" * 64)  # same size, different bytes
    with pytest.raises(FastqPipelineError, match="sha256"):
        _verify_artifact_digest(cp, "alignment", path, "S01")


def test_a_truncated_artifact_is_refused_and_names_size(tmp_path):
    cp, path = _recorded(tmp_path)
    Path(path).write_bytes(Path(path).read_bytes()[:10])
    with pytest.raises(FastqPipelineError, match="size"):
        _verify_artifact_digest(cp, "alignment", path, "S01")


def test_the_same_bytes_at_a_different_path_are_refused(tmp_path):
    cp, path = _recorded(tmp_path)
    other = _artifact(tmp_path, name="other.bam")
    with pytest.raises(FastqPipelineError, match="path"):
        _verify_artifact_digest(cp, "alignment", other, "S01")


def test_a_completed_stage_without_a_recorded_digest_is_refused(tmp_path):
    path = _artifact(tmp_path)
    with pytest.raises(FastqPipelineError, match="no digest"):
        _verify_artifact_digest({}, "alignment", path, "S01")
    with pytest.raises(FastqPipelineError, match="no digest"):
        _verify_artifact_digest({"artifact_digests": {"variant_calling": {}}}, "alignment", path, "S01")


def test_a_digest_is_per_stage(tmp_path):
    cp, path = _recorded(tmp_path, stage="alignment")
    with pytest.raises(FastqPipelineError, match="no digest"):
        _verify_artifact_digest(cp, "variant_calling", path, "S01")


def _pair(tmp_path):
    r1, r2 = tmp_path / "r1.fastq", tmp_path / "r2.fastq"
    r1.write_text("@p.0/1\nACGTACGTAC\n+\nIIIIIIIIII\n")
    r2.write_text("@p.0/2\nTTGCATTGCA\n+\nIIIIIIIIII\n")
    ref = tmp_path / "ref.fasta"
    ref.write_text(">chrT\nACGTACGTACGTACGT\n")
    return str(r1), str(r2), str(ref)


def test_the_manifest_records_tool_versions_and_a_changed_tool_blocks_a_resume(tmp_path, monkeypatch):
    r1, r2, ref = _pair(tmp_path)
    monkeypatch.setattr(runner_module, "_tool_versions", lambda: {"samtools": "1.16.1", "freebayes": "v1.3.10"})
    saved = _build_input_manifest(r1, r2, ref, CFG, "full", _hash_inputs(r1, r2))
    assert saved["tool_versions"] == {"samtools": "1.16.1", "freebayes": "v1.3.10"}
    _verify_input_manifest({"input_manifest": saved}, saved, {"alignment"}, True, "S01")  # unchanged: fine

    monkeypatch.setattr(runner_module, "_tool_versions", lambda: {"samtools": "1.16.1", "freebayes": "v1.3.11"})
    current = _build_input_manifest(r1, r2, ref, CFG, "full", _hash_inputs(r1, r2))
    with pytest.raises(RuntimeError, match="tool_versions"):
        _verify_input_manifest({"input_manifest": saved}, current, {"alignment"}, True, "S01")
    # nothing reused, nothing refused
    _verify_input_manifest({"input_manifest": saved}, current, set(), True, "S01")


def test_a_manifest_without_tool_versions_is_refused_on_resume(tmp_path, monkeypatch):
    r1, r2, ref = _pair(tmp_path)
    monkeypatch.setattr(runner_module, "_tool_versions", lambda: {"samtools": "1.16.1", "freebayes": "v1.3.10"})
    current = _build_input_manifest(r1, r2, ref, CFG, "full", _hash_inputs(r1, r2))
    older = {k: v for k, v in current.items() if k != "tool_versions"}
    with pytest.raises(RuntimeError, match="tool_versions"):
        _verify_input_manifest({"input_manifest": older}, current, {"alignment"}, True, "S01")


def test_the_real_tool_version_reader_never_raises_and_says_when_it_could_not_read():
    versions = runner_module._tool_versions()
    assert set(versions) == {"samtools", "freebayes"}
    assert all(isinstance(v, str) and v for v in versions.values())


def _resume_with(tmp_path, bam_bytes_after, record_digest):
    """A resume whose alignment stage is marked complete: the run must verify the BAM before it reuses it."""
    r1, r2, ref = _pair(tmp_path)
    bam = Path(_artifact(tmp_path, "sorted.bam"))
    work = tmp_path / "out" / "S01"
    work.mkdir(parents=True)
    manifest = _build_input_manifest(r1, r2, ref, CFG, "full", _hash_inputs(r1, r2))
    cp = {
        "completed_stages": ["fastq_validation", "qc", "alignment"],
        "qc": {},
        "alignment": {"sorted_bam_path": str(bam)},
        "input_hashes": _hash_inputs(r1, r2),
        "input_manifest": manifest,
        "run_id": "r" * 32,
    }
    if record_digest:
        _record_artifact_digest(cp, "alignment", str(bam))
    _save_checkpoint(work, cp)
    if bam_bytes_after is not None:
        bam.write_bytes(bam_bytes_after)
    runner = PipelineRunner(cfg=CFG, resume=True)
    runner.register_kill_callback(NO_KILL_TRACKING)
    return runner.run(fastq_r1=r1, fastq_r2=r2, reference_fasta=ref, output_dir=str(tmp_path / "out"), sample_id="S01")


def test_the_run_refuses_a_tampered_bam_before_variant_calling(tmp_path):
    with pytest.raises(FastqPipelineError, match="alignment.*changed|changed since it was checkpointed"):
        _resume_with(tmp_path, b"tampered", record_digest=True)


def test_the_run_refuses_a_checkpoint_with_a_complete_alignment_and_no_digest(tmp_path):
    with pytest.raises(FastqPipelineError, match="no digest"):
        _resume_with(tmp_path, None, record_digest=False)
