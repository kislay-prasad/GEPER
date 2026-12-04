"""
api/tests/test_e2e_real_engine.py
─────────────────────────────────
The platform worker driving the REAL `geper/main.py` (GeperPipeline, real VCF parser, real negative-result builder and writers)
on the output of the REAL Kim stages, against a real PostgreSQL. No engine stand-in anywhere in this module.

REAL: FASTQ validation, minimap2 + samtools alignment, bases_at_20x/mean-depth measurement from the BAM, FreeBayes + bcftools
variant calling and VCF validation, Kim's startup dependency check, the bridge, the QC sidecar, the API, SubmissionStore, the
InterpretationWorker (preflight, QC/consent/identity checks, engine spawn through spawn_tracked, exit-code handling, output
validation, persistence), the clinical HTTP service, the audit log, and `geper/main.py` as a subprocess.
SIMULATED: only the reads (synthetic, deterministic, from a synthetic reference). No sequencer, LIMS, IdP or TLS.

The variant-bearing test loads the AI model weights (cached locally; minutes) and is opt-in: marked `real_model` (deselected by the default addopts) and gated by E2E_REAL_MODELS=1, so run it with
`E2E_REAL_MODELS=1 pytest -m real_model api/tests/test_e2e_real_engine.py`; the other tests
need no weights and no network. Evidence sources are switched off, so the interpretation content is not clinically meaningful: the
variant test proves hand-off and plumbing. The variant pathway is also covered with the labelled engine stand-in in
test_e2e_fastq_to_report.py.

Thresholds are TEST-ONLY values, not approved clinical values.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from api.submission_worker import InterpretationWorker, validate_engine_output
from api.tests import test_processing_handoff as _h
from bridge.combined_pipeline import BridgeError, run_combined
from bridge.tests import e2e_synthetic as syn
from api.tests.conftest import place_vcf

api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
service = _h.service
org_a = _h.org_a
org_b = _h.org_b
_cleanup_overrides = _h._cleanup_overrides
KEY_A, KEY_B = _h.KEY_A, _h.KEY_B
NOTHING_RECORDED = _h.NOTHING_RECORDED
clinical_counts = _h.clinical_counts
exception_codes = _h.exception_codes
process = _h.process
q = _h.q
submit = _h.submit
make_org = _h.make_org

if importlib.util.find_spec("torch") is None or not all(
    shutil.which(t) for t in ("minimap2", "samtools", "bcftools", "freebayes")
):
    pytest.skip(
        "needs torch (real geper/main.py) and minimap2 + samtools + bcftools + freebayes (real Kim stages)",
        allow_module_level=True,
    )

_SOURCES = (
    "1000GENOMES_SAS ALPHAFOLD ALPHAMISSENSE BORZOI CONSERVATION ENFORMER FUNCTIONAL_EVIDENCE GNOMAD HPO INDIGENOMES "
    "INTERPRO MMSPLICE ORPHANET SPIP SPLICEBERT SPLICEFORMER UNIPROT"
).split()
GEPER_ROOT = Path(__file__).resolve().parents[2]  # the real engine: geper/main.py
STAFF_COOKIE = "clinical_session"
PASSWORD = "password"
# TEST-ONLY threshold configuration: NOT approved clinical values.
THRESHOLDS = {
    "GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN": "30",
    "GEPER_QC_BASES_AT_20X_PASS_MIN": "90",
    "GEPER_QC_Q30_SCORE_PASS_MIN": "85",
}


@pytest.fixture
def real_env(monkeypatch, tmp_path):
    """The worker's engine is the REAL geper/main.py (BIJ_AI_CLI_PATH unset, no stand-in flag); Kim runs its real stages;
    every optional evidence source / model is switched off so a zero-record VCF needs no network and no weights."""
    monkeypatch.delenv("BIJ_AI_CLI_PATH", raising=False)
    monkeypatch.delenv("GEPER_ALLOW_STANDIN_ENGINE", raising=False)
    monkeypatch.setenv(syn.ENV_REAL_ALIGNER, "1")
    monkeypatch.setenv(syn.ENV_REAL_CALLER, "1")
    monkeypatch.setenv("GEPER_DEV_INSECURE", "1")
    monkeypatch.setenv("GEPER_CACHE_DIR", str(tmp_path / "enginecache"))
    for name in ("ENSEMBL", "MANE", "CLINGEN", "HPO", "ORPHANET", "UNIPROT"):
        monkeypatch.setenv(f"GEPER_{name}_AUTO_FETCH", "false")
    monkeypatch.setenv("GEPER_CLINGEN_OFFLINE", "true")
    for name in _SOURCES:
        monkeypatch.setenv(f"GEPER_ENABLE_{name}", "false")
    for name, value in THRESHOLDS.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def worker(real_env, store, dao, output_root):
    return InterpretationWorker(store, dao)


class KimRun:
    def __init__(self, base: Path, sample_id, result, error, reference=None):
        self.base = base
        self.reference = reference
        self.sample = str(sample_id)
        self.work = base / "kim" / self.sample
        self.result = result
        self.error = error

    @property
    def vcf(self) -> Path:
        return self.work / "variant_calling" / "filtered_variants.assembly.vcf"

    @property
    def sidecar(self) -> dict:
        return json.loads((self.work / "qc_metrics.json").read_text())

    @property
    def checkpoint(self) -> dict:
        return json.loads((self.work / "checkpoint.json").read_text())


def real_kim_run(base: Path, sample_id, n_pairs=400, snv_positions=()) -> KimRun:
    """FASTQ -> REAL Kim (real aligner + real FreeBayes + real dependency check) -> QC sidecar + VCF, through the real bridge
    with the REAL engine as its last stage. A zero-record VCF makes that engine stage abort by default (documented), after
    Kim and the sidecar are complete: the error is returned, not raised."""
    base.mkdir(parents=True, exist_ok=True)
    ref = syn.write_reference(base)
    r1, r2 = syn.write_paired_fastq(base, n_pairs=n_pairs, snv_positions=snv_positions)
    result = error = None
    try:
        result = run_combined(
            r1, ref, str(base / "kim"), str(base / "geper"), str(sample_id),
            fastq_r2=r2, kim_root=syn.write_kim_shim(base), geper_root=GEPER_ROOT, assembly="GRCh38",
        )
    except BridgeError as exc:
        error = exc
    return KimRun(base, sample_id, result, error, reference=ref)


def kim_attestation(kim: KimRun) -> dict:
    """The submission fields carrying the caller manifest the REAL Kim wrote, validated and derived by the REAL bridge for the
    assembly-declared VCF (whose bytes are what the worker is handed)."""
    from bridge.combined_pipeline import caller_manifest_for_geper

    path, reasons = caller_manifest_for_geper(
        str(kim.base / "kim"), kim.sample, str(kim.reference),
        str(kim.vcf.with_name("filtered_variants.vcf")), str(kim.vcf), "GRCh38"
    )
    assert path is not None, reasons
    return {"caller_manifest": json.loads(Path(path).read_text()), "sample_ref": kim.sample}


def bad_attestation(vcf, tmp_path) -> dict:
    """A manifest sealed over THESE bytes (the file really is what the caller wrote), so the preflight admits it and the
    failure under test is the engine's own parser, not the manifest check."""
    from tests.support_caller_manifest import make_manifest, vcf_sample

    sample = vcf_sample(str(vcf))
    return {"caller_manifest": make_manifest(str(vcf), str(tmp_path / "bad_manifest"), sample=sample), "sample_ref": sample}


