"""
ONB-51: what the platform audit route can and cannot show, pinned as a fact (read-side, no migration).

  * the break-glass re-issue row (`platform_bootstrap_code_reissued`, actor role `PlatformBootstrap`) IS visible to an operator through
    `GET /platform/audit` as soon as the re-issued code has been used (the row policy `platform_read` admits `PlatformOperator` and
    `PlatformBootstrap`). The register's earlier wording ("cannot show ... the break-glass CLI row") meant: nobody can read it before an operator
    exists again; this test pins that it is readable afterwards;
  * the hospital-side `invitation_accepted` row (written by `auth_invitation_activate` with NO actor role, in the hospital's organisation) is NOT
    visible: the policy admits only the two operator-origin roles, and widening it is a migration (founder / assessor decision, ONB-51 brief).
"""

from __future__ import annotations

import pytest

from clinical.tests.platform_support import last_log_id
from clinical.tests.test_onb_platform_bootstrap_recovery import (  # noqa: F401  (fixtures and helpers)
    REISSUED,
    expire_all,
    printed_code,
    run,
    world,
)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


class TestWhatThePlatformAuditRouteShows:
    def test_the_break_glass_row_is_readable_once_an_operator_exists_again(self, world, capsys):
        stack, ((id1, email1, _old1), _second) = world
        expire_all(stack.su)
        since = last_log_id(stack.su)
        code, _out, err = run(capsys=capsys, email=email1)
        assert code == 0, err
        new_code = printed_code(err)
        operator = stack.activate(id1, email1, new_code)
        page = operator.client.get("/platform/audit", params={"action": REISSUED})
        assert page.status_code == 200
        rows = [r for r in page.json()["items"] if r["log_id"] > since]
        assert len(rows) == 1
        row = rows[0]
        assert row["actor_role"] == "PlatformBootstrap" and row["org_id"] is None and row["resource_id"] == str(id1)
        assert row["details"]["reissue_number"] == 1 and new_code not in str(row)

    def test_a_hospital_side_row_with_no_operator_actor_is_invisible_to_the_platform_route(self, world):
        """The ONB-51 blind spot, pinned: `invitation_accepted` is written by `auth_invitation_activate` with no actor role in the hospital's
        organisation. The row policy admits only the operator-origin roles, so the route cannot show it (the hospital's own Administrator activity
        and Auditor read can). Changing that is a policy change in a migration, not an application change."""
        stack, ((id1, email1, code1), _second) = world
        su = stack.su
        org = su.execute(
            "INSERT INTO organisations (org_id, name, created_at) VALUES (gen_random_uuid(), 'Blind Spot Hospital', now()) RETURNING org_id"
        ).fetchone()[0]
        marker = su.execute(
            "INSERT INTO audit_log (org_id, \"timestamp\", actor_role, action, resource_type, resource_id, outcome, details) "
            "VALUES (%s, now(), NULL, 'invitation_accepted', 'staff_invitation', 'onb51-probe', 'success', '{}'::jsonb) RETURNING log_id",
            (org,),
        ).fetchone()[0]
        operator = stack.activate(id1, email1, code1)
        everything = operator.client.get("/platform/audit", params={"limit": 500}).json()["items"]
        assert marker not in [r["log_id"] for r in everything]
        assert not [r for r in everything if r["action"] == "invitation_accepted"]
        policy = su.execute("SELECT qual FROM pg_policies WHERE policyname = 'platform_read' AND tablename = 'audit_log'").fetchone()[0]
        assert "PlatformOperator" in policy and "PlatformBootstrap" in policy
