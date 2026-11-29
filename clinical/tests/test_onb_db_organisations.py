"""
HOSPITAL ONBOARDING, migration 0024 (work package WP1): THE ORGANISATION PROFILE, ITS STATUS, THE OPERATOR FUNCTIONS THAT CHANGE THEM, AND THE THREE TRIGGERS.
Real logins on the final schema (0001..0024, from schema.sql); scratch PostgreSQL only.

  1. REGISTER     `platform_register_organisation`: a `pending` (disabled) organisation, created by the BOUND operator, profile validated, duplicates refused
                  by the unique indexes (platform-registered organisations only), every failure leaves nothing behind.
  2. UPDATE       `platform_update_organisation`: only the keys sent change, optimistic concurrency, the operator-only fields, personal data kept out of audit.
  3. STATUS       suspension ends every live staff and patient session in the same transaction; reactivation is a two-operator act; a pending organisation
                  comes back as `pending` when it never had an Administrator.
  4. TENANT       `tenant_organisation_update_profile`: the allow-list is IN SQL; an Administrator of A can change A's profile and nothing else; not B's.
  5. TRIGGERS     status/disabled in step whichever the writer changed, `org_code` immutable, tenant roles cannot reactivate, no new session for an organisation
                  that is not active (whoever inserts it), no Approver self-grant by an application role.
"""

import uuid

import pytest

from clinical.tests.onb_db_support import (
    audit_rows,
    digest,
    fresh_org,
    last_log_id,
    make_ops,
    platform_conn,
    run,
    web_conn,
)
from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    AUTH,
    insert_session,
    login_as,
    new_user,
    seed_table_for,
    world,
)

# ruff: noqa: F811


@pytest.fixture(scope="module")
def ops(world):
    return make_ops(world.conn)


def _err(got, sqlstate, prefix=""):
    assert got[0] == "err" and got[1] == sqlstate and prefix in got[2], got


def _rebind(c, token):
    """A transaction ended: the next one is unbound until the operator's session is presented again (the per-transaction binding, by design)."""
    from clinical.tests.onb_db_support import sha

    c.execute("SELECT * FROM public.platform_bind_session(%s)", (sha(token),)).fetchall()


def _register(c, name, code=None, profile=None):
    import json

    return run(
        c, "SELECT public.platform_register_organisation(%s, %s, %s::jsonb)", (name, code, json.dumps(profile or {}))
    )


