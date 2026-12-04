"""
api/tests/test_e2e_fastq_to_report.py
─────────────────────────────────────
WS6: the backend chain, automated end to end, from a paired FASTQ to a persisted, retrievable, tenant-isolated, audited
draft report -- on SIMULATED, deterministic data, with a real PostgreSQL.

    synthetic paired FASTQ
      -> REAL `bridge.combined_pipeline.run_combined` -> REAL Kim `analyze --mode vcf_only` (real FASTQ validator, real QCStage,
         real checkpoint / input manifest)  -- aligner + variant caller are labelled stand-ins (bridge/tests/e2e_synthetic.py)
      -> REAL QC translation (qc_metrics_from_kim_checkpoint -> sidecar) and REAL `##assembly=` declaration
      -> the Kim VCF (REAL file, its sample column = the platform sample id) submitted through the REAL API
      -> REAL SubmissionStore, REAL InterpretationWorker (preflight, consent / identity / QC / VCF checks, D-02 sample column,
         `_qc_metrics_validated`, output validation, persistence) against a REAL PostgreSQL
      -> the engine: a REAL subprocess through the real `spawn_tracked`, running the labelled stand-in
         `e2e_engine.py` (REAL VCF parser, REAL `_parse_qc_metrics`, REAL JSONResultBuilder; NO AI models, placeholder
         interpretation) -- `geper/main.py` cannot run without the model stack
      -> the persisted interpretation + draft report, read back through the REAL clinical HTTP service (real FastAPI app,
         real DataAccess, real RLS-scoped queries, real audit log)

NOT COVERED, STATED PLAINLY: alignment and variant-calling accuracy (stand-ins); the interpretation (stand-in); the full
`GeperPipeline` (cannot be imported without the model stack -- its negative-result wiring is in
`geper/tests/test_negative_result_orchestrator.py`, skipped here, and the negative-result DOCUMENT is covered in
bridge/tests/test_e2e_fastq_to_vcf_bridge.py by calling `report/negative_result.py` directly); a real sequencer, real LIMS,
real IdP, real TLS, real volumes. This is a software integration test, not a clinical or hospital validation.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

import pytest

from api import submission_worker
from api.submission_worker import InterpretationWorker, validate_engine_output
from api.tests import e2e_engine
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

ENGINE = Path(e2e_engine.__file__)
STAFF_COOKIE = "clinical_session"
PASSWORD = "password"


# ═══ rig ═══


@pytest.fixture
def e2e_env(monkeypatch):
    """The worker's engine is the labelled e2e stand-in (OPS-N08: the explicit smoke-test flag), and the simulated caller
    reports one variant unless a test says otherwise."""
    monkeypatch.setenv("BIJ_AI_CLI_PATH", str(ENGINE))
    monkeypatch.setenv("GEPER_ALLOW_STANDIN_ENGINE", "1")
    monkeypatch.setenv(syn.ENV_FLAVOUR, "normal")
    for k, v in syn.vcf_records_env([1000]).items():
        monkeypatch.setenv(k, v)


@pytest.fixture
def worker(e2e_env, store, dao, output_root):
    # built AFTER the environment: the worker reads BIJ_AI_CLI_PATH when it is constructed
    return InterpretationWorker(store, dao)


class KimRun:
    """What the real bridge + real Kim left behind for one sample."""

    def __init__(self, base: Path, sample_id, result, error):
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


def kim_run(base: Path, sample_id, monkeypatch, positions=(1000,), n_pairs=400, quality="I", flavour="normal") -> KimRun:
    """FASTQ -> Kim -> QC sidecar -> VCF through the real bridge, with the Kim sample id = the platform sample id (so the VCF's
    one sample column is what the clinical D-02 check demands). A zero-record VCF makes the engine stage abort (documented
    default), after Kim and the sidecar are complete: that error is returned, not raised."""
    base.mkdir(parents=True, exist_ok=True)
    ref = syn.write_reference(base)
    r1, r2 = syn.write_paired_fastq(base, n_pairs=n_pairs, quality_char=quality)
    for k, v in syn.vcf_records_env(positions).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(syn.ENV_FLAVOUR, flavour)
    result = error = None
    try:
        result = run_combined(
            r1,
            ref,
            str(base / "kim"),
            str(base / "geper"),
            str(sample_id),
            fastq_r2=r2,
            kim_root=syn.write_kim_shim(base),
            geper_root=syn.write_engine_shim(base),
            assembly="GRCh38",
        )
    except BridgeError as exc:
        error = exc
    return KimRun(base, sample_id, result, error)


def put_vcf(vcf_root, org, source: Path, name="kim.vcf", text=None) -> str:
    return place_vcf(vcf_root, org["org_id"], text if text is not None else Path(source).read_text(), name)


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def login_cookie(service, org, tag):
    from clinical.auth_endpoints import _LOGIN_THROTTLE

    _LOGIN_THROTTLE.reset()
    email = f"admin@{org['name'].lower().replace(' ', '-')}.test"
    response = service.post("/auth/login", json={"email": email, "org_id": str(org["org_id"]), "password": PASSWORD})
    assert response.status_code == 204, response.text
    return {STAFF_COOKIE: response.headers.get_list("set-cookie")[0].split("=", 1)[1].split(";", 1)[0]}


def grant_interpreter(conn, org):
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM users WHERE org_id = %s", (org["org_id"],))
        (user_id,) = cur.fetchone()
        cur.execute(
            "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) "
            "VALUES (%s, %s, 'Interpreter', %s, now())",
            (user_id, org["org_id"], user_id),
        )
    conn.commit()


def audit_rows(conn, org_id=None):
    sql = "SELECT action, outcome, resource_type, resource_id, details::text, org_id, user_id FROM audit_log"
    rows = q(conn, sql + (" WHERE org_id = %s" if org_id else "") + " ORDER BY log_id", (org_id,) if org_id else ())
    return rows


def persisted(conn, org_id):
    return q(
        conn,
        "SELECT r.id, r.state, i.id, i.run_document, v.vcf_path, v.content_hash FROM reports r "
        "JOIN interpretations i ON i.org_id = r.org_id AND i.id = r.interpretation_id "
        "JOIN vcfs v ON v.org_id = i.org_id AND v.id = i.vcf_id WHERE r.org_id = %s",
        (org_id,),
    )


# ═══ (1) a valid sample with variants, persisted and retrievable ═══


def test_valid_paired_fastq_to_a_persisted_draft_report_retrievable_over_http(
    api, worker, store, dao, clinical_conn, service, org_a, vcf_root, tmp_path, monkeypatch, output_root
):
    """REAL: bridge, Kim validator + QCStage + checkpoint, QC translation, assembly declaration, API, store, worker,
    preflight (consent, identity, QC status, VCF header/build/sample column), `_qc_metrics_validated`, output validation,
    PostgreSQL persistence, clinical HTTP service. SIMULATED: aligner, caller, engine interpretation (see module docstring)."""
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    assert kim.error is None and kim.result.success
    sidecar = kim.sidecar
    assert sidecar["mean_coverage_depth"]["status"] == "found" and sidecar["q30_score"]["status"] == "found"
    vcf = put_vcf(vcf_root, org_a, kim.vcf)

    client = api(org_a["org_id"], KEY_A)
    sub_id = submit(client, org_a, vcf, qc_metrics=sidecar)  # the integrator posts the bridge sidecar verbatim (rich form)
    done = process(worker, store, sub_id)
    assert done.status == "complete", done.error_message

    # persisted, linked to the right patient/order/sample, hash of the file the Kim chain produced
    ((report_id, state, interpretation_id, document, recorded_path, recorded_hash),) = persisted(clinical_conn, org_a["org_id"])
    document = json.loads(document) if isinstance(document, str) else document
    assert state == "draft" and recorded_path == vcf and recorded_hash == sha256(vcf)
    assert validate_engine_output(document, vcf) == []
    assert document["run_complete"] is True and document["variant_count"] == 1
    assert [(v["variant"]["chrom"], v["variant"]["pos"]) for v in document["variants"]] == [("chr17", 1000)]
    assert document["vcf_samples"] == [str(org_a["sample_id"])]
    assert document["qc_metrics"]["mean_coverage_depth"]["value"] == 40.0  # Kim's computed depth survived to the record
    assert document["qc_metrics"]["bases_at_20x"]["status"] == "not_run"  # and so did the honest 'not computed'
    assert document["code_version"] == "e2e-simulated-engine" and "input_vcf_absolute_path" in document
    assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
    assert exception_codes(clinical_conn, org_a["order_id"]) == []

    # retrievable through the clinical HTTP service, as a reviewer of the same organisation
    grant_interpreter(clinical_conn, org_a)
    cookie = login_cookie(service, org_a, "a")
    status = service.get(f"/review/reports/{report_id}", cookies=cookie)
    assert status.status_code == 200
    body = status.json()
    assert body["report_id"] == str(report_id) and body["interpretation_id"] == str(interpretation_id)
    assert body["state"] == "draft" and body["is_retracted"] is False
    signoff = service.get(f"/review/reports/{report_id}/signoff-state", cookies=cookie)
    assert signoff.status_code == 200 and signoff.json()["claims"] == []  # nothing signed: waiting for a human


# ═══ (2) negative sample on the platform path ═══


def test_a_zero_variant_sample_is_refused_by_the_platform_preflight_and_records_nothing(
    api, worker, store, dao, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch
):
    """Current, documented behaviour (BACKEND_FINAL_ACCEPTANCE 4.5, NEGATIVE_RESULT_REPORTS 'Decisions' item 3): the clinical
    platform does not route zero-variant orders to the negative-result report; it raises `vcf_no_variants` before the engine
    runs. REAL: Kim chain up to the zero-record VCF, preflight, exception recording. The negative-result document for the same
    VCF is asserted in bridge/tests/test_e2e_fastq_to_vcf_bridge.py (direct call; GeperPipeline cannot be imported here)."""
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch, positions=())
    assert kim.error is not None and kim.error.stage == "geper"  # the default engine abort, after Kim finished
    vcf = put_vcf(vcf_root, org_a, kim.vcf)
    assert "#CHROM" in Path(vcf).read_text() and not [
        line for line in Path(vcf).read_text().splitlines() if line and not line.startswith("#")
    ]

    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=kim.sidecar))
    assert done.status == "failed" and done.interpretation_id is None
    assert exception_codes(clinical_conn, org_a["order_id"]) == ["vcf_no_variants"]
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED


# ═══ (3) QC failure ═══


def test_a_sample_whose_lims_qc_failed_never_reaches_the_engine_or_the_record(
    api, worker, store, dao, clinical_conn, vcf_root, tmp_path, monkeypatch, output_root
):
    """The platform's hard QC stop is the LIMS sample QC status (`failed`), checked before the engine. REAL preflight."""
    org = make_org(dao, clinical_conn, "Org QC Failed", qc="failed")
    kim = kim_run(tmp_path / "run", org["sample_id"], monkeypatch)
    vcf = put_vcf(vcf_root, org, kim.vcf)
    done = process(worker, store, submit(api(org["org_id"], KEY_A), org, vcf, qc_metrics=kim.sidecar))
    assert done.status == "failed" and "see clinical exception" in done.error_message
    assert exception_codes(clinical_conn, org["order_id"]) == ["qc_failed"]
    assert clinical_counts(clinical_conn, org["org_id"]) == NOTHING_RECORDED
    assert not (output_root / done.id / "geper_results.json").exists()  # the engine never ran


