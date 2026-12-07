"""
Synthetic data can never be approved for, or released to, a real patient; real approval needs verified records.

Provenance records (clinical/data_provenance.py) and environment separation (clinical/deployment_environment.py). Every name
used here is deliberately REALISTIC where it matters: nothing in these tests relies on a record's text saying it is a sample.
"""

import os
import subprocess  # noqa: S404 -- starts this repository's own application, to see it refuse
import sys

import psycopg
import pytest
from psycopg import sql

from clinical import data_provenance, deployment_environment
from clinical.app import _probe_database
from clinical.tests.test_closure_data16_rpt19_withdrawn_reports import bound_http, owner_conn  # noqa: F401  (fixtures)
from clinical.tests.test_portal_email_login import orgs  # noqa: F401  (fixtures)
from clinical.tests.test_portal_report_download import (  # noqa: F401  (fixtures and helpers)
    NOT_AVAILABLE,
    _answer,
    _approved_templates,
    _path,
    _patient_report,
    _pdf_text,
    _provenance,
    _report,
    _signed_in,
    _subjects,
    renderer,
)
from clinical.tests.test_stab_rpt01_final_report import memory_store  # noqa: F401
from clinical.tests.test_w136_trends_retraction import vcf  # noqa: F401

SWITCH = deployment_environment.SYNTHETIC_SWITCH_ENV
ENVIRONMENT = deployment_environment.ENVIRONMENT_ENV
SUBJECTS = data_provenance.SUBJECTS


@pytest.fixture(autouse=True)
def production(monkeypatch):
    """Every test starts as production with no switch, which is also what an unconfigured service is."""
    monkeypatch.delenv(ENVIRONMENT, raising=False)
    monkeypatch.delenv(SWITCH, raising=False)
    return monkeypatch


def _development_with_switch(monkeypatch):
    monkeypatch.setenv(ENVIRONMENT, "development")
    monkeypatch.setenv(SWITCH, "1")


def _set_marker(conn, on):
    with conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        database = sql.Identifier(cur.fetchone()[0])
        statement = (
            "ALTER DATABASE {} SET clinical.data_environment = 'non_production'"
            if on
            else "ALTER DATABASE {} RESET clinical.data_environment"
        )
        cur.execute(sql.SQL(statement).format(database))
    conn.commit()


@pytest.fixture()
def marked_database(owner_conn):  # noqa: F811
    _set_marker(owner_conn, True)
    yield
    owner_conn.rollback()
    _set_marker(owner_conn, False)


@pytest.fixture()
def drafted(orgs, owner_conn, vcf, renderer):  # noqa: F811
    """A released clinical report with a patient-report draft and NO provenance records."""
    org = orgs["a"]
    report_id = _report(org, owner_conn, vcf)
    _approved_templates(org, owner_conn)
    draft = _patient_report(org, owner_conn, report_id, approve=False, verified=False)
    return org, report_id, draft


def _approve(org, owner_conn, report_id, draft):  # noqa: F811
    org["dao"].approve_patient_report(org["approver"], report_id, draft["content_sha256"])
    owner_conn.commit()


def _refused(org, owner_conn, report_id, draft, expected):  # noqa: F811
    with pytest.raises(ValueError, match=expected):
        org["dao"].approve_patient_report(org["approver"], report_id, draft["content_sha256"])
    owner_conn.rollback()
    with owner_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM patient_reports WHERE report_id = %s AND status = 'approved'", (report_id,))
        assert cur.fetchone()[0] == 0


def _stamp(owner_conn, report_id):  # noqa: F811
    with owner_conn.cursor() as cur:
        cur.execute("SELECT data_provenance FROM patient_reports WHERE report_id = %s AND status = 'approved'", (report_id,))
        return cur.fetchone()[0]


# ─── the environment rules, without a database ───────────────────────────────