def _row(conn, org):
    return conn.execute(
        "SELECT name, org_code, status, disabled, registration_channel, created_by_operator, updated_by_kind, updated_by, city, country, phone, "
        "address_line1, authorised_contact_name, deployment_label FROM organisations WHERE org_id = %s",
        (org,),
    ).fetchone()


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 1. REGISTER
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestRegisterOrganisation:
    def test_it_creates_a_pending_disabled_organisation_attributed_to_the_bound_operator(self, world, ops):
        before = last_log_id(world.conn)
        with platform_conn(ops.t1) as c:
            got = _register(
                c,
                "  Hôpital Saint-Exemple  ",
                "  Saint-Exemple-01 ",
                {
                    "city": "Lyon",
                    "country": "FR",
                    "phone": " +33 1 23 ",
                    "address_line2": "  ",
                    "authorised_contact_name": "A. Contact",
                    "deployment_label": "eu-west-1",
                },
            )
            assert got[0] == "ok"
            org = got[1][0][0]
            c.commit()
        row = _row(world.conn, org)
        assert row == (
            "Hôpital Saint-Exemple", "saint-exemple-01", "pending", True, "platform_operator", ops.a1, "operator", ops.a1,
            "Lyon", "FR", "+33 1 23", None, "A. Contact", "eu-west-1",
        )  # fmt: skip
        assert (
            world.conn.execute("SELECT address_line2 FROM organisations WHERE org_id = %s", (org,)).fetchone()[0]
            is None
        )  # blank = NULL
        (log,) = audit_rows(world.conn, "organisation_registered", since=before)
        assert (log[1], log[2], log[3], log[5], log[6], log[7]) == (
            org,
            ops.a1,
            "PlatformOperator",
            "organisation",
            str(org),
            "success",
        )
        assert log[8] == {
            "name": "Hôpital Saint-Exemple",
            "org_code": "saint-exemple-01",
            "channel": "platform_operator",
            "status": "pending",
            "actor_kind": "platform_operator",
        }

    def test_the_code_is_generated_when_not_given_and_the_organisation_is_refused_any_session_and_any_worker_until_activated(
        self, world, ops
    ):
        with platform_conn(ops.t2) as c:
            org = _register(c, "Generated Code Hospital")[1][0][0]
            c.commit()
        code = world.conn.execute("SELECT org_code FROM organisations WHERE org_id = %s", (org,)).fetchone()[0]
        assert len(code) == 16 and code.startswith("org-")
        assert org not in [r[0] for r in world.conn.execute("SELECT org_id FROM public.worker_active_organisations()")]
        c = login_as("clinical_worker")
        try:
            got = run(c, "SELECT public.worker_job_bind('onb-probe', %s)", (org,))
            assert got[0] == "err" and got[1] == "28000"  # a pending organisation is not an active one
        finally:
            c.close()

    def test_a_duplicate_name_or_code_is_a_unique_violation_and_leaves_nothing_behind(self, world, ops):
        with platform_conn(ops.t1) as c:
            assert _register(c, "Dup Hospital", "dup-code")[0] == "ok"
            c.commit()
            _rebind(c, ops.t1)
            before = digest(world.conn, ("organisations",))
            got = _register(c, "  dup HOSPITAL  ", "other-code")  # the key is lower(btrim(name))
            assert got[0] == "err" and got[1] == "23505" and "organisations_platform_name_unique" in got[2], got
            got = _register(c, "Another Name", "DUP-CODE")
            assert got[0] == "err" and got[1] == "23505" and "organisations_org_code_unique" in got[2], got
            assert digest(world.conn, ("organisations",)) == before

    def test_only_platform_registered_organisations_are_name_unique_the_legacy_path_and_the_fixtures_may_share_names(
        self, world, ops
    ):
        legacy_a, _u, _t = fresh_org(world.conn, "Shared Name Hospital", admin=False)
        legacy_b, _u, _t = fresh_org(world.conn, "Shared Name Hospital", admin=False)
        assert legacy_a != legacy_b
        with platform_conn(ops.t1) as c:
            assert _register(c, "Shared Name Hospital")[0] == "ok"  # a platform one may share a name with a LEGACY one
            got = _register(c, "Shared Name Hospital")
            assert got[0] == "err" and got[1] == "23505"

    @pytest.mark.parametrize(
        "name, code, profile, sqlstate, prefix",
        (
            ("x", None, {}, "22023", "invalid_name"),
            ("   ", None, {}, "22023", "invalid_name"),
            ("n" * 201, None, {}, "22023", "invalid_name"),
            ("Ok Hospital", "Bad Code!", {}, "23514", "organisations_org_code_format"),
            ("Ok Hospital", "-lead", {}, "23514", "organisations_org_code_format"),
            ("Ok Hospital", "ab", {}, "23514", "organisations_org_code_format"),
            ("Ok Hospital", None, {"status": "active"}, "22023", "field_not_editable: status"),
            ("Ok Hospital", None, {"org_id": str(uuid.uuid4())}, "22023", "field_not_editable: org_id"),
            ("Ok Hospital", None, {"name": "Other"}, "22023", "field_not_editable: name"),
            ("Ok Hospital", None, {"created_by_operator": str(uuid.uuid4())}, "22023", "field_not_editable"),
            ("Ok Hospital", None, {"city": 5}, "22023", "field_patch_invalid"),
            ("Ok Hospital", None, {"city": ["Lyon"]}, "22023", "field_patch_invalid"),
            ("Ok Hospital", None, {"address_line1": "a" * 201}, "23514", "organisations_profile_lengths"),
            ("Ok Hospital", None, {"deployment_notes": "n" * 2001}, "23514", "organisations_profile_lengths"),
            ("Ok Hospital", None, {"country": "fr"}, "23514", "organisations_country_code"),
            # WP1b: was ("22001", ""): a type-limit error. The registration function now refuses a country longer than two letters as the CHECK refusal
            # (23514, constraint organisations_country_code) like every other profile-field violation, so no caller ever sees 22001
            ("Ok Hospital", None, {"country": "FRA"}, "23514", "organisations_country_code"),
            ("Ok Hospital", None, {"country": " FRA "}, "23514", "organisations_country_code"),
            ("Ok Hospital", None, {"country": "F"}, "23514", "organisations_country_code"),
            ("Ok Hospital", None, {"country": "F" * 5000}, "23514", "organisations_country_code"),
        ),
    )
    def test_invalid_input_is_refused_by_the_function_or_a_check_and_creates_nothing(
        self, world, ops, name, code, profile, sqlstate, prefix
    ):
        before = digest(world.conn, ("organisations", "audit_log"))
        with platform_conn(ops.t1) as c:
            got = _register(c, name, code, profile)
            assert got[0] == "err" and got[1] == sqlstate and prefix in got[2], got
        assert digest(world.conn, ("organisations", "audit_log")) == before

    def test_a_profile_that_is_not_an_object_is_refused(self, world, ops):
        with platform_conn(ops.t1) as c:
            _err(
                run(c, "SELECT public.platform_register_organisation('Ok Hospital', NULL, '[1]'::jsonb)"),
                "22023",
                "field_patch_invalid",
            )


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2. UPDATE
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