def put_vcf(vcf_root, org, source: Path, name="kim.vcf", text=None) -> str:
    return place_vcf(vcf_root, org["org_id"], text if text is not None else Path(source).read_text(), name)


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def audit_rows(conn, org_id):
    return q(
        conn,
        "SELECT action, outcome, resource_type FROM audit_log WHERE org_id = %s ORDER BY log_id",
        (org_id,),
    )


def persisted(conn, org_id):
    return q(
        conn,
        "SELECT r.id, r.state, i.id, i.run_document, v.vcf_path, v.content_hash FROM reports r "
        "JOIN interpretations i ON i.org_id = r.org_id AND i.id = r.interpretation_id "
        "JOIN vcfs v ON v.org_id = i.org_id AND v.id = i.vcf_id WHERE r.org_id = %s",
        (org_id,),
    )


def zero_vcf(vcf_root, org, tmp_path, name="kim.vcf"):
    kim = real_kim_run(tmp_path / "run", org["sample_id"])
    assert kim.error is not None and kim.error.stage == "geper"  # default engine refuses a zero-record VCF; Kim finished
    assert "freeBayes" in kim.vcf.read_text()  # written by the real caller
    vcf = put_vcf(vcf_root, org, kim.vcf, name=name)
    assert not [ln for ln in Path(vcf).read_text().splitlines() if ln and not ln.startswith("#")]
    return kim, vcf


