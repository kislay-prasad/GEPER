"""
HTTP surface of RPT-01 (the final signed report, generated and stored by the server, served byte for byte) and RPT-04 (the formal
post-retraction clinical review). Real database, real sessions; the renderer is a counting fake except in
test_stab_rpt01_final_report.py::TestTheRealRenderer.
"""

from __future__ import annotations

import hashlib

import pytest

from clinical import final_report
from clinical.admin_endpoints import ADMIN_FORBIDDEN, ADMIN_NOT_FOUND
from clinical.final_report import FinalReportRendererUnavailable, FinalReportRenderFailed, RenderedFinalReport
from clinical.tests.test_w162_registration_and_consent import NOWHERE, PASSWORD, STAFF_COOKIE, _account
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

FULL, SHORT, RESULTS = b"%PDF-1.4 route full", b"%PDF-1.4 route short", b'{"review_status": "reviewed"}'


@pytest.fixture()
def memory_store(monkeypatch):
    """D-07: the immutable store the HTTP app's per-request DataAccess writes final artefacts to (a test double, not a provider)."""
    from clinical.artifact_store import InMemoryObjectStore
    from clinical.data_access import DataAccess

    store = InMemoryObjectStore()
    monkeypatch.setattr(DataAccess, "_artifact_settings", lambda self: (store, 7))
    return store


@pytest.fixture()
def fake(monkeypatch, memory_store):
    calls = []
    calls_store = memory_store  # noqa: F841 -- the store fixture must be active for every test that uses the renderer fake

    def render(payload):
        calls.append(payload)
        return RenderedFinalReport(RESULTS, FULL, SHORT, "c" * 64, "fake/1")

    monkeypatch.setattr(final_report, "render_final_report", render)
    monkeypatch.setattr(final_report, "renderer_available", lambda: True)
    return calls


def _approved_report(client, world, reader, tmp_path):
    """An approved report whose signer has a complete identity record (the final report prints it)."""
    flow = under_review(client, world, reader, tmp_path)
    with __import__("psycopg").connect(__import__("os").environ["CLINICAL_DSN"]) as c, c.cursor() as cur:
        cur.execute(
            "UPDATE users SET full_name = 'Dr. Route Approver', registration_number = 'R-1', hospital = 'H' WHERE user_id = %s",
            (str(world["a"]["approver_id"]),),
        )
    done = _post(
        client,
        _cookie(client, world, "approver"),
        f"/review/reports/{flow['report_id']}/approval",
        approval_body(flow["report_id"]),
    )
    assert done.status_code == 204, done.text
    return flow["report_id"]


# ── RPT-01 ──


def test_renderer_status_is_for_approvers_and_reports_availability(client, world, fake, monkeypatch):
    assert client.get("/review/final-report/renderer-status", cookies=_cookie(client, world, "approver")).json() == {
        "available": True
    }
    monkeypatch.setattr(final_report, "renderer_available", lambda: False)
    assert client.get("/review/final-report/renderer-status", cookies=_cookie(client, world, "approver")).json() == {
        "available": False
    }
    assert (
        client.get("/review/final-report/renderer-status", cookies=_cookie(client, world, "interpreter")).status_code
        == 403
    )


def test_the_signing_approver_generates_the_final_report_once_and_downloads_are_byte_for_byte(
    client, world, reader, tmp_path, fake
):
    report = _approved_report(client, world, reader, tmp_path)
    approver = _cookie(client, world, "approver")
    path = f"/review/reports/{report}/final-report"
    assert _post(client, _cookie(client, world, "interpreter"), path).status_code == 403
    first = _post(client, approver, path)
    assert first.status_code == 201 and first.json()["created"] is True
    again = _post(client, approver, path)
    assert again.status_code == 200 and again.json()["created"] is False and len(fake) == 1
    record = client.get(
        f"/review/reports/{report}/final-report-record", cookies=_cookie(client, world, "auditor")
    ).json()
    assert record["document_sha256"] and record["document_sha256"] not in (
        record["full_pdf_sha256"],
        record["short_pdf_sha256"],
    )
    for kind, expected in (("full-pdf", FULL), ("short-pdf", SHORT), ("results-json", RESULTS)):
        for who in ("auditor", "interpreter", "approver"):
            response = client.get(f"{path}/{kind}", cookies=_cookie(client, world, who))
            assert response.status_code == 200 and response.content == expected, (kind, who)
            assert response.headers["X-Content-SHA256"] == hashlib.sha256(expected).hexdigest()
            assert response.headers["Cache-Control"] == "no-store"
    assert client.get(f"{path}/full-pdf", cookies=_cookie(client, world, "orderer")).status_code == 403
    assert client.get(f"{path}/markdown", cookies=approver).status_code == 404