def _updated_at(conn, org):
    return conn.execute("SELECT updated_at FROM organisations WHERE org_id = %s", (org,)).fetchone()[0]


class TestUpdateOrganisation:
    def _org(self, world, ops, **profile):
        with platform_conn(ops.t1) as c:
            org = _register(c, f"Update Probe {uuid.uuid4().hex[:6]}", None, profile)[1][0][0]
            c.commit()
        return org

    def _update(self, c, org, patch, expected):
        import json

        return run(
            c, "SELECT public.platform_update_organisation(%s, %s::jsonb, %s)", (org, json.dumps(patch), expected)
        )

    def test_only_the_keys_sent_change_json_null_clears_and_the_operator_is_the_actor(self, world, ops):
        org = self._org(world, ops, city="Lyon", phone="1", deployment_label="old")
        before = last_log_id(world.conn)
        with platform_conn(ops.t2) as c:
            got = self._update(
                c,
                org,
                {"city": "Paris", "phone": None, "deployment_notes": "ops note", "name": "Renamed Hospital"},
                _updated_at(world.conn, org),
            )
            assert got[0] == "ok"
            c.commit()
        assert got[1][0][0] == _updated_at(world.conn, org)
        name, city, phone, label, notes, kind, by = world.conn.execute(
            "SELECT name, city, phone, deployment_label, deployment_notes, updated_by_kind, updated_by FROM organisations WHERE org_id = %s",
            (org,),
        ).fetchone()
        assert (name, city, phone, label, notes, kind, by) == (
            "Renamed Hospital",
            "Paris",
            None,
            "old",
            "ops note",
            "operator",
            ops.a2,
        )  # `deployment_label` untouched
        (log,) = audit_rows(world.conn, "organisation_profile_updated", since=before)
        assert (log[1], log[2], log[3]) == (org, ops.a2, "PlatformOperator")
        assert log[8]["changes"]["city"] == {"old": "Lyon", "new": "Paris"} and log[8]["changes"]["phone"] == {
            "old": "1",
            "new": None,
        }
        assert "deployment_label" not in log[8]["changes"] and log[8]["updated_by_kind"] == "operator"

    def test_personal_data_of_the_authorised_contact_is_audited_as_changed_never_by_value(self, world, ops):
        org = self._org(world, ops, authorised_contact_name="Old Person", authorised_contact_email="old@h.test")
        before = last_log_id(world.conn)
        with platform_conn(ops.t1) as c:
            assert (
                self._update(
                    c,
                    org,
                    {
                        "authorised_contact_name": "New Person",
                        "authorised_contact_email": "new@h.test",
                        "general_email": "info@h.test",
                    },
                    _updated_at(world.conn, org),
                )[0]
                == "ok"
            )
            c.commit()
        (log,) = audit_rows(world.conn, "organisation_profile_updated", since=before)
        changes = log[8]["changes"]
        assert changes["authorised_contact_name"] == {"changed": True} and changes["authorised_contact_email"] == {
            "changed": True
        }
        assert changes["general_email"] == {
            "old": None,
            "new": "info@h.test",
        }  # an institutional address is not personal data of one person
        text = str(log[8])
        assert "Person" not in text and "old@h.test" not in text and "new@h.test" not in text

    def test_a_stale_expected_timestamp_is_refused_and_nothing_changes_and_a_no_op_writes_no_audit_row(
        self, world, ops
    ):
        org = self._org(world, ops)
        stale = _updated_at(world.conn, org)
        with platform_conn(ops.t1) as c:
            assert self._update(c, org, {"city": "A"}, stale)[0] == "ok"
            c.commit()
        before_digest, before_log = digest(world.conn, ("organisations",)), last_log_id(world.conn)
        with platform_conn(ops.t2) as c:
            _err(self._update(c, org, {"city": "B"}, stale), "40001", "stale_organisation")
            _err(
                run(c, 'SELECT public.platform_update_organisation(%s, \'{"city": "B"}\'::jsonb, NULL)', (org,)),
                "22023",
                "stale_organisation",
            )
            fresh = _updated_at(world.conn, org)
            assert self._update(c, org, {"city": "A"}, fresh)[0] == "ok"  # same value: a no-op
            c.commit()
        assert (
            digest(world.conn, ("organisations",)) == before_digest
        )  # not even `updated_at` moved: a no-op patch changes nothing
        assert world.conn.execute("SELECT city FROM organisations WHERE org_id = %s", (org,)).fetchone()[0] == "A"
        assert (
            audit_rows(world.conn, "organisation_profile_updated", org=org, since=before_log) == []
        )  # nothing changed, nothing audited

    @pytest.mark.parametrize(
        "key",
        (
            "org_code",
            "org_id",
            "status",
            "disabled",
            "registration_channel",
            "created_by_operator",
            "updated_at",
            "status_reason",
            "reactivation_requested_by",
        ),
    )
    def test_identity_status_and_provenance_are_not_editable_even_by_an_operator(self, world, ops, key):
        org = self._org(world, ops)
        with platform_conn(ops.t1) as c:
            _err(self._update(c, org, {key: "x"}, _updated_at(world.conn, org)), "22023", f"field_not_editable: {key}")

    def test_an_unknown_organisation_is_not_found_and_a_name_clash_between_platform_organisations_is_refused(
        self, world, ops
    ):
        a, b = self._org(world, ops), self._org(world, ops)
        name_a = world.conn.execute("SELECT name FROM organisations WHERE org_id = %s", (a,)).fetchone()[0]
        with platform_conn(ops.t1) as c:
            _err(
                self._update(c, uuid.uuid4(), {"city": "x"}, _updated_at(world.conn, a)),
                "P0002",
                "no such organisation",
            )
            got = self._update(c, b, {"name": name_a.upper()}, _updated_at(world.conn, b))
            assert got[0] == "err" and got[1] == "23505" and "organisations_platform_name_unique" in got[2], got


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 3. STATUS: SUSPEND, REACTIVATE
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


