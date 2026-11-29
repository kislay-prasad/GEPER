"""
JOB-01 / PIPE-10 (founder decision): bind Kim pipeline checkpoints to their FASTQ inputs.

A checkpoint was keyed by `sample_id` alone, so a rerun with `--resume` and DIFFERENT reads under the same sample id reused the
earlier alignment/calls and produced a report for one specimen from another's data. The checkpoint now records the SHA-256 of
R1 (and R2) and a resume with completed stages refuses unless the inputs are byte-identical.
"""

import ast
import inspect
import textwrap

import pytest

from pipeline.orchestration import runner as runner_module
from pipeline.orchestration.runner import (
    PipelineRunner,
    _hash_inputs,
    _load_checkpoint,
    _save_checkpoint,
    _sha256_of_file,
    _verify_input_binding,
)

DONE = {"fastq_validation", "alignment"}


def _fastq(path, seed):
    path.write_text(f"@r.{seed}\nACGTACGT{seed}\n+\nIIIIIIIII\n")
    return str(path)


def test_the_hash_is_of_the_bytes_and_stable(tmp_path):
    a = _fastq(tmp_path / "a.fastq", "A")
    assert _sha256_of_file(a) == _sha256_of_file(a)
    assert _sha256_of_file(a) != _sha256_of_file(_fastq(tmp_path / "b.fastq", "B"))
    assert _sha256_of_file(None) is None and _sha256_of_file(str(tmp_path / "missing")) is None


def test_a_resume_with_the_same_reads_is_accepted(tmp_path):
    r1, r2 = _fastq(tmp_path / "r1.fastq", "1"), _fastq(tmp_path / "r2.fastq", "2")
    current = _hash_inputs(r1, r2)
    _verify_input_binding(
        {"input_hashes": dict(current)}, current, DONE, True, "S01"
    )  # no exception


def test_different_reads_under_the_same_sample_id_are_refused_and_the_message_names_what_changed(
    tmp_path,
):
    r1, r2 = _fastq(tmp_path / "r1.fastq", "1"), _fastq(tmp_path / "r2.fastq", "2")
    saved = _hash_inputs(r1, r2)
    other_r1 = _fastq(tmp_path / "other_r1.fastq", "9")
    with pytest.raises(RuntimeError, match="fastq_r1_sha256"):
        _verify_input_binding(
            {"input_hashes": saved}, _hash_inputs(other_r1, r2), DONE, True, "S01"
        )
    other_r2 = _fastq(tmp_path / "other_r2.fastq", "8")
    with pytest.raises(RuntimeError, match="fastq_r2_sha256"):
        _verify_input_binding(
            {"input_hashes": saved}, _hash_inputs(r1, other_r2), DONE, True, "S01"
        )


def test_dropping_or_adding_the_second_read_file_is_a_different_input(tmp_path):
    r1, r2 = _fastq(tmp_path / "r1.fastq", "1"), _fastq(tmp_path / "r2.fastq", "2")
    with pytest.raises(RuntimeError):
        _verify_input_binding(
            {"input_hashes": _hash_inputs(r1, r2)}, _hash_inputs(r1, None), DONE, True, "S01"
        )
    with pytest.raises(RuntimeError):
        _verify_input_binding(
            {"input_hashes": _hash_inputs(r1, None)}, _hash_inputs(r1, r2), DONE, True, "S01"
        )


def test_a_legacy_checkpoint_with_completed_stages_and_no_recorded_inputs_is_refused(tmp_path):
    current = _hash_inputs(_fastq(tmp_path / "r1.fastq", "1"), None)
    with pytest.raises(RuntimeError, match="records no input identity"):
        _verify_input_binding({"completed_stages": sorted(DONE)}, current, DONE, True, "S01")


@pytest.mark.parametrize(
    "resume, completed",
    [(False, DONE), (True, set()), (False, set())],
    ids=["not-resuming", "nothing-completed", "fresh"],
)
def test_nothing_is_refused_when_no_completed_stage_is_being_reused(tmp_path, resume, completed):
    current = _hash_inputs(_fastq(tmp_path / "r1.fastq", "1"), None)
    _verify_input_binding(
        {"input_hashes": {"fastq_r1_sha256": "different"}}, current, completed, resume, "S01"
    )


def test_the_hashes_survive_the_checkpoint_round_trip(tmp_path):
    current = _hash_inputs(_fastq(tmp_path / "r1.fastq", "1"), None)
    _save_checkpoint(tmp_path, {"completed_stages": sorted(DONE), "input_hashes": current})
    loaded = _load_checkpoint(tmp_path)
    _verify_input_binding(loaded, current, set(loaded["completed_stages"]), True, "S01")


def test_the_run_binds_before_any_stage_executes():
    """Structural: the helper is not dead code. `run()` must call the binding check, and call it BEFORE the first stage."""
    source = textwrap.dedent(inspect.getsource(PipelineRunner.run))
    tree = ast.parse(source)
    verify_line = next(
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_verify_input_binding"
    )
    stage_line = next(
        i + 1 for i, line in enumerate(source.splitlines()) if "Stage 1/5: FASTQ validation" in line
    )
    assert verify_line < stage_line
    assert runner_module._verify_input_binding is _verify_input_binding