def test_no_final_report_before_approval_and_not_across_organisations(client, world, reader, tmp_path, fake):
    flow = under_review(client, world, reader, tmp_path)
    approver = _cookie(client, world, "approver")
    assert _post(client, approver, f"/review/reports/{flow['report_id']}/final-report").status_code == 400
    assert client.get(f"/review/reports/{flow['report_id']}/final-report-record", cookies=approver).status_code == 404
    report = _approved_report(client, world, reader, tmp_path)
    assert _post(client, approver, f"/review/reports/{report}/final-report").status_code == 201
    other = _cookie(client, world, "approver", tag="b")
    foreign = client.get(f"/review/reports/{report}/final-report/full-pdf", cookies=other)
    nothing = client.get(f"/review/reports/{NOWHERE}/final-report/full-pdf", cookies=other)
    assert (
        (foreign.status_code, foreign.json())
        == (nothing.status_code, nothing.json())
        == (404, {"detail": ADMIN_NOT_FOUND})
    )
    assert _post(client, other, f"/review/reports/{report}/final-report").status_code == 404
    assert len(fake) == 1


def test_renderer_problems_are_coded_leave_the_approval_and_are_recoverable(
    client, world, reader, tmp_path, fake, monkeypatch
):
    report = _approved_report(client, world, reader, tmp_path)
    approver = _cookie(client, world, "approver")
    path = f"/review/reports/{report}/final-report"

    def down(payload):
        raise FinalReportRendererUnavailable("not installed")

    monkeypatch.setattr(final_report, "render_final_report", down)
    response = _post(client, approver, path)
    assert response.status_code == 503 and response.json()["code"] == "final_report_renderer_unavailable"

    def broken(payload):
        raise FinalReportRenderFailed("exit 1")

    monkeypatch.setattr(final_report, "render_final_report", broken)
    response = _post(client, approver, path)
    assert response.status_code == 502 and response.json()["code"] == "final_report_render_failed"
    assert _rows("SELECT count(*) FROM report_final_artifacts")[0][0] == 0
    assert _rows("SELECT state FROM reports WHERE id = %s", (report,))[0][0] == "approved"
    monkeypatch.setattr(
        final_report, "render_final_report", lambda p: RenderedFinalReport(RESULTS, FULL, SHORT, "c" * 64, "f")
    )
    assert _post(client, approver, path).status_code == 201


def test_a_corrupted_stored_artefact_is_a_coded_500_and_the_bytes_are_not_served(
    client, world, reader, tmp_path, fake, memory_store
):
    report = _approved_report(client, world, reader, tmp_path)
    approver = _cookie(client, world, "approver")
    assert _post(client, approver, f"/review/reports/{report}/final-report").status_code == 201
    import os

    import psycopg

    with psycopg.connect(os.environ["CLINICAL_DSN"]) as c, c.cursor() as cur:
        cur.execute("SELECT full_pdf_key, full_pdf_version_id FROM report_final_artifacts")
        full_key, full_version = cur.fetchone()
    # an operator with storage-admin access replaces the stored version out of band; the recorded hash is untouched
    memory_store.tamper_for_test(full_key, full_version, b"%PDF-corrupt")
    response = client.get(f"/review/reports/{report}/final-report/full-pdf", cookies=approver)
    assert response.status_code == 500 and response.json()["code"] == "final_report_integrity_failure"
    assert b"corrupt" not in response.content


# ── RPT-04 ──