def test_below_threshold_run_metrics_are_carried_and_flagged_but_the_platform_does_not_gate_on_them(
    api, worker, store, dao, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch
):
    """CHARACTERISATION of current behaviour, not an endorsement: with LIMS QC `passed`, a Kim sidecar saying 20x (< 30x) is
    accepted as data and the draft carries it; the report's own QC rule marks that row WARNING (report/clinical_report_builder
    `_qc_status`) and the draft still needs human sign-off. Nothing positive is asserted about the sample by the platform.
    Whether run-level QC below threshold should block the platform path is a product decision (docs/E2E_VALIDATION.md)."""
    from report.clinical_report_builder import _qc_status

    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch, n_pairs=200)  # 200 pairs / 2 kb = 20x
    assert kim.error is None and kim.sidecar["mean_coverage_depth"]["value"] == 20.0
    vcf = put_vcf(vcf_root, org_a, kim.vcf)
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=kim.sidecar))
    assert done.status == "complete"
    ((_rid, state, _iid, document, _p, _h2),) = persisted(clinical_conn, org_a["org_id"])
    document = json.loads(document) if isinstance(document, str) else document
    recorded = document["qc_metrics"]["mean_coverage_depth"]
    assert recorded["value"] == 20.0 and _qc_status("mean_coverage_depth", recorded["value"]) == "WARNING"
    assert state == "draft" and document["review_status"] == "draft" and document["reviewed_by"] is None


