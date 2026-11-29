"""
Overnight sprint, founder decisions DATA-01, DATA-02 and DATA-04 (see GEPER_DECISION_RECONCILIATION.md).

  DATA-01  a patient born on 29 FEBRUARY goes to MANUAL REVIEW until Clinical and Legal/Privacy approve an age policy. The
           case is stopped before the engine runs and the resulting exception is NOT retried automatically.
  DATA-02  the INTERPRETER role prepares interpretations, reports and re-analyses; Approver stays separate (two-person rule).
  DATA-04  the consent check of an order follows Policy C: the order's own consent AND the patient's latest consent for the
           scope must both be present and not withdrawn.

Real database, real roles: nothing here is mocked.
"""

import datetime
import uuid

import pytest

from clinical.data_access import AuthorizationError
from clinical.models.exception import (
    REASON_CODE_TO_CATEGORY,
    REASON_CODE_TO_OWNER,
    ExceptionCategory,
)
from clinical.retention import ManualReviewRequiredError, is_minor_at
from clinical.tests.test_phase_5d_orchestration import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    patient_and_order,
    sample_with_qc,
    session_admin,
    test_catalogue,
)

VCF = (
    "##fileformat=VCFv4.2\n##assembly=GRCh38\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tsample1\n"
    "chr1\t1000\t.\tA\tT\t30\tPASS\t.\tGT\t0/1\n"
)


def _vcf(tmp_path, sample="sample1"):
    path = tmp_path / "t.vcf"
    path.write_text(VCF.replace("sample1", str(sample)))
    return str(path)


def _only_roles(dao, session_admin, email, *roles):
    uid = dao.create_user(session_admin.org_id, email, "password")
    for role in roles:
        if role == "Administrator":
            # WP9 (founder decision 2026-11-29): an Administrator grant needs a fresh second-factor confirmation, which this fixture has no factor for: the SETUP
            # row is written by the owner connection (as the neighbouring fixtures and `onb_dao_support.Env.user` do). The test asserts the INTERPRETER gate.
            import os

            import psycopg

            with psycopg.connect(os.environ["CLINICAL_TEST_DSN"], autocommit=True, connect_timeout=10) as owner:
                owner.execute(
                    "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at) VALUES (%s, %s, 'Administrator', %s, now())",
                    (uid, session_admin.org_id, uid),
                )
            continue
        dao.assign_role(session_admin, uid, role, basis="licence #B-002" if role == "Approver" else None)
    return dao.login(email, session_admin.org_id, "password")


def _order_for(dao, session_admin, test_catalogue, dob, label):
    patient_id = dao.create_patient(session_admin, f"Patient {label}", dob, "F")
    consent_id = dao.record_consent(session_admin, patient_id, "testing")
    order_id = dao.create_order(
        session_admin,
        patient_id=patient_id,
        test_id=test_catalogue,
        required_scope="testing",
        consent_id=consent_id,
        priority="routine",
        clinical_indication="indication",
    )
    dao.place_order(session_admin, order_id)
    sample_id = dao.receive_sample(session_admin, order_id, "blood")
    dao.record_qc(session_admin, sample_id, "passed")
    return patient_id, order_id, sample_id, consent_id


# ── DATA-01 ──


def test_a_patient_born_on_29_february_is_stopped_for_manual_review_before_any_run(
    dao, session_admin, test_catalogue, tmp_path
):
    patient_id, order_id, sample_id, _ = _order_for(
        dao, session_admin, test_catalogue, datetime.date(1992, 2, 29), "leap"
    )
    ok, exc_id = dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, _vcf(tmp_path), "GRCh38", "testing", "system"
    )
    assert ok is False and exc_id is not None
    (exc,) = dao.get_exceptions_for_order(session_admin, order_id)
    assert exc.reason_code == "manual_review_required"
    assert exc.category == ExceptionCategory.PRECONDITION_FAILURE.value
    assert exc.owner == REASON_CODE_TO_OWNER["manual_review_required"] == "lab_operator"


def test_the_same_chain_for_a_28_february_birth_date_passes_so_the_stop_is_the_date_and_nothing_else(
    dao, session_admin, test_catalogue, tmp_path
):
    patient_id, order_id, sample_id, _ = _order_for(
        dao, session_admin, test_catalogue, datetime.date(1992, 2, 28), "normal"
    )
    ok, exc_id = dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, _vcf(tmp_path, sample_id), "GRCh38", "testing", "system"  # D-02
    )
    assert (ok, exc_id) == (True, None)


def test_a_manual_review_exception_is_never_retried_by_the_retry_scheduler(
    dao, conn, session_admin, org_a, test_catalogue, tmp_path
):
    """Forced into the past, the exception still receives no attempt: the scheduler only picks up the transient category, and
    nothing about a birth date can change by waiting."""
    patient_id, order_id, sample_id, _ = _order_for(
        dao, session_admin, test_catalogue, datetime.date(1996, 2, 29), "retry"
    )
    _, exc_id = dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, _vcf(tmp_path), "GRCh38", "testing", "system"
    )
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE exceptions SET next_retry_at = now() - interval '1 hour' WHERE id = %s",
            (exc_id,),
        )
    conn.commit()
    queued = []

    class _Store:
        def __getattr__(self, name):  # any store call would be a retry
            queued.append(name)
            raise AssertionError(f"the retry scheduler touched the submission store ({name})")

    dao.retry_scheduler(dao._create_system_session(org_a), _Store())
    assert queued == []
    with conn.cursor() as cur:
        cur.execute("SELECT attempt_count, status FROM exceptions WHERE id = %s", (exc_id,))
        assert cur.fetchone() == (0, "open")
    conn.commit()
    assert REASON_CODE_TO_CATEGORY["manual_review_required"] != ExceptionCategory.TRANSIENT_SUBMISSION_FAILURE


