"""
WS6 -- automated FASTQ -> Kim -> QC -> VCF -> GEPER-engine-boundary integration tests (no database).

The chain is driven by the REAL `bridge.combined_pipeline.run_combined`, which launches real subprocesses.

REAL (production code, unmodified):
  * `bridge/combined_pipeline.py`: subprocess orchestration, checkpoint reading, QC sidecar translation
    (`qc_metrics_from_kim_checkpoint`), assembly identity resolution and `##assembly=` declaration, result paths;
  * `kim_pipeline/main.py analyze --mode vcf_only` and `PipelineRunner`: argument parsing, config loading, reference
    resolution, the REAL paired-FASTQ validator, the REAL pure-Python QCStage (Q30, mean quality, thresholds), checkpoint
    with input manifest, resume rejection, genome-build detection;
  * the GEPER VCF parser, `report.summary._parse_qc_metrics`, `report.json_builder.JSONResultBuilder` (inside the engine
    stand-in), `report/negative_result.py`.
SIMULATED (labelled, see bridge/tests/e2e_synthetic.py and geper/api/tests/e2e_engine.py):
  * the FASTQ and reference are synthetic; the aligner and the variant caller (bwa/freebayes: not installed) are
    `StandIn*Stage`s -- coverage is computed from the FASTQ, the VCF records are the ones the test asks for;
  * the GEPER engine (AI models, annotation, ACMG) is `e2e_engine.py`: real parser and writer, placeholder interpretation;
  * the full `GeperPipeline` cannot be imported here (no model stack), so the negative-result documents are built by calling
    `report.negative_result.build_negative_result_document` / `render_markdown` directly with what the real parser reports.
Nothing here validates alignment, variant calling, interpretation accuracy or any clinical threshold.
"""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

