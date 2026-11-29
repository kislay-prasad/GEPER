# ruff: noqa: F811
"""
Closure sprint, DATA-14: PHI and unbounded caller text must not reach the append-only audit log.

Built on AUTH-06 (login e-mail cap) and AUTH-07 (`patient_created` writes sex only). What these tests add:
  * `patient_login_enrolled` no longer writes the patient's portal e-mail (the register's second named site);
  * a failed login writes a well-formed address as before, but a malformed e-mail field (a typed password, a sentence, a huge string)
    is recorded only as its length and a short digest;
  * every audit writer passes through `audit_details_for_write`: patient-identity keys are never written, a details mapping has at
    most 64 entries per level and 6 levels, and the whole mapping is at most 16000 characters.
"""

import datetime
import json

import pytest

from clinical.data_access import (
    AUDIT_DETAILS_MAX_CHARS,
    AUDIT_DETAILS_MAX_ITEMS,
    AUDIT_WITHHELD,
    AuthenticationError,
    audit_details_for_write,
    audit_email_detail,
)
from clinical.tests.test_phase_6_approval_release import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    org_b,
    session_a,
    session_b,
)

PASSWORD = "a sufficiently long password"


def _details(conn, action):
    with conn.cursor() as cur:
        cur.execute("SELECT details::text, outcome FROM audit_log WHERE action = %s ORDER BY log_id", (action,))
        rows = cur.fetchall()
    conn.commit()
    return rows


def _register(dao, session):
    return dao.create_patient(session, "Ada Lovelace", datetime.date(1990, 12, 10), "F")


# ── patient_login_enrolled ───────────────────────────────────────────────────


def test_patient_login_enrolled_writes_the_patient_id_and_no_email(dao, conn, session_a):
    # session_a is an Administrator; registration needs the Orderer role, so grant it to the same user.
    dao.assign_role(session_a, session_a.user_id, "Orderer", basis="closure DATA-14 test")
    patient_id = _register(dao, session_a)
    dao.enrol_patient_login(session_a, patient_id, "ada.lovelace@portal.example", "a long portal password")
    rows = _details(conn, "patient_login_enrolled")
    assert len(rows) == 1 and rows[0][1] == "success"
    text = rows[0][0]
    assert str(patient_id) in text
    for forbidden in ("ada.lovelace", "portal.example", "@", '"email"'):
        assert forbidden not in text, forbidden


def test_a_refused_enrolment_leaves_no_email_in_its_denied_row(dao, conn, session_a, org_a):
    from clinical.data_access import AuthorizationError

    dao.create_user(org_a, "plain@a.example", PASSWORD)
    plain = dao.login("plain@a.example", org_a, PASSWORD)
    with pytest.raises(AuthorizationError):
        dao.enrol_patient_login(plain, session_a.user_id, "secret.person@portal.example", "a long portal password")
    rows = _details(conn, "patient_login_enrolled")
    assert rows and all("secret.person" not in r[0] and "portal.example" not in r[0] for r in rows)


def test_patient_created_still_writes_no_name_or_date(dao, conn, session_a):
    dao.assign_role(session_a, session_a.user_id, "Orderer", basis="closure DATA-14 test")
    _register(dao, session_a)
    (row,) = _details(conn, "patient_created")
    for forbidden in ("Ada", "Lovelace", "1990", "12-10"):
        assert forbidden not in row[0], forbidden


# ── failed login ─────────────────────────────────────────────────────────────


def test_a_failed_login_keeps_a_well_formed_address(dao, conn, org_a):
    with pytest.raises(AuthenticationError):
        dao.login("probe@a.example", org_a, "guess")
    (row,) = _details(conn, "login_failed")
    assert json.loads(row[0])["email"] == "probe@a.example"