# ═══ (4) malformed inputs fail closed on the platform path ═══


@pytest.mark.parametrize(
    "bad_qc",
    [
        {"depth": 40},
        {"mean_coverage_depth": {"status": "found", "value": None, "reason": None}},
        {"mean_coverage_depth": {"status": "not_run", "value": 12.0, "reason": "x"}},
        {"mean_coverage_depth": "42"},  # a flat value must be a number, not text
        {"q30_score": {"status": "weird", "value": None}},
    ],
)
def test_a_malformed_qc_payload_fails_the_submission_before_the_engine_and_records_nothing(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch, bad_qc
):
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    vcf = put_vcf(vcf_root, org_a, kim.vcf)
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf, qc_metrics=bad_qc))
    assert done.status == "failed", "a malformed QC payload must not become a draft report"
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED


def test_a_vcf_with_a_malformed_record_is_refused_by_the_engines_real_parser_and_records_nothing(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch
):
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    text = Path(kim.vcf).read_text()
    broken = text.replace("\t1000\t", "\tONE-THOUSAND\t")
    assert broken != text
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, put_vcf(vcf_root, org_a, None, text=broken)))
    assert done.status == "failed" and "exit code 1" in done.error_message
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED


def test_a_vcf_without_a_column_header_or_for_another_sample_is_refused_by_the_preflight(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch
):
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    text = Path(kim.vcf).read_text()
    no_header = "\n".join(line for line in text.splitlines() if not line.startswith("#CHROM")) + "\n"
    first = process(
        worker, store, submit(api(org_a["org_id"], KEY_A), org_a, put_vcf(vcf_root, org_a, None, text=no_header, name="a.vcf"))
    )
    assert first.status == "failed"
    wrong_sample = text.replace(str(org_a["sample_id"]), str(uuid.uuid4()))
    second = process(
        worker,
        store,
        submit(
            api(org_a["org_id"], KEY_A), org_a, put_vcf(vcf_root, org_a, None, text=wrong_sample, name="b.vcf"), key="k-2"
        ),
    )
    assert second.status == "failed"
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED


# ═══ (5) retry / recovery with the existing worker machinery ═══


def test_a_transient_engine_hang_is_retried_by_the_scheduler_and_ends_in_exactly_one_draft(
    api, worker, store, dao, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch
):
    """The first engine run hangs (stand-in fault): the worker's REAL timeout kills it, records `bij_ai_timeout`, the REAL
    retry scheduler re-queues, the second run succeeds. One draft report; the failure stays on record."""
    monkeypatch.setattr(submission_worker, "INTERPRETATION_TIMEOUT_SECONDS", 3)
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)  # (the bridge's own engine stage runs BEFORE the hook is set)
    monkeypatch.setenv("E2E_ENGINE_HANG_ONCE", str(tmp_path / "hang-marker"))
    sub_id = submit(api(org_a["org_id"], KEY_A), org_a, put_vcf(vcf_root, org_a, kim.vcf), qc_metrics=kim.sidecar)
    first = process(worker, store, sub_id)
    assert first.status == "failed" and "timed out" in first.error_message
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    _h._make_retry_due(clinical_conn, org_a["order_id"])
    _h._run_retry_scheduler(dao, store, org_a)
    assert store.get_submission(sub_id).status == "queued"
    done = process(worker, store, sub_id)
    assert done.status == "complete", done.error_message
    assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
    ((reason, *_),) = _h.exception_rows(clinical_conn, org_a["order_id"])
    assert reason == "bij_ai_timeout"


