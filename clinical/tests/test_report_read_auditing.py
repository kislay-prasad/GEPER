"""
clinical/tests/test_report_read_auditing.py
───────────────────────────────────────────
RRA-01 (owner decision): REPORT READS ARE AUDITED, SUCCESSFUL AND DENIED.

THE RULE PROVED HERE (same vocabulary as test_audit_outcome_refused_lookups.py: audit_log.outcome is free text, success / denied / error,
so no migration):

  * a staff read of a report of the caller's own organisation writes ONE `success` row per read, under the caller's organisation, naming
    the actor, the action, resource type `report` and the report id; nothing else (no details);
  * a read of a report that is not in the caller's organisation (foreign, absent: one answer by design) writes ONE `denied` row under the
    CALLER's organisation with the id the caller supplied and no details. The HTTP answer is the unchanged 404, byte-identical to the one
    for an invented id, and nothing of the foreign report reaches the log;
  * a refusal by role is the existing 403 and a `denied` row under the caller's organisation; no session (401) has no organisation to file
    a row under and writes none;
  * every read is audited (repeated polling writes a row each time); an audit write that fails FAILS THE READ (the audit row is written
    inside the read's own transaction, the decorator's atomic default), so no report is ever served unrecorded;
  * the patient portal's own-report route is a different principal and is unchanged by this decision.

Fixtures and the two-organisation world are those of test_w176_signoff_state (and through it w162 / w168).
"""

from __future__ import annotations

import json
import uuid

import pytest

from clinical.admin_endpoints import ADMIN_FORBIDDEN, ADMIN_NOT_FOUND
from clinical.data_access import DataAccess
from clinical.tests import test_w176_signoff_state as _w176
from clinical.tests.test_w162_registration_and_consent import MALFORMED, NOWHERE
from clinical.tests.test_w168_review_workflow import _cookie, _post, _rows, approved, draft_report, under_review
from clinical.tests.test_w174_human_tool_read_api import PATIENT_COOKIE, _get, _patient_cookie

client = _w176.client
clinical_dsn = _w176.clinical_dsn
conn = _w176.conn
dao = _w176.dao
reader = _w176.reader
reset_the_login_throttle = _w176.reset_the_login_throttle
world = _w176.world

# (route suffix, audit action). final-report-record is checked separately: a report without a stored final record answers 404.
READS = [
    ("", "report_status_read"),
    ("/revision", "report_revision_read"),
    ("/signoff-state", "signoff_state_read"),
    ("/disagreements", "disagreements_listed"),
    ("/review-history", "review_history_read"),
]
ACTIONS = [a for _, a in READS] + ["final_report_read", "final_report_downloaded", "retracted_final_report_audit_read"]
ROW_SQL = (
    "SELECT action, outcome, resource_type, resource_id, details::text, org_id, user_id, actor_role "
    "FROM audit_log WHERE action = ANY(%s) ORDER BY log_id"
)


def _audit(actions=ACTIONS):
    return _rows(ROW_SQL, (list(actions),))


def _new(before):
    return _audit()[before:]


def _url(report_id, suffix=""):
    return f"/review/reports/{report_id}{suffix}"


