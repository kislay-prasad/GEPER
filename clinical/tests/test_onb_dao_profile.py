"""
HOSPITAL ONBOARDING, WP3 (data layer, migration 0024): THE ORGANISATION PROFILE, THE ADMINISTRATION ACTIVITY AND THE STAFF DIRECTORY at the `DataAccess` level.

  Profile    an Administrator reads their own organisation's profile (status, code, contact fields, per-field `editable` flags) and edits ONLY the D10 allow-list
             (address, phone, general e-mail, external reference); the name, code, status, authorised contact, deployment fields and organisation id are refused
             IN SQL; a change of a contact field (phone, general e-mail) needs the fresh second-factor confirmation (D5); a no-op writes nothing; the audit row
             holds old/new values of non-secret fields and no secret.
  Activity   D7: an Administrator reads an allow-listed view of administration events of their own organisation; clinical and credential events, other
             organisations' events and every non-allow-listed detail key are absent; a platform operator is shown as such with no id; the full audit stays Auditor-only.
  Directory  users and open invitations in one list with a derived state; filters; paging; hostile parameters.
"""

import uuid

import pytest

from clinical.data_access import (
    ADMIN_ACTIVITY_ACTIONS,
    AuthorizationError,
    OnboardingConflictError,
    OnboardingInputError,
    StepUpVerificationError,
)
from clinical.tests.onb_dao_support import GOOD_PASSWORD, Hospital, env, hospital, operator, two_hospitals  # noqa: F401  (fixtures)

# ruff: noqa: F811


class TestReadingTheProfile:
    def test_the_administrator_view(self, env, hospital):
        profile = env.dao.read_organisation_profile(hospital.session)
        assert profile["org_id"] == hospital.org and profile["status"] == "active" and profile["disabled"] is False
        assert profile["org_code"].startswith("org-") and profile["registration_channel"] == "legacy"
        for field in (
            "address_line1",
            "city",
            "country",
            "phone",
            "general_email",
            "authorised_contact_email",
            "external_reference",
        ):
            assert field in profile
        editable = {k for k, v in profile["editable"].items() if v}
        assert editable == {
            "address_line1",
            "address_line2",
            "city",
            "region",
            "postal_code",
            "country",
            "phone",
            "general_email",
            "external_reference",
        }
        # nothing operator-only is exposed
        assert not {
            "deployment_label",
            "deployment_notes",
            "created_by_operator",
            "status_reason",
            "status_changed_by_operator",
        } & set(profile)

    def test_only_an_administrator_reads_it(self, env, hospital):
        _, _, _, auditor = hospital.staff("Auditor")
        with pytest.raises(AuthorizationError):
            env.dao.read_organisation_profile(auditor)

    def test_the_existing_reader_is_unchanged(self, env, hospital):
        assert set(env.dao.read_own_organisation(hospital.session)) == {"org_id", "name", "created_at", "disabled"}