def test_after_the_input_is_repaired_an_operator_requeue_completes_and_the_stale_output_is_not_reused(
    api, worker, store, clinical_conn, org_a, vcf_root, tmp_path, monkeypatch, output_root
):
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    good = Path(kim.vcf).read_text()
    path = put_vcf(vcf_root, org_a, None, text=good.replace("\t1000\t", "\tONE-THOUSAND\t"))
    sub_id = submit(api(org_a["org_id"], KEY_A), org_a, path)
    assert process(worker, store, sub_id).status == "failed"
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED
    Path(path).write_text(good, encoding="utf-8")  # the faulty VCF is replaced by the correct one
    assert store.requeue(sub_id) is True
    done = process(worker, store, sub_id)
    assert done.status == "complete", done.error_message
    assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
    ((_r, _s, _i, document, _p, recorded_hash),) = persisted(clinical_conn, org_a["org_id"])
    assert recorded_hash == sha256(path) and (json.loads(document) if isinstance(document, str) else document)["variant_count"] == 1


# ═══ (6) multi-tenant isolation and (7) audit ═══

NOT_FOUND = {"detail": "Not found."}


@pytest.fixture
def two_tenants(api, worker, store, dao, clinical_conn, service, org_a, org_b, vcf_root, tmp_path, monkeypatch):
    """Tenant A has a persisted pipeline result (a draft report); tenant B has its own order and sample and no result."""
    kim = kim_run(tmp_path / "run", org_a["sample_id"], monkeypatch)
    sub_id = submit(api(org_a["org_id"], KEY_A), org_a, put_vcf(vcf_root, org_a, kim.vcf), qc_metrics=kim.sidecar)
    assert process(worker, store, sub_id).status == "complete"
    ((report_id, _s, interpretation_id, _d, _p, _h2),) = persisted(clinical_conn, org_a["org_id"])
    for org in (org_a, org_b):
        grant_interpreter(clinical_conn, org)
    with clinical_conn.cursor() as cur:
        cur.execute("SELECT patient_id FROM orders WHERE order_id = %s", (org_a["order_id"],))
        a_patient = cur.fetchone()[0]
    clinical_conn.commit()
    return {
        "report": str(report_id),
        "interpretation": str(interpretation_id),
        "a_patient": str(a_patient),
        "a": login_cookie(service, org_a, "a"),
        "b": login_cookie(service, org_b, "b"),
    }


def test_tenant_b_cannot_read_tenant_as_persisted_result_and_the_answer_is_the_same_404_as_for_nothing(
    service, org_a, org_b, two_tenants
):
    t = two_tenants
    unknown = str(uuid.uuid4())
    for suffix in ("", "/revision", "/signoff-state"):
        mine = service.get(f"/review/reports/{t['report']}{suffix}", cookies=t["a"])
        assert mine.status_code == 200, (suffix, mine.text)
        foreign = service.get(f"/review/reports/{t['report']}{suffix}", cookies=t["b"])
        absent = service.get(f"/review/reports/{unknown}{suffix}", cookies=t["b"])
        assert foreign.status_code == absent.status_code == 404, suffix
        assert foreign.content == absent.content and foreign.json() == NOT_FOUND, suffix  # unchanged: no oracle
    for suffix in ("/final-report-record", "/review-history", "/disagreements"):
        foreign = service.get(f"/review/reports/{t['report']}{suffix}", cookies=t["b"])
        assert foreign.status_code in (403, 404), (suffix, foreign.status_code)
        assert t["interpretation"] not in foreign.text and "SIMULATED-ENGINE" not in foreign.text