def _org_with_sessions(world):
    """A legacy organisation with an Administrator, TWO live staff sessions and one live patient session. Returns (org, user, staff_tokens)."""
    conn = world.conn
    org, user, token = fresh_org(conn)
    second = insert_session(conn, user, org)
    conn.execute("SET session_replication_role = replica")
    seed_table_for(conn, "patient_sessions", org)
    conn.execute("SET session_replication_role = origin")
    return org, user, (token, second)


class TestSuspendAndReactivate:
    def test_suspension_ends_every_live_staff_and_patient_session_in_the_same_transaction_and_is_audited(
        self, world, ops
    ):
        org, user, tokens = _org_with_sessions(world)
        before = last_log_id(world.conn)
        with platform_conn(ops.t1) as c:
            assert run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'contract ended')", (org,))[
                1
            ] == [(3,)]
            c.commit()
        row = world.conn.execute(
            "SELECT status, disabled, status_reason, status_changed_by_operator, status_changed_at IS NOT NULL FROM organisations WHERE org_id = %s",
            (org,),
        ).fetchone()
        assert row == ("suspended", True, "contract ended", ops.a1, True)
        assert (
            world.conn.execute(
                "SELECT count(*) FROM sessions WHERE org_id = %s AND terminated_at IS NULL", (org,)
            ).fetchone()[0]
            == 0
        )
        assert (
            world.conn.execute(
                "SELECT count(*) FROM patient_sessions WHERE org_id = %s AND terminated_at IS NULL", (org,)
            ).fetchone()[0]
            == 0
        )
        assert (
            world.conn.execute(
                "SELECT count(*) FROM sessions WHERE org_id = %s AND terminated_by = user_id", (org,)
            ).fetchone()[0]
            == 2
        )  # the FK-required actor is the session's own user
        # a terminated session no longer binds a tenant (the database's own binder)
        from clinical.tests.verify_data11_support import WEB, token_hash

        c = login_as(WEB)
        try:
            for token in tokens:
                got = run(c, "SELECT * FROM public.bind_tenant_by_hash(%s)", (token_hash(token),))
                assert got[0] == "err" and got[1] == "28000"
        finally:
            c.close()
        (log,) = audit_rows(world.conn, "organisation_suspended", since=before)
        assert (log[1], log[2], log[3]) == (org, ops.a1, "PlatformOperator")
        assert (
            log[8]["sessions_terminated"] == 3
            and log[8]["previous_status"] == "active"
            and log[8]["reason"] == "contract ended"
        )

    def test_a_suspended_organisation_can_have_no_new_session_by_any_route_even_the_authenticators_minting_function(
        self, world, ops
    ):
        org, user, _tokens = _org_with_sessions(world)
        with platform_conn(ops.t1) as c:
            run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))
            c.commit()
        psycopg = pytest.importorskip("psycopg")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            insert_session(world.conn, user, org)  # the superuser's own INSERT is refused by the trigger
        world.conn.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,))
        a = login_as(AUTH)
        try:
            got = run(
                a,
                "SELECT public.mint_session(%s, %s, decode(repeat('ee', 32), 'hex'), interval '1 hour', 30, NULL, NULL)",
                (user, org),
            )
            assert got[0] == "err" and got[1] == "42501" and "not active" in got[2], got
        finally:
            a.close()

    def test_the_status_arguments_are_checked_and_an_unchanged_status_is_a_state_error(self, world, ops):
        org, _u, _t = _org_with_sessions(world)
        with platform_conn(ops.t1) as c:
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'pending', 'r')", (org,)),
                "22023",
                "invalid_status",
            )
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, NULL, 'r')", (org,)),
                "22023",
                "invalid_status",
            )
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', '  ')", (org,)),
                "22023",
                "invalid_reason",
            )
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', %s)", (org, "r" * 501)),
                "22023",
                "invalid_reason",
            )
            _err(
                run(c, "SELECT public.platform_set_organisation_status(gen_random_uuid(), 'suspended', 'r')"),
                "P0002",
                "no such organisation",
            )
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'r')", (org,)),
                "55000",
                "organisation_not_suspended",
            )
            assert run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))[0] == "ok"
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,)),
                "55000",
                "organisation_status_unchanged",
            )

    def test_reactivation_needs_a_request_by_another_operator_and_restores_active_when_an_administrator_exists(
        self, world, ops
    ):
        org, _u, tokens = _org_with_sessions(world)
        with platform_conn(ops.t1) as c:
            run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))
            c.commit()
        before = last_log_id(world.conn)
        with platform_conn(ops.t1) as c:
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'back')", (org,)),
                "42501",
                "reactivation_needs_request",
            )  # no request yet
            assert run(c, "SELECT public.platform_organisation_request_reactivation(%s, 'the hospital asked')", (org,))[
                1
            ] == [(True,)]
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'back')", (org,)),
                "42501",
                "two_person_rule",
            )  # the requester cannot perform it
            c.commit()
        with platform_conn(ops.t2) as c:
            assert run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'approved')", (org,))[1] == [
                (0,)
            ]
            c.commit()
        assert world.conn.execute(
            "SELECT status, disabled, reactivation_requested_by, reactivation_reason FROM organisations WHERE org_id = %s",
            (org,),
        ).fetchone() == ("active", False, None, None)
        rows = audit_rows(world.conn, since=before)
        assert [(r[4], r[2]) for r in rows if r[4].startswith("organisation_")] == [
            ("organisation_reactivation_requested", ops.a1),
            ("organisation_reactivated", ops.a2),
        ]
        assert [r for r in rows if r[4] == "organisation_reactivated"][0][8]["new_status"] == "active"
        # the old sessions stay ended; new ones can be minted again
        insert_session(
            world.conn, world.conn.execute("SELECT user_id FROM users WHERE org_id = %s", (org,)).fetchone()[0], org
        )
        assert tokens

    def test_a_request_expires_after_72_hours_and_only_a_suspended_organisation_can_have_one(self, world, ops):
        org, _u, _t = _org_with_sessions(world)
        with platform_conn(ops.t1) as c:
            _err(
                run(c, "SELECT public.platform_organisation_request_reactivation(%s, 'r')", (org,)),
                "55000",
                "organisation_not_suspended",
            )
            run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))
            _err(
                run(c, "SELECT public.platform_organisation_request_reactivation(%s, '  ')", (org,)),
                "22023",
                "invalid_reason",
            )
            run(c, "SELECT public.platform_organisation_request_reactivation(%s, 'r')", (org,))
            c.commit()
        world.conn.execute(
            "UPDATE organisations SET reactivation_requested_at = now() - interval '73 hours' WHERE org_id = %s", (org,)
        )
        with platform_conn(ops.t2) as c:
            _err(
                run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'late')", (org,)),
                "42501",
                "reactivation_needs_request",
            )

    def test_a_pending_organisation_that_never_had_an_administrator_comes_back_as_pending_not_active(self, world, ops):
        with platform_conn(ops.t1) as c:
            org = _register(c, f"Never Active {uuid.uuid4().hex[:5]}")[1][0][0]
            assert run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))[1] == [(0,)]
            run(c, "SELECT public.platform_organisation_request_reactivation(%s, 'r')", (org,))
            c.commit()
        with platform_conn(ops.t2) as c:
            assert run(c, "SELECT public.platform_set_organisation_status(%s, 'active', 'r')", (org,))[0] == "ok"
            c.commit()
        assert world.conn.execute(
            "SELECT status, disabled FROM organisations WHERE org_id = %s", (org,)
        ).fetchone() == ("pending", True)


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 4. THE TENANT'S OWN PROFILE
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════