@pytest.mark.parametrize(
    "typed",
    ["MyRealPassword!2024", "hunter2 hunter2 hunter2", "a" * 100_000, "x@" + "y" * 5000, "two words@a.example"],
)
def test_a_malformed_email_field_is_written_as_length_and_digest_only(dao, conn, org_a, typed):
    with pytest.raises(AuthenticationError):
        dao.login(typed, org_a, "guess")
    (row,) = _details(conn, "login_failed")
    stored = json.loads(row[0])["email"]
    assert stored.startswith("[not an e-mail address: ")
    assert f"{len(typed)} characters" in stored
    assert typed not in row[0]
    assert len(row[0]) < 500


def test_audit_email_detail_unit():
    assert audit_email_detail("a@b.example") == "a@b.example"
    assert audit_email_detail(None) is None
    assert audit_email_detail("a" * 400 + "@b.example").startswith("[not an e-mail address: 410 characters, sha256:")
    assert audit_email_detail("p@ss word") != "p@ss word"


# ── the central write-side bounds ────────────────────────────────────────────


def test_patient_identity_keys_are_never_written_whatever_a_builder_returns():
    out = audit_details_for_write(
        {
            "patient_id": "p1",
            "dob": "1990-01-01",
            "date_of_birth": "1990-01-01",
            "patient_name": "Ada",
            "Full_Name": "Ada L",
        }
    )
    assert out["patient_id"] == "p1"
    for key in ("dob", "date_of_birth", "patient_name", "Full_Name"):
        assert out[key] == AUDIT_WITHHELD
    assert "Ada" not in json.dumps(out) and "1990" not in json.dumps(out)


def test_nested_patient_identity_keys_are_withheld_too():
    out = audit_details_for_write({"criteria": {"filter": [{"dob": "1990-01-01", "model_version": "v1"}]}})
    assert out["criteria"]["filter"][0]["dob"] == AUDIT_WITHHELD
    assert out["criteria"]["filter"][0]["model_version"] == "v1"


def test_a_large_details_mapping_is_replaced_by_a_marker():
    out = audit_details_for_write({f"k{i}": "v" * 3000 for i in range(30)})
    assert out["_truncated"] is True and out["_original_characters"] > AUDIT_DETAILS_MAX_CHARS
    assert len(json.dumps(out)) < 1000


def test_container_item_and_depth_bounds():
    out = audit_details_for_write({"items": list(range(1000)), **{f"k{i}": i for i in range(500)}})
    assert len(out) <= AUDIT_DETAILS_MAX_ITEMS + 1
    assert len(out["items"]) <= AUDIT_DETAILS_MAX_ITEMS + 1
    deep: dict = {}
    cursor = deep
    for _ in range(40):
        cursor["n"] = {}
        cursor = cursor["n"]
    assert "[nested too deep]" in json.dumps(audit_details_for_write(deep))


def test_a_normal_details_mapping_is_unchanged():
    details = {
        "report_id": "r1",
        "kind": "full-pdf",
        "criteria": {"model_version": "m1", "date_range": {"start": "2026-01-01"}},
    }
    assert audit_details_for_write(details) == details


def test_the_query_audit_rows_through_the_real_writer_are_bounded(dao, conn, session_a):
    """The `interpretations_query` builder copies the caller's `criteria` into the log. 100 entries of 3,000 characters each, with a
    date of birth among them, must reach the table as a marker only."""
    criteria = {f"model_version_{i}": "m" * 3000 for i in range(100)}
    criteria["dob"] = "1990-01-01"
    try:
        dao.find_interpretations_by_criteria(session_a, criteria)
    except Exception:
        pass  # the criteria are not valid; the audit row of the attempt is what this test reads
    with conn.cursor() as cur:
        cur.execute("SELECT coalesce(max(length(details::text)), 0) FROM audit_log")
        biggest = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM audit_log WHERE details::text LIKE '%%1990-01-01%%'")
        leaked = cur.fetchone()[0]
    conn.commit()
    assert biggest <= AUDIT_DETAILS_MAX_CHARS + 2000
    assert leaked == 0
