"""Acceptance test: the REAL `geper/main.py` as a subprocess, no in-process stubs, no mocks of the pipeline.

Each case spawns `python main.py ...` with a scrubbed environment (all optional evidence sources and models disabled, so a
zero-record VCF needs no network and no weights) and asserts the process exit code and the written `geper_results.json`.

QC thresholds below are TEST-ONLY configuration, not approved clinical values. A pass here is software behaviour, not
clinical validation.

Needs the full model stack to import `pipeline.orchestrator`; on a light host the module is skipped with an explicit reason.
"""

import gzip
import importlib.util
import json
import os
import subprocess
import sys

import pytest

from tests.support_caller_manifest import write_manifest_for

_GEPER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

if importlib.util.find_spec("torch") is None:
    pytest.skip("torch not installed: the real geper/main.py cannot start on this host", allow_module_level=True)

HEADER = "##fileformat=VCFv4.2\n##reference=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n"
GOOD_QC = {
    "mean_coverage_depth": {"status": "found", "value": 40.0, "reason": None},
    "bases_at_20x": {"status": "found", "value": 95.0, "reason": None},
    "q30_score": {"status": "found", "value": 90.0, "reason": None},
}
_SOURCES = (
    "1000GENOMES_SAS ALPHAFOLD ALPHAMISSENSE BORZOI CONSERVATION ENFORMER FUNCTIONAL_EVIDENCE GNOMAD HPO INDIGENOMES "
    "INTERPRO MMSPLICE ORPHANET SPIP SPLICEBERT SPLICEFORMER UNIPROT"
).split()