class TestEnvironment:
    def test_unconfigured_means_production(self):
        assert deployment_environment.environment() == "production"
        assert deployment_environment.configuration_problem() is None
        assert not deployment_environment.synthetic_data_allowed(True)

    @pytest.mark.parametrize("name", [None, "production", "PRODUCTION", "staging"])
    def test_the_switch_is_an_error_outside_development_and_test(self, production, name):
        if name:
            production.setenv(ENVIRONMENT, name)
        production.setenv(SWITCH, "1")
        assert SWITCH in deployment_environment.configuration_problem()
        with pytest.raises(RuntimeError, match=SWITCH):
            deployment_environment.require_valid_configuration()
        assert not deployment_environment.synthetic_data_allowed(True)

    @pytest.mark.parametrize("variable, value", [(ENVIRONMENT, "prod"), (ENVIRONMENT, "dev"), (SWITCH, "true"), (SWITCH, "0")])
    def test_unknown_values_are_errors(self, production, variable, value):
        production.setenv(ENVIRONMENT, "development")
        production.setenv(variable, value)
        assert deployment_environment.configuration_problem()

    @pytest.mark.parametrize("name", ["development", "test"])
    @pytest.mark.parametrize("switch", [False, True])
    @pytest.mark.parametrize("marked", [False, True])
    def test_synthetic_data_needs_all_three(self, production, name, switch, marked):
        production.setenv(ENVIRONMENT, name)
        if switch:
            production.setenv(SWITCH, "1")
        assert deployment_environment.synthetic_data_allowed(marked) is (switch and marked)
        assert bool(deployment_environment.database_problem(marked)) is (switch and not marked)

    @pytest.mark.parametrize("name", ["production", "staging"])
    def test_a_marked_database_cannot_serve_production(self, production, name):
        production.setenv(ENVIRONMENT, name)
        assert "non-production" in deployment_environment.database_problem(True)
        assert deployment_environment.database_problem(False) is None

    @pytest.mark.parametrize("environment, starts", [("production", False), ("", False), ("development", True)])
    def test_the_service_refuses_to_start_with_the_switch_in_production(self, environment, starts):
        env = {**os.environ, SWITCH: "1", ENVIRONMENT: environment}
        run = subprocess.run(  # noqa: S603
            [sys.executable, "-c", "import clinical.app"], env=env, capture_output=True, text=True, timeout=120, check=False
        )
        assert (run.returncode == 0) is starts, run.stderr[-600:]
        if not starts:
            assert "Synthetic data can never be approved or released there" in run.stderr


# ─── the database's own part ─────────────────────────────────────────────────


class TestDatabase:
    def test_a_session_cannot_forge_the_marker(self, owner_conn):  # noqa: F811
        with owner_conn.cursor() as cur:
            cur.execute("SET clinical.data_environment = 'non_production'")
            cur.execute(deployment_environment.MARKER_SQL, (deployment_environment.MARKER_SETTING,))
            assert cur.fetchone()[0] is False
        owner_conn.rollback()

    def test_the_request_role_reads_the_marker_and_cannot_set_it(self, owner_conn, marked_database):  # noqa: F811
        with owner_conn.cursor() as cur:
            cur.execute("SET ROLE clinical_web")
            cur.execute(deployment_environment.MARKER_SQL, (deployment_environment.MARKER_SETTING,))
            assert cur.fetchone()[0] is True
            cur.execute("SELECT current_database()")
            database = sql.Identifier(cur.fetchone()[0])
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute(sql.SQL("ALTER DATABASE {} RESET clinical.data_environment").format(database))
        owner_conn.rollback()

    @pytest.mark.parametrize("role", ["clinical_web", "clinical_worker", "clinical_auth", "clinical_retention", "clinical_app"])
    def test_no_application_role_can_write_provenance(self, owner_conn, role):  # noqa: F811
        with owner_conn.cursor() as cur:
            for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                cur.execute("SELECT has_table_privilege(%s, 'record_provenance', %s)", (role, privilege))
                assert cur.fetchone()[0] is False, (role, privilege)
        owner_conn.rollback()

    def test_readiness_fails_when_the_environment_and_the_database_disagree(self, production, marked_database):
        reason, detail = _probe_database(os.environ["CLINICAL_TEST_DSN"], None)
        assert reason == "deployment_environment_mismatch" and "non-production" in detail


# ─── approval and release ────────────────────────────────────────────────────


