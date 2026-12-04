"""Kim -> GEPER integration with REAL components wherever they exist in this environment.

Real here: Kim's FastqValidator, its REAL AlignmentStage (minimap2 + samtools), BAM sort/index, the real coverage measurements
(mean depth AND bases_at_20x from the BAM), the REAL FreeBayes VariantCallingStage (+ bcftools norm/filter, VCF validation), Kim's
real startup dependency check, QCStage, checkpoint and input manifest, the bridge (`run_combined`), QC sidecar -> engine hand-off,
and the REAL `geper/main.py` as a subprocess (GeperPipeline, VCF parser, negative-result builder, JSON/markdown writer).

Still simulated, and labelled so: only the READS (synthetic, sampled from a synthetic reference with a fixed seed). No LIMS and no
platform worker/database in this module (see geper/api/tests for the worker). The inputs here carry zero variant records, so the
real engine needs no network and no model weights.

Skipped (with the reason) when torch, minimap2, samtools, bcftools or freebayes is missing; build FreeBayes with
`scripts/build_freebayes.sh` (docs/FREEBAYES_PIN.md).

Thresholds are TEST-ONLY values, not approved clinical values. Nothing here is clinical validation.
"""

import importlib.util
import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

_TOOLS = ("minimap2", "samtools", "bcftools", "freebayes")
if importlib.util.find_spec("torch") is None or not all(shutil.which(t) for t in _TOOLS):
    pytest.skip(
        "needs torch (real geper/main.py) and minimap2 + samtools + bcftools + freebayes (real Kim stages) on this host",
        allow_module_level=True,
    )

from bridge.combined_pipeline import BridgeError, run_combined  # noqa: E402
from bridge.tests import e2e_synthetic as syn  # noqa: E402

SAMPLE = "REAL-ALIGN-01"
_REPO = Path(__file__).resolve().parents[2]
_SOURCES = (
    "1000GENOMES_SAS ALPHAFOLD ALPHAMISSENSE BORZOI CONSERVATION ENFORMER FUNCTIONAL_EVIDENCE GNOMAD HPO INDIGENOMES "
    "INTERPRO MMSPLICE ORPHANET SPIP SPLICEBERT SPLICEFORMER UNIPROT"
).split()


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv(syn.ENV_REAL_ALIGNER, "1")
    monkeypatch.setenv(syn.ENV_REAL_CALLER, "1")
    monkeypatch.setenv("GEPER_DEV_INSECURE", "1")
    monkeypatch.setenv("GEPER_CACHE_DIR", str(tmp_path / "cache"))
    for name in ("ENSEMBL", "MANE", "CLINGEN", "HPO", "ORPHANET", "UNIPROT"):
        monkeypatch.setenv(f"GEPER_{name}_AUTO_FETCH", "false")
    monkeypatch.setenv("GEPER_CLINGEN_OFFLINE", "true")
    for name in _SOURCES:
        monkeypatch.setenv(f"GEPER_ENABLE_{name}", "false")
    # TEST-ONLY explicit thresholds
    monkeypatch.setenv("GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN", "30")
    monkeypatch.setenv("GEPER_QC_BASES_AT_20X_PASS_MIN", "90")
    monkeypatch.setenv("GEPER_QC_Q30_SCORE_PASS_MIN", "85")
    ref = syn.write_reference(tmp_path)
    r1, r2 = syn.write_paired_fastq(tmp_path, n_pairs=400)
    return dict(
        ref=ref,
        r1=r1,
        r2=r2,
        kim_root=syn.write_kim_shim(tmp_path),
        kim_out=str(tmp_path / "kim"),
        geper_out=str(tmp_path / "geper"),
    )


def _run(env, **over):
    args = dict(
        fastq_r1=env["r1"],
        fastq_r2=env["r2"],
        reference_fasta=env["ref"],
        kim_output_dir=env["kim_out"],
        geper_output_dir=env["geper_out"],
        sample_id=SAMPLE,
        kim_root=env["kim_root"],
        geper_root=_REPO / "geper",  # the REAL engine
        assembly="GRCh38",
        negative_result_report=True,
    )
    args.update(over)
    return run_combined(**args)


