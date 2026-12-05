"""
clinical/tests/test_audit_outcome_refused_lookups.py
────────────────────────────────────────────────────
AUDIT OUTCOME SEMANTICS (BACKEND_FINAL_ACCEPTANCE 5.3 / 6.1).

THE DEFECT. A by-id staff lookup of a row that is not in the caller's organisation (foreign, absent and malformed all
read the same, by design) answers 404 -- and its audit row said `outcome = 'success'`, although the caller received
nothing. Likewise `login_failed` rows said `success` (the record was written) for a FAILED authentication.

THE RULE PROVED HERE. `audit_log.outcome` is free text with the canonical vocabulary success / denied / error (no CHECK
constraint, so no migration). A lookup that returns nothing is `denied`; a lookup that returns a row stays `success`; a
failed authentication is `denied`. In every case the HTTP answer is unchanged and the row carries only the caller's
own organisation, the id the caller supplied, and no details.

Fixtures and the two-organisation world are those of test_staff_read_endpoints (and through it w162).
"""

from __future__ import annotations

import json
import uuid

from clinical.tests import test_staff_read_endpoints as _staff
from clinical.tests.test_staff_read_endpoints import (
    NOT_FOUND,
    NOWHERE,
    STAFF_COOKIE,
    _audit,
    _get,
)

client = _staff.client
clinical_dsn = _staff.clinical_dsn
conn = _staff.conn
dao = _staff.dao
reader = _staff.reader
reset_the_login_throttle = _staff.reset_the_login_throttle
world = _staff.world
seeded = _staff.seeded

PASSWORD_WRONG = "definitely-not-the-password"


def _rows(conn, action):
    return _audit(conn, like=action)


class TestAFoundAndReturnedReadStaysSuccess:
    def test_own_rows_are_success(self, client, conn, world, seeded):
        a = world["a"]
        reads = [
            ("orderer", f"/clinic/patients/{seeded['patient']}", "staff_patient_read", seeded["patient"]),
            ("orderer", f"/clinic/orders/{seeded['order']}", "staff_order_read", seeded["order"]),
            ("orderer", f"/clinic/consents/{seeded['consent']}", "staff_consent_read", seeded["consent"]),
            ("orderer", f"/clinic/patients/{seeded['patient']}/consents", "staff_consent_list", seeded["patient"]),
            ("labtech", f"/lab/samples/{seeded['sample']}", "staff_sample_read", seeded["sample"]),
            ("admin", f"/admin/users/{a['approver_id']}", "staff_user_read", str(a["approver_id"])),
        ]
        for principal, path, action, rid in reads:
            before = len(_rows(conn, action))
            assert _get(client, world, principal, path).status_code == 200, path
            (row,) = _rows(conn, action)[before:]
            assert row[1] == "success" and row[3] == rid and row[5] == a["org_id"], (action, row)