def _env(tmp_path, thresholds=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GEPER_") and not k.lower().endswith("_proxy")}
    env.update(GEPER_DEV_INSECURE="1", GEPER_CACHE_DIR=str(tmp_path / "cache"), PYTHONDONTWRITEBYTECODE="1")
    for name in ("ENSEMBL", "MANE", "CLINGEN", "HPO", "ORPHANET", "UNIPROT"):
        env[f"GEPER_{name}_AUTO_FETCH"] = "false"
    env["GEPER_CLINGEN_OFFLINE"] = "true"
    for name in _SOURCES:
        env[f"GEPER_ENABLE_{name}"] = "false"
    if thresholds:  # test-only values
        env.update(
            GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN="30",
            GEPER_QC_BASES_AT_20X_PASS_MIN="90",
            GEPER_QC_Q30_SCORE_PASS_MIN="85",
        )
    return env


def _run(tmp_path, vcf_text=HEADER, *, qc=GOOD_QC, negative=True, attested=True, thresholds=True, gz=False, raw=None):
    vcf = tmp_path / ("in.vcf.gz" if gz else "in.vcf")
    if raw is not None:
        vcf.write_bytes(raw)
    elif gz:
        with gzip.open(vcf, "wt") as fh:
            fh.write(vcf_text)
    else:
        vcf.write_text(vcf_text, newline="")
    out = tmp_path / "out"
    argv = [
        sys.executable,
        os.path.join(_GEPER_ROOT, "main.py"),
        "--vcf",
        str(vcf),
        "--output-dir",
        str(out),
        "--ai-only",
        "--no-blast-cache",
        "--no-profiling",
        "--no-resume",
    ]
    if qc is not None:
        qc_path = tmp_path / "qc.json"
        qc_path.write_text(json.dumps(qc))
        argv += ["--qc-metrics-json", str(qc_path)]
    if negative:
        argv.append("--negative-result-report")
    if attested:
        manifest_path, _ = write_manifest_for(str(vcf), str(tmp_path / "manifest"))
        argv += ["--caller-manifest", manifest_path]
    proc = subprocess.run(argv, env=_env(tmp_path, thresholds), cwd=tmp_path, capture_output=True, text=True, timeout=600)
    doc_path = out / "geper_results.json"
    document = json.loads(doc_path.read_text()) if doc_path.exists() else None
    return proc, document


def test_valid_zero_variant_sample_with_established_qc_and_completion_is_a_scoped_negative(tmp_path):
    proc, doc = _run(tmp_path)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    neg = doc["negative_result"]
    assert neg["outcome"] == "no_variants_in_validated_scope"
    assert doc["run_complete"] is True and doc["variant_count"] == 0
    # never implies a negative excludes every genetic condition
    assert "not evidence that the person has no genetic condition" in neg["clearance_statement"]
    assert neg["limitations"]
    assert (tmp_path / "out" / "geper_report.md").exists()


def test_failed_qc_never_yields_a_negative(tmp_path):
    bad = dict(GOOD_QC, mean_coverage_depth={"status": "found", "value": 5.0, "reason": None})
    proc, doc = _run(tmp_path, qc=bad)
    assert proc.returncode == 4
    assert doc["negative_result"]["outcome"] == "qc_failed"
    assert doc["run_complete"] is False


@pytest.mark.parametrize(
    "qc",
    [
        None,  # no QC at all
        {k: v for k, v in GOOD_QC.items() if k != "bases_at_20x"},  # missing metric
        dict(GOOD_QC, bases_at_20x={"status": "not_run", "value": None, "reason": "not computed"}),
        dict(GOOD_QC, q30_score={"status": "found", "value": float("nan"), "reason": None}),  # non-finite
    ],
    ids=["no-qc", "missing-metric", "not-run", "non-finite"],
)
def test_unresolved_qc_never_yields_a_negative(tmp_path, qc):
    proc, doc = _run(tmp_path, qc=qc)
    assert proc.returncode == 4, proc.stdout[-1500:]
    assert doc["negative_result"]["outcome"] != "no_variants_in_validated_scope"
    assert doc["run_complete"] is False


def test_unconfigured_thresholds_are_never_invented(tmp_path):
    proc, doc = _run(tmp_path, thresholds=False)
    assert proc.returncode == 4
    assert doc["negative_result"]["outcome"] != "no_variants_in_validated_scope"


def test_incomplete_analysis_never_yields_a_negative(tmp_path):
    proc, doc = _run(tmp_path, attested=False)
    assert proc.returncode == 4
    assert doc["negative_result"]["outcome"] == "analysis_incomplete"
    assert doc["run_complete"] is False


def test_default_run_without_the_opt_in_stays_fail_closed(tmp_path):
    proc, doc = _run(tmp_path, negative=False, attested=False)
    assert proc.returncode == 1
    assert doc is None or "negative_result" not in doc


@pytest.mark.parametrize(
    "raw",
    [
        b"this is not a vcf\n",
        b"##fileformat=VCFv4.2\n",  # header only, no #CHROM line
        b"\x1f\x8b\x08\x00garbage-not-gzip",
        b"",
    ],
    ids=["garbage", "no-chrom-line", "bad-gzip-magic", "empty"],
)
def test_malformed_vcf_never_yields_a_negative(tmp_path, raw):
    proc, doc = _run(tmp_path, raw=raw)
    assert proc.returncode != 0, proc.stdout[-1500:]
    assert doc is None or "negative_result" not in doc or (
        doc["negative_result"]["outcome"] != "no_variants_in_validated_scope"
    )


def test_truncated_gzip_never_yields_a_negative(tmp_path):
    full = tmp_path / "full.vcf.gz"
    with gzip.open(full, "wt") as fh:
        fh.write(HEADER + "17\t43044295\t.\tA\tG\t50\tPASS\t.\tGT\t0/1\n" * 200)
    cut = full.read_bytes()[:-20]
    proc, doc = _run(tmp_path, raw=cut, gz=True)
    assert proc.returncode != 0
    assert doc is None or "negative_result" not in doc or (
        doc["negative_result"]["outcome"] != "no_variants_in_validated_scope"
    )
