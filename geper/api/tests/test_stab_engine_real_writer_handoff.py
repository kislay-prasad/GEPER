"""
TST-N10: the worker-to-engine DOCUMENT CONTRACT, checked on every CI run without the real engine.

The opt-in `test_processing_real_engine.py` (marked `live_network`, deselected by `pytest.ini`, Python 3.11 to 3.12 only, takes
minutes, calls Ensembl / NCBI / ClinVar) is the only test that has the real `geper/main.py` produce the document the worker
hands to the clinical record. Everything else feeds the worker a stand-in document built by `standin_engine.py`'s own dict.

This module closes the gap that matters for the CONTRACT (not for the science):

  * the stand-in engine is started in `real_writer` mode, so the document it leaves in `--output-dir` is written by the REAL
    writer, `report/json_builder.py::JSONResultBuilder.write` (the code the orchestrator uses for `geper_results.json`);
  * that document goes through the worker's real subprocess path, its real output validation and the real PostgreSQL link,
    and the test makes the SAME assertions the opt-in real-engine test makes: the draft report is attached to the right
    sample and order, the stored `run_document` passes `validate_engine_output`, `run_complete` is true, `variant_count`
    equals the variants listed, the document is an unreviewed draft, it names the code that produced it, one row exists in
    each clinical table, and the attempt record is written;
  * the writer's own mid-run checkpoint (`run_complete` unset) is refused by the worker and records nothing.

WHAT THIS DOES NOT SHOW (still the opt-in test, and still FIXED BUT NOT VERIFIED for the whole engine): that the real
`geper/main.py` accepts the worker's command line and runs to completion; the stand-in builds its parser from the real CLI's
syntax tree (`test_processing_handoff_contract.py`), which covers the flags, not the run. Nothing here says anything about the
interpretation's accuracy.
"""

from __future__ import annotations

import json

from api.submission_worker import validate_engine_output
from api.tests import test_processing_handoff as _h

api = _h.api
dao = _h.dao
store = _h.store
store_path = _h.store_path
output_root = _h.output_root
engine = _h.engine
worker = _h.worker
org_a = _h.org_a
vcf_path = _h.vcf_path
_cleanup_overrides = _h._cleanup_overrides
KEY_A = _h.KEY_A
NOTHING_RECORDED = _h.NOTHING_RECORDED
clinical_counts = _h.clinical_counts
process = _h.process
q = _h.q
submit = _h.submit


def _recorded_chain(conn, org_id):
    return q(
        conn,
        "SELECT i.run_document, r.state, s.sample_id, o.order_id FROM reports r "
        "JOIN interpretations i ON i.org_id = r.org_id AND i.id = r.interpretation_id "
        "JOIN vcfs v ON v.org_id = i.org_id AND v.id = i.vcf_id "
        "JOIN sequencing_runs sr ON sr.org_id = v.org_id AND sr.id = v.sequencing_run_id "
        "JOIN samples s ON s.org_id = sr.org_id AND s.sample_id = sr.sample_id "
        "JOIN orders o ON o.org_id = s.org_id AND o.order_id = s.order_id "
        "WHERE r.org_id = %s",
        (org_id,),
    )


def test_a_document_written_by_the_real_writer_becomes_a_correctly_linked_draft_report(
    api, worker, store, clinical_conn, org_a, vcf_path, engine, output_root
):
    engine.mode("real_writer")
    sub_id = submit(api(org_a["org_id"], KEY_A), org_a, vcf_path)

    done = process(worker, store, sub_id)
    assert done.status == "complete", done.error_message

    ((document, report_state, sample_id, order_id),) = _recorded_chain(clinical_conn, org_a["org_id"])
    document = json.loads(document) if isinstance(document, str) else document
    # the same assertions as test_processing_real_engine.py::test_the_real_engine_turns_a_qc_passed_sample_into_a_draft_report
    assert report_state == "draft" and (sample_id, order_id) == (org_a["sample_id"], org_a["order_id"])
    assert validate_engine_output(document, str(vcf_path)) == []
    assert document["run_complete"] is True and document["variant_count"] == len(document["variants"]) >= 1
    assert document["review_status"] == "draft" and document["reviewed_by"] is None
    assert document.get("geper_version") or document.get("code_version")  # the run records which code produced it
    assert clinical_counts(clinical_conn, org_a["org_id"]) == {k: 1 for k in NOTHING_RECORDED}
    attempt = json.loads((output_root / sub_id / "attempt.json").read_text(encoding="utf-8"))
    assert attempt["attempt"] == 1 and attempt["submission_id"] == sub_id
    # and it really was the real writer: its provenance keys are present, which the stand-in's own dict never carries
    assert document["code_version"] == "standin-real-writer"
    assert "input_vcf_absolute_path" in document and "review_status" in document
    assert "standin" not in document, "the stand-in's own document builder was used, not the real writer"


def test_the_real_writers_mid_run_checkpoint_is_refused_and_records_nothing(
    api, worker, store, clinical_conn, org_a, vcf_path, engine
):
    engine.mode("real_writer_checkpoint")
    done = process(worker, store, submit(api(org_a["org_id"], KEY_A), org_a, vcf_path))
    assert done.status == "failed", "a checkpoint written by the real writer must not be taken for a finished run"
    assert "run_incomplete" in (done.error_message or "") or "incomplete" in (done.error_message or "").lower()
    assert clinical_counts(clinical_conn, org_a["org_id"]) == NOTHING_RECORDED


def test_the_real_writer_document_has_every_key_the_stand_in_success_document_has(tmp_path):
    """The two documents the worker is tested with cannot drift: whatever the stand-in's success mode writes, the real writer
    writes too (the reverse is not required: the real document is larger)."""
    import subprocess
    import sys

    from api.tests import standin_engine

    vcf = tmp_path / "sample.vcf"
    vcf.write_text(
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n17\t43093449\t.\tG\tA\t60\tPASS\t.\tGT\t0/1\n",
        encoding="utf-8",
    )
    documents = {}
    for mode in ("success", "real_writer"):
        out = tmp_path / mode
        env = {"STANDIN_MODE": mode, "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run(
            [
                sys.executable,
                str(standin_engine.__file__),
                "--vcf",
                str(vcf),
                "--output-dir",
                str(out),
                "--assembly",
                "GRCh38",
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        assert done.returncode == 0, done.stderr
        documents[mode] = json.loads((out / "geper_results.json").read_text(encoding="utf-8"))
    missing = set(documents["success"]) - set(documents["real_writer"]) - {"standin"}
    assert not missing, f"the stand-in writes keys the real writer does not: {sorted(missing)}"