_root = Path(__file__).resolve().parent.parent.parent
for p in (_root, _root / "geper"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from bridge.combined_pipeline import BridgeError, run_combined  # noqa: E402
from bridge.tests import e2e_synthetic as syn  # noqa: E402
from pipeline.vcf_parser import VCFParser, VCFParsingError  # noqa: E402
from report import negative_result as nr  # noqa: E402

SAMPLE = "SIM-SAMPLE-01"


# TEST-ONLY explicit QC thresholds (NOT approved clinical values). QC is judged only against EXPLICITLY configured thresholds
# (GEPER_QC_*_PASS_MIN); without them every metric is unresolved. See docs/NEGATIVE_RESULT_REPORTS.md.
@pytest.fixture(autouse=True)
def _explicit_qc_thresholds(monkeypatch):
    monkeypatch.setenv("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "30")
    monkeypatch.setenv("GEPER_QC_BASES_AT_20X_PASS_MIN", "90")
    monkeypatch.setenv("GEPER_QC_Q30_SCORE_PASS_MIN", "85")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Synthetic inputs, the two shim roots and a `run(...)` helper around the real run_combined."""
    monkeypatch.setenv(syn.ENV_FLAVOUR, "normal")
    for k, v in syn.vcf_records_env([1000]).items():
        monkeypatch.setenv(k, v)

    class World:
        base = tmp_path
        ref = syn.write_reference(tmp_path)
        r1, r2 = syn.write_paired_fastq(tmp_path, n_pairs=400)
        kim_root = syn.write_kim_shim(tmp_path)
        geper_root = syn.write_engine_shim(tmp_path)
        kim_out = str(tmp_path / "kim")
        geper_out = str(tmp_path / "geper")

        @classmethod
        def run(cls, **over):
            args = dict(
                fastq_r1=cls.r1,
                fastq_r2=cls.r2,
                reference_fasta=cls.ref,
                kim_output_dir=cls.kim_out,
                geper_output_dir=cls.geper_out,
                sample_id=SAMPLE,
                kim_root=cls.kim_root,
                geper_root=cls.geper_root,
                assembly="GRCh38",
            )
            args.update(over)
            return run_combined(**args)

        @classmethod
        def sidecar(cls):
            return json.loads((Path(cls.kim_out) / SAMPLE / "qc_metrics.json").read_text())

        @classmethod
        def checkpoint(cls):
            return json.loads((Path(cls.kim_out) / SAMPLE / "checkpoint.json").read_text())

    return World


def _set_records(monkeypatch, positions=None, flavour="normal"):
    for k, v in syn.vcf_records_env(positions).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(syn.ENV_FLAVOUR, flavour)


def _no_geper_output(world):
    return not (Path(world.geper_out) / "geper_results.json").exists()


# ═══ (1) a valid sample with variants ═══


def test_valid_paired_fastq_flows_to_a_vcf_the_real_parser_reads_and_a_results_document(world):
    """REAL: validator, QCStage, checkpoint, QC translation, assembly declaration, VCF parser, JSON writer.
    SIMULATED: aligner/caller stages (coverage computed from the FASTQ), engine interpretation."""
    result = world.run()
    assert result.success and result.assembly == "GRCh38"

    cp = world.checkpoint()
    assert cp["completed_stages"] and {"fastq_validation", "qc", "alignment", "variant_calling"} <= set(cp["completed_stages"])
    assert cp["qc_r1"]["q30_fraction"] == 1.0  # the REAL QCStage measured the synthetic Q40 bases
    assert "input_manifest" in cp and len(cp["input_manifest"]["fastq_r1_sha256"]) == 64

    qc = world.sidecar()
    assert qc["mean_coverage_depth"] == {"status": "found", "value": 40.0, "reason": None}  # 400 x 2 x 100 bp / 2000 bp
    assert qc["q30_score"]["status"] == "found" and qc["q30_score"]["value"] == pytest.approx(100.0)
    assert qc["bases_at_20x"]["status"] == "not_run" and qc["bases_at_20x"]["value"] is None

    # Kim's own VCF is untouched; the copy GEPER consumes declares the build
    assert "##assembly" not in Path(result.filtered_vcf_path).read_text()
    assert "##assembly=GRCh38" in Path(result.geper_input_vcf).read_text()
    identity = json.loads((Path(result.kim_work_dir) / "assembly_identity.json").read_text())
    assert identity["build"] == "GRCh38" and "operator_declared" in identity["evidence"]

    parser = VCFParser(result.geper_input_vcf)
    variants = parser.parse()
    assert [(v.chrom, v.pos) for v in variants] == [("chr17", 1000)] and parser.samples == [SAMPLE]
    assert variants[0].ref != variants[0].alt

    doc = json.loads(Path(result.geper_results_json).read_text())
    assert doc["run_complete"] is True and doc["variant_count"] == 1 == len(doc["variants"])
    assert doc["assembly"] == "GRCh38" and doc["code_version"] == "e2e-simulated-engine"
    assert doc["qc_metrics"]["mean_coverage_depth"]["status"] == "found"  # the CLI consumer read the same sidecar
    assert doc["qc_metrics"]["bases_at_20x"]["status"] == "not_run"


# ═══ (2) negative sample ═══


def _negative_inputs(world, monkeypatch):
    """A run whose caller reported no variant records; returns the VCF the engine would read."""
    _set_records(monkeypatch, [])
    # The default engine behaviour for a zero-record VCF is to abort (docs/NEGATIVE_RESULT_REPORTS.md): the bridge says so.
    with pytest.raises(BridgeError) as exc:
        world.run()
    assert exc.value.stage == "geper"
    assert _no_geper_output(world)
    return str(Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.assembly.vcf")


def test_zero_record_vcf_aborts_in_default_mode_and_the_negative_pathway_is_opt_in(world, monkeypatch, capfd):
    vcf = _negative_inputs(world, monkeypatch)
    assert "contained no usable variant records" in capfd.readouterr().err
    parser = VCFParser(vcf)
    assert parser.parse() == [] and parser.samples == [SAMPLE]  # a well-formed VCF with zero records, read by the real parser


def _doc(world, vcf, qc, attested=True):
    parser = VCFParser(vcf)
    assert parser.parse() == []
    return nr.build_negative_result_document(
        input_vcf=vcf,
        assembly="GRCh38",
        assembly_note=None,
        vcf_samples=parser.samples,
        vcf_record_count=0,
        qc_metrics=qc,
        variant_caller_completed=attested,
        pipeline_version="e2e-simulated",
        records_not_analysed=parser.unanalysed_summary(),
    )


def test_opt_in_run_combined_derives_the_attestation_from_kims_checkpoint_and_stops_at_the_engines_exit_4(world, monkeypatch):
    """`run_combined(negative_result_report=True)` passes `--negative-result-report` and, because Kim's variant-calling stage wrote a
    validated caller manifest, `--caller-manifest`. This module uses the stand-in alignment, which measures nothing, so Kim's checkpoint has no bases_at_20x measurement record and the
    engine (stand-in shell around the REAL negative-result builder) writes an audit document and exits 4: the bridge fails
    closed at stage `geper`, and the audit document says exactly why (QC, not attestation)."""
    from bridge.combined_pipeline import caller_manifest_for_geper

    _set_records(monkeypatch, [])
    with pytest.raises(BridgeError) as exc:
        world.run(negative_result_report=True)
    assert exc.value.stage == "geper" and "exited with code 4" in str(exc.value)
    kim_vcf = Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.vcf"
    derived, reasons = caller_manifest_for_geper(
        world.kim_out, SAMPLE, world.ref, str(kim_vcf), str(kim_vcf.with_name("filtered_variants.assembly.vcf")), "GRCh38"
    )
    assert derived is not None and reasons == []  # the manifest the stand-in caller wrote validates against its real files
    assert world.checkpoint()["run_id"]  # Kim persisted the run id the manifest is bound to
    audit = json.loads((Path(world.geper_out) / "geper_results.json").read_text())
    neg = audit["negative_result"]
    assert neg["outcome"] == nr.ANALYSIS_INCOMPLETE and audit["run_complete"] is False
    assert neg["analysis"]["variant_caller_completion_attested"] is True  # derived from the validated manifest
    assert neg["reasons"] == ["qc_not_assessed:bases_at_20x"]  # the ONLY blocker is the metric the stand-in alignment never measured


def test_without_explicit_thresholds_no_negative_is_possible_even_with_all_three_metrics(world, monkeypatch):
    for name in ("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "GEPER_QC_BASES_AT_20X_PASS_MIN", "GEPER_QC_Q30_SCORE_PASS_MIN"):
        monkeypatch.delenv(name, raising=False)
    vcf = _negative_inputs(world, monkeypatch)
    qc = world.sidecar()
    qc["bases_at_20x"] = {"status": "found", "value": 99.0, "reason": None}
    neg = _doc(world, vcf, qc)["negative_result"]
    assert neg["outcome"] == nr.ANALYSIS_INCOMPLETE
    assert sorted(neg["reasons"]) == sorted(f"qc_not_assessed:{m}" for m in nr.QC_METRICS)


def test_kim_produced_qc_can_never_give_a_clean_negative_while_bases_at_20x_is_not_computed(world, monkeypatch):
    """Documented consequence (docs/NEGATIVE_RESULT_REPORTS.md, docs/QC_BRIDGE_CONTRACT.md): With the stand-in alignment there is no bases_at_20x
    computation, so even with coverage and Q30 measured and passing and the caller attested, the outcome is analysis_incomplete."""
    vcf = _negative_inputs(world, monkeypatch)
    qc = world.sidecar()
    assert qc["mean_coverage_depth"]["value"] >= nr._threshold("mean_coverage_depth")
    assert qc["q30_score"]["value"] >= nr._threshold("q30_score")
    doc = _doc(world, vcf, qc)
    neg = doc["negative_result"]
    assert neg["outcome"] == nr.ANALYSIS_INCOMPLETE and neg["reasons"] == ["qc_not_assessed:bases_at_20x"]
    text = nr.render_markdown(doc)
    assert nr.NOT_A_CLEARANCE in text and "No variants were detected" not in text


def test_a_clean_negative_needs_all_three_metrics_measured_and_the_caller_attested(world, monkeypatch):
    """The ONLY way to reach no_variants_in_validated_scope: the test supplies bases_at_20x as `found`, standing in for a
    producer that does not exist yet (SIMULATED), and attests caller completion (the stand-in caller 'finished')."""
    vcf = _negative_inputs(world, monkeypatch)
    qc = world.sidecar()
    qc["bases_at_20x"] = {"status": "found", "value": 95.0, "reason": None}
    neg = _doc(world, vcf, qc)["negative_result"]
    assert neg["outcome"] == nr.NO_VARIANTS_IN_VALIDATED_SCOPE and neg["reasons"] == []
    assert "no genetic condition" in neg["clearance_statement"]  # said as a limit, never as a finding
    # a missing fact never yields a clean negative
    assert _doc(world, vcf, qc, attested=False)["negative_result"]["outcome"] == nr.ANALYSIS_INCOMPLETE
    assert _doc(world, vcf, qc, attested=None)["negative_result"]["outcome"] == nr.ANALYSIS_INCOMPLETE


# ═══ (3) QC failure ═══


def test_low_coverage_gives_qc_failed_and_nothing_positive(world, monkeypatch):
    """200 pairs -> computed mean depth 20x < 30x. Kim's own FASTQ QC passes (its checks are about reads, not depth), so the
    failure is found by the GEPER-side judgement of the translated sidecar."""
    _set_records(monkeypatch, [])
    world.r1, world.r2 = syn.write_paired_fastq(world.base, n_pairs=200)
    with pytest.raises(BridgeError):
        world.run()  # zero-record VCF aborts the engine; the Kim stage and sidecar are complete
    qc = world.sidecar()
    assert qc["mean_coverage_depth"]["value"] == 20.0
    vcf = str(Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.assembly.vcf")
    doc = _doc(world, vcf, qc)
    neg = doc["negative_result"]
    assert neg["outcome"] == nr.QC_FAILED and "qc_metric_below_threshold:mean_coverage_depth" in neg["reasons"]
    assert neg["qc"]["metrics"]["mean_coverage_depth"]["verdict"] == "fail"
    assert "No variants were detected" not in nr.render_markdown(doc)
    assert doc["variant_count"] == 0 and neg["headline"] == nr.HEADLINES[nr.QC_FAILED]


def test_low_q30_passes_kims_fastq_qc_but_fails_the_geper_judgement(world, monkeypatch):
    """Phred 25 everywhere: mean quality 25 >= Kim's 20 so Kim proceeds, but Q30 = 0% < 85%."""
    _set_records(monkeypatch, [])
    world.r1, world.r2 = syn.write_paired_fastq(world.base, n_pairs=400, quality_char=":")
    with pytest.raises(BridgeError):
        world.run()
    qc = world.sidecar()
    assert qc["q30_score"] == {"status": "found", "value": 0.0, "reason": None}
    vcf = str(Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.assembly.vcf")
    assert _doc(world, vcf, qc)["negative_result"]["outcome"] == nr.QC_FAILED


def test_failed_qc_outranks_a_missing_metric_and_a_missing_attestation(world, monkeypatch):
    _set_records(monkeypatch, [])
    world.r1, world.r2 = syn.write_paired_fastq(world.base, n_pairs=200)
    with pytest.raises(BridgeError):
        world.run()
    vcf = str(Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.assembly.vcf")
    neg = _doc(world, vcf, world.sidecar(), attested=False)["negative_result"]
    assert neg["outcome"] == nr.QC_FAILED
    assert {"qc_metric_below_threshold:mean_coverage_depth", "variant_caller_completion_not_attested"} <= set(neg["reasons"])


def test_kims_own_qc_threshold_stops_the_run_before_any_vcf_exists(world, capfd):
    """Phred 10 everywhere: the REAL QCStage (stop_on_failure) raises; no VCF, no sidecar, the engine never starts."""
    world.r1, world.r2 = syn.write_paired_fastq(world.base, n_pairs=400, quality_char="+")
    with pytest.raises(BridgeError) as exc:
        world.run()
    assert exc.value.stage == "kim"
    assert "QC threshold violations" in capfd.readouterr().err
    assert not (Path(world.kim_out) / SAMPLE / "variant_calling").exists()
    assert not (Path(world.kim_out) / SAMPLE / "qc_metrics.json").exists()
    assert _no_geper_output(world)


# ═══ (4) malformed inputs fail closed ═══


def _assert_stopped_at(world, stage, **run_over):
    with pytest.raises(BridgeError) as exc:
        world.run(**run_over)
    assert exc.value.stage == stage
    assert _no_geper_output(world)
    return exc.value


def test_truncated_r2_is_refused_by_the_real_validator_and_nothing_downstream_runs(world, capfd):
    lines = Path(world.r2).read_text().splitlines(keepends=True)
    Path(world.r2).write_text("".join(lines[: 4 * 399]))  # one read pair short
    _assert_stopped_at(world, "kim")
    assert "Paired-end record count mismatch" in capfd.readouterr().err
    assert not (Path(world.kim_out) / SAMPLE / "variant_calling").exists()


def test_a_record_cut_mid_way_is_refused(world, capfd):
    text = Path(world.r1).read_text()
    Path(world.r1).write_text(text[: len(text) - 60])  # last record loses its tail
    _assert_stopped_at(world, "kim")
    assert not (Path(world.kim_out) / SAMPLE / "variant_calling").exists()


def test_mispaired_read_names_are_refused(world, capfd):
    lines = Path(world.r2).read_text().splitlines()
    lines[4 * 250] = "@NOT-THE-MATE/2"
    Path(world.r2).write_text("\n".join(lines) + "\n")
    _assert_stopped_at(world, "kim")
    assert "name mismatch" in capfd.readouterr().err


def test_swapped_r1_r2_are_refused(world, capfd):
    _assert_stopped_at(world, "kim", fastq_r1=world.r2, fastq_r2=world.r1)
    assert "SWAPPED" in capfd.readouterr().err


def test_a_file_that_is_not_fastq_is_refused(world, capfd):
    Path(world.r1).write_text("this is not a fastq file\n")
    _assert_stopped_at(world, "kim")
    assert "does not start with '@'" in capfd.readouterr().err


def test_a_vcf_with_no_column_header_is_refused_at_the_assembly_step(world, monkeypatch):
    _set_records(monkeypatch, [1000], flavour="no_chrom_header")
    err = _assert_stopped_at(world, "assembly")
    assert "#CHROM" in str(err)


def test_a_vcf_with_a_malformed_record_is_refused_by_the_real_parser(world, monkeypatch, capfd):
    _set_records(monkeypatch, [1000], flavour="bad_pos")
    _assert_stopped_at(world, "geper")
    assert "not a valid integer" in capfd.readouterr().err
    with pytest.raises(VCFParsingError):
        VCFParser(str(Path(world.kim_out) / SAMPLE / "variant_calling" / "filtered_variants.assembly.vcf")).parse()


def test_missing_aligner_and_caller_binaries_fail_closed_in_the_real_kim_without_a_stand_in(world, monkeypatch, tmp_path, capfd):
    """No shim at all: the REAL kim_pipeline/main.py with every external tool absent from PATH refuses to start (exit 3)."""
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(BridgeError) as exc:
        world.run(kim_root=_root / "kim_pipeline")
    assert exc.value.stage == "kim" and "code 3" in str(exc.value)
    assert "Missing required external tool" in capfd.readouterr().err
    assert _no_geper_output(world)


def test_an_assembly_that_conflicts_with_the_declared_one_is_refused(world):
    err = _assert_stopped_at(world, "assembly", assembly="GRCh37")
    assert "GRCh38" in str(err)


# ═══ (5) retry / recovery ═══


def test_resume_with_unchanged_inputs_reuses_every_stage(world, capfd):
    first = world.run()
    capfd.readouterr()
    second = world.run()
    out = capfd.readouterr().out
    assert second.success and second.filtered_vcf_path == first.filtered_vcf_path
    assert "Skipped: fastq_validation, qc, alignment, variant_calling (checkpoint)" in " ".join(out.split())


def test_a_resumed_run_keeps_its_run_id_and_the_caller_manifest_it_wrote(world, capfd):
    """An interrupted-and-resumed run is the SAME run: Kim persists the run id in its checkpoint, the variant-calling stage is
    skipped, and the manifest it wrote earlier (bound to that id) still validates against the files."""
    from bridge.combined_pipeline import caller_manifest_for_geper
    from shared import caller_manifest as cm

    world.run()
    run_id = world.checkpoint()["run_id"]
    vc = Path(world.kim_out) / SAMPLE / "variant_calling"
    manifest_before = (vc / cm.MANIFEST_FILENAME).read_bytes()
    capfd.readouterr()
    world.run()  # resume
    assert world.checkpoint()["run_id"] == run_id
    assert (vc / cm.MANIFEST_FILENAME).read_bytes() == manifest_before  # the skipped stage did not rewrite its evidence
    kim_vcf = vc / "filtered_variants.vcf"
    path, reasons = caller_manifest_for_geper(
        world.kim_out, SAMPLE, world.ref, str(kim_vcf), str(vc / "filtered_variants.assembly.vcf"), "GRCh38"
    )
    assert path is not None and reasons == []
    fresh = world.run(no_resume=True)  # a deliberate restart is a NEW run with a new id
    assert fresh.success and world.checkpoint()["run_id"] != run_id


@pytest.mark.parametrize("what", ["r1", "r2", "reference"])
def test_resume_is_refused_when_reads_or_reference_changed_and_nothing_is_reused(world, capfd, what):
    world.run()
    before = world.checkpoint()
    capfd.readouterr()
    path = {"r1": world.r1, "r2": world.r2, "reference": world.ref}[what]
    text = Path(path).read_text()
    stamp = os.stat(path)
    Path(path).write_text(text.replace("A", "C", 1) if what == "reference" else text.replace("ACGT", "ACGA", 1))
    os.utime(path, (stamp.st_atime, stamp.st_mtime))  # keep the mtime: only the content hash of the manifest can see the change
    with pytest.raises(BridgeError) as exc:
        world.run()
    assert exc.value.stage == "kim"
    err = capfd.readouterr().err
    assert "Cannot resume" in err and ("reference_sha256" if what == "reference" else f"fastq_{what}_sha256") in err
    assert world.checkpoint() == before  # the refused attempt left the checkpoint exactly as it was


def test_resume_is_refused_when_the_configuration_changed(world, tmp_path, capfd):
    cfg = tmp_path / "kim.yaml"
    cfg.write_text("qc:\n  thresholds:\n    min_total_reads: 100\n")
    world.run(kim_config=str(cfg))
    capfd.readouterr()
    cfg.write_text("qc:\n  thresholds:\n    min_total_reads: 50\n")
    with pytest.raises(BridgeError):
        world.run(kim_config=str(cfg))
    assert "config_sha256" in capfd.readouterr().err


def test_an_explicit_fresh_run_after_a_change_is_allowed_and_recomputes_everything(world, capfd):
    world.run()
    capfd.readouterr()
    text = Path(world.r1).read_text()
    Path(world.r1).write_text(text.replace("ACGT", "ACGA", 1))
    fresh = world.run(no_resume=True)
    out = capfd.readouterr().out
    assert fresh.success and "Skipped" not in out
    assert world.checkpoint()["input_manifest"]["fastq_r1_sha256"] != ""


def test_a_failed_run_can_be_resumed_after_the_input_is_repaired(world, monkeypatch, capfd):
    """Recovery: the first attempt dies at the engine (malformed VCF record); after the caller output is corrected the same
    sample resumes WITHOUT re-running the completed Kim stages."""
    _set_records(monkeypatch, [1000], flavour="bad_pos")
    _assert_stopped_at(world, "geper")
    capfd.readouterr()
    shutil.rmtree(Path(world.kim_out) / SAMPLE / "variant_calling")  # the faulty caller output is discarded
    cp = world.checkpoint()
    cp["completed_stages"] = [s for s in cp["completed_stages"] if s != "variant_calling"]
    (Path(world.kim_out) / SAMPLE / "checkpoint.json").write_text(json.dumps(cp))
    _set_records(monkeypatch, [1000])
    assert world.run().success
    out = capfd.readouterr().out
    assert "Skipped: fastq_validation, qc, alignment (checkpoint)" in " ".join(out.split())