class TestEditingTheProfile:
    def test_the_allow_listed_fields_change_with_before_and_after_in_the_audit_row(self, env, hospital):
        since = env.last_log()
        result = env.dao.update_organisation_profile(
            hospital.session,
            {"address_line1": "1 Infirmary Road", "city": "Leeds", "country": "GB", "external_reference": "REF-9"},
        )
        assert result["changes"]["city"] == {"old": None, "new": "Leeds"} and result["updated_at"]
        view = env.dao.read_organisation_profile(hospital.session)
        assert (
            view["address_line1"],
            view["city"],
            view["country"],
            view["external_reference"],
            view["updated_by_kind"],
        ) == ("1 Infirmary Road", "Leeds", "GB", "REF-9", "administrator")
        rows = env.audit(hospital.org, "organisation_profile_updated", since)
        assert (
            len(rows) == 1
            and rows[0][1] == hospital.admin
            and rows[0][2] == "Administrator"
            and rows[0][5]["changes"]["city"]["new"] == "Leeds"
        )
        # clearing a field with null
        env.dao.update_organisation_profile(hospital.session, {"city": None})
        assert env.dao.read_organisation_profile(hospital.session)["city"] is None

    def test_a_patch_that_changes_nothing_writes_nothing(self, env, hospital):
        env.dao.update_organisation_profile(hospital.session, {"city": "Leeds"})
        since, updated = env.last_log(), env.dao.read_organisation_profile(hospital.session)["updated_at"]
        assert env.dao.update_organisation_profile(hospital.session, {"city": "Leeds"})["changes"] == {}
        assert not env.audit(hospital.org, "organisation_profile_updated", since)
        assert env.dao.read_organisation_profile(hospital.session)["updated_at"] == updated

    @pytest.mark.parametrize(
        "field",
        [
            "name",
            "org_code",
            "status",
            "disabled",
            "org_id",
            "authorised_contact_name",
            "authorised_contact_email",
            "authorised_contact_phone",
            "deployment_label",
            "deployment_notes",
            "created_at",
            "registration_channel",
            "status_reason",
            "no_such_field",
        ],
    )
    def test_everything_else_is_refused_in_sql_and_nothing_changes(self, env, hospital, field):
        before = env.rows("SELECT row_to_json(o)::text FROM organisations o WHERE org_id = %s", (hospital.org,))
        with pytest.raises(OnboardingInputError) as refused:
            env.dao.update_organisation_profile(hospital.session, {"city": "Leeds", field: "x"})
        assert refused.value.reason == "field_not_editable" and refused.value.sqlstate == "22023"
        assert (
            env.rows("SELECT row_to_json(o)::text FROM organisations o WHERE org_id = %s", (hospital.org,)) == before
        )  # the allowed field in the same patch was not applied either

    @pytest.mark.parametrize(
        "patch",
        [
            None,
            [],
            {},
            "city=Leeds",
            {"city": 5},
            {"city": ["x"]},
            {"city": "x" * 501},
            {"city": "a\x00b"},
            {5: "x"},
            {"City": "x"},
            {"c" * 100: "x"},
            {"country": "GBR"},
            {"general_email": "no-at-sign", "phone": None},
        ],
    )
    def test_malformed_patches_are_validation_errors_not_database_errors(self, env, hospital, patch):
        with pytest.raises((OnboardingInputError, StepUpVerificationError)):
            env.dao.update_organisation_profile(hospital.session, patch)

    def test_a_contact_field_needs_the_fresh_confirmation_and_the_others_do_not(self, env, hospital):
        for fields in (
            {"phone": "0113 000"},
            {"general_email": "front.desk@hospital.test"},
            {"city": "Leeds", "phone": "1"},
        ):
            with pytest.raises(StepUpVerificationError):
                env.dao.update_organisation_profile(hospital.session, fields)
        with pytest.raises(StepUpVerificationError):  # a ticket for another purpose is not this one
            env.dao.update_organisation_profile(
                hospital.session, {"phone": "1"}, hospital.ticket("approver_grant", "organisation")
            )
        assert env.dao.read_organisation_profile(hospital.session)["phone"] is None
        env.dao.update_organisation_profile(
            hospital.session,
            {"phone": "0113 000", "general_email": "front.desk@hospital.test"},
            hospital.ticket("contact_change", "organisation"),
        )
        view = env.dao.read_organisation_profile(hospital.session)
        assert (view["phone"], view["general_email"]) == ("0113 000", "front.desk@hospital.test")

    def test_only_an_administrator_edits_and_only_an_active_organisation(self, env, hospital):
        _, _, _, interpreter = hospital.staff("Interpreter")
        with pytest.raises(AuthorizationError):
            env.dao.update_organisation_profile(interpreter, {"city": "Leeds"})
        env.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (hospital.org,))
        try:
            with pytest.raises(OnboardingConflictError) as refused:
                env.dao.update_organisation_profile(hospital.session, {"city": "Leeds"})
            assert refused.value.reason == "organisation_not_active"
        finally:
            env.execute("UPDATE organisations SET status = 'active' WHERE org_id = %s", (hospital.org,))

    def test_an_edit_reaches_only_the_callers_own_organisation(self, env, two_hospitals):
        a, b = two_hospitals
        before = env.rows("SELECT row_to_json(o)::text FROM organisations o WHERE org_id = %s", (b.org,))
        env.dao.update_organisation_profile(a.session, {"city": "Alphaville"})
        assert env.rows("SELECT row_to_json(o)::text FROM organisations o WHERE org_id = %s", (b.org,)) == before