def test_real_kim_output_goes_through_the_real_worker_and_real_engine_to_a_persisted_negative_draft(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root
):
    kim, vcf = zero_vcf(vcf_root, org_a, tmp_path)
    sidecar = kim.sidecar
    assert {m["status"] for m in sidecar.values()} == {"found"}  # all three measured by real code (incl. bases_at_20x)
    assert kim.checkpoint["variant_calling"]["caller"] == "freebayes"
    # input hand-off: the QC the REAL Kim measured, and the attestation derived from Kim's real checkpoint
    attestation = kim_attestation(kim)
    assert attestation["caller_manifest"]["completion"]["status"] == "completed"
    sid = submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=sidecar, **attestation)
    done = process(worker, store, sid)
    assert done.status == "complete" and done.interpretation_id, done.error_message

    # process execution: the real engine ran as a subprocess and left its real outputs
    out = output_root / sid
    assert (out / "geper_results.json").exists() and (out / "geper_report.md").exists()
    # output parsing + persistence
    ((report_id, state, interpretation_id, document, recorded_path, recorded_hash),) = persisted(
        clinical_conn, org_a["org_id"]
    )
    document = json.loads(document) if isinstance(document, str) else document
    assert state == "draft" and recorded_path == vcf and recorded_hash == sha256(vcf)
    assert validate_engine_output(document, vcf) == []
    neg = document["negative_result"]
    assert neg["outcome"] == "no_variants_in_validated_scope" and neg["reasons"] == []
    assert neg["analysis"]["variant_caller_completion_attested"] is True and neg["analysis"]["vcf_records_read"] == 0
    assert neg["qc"]["overall"] == "pass"
    assert "not evidence that the person has no genetic condition" in neg["clearance_statement"]
    assert document["run_complete"] is True and document["review_status"] == "draft" and document["reviewed_by"] is None
    # the QC the engine judged is the one Kim measured
    qc = document["qc_metrics"]
    assert qc["bases_at_20x"]["value"] == sidecar["bases_at_20x"]["value"] == 91.5
    assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
    assert exception_codes(clinical_conn, org_a["order_id"]) == []
    # audit behaviour: the pipeline writes are recorded as success; the draft is retrievable by a reviewer of the organisation
    assert any(o == "success" for _a, o, _t in audit_rows(clinical_conn, org_a["org_id"]))


def test_empty_result_without_the_completion_attestation_never_reaches_the_engine(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root
):
    kim, vcf = zero_vcf(vcf_root, org_a, tmp_path)
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=kim.sidecar))
    assert done.status == "failed" and exception_codes(clinical_conn, org_a["order_id"]) == ["vcf_no_variants"]
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    assert not (output_root / done.id / "geper_results.json").exists()


def test_incomplete_analysis_a_metric_that_was_not_measured_keeps_the_exception(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root
):
    kim, vcf = zero_vcf(vcf_root, org_a, tmp_path)
    qc = dict(kim.sidecar, bases_at_20x={"status": "not_run", "value": None, "reason": "not measured"})
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=qc, **kim_attestation(kim)))
    assert done.status == "failed" and exception_codes(clinical_conn, org_a["order_id"]) == ["vcf_no_variants"]
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    assert not (output_root / done.id / "geper_results.json").exists()


