"""ONB-49: three read-only review routes answered 200 for ANY report id, including an invented one and another organisation's.

    GET  /review/reports/{id}/disagreements
    GET  /review/reports/{id}/review-history
    POST /review/reports/{id}/presented-artifacts/verification

A 200 with empty content cannot be told apart from "the report exists and nothing is recorded". No data leaked (the queries are organisation-scoped),
but the surface's standing rule (test_stab_overnight_review_routes.py) is that another organisation's report is the SAME 404 as one that does not
exist. The data layer now raises NotFoundError after the role check, and the handlers map it to the one 404 body. Real database, real cookies.
"""

from __future__ import annotations

import pytest

from clinical.admin_endpoints import ADMIN_FORBIDDEN, ADMIN_NOT_FOUND
from clinical.tests.test_stab_overnight_review_routes import (
    NOWHERE,
    _cookie,
    _post,
    client,
    clinical_dsn,
    conn,
    dao,
    draft_report,
    reader,
    reset_the_login_throttle,
    under_review,
    world,
)

__fixtures__ = (client, clinical_dsn, conn, dao, draft_report, reader, reset_the_login_throttle, world)  # noqa: F401

READERS = ("approver", "auditor", "interpreter", "admin")
HASH = {"results_json_sha256": "0" * 64}


def _three(client, cookies, report_id):
    return (
        client.get(f"/review/reports/{report_id}/disagreements", cookies=cookies),
        client.get(f"/review/reports/{report_id}/review-history", cookies=cookies),
        _post(client, cookies, f"/review/reports/{report_id}/presented-artifacts/verification", HASH),
    )


@pytest.mark.parametrize("who", READERS)
def test_an_invented_report_id_is_one_404_on_all_three_routes(client, world, who):
    for response in _three(client, _cookie(client, world, who), NOWHERE):
        assert response.status_code == 404 and response.json()["detail"] == ADMIN_NOT_FOUND, response.text


def test_another_organisations_report_is_byte_identical_to_an_invented_one(client, world, reader, tmp_path):
    flow = under_review(client, world, reader, tmp_path)  # a real report of organisation A
    other_org = _cookie(client, world, "approver", tag="b")
    foreign = _three(client, other_org, flow["report_id"])
    invented = _three(client, other_org, NOWHERE)
    for real_foreign, nothing in zip(foreign, invented):
        assert real_foreign.status_code == nothing.status_code == 404
        assert real_foreign.content == nothing.content, (real_foreign.text, nothing.text)


def test_an_existing_report_with_nothing_recorded_is_still_a_200(client, world, reader, tmp_path):
    flow = under_review(client, world, reader, tmp_path)
    for who in READERS:
        cookies = _cookie(client, world, who)
        listed, history, verification = _three(client, cookies, flow["report_id"])
        assert listed.status_code == 200 and listed.json()["open_disagreements"] == [], (who, listed.text)
        assert history.status_code == 200 and history.json()["returns"] == [], (who, history.text)
        assert verification.status_code == 200 and verification.json()["recorded"] is False, (who, verification.text)


def test_the_role_gate_still_comes_before_the_existence_check(client, world):
    """A role that may not read these routes gets the 403 even for an invented id: the 404 never reveals anything to the wrong role."""
    for who in ("orderer",):
        for response in _three(client, _cookie(client, world, who), NOWHERE):
            assert response.status_code == 403 and response.json()["detail"] == ADMIN_FORBIDDEN, (who, response.text)


def test_no_session_is_still_the_authentication_refusal(client, world):
    for response in (
        client.get(f"/review/reports/{NOWHERE}/disagreements"),
        client.get(f"/review/reports/{NOWHERE}/review-history"),
        client.post(f"/review/reports/{NOWHERE}/presented-artifacts/verification", json=HASH),
    ):
        assert response.status_code == 401, response.text


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