class TestTheAdministrationActivity:
    def test_it_shows_the_administration_events_of_the_own_organisation_and_nothing_else(self, env, two_hospitals):
        a, b = two_hospitals
        issued = env.dao.invite_staff(a.session, "activity@hospital.test", ["Interpreter"])
        env.dao.invite_staff(b.session, "elsewhere@hospital.test", [])  # B's event must never appear in A's view
        env.execute(
            "INSERT INTO audit_log (org_id, user_id, \"timestamp\", action, resource_type, resource_id, outcome, details) VALUES (%s, %s, now(), 'patient_created', 'patient', 'p1', 'success', '{}')",
            (a.org, a.admin),
        )
        view = env.dao.read_administration_activity(a.session)
        actions = {item["action"] for item in view["items"]}
        assert (
            "staff_invited" in actions
            and "patient_created" not in actions
            and "login_succeeded" not in actions
            and "login_failed" not in actions
        )
        assert actions <= set(ADMIN_ACTIVITY_ACTIONS)
        ids = {item["log_id"] for item in view["items"]}
        assert all(env.scalar("SELECT org_id FROM audit_log WHERE log_id = %s", (i,)) == a.org for i in ids)
        invited = [i for i in view["items"] if i["action"] == "staff_invited"][0]
        assert (invited["actor_user_id"], invited["actor_kind"], invited["resource_id"]) == (
            a.admin,
            "staff",
            str(issued.invitation_id),
        )
        assert invited["details"]["roles"] == ["Interpreter"] and "email" not in invited["details"]

    def test_only_allow_listed_detail_keys_survive_and_an_operator_has_no_id(self, env, hospital, operator):
        operator_id = operator.ops.a1
        env.execute(
            "INSERT INTO audit_log (org_id, user_id, \"timestamp\", actor_role, action, resource_type, resource_id, outcome, details) VALUES (%s, %s, now(), 'PlatformOperator', 'organisation_suspended', 'organisation', %s, 'success', %s::jsonb)",
            (
                hospital.org,
                operator_id,
                str(hospital.org),
                '{"sessions_terminated": 3, "reason": "free text", "token_hash": "deadbeef", "password": "x", "email": "a@b.test", "actor_kind": "platform_operator"}',
            ),
        )
        item = [
            i
            for i in env.dao.read_administration_activity(hospital.session)["items"]
            if i["action"] == "organisation_suspended"
        ][0]
        assert item["actor_kind"] == "platform" and item["actor_user_id"] is None
        assert item["details"] == {"sessions_terminated": 3}
        blob = repr(env.dao.read_administration_activity(hospital.session))
        for forbidden in ("deadbeef", "free text", "a@b.test", str(operator_id)):
            assert forbidden not in blob

    def test_paging_by_keyset_and_the_actions_filter(self, env, hospital):
        for i in range(5):
            env.dao.invite_staff(hospital.session, f"p{i}@hospital.test", [])
        first = env.dao.read_administration_activity(hospital.session, limit=2)
        assert len(first["items"]) == 2 and first["next_before"] == first["items"][-1]["log_id"]
        second = env.dao.read_administration_activity(hospital.session, limit=2, before=first["next_before"])
        assert second["items"][0]["log_id"] < first["items"][-1]["log_id"]
        only = env.dao.read_administration_activity(hospital.session, actions=["staff_invited"])
        assert {i["action"] for i in only["items"]} == {"staff_invited"}
        assert (
            env.dao.read_administration_activity(hospital.session, actions=["login_failed", "patient_created"])["items"]
            == []
        )

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"limit": 0},
            {"limit": 10**6},
            {"before": "abc"},
            {"before": -1},
            {"before": 2**70},
            {"actions": "staff_invited"},
            {"actions": 5},
        ],
    )
    def test_hostile_parameters_are_validation_errors(self, env, hospital, kwargs):
        with pytest.raises(ValueError):
            env.dao.read_administration_activity(hospital.session, **kwargs)

    def test_an_administrator_cannot_read_the_full_audit_and_the_activity_is_not_the_audit(self, env, hospital):
        with pytest.raises(AuthorizationError):
            env.dao.read_audit(hospital.session)
        _, _, _, auditor = hospital.staff("Auditor")
        with pytest.raises(AuthorizationError):
            env.dao.read_administration_activity(auditor)
        assert env.dao.read_audit(auditor)  # the Auditor's read is unchanged

    def test_the_activity_never_carries_a_token_a_secret_or_a_hash(self, env, hospital):
        issued = env.dao.invite_staff(hospital.session, "clean@hospital.test", ["Interpreter"])
        env.dao.resend_invitation(hospital.session, issued.invitation_id)
        blob = repr(env.dao.read_administration_activity(hospital.session))
        assert issued.token not in blob and GOOD_PASSWORD not in blob and "token_hash" not in blob