TENANT_PATCH = "SELECT public.tenant_organisation_update_profile(%s::jsonb)"


class TestTheAdministratorEditsTheirOwnOrganisationsProfileOnly:
    def test_the_allow_listed_fields_change_the_return_value_carries_old_and_new_and_the_audit_row_names_the_administrator(
        self, world
    ):
        import json

        org, user, token = fresh_org(world.conn)
        before = last_log_id(world.conn)
        patch = {
            "address_line1": "1 Rue Exemple",
            "city": "Lyon",
            "country": "FR",
            "phone": "+33 1",
            "general_email": "info@h.test",
            "external_reference": "SIRET-1",
        }
        with web_conn(token) as c:
            got = run(c, TENANT_PATCH, (json.dumps(patch),))
            assert got[0] == "ok"
            result = got[1][0][0]
            c.commit()
        assert set(result["changes"]) == set(patch) and result["changes"]["city"] == {"old": None, "new": "Lyon"}
        assert world.conn.execute(
            "SELECT city, country, updated_by_kind, updated_by FROM organisations WHERE org_id = %s", (org,)
        ).fetchone() == ("Lyon", "FR", "administrator", user)
        (log,) = audit_rows(world.conn, "organisation_profile_updated", since=before)
        assert (log[1], log[2], log[3]) == (org, user, "Administrator") and log[8]["updated_by_kind"] == "administrator"

    @pytest.mark.parametrize(
        "field",
        (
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
            "registration_channel",
            "updated_at",
            "created_by_operator",
        ),
    )
    def test_every_other_field_is_refused_by_the_database_not_by_the_application(self, world, field):
        import json

        org, _user, token = fresh_org(world.conn)
        before = digest(world.conn, ("organisations", "audit_log"))
        with web_conn(token) as c:
            _err(
                run(c, TENANT_PATCH, (json.dumps({"city": "ok", field: "x"}),)), "22023", f"field_not_editable: {field}"
            )
        assert (
            digest(world.conn, ("organisations", "audit_log")) == before
        )  # the allowed key sent alongside was NOT applied either
        del org

    def test_unbound_a_non_administrator_and_a_suspended_organisation_are_refused(self, world):
        import json

        org, user, token = fresh_org(world.conn)
        patch = json.dumps({"city": "x"})
        c = login_as("clinical_web")
        try:
            _err(run(c, TENANT_PATCH, (patch,)), "42501", "not bound to a staff session")  # unbound
        finally:
            c.close()
        other = new_user(world.conn, org, f"orderer-{uuid.uuid4().hex[:6]}@org.test", role="Orderer")
        with web_conn(insert_session(world.conn, other, org)) as c:
            _err(run(c, TENANT_PATCH, (patch,)), "42501", "not an Administrator")
        world.conn.execute("UPDATE organisations SET disabled = true WHERE org_id = %s", (org,))
        with (
            web_conn(token) as c
        ):  # the administrator's session still binds: a direct flag does not end sessions, the operator function does
            _err(run(c, TENANT_PATCH, (patch,)), "55000", "organisation_not_active")
        del user

    def test_an_administrator_of_a_changes_nothing_of_b_and_the_function_takes_no_organisation_argument(self, world):
        import json

        other_org, _u, _t = fresh_org(world.conn)
        other_before = world.conn.execute(
            "SELECT row(o.*)::text FROM organisations o WHERE org_id = %s", (other_org,)
        ).fetchone()[0]
        org, _user, token = fresh_org(world.conn)
        with web_conn(token) as c:
            assert run(c, TENANT_PATCH, (json.dumps({"city": "Own"}),))[0] == "ok"
            c.commit()
        assert (
            world.conn.execute("SELECT row(o.*)::text FROM organisations o WHERE org_id = %s", (other_org,)).fetchone()[
                0
            ]
            == other_before
        )
        signature = world.conn.execute(
            "SELECT pg_get_function_identity_arguments(p.oid) FROM pg_proc p WHERE p.proname = 'tenant_organisation_update_profile'"
        ).fetchone()[0]
        assert signature == "p_patch jsonb"  # there is nowhere to name another organisation
        del org


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 5. THE TRIGGERS
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestStatusAndDisabledStayInStep:
    def _status(self, conn, org):
        return conn.execute("SELECT status, disabled FROM organisations WHERE org_id = %s", (org,)).fetchone()

    def test_whichever_column_a_writer_changes_the_other_follows_and_status_wins_when_both_change(self, world):
        conn = world.conn
        org, _u, _t = fresh_org(conn, admin=False)
        assert self._status(conn, org) == (
            "active",
            False,
        )  # a legacy INSERT (name, created_at only) is active and enabled
        conn.execute("UPDATE organisations SET disabled = true WHERE org_id = %s", (org,))
        assert self._status(conn, org) == ("suspended", True)
        conn.execute("UPDATE organisations SET disabled = false WHERE org_id = %s", (org,))
        assert self._status(conn, org) == ("active", False)
        conn.execute("UPDATE organisations SET status = 'pending' WHERE org_id = %s", (org,))
        assert self._status(conn, org) == ("pending", True)
        conn.execute(
            "UPDATE organisations SET disabled = true WHERE org_id = %s", (org,)
        )  # already disabled: a pending organisation stays pending
        assert self._status(conn, org) == ("pending", True)
        conn.execute(
            "UPDATE organisations SET status = 'active', disabled = true WHERE org_id = %s", (org,)
        )  # contradictory: status wins
        assert self._status(conn, org) == ("active", False)
        conn.execute("UPDATE organisations SET status = 'suspended', disabled = false WHERE org_id = %s", (org,))
        assert self._status(conn, org) == ("suspended", True)

    def test_inserts_follow_the_same_rule_and_a_row_that_contradicts_it_cannot_exist(self, world):
        conn = world.conn
        psycopg = pytest.importorskip("psycopg")
        for status, disabled, expected in (
            ("pending", False, ("pending", True)),
            ("suspended", False, ("suspended", True)),
            ("active", True, ("suspended", True)),
            ("active", False, ("active", False)),
        ):
            org = conn.execute(
                "INSERT INTO organisations (name, created_at, status, disabled) VALUES (%s, now(), %s, %s) RETURNING org_id",
                (f"ins-{uuid.uuid4().hex[:5]}", status, disabled),
            ).fetchone()[0]
            assert self._status(conn, org) == expected, (status, disabled)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO organisations (name, created_at, status) VALUES ('bad', now(), 'archived')")

    def test_org_code_is_immutable_and_updated_at_moves_on_every_change(self, world):
        conn = world.conn
        psycopg = pytest.importorskip("psycopg")
        org, _u, _t = fresh_org(conn, admin=False)
        code, stamp = conn.execute(
            "SELECT org_code, updated_at FROM organisations WHERE org_id = %s", (org,)
        ).fetchone()
        with pytest.raises(psycopg.errors.CheckViolation) as caught:
            conn.execute("UPDATE organisations SET org_code = 'taken-over' WHERE org_id = %s", (org,))
        assert "immutable" in str(caught.value)
        conn.execute("SELECT pg_sleep(0.01)")
        conn.execute("UPDATE organisations SET city = 'x' WHERE org_id = %s", (org,))
        assert conn.execute(
            "SELECT org_code = %s, updated_at > %s FROM organisations WHERE org_id = %s", (code, stamp, org)
        ).fetchone() == (True, True)

    def test_the_request_role_cannot_reactivate_an_organisation_only_disable_it(self, world):
        org, _user, token = fresh_org(world.conn)
        with web_conn(token) as c:
            assert run(c, "UPDATE public.organisations SET disabled = true")[0] == "ok"  # its one write
            c.commit()
        assert self._status(world.conn, org) == ("suspended", True)
        # the administrator's session still binds because a direct flag does not end sessions; the role may NOT undo the suspension
        with web_conn(token) as c:
            got = run(c, "UPDATE public.organisations SET disabled = false")
            assert got[0] == "err" and got[1] == "42501" and "only by the platform" in got[2], got
        assert self._status(world.conn, org) == ("suspended", True)
        world.conn.execute(
            "UPDATE organisations SET disabled = false WHERE org_id = %s", (org,)
        )  # the owner (a DBA) can
        assert self._status(world.conn, org) == ("active", False)