class TestASuccessfulReadIsAudited:
    @pytest.mark.parametrize("who", ["interpreter", "approver", "auditor", "admin"])
    def test_each_report_read_writes_one_success_row_under_the_callers_org(self, client, world, reader, tmp_path, who):
        flow = under_review(client, world, reader, tmp_path)
        a = world["a"]
        cookies = _cookie(client, world, who)
        for suffix, action in READS:
            before = len(_audit())
            assert _get(client, cookies, _url(flow["report_id"], suffix)).status_code == 200, suffix
            (row,) = _new(before)
            assert row[:3] == (action, "success", "report"), row
            assert row[3] == flow["report_id"] and row[5] == a["org_id"] and row[6] == a[f"{who}_id"], row
            assert row[4] in (None, "null", "{}"), row  # no details: the id and the actor are the whole record
            assert (
                row[7]
                == {
                    "interpreter": "Interpreter",
                    "approver": "Approver",
                    "auditor": "Auditor",
                    "admin": "Administrator",
                }[who]
            )

    def test_the_final_report_record_read_is_audited_by_what_it_answered(self, client, world, reader, tmp_path):
        flow = approved(client, world, reader, tmp_path)
        before = len(_audit())
        response = _get(client, _cookie(client, world, "auditor"), _url(flow["report_id"], "/final-report-record"))
        (row,) = _new(before)
        # 200 returned a record (success); 404 returned nothing (denied: the call served nothing, whatever the reason)
        assert row[0] == "final_report_read" and row[3] == flow["report_id"] and row[5] == world["a"]["org_id"]
        assert row[1] == ("success" if response.status_code == 200 else "denied"), (response.status_code, row)

    def test_repeated_reads_are_each_audited(self, client, world, reader, tmp_path):
        """Batch status polling is the volume case: it is audited per read, not de-duplicated (see docs 'Report-read auditing')."""
        flow = under_review(client, world, reader, tmp_path)
        cookies = _cookie(client, world, "auditor")
        before = len(_audit())
        for _ in range(5):
            assert _get(client, cookies, _url(flow["report_id"])).status_code == 200
        rows = _new(before)
        assert len(rows) == 5 and {(r[0], r[1], r[3]) for r in rows} == {
            ("report_status_read", "success", flow["report_id"])
        }

    def test_status_revision_and_signoff_reads_of_every_state_are_audited(self, client, world, reader, tmp_path):
        flow = draft_report(client, world, reader, tmp_path)
        approver = _cookie(client, world, "approver")
        reads = [(s, a) for s, a in READS if s in ("", "/revision", "/signoff-state")]

        def sweep(label):
            before = len(_audit())
            for suffix, _ in reads:
                assert _get(client, approver, _url(flow["report_id"], suffix)).status_code == 200, (label, suffix)
            rows = _new(before)
            assert [(r[0], r[1]) for r in rows] == [(a, "success") for _, a in reads], label

        sweep("draft")
        _w176.concur(client, world, flow, "a")
        assert (
            _post(client, _cookie(client, world, "interpreter"), _url(flow["report_id"], "/submission")).status_code
            == 204
        )
        sweep("under_review")
        done = _post(client, approver, _url(flow["report_id"], "/approval"), _w176.approval_body(flow["report_id"]))
        assert done.status_code == 204, done.text
        sweep("approved")
        assert _post(client, approver, _url(flow["report_id"], "/release")).status_code == 201
        sweep("released")

    def test_the_dao_methods_audit_directly_too(self, client, world, reader, tmp_path):
        flow = under_review(client, world, reader, tmp_path)
        report, who = uuid.UUID(flow["report_id"]), world["a"]["auditor"]
        for call, action in (
            (reader.read_report_status, "report_status_read"),
            (reader.read_report_revision, "report_revision_read"),
            (reader.read_signoff_state, "signoff_state_read"),
        ):
            before = len(_audit())
            call(who, report)
            (row,) = _new(before)
            assert row[:2] == (action, "success") and row[3] == flow["report_id"], row


