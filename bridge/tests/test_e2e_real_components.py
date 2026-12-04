"""Kim -> GEPER integration with REAL components wherever they exist in this environment.

Real here: Kim's FastqValidator, its REAL AlignmentStage (minimap2 + samtools, installed from the OS packages), BAM sort/index,
the real coverage measurement and QCStage, checkpoint and input manifest, the bridge (`run_combined`), QC sidecar -> engine
hand-off, and the REAL `geper/main.py` as a subprocess (GeperPipeline, VCF parser, negative-result builder, JSON/markdown writer).

Still simulated, and labelled so: the reads (synthetic, sampled from a synthetic reference), and the VARIANT CALLER (freebayes is
not installed and may not be installed here; `StandInVariantCallingStage` writes the VCF records the test asks for, calling
nothing from reads). The input in these tests has zero variant records, so the real engine needs no network and no model weights.
No LIMS, no platform worker/database in this module (those are covered by geper/api/tests with the engine stand-in).

Thresholds are TEST-ONLY values, not approved clinical values. Nothing here is clinical validation.
"""

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

if importlib.util.find_spec("torch") is None or not (shutil.which("minimap2") and shutil.which("samtools")):
    pytest.skip(
        "needs torch (real geper/main.py) and minimap2 + samtools (real Kim alignment) on this host",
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
    monkeypatch.setenv(syn.ENV_FLAVOUR, "normal")
    for k, v in syn.vcf_records_env([]).items():  # the (simulated) caller emits zero records
        monkeypatch.setenv(k, v)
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


def test_real_alignment_produces_a_real_bam_and_a_measured_coverage(env):
    with pytest.raises(BridgeError):  # engine exit 4 (Kim never computes bases_at_20x), asserted in the next test
        _run(env)
    kim = Path(env["kim_out"]) / SAMPLE
    bams = sorted(kim.rglob("*.bam"))
    assert bams, "no BAM written by Kim's alignment stage"
    mapped = int(subprocess.run(["samtools", "view", "-c", "-F", "4", str(bams[0])], capture_output=True, text=True).stdout)
    total = int(subprocess.run(["samtools", "view", "-c", str(bams[0])], capture_output=True, text=True).stdout)
    assert total == 800 and mapped / total > 0.95  # 400 pairs, mapped by a real aligner (not a placeholder)
    sidecar = json.loads((kim / "qc_metrics.json").read_text())
    depth = sidecar["mean_coverage_depth"]
    assert depth["status"] == "found" and 20 < depth["value"] < 100  # ~40x on the 2 kb reference, measured from the BAM
    assert sidecar["bases_at_20x"]["status"] == "not_run"  # Kim never computes it


def test_real_engine_refuses_a_negative_because_the_only_missing_metric_is_the_one_kim_never_computes(env):
    with pytest.raises(BridgeError) as exc:
        _run(env)
    assert exc.value.stage == "geper" and "exited with code 4" in str(exc.value)
    audit = json.loads((Path(env["geper_out"]) / "geper_results.json").read_text())
    neg = audit["negative_result"]
    assert neg["outcome"] == "analysis_incomplete" and audit["run_complete"] is False
    assert neg["reasons"] == ["qc_not_assessed:bases_at_20x"]
    assert neg["analysis"]["variant_caller_completion_attested"] is True  # derived from Kim's real checkpoint


def test_default_mode_stays_fail_closed_for_a_zero_record_vcf_through_the_real_engine(env):
    with pytest.raises(BridgeError) as exc:
        _run(env, negative_result_report=False)
    assert exc.value.stage == "geper"
    assert not (Path(env["geper_out"]) / "geper_results.json").exists() or "negative_result" not in json.loads(
        (Path(env["geper_out"]) / "geper_results.json").read_text()
    )
