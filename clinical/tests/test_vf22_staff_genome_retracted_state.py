# ruff: noqa: F811  (fixtures are imported from the w135 / genome-endpoint test modules and re-used as parameters)
"""
VF-22: the staff genome-analysis listing (`DataAccess.list_patient_genome_analyses`, served by `/clinic/patients/{id}/genome/chromosomes` and `.../map`)
used to show `report_states: ["released"]` for a RETRACTED report. A retraction is a record beside the report (`report_retractions`); the report's own
`state` stays 'released'. The flag `released_to_patient` was already false, but the list of states read as "still released". The listing now reports
the retracted state itself: `retracted` replaces the stored state of every report that has a retraction on record. The analysis stays in the listing
(audit needs the row) and the patient portal is untouched.

Real database, real HTTP app, the real writers for everything but the retraction row itself (the repository's `_retract` arrangement helper, whose
docstring explains why a direct insert is arrangement and not the bypass pattern; the subject here is a READER and every expectation is read back
over HTTP or through the reader).
"""

from __future__ import annotations

import pytest

from clinical.tests.test_genome_analysis_endpoints import (  # noqa: F401  (fixtures and helpers used by name)
    LIST,
    _a,
    _clinic,
    _document,
    _drive,
    _get,
    _patient_cookie,
    patient_client,
)
from clinical.tests.test_w135_patient_report_access import (  # noqa: F401  (fixtures are used by name)
    _retract,
    _staff_login,
    clinical_dsn,
    client,
    conn,
    dao,
    reset_the_login_throttle,
    world,
)


def _states(client, org, patient, tail="chromosomes"):
    cookie = _staff_login(client, org["org_id"], org["staff_email"])
    response = _get(client, _clinic(patient, tail), cookie, staff=True)
    assert response.status_code == 200, response.text
    body = response.json()
    return body["analyses"] if "analyses" in body else body["maps"]


class TestTheStaffListingNamesTheRetractedState:
    def test_a_retracted_report_is_listed_as_retracted_not_as_released(self, client, dao, conn, world, tmp_path):
        org = _a(world)
        report_id = _drive(dao, org, org["first_patient"], tmp_path, _document())
        # control: before the retraction the same analysis reads released (unchanged behaviour)
        (before,) = _states(client, org, org["first_patient"])
        assert before["report_states"] == ["released"] and before["released_to_patient"] is True
        _retract(conn, org["org_id"], report_id, "vf22 retraction")
        (after,) = _states(client, org, org["first_patient"])
        assert after["report_states"] == ["retracted"]  # VF-22: was ["released"], which read as "still released"
        assert after["released_to_patient"] is False  # unchanged
        assert after["interpretation_id"] == before["interpretation_id"]  # the row is NOT hidden from staff (audit needs it)
        assert after["assembly"] == before["assembly"]  # and it still carries its content

    def test_other_analyses_of_the_same_patient_keep_their_states(self, client, dao, conn, world, tmp_path):
        org = _a(world)
        _drive(dao, org, org["first_patient"], tmp_path, _document(variants=(("chr5", 1),)), upto="draft")
        approved = _drive(dao, org, org["first_patient"], tmp_path, _document(variants=(("chr6", 2),)), upto="approved")
        _drive(dao, org, org["first_patient"], tmp_path, _document(variants=(("chr7", 3),)))
        withdrawn = _drive(dao, org, org["first_patient"], tmp_path, _document(variants=(("chr8", 4),)))
        _retract(conn, org["org_id"], withdrawn, "vf22 retraction")
        # an approved-but-never-released report may be retracted too (retracted_from_state 'approved')
        _retract(conn, org["org_id"], approved, "vf22 retraction of an approved report", from_state="approved")
        rows = _states(client, org, org["first_patient"])
        assert len(rows) == 4
        assert sorted(tuple(r["report_states"]) for r in rows) == [("draft",), ("released",), ("retracted",), ("retracted",)]
        by_flag = {r["released_to_patient"] for r in rows}
        assert by_flag == {True, False} and sum(r["released_to_patient"] for r in rows) == 1

    def test_an_analysis_with_a_retracted_and_a_standing_report_lists_both_states(self, client, dao, conn, world, tmp_path):
        org = _a(world)
        retracted = _drive(dao, org, org["first_patient"], tmp_path, _document())
        _retract(conn, org["org_id"], retracted, "vf22 retraction")
        # a second report on the SAME interpretation (what a replacement report is): arrangement by copy of the first report's row
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO reports (org_id, id, interpretation_id, created_at, created_by, state, retention_days) "
                "SELECT org_id, gen_random_uuid(), interpretation_id, created_at, created_by, 'draft', retention_days "
                "FROM reports WHERE id = %s",
                (retracted,),
            )
        conn.commit()
        (row,) = _states(client, org, org["first_patient"])
        assert row["report_states"] == ["draft", "retracted"]  # sorted, distinct, neither hides the other
        assert row["released_to_patient"] is False

    def test_the_map_route_reports_the_same_states(self, client, dao, conn, world, tmp_path):
        org = _a(world)
        report_id = _drive(dao, org, org["first_patient"], tmp_path, _document())
        _retract(conn, org["org_id"], report_id, "vf22 retraction")
        maps = [m for m in _states(client, org, org["first_patient"], "map") if m["interpretation_id"] is not None]
        assert [m["report_states"] for m in maps] == [["retracted"]]

    def test_the_reader_itself_returns_the_state_for_every_staff_role_that_may_read(self, dao, conn, world, tmp_path):
        org = _a(world)
        report_id = _drive(dao, org, org["first_patient"], tmp_path, _document())
        _retract(conn, org["org_id"], report_id, "vf22 retraction")
        (item,) = dao.list_patient_genome_analyses(org["staff"], org["first_patient"])
        assert item["report_states"] == ["retracted"] and item["released_to_patient"] is False