class TestNoSessionForAnOrganisationThatIsNotActive:
    @pytest.mark.parametrize("status", ("pending", "suspended"))
    def test_staff_and_patient_sessions_are_refused_for_every_inserting_role(self, world, status):
        psycopg = pytest.importorskip("psycopg")
        org, user, _t = fresh_org(world.conn)
        world.conn.execute("UPDATE organisations SET status = %s WHERE org_id = %s", (status, org))
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as caught:
            insert_session(world.conn, user, org)
        assert "not active" in str(caught.value)
        # patient_sessions: the trigger runs BEFORE the row's foreign keys are checked, so a row with made-up keys is refused for the right reason
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as caught:
            seed_table_for(world.conn, "patient_sessions", org)
        assert "not active" in str(caught.value)

    def test_an_active_organisation_still_gets_sessions_so_the_refusal_above_is_the_trigger_and_nothing_else(
        self, world
    ):
        psycopg = pytest.importorskip("psycopg")
        org, user, _t = fresh_org(world.conn)
        insert_session(world.conn, user, org)
        with pytest.raises(
            psycopg.errors.ForeignKeyViolation
        ):  # the same made-up patient session passes the trigger and meets its foreign key
            seed_table_for(world.conn, "patient_sessions", org)


class TestTheApproverSelfGrantBackstop:
    def _insert(self, c, org, user, assigned_by, role="Approver"):
        return run(
            c,
            "INSERT INTO public.role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) VALUES (%s, %s, %s, %s, now(), 'basis')",
            (user, org, role, assigned_by),
        )

    def test_an_application_role_cannot_make_an_approver_assignment_for_the_person_it_is_made_by(self, world):
        org, admin, token = fresh_org(world.conn)
        other = new_user(world.conn, org, f"o-{uuid.uuid4().hex[:6]}@org.test", role="Orderer")
        with web_conn(token) as c:
            got = self._insert(c, org, admin, admin)  # the Administrator grants themselves Approver
            assert got[0] == "err" and got[1] == "42501" and "Approver" in got[2], got
            assert self._insert(c, org, other, admin)[0] == "ok"  # a different assigner is the normal path
            assert (
                self._insert(c, org, admin, admin, role="Interpreter")[0] == "ok"
            )  # only Approver is backstopped (the application checks the rest)
            assert (
                self._insert(c, org, other, other, role="Administrator")[0] == "ok"
            )  # provisioning's own Administrator self-assignment is not touched

    def test_the_owner_and_the_definer_functions_are_not_application_roles(self, world):
        org, admin, _t = fresh_org(world.conn)
        world.conn.execute(
            "INSERT INTO role_assignments (user_id, org_id, role, assigned_by, assigned_at, basis) VALUES (%s, %s, 'Approver', %s, now(), 'dba')",
            (admin, org, admin),
        )  # a DBA / fixture INSERT as the owner is allowed: the backstop is against the application's roles


class TestTheUnboundRolesCannotReachTheNewColumns:
    def test_a_role_with_no_binding_sees_no_organisation_row_at_all(self, world):
        c = login_as("clinical_web")
        try:
            got = run(c, "SELECT count(*) FROM public.organisations")
            assert got == ("ok", [(0,)])
        finally:
            c.close()