class TestACrossTenantLookupIsRecordedAsDenied:
    def _cases(self, world, seeded):
        b = world["b"]
        return [
            ("orderer", "/clinic/patients/{}", seeded["b_patient"], "staff_patient_read"),
            ("orderer", "/clinic/orders/{}", seeded["b_order"], "staff_order_read"),
            ("orderer", "/clinic/consents/{}", seeded["b_consent"], "staff_consent_read"),
            ("orderer", "/clinic/patients/{}/consents", seeded["b_patient"], "staff_consent_list"),
            ("labtech", "/lab/samples/{}", seeded["b_sample"], "staff_sample_read"),
            ("admin", "/admin/users/{}", str(b["approver_id"]), "staff_user_read"),
        ]

    def test_http_answer_unchanged_audit_denied_under_callers_org_and_no_foreign_data(
        self, client, conn, world, seeded
    ):
        a, b = world["a"], world["b"]
        for principal, template, foreign, action in self._cases(world, seeded):
            real = _get(client, world, principal, template.format(foreign))
            invented = _get(client, world, principal, template.format(NOWHERE))
            # the response still does not distinguish a foreign id from an absent one
            assert real.status_code == invented.status_code == 404, template
            assert real.content == invented.content and real.json() == NOT_FOUND, template
            rows = _rows(conn, action)
            foreign_row, absent_row = rows[-2], rows[-1]
            for row, supplied in ((foreign_row, foreign), (absent_row, NOWHERE)):
                assert row[1] == "denied", (action, row)
                assert row[3] == supplied  # the id the caller itself supplied, nothing else
                assert row[4] == "{}"  # no details
                assert row[5] == a["org_id"] and row[5] != b["org_id"], row  # the caller's org, never the foreign one
                assert row[6] == a[f"{principal}_id"], row
            # the row of a foreign lookup is indistinguishable from the row of an absent one (bar the supplied id)
            assert foreign_row[:3] == absent_row[:3] and foreign_row[4:] == absent_row[4:]

    def test_no_foreign_tenant_data_reaches_the_audit_log(self, client, conn, world, seeded):
        for principal, template, foreign, _ in self._cases(world, seeded):
            _get(client, world, principal, template.format(foreign))
        dump = json.dumps(_audit(conn), default=str)
        b = world["b"]
        for secret in ("Patient B", "@b.example", str(b["org_id"]), str(b["orderer_id"]), str(b["admin_id"])):
            assert secret not in dump, secret

    def test_a_refusal_by_role_is_still_denied(self, client, conn, world, seeded):
        assert _get(client, world, "admin", f"/clinic/patients/{seeded['patient']}").status_code == 403
        assert _audit(conn)[-1][:2] == ("staff_patient_read", "denied")

    def test_exception_lookup_by_id_is_denied_when_nothing_is_returned(self, conn, world, dao):
        assert dao.get_exception_by_id(world["a"]["approver"], uuid.uuid4()) is None
        with conn.cursor() as cur:
            cur.execute("SELECT outcome FROM audit_log WHERE action = 'read_exception' ORDER BY log_id DESC LIMIT 1")
            assert cur.fetchone()[0] == "denied"
        conn.rollback()


class TestMissingTenantContext:
    def test_no_session_is_401_and_records_no_success_row_and_no_foreign_or_supplied_data(
        self, client, conn, world, seeded
    ):
        for cookies in (None, {STAFF_COOKIE: "forged-or-expired"}):
            before = len(_audit(conn))
            response = client.get(f"/clinic/patients/{seeded['b_patient']}", cookies=cookies)
            assert response.status_code == 401
            after = _audit(conn)[before:]
            # with no tenant bound there is no organisation to file a row under: nothing is written, least of all `success`
            assert [r for r in after if r[1] == "success"] == []
            assert seeded["b_patient"] not in json.dumps(after, default=str)


class TestAuthenticationFailure:
    def _login(self, client, org_id, email, password):
        from clinical.auth_endpoints import _LOGIN_THROTTLE

        _LOGIN_THROTTLE.reset()
        return client.post("/auth/login", json={"email": email, "org_id": str(org_id), "password": password})

    def test_a_failed_login_is_401_with_the_same_body_and_audited_as_denied(self, client, conn, world):
        a = world["a"]
        wrong = self._login(client, a["org_id"], a["orderer_email"], PASSWORD_WRONG)
        unknown = self._login(client, a["org_id"], "nobody-here@a.example", PASSWORD_WRONG)
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.content == unknown.content
        rows = _rows(conn, "login_failed")
        assert len(rows) >= 2 and {r[1] for r in rows} == {"denied"}
        assert PASSWORD_WRONG not in json.dumps(rows, default=str)

    def test_a_successful_login_stays_success(self, client, conn, world):
        from clinical.tests.test_w135_patient_report_access import PASSWORD

        a = world["a"]
        assert self._login(client, a["org_id"], a["orderer_email"], PASSWORD).status_code == 204
        assert _rows(conn, "login_succeeded")[-1][1] == "success"
