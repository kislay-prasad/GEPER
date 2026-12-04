"""
Zero-variant preflight (owner decision): `validate_order_for_submission` lets a valid zero-record VCF through ONLY when the
caller attests that QC is resolved and the variant caller's completion is attested (`zero_variant_pathway_permitted`), and
only for a VCF proven intact and well formed by `validate_vcf_zero_records_wellformed`. The default (no new arguments) is the
earlier behaviour: a zero-record VCF raises `vcf_no_variants`. A `blocked` QC gate (a measurement contradicts the LIMS
`passed`) raises the existing `qc_failed` code for every VCF.
"""

import gzip

import pytest

from clinical.tests import test_phase_5d_orchestration as _base

# fixtures shared with the Phase 5d orchestration tests
conn = _base.conn
dao = _base.dao
org_a = _base.org_a
session_admin = _base.session_admin
test_catalogue = _base.test_catalogue
patient_and_order = _base.patient_and_order
sample_with_qc = _base.sample_with_qc

HEADER = "##fileformat=VCFv4.2\n##assembly=GRCh38\n"
RECORD = "chr1\t1000\t.\tA\tT\t30\tPASS\t.\tGT\t0/1\n"


def _columns(sample):
    return f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"


def _truncated_gzip(path, sample):
    body = (
        HEADER + "".join(f"##contig=<ID=c{n},length={n * 7919}>\n" for n in range(4000)) + _columns(sample)
    ).encode()
    blob = gzip.compress(body)
    path.write_bytes(blob[: int(len(blob) * 0.6)])
    return path


# ── the strict validator ─────────────────────────────────────────────────────────────────────────────────────────────


def test_strict_validator_zero_records(dao, tmp_path):
    f = tmp_path / "z.vcf"
    f.write_text(HEADER + _columns("s"))
    assert dao.validate_vcf_zero_records_wellformed(str(f)) == "zero_records_wellformed"


def test_strict_validator_zero_records_gzip(dao, tmp_path):
    f = tmp_path / "z.vcf.gz"
    f.write_bytes(gzip.compress((HEADER + _columns("s")).encode()))
    assert dao.validate_vcf_zero_records_wellformed(str(f)) == "zero_records_wellformed"


def test_strict_validator_has_records(dao, tmp_path):
    f = tmp_path / "v.vcf"
    f.write_text(HEADER + _columns("s") + RECORD)
    assert dao.validate_vcf_zero_records_wellformed(str(f)) == "vcf_has_records"


def test_strict_validator_headerless(dao, tmp_path):
    f = tmp_path / "h.vcf"
    f.write_text(HEADER)
    assert dao.validate_vcf_zero_records_wellformed(str(f)) == "vcf_header_missing"


def test_strict_validator_truncated_gzip_is_unreadable_not_zero(dao, tmp_path):
    f = _truncated_gzip(tmp_path / "t.vcf.gz", "s")
    assert dao.validate_vcf_zero_records_wellformed(str(f)) == "vcf_unreadable"
    # the lenient legacy check cannot tell: that is exactly why the new one exists
    assert dao.validate_vcf_variant_count(str(f)) == "vcf_no_variants"


def test_strict_validator_missing_file_is_unreadable(dao, tmp_path):
    assert dao.validate_vcf_zero_records_wellformed(str(tmp_path / "nope.vcf")) == "vcf_unreadable"


# ── step 9 / step 4b through the orchestration layer ─────────────────────────────────────────────────────────────────


@pytest.fixture
def ids(patient_and_order, sample_with_qc):
    patient_id, order_id = patient_and_order
    return patient_id, order_id, sample_with_qc


def _call(dao, session_admin, ids, path, **kw):
    patient_id, order_id, sample_id = ids
    return dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, str(path), "GRCh38", "testing", "system", **kw
    )


def _exception(dao, session_admin, exc_id):
    return dao.get_exception_by_id(session_admin, exc_id)