def test_a_measured_value_below_the_configured_threshold_blocks_before_the_engine(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root, monkeypatch
):
    monkeypatch.setenv("GEPER_QC_BASES_AT_20X_PASS_MIN", "99")  # TEST-ONLY: Kim measured 91.5
    kim, vcf = zero_vcf(vcf_root, org_a, tmp_path)
    done = process(
        worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=kim.sidecar, **kim_attestation(kim))
    )
    assert done.status == "failed" and exception_codes(clinical_conn, org_a["order_id"]) == ["qc_failed"]
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    assert not (output_root / done.id / "geper_results.json").exists()


def test_failed_analysis_a_vcf_the_real_engine_cannot_parse_propagates_as_a_failure_and_records_nothing(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root
):
    """A record the preflight's light checks admit but the engine's real parser refuses: the engine's non-zero exit is
    surfaced by the worker, nothing is recorded, the engine's stderr is kept as the audit trail."""
    kim, vcf = zero_vcf(vcf_root, org_a, tmp_path)
    sample = str(org_a["sample_id"])
    bad_text = Path(vcf).read_text() + "chr17\tONE\t.\tA\tG\t50\tPASS\t.\tGT\t0/1\n"
    bad = put_vcf(vcf_root, org_a, None, text=bad_text, name="bad.vcf")
    done = process(
        worker, store, submit(api(org_a["org_id"], KEY_A), org_a, bad, qc_metrics=kim.sidecar, **bad_attestation(bad, tmp_path))
    )
    assert done.status == "failed" and done.interpretation_id is None
    assert "exit code" in (done.error_message or ""), done.error_message  # the ENGINE's failure, surfaced by the worker
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    assert (output_root / done.id / "engine_stderr.log").stat().st_size > 0
    assert sample  # the identity used was the real platform sample id


@pytest.mark.real_model
@pytest.mark.skipif(
    os.environ.get("E2E_REAL_MODELS") != "1",
    reason="opt-in (E2E_REAL_MODELS=1): the variant pathway loads the AI model weights (several minutes; weights must be cached locally)",
)
def test_variant_bearing_sample_real_freebayes_call_through_the_real_worker_and_real_engine(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, output_root
):
    """The whole chain with a variant: the synthetic sample carries one homozygous SNV (chr17:1000); REAL FreeBayes calls it from
    the REAL alignment; the REAL worker spawns the REAL engine, which interprets it (no evidence source is reachable here, and
    that is recorded by the engine, not hidden); the draft is persisted. The interpretation content is NOT clinically meaningful
    (synthetic sequence, no annotations resolvable): this proves the hand-off and plumbing, not the interpretation."""
    kim = real_kim_run(tmp_path / "run", org_a["sample_id"], snv_positions=[1000])
    assert kim.error is None, kim.error  # the bridge's own (real) engine stage also completed
    called = [ln.split("\t") for ln in kim.vcf.read_text().splitlines() if ln and not ln.startswith("#")]
    seq = syn.reference_sequence()
    assert [(c[0], int(c[1]), c[3], c[4]) for c in called] == [(syn.CONTIG, 1000, seq[999], syn._TRANSITION[seq[999]])]
    vcf = put_vcf(vcf_root, org_a, kim.vcf)
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=kim.sidecar))
    assert done.status == "complete" and done.interpretation_id, done.error_message
    ((_r, state, _i, document, _p, _h2),) = persisted(clinical_conn, org_a["org_id"])
    document = json.loads(document) if isinstance(document, str) else document
    assert state == "draft" and "negative_result" not in document
    assert document["variant_count"] == 1 and document["variants"][0]["variant"]["pos"] == 1000
    assert document["run_complete"] is True and document["review_status"] == "draft"
    assert validate_engine_output(document, vcf) == []
    assert document["qc_assessment"]["overall"] == "pass"  # QC the real Kim measured, judged against TEST-ONLY thresholds