class TestTheDirectory:
    def test_the_states(self, env, hospital):
        active, active_email, _, _ = hospital.staff("Interpreter")
        mfa_pending, _, _, _ = hospital.staff("Orderer", factor=False)
        locked, _, _, _ = hospital.staff("Auditor")
        env.execute("UPDATE users SET locked_until = now() + interval '1 hour' WHERE user_id = %s", (locked,))
        gone, _, _, _ = hospital.staff("Orderer")
        env.dao.set_user_disabled(hospital.session, gone, True)
        invited = env.dao.invite_staff(hospital.session, "invited@hospital.test", ["Interpreter"])
        lapsed = env.dao.invite_staff(hospital.session, "lapsed@hospital.test", ["Auditor"])
        env.expire_invitation(lapsed.invitation_id)
        by_id = {i["id"]: i["state"] for i in env.dao.list_staff_directory(hospital.session)["items"]}
        assert (
            by_id[active] == "active"
            and by_id[mfa_pending] == "mfa_pending"
            and by_id[locked] == "locked"
            and by_id[gone] == "deactivated"
        )
        assert by_id[invited.invitation_id] == "invited" and by_id[lapsed.invitation_id] == "invitation_expired"
        for state, expected in (
            ("invited", {invited.invitation_id}),
            ("deactivated", {gone}),
            ("mfa_pending", {mfa_pending}),
        ):
            assert {i["id"] for i in env.dao.list_staff_directory(hospital.session, state=state)["items"]} == expected

    def test_filters_paging_and_the_wildcards_of_the_search_are_neutralised(self, env, hospital):
        env.user(hospital.org, "100%.match@hospital.test", ("Orderer",))
        env.user(hospital.org, "100x.nomatch@hospital.test", ("Orderer",))
        found = env.dao.list_staff_directory(hospital.session, q="100%")["items"]
        assert [i["email"] for i in found] == ["100%.match@hospital.test"]
        assert {i["email"] for i in env.dao.list_staff_directory(hospital.session, role="Orderer")["items"]} == {
            "100%.match@hospital.test",
            "100x.nomatch@hospital.test",
        }
        page = env.dao.list_staff_directory(hospital.session, limit=1, offset=1)
        assert (page["total"], len(page["items"])) == (3, 1)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"state": "bogus"},
            {"role": "System"},
            {"role": "nonsense"},
            {"q": "x"},
            {"q": "x" * 5000},
            {"q": "a\x00b"},
            {"limit": 0},
            {"offset": -1},
            {"state": "x" * 500},
        ],
    )
    def test_hostile_parameters_are_validation_errors(self, env, hospital, kwargs):
        with pytest.raises(ValueError):
            env.dao.list_staff_directory(hospital.session, **kwargs)

    def test_an_unknown_or_malformed_user_id_is_an_empty_answer_never_an_error(self, env, hospital):
        for ident in (uuid.uuid4(), "not-a-uuid", "x" * 5000):
            assert env.dao.list_staff_directory(hospital.session, user_id=ident)["items"] == []

    def test_a_system_account_is_not_in_the_directory_and_the_directory_is_administrator_only(self, env, hospital):
        env.execute(
            "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, is_system_account, created_at, updated_at) VALUES (%s, %s, %s, 'x', now(), true, now(), now())",
            (uuid.uuid4(), hospital.org, f"sys-{uuid.uuid4().hex[:6]}@system.local"),
        )
        assert [i["email"] for i in env.dao.list_staff_directory(hospital.session)["items"]] == [hospital.admin_email]
        _, _, _, interpreter = hospital.staff("Interpreter")
        with pytest.raises(AuthorizationError):
            env.dao.list_staff_directory(interpreter)