def _zero(tmp_path, ids):
    f = tmp_path / "zero.vcf"
    f.write_text(HEADER + _columns(ids[2]))
    return f


def test_default_call_still_refuses_a_zero_record_vcf(dao, session_admin, ids, tmp_path):
    ok, exc = _call(dao, session_admin, ids, _zero(tmp_path, ids))
    assert ok is False and _exception(dao, session_admin, exc).reason_code == "vcf_no_variants"


def test_permitted_zero_record_vcf_passes_every_check(dao, session_admin, ids, tmp_path):
    ok, exc = _call(dao, session_admin, ids, _zero(tmp_path, ids), zero_variant_pathway_permitted=True)
    assert (ok, exc) == (True, None)


def test_not_permitted_keeps_the_exception_and_names_the_reasons(dao, session_admin, ids, tmp_path):
    ok, exc = _call(
        dao,
        session_admin,
        ids,
        _zero(tmp_path, ids),
        zero_variant_pathway_permitted=False,
        zero_variant_blocked_reasons=["variant_caller_completion_not_attested"],
    )
    assert ok is False
    recorded = _exception(dao, session_admin, exc)
    assert recorded.reason_code == "vcf_no_variants"
    assert "variant_caller_completion_not_attested" in (recorded.error_message or "")


def test_permission_does_not_rescue_a_wrong_sample_column(dao, session_admin, ids, tmp_path):
    f = tmp_path / "w.vcf"
    f.write_text(HEADER + _columns("00000000-0000-4000-8000-000000000009"))
    ok, exc = _call(dao, session_admin, ids, f, zero_variant_pathway_permitted=True)
    assert ok is False and _exception(dao, session_admin, exc).reason_code == "vcf_sample_mismatch"


def test_permission_does_not_rescue_a_headerless_file(dao, session_admin, ids, tmp_path):
    f = tmp_path / "h.vcf"
    f.write_text(HEADER)
    ok, exc = _call(dao, session_admin, ids, f, zero_variant_pathway_permitted=True)
    assert ok is False and _exception(dao, session_admin, exc).reason_code != "vcf_no_variants"


def test_permission_does_not_rescue_a_truncated_gzip(dao, session_admin, ids, tmp_path):
    f = _truncated_gzip(tmp_path / "t.vcf.gz", ids[2])
    ok, exc = _call(dao, session_admin, ids, f, zero_variant_pathway_permitted=True)
    assert ok is False and _exception(dao, session_admin, exc).reason_code == "vcf_unreadable"


def test_variants_are_unaffected_by_the_permission(dao, session_admin, ids, tmp_path):
    f = tmp_path / "v.vcf"
    f.write_text(HEADER + _columns(ids[2]) + RECORD)
    assert _call(dao, session_admin, ids, f) == (True, None)
    assert _call(dao, session_admin, ids, f, zero_variant_pathway_permitted=True) == (True, None)


@pytest.mark.parametrize("gate_state", ["resolved", "unresolved", None])
def test_only_a_blocked_gate_blocks(dao, session_admin, ids, tmp_path, gate_state):
    f = tmp_path / "v.vcf"
    f.write_text(HEADER + _columns(ids[2]) + RECORD)
    gate = None if gate_state is None else {"state": gate_state, "reasons": []}
    assert _call(dao, session_admin, ids, f, qc_gate=gate) == (True, None)


def test_a_blocked_gate_contradicting_lims_passed_raises_the_existing_qc_failed_code(dao, session_admin, ids, tmp_path):
    f = tmp_path / "v.vcf"
    f.write_text(HEADER + _columns(ids[2]) + RECORD)
    gate = {
        "state": "blocked",
        "reasons": ["lims_passed_contradicted_by_measurement", "qc_metric_below_threshold:q30_score"],
    }
    ok, exc = _call(dao, session_admin, ids, f, qc_gate=gate)
    assert ok is False
    recorded = _exception(dao, session_admin, exc)
    assert recorded.reason_code == "qc_failed" and "q30_score" in (recorded.error_message or "")