def _expected_pct(n_pairs):
    """bases_at_20x for the synthetic layout, computed in Python from the read-start formula (read1 at start, read2 adjacent;
    400 distinct fragments never collide, so no duplicates), NOT by the tool under test."""
    depth = [0] * syn.REF_LEN
    for i in range(n_pairs):
        start = (i * 37) % (syn.REF_LEN - 2 * syn.READ_LEN)
        for p in range(start, start + 2 * syn.READ_LEN):
            depth[p] += 1
    return math.floor(100.0 * sum(d >= 20 for d in depth) / syn.REF_LEN * 1e4) / 1e4


def test_real_alignment_and_real_caller_produce_a_real_bam_an_empty_vcf_and_measured_coverage(env):
    result = _run(env)  # clean negative: real QC, real caller, real engine
    assert result.success is True
    kim = Path(env["kim_out"]) / SAMPLE
    bams = sorted(kim.rglob("*.bam"))
    assert bams, "no BAM written by Kim's alignment stage"
    mapped = int(subprocess.run(["samtools", "view", "-c", "-F", "4", str(bams[0])], capture_output=True, text=True).stdout)
    total = int(subprocess.run(["samtools", "view", "-c", str(bams[0])], capture_output=True, text=True).stdout)
    assert total == 800 and mapped / total > 0.95  # 400 pairs, mapped by a real aligner (not a placeholder)
    sidecar = json.loads((kim / "qc_metrics.json").read_text())
    depth = sidecar["mean_coverage_depth"]
    assert depth["status"] == "found" and 20 < depth["value"] < 100  # ~40x on the 2 kb reference, measured from the BAM
    b20 = sidecar["bases_at_20x"]
    assert b20["status"] == "found" and b20["value"] == _expected_pct(400) == 91.5  # measured, equals the independent figure
    vcfs = list(kim.rglob("filtered_variants.vcf"))
    assert vcfs and "freeBayes" in vcfs[0].read_text()  # written by the real caller, not the stand-in
    assert not [ln for ln in vcfs[0].read_text().splitlines() if ln and not ln.startswith("#")]  # reads == reference: no calls


def test_real_end_to_end_clean_negative_when_every_metric_is_measured_and_passes_test_only_thresholds(env):
    result = _run(env)
    audit = json.loads((Path(env["geper_out"]) / "geper_results.json").read_text())
    neg = audit["negative_result"]
    assert neg["outcome"] == "no_variants_in_validated_scope" and audit["run_complete"] is True
    assert neg["analysis"]["variant_caller_completion_attested"] is True  # derived from Kim's real checkpoint
    assert "not evidence that the person has no genetic condition" in neg["clearance_statement"]
    assert result.success is True


def test_measured_bases_at_20x_below_threshold_blocks_the_negative(env, monkeypatch):
    monkeypatch.setenv("GEPER_QC_BASES_AT_20X_PASS_MIN", "99")  # TEST-ONLY: 91.5 measured < 99
    with pytest.raises(BridgeError) as exc:
        _run(env)
    assert exc.value.stage == "geper" and "exited with code 4" in str(exc.value)
    audit = json.loads((Path(env["geper_out"]) / "geper_results.json").read_text())
    assert audit["negative_result"]["outcome"] == "qc_failed" and audit["run_complete"] is False
    assert any("bases_at_20x" in r for r in audit["negative_result"]["reasons"])


def test_low_coverage_sample_is_qc_failed_not_negative(tmp_path, env, monkeypatch):
    low = tmp_path / "lowcov"
    low.mkdir()
    r1, r2 = syn.write_paired_fastq(low, n_pairs=200)
    with pytest.raises(BridgeError):
        _run(env, fastq_r1=r1, fastq_r2=r2)
    audit = json.loads((Path(env["geper_out"]) / "geper_results.json").read_text())
    assert audit["negative_result"]["outcome"] == "qc_failed" and audit["run_complete"] is False
    sidecar = json.loads((Path(env["kim_out"]) / SAMPLE / "qc_metrics.json").read_text())
    assert sidecar["bases_at_20x"]["value"] == _expected_pct(200) == 84.0  # measured and below the test-only 90


def test_default_mode_stays_fail_closed_for_a_zero_record_vcf_through_the_real_engine(env):
    with pytest.raises(BridgeError) as exc:
        _run(env, negative_result_report=False)
    assert exc.value.stage == "geper"
    assert not (Path(env["geper_out"]) / "geper_results.json").exists() or "negative_result" not in json.loads(
        (Path(env["geper_out"]) / "geper_results.json").read_text()
    )