def test_age_arithmetic_refuses_29_february_loudly_instead_of_guessing_and_other_dates_still_work():
    with pytest.raises(ManualReviewRequiredError):
        is_minor_at(datetime.date(2000, 2, 29), datetime.date(2020, 1, 1))
    assert is_minor_at(datetime.date(2000, 2, 28), datetime.date(2020, 1, 1)) is False
    assert issubclass(ManualReviewRequiredError, ValueError)  # callers that caught ValueError before still stop


# ── DATA-02 ──


@pytest.mark.parametrize("roles", [("Orderer",), ("Lab technician",), ("Administrator",), ("Approver",), ("Auditor",)])
def test_only_the_interpreter_role_may_create_interpretations_reports_and_reanalyses(dao, session_admin, roles):
    # session_admin from the shared fixture holds Administrator, Orderer and Lab technician -- and NOT Interpreter.
    person = _only_roles(dao, session_admin, f"{roles[0].replace(' ', '').lower()}@org-a.test", *roles)
    nil = uuid.uuid4()
    with pytest.raises(AuthorizationError, match="Interpreter"):
        dao.create_interpretation(person, nil, {}, "S")
    with pytest.raises(AuthorizationError, match="Interpreter"):
        dao.create_report(person, nil)
    with pytest.raises(AuthorizationError, match="Interpreter"):
        dao.create_reanalysis(person, nil, nil, {})


def test_the_interpreter_passes_the_gate_and_reaches_the_ordinary_not_found_check(dao, session_admin):
    from clinical.data_access import NotFoundError

    interpreter = _only_roles(dao, session_admin, "interp@org-a.test", "Interpreter")
    with pytest.raises((NotFoundError, ValueError)):
        dao.create_report(interpreter, uuid.uuid4())


def test_a_refused_creation_writes_nothing(dao, conn, session_admin):
    person = _only_roles(dao, session_admin, "orderer-only@org-a.test", "Orderer")
    with pytest.raises(AuthorizationError):
        dao.create_report(person, uuid.uuid4())
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM reports")
        assert cur.fetchone()[0] == 0
    conn.commit()


# ── DATA-04 ──


def test_policy_c_a_newer_consent_cannot_revive_an_order_whose_own_consent_was_withdrawn(
    dao, session_admin, test_catalogue, tmp_path
):
    patient_id, order_id, sample_id, own_consent = _order_for(
        dao, session_admin, test_catalogue, datetime.date(1990, 5, 5), "pc"
    )
    assert dao.get_order_consent_state(session_admin, order_id) == "consent_ok"
    newer = dao.record_consent(session_admin, patient_id, "testing")  # the patient's LATEST consent for the scope
    assert newer != own_consent
    dao.withdraw_consent(session_admin, own_consent)  # the consent THIS order was placed under
    # a per-patient "latest consent" read says ok (the old, order-independent behaviour) ...
    assert dao.check_consent(session_admin, patient_id, "testing") == "consent_ok"
    # ... Policy C does not: the order's own consent is withdrawn
    assert dao.get_order_consent_state(session_admin, order_id) == "consent_withdrawn"
    ok, exc_id = dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, _vcf(tmp_path), "GRCh38", "testing", "system"
    )
    assert ok is False and exc_id is not None
    assert [e.reason_code for e in dao.get_exceptions_for_order(session_admin, order_id)] == ["consent_withdrawn"]


def test_policy_c_withdrawing_the_latest_consent_stops_the_order_whatever_the_order_says(
    dao, session_admin, test_catalogue
):
    patient_id, order_id, _, _ = _order_for(dao, session_admin, test_catalogue, datetime.date(1990, 6, 6), "pc2")
    newer = dao.record_consent(session_admin, patient_id, "testing")
    assert dao.get_order_consent_state(session_admin, order_id) == "consent_ok"
    dao.withdraw_consent(session_admin, newer)
    assert dao.get_order_consent_state(session_admin, order_id) == "consent_withdrawn"


def test_the_order_consent_state_of_an_unknown_or_foreign_order_is_none_and_never_ok(dao, session_admin):
    assert dao.get_order_consent_state(session_admin, uuid.uuid4()) is None


def test_validate_order_still_honours_the_scope_the_caller_names(dao, session_admin, test_catalogue, tmp_path):
    patient_id, order_id, sample_id, _ = _order_for(
        dao, session_admin, test_catalogue, datetime.date(1990, 7, 7), "scope"
    )
    ok, _ = dao.validate_order_for_submission(
        session_admin, order_id, patient_id, sample_id, _vcf(tmp_path), "GRCh38", "no_such_scope", "system"
    )
    assert ok is False
    assert [e.reason_code for e in dao.get_exceptions_for_order(session_admin, order_id)] == ["consent_missing"]


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