class TestACrossTenantReadIsAuditedAsDenied:
    def test_http_answer_unchanged_and_the_row_is_denied_under_the_callers_org(self, client, world, reader, tmp_path):
        flow = under_review(client, world, reader, tmp_path)  # a real report of organisation A
        a, b = world["a"], world["b"]
        cookies = _cookie(client, world, "auditor", tag="b")  # organisation B probes it
        for suffix, action in READS:
            before = len(_audit())
            foreign = _get(client, cookies, _url(flow["report_id"], suffix))
            invented = _get(client, cookies, _url(NOWHERE, suffix))
            assert foreign.status_code == invented.status_code == 404, suffix
            assert foreign.content == invented.content and foreign.json()["detail"] == ADMIN_NOT_FOUND, suffix
            foreign_row, absent_row = _new(before)
            for row, supplied in ((foreign_row, flow["report_id"]), (absent_row, NOWHERE)):
                assert row[:3] == (action, "denied", "report"), row
                assert row[3] == supplied  # the id the caller itself supplied, nothing else
                assert row[4] in (None, "null", "{}")  # no details
                assert row[5] == b["org_id"] and row[5] != a["org_id"], row  # filed under the CALLER, never the owner
                assert row[6] == b["auditor_id"], row
            # the two rows are the same record bar the supplied id: denied-vs-not-found is indistinguishable
            assert foreign_row[:3] == absent_row[:3] and foreign_row[4:] == absent_row[4:]

    def test_the_owner_organisation_sees_nothing_of_the_probe_and_the_log_holds_no_report_content(
        self, client, world, reader, tmp_path
    ):
        flow = approved(client, world, reader, tmp_path)
        a, b = world["a"], world["b"]
        _get(client, _cookie(client, world, "auditor"), _url(flow["report_id"], "/signoff-state"))  # A's own read
        cookies = _cookie(client, world, "auditor", tag="b")
        for suffix, _ in READS:
            _get(client, cookies, _url(flow["report_id"], suffix))
        _get(client, cookies, _url(flow["report_id"], "/final-report-record"))
        rows = _audit()
        assert not [r for r in rows if r[5] == a["org_id"] and r[6] == b["auditor_id"]]  # B's probe is not in A's trail
        a_rows = [r for r in rows if r[5] == a["org_id"]]
        assert all(r[3] == flow["report_id"] and r[1] == "success" for r in a_rows)
        interpretation = _rows(
            "SELECT interpretation_id, content_hash FROM reports WHERE id = %s", (flow["report_id"],)
        )[0]
        dump = json.dumps(rows, default=str)
        for secret in (str(interpretation[0]), str(interpretation[1] or "no-hash"), "SIMULATED"):
            assert secret not in dump, secret
        # no row carries a report body, a patient identifier or variant text
        for needle in ("Patient", "patient_id", "variant", "chr", "run_document", "claims", "approved", "released"):
            assert needle not in dump, needle
        # a row of B's names only B's own organisation
        assert str(a["org_id"]) not in json.dumps([r for r in rows if r[5] == b["org_id"]], default=str)

    def test_downloads_of_a_foreign_report_are_denied_not_error(self, client, world, reader, tmp_path):
        flow = approved(client, world, reader, tmp_path)
        b = world["b"]
        cookies = _cookie(client, world, "auditor", tag="b")
        for suffix, action in (
            ("/final-report/full-pdf", "final_report_downloaded"),
            ("/retracted-final-report/full-pdf", "retracted_final_report_audit_read"),
        ):
            before = len(_audit())
            foreign = _get(client, cookies, _url(flow["report_id"], suffix))
            invented = _get(client, cookies, _url(NOWHERE, suffix))
            assert foreign.status_code == invented.status_code and foreign.content == invented.content, suffix
            assert foreign.status_code in (403, 404), suffix
            if foreign.status_code == 404:
                rows = _new(before)
                assert [(r[0], r[1], r[3], r[5]) for r in rows] == [
                    (action, "denied", flow["report_id"], b["org_id"]),
                    (action, "denied", NOWHERE, b["org_id"]),
                ], rows

    def test_a_malformed_id_is_the_same_404_and_nothing_supplied_is_stored(self, client, world, reader, tmp_path):
        under_review(client, world, reader, tmp_path)
        cookies = _cookie(client, world, "auditor")
        reference = _get(client, cookies, _url(NOWHERE))
        for junk in (MALFORMED, "123"):
            response = _get(client, cookies, _url(junk))
            assert response.status_code == 404 and response.content == reference.content, junk
        assert MALFORMED not in json.dumps(_audit(), default=str)  # the junk never became a stored resource id