@pytest.fixture()
def retracted(client, world, reader, tmp_path, dao, conn):
    """A released then retracted report (retracted by the Approver of org A) and a SECOND Approver who can review it."""
    flow = under_review(client, world, reader, tmp_path)
    approver = _cookie(client, world, "approver")
    assert (
        _post(
            client, approver, f"/review/reports/{flow['report_id']}/approval", approval_body(flow["report_id"])
        ).status_code
        == 204
    )
    assert _post(client, approver, f"/review/reports/{flow['report_id']}/release").status_code == 201
    retraction = reader.retract_report(
        world["a"]["approver"], __import__("uuid").UUID(flow["report_id"]), "route test retraction"
    )
    second_id, _ = _account(dao, conn, world["a"]["org_id"], "approver2@a.example", ("Approver",))
    return {"retraction": str(retraction), "second_id": str(second_id), "second_email": "approver2@a.example"}


def _second_cookie(client, world, retracted):
    from clinical.tests.test_w162_registration_and_consent import _staff_cookie

    return {STAFF_COOKIE: _staff_cookie(client, world["a"]["org_id"], retracted["second_email"])}


def test_the_review_is_owed_assigned_and_completed_over_http_with_its_history(client, world, retracted):
    retraction, base = retracted["retraction"], "/review/retractions/" + retracted["retraction"]
    auditor = _cookie(client, world, "auditor")
    listed = client.get("/review/retraction-reviews", cookies=auditor).json()["reviews"]
    assert [(r["retraction_id"], r["status"]) for r in listed] == [(retraction, "pending_assignment")]
    approver = _cookie(client, world, "approver")  # the retractor
    own = _post(client, approver, f"{base}/review-assignment", {"assignee_id": str(world["a"]["approver_id"])})
    assert own.status_code == 403 and "person who made the retraction" in own.json()["detail"]
    assert (
        _post(client, approver, f"{base}/review-assignment", {"assignee_id": retracted["second_id"]}).status_code == 201
    )
    second = _second_cookie(client, world, retracted)
    assert (
        _post(client, approver, f"{base}/review-completion", {"outcome": "confirmed", "note": "n"}).status_code == 403
    )
    assert _post(client, second, f"{base}/review-completion", {"outcome": "bogus", "note": "n"}).status_code == 400
    done = _post(
        client,
        second,
        f"{base}/review-completion",
        {"outcome": "confirmed_with_follow_up", "note": "Reviewed; re-contact."},
    )
    assert done.status_code == 201
    history = client.get(f"{base}/review-history", cookies=auditor).json()
    assert history["status"] == "completed" and [e["event"] for e in history["events"]] == [
        "opened",
        "assigned",
        "completed",
    ]
    assert (
        history["events"][-1]["actor_id"] == retracted["second_id"]
        and history["events"][-1]["outcome"] == "confirmed_with_follow_up"
    )
    assert (
        client.get("/review/retraction-reviews?state=completed", cookies=auditor).json()["reviews"][0]["status"]
        == "completed"
    )
    assert client.get("/review/retraction-reviews", cookies=auditor).json()["reviews"] == []


def test_review_routes_are_role_gated_organisation_scoped_and_reject_bad_input(client, world, retracted):
    base = "/review/retractions/" + retracted["retraction"]
    for who in ("interpreter", "orderer", "nobody"):
        assert client.get("/review/retraction-reviews", cookies=_cookie(client, world, who)).status_code == 403
        assert (
            _post(
                client,
                _cookie(client, world, who),
                f"{base}/review-assignment",
                {"assignee_id": retracted["second_id"]},
            ).status_code
            == 403
        )
    auditor = _cookie(client, world, "auditor")
    assert (
        _post(client, auditor, f"{base}/review-assignment", {"assignee_id": retracted["second_id"]}).status_code == 403
    )
    other = _cookie(client, world, "approver", tag="b")
    foreign = client.get(f"{base}/review-history", cookies=other)
    nothing = client.get(f"/review/retractions/{NOWHERE}/review-history", cookies=other)
    assert (
        (foreign.status_code, foreign.json())
        == (nothing.status_code, nothing.json())
        == (404, {"detail": ADMIN_NOT_FOUND})
    )
    approver = _cookie(client, world, "approver")
    assert (
        _post(
            client, approver, f"{base}/review-assignment", {"assignee_id": str(world["a"]["interpreter_id"])}
        ).status_code
        == 400
    )
    assert client.get("/review/retraction-reviews?state=bogus", cookies=auditor).status_code == 400
    assert (
        _post(
            client, approver, f"{base}/review-assignment", {"assignee_id": retracted["second_id"], "org_id": "x"}
        ).status_code
        == 422
    )
    assert PASSWORD and ADMIN_FORBIDDEN
