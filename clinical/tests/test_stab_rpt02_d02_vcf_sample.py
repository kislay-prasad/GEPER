"""
D-02 (founder decision, already given): the VCF's sample column MUST EQUAL the platform-controlled sample UUID, and multi-sample VCFs
are rejected. Enforced where a submission is validated (`validate_order_for_submission`, step 8), so a mismatching or multi-sample VCF
never reaches the engine, and the order carries an exception with a precise reason code instead of a silently wrong report.

Why it matters for RPT-02: the report's printed "Sample ID" comes from the VCF header. With D-02 enforced at submission, that value
IS the platform sample UUID, so the VCF-derived and the platform-controlled identifiers cannot disagree on a submitted run.
"""

import gzip
import uuid

import pytest

from clinical.models.exception import ExceptionCategory, ExceptionReasonCode
from clinical.tests.test_phase_5d_orchestration import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    patient_and_order,
    sample_with_qc,
    session_admin,
    test_catalogue,
)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

HEADER = "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT"
RECORD = "chr1\t1000\t.\tA\tT\t30\tPASS\t.\tGT"


def _vcf(tmp_path, *samples, name="d02.vcf", gz=False):
    columns = "".join(f"\t{s}" for s in samples)
    genotypes = "".join("\t0/1" for _ in samples)
    text = f"##fileformat=VCFv4.2\n##assembly=GRCh38\n{HEADER}{columns}\n{RECORD}{genotypes}\n"
    path = tmp_path / (name + (".gz" if gz else ""))
    if gz:
        with gzip.open(path, "wt") as fh:
            fh.write(text)
    else:
        path.write_text(text)
    return str(path)


class TestTheColumnCheck:
    def test_exactly_one_column_equal_to_the_platform_uuid_passes(self, dao, tmp_path):
        sample = uuid.uuid4()
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, sample), sample) == "sample_column_ok"

    def test_case_and_surrounding_whitespace_in_the_header_are_not_a_difference(self, dao, tmp_path):
        sample = uuid.uuid4()
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, f" {str(sample).upper()} "), sample) == "sample_column_ok"

    def test_a_gzipped_vcf_is_checked_the_same_way(self, dao, tmp_path):
        sample = uuid.uuid4()
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, sample, gz=True), sample) == "sample_column_ok"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, uuid.uuid4(), gz=True, name="x.vcf"), sample) == (
            "vcf_sample_mismatch"
        )

    @pytest.mark.parametrize("name", ["sample1", "SAMPLE01", "", "not-a-uuid", "12345", str(uuid.uuid4())])
    def test_any_other_single_column_is_a_mismatch(self, dao, tmp_path, name):
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, name), uuid.uuid4()) == "vcf_sample_mismatch"

    def test_two_or_more_columns_are_rejected_even_when_one_of_them_is_the_platform_uuid(self, dao, tmp_path):
        sample = uuid.uuid4()
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, sample, uuid.uuid4()), sample) == "vcf_multi_sample"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, sample, sample), sample) == "vcf_multi_sample"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, "a", "b", "c"), sample) == "vcf_multi_sample"

    def test_no_sample_column_is_still_missing(self, dao, tmp_path):
        assert dao.validate_vcf_sample_column(_vcf(tmp_path), uuid.uuid4()) == "vcf_sample_column_missing"

    def test_an_unreadable_file_is_missing_not_ok(self, dao, tmp_path):
        assert dao.validate_vcf_sample_column(str(tmp_path / "absent.vcf"), uuid.uuid4()) == "vcf_sample_column_missing"

    def test_without_a_platform_sample_the_original_contract_is_unchanged(self, dao, tmp_path):
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, "sample1")) == "sample_column_ok"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, "a", "b")) == "sample_column_ok"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path)) == "vcf_sample_column_missing"


class TestTheSubmissionPath:
    def _validate(self, dao, session_admin, patient_and_order, sample_with_qc, vcf):
        patient_id, order_id = patient_and_order
        return order_id, dao.validate_order_for_submission(
            session_admin, order_id, patient_id, sample_with_qc, vcf, "GRCh38", "testing", "system"
        )

    def test_the_platform_uuid_column_is_accepted(
        self, dao, session_admin, patient_and_order, sample_with_qc, tmp_path
    ):
        _, (passed, exception_id) = self._validate(
            dao, session_admin, patient_and_order, sample_with_qc, _vcf(tmp_path, sample_with_qc)
        )
        assert (passed, exception_id) == (True, None)

    @pytest.mark.parametrize(
        "columns,reason",
        [
            (("sample1",), ExceptionReasonCode.VCF_SAMPLE_MISMATCH),
            (("a", "b"), ExceptionReasonCode.VCF_MULTI_SAMPLE),
        ],
    )
    def test_a_mismatching_or_multi_sample_vcf_is_refused_with_an_exception_the_lab_operator_owns(
        self, dao, session_admin, patient_and_order, sample_with_qc, tmp_path, columns, reason
    ):
        order_id, (passed, exception_id) = self._validate(
            dao, session_admin, patient_and_order, sample_with_qc, _vcf(tmp_path, *columns)
        )
        assert passed is False and exception_id is not None
        (exception,) = dao.get_exceptions_for_order(session_admin, order_id)
        assert exception.reason_code == reason.value
        assert exception.category == ExceptionCategory.VALIDATION_FAILURE.value
        assert exception.owner == "lab_operator"

    def test_a_multi_sample_vcf_that_contains_the_platform_uuid_is_still_refused(
        self, dao, session_admin, patient_and_order, sample_with_qc, tmp_path
    ):
        order_id, (passed, _) = self._validate(
            dao, session_admin, patient_and_order, sample_with_qc, _vcf(tmp_path, sample_with_qc, uuid.uuid4())
        )
        assert passed is False
        (exception,) = dao.get_exceptions_for_order(session_admin, order_id)
        assert exception.reason_code == ExceptionReasonCode.VCF_MULTI_SAMPLE.value


class TestSecurityReviewEdgeCases:
    """Found in the closure security review: forms of the UUID that compare equal, and a header shape that must fail closed."""

    @pytest.mark.parametrize(
        "render",
        [lambda u: "{" + str(u) + "}", lambda u: u.hex, lambda u: "urn:uuid:" + str(u), lambda u: str(u).upper()],
    )
    def test_every_textual_form_of_the_same_uuid_is_accepted_and_only_the_same_uuid(self, dao, tmp_path, render):
        sample = uuid.uuid4()
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, render(sample)), sample) == "sample_column_ok"
        assert dao.validate_vcf_sample_column(_vcf(tmp_path, render(uuid.uuid4())), sample) == "vcf_sample_mismatch"

    def test_a_trailing_tab_in_the_header_adds_an_empty_column_and_is_refused(self, dao, tmp_path):
        sample = uuid.uuid4()
        path = tmp_path / "tab.vcf"
        path.write_text(f"##fileformat=VCFv4.2\n{HEADER}\t{sample}\t\n{RECORD}\t0/1\n")
        assert dao.validate_vcf_sample_column(str(path), sample) == "vcf_multi_sample"

    def test_only_the_first_chrom_line_decides(self, dao, tmp_path):
        sample = uuid.uuid4()
        path = tmp_path / "two.vcf"
        path.write_text(f"{HEADER}\t{uuid.uuid4()}\n{HEADER}\t{sample}\n{RECORD}\t0/1\n")
        assert dao.validate_vcf_sample_column(str(path), sample) == "vcf_sample_mismatch"