class TestCrossOrganisation:
    def test_a_retraction_in_one_organisation_changes_nothing_in_another_and_nothing_crosses(self, client, dao, conn, world, tmp_path):
        a, b = world["a"], world["b"]
        report_a = _drive(dao, a, a["first_patient"], tmp_path, _document())
        report_b = _drive(dao, b, b["first_patient"], tmp_path, _document())
        _retract(conn, b["org_id"], report_b, "vf22 retraction in B")
        assert _states(client, a, a["first_patient"])[0]["report_states"] == ["released"]  # A's analysis stands
        assert _states(client, b, b["first_patient"])[0]["report_states"] == ["retracted"]
        _retract(conn, a["org_id"], report_a, "vf22 retraction in A")
        assert _states(client, a, a["first_patient"])[0]["report_states"] == ["retracted"]
        assert _states(client, b, b["first_patient"])[0]["report_states"] == ["retracted"]

    def test_staff_of_another_organisation_get_the_same_answer_as_for_a_patient_that_does_not_exist(self, client, dao, conn, world, tmp_path):
        a, b = world["a"], world["b"]
        report_a = _drive(dao, a, a["first_patient"], tmp_path, _document())
        _retract(conn, a["org_id"], report_a, "vf22 retraction in A")
        cookie_b = _staff_login(client, b["org_id"], b["staff_email"])
        foreign = _get(client, _clinic(a["first_patient"]), cookie_b, staff=True)
        import uuid

        invented = _get(client, _clinic(uuid.uuid4()), cookie_b, staff=True)
        assert foreign.status_code == invented.status_code == 404
        assert foreign.content == invented.content
        assert "retracted" not in foreign.text

    def test_the_reader_has_no_organisation_parameter_and_the_state_subquery_is_organisation_bound(self):
        import ast
        import pathlib
        import re

        text = (pathlib.Path(__file__).resolve().parents[1] / "data_access.py").read_text(encoding="utf-8")
        fn = next(
            n
            for n in ast.walk(ast.parse(text))
            if isinstance(n, ast.FunctionDef) and n.name == "list_patient_genome_analyses"
        )
        assert [a.arg for a in fn.args.args] == ["self", "session", "patient_id"]  # the organisation is the session's, never an argument
        source = ast.get_source_segment(text, fn) or ""
        # both retraction look-ups (the state and the portal flag) join on the organisation as well as the report
        assert len(re.findall(r"rr0?\.org_id = rep\.org_id AND rr0?\.report_id = rep\.id", source)) == 2


class TestThePatientPortalIsUnchanged:
    def test_the_patient_still_sees_nothing_of_a_retracted_analysis_and_never_sees_a_state_list(
        self, patient_client, client, dao, conn, world, tmp_path
    ):
        org = _a(world)
        report_id = _drive(dao, org, org["first_patient"], tmp_path, _document())
        cookie = _patient_cookie(client, org)
        before = _get(patient_client, LIST, cookie)
        assert len(before.json()["analyses"]) == 1
        assert "report_states" not in before.text and "retracted" not in before.text
        _retract(conn, org["org_id"], report_id, "vf22 retraction")
        after = _get(patient_client, LIST, cookie)
        assert after.status_code == 200 and after.json() == {"analyses": []}  # exactly the pre-existing behaviour
        assert "retracted" not in after.text


@pytest.mark.parametrize("state_text", ["draft", "under_review", "approved", "released", "returned"])
def test_the_stored_report_state_vocabulary_is_unchanged_so_retracted_cannot_collide_with_a_stored_state(state_text, conn):
    """`retracted` is a DERIVED value in the listing; it must never also be a stored `reports.state`, or the two would be ambiguous again."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'reports'::regclass AND contype = 'c' "
            "AND pg_get_constraintdef(oid) LIKE '%state = ANY%' OR pg_get_constraintdef(oid) LIKE '%state%IN%'"
        )
        definitions = " ".join(row[0] for row in cur.fetchall())
    conn.commit()
    assert f"'{state_text}'" in definitions and "'retracted'" not in definitions