class TestRefusalsAndMissingContext:
    def test_a_wrong_role_is_the_403_and_a_denied_row_that_names_no_report(self, client, world, reader, tmp_path):
        flow = under_review(client, world, reader, tmp_path)
        a = world["a"]
        for who in ("orderer", "labtech"):
            cookies = _cookie(client, world, who)
            for target in (flow["report_id"], NOWHERE):  # an invented id is refused by role first: no existence oracle
                for suffix, action in READS:
                    before = len(_audit())
                    response = _get(client, cookies, _url(target, suffix))
                    assert response.status_code == 403 and response.json()["detail"] == ADMIN_FORBIDDEN, (who, suffix)
                    (row,) = _new(before)
                    assert (
                        row[:3] == (action, "denied", "report") and row[5] == a["org_id"] and row[6] == a[f"{who}_id"]
                    ), row
                    assert row[3] == "<denied>" and row[4] in (None, "null", "{}"), (
                        row
                    )  # nothing of the report in the refusal row

    def test_no_session_or_a_forged_one_is_401_and_writes_no_row(self, client, world, reader, tmp_path):
        from clinical.tests.test_w174_human_tool_read_api import STAFF_COOKIE

        flow = under_review(client, world, reader, tmp_path)
        before = len(_audit())
        baseline = _get(client, {}, "/exceptions/worklist")
        for cookies in ({}, {STAFF_COOKIE: "forged-or-expired"}):
            for suffix, _ in READS:
                response = _get(client, cookies, _url(flow["report_id"], suffix))
                assert response.status_code == 401 and response.json() == baseline.json(), suffix
        assert (
            _new(before) == []
        )  # with no tenant bound there is no organisation to file a row under, least of all `success`

    def test_a_patient_session_is_refused_on_staff_routes_and_writes_no_row(self, client, world, reader, tmp_path):
        flow = under_review(client, world, reader, tmp_path)
        patient = {PATIENT_COOKIE: _patient_cookie(reader, world, client)}
        before = len(_audit())
        for suffix, _ in READS:
            assert _get(client, patient, _url(flow["report_id"], suffix)).status_code == 401, suffix
        assert _new(before) == []

    def test_the_dao_without_a_session_organisation_binds_nothing(self, reader, world):
        """A caller that is not a staff Session at all is refused by the decorator before any lookup or row."""
        before = len(_audit())
        with pytest.raises(Exception):
            reader.read_report_status(None, uuid.uuid4())
        assert _new(before) == []


class TestTheAuditWriteIsPartOfTheRead:
    def test_a_failing_audit_write_fails_the_read_and_serves_nothing(
        self, world, reader, client, tmp_path, monkeypatch
    ):
        flow = under_review(client, world, reader, tmp_path)
        report, who = uuid.UUID(flow["report_id"]), world["a"]["auditor"]
        original = DataAccess._write_audit_entry

        def broken(self, action, *args, **kwargs):
            if action in ACTIONS:
                raise RuntimeError("audit store unavailable")
            return original(self, action, *args, **kwargs)

        monkeypatch.setattr(DataAccess, "_write_audit_entry", broken)
        before = len(_audit())
        for call in (reader.read_report_status, reader.read_report_revision, reader.read_signoff_state):
            with pytest.raises(RuntimeError, match="audit store unavailable"):
                call(who, report)  # nothing is returned: no report is served unrecorded
        monkeypatch.setattr(DataAccess, "_write_audit_entry", original)
        assert _new(before) == []
        # and the connection is usable again: the next read succeeds and is recorded
        assert reader.read_report_status(who, report)["state"] == "under_review"
        assert [(r[0], r[1]) for r in _new(before)] == [("report_status_read", "success")]


class TestPatientPortalIsUnchanged:
    def test_a_patient_reading_an_unknown_report_gets_the_portal_refusal_and_no_staff_report_row(
        self, client, world, reader, tmp_path
    ):
        flow = under_review(client, world, reader, tmp_path)
        patient = {PATIENT_COOKIE: _patient_cookie(reader, world, client)}
        before = len(_audit())
        own_unreleased = client.get(f"/portal/me/reports/{flow['report_id']}", cookies=patient)
        invented = client.get(f"/portal/me/reports/{NOWHERE}", cookies=patient)
        assert own_unreleased.status_code == invented.status_code == 401
        assert (
            own_unreleased.content == invented.content
        )  # one refusal: an unreleased report is indistinguishable from nothing
        assert (
            _new(before) == []
        )  # the portal is not a staff report read; its audit rules (withdrawn notices) are unchanged
        assert flow["report_id"] not in own_unreleased.text