def test_tenant_b_cannot_read_tenant_as_records_and_the_audit_log_records_denied(
    service, clinical_conn, org_a, org_b, two_tenants
):
    t = two_tenants
    reads = [
        (f"/clinic/patients/{t['a_patient']}", "staff_patient_read", t["a_patient"]),
        (f"/clinic/orders/{org_a['order_id']}", "staff_order_read", str(org_a["order_id"])),
        (f"/lab/samples/{org_a['sample_id']}", "staff_sample_read", str(org_a["sample_id"])),
    ]
    for path, action, supplied in reads:
        mine = service.get(path, cookies=t["a"])
        assert mine.status_code == 200, path
        foreign = service.get(path, cookies=t["b"])
        absent = service.get(path.replace(supplied, str(uuid.uuid4())), cookies=t["b"])
        assert foreign.status_code == absent.status_code == 404 and foreign.json() == NOT_FOUND == absent.json(), path
        rows = [r for r in audit_rows(clinical_conn) if r[0] == action]
        by_org = {}
        for r in rows:
            by_org.setdefault(r[5], []).append(r)
        assert [r[1] for r in by_org[org_a["org_id"]]] == ["success"], action  # A's own read: success
        denied = by_org[org_b["org_id"]]
        assert [r[1] for r in denied] == ["denied", "denied"], action  # B's foreign + absent lookups: denied
        assert denied[0][3] == supplied  # the id B itself supplied
        assert denied[0][4] == "{}"  # no details
        assert denied[0][5] == org_b["org_id"] and denied[0][5] != org_a["org_id"]  # filed under B, never under A


def test_audit_has_no_foreign_data_and_no_phi_and_pipeline_writes_are_recorded_as_success(
    service, clinical_conn, org_a, org_b, two_tenants
):
    t = two_tenants
    for path in (f"/clinic/patients/{t['a_patient']}", f"/clinic/orders/{org_a['order_id']}", f"/lab/samples/{org_a['sample_id']}"):
        service.get(path, cookies=t["b"])  # B probes A
        service.get(path, cookies=t["a"])
    rows = audit_rows(clinical_conn)
    dump_by_org = {
        org["org_id"]: json.dumps([r for r in rows if r[5] == org["org_id"]], default=str) for org in (org_a, org_b)
    }
    # B's rows never carry A's data; the only A identifiers in B's rows are ids B itself supplied
    for secret in ("Test Patient", "Test indication", "1990-01-01", "chr17", "SIMULATED-ENGINE", str(org_a["org_id"])):
        assert secret not in dump_by_org[org_b["org_id"]], secret
    # nobody's audit row holds PHI, genomic content or the VCF text
    for dump in dump_by_org.values():
        for secret in ("Test Patient", "Test indication", "1990-01-01", "chr17", "SIMULATED-ENGINE", "ONE-THOUSAND", PASSWORD):
            assert secret not in dump, secret
    # A's pipeline writes are in A's own trail, as the system principal, outcome success
    written = {r[0]: r for r in rows if r[0] in ("sequencing_run_created", "vcf_created", "interpretation_created")}
    assert set(written) == {"sequencing_run_created", "vcf_created", "interpretation_created"}
    assert {r[1] for r in written.values()} == {"success"} and {r[5] for r in written.values()} == {org_a["org_id"]}
    # RRA-01 (owner decision, replaces the former "a report read is not audited"): report reads ARE audited. B's cross-tenant probe of A's
    # report leaves `denied` rows under B (the id B supplied, no details) and never a `success` row; A's own read is `success` under A.
    before = len(audit_rows(clinical_conn))
    for suffix in ("", "/revision", "/signoff-state"):
        service.get(f"/review/reports/{t['report']}{suffix}", cookies=t["b"])  # B probes A's report
        service.get(f"/review/reports/{t['report']}{suffix}", cookies=t["a"])  # A reads its own
    actions = {"report_status_read", "report_revision_read", "signoff_state_read"}
    new = [r for r in audit_rows(clinical_conn)[before:] if r[0] in actions]
    by_org = {org["org_id"]: [r for r in new if r[5] == org["org_id"]] for org in (org_a, org_b)}
    assert [r[1] for r in by_org[org_b["org_id"]]] == ["denied"] * 3
    assert {r[3] for r in by_org[org_b["org_id"]]} == {t["report"]} and {r[4] for r in by_org[org_b["org_id"]]} == {"{}"}
    assert [r[1] for r in by_org[org_a["org_id"]]] == ["success"] * 3
    dump = json.dumps(new, default=str)
    for secret in (t["interpretation"], "SIMULATED-ENGINE", "chr17", "Test Patient"):
        assert secret not in dump, secret
