"""
RPT-13 (FOUNDER DECISION, Option A): IMMEDIATE, CONTROLLED REPORT-RETRACTION PROPAGATION. This file is the SERVER half (the local-files
half is geper/tests/test_rpt13_local_revocation.py).

  (a) REVOKE every GEPER-hosted way to reach a retracted report's content. There is NO link, token, share URL or presigned URL issuer in
      this platform (a structural test below fails the day one appears); the ways in are the patient-portal reads (already withdrawn:
      DATA-16 / RPT-19, covered by test_closure_data16_rpt19_withdrawn_reports.py) and the staff artefact download. The download now
      refuses a retracted report on the NEXT request of the SAME session.
  (b) BLOCK future exports: the download, a release to ANY consumer (this REPLACES ruling E3, "the gate permits delivery of a retracted
      report"; the tests that pinned E3 were re-authored with a comment) and the delivery gate `require_release`. Fixed, non-clinical
      sentence. (The local LIMS export gate is in the local file.)
  (c) NOTIFY recipients as a DURABLE, TRACKED, AUDITED obligation: one debt per prior consumer, created in the SAME transaction as the
      retraction; the worklist lists every prior consumer with age and an overdue flag; the loop cannot be closed on a bare click (a
      delivery and an acknowledgement each need a note saying how and to whom, in order, once each). No outbound transport exists: STILL
      NEEDED FROM THE HOSPITAL, a delivery channel (BLOCKED BY INFRASTRUCTURE).
  (d) PRESERVE the original artefacts for audit: nothing is deleted or altered (bytes, hashes, content seal verify before and after), and
      an AUDIT-ONLY read path (Auditor or Administrator, audited, marked RETRACTED / WITHDRAWN, an envelope and not a document) still
      serves the original signed bytes so audit can verify their hash.

TIMELINE: released and exportable -> retracted -> every path refused on the very next request of the same session. Cross-organisation,
unauthorised roles and negative controls are in the classes below.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import pathlib
import re

import pytest

from clinical import final_report
from clinical.admin_endpoints import ADMIN_NOT_FOUND
from clinical.data_access import (
    RETRACTED_AUDIT_COPY_NOTICE,
    RETRACTED_REPORT_REFUSAL,
    RETRACTION_NOTIFICATION_OVERDUE_AFTER_HOURS,
    AuthorizationError,
    ReportRetractedError,
)
from clinical.final_report import RenderedFinalReport
from clinical.tests.test_w162_registration_and_consent import NOWHERE, STAFF_COOKIE
from clinical.tests.test_w168_review_workflow import (
    _cookie,
    _post,
    _rows,
    approval_body,
    client,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    under_review,
    world,
)

__fixtures__ = (client, clinical_dsn, conn, dao, reader, reset_the_login_throttle, world)  # noqa: F401

FULL, SHORT, RESULTS = b"%PDF-1.4 rpt13 full", b"%PDF-1.4 rpt13 short", b'{"review_status": "reviewed", "rpt13": true}'
KINDS = (("results-json", RESULTS), ("full-pdf", FULL), ("short-pdf", SHORT))
REASON = "rpt13-clinical-reason-that-must-never-appear-in-a-refusal"
CLINICAL_DIR = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture()
def memory_store(monkeypatch):
    from clinical.artifact_store import InMemoryObjectStore
    from clinical.data_access import DataAccess

    store = InMemoryObjectStore()
    monkeypatch.setattr(DataAccess, "_artifact_settings", lambda self: (store, 7))
    return store


@pytest.fixture()
def fake(monkeypatch, memory_store):
    def render(payload):
        return RenderedFinalReport(RESULTS, FULL, SHORT, "c" * 64, "fake/1")

    monkeypatch.setattr(final_report, "render_final_report", render)
    monkeypatch.setattr(final_report, "renderer_available", lambda: True)
    return memory_store


def _published(client, world, reader, tmp_path, tag="a", release=True):
    """An approved report with its server-stored final artefacts, released to the patient portal: the state in which everything is
    exportable."""
    flow = under_review(client, world, reader, tmp_path, tag)
    with __import__("psycopg").connect(__import__("os").environ["CLINICAL_DSN"]) as c, c.cursor() as cur:
        cur.execute(
            "UPDATE users SET full_name = 'Dr. Rpt13 Approver', registration_number = 'R-13', hospital = 'H' WHERE user_id = %s",
            (str(world[tag]["approver_id"]),),
        )
    approver = _cookie(client, world, "approver", tag)
    done = _post(client, approver, f"/review/reports/{flow['report_id']}/approval", approval_body(flow["report_id"]))
    assert done.status_code == 204, done.text
    report = flow["report_id"]
    assert _post(client, approver, f"/review/reports/{report}/final-report").status_code == 201
    if release:
        assert _post(client, approver, f"/review/reports/{report}/release").status_code == 201
    return report


def _retract(client, world, report, tag="a"):
    response = client.post(
        f"/admin/reports/{report}/retraction", json={"reason": REASON}, cookies=_cookie(client, world, "approver", tag)
    )
    assert response.status_code == 201, response.text
    return response.json()["retraction_id"]


def _download(client, world, who, report, kind, tag="a"):
    return client.get(f"/review/reports/{report}/final-report/{kind}", cookies=_cookie(client, world, who, tag))


def _audit(client, world, who, report, kind, tag="a"):
    return client.get(f"/review/reports/{report}/retracted-final-report/{kind}", cookies=_cookie(client, world, who, tag))


STAFF_READERS = ("approver", "auditor", "interpreter", "admin")


# ═══ THE TIMELINE ══════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheTimelineReleasedThenRetractedThenEverythingRefused:
    def test_before_the_retraction_every_path_works_and_after_it_every_path_refuses_on_the_next_request(
        self, client, world, reader, tmp_path, fake
    ):
        report = _published(client, world, reader, tmp_path)

        # ── BEFORE: released and exportable ──
        for who in STAFF_READERS:
            for kind, expected in KINDS:
                response = _download(client, world, who, report, kind)
                assert response.status_code == 200 and response.content == expected, (who, kind)
        record_before = client.get(
            f"/review/reports/{report}/final-report-record", cookies=_cookie(client, world, "auditor")
        ).json()
        assert reader.verify_report_integrity(world["a"]["admin"], __import__("uuid").UUID(report)) is True
        stored_before = _rows(
            "SELECT results_json_sha256, full_pdf_sha256, short_pdf_sha256, content_hash FROM report_final_artifacts WHERE report_id = %s",
            (report,),
        )
        # a staff session held open ACROSS the retraction (the same cookie is used before and after)
        approver_cookie = _cookie(client, world, "approver")
        assert client.get(f"/review/reports/{report}/final-report/full-pdf", cookies=approver_cookie).status_code == 200

        # ── THE RETRACTION ──
        retraction_id = _retract(client, world, report)

        # ── AFTER: the very next request of the very same session ──
        assert client.get(f"/review/reports/{report}/final-report/full-pdf", cookies=approver_cookie).status_code == 409
        for who in STAFF_READERS:
            for kind, expected in KINDS:
                response = _download(client, world, who, report, kind)
                assert response.status_code == 409, (who, kind)
                body = response.json()
                assert body == {"detail": RETRACTED_REPORT_REFUSAL, "code": "report_retracted"}
                assert REASON not in response.text and expected not in response.content
                assert response.headers["Cache-Control"] == "no-store"
        # a release (to the portal, over HTTP) of a retracted report that was never released is refused with the same fixed sentence,
        # and writes nothing (the report above was already released, which has its own, earlier refusal)
        unreleased = _published(client, world, reader, tmp_path, release=False)
        _retract(client, world, unreleased)
        before_rows = _rows("SELECT count(*) FROM release_events WHERE report_id = %s", (unreleased,))
        refused = _post(client, approver_cookie, f"/review/reports/{unreleased}/release")
        assert refused.status_code == 409 and refused.json() == {"detail": RETRACTED_REPORT_REFUSAL, "code": "report_retracted"}
        assert _rows("SELECT count(*) FROM release_events WHERE report_id = %s", (unreleased,)) == before_rows == [(0,)]
        assert _post(client, approver_cookie, f"/review/reports/{report}/release").status_code == 400  # already released: still refused
        # ...and so is a release to ANY other consumer (a LIMS, an external recipient) through the domain method
        with pytest.raises(ReportRetractedError, match="withdrawn"):
            reader._release_report(world["a"]["approver"], __import__("uuid").UUID(report), "LIMS", world["a"]["approver"].user_id)
        with pytest.raises(ReportRetractedError):
            reader.require_release(world["a"]["approver"], __import__("uuid").UUID(report))

        # ── PRESERVED, NOT ALTERED: stored hashes and the seal are unchanged; the integrity check still passes ──
        assert (
            _rows(
                "SELECT results_json_sha256, full_pdf_sha256, short_pdf_sha256, content_hash FROM report_final_artifacts WHERE report_id = %s",
                (report,),
            )
            == stored_before
        )
        assert client.get(
            f"/review/reports/{report}/final-report-record", cookies=_cookie(client, world, "auditor")
        ).json() == record_before
        assert reader.verify_report_integrity(world["a"]["admin"], __import__("uuid").UUID(report)) is True
        assert _rows("SELECT count(*) FROM report_retractions WHERE report_id = %s", (report,)) == [(1,)]
        assert retraction_id

    def test_the_refusals_are_audited(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        assert _download(client, world, "auditor", report, "full-pdf").status_code == 409
        rows = _rows(
            "SELECT outcome, user_id FROM audit_log WHERE action = 'final_report_downloaded' AND details->>'report_id' = %s "
            "ORDER BY log_id",
            (report,),
        )
        # the refusal is on the record as an `error` outcome for THIS user and report; no success row exists for the retracted read
        assert [o for o, _u in rows] == ["error"] and str(rows[0][1]) == str(world["a"]["auditor_id"]), rows


# ═══ THE AUDIT-ONLY READ PATH ══════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheAuditOnlyReadPath:
    def test_audit_can_still_read_the_original_signed_bytes_and_verify_their_hash(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        for who in ("auditor", "admin"):
            for kind, expected in KINDS:
                response = _audit(client, world, who, report, kind)
                assert response.status_code == 200, (who, kind, response.text)
                body = response.json()
                original = base64.b64decode(body["content_base64"])
                assert original == expected  # BYTE IDENTITY with what was signed and stored
                assert hashlib.sha256(original).hexdigest() == body["sha256"] == response.headers["X-Content-SHA256"]
                assert body["size"] == len(expected)
                assert (body["status"], body["audit_only"], body["notice"]) == ("RETRACTED", True, RETRACTED_AUDIT_COPY_NOTICE)
                assert response.headers["X-Report-Status"] == "RETRACTED-WITHDRAWN"
                assert response.headers["X-Audit-Copy-Only"] == "true" and response.headers["Cache-Control"] == "no-store"
                assert response.headers["content-type"].startswith("application/json"), "an envelope, never the document's own media type"
                assert response.content != expected and not response.content.startswith(b"%PDF")  # not usable as an export
        recorded = client.get(f"/review/reports/{report}/final-report-record", cookies=_cookie(client, world, "auditor")).json()
        for kind, expected in KINDS:
            body = _audit(client, world, "auditor", report, kind).json()
            assert body["sha256"] == recorded[kind.replace("-", "_") + "_sha256"]

    def test_every_audit_read_is_audited_with_who_and_which_artefact(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        assert _audit(client, world, "auditor", report, "short-pdf").status_code == 200
        rows = _rows(
            "SELECT user_id, outcome, details FROM audit_log WHERE action = 'retracted_final_report_audit_read' AND resource_id = %s",
            (report,),
        )
        assert len(rows) == 1 and rows[0][1] == "success"
        assert str(rows[0][0]) == str(world["a"]["auditor_id"]) and rows[0][2]["kind"] == "short-pdf"

    @pytest.mark.parametrize("who", ["approver", "interpreter", "orderer", "labtech", "nobody"])
    def test_only_an_auditor_or_an_administrator_may_use_it(self, client, world, reader, tmp_path, fake, who):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        assert _audit(client, world, who, report, "full-pdf").status_code == 403
        assert client.get(f"/review/reports/{report}/retracted-final-report/full-pdf").status_code == 401

    def test_it_serves_only_a_retracted_report(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        response = _audit(client, world, "auditor", report, "full-pdf")
        assert response.status_code == 400 and "not retracted" in response.json()["detail"]
        assert FULL not in response.content

    def test_another_organisations_auditor_gets_the_same_refusal_as_for_a_report_that_does_not_exist(
        self, client, world, reader, tmp_path, fake
    ):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        for who in ("auditor", "admin"):
            foreign = _audit(client, world, who, report, "full-pdf", tag="b")
            nothing = _audit(client, world, who, NOWHERE, "full-pdf", tag="b")
            assert (foreign.status_code, foreign.json()) == (nothing.status_code, nothing.json()) == (404, {"detail": ADMIN_NOT_FOUND})
        # and the other organisation cannot reach it through the normal route either
        assert _download(client, world, "auditor", report, "full-pdf", tag="b").status_code == 404

    def test_an_unknown_artefact_kind_is_a_404(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        assert _audit(client, world, "auditor", report, "markdown").status_code == 404

    def test_a_tampered_stored_object_is_never_served_even_to_audit(self, client, world, reader, tmp_path, fake):
        report = _published(client, world, reader, tmp_path)
        _retract(client, world, report)
        ((key, version),) = _rows(
            "SELECT full_pdf_key, full_pdf_version_id FROM report_final_artifacts WHERE report_id = %s", (report,)
        )
        fake._objects[(key, version)] = b"tampered"  # the in-memory double's object, changed behind the application's back
        response = _audit(client, world, "auditor", report, "full-pdf")
        assert response.status_code == 500 and response.json()["code"] == "final_report_integrity_failure"
        assert b"tampered" not in response.content


# ═══ THE NOTIFICATION OBLIGATION ═══════════════════════════════════════════════════════════════════════════════════════════════


class TestTheNotificationObligation:
    def test_one_debt_per_prior_consumer_is_created_in_the_same_transaction_and_listed(self, client, world, reader, tmp_path, fake):
        import uuid

        report = _published(client, world, reader, tmp_path)  # released to the portal
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "Apollo LIMS", world["a"]["approver"].user_id)
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "dr.mehta@referrer.example", world["a"]["approver"].user_id)
        _retract(client, world, report)
        rows = _rows(
            "SELECT n.consumer, n.status, n.created_at = r.retracted_at FROM retraction_notifications n "
            "JOIN report_retractions r ON r.id = n.retraction_id WHERE r.report_id = %s ORDER BY n.consumer",
            (report,),
        )
        assert [(c, s) for c, s, _ in rows] == [
            ("Apollo LIMS", "notification_owed"),
            ("dr.mehta@referrer.example", "notification_owed"),
            ("patient_portal", "notification_owed"),
        ]
        assert all(same for _c, _s, same in rows), "created in the SAME transaction (same instant) as the retraction"
        listed = client.get("/review/retraction-notifications", cookies=_cookie(client, world, "auditor")).json()
        listed = listed["notifications"]
        assert sorted(r["consumer"] for r in listed if str(r["report_id"]) == report) == [
            "Apollo LIMS",
            "dr.mehta@referrer.example",
            "patient_portal",
        ]
        assert all(r["state"] == "owed" and r["overdue"] is False and isinstance(r["age_seconds"], int) for r in listed)

    def test_the_worklist_flags_an_open_obligation_as_overdue_after_the_operating_default_and_never_a_completed_one(
        self, client, world, reader, tmp_path, fake
    ):
        import datetime

        import uuid

        report = _published(client, world, reader, tmp_path)
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "Apollo LIMS", world["a"]["approver"].user_id)
        _retract(client, world, report)
        late = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=RETRACTION_NOTIFICATION_OVERDUE_AFTER_HOURS + 1)

        class Later:
            def now(self):
                return late

        auditor = world["a"]["auditor"]
        reader._clock = Later()
        rows = [r for r in reader.list_retraction_notifications(auditor, state="all") if str(r["report_id"]) == report]
        assert rows and all(r["overdue"] is True and r["age_seconds"] > RETRACTION_NOTIFICATION_OVERDUE_AFTER_HOURS * 3600 for r in rows)
        approver = world["a"]["approver"]
        target = next(r for r in rows if r["consumer"] == "Apollo LIMS")["notification_id"]
        reader.record_retraction_notification_event(approver, target, "delivered", "telephoned the LIMS administrator, Mr R")
        reader.record_retraction_notification_event(approver, target, "acknowledged", "Mr R confirmed by return call")
        still_open = {r["consumer"]: r["overdue"] for r in reader.list_retraction_notifications(auditor, state="all")
                      if str(r["report_id"]) == report}
        assert still_open["Apollo LIMS"] is True, "acknowledged is not completed: the obligation is open and overdue"
        reader.record_retraction_notification_event(approver, target, "completed", "LIMS record corrected")
        after = {r["consumer"]: (r["state"], r["overdue"]) for r in reader.list_retraction_notifications(auditor, state="all")
                 if str(r["report_id"]) == report}
        assert after["Apollo LIMS"] == ("completed", False)

    def test_a_notification_cannot_be_closed_without_a_recorded_delivery_and_acknowledgement(self, client, world, reader, tmp_path, fake):
        import uuid

        report = _published(client, world, reader, tmp_path)
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "Apollo LIMS", world["a"]["approver"].user_id)
        _retract(client, world, report)
        approver, auditor = world["a"]["approver"], world["a"]["auditor"]
        target = next(r for r in reader.list_retraction_notifications(auditor) if r["consumer"] == "Apollo LIMS")["notification_id"]
        with pytest.raises(ValueError, match="must be acknowledged before"):
            reader.record_retraction_notification_event(approver, target, "completed", "closed")  # skipping the loop
        with pytest.raises(ValueError, match="delivered before"):
            reader.record_retraction_notification_event(approver, target, "acknowledged", "x")
        for blank in (None, "", "   "):
            with pytest.raises(ValueError, match="note is required"):
                reader.record_retraction_notification_event(approver, target, "delivered", blank)
        reader.record_retraction_notification_event(approver, target, "delivered", "emailed by the lab manager, ticket 4411")
        with pytest.raises(ValueError, match="note is required"):
            reader.record_retraction_notification_event(approver, target, "acknowledged", " ")
        with pytest.raises(ValueError, match="already recorded as delivered"):
            reader.record_retraction_notification_event(approver, target, "delivered", "again")
        with pytest.raises(AuthorizationError):
            reader.record_retraction_notification_event(auditor, target, "acknowledged", "read-only role")
        # append-only: nothing was edited or removed along the way
        events = _rows("SELECT event FROM retraction_notification_events WHERE notification_id = %s ORDER BY recorded_at", (str(target),))
        assert events == [("delivered",)]

    def test_each_notification_event_is_audited(self, client, world, reader, tmp_path, fake):
        import uuid

        report = _published(client, world, reader, tmp_path)
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "Apollo LIMS", world["a"]["approver"].user_id)
        _retract(client, world, report)
        target = next(r for r in reader.list_retraction_notifications(world["a"]["auditor"]) if r["consumer"] == "Apollo LIMS")
        reader.record_retraction_notification_event(world["a"]["approver"], target["notification_id"], "delivered", "by telephone")
        rows = _rows(
            "SELECT outcome, details FROM audit_log WHERE action = 'retraction_notification_event' AND resource_id = %s",
            (str(target["notification_id"]),),
        )
        assert [(o, d["event"]) for o, d in rows] == [("success", "delivered")]

    def test_the_debts_and_the_retraction_are_ONE_transaction_neither_without_the_other(self, client, world, reader, tmp_path, fake, monkeypatch):
        """If the debts cannot be written, the retraction is NOT recorded either (no half state: a retraction with no obligation, or an
        obligation with no retraction). The failure is injected at the debt writer; the retraction row must not exist afterwards."""
        import uuid

        report = _published(client, world, reader, tmp_path)
        reader._release_report(world["a"]["approver"], uuid.UUID(report), "Apollo LIMS", world["a"]["approver"].user_id)

        def boom(*args, **kwargs):
            raise RuntimeError("injected: the notification debts could not be written")

        with monkeypatch.context() as local:
            local.setattr(reader, "_record_retraction_notification_debts", boom)
            with pytest.raises(RuntimeError, match="injected"):
                reader.retract_report(world["a"]["approver"], uuid.UUID(report), REASON)
        assert _rows("SELECT count(*) FROM report_retractions WHERE report_id = %s", (report,)) == [(0,)]
        assert _rows("SELECT count(*) FROM retraction_review_events e JOIN report_retractions r ON r.id = e.retraction_id WHERE r.report_id = %s", (report,)) == [(0,)]
        # and the report was NOT left half-retracted: it still downloads
        assert _download(client, world, "approver", report, "full-pdf").status_code == 200

    def test_a_retraction_with_no_prior_consumer_still_records_and_owes_nothing(self, client, world, reader, tmp_path, fake):
        flow = under_review(client, world, reader, tmp_path)
        approver = _cookie(client, world, "approver")
        assert _post(client, approver, f"/review/reports/{flow['report_id']}/approval", approval_body(flow["report_id"])).status_code == 204
        _retract(client, world, flow["report_id"])
        assert _rows("SELECT count(*) FROM retraction_notifications n JOIN report_retractions r ON r.id = n.retraction_id WHERE r.report_id = %s", (flow["report_id"],)) == [(0,)]


# ═══ STRUCTURE: no link issuer, and the byte readers are exactly the ones the retraction gate knows about ══════════════════════


class TestStructure:
    def test_the_platform_issues_no_link_token_or_presigned_url(self):
        """If this fails, a new way to reach report content has been added: it must be refused for a retracted report (RPT-13 a) and
        added to the timeline test above."""
        pattern = re.compile(r"presign|signed[_ ]url|share[_ ]link|download[_ ]url|temporary[_ ]url|generate_presigned|create_signed", re.I)
        offenders = []
        for path in CLINICAL_DIR.glob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if pattern.search(code) and not code.strip().startswith(('"', "'", "r\"", "f\"")):
                    offenders.append(f"{path.name}:{number}: {line.strip()[:100]}")
        assert offenders == [], offenders

    def test_only_two_methods_hand_stored_artefact_bytes_to_a_caller_and_both_know_about_retraction(self):
        source = (CLINICAL_DIR / "data_access.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("get_final_report_artifact", "get_retracted_final_report_for_audit"):
                assert "_read_retraction_row(" in (ast.get_source_segment(source, node) or ""), node.name
        returners = {
            n.name
            for n in ast.walk(tree)
            if isinstance(n, ast.FunctionDef)
            and "astore.verified_read(" in (ast.get_source_segment(source, n) or "")
            and not n.name.startswith("_")
        }
        # `reconcile_final_artifacts` reads objects only to compare them with their recorded hashes and returns counts, never bytes
        # the patient report (migration 0026) adds two, and each knows about retraction
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "get_patient_report_document":
                assert "_read_retraction_row(" in (ast.get_source_segment(source, node) or ""), node.name
            if isinstance(node, ast.FunctionDef) and node.name == "get_my_report_document":
                assert "PORTAL_REPORT_WITHDRAWN" in (ast.get_source_segment(source, node) or ""), node.name
        assert returners - {"reconcile_final_artifacts"} == {
            "get_final_report_artifact",
            "get_retracted_final_report_for_audit",
            "get_patient_report_document",
            "get_my_report_document",
        }, returners

    def test_the_audit_path_is_not_a_download_route(self):
        text = (CLINICAL_DIR / "review_endpoints.py").read_text(encoding="utf-8")
        start = text.index("def read_retracted_final_report_for_audit")
        body = text[start : text.index("# ─── D-07: legal holds", start)]
        assert "Content-Disposition" not in body and "media_type" not in body and "Response(" not in body.replace("JSONResponse(", "")


def test_the_staff_download_route_has_no_token_or_cookie_other_than_the_session(client, world, reader, tmp_path, fake):
    """There is nothing but the staff session to revoke: the download takes no query parameter or token that could outlive it."""
    report = _published(client, world, reader, tmp_path)
    response = _download(client, world, "approver", report, "full-pdf")
    assert response.status_code == 200
    assert not [h for h in response.headers if h.lower() in ("set-cookie", "location", "link")]
    assert client.get(f"/review/reports/{report}/final-report/full-pdf?token=abc&expires=1").status_code == 401
    _ = STAFF_COOKIE  # the one credential
