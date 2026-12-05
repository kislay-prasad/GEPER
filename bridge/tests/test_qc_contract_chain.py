"""WS6: the QC contract verified end to end across the real producer and the real consumers.

Chain under test (no mocks of any link):
  kim checkpoint dict -> bridge.qc_metrics_from_kim_checkpoint (producer) -> sidecar JSON
  -> GEPER report.summary._parse_qc_metrics (CLI consumer)
  -> GEPER api.submission_worker._qc_metrics_validated (clinical-API consumer)
  -> report.negative_result.evaluate_qc (threshold judgement)

Synthetic checkpoints only. This proves the contract is consistent in code; it is not hospital validation.
"""

import json
import sys
from pathlib import Path

import pytest

_root = Path(__file__).resolve().parent.parent.parent
for p in (_root, _root / "geper"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from api.submission_worker import _qc_metrics_validated  # noqa: E402
from bridge.combined_pipeline import qc_metrics_from_kim_checkpoint, write_qc_metrics_sidecar  # noqa: E402
from report import negative_result as nr  # noqa: E402
from report.summary import _parse_qc_metrics  # noqa: E402


# TEST-ONLY explicit QC thresholds (NOT approved clinical values). QC is judged only against EXPLICITLY configured thresholds
# (GEPER_QC_*_PASS_MIN); without them every metric is unresolved. See docs/NEGATIVE_RESULT_REPORTS.md.
@pytest.fixture(autouse=True)
def _explicit_qc_thresholds(monkeypatch):
    monkeypatch.setenv("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "30")
    monkeypatch.setenv("GEPER_QC_BASES_AT_20X_PASS_MIN", "90")
    monkeypatch.setenv("GEPER_QC_Q30_SCORE_PASS_MIN", "85")


def checkpoint(depth=42.5, q30_fraction=0.91, stages=("alignment", "qc")):
    return {
        "completed_stages": list(stages),
        "alignment": {"metrics": {"mean_depth": depth}},
        "qc_r1": {"q30_fraction": q30_fraction},
    }


def chain(cp, tmp_path):
    produced = qc_metrics_from_kim_checkpoint(cp)
    sidecar = write_qc_metrics_sidecar(cp, str(tmp_path / "qc_metrics.json"))
    return produced, _parse_qc_metrics(sidecar), _qc_metrics_validated(produced)


def test_rich_payload_is_identical_through_every_consumer(tmp_path):
    produced, cli, api = chain(checkpoint(), tmp_path)
    assert api == produced  # the API accepts the producer's exact output unchanged
    for key in ("mean_coverage_depth", "q30_score"):
        assert produced[key]["status"] == "found"
        assert cli[key]["status"] == "found" and cli[key]["value"] == produced[key]["value"]
    assert produced["q30_score"]["value"] == pytest.approx(91.0)  # fraction -> percent
    assert produced["bases_at_20x"]["status"] == "not_run" and produced["bases_at_20x"]["value"] is None
    assert cli["bases_at_20x"]["status"] == "not_run"


def test_kim_runs_can_never_be_a_clean_negative_while_bases_at_20x_is_not_computed(tmp_path):
    """Documented consequence: with the stand-in alignment (no measurement record) bases_at_20x is not_run, so the QC judgement is 'not_assessed', never 'pass'."""
    produced, _, _ = chain(checkpoint(), tmp_path)
    qc = nr.evaluate_qc(produced)
    assert qc["overall"] == "not_assessed" and qc["not_assessed"] == ["bases_at_20x"]


def test_complete_qc_passes_and_boundaries_are_inclusive(tmp_path):
    qc = {k: {"status": "found", "value": nr._threshold(k), "reason": None} for k in nr.QC_METRICS}
    assert nr.evaluate_qc(_qc_metrics_validated(qc))["overall"] == "pass"
    qc["q30_score"]["value"] = nr._threshold("q30_score") - 0.001
    assert nr.evaluate_qc(_qc_metrics_validated(qc))["failed"] == ["q30_score"]


@pytest.mark.parametrize(
    "cp,failed_metric",
    [
        (checkpoint(depth=29.99), "mean_coverage_depth"),
        (checkpoint(q30_fraction=0.8499), "q30_score"),
    ],
)
def test_below_threshold_from_producer_is_judged_fail(cp, failed_metric, tmp_path):
    produced, _, _ = chain(cp, tmp_path)
    produced["bases_at_20x"] = {"status": "found", "value": 99.0, "reason": None}  # isolate the metric under test
    qc = nr.evaluate_qc(_qc_metrics_validated(produced))
    assert qc["overall"] == "fail" and qc["failed"] == [failed_metric]


@pytest.mark.parametrize(
    "stages,metric",
    [(("qc",), "mean_coverage_depth"), (("alignment",), "q30_score"), ((), "mean_coverage_depth")],
)
def test_stage_not_completed_is_error_with_reason_and_no_value(stages, metric, tmp_path):
    produced, cli, api = chain(checkpoint(stages=stages), tmp_path)
    assert produced[metric]["status"] == "error" and produced[metric]["value"] is None and produced[metric]["reason"]
    assert api[metric] == produced[metric]
    assert cli[metric]["status"] == "error" and cli[metric]["value"] is None
    assert nr.evaluate_qc(api)["metrics"][metric]["verdict"] == "not_assessed"


def test_nonnumeric_checkpoint_values_are_error_not_found(tmp_path):
    for bad in (None, "42", True, [1]):
        produced, _, _ = chain(checkpoint(depth=bad, q30_fraction=bad), tmp_path)
        assert produced["mean_coverage_depth"]["status"] == "error"
        assert produced["q30_score"]["status"] == "error"


def test_legacy_flat_numbers_are_accepted_as_found():
    api = _qc_metrics_validated({"mean_coverage_depth": 40, "q30_score": 90.5, "bases_at_20x": 95})
    assert all(v["status"] == "found" for v in api.values())
    assert nr.evaluate_qc(api)["overall"] == "pass"


@pytest.mark.parametrize(
    "bad",
    [
        {"depth": 40},  # unrecognised name: never aliased
        {"q30_score": {"status": "error", "value": 12.0, "reason": "x"}},  # non-found with a value
        {"q30_score": {"status": "found", "value": None, "reason": None}},
        {"q30_score": {"status": "found", "value": float("nan")}},
        {"q30_score": {"status": "weird", "value": None}},
        {"q30_score": {"status": "found", "value": 1, "extra": 1}},
        {"q30_score": True},
        [],
        "x",
    ],
)
def test_malformed_payloads_fail_closed(bad):
    with pytest.raises(ValueError):
        _qc_metrics_validated(bad)


def test_sidecar_is_valid_json_with_exactly_three_metrics(tmp_path):
    path = write_qc_metrics_sidecar(checkpoint(), str(tmp_path / "sub" / "qc.json"))
    assert set(json.loads(Path(path).read_text())) == set(nr.QC_METRICS)


def test_without_explicit_thresholds_even_a_perfect_complete_sidecar_is_unresolved(tmp_path, monkeypatch):
    for name in ("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "GEPER_QC_BASES_AT_20X_PASS_MIN", "GEPER_QC_Q30_SCORE_PASS_MIN"):
        monkeypatch.delenv(name, raising=False)
    produced = qc_metrics_from_kim_checkpoint(checkpoint())
    produced["bases_at_20x"] = {"status": "found", "value": 99.0, "reason": None}
    qc = nr.evaluate_qc(produced)
    assert qc["overall"] == "not_assessed" and qc["failed"] == []
    assert nr.qc_gate(produced)["state"] == "unresolved"


def test_kims_completion_attestation_is_derived_only_from_a_validated_manifest(tmp_path):
    """The old boolean ("the stage name is in the checkpoint") is gone. The bridge derives an attestation only from a manifest that
    validates against the real files and Kim's own run; every other state returns no manifest and a reason."""
    import json

    from bridge.combined_pipeline import caller_manifest_for_geper
    from shared import caller_manifest as cm

    sample, run_id = "S1", "run-aaaa"
    out = tmp_path / "kim"
    vc = out / sample / "variant_calling"
    vc.mkdir(parents=True)
    ref = tmp_path / "ref.fa"
    ref.write_text(">chr1\nACGT\n")
    (tmp_path / "ref.fa.fai").write_text("chr1\t4\t6\t4\t5\n")
    bam = tmp_path / "in.bam"
    bam.write_bytes(b"BAM")
    vcf = vc / "filtered_variants.vcf"
    vcf.write_text("##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n")
    manifest = cm.build_manifest(
        run_id=run_id, sample_id=sample, caller_name="freebayes", caller_version="v1.3.10", caller_binary_path=None,
        reference_fasta=str(ref), alignment_path=str(bam), alignment_header_sha256="0" * 64, command=["freebayes"],
        started_at="2026-01-01T00:00:00Z", finished_at="2026-01-01T00:00:05Z", exit_code=0, vcf_path=str(vcf),
    )
    mpath = cm.write_manifest(manifest, str(vc / cm.MANIFEST_FILENAME))
    ckpt = out / sample / "checkpoint.json"

    def write_ckpt(**over):
        doc = {"run_id": run_id, "completed_stages": ["fastq_validation", "qc", "alignment", "variant_calling"],
               "variant_calling": {"filtered_vcf_path": str(vcf), "caller_manifest_path": mpath}}
        doc.update(over)
        ckpt.write_text(json.dumps(doc))

    asm = str(vc / "filtered_variants.assembly.vcf")
    Path(asm).write_text(vcf.read_text())

    def derive(sample_id=sample):
        return caller_manifest_for_geper(str(out), sample_id, str(ref), str(vcf), asm, "GRCh38")

    write_ckpt()
    path, reasons = derive()
    assert path is not None and reasons == []
    write_ckpt(completed_stages=["qc", "alignment"])
    assert derive()[0] is None  # stage not completed
    write_ckpt(run_id="run-bbbb")
    assert derive()[0] is None  # manifest belongs to another run
    write_ckpt()
    assert derive("S2")[0] is None  # another sample
    Path(mpath).unlink()
    assert derive()[0] is None  # no manifest: a completed stage name alone is not proof
    cm.write_manifest(manifest, mpath)
    vcf.write_text(vcf.read_text() + "chr1\t1\t.\tA\tG\t50\tPASS\t.\tGT\t0/1\n")
    path, reasons = derive()
    assert path is None and "vcf_checksum_mismatch" in reasons  # tampered output