class TestRealApprovalNeedsVerifiedRecords:
    def test_nothing_is_verified_by_default(self, drafted, owner_conn):  # noqa: F811
        org, report_id, draft = drafted
        assert draft["review_flags"] == []  # realistic text raises no marker: the records are what decide
        assert len(draft["release_blockers"]) == 4 and all("not been verified" in b for b in draft["release_blockers"])
        _refused(org, owner_conn, report_id, draft, "Not eligible for approval")

    @pytest.mark.parametrize("missing", SUBJECTS)
    def test_each_of_the_four_records_is_required(self, drafted, owner_conn, missing):  # noqa: F811
        org, report_id, draft = drafted
        for subject, subject_id in _subjects(org, owner_conn, report_id):
            if subject != missing:
                _provenance(org, owner_conn, subject, subject_id)
        _refused(org, owner_conn, report_id, draft, data_provenance.SUBJECT_NAMES[missing].split(" (")[0])

    def test_with_all_four_it_is_approved_stamped_verified_and_released(
        self, drafted, owner_conn, bound_http, memory_store  # noqa: F811
    ):
        org, report_id, draft = drafted
        for subject, subject_id in _subjects(org, owner_conn, report_id):
            _provenance(org, owner_conn, subject, subject_id)
        _approve(org, owner_conn, report_id, draft)  # no new draft was needed after verifying
        assert _stamp(owner_conn, report_id) == "verified"
        _signed_in(bound_http, "a")
        assert bound_http.get(_path(report_id)).status_code == 200

    @pytest.mark.parametrize("synthetic", SUBJECTS)
    def test_a_synthetic_record_is_never_eligible_however_real_it_looks(self, drafted, owner_conn, synthetic):  # noqa: F811
        org, report_id, draft = drafted
        subjects = dict(_subjects(org, owner_conn, report_id))
        for subject, subject_id in subjects.items():
            _provenance(org, owner_conn, subject, subject_id)
        _provenance(org, owner_conn, synthetic, subjects[synthetic], "synthetic")
        _refused(org, owner_conn, report_id, draft, "recorded as synthetic data")
        with pytest.raises(ValueError, match="never be verified"):  # and it cannot be talked round afterwards
            _provenance(org, owner_conn, synthetic, subjects[synthetic])
        owner_conn.rollback()

    def test_nothing_in_a_synthetic_organisation_can_be_verified(self, drafted, owner_conn):  # noqa: F811
        org, report_id, _draft = drafted
        subjects = dict(_subjects(org, owner_conn, report_id))
        _provenance(org, owner_conn, "organisation", subjects["organisation"], "synthetic")
        for subject in ("laboratory", "clinician", "patient"):
            with pytest.raises(ValueError, match="synthetic organisation"):
                _provenance(org, owner_conn, subject, subjects[subject])
            owner_conn.rollback()

    def test_a_revoked_or_outdated_verification_does_not_count(self, drafted, owner_conn):  # noqa: F811
        org, report_id, draft = drafted
        subjects = dict(_subjects(org, owner_conn, report_id))
        for subject, subject_id in subjects.items():
            _provenance(org, owner_conn, subject, subject_id)
        _provenance(org, owner_conn, "laboratory", subjects["laboratory"], "revoked")
        _refused(org, owner_conn, report_id, draft, "revoked")
        _provenance(org, owner_conn, "laboratory", subjects["laboratory"])
        with owner_conn.cursor() as cur:
            cur.execute("UPDATE users SET registration_number = 'REG-CHANGED' WHERE user_id = %s", (subjects["clinician"],))
        owner_conn.commit()
        _refused(org, owner_conn, report_id, draft, "changed since it was verified")

    def test_text_that_says_it_is_sample_data_is_not_verified(self, drafted, owner_conn):  # noqa: F811
        org, report_id, _draft = drafted
        patient = dict(_subjects(org, owner_conn, report_id))["patient"]
        with owner_conn.cursor() as cur:
            cur.execute("UPDATE patients SET name = 'Synthetic Sample Patient' WHERE patient_id = %s", (patient,))
        with pytest.raises(ValueError, match="own text says"):
            _provenance(org, owner_conn, "patient", patient)
        owner_conn.rollback()

    def test_the_switch_alone_does_not_open_a_production_database(self, drafted, owner_conn, production):  # noqa: F811
        org, report_id, draft = drafted
        _development_with_switch(production)  # but the database is not marked
        _refused(org, owner_conn, report_id, draft, "not marked as non-production")

    @pytest.mark.parametrize("mark", [None, "synthetic", "revoked"])
    def test_a_record_found_wanting_after_approval_stops_release(
        self, drafted, owner_conn, bound_http, mark  # noqa: F811
    ):
        org, report_id, draft = drafted
        subjects = dict(_subjects(org, owner_conn, report_id))
        for subject, subject_id in subjects.items():
            _provenance(org, owner_conn, subject, subject_id)
        _approve(org, owner_conn, report_id, draft)
        if mark:
            _provenance(org, owner_conn, "patient", subjects["patient"], mark)
        else:  # approved before provenance was recorded at all (no stamp)
            with owner_conn.cursor() as cur:
                cur.execute("UPDATE patient_reports SET data_provenance = NULL WHERE report_id = %s", (report_id,))
            owner_conn.commit()
        _signed_in(bound_http, "a")
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE


class TestSyntheticApprovalStaysInDevelopment:
    def test_it_is_released_there_and_nowhere_else(
        self, drafted, owner_conn, bound_http, marked_database, production  # noqa: F811
    ):
        org, report_id, draft = drafted
        _development_with_switch(production)
        # a draft made before the switch carries no watermark, so it cannot be approved as a test approval either
        _refused(org, owner_conn, report_id, draft, "not prepared as synthetic")
        draft = _patient_report(org, owner_conn, report_id, approve=False, verified=False)
        assert draft["content"]["synthetic"] is True
        _approve(org, owner_conn, report_id, draft)
        assert _stamp(owner_conn, report_id) == "synthetic"
        _signed_in(bound_http, "a")
        response = bound_http.get(_path(report_id))
        assert response.status_code == 200
        # what the patient downloads names no clinician and no condition, and says there was no clinical approval
        text = _pdf_text(response.content)
        assert "no clinical approval" in text and "Condition association not supplied" in text
        for claim in ("Dr Test Signer", "REG-0001", "Test Hospital", "Approved by", "Hereditary example syndrome"):
            assert claim not in text, claim

        production.delenv(SWITCH)  # development without the switch
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE

        production.delenv(ENVIRONMENT)  # the same database behind a production service
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE

        _set_marker(owner_conn, False)  # the same rows in a production database (a restored copy)
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE
        for subject, subject_id in _subjects(org, owner_conn, report_id):
            _provenance(org, owner_conn, subject, subject_id)
        assert _answer(bound_http.get(_path(report_id))) == NOT_AVAILABLE  # the approval itself was synthetic


class TestASyntheticDraftNeverBecomesGenuine:
    def test_a_development_draft_is_refused_in_production_even_with_everything_verified(
        self, drafted, owner_conn, marked_database, production  # noqa: F811
    ):
        org, report_id, _draft = drafted
        _development_with_switch(production)
        draft = _patient_report(org, owner_conn, report_id, approve=False, verified=False)
        production.delenv(SWITCH)
        production.delenv(ENVIRONMENT)
        _set_marker(owner_conn, False)
        for subject, subject_id in _subjects(org, owner_conn, report_id):
            _provenance(org, owner_conn, subject, subject_id)
        _refused(org, owner_conn, report_id, draft, "can never be approved for real use")

    def test_a_draft_of_a_record_marked_synthetic_is_watermarked_in_production(self, drafted, owner_conn):  # noqa: F811
        org, report_id, first = drafted
        assert first["content"]["synthetic"] is False
        patient = dict(_subjects(org, owner_conn, report_id))["patient"]
        _provenance(org, owner_conn, "patient", patient, "synthetic")
        draft = _patient_report(org, owner_conn, report_id, approve=False, verified=False)
        assert draft["content"]["synthetic"] is True


class TestOperatorCommand:
    def test_verify_status_and_mark_synthetic(self, drafted, owner_conn, production, capsys):  # noqa: F811
        org, report_id, _draft = drafted
        patient = dict(_subjects(org, owner_conn, report_id))["patient"]
        production.setenv("CLINICAL_BOOTSTRAP_DSN", os.environ["CLINICAL_TEST_DSN"])
        who = ["--org-id", str(org["approver"].org_id), "--subject", "patient", "--id", str(patient)]
        how = ["--method", "identity document seen", "--reference", "OPS-1", "--by", "Records Officer"]
        assert data_provenance.main(["status", *who]) == 1
        assert data_provenance.main(["verify", *who]) == 1  # who, how and the reference are required
        assert data_provenance.main(["verify", *who, *how]) == 0
        assert data_provenance.main(["status", *who]) == 0
        assert data_provenance.main(["mark-synthetic", *who, *how]) == 0
        assert data_provenance.main(["verify", *who, *how]) == 1
        output = capsys.readouterr()
        assert "eligible: verified" in output.out and "never be verified" in output.err
