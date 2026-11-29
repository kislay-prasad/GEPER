"""
HOSPITAL ONBOARDING, migration 0024 (work package WP1): STAFF INVITATIONS, from the table's own constraints to the three roles' functions. Real logins on the
final schema (0001..0024, from schema.sql); scratch PostgreSQL only.

  1. CONSTRAINTS   what the TABLE enforces whoever writes it (the owner included): one creator, the purpose/creator/target pairing, the role vocabulary,
                   an Approver needs a basis, expiry bounded to 14 days, a 32-byte hash, ONE ACTIVE INVITATION PER ORGANISATION AND ADDRESS (case-insensitive),
                   the state columns complete, same-organisation foreign keys.
  2. ROW-LEVEL SECURITY   tenant A's Administrator reads A's invitations and never B's, never the token hash, writes nothing; the worker, the authenticator, the
                   legacy roles and an unbound connection read nothing; the platform reads initial-administrator rows only and never the hash.
  3. OPERATOR      `platform_invite_initial_administrator` / `platform_revoke_invitation` / `platform_rotate_invitation`.
  4. TENANT        `tenant_invitation_create|revoke|rotate`, `tenant_password_reset_invite`: gate, vocabulary, ceilings, duplicates, no cross-tenant reach.
  5. ACTIVATION    `auth_invitation_lookup` / `auth_invitation_activate` / `auth_password_reset_complete`: single use (also under concurrency), expiry, revocation,
                   suspended organisation, the roles come from THE ROW, the inviter must still be an Administrator, the organisation goes pending -> active, a session
                   can then be minted, and every refusal of the token has the same SQLSTATE and text.
"""

import datetime as dt
import threading
import uuid

import pytest

from clinical.tests.onb_db_support import (
    audit_rows,
    digest,
    fresh_org,
    hours,
    last_log_id,
    make_ops,
    platform_conn,
    run,
    sha,
    tokens,
    web_conn,
)
from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    AUTH,
    WEB,
    WORKER,
    insert_session,
    login_as,
    new_user,
    outcome,
    world,
)

# ruff: noqa: F811

PWHASH = "$2b$04$" + "p" * 53


@pytest.fixture(scope="module")
def ops(world):
    return make_ops(world.conn)


def _err(got, sqlstate, prefix=""):
    assert got[0] == "err" and got[1] == sqlstate and prefix in got[2], got


def _insert_invitation(conn, org, email=None, **overrides):
    """SETUP / CONSTRAINT PROBES (superuser): one syntactically complete invitation row, with the fields a test wants to break overridden."""
    first_user = conn.execute("SELECT user_id FROM users WHERE org_id = %s LIMIT 1", (org,)).fetchone()
    row = {
        "org_id": org,
        "email": email or f"probe-{uuid.uuid4().hex[:6]}@h.test",
        "purpose": "staff_member",
        "proposed_roles": ["Interpreter"],
        "token_hash": tokens()[1],
        "expires_at": hours(48),
        "created_by_user": first_user[0] if first_user else None,
    }
    row.update(overrides)
    names = ", ".join(row)
    return conn.execute(
        f"INSERT INTO staff_invitations ({names}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING invitation_id",
        list(row.values()),
    ).fetchone()[0]  # noqa: S608


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 1. THE TABLE'S OWN CONSTRAINTS (the owner is bound by them too)
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


class TestTheTableEnforcesTheRulesWhoeverWritesIt:
    def _probe(self, world, **overrides):
        psycopg = pytest.importorskip("psycopg")
        org, _user, _t = fresh_org(world.conn)
        with pytest.raises(psycopg.errors.IntegrityError) as caught:
            with world.conn.transaction():
                _insert_invitation(world.conn, org, **overrides)
        return caught.value

    def test_a_valid_row_is_accepted_and_the_address_key_is_the_lower_cased_address(self, world):
        org, _u, _t = fresh_org(world.conn)
        inv = _insert_invitation(world.conn, org, "Mixed.Case@H.test")
        assert world.conn.execute("SELECT email, email_key, status, resend_count FROM staff_invitations WHERE invitation_id = %s", (inv,)).fetchone() == (
            "Mixed.Case@H.test", "mixed.case@h.test", "pending", 0,
        )  # fmt: skip

    @pytest.mark.parametrize(
        "overrides, constraint",
        (
            ({"token_hash": b"x" * 31}, "token_hash"),
            ({"token_hash": b"x" * 33}, "token_hash"),
            ({"email": "not-an-address"}, "email"),
            ({"email": " padded@h.test"}, "email"),
            ({"email": "a b@h.test"}, "email"),
            ({"email": "x" * 320 + "@h.test"}, "email"),
            ({"purpose": "super_administrator"}, "purpose"),
            ({"proposed_roles": ["System"]}, "staff_invitations_roles_known"),
            ({"proposed_roles": ["Root"]}, "staff_invitations_roles_known"),
            ({"proposed_roles": ["Approver"]}, "staff_invitations_approver_needs_basis"),
            (
                {"proposed_roles": ["Interpreter"], "approver_basis": "not an approver"},
                "staff_invitations_basis_only_for_approver",
            ),
            ({"proposed_roles": ["Approver"], "approver_basis": "   "}, "approver_basis"),
            (
                {"expires_at": dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)},
                "staff_invitations_expiry_bounded",
            ),
            ({"expires_at": hours(24 * 14 + 1)}, "staff_invitations_expiry_bounded"),
            ({"created_by_user": None}, "staff_invitations_one_creator"),
            (
                {"purpose": "initial_administrator", "proposed_roles": ["Administrator"]},
                "staff_invitations_creator_matches_purpose",
            ),
            ({"purpose": "password_reset", "proposed_roles": []}, "staff_invitations_target_matches_purpose"),
            ({"purpose": "password_reset", "proposed_roles": ["Orderer"]}, "staff_invitations_roles_match_purpose"),
            ({"status": "accepted"}, "staff_invitations_accepted_complete"),
            ({"status": "revoked"}, "staff_invitations_revoked_complete"),
            ({"status": "archived"}, "status"),
            ({"resend_count": -1}, "resend_count"),
        ),
    )
    def test_each_rule_is_a_constraint_not_a_convention(self, world, overrides, constraint):
        caught = self._probe(world, **overrides)
        assert constraint in str(caught) or constraint in (getattr(caught.diag, "constraint_name", "") or ""), (
            overrides,
            str(caught)[:200],
        )

    def test_an_initial_administrator_invitation_can_only_carry_exactly_the_administrator_role_and_an_operator_as_creator(
        self, world, ops
    ):
        psycopg = pytest.importorskip("psycopg")
        org, _u, _t = fresh_org(world.conn, admin=False)
        ok = _insert_invitation(
            world.conn,
            org,
            "first@h.test",
            purpose="initial_administrator",
            proposed_roles=["Administrator"],
            created_by_user=None,
            created_by_operator=ops.a1,
        )
        assert ok
        for roles in (["Interpreter"], ["Administrator", "Approver"], []):
            with pytest.raises(psycopg.errors.CheckViolation):
                with world.conn.transaction():
                    _insert_invitation(
                        world.conn, org, f"x{len(roles)}@h.test", purpose="initial_administrator", proposed_roles=roles, approver_basis="b" if "Approver" in roles else None,
                        created_by_user=None, created_by_operator=ops.a1,
                    )  # fmt: skip

    def test_one_active_invitation_per_organisation_and_address_regardless_of_case_or_purpose(self, world):
        psycopg = pytest.importorskip("psycopg")
        org, user, _t = fresh_org(world.conn)
        other_org, _u2, _t2 = fresh_org(world.conn)
        first = _insert_invitation(world.conn, org, "Dupe@H.test")
        with pytest.raises(psycopg.errors.UniqueViolation) as caught:
            with world.conn.transaction():
                _insert_invitation(world.conn, org, "dupe@h.TEST")
        assert "staff_invitations_one_pending_per_email" in str(caught.value)
        with pytest.raises(
            psycopg.errors.UniqueViolation
        ):  # a password reset for the same address counts too (any purpose)
            with world.conn.transaction():
                _insert_invitation(
                    world.conn, org, "dupe@h.test", purpose="password_reset", proposed_roles=[], target_user_id=user
                )
        assert _insert_invitation(world.conn, other_org, "dupe@h.test")  # another organisation: never a conflict
        # once the first is revoked, accepted or expired the address is free again
        world.conn.execute(
            "UPDATE staff_invitations SET status = 'revoked', revoked_at = now(), revoked_by_user = created_by_user WHERE invitation_id = %s",
            (first,),
        )
        second = _insert_invitation(world.conn, org, "dupe@h.test")
        world.conn.execute("UPDATE staff_invitations SET status = 'expired' WHERE invitation_id = %s", (second,))
        assert _insert_invitation(world.conn, org, "dupe@h.test")

    def test_the_hash_is_unique_across_the_whole_table_so_one_token_names_one_invitation(self, world):
        psycopg = pytest.importorskip("psycopg")
        org_a, _u, _t = fresh_org(world.conn)
        org_b, _u2, _t2 = fresh_org(world.conn)
        digest_ = tokens()[1]
        _insert_invitation(world.conn, org_a, "one@h.test", token_hash=digest_)
        with pytest.raises(psycopg.errors.UniqueViolation) as caught:
            with world.conn.transaction():
                _insert_invitation(world.conn, org_b, "two@h.test", token_hash=digest_)
        assert "staff_invitations_token_hash_unique" in str(caught.value)

    def test_the_creator_and_the_accepter_must_be_users_of_the_invitations_own_organisation(self, world):
        psycopg = pytest.importorskip("psycopg")
        org_a, _u, _t = fresh_org(world.conn)
        org_b, user_b, _t2 = fresh_org(world.conn)
        for override in ({"created_by_user": user_b},):
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                with world.conn.transaction():
                    _insert_invitation(world.conn, org_a, "fk@h.test", **override)
        inv = _insert_invitation(world.conn, org_a, "fk2@h.test")
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            with world.conn.transaction():
                world.conn.execute(
                    "UPDATE staff_invitations SET status = 'accepted', accepted_at = now(), accepted_user_id = %s WHERE invitation_id = %s",
                    (user_b, inv),
                )

    def test_a_revocation_names_exactly_one_revoker(self, world, ops):
        psycopg = pytest.importorskip("psycopg")
        org, user, _t = fresh_org(world.conn)
        inv = _insert_invitation(world.conn, org, "rv@h.test")
        with pytest.raises(psycopg.errors.CheckViolation):
            with world.conn.transaction():
                world.conn.execute(
                    "UPDATE staff_invitations SET status = 'revoked', revoked_at = now(), revoked_by_user = %s, revoked_by_operator = %s WHERE invitation_id = %s",
                    (user, ops.a1, inv),
                )
        with pytest.raises(psycopg.errors.CheckViolation):
            with world.conn.transaction():
                world.conn.execute(
                    "UPDATE staff_invitations SET status = 'revoked', revoked_at = now() WHERE invitation_id = %s",
                    (inv,),
                )


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 2. ROW-LEVEL SECURITY ON staff_invitations
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


@pytest.fixture()
def two_orgs_with_invitations(world, ops):
    """Organisations `a` and `b` of the shared world, each holding one STAFF invitation and one INITIAL-ADMINISTRATOR invitation (plus the catalogue-seeded row)."""
    out = {}
    for tag, org, creator in (("a", world.a, world.user_a), ("b", world.b, world.user_b)):
        staff = _insert_invitation(
            world.conn, org, f"staff-{tag}-{uuid.uuid4().hex[:6]}@h.test", created_by_user=creator
        )
        first = _insert_invitation(
            world.conn, org, f"first-{tag}-{uuid.uuid4().hex[:6]}@h.test", purpose="initial_administrator", proposed_roles=["Administrator"], created_by_user=None,
            created_by_operator=ops.a1,
        )  # fmt: skip
        out[tag] = (staff, first)
    return out


class TestRowLevelSecurityOnInvitations:
    def test_tenant_a_reads_its_own_invitations_and_never_tenant_bs(self, world, two_orgs_with_invitations):
        from clinical.tests.verify_data11_support import token_hash  # noqa: F401

        mine = {
            r[0]
            for r in world.conn.execute("SELECT invitation_id FROM staff_invitations WHERE org_id = %s", (world.a,))
        }
        theirs = {
            r[0]
            for r in world.conn.execute("SELECT invitation_id FROM staff_invitations WHERE org_id = %s", (world.b,))
        }
        assert mine and theirs and not (mine & theirs)
        with web_conn(world.token_a) as c:
            got = run(c, "SELECT invitation_id, org_id FROM public.staff_invitations")
            assert got[0] == "ok" and {r[0] for r in got[1]} == mine and {r[1] for r in got[1]} == {world.a}
            assert run(c, "SELECT count(*) FROM public.staff_invitations WHERE org_id = %s", (world.b,))[1] == [(0,)]
            for invitation in two_orgs_with_invitations["b"]:
                assert run(c, "SELECT count(*) FROM public.staff_invitations WHERE invitation_id = %s", (invitation,))[
                    1
                ] == [(0,)]
        with web_conn(world.token_b) as c:
            assert {r[0] for r in run(c, "SELECT invitation_id FROM public.staff_invitations")[1]} == theirs

    def test_the_request_role_never_reads_the_hash_and_never_writes(self, world, two_orgs_with_invitations):
        with web_conn(world.token_a) as c:
            for sql in (
                "SELECT token_hash FROM public.staff_invitations",
                "SELECT * FROM public.staff_invitations",
                "SELECT count(*) FROM public.staff_invitations WHERE token_hash IS NOT NULL",
                "SELECT 1 FROM public.staff_invitations ORDER BY token_hash",
                "UPDATE public.staff_invitations SET status = 'accepted'",
                "UPDATE public.staff_invitations SET token_hash = decode(repeat('ab', 32), 'hex')",
                "DELETE FROM public.staff_invitations",
                "TRUNCATE public.staff_invitations",
            ):
                got = run(c, sql)
                assert got[0] == "err" and got[1] == "42501", (sql, got)
            got = run(
                c,
                "INSERT INTO public.staff_invitations (org_id, email, purpose, token_hash, created_by_user, expires_at) VALUES (%s, 'forged@h.test', 'staff_member', decode(repeat('ab', 32), 'hex'), %s, now() + interval '1 day')",
                (world.a, world.user_a),
            )
            assert got[0] == "err" and got[1] == "42501", got
            # the columns it MAY read are exactly those that are not the hash
            assert (
                run(
                    c,
                    "SELECT invitation_id, email, email_key, purpose, status, proposed_roles, expires_at, created_by_user FROM public.staff_invitations",
                )[0]
                == "ok"
            )

    @pytest.mark.parametrize("role", (WORKER, AUTH, "clinical_app", "clinical_retention"))
    def test_nobody_else_holds_a_privilege_on_the_table(self, world, two_orgs_with_invitations, role):
        c = login_as(role)
        try:
            for sql in (
                "SELECT count(*) FROM public.staff_invitations",
                "SELECT invitation_id FROM public.staff_invitations",
                "SELECT token_hash FROM public.staff_invitations",
            ):
                got = outcome(c, (None, ()), sql)
                assert got[0] == "err" and got[1] == "42501", (role, sql, got[:2])
        finally:
            c.close()

    def test_an_unbound_request_connection_sees_no_row_at_all(self, world, two_orgs_with_invitations):
        c = login_as(WEB)
        try:
            assert outcome(c, (None, ()), "SELECT count(*) FROM public.staff_invitations")[2] == [(0,)]
        finally:
            c.close()

    def test_the_platform_reads_initial_administrator_invitations_of_every_organisation_and_nothing_else_never_the_hash(
        self, world, ops, two_orgs_with_invitations
    ):
        with platform_conn(ops.t1) as c:
            got = run(c, "SELECT invitation_id, org_id, purpose FROM public.staff_invitations")
            assert got[0] == "ok"
            assert {r[2] for r in got[1]} == {"initial_administrator"}
            assert {r[0] for r in got[1]} >= {two_orgs_with_invitations["a"][1], two_orgs_with_invitations["b"][1]}
            assert not (
                {two_orgs_with_invitations["a"][0], two_orgs_with_invitations["b"][0]} & {r[0] for r in got[1]}
            )  # the staff invitations are not visible
            for sql in (
                "SELECT token_hash FROM public.staff_invitations",
                "SELECT * FROM public.staff_invitations",
                "SELECT approver_basis FROM public.staff_invitations",
                "SELECT created_by_user FROM public.staff_invitations",
                "UPDATE public.staff_invitations SET status = 'revoked'",
                "DELETE FROM public.staff_invitations",
            ):
                got = run(c, sql)
                assert got[0] == "err" and got[1] == "42501", (sql, got)

    def test_the_policies_are_the_designed_five(self, world):
        policies = {
            r[0]: (set(r[1]), r[2])
            for r in world.conn.execute(
                "SELECT policyname, roles, cmd FROM pg_policies WHERE schemaname = 'public' AND tablename = 'staff_invitations'"
            )
        }
        assert policies == {
            "tenant_bound": ({"clinical_web", "clinical_worker"}, "ALL"),
            "tenant_bound_retention": ({"clinical_retention"}, "ALL"),
            "auth_all": ({"clinical_auth"}, "ALL"),
            "platform_initial_administrator": ({"clinical_platform"}, "SELECT"),
        }
        assert world.conn.execute("SELECT relrowsecurity FROM pg_class WHERE relname = 'staff_invitations'").fetchone()[
            0
        ]


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 3. OPERATOR INVITATION FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════


def _pending_org(world, ops, name=None):
    with platform_conn(ops.t1) as c:
        org = run(
            c,
            "SELECT public.platform_register_organisation(%s, NULL, '{}'::jsonb)",
            (name or f"Invite Probe {uuid.uuid4().hex[:6]}",),
        )[1][0][0]
        c.commit()
    return org


def _invite(c, org, email, digest_=None, expires=None):
    return run(
        c,
        "SELECT public.platform_invite_initial_administrator(%s, %s, %s, %s)",
        (org, email, digest_ or tokens()[1], expires or hours(72)),
    )


class TestOperatorInvitesTheInitialAdministrator:
    def test_it_stores_only_the_hash_returns_only_the_id_and_audits_the_operator(self, world, ops):
        org = _pending_org(world, ops)
        raw, digest_ = tokens()
        before = last_log_id(world.conn)
        with platform_conn(ops.t2) as c:
            got = _invite(c, org, "  Dr.First@Hospital.test ", digest_)
            assert (
                got[0] == "ok" and len(got[1]) == 1 and len(got[1][0]) == 1
            )  # one value: the invitation id, nothing about any user
            c.commit()
        inv = got[1][0][0]
        row = world.conn.execute(
            "SELECT email, email_key, purpose, proposed_roles, status, token_hash, created_by_operator, created_by_user FROM staff_invitations WHERE invitation_id = %s",
            (inv,),
        ).fetchone()
        assert row == (
            "Dr.First@Hospital.test",
            "dr.first@hospital.test",
            "initial_administrator",
            ["Administrator"],
            "pending",
            digest_,
            ops.a2,
            None,
        )
        assert raw not in bytes(row[5]) and sha(raw) == bytes(
            row[5]
        )  # the database holds the SHA-256 of the token, never the token
        (log,) = audit_rows(world.conn, "initial_administrator_invited", since=before)
        assert (log[1], log[2], log[3], log[6]) == (org, ops.a2, "PlatformOperator", str(inv))
        assert (
            log[8]["email"] == "Dr.First@Hospital.test"
            and log[8]["roles"] == ["Administrator"]
            and "hash" not in str(log[8]).lower()
        )

    def test_refusals_leave_nothing_behind(self, world, ops):
        org = _pending_org(world, ops)
        suspended = _pending_org(world, ops)
        with platform_conn(ops.t1) as c:
            run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (suspended,))
            c.commit()
        have_admin, _admin, _t = fresh_org(world.conn)
        before = digest(world.conn, ("staff_invitations", "audit_log"))
        with platform_conn(ops.t1) as c:
            _err(_invite(c, org, "no-at-sign"), "22023", "invalid_email")
            _err(_invite(c, org, "a@h.test", digest_=b"x" * 31), "22023", "invalid_token_hash")
            _err(_invite(c, org, "a@h.test", expires=hours(-1)), "22023", "invalid_expiry")
            _err(_invite(c, org, "a@h.test", expires=hours(24 * 15)), "22023", "invalid_expiry")
            _err(_invite(c, uuid.uuid4(), "a@h.test"), "P0002", "no such organisation")
            _err(_invite(c, suspended, "a@h.test"), "55000", "organisation_suspended")
            _err(_invite(c, have_admin, "a@h.test"), "55000", "organisation_has_administrator")
        assert digest(world.conn, ("staff_invitations", "audit_log")) == before

    def test_the_address_must_not_already_be_a_user_and_holds_one_pending_invitation_at_most(self, world, ops):
        org = _pending_org(world, ops)
        new_user(world.conn, org, "taken@h.test", role="Orderer")  # a user exists in this (still pending) organisation
        with platform_conn(ops.t1) as c:
            _err(_invite(c, org, "TAKEN@h.test"), "23505", "user_email_in_use")
            assert _invite(c, org, "free@h.test")[0] == "ok"
            _err(_invite(c, org, "Free@H.test"), "23505", "invitation_already_pending")
            c.commit()

    def test_an_expired_pending_invitation_stops_holding_the_address_and_is_marked_expired(self, world, ops):
        org = _pending_org(world, ops)
        with platform_conn(ops.t1) as c:
            first = _invite(c, org, "late@h.test")[1][0][0]
            c.commit()
        world.conn.execute(
            "UPDATE staff_invitations SET created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 day' WHERE invitation_id = %s",
            (first,),
        )
        with platform_conn(ops.t2) as c:
            second = _invite(c, org, "late@h.test")
            assert second[0] == "ok" and second[1][0][0] != first
            c.commit()
        assert (
            world.conn.execute("SELECT status FROM staff_invitations WHERE invitation_id = %s", (first,)).fetchone()[0]
            == "expired"
        )

    def test_revoke_kills_the_token_is_idempotent_and_touches_only_initial_administrator_rows(self, world, ops):
        org = _pending_org(world, ops)
        raw, digest_ = tokens()
        with platform_conn(ops.t1) as c:
            inv = _invite(c, org, "rev@h.test", digest_)[1][0][0]
            c.commit()
        a = login_as(AUTH)
        try:
            assert run(a, "SELECT count(*) FROM public.auth_invitation_lookup(%s)", (digest_,))[1] == [(1,)]
            a.rollback()
        finally:
            a.close()
        before = last_log_id(world.conn)
        with platform_conn(ops.t2) as c:
            assert run(c, "SELECT public.platform_revoke_invitation(%s)", (inv,))[1] == [(True,)]
            assert run(c, "SELECT public.platform_revoke_invitation(%s)", (inv,))[1] == [(False,)]
            c.commit()
        assert world.conn.execute(
            "SELECT status, revoked_by_operator, revoked_by_user FROM staff_invitations WHERE invitation_id = %s",
            (inv,),
        ).fetchone() == ("revoked", ops.a2, None)
        a = login_as(AUTH)
        try:
            assert run(a, "SELECT count(*) FROM public.auth_invitation_lookup(%s)", (digest_,))[1] == [(0,)]
        finally:
            a.close()
        assert [(r[2], r[4]) for r in audit_rows(world.conn, "invitation_revoked", since=before)] == [
            (ops.a2, "invitation_revoked")
        ]
        # a STAFF invitation of a hospital is not the operator's to revoke
        other_org, _u, _t = fresh_org(world.conn)
        staff = _insert_invitation(world.conn, other_org, "staff@h.test")
        with platform_conn(ops.t1) as c:
            _err(run(c, "SELECT public.platform_revoke_invitation(%s)", (staff,)), "P0002", "no such invitation")
            _err(run(c, "SELECT public.platform_revoke_invitation(gen_random_uuid())"), "P0002", "no such invitation")

    def test_rotate_replaces_the_hash_the_old_token_dies_and_an_expired_invitation_is_revived(self, world, ops):
        org = _pending_org(world, ops)
        old_raw, old_hash = tokens()
        new_raw, new_hash = tokens()
        with platform_conn(ops.t1) as c:
            inv = _invite(c, org, "rot@h.test", old_hash)[1][0][0]
            c.commit()
        new_expiry = hours(96)
        before = last_log_id(world.conn)
        with platform_conn(ops.t2) as c:
            got = run(c, "SELECT public.platform_rotate_invitation(%s, %s, %s)", (inv, new_hash, new_expiry))
            assert got[0] == "ok"
            c.commit()
        assert world.conn.execute(
            "SELECT token_hash, resend_count, status FROM staff_invitations WHERE invitation_id = %s", (inv,)
        ).fetchone() == (new_hash, 1, "pending")
        a = login_as(AUTH)
        try:
            assert run(a, "SELECT count(*) FROM public.auth_invitation_lookup(%s)", (old_hash,))[1] == [
                (0,)
            ]  # the old token is dead
            assert run(a, "SELECT count(*) FROM public.auth_invitation_lookup(%s)", (new_hash,))[1] == [(1,)]
        finally:
            a.close()
        (log,) = audit_rows(world.conn, "invitation_resent", since=before)
        assert log[2] == ops.a2 and "hash" not in str(log[8]).lower()
        # expired (stored or derived): rotating revives it; accepted / revoked ones cannot be rotated
        world.conn.execute(
            "UPDATE staff_invitations SET created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 day' WHERE invitation_id = %s",
            (inv,),
        )
        with platform_conn(ops.t1) as c:
            assert (
                run(c, "SELECT public.platform_rotate_invitation(%s, %s, %s)", (inv, tokens()[1], hours(24)))[0] == "ok"
            )
            assert run(c, "SELECT public.platform_revoke_invitation(%s)", (inv,))[1] == [(True,)]
            _err(
                run(c, "SELECT public.platform_rotate_invitation(%s, %s, %s)", (inv, tokens()[1], hours(24))),
                "55000",
                "invitation_not_open",
            )
            _err(
                run(c, "SELECT public.platform_rotate_invitation(%s, %s, %s)", (inv, b"short", hours(24))),
                "22023",
                "invalid_token_hash",
            )
        del old_raw, new_raw


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 4. TENANT INVITATION FUNCTIONS
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════

CREATE = "SELECT public.tenant_invitation_create(%s, %s, %s::text[], %s, %s::interval)"


class TestAnAdministratorInvitesStaff:
    def test_it_creates_a_pending_invitation_with_the_roles_the_basis_and_the_administrator_as_creator(self, world):
        org, admin, token = fresh_org(world.conn)
        raw, digest_ = tokens()
        before = last_log_id(world.conn)
        with web_conn(token) as c:
            got = run(
                c,
                CREATE,
                (
                    "New.Person@H.test",
                    digest_,
                    ["Interpreter", "Approver"],
                    "ISO 15189 qualification file 12",
                    "3 days",
                ),
            )
            assert got[0] == "ok"
            c.commit()
        inv = got[1][0][0]
        row = world.conn.execute(
            "SELECT org_id, email, purpose, proposed_roles, approver_basis, token_hash, status, created_by_user, created_by_operator, expires_at > now() + interval '71 hours' "
            "FROM staff_invitations WHERE invitation_id = %s", (inv,)
        ).fetchone()  # fmt: skip
        assert row == (
            org,
            "New.Person@H.test",
            "staff_member",
            ["Interpreter", "Approver"],
            "ISO 15189 qualification file 12",
            digest_,
            "pending",
            admin,
            None,
            True,
        )
        (log,) = audit_rows(world.conn, "staff_invited", since=before)
        assert (log[1], log[2], log[3], log[6]) == (org, admin, "Administrator", str(inv))
        assert (
            log[8]["roles"] == ["Interpreter", "Approver"]
            and "hash" not in str(log[8]).lower()
            and "ISO 15189" not in str(log[8])
        )  # the basis text stays out of the audit row
        del raw

    def test_the_default_lifetime_is_72_hours(self, world):
        org, _a, token = fresh_org(world.conn)
        with web_conn(token) as c:
            inv = run(c, CREATE, ("d@h.test", tokens()[1], ["Orderer"], None, None))[1][0][0]
            c.commit()
        assert world.conn.execute(
            "SELECT expires_at - created_at FROM staff_invitations WHERE invitation_id = %s", (inv,)
        ).fetchone()[0] == dt.timedelta(hours=72)
        del org

    @pytest.mark.parametrize(
        "args, sqlstate, prefix",
        (
            (("not-an-address", "h", ["Orderer"], None, None), "22023", "invalid_email"),
            (("a@h.test", b"x" * 31, ["Orderer"], None, None), "22023", "invalid_token_hash"),
            (("a@h.test", "h", ["System"], None, None), "22023", "invalid_role"),
            (("a@h.test", "h", ["Root"], None, None), "22023", "invalid_role"),
            (("a@h.test", "h", ["Approver"], None, None), "22023", "approver_basis_required"),
            (("a@h.test", "h", ["Approver"], "   ", None), "22023", "approver_basis_required"),
            (
                ("a@h.test", "h", ["Orderer"], "a basis without an Approver", None),
                "22023",
                "approver_basis_not_applicable",
            ),
            (("a@h.test", "h", ["Orderer"], None, "15 days"), "22023", "invalid_expiry"),
            (("a@h.test", "h", ["Orderer"], None, "0 seconds"), "22023", "invalid_expiry"),
            (("a@h.test", "h", ["Orderer"], None, "-1 hour"), "22023", "invalid_expiry"),
        ),
    )
    def test_invalid_arguments_are_refused_and_nothing_is_written(self, world, args, sqlstate, prefix):
        _org, _a, token = fresh_org(world.conn)
        email, h, roles, basis, ttl = args
        digest_ = h if isinstance(h, bytes) or h is None else tokens()[1]
        before = digest(world.conn, ("staff_invitations", "audit_log"))
        with web_conn(token) as c:
            _err(run(c, CREATE, (email, digest_, roles, basis, ttl)), sqlstate, prefix)
        assert digest(world.conn, ("staff_invitations", "audit_log")) == before

    def test_an_existing_user_a_pending_invitation_and_a_suspended_organisation_are_refused(self, world):
        org, _admin, token = fresh_org(world.conn)
        new_user(world.conn, org, "Already.Here@h.test", role="Orderer")
        with web_conn(token) as c:
            _err(
                run(c, CREATE, ("already.here@H.TEST", tokens()[1], ["Orderer"], None, None)),
                "23505",
                "user_email_in_use",
            )
            assert run(c, CREATE, ("fresh@h.test", tokens()[1], ["Orderer"], None, None))[0] == "ok"
            _err(
                run(c, CREATE, ("FRESH@h.test", tokens()[1], ["Auditor"], None, None)),
                "23505",
                "invitation_already_pending",
            )
            c.commit()
        world.conn.execute("UPDATE organisations SET disabled = true WHERE org_id = %s", (org,))
        with web_conn(token) as c:
            _err(
                run(c, CREATE, ("later@h.test", tokens()[1], ["Orderer"], None, None)),
                "55000",
                "organisation_not_active",
            )

    def test_only_a_bound_administrator_of_the_organisation_may_call_it(self, world):
        org, _admin, token = fresh_org(world.conn)
        orderer = new_user(world.conn, org, "orderer@h.test", role="Orderer")
        before = digest(world.conn, ("staff_invitations",))
        c = login_as(WEB)
        try:
            _err(
                run(c, CREATE, ("x@h.test", tokens()[1], ["Orderer"], None, None)),
                "42501",
                "not bound to a staff session",
            )
        finally:
            c.close()
        with web_conn(insert_session(world.conn, orderer, org)) as c:
            _err(run(c, CREATE, ("x@h.test", tokens()[1], ["Orderer"], None, None)), "42501", "not an Administrator")
        assert digest(world.conn, ("staff_invitations",)) == before

    def test_a_revoked_administrator_assignment_stops_the_gate(self, world):
        org, admin, token = fresh_org(world.conn)
        world.conn.execute(
            "UPDATE role_assignments SET revoked_at = now(), revoked_by = user_id WHERE user_id = %s AND role = 'Administrator'",
            (admin,),
        )
        with web_conn(token) as c:
            _err(run(c, CREATE, ("x@h.test", tokens()[1], ["Orderer"], None, None)), "42501", "not an Administrator")


class TestRevokeRotateAndPasswordResetStayInsideTheOrganisation:
    def _staff_invitation(self, world, token, email="staff@h.test"):
        with web_conn(token) as c:
            inv = run(c, CREATE, (email, tokens()[1], ["Orderer"], None, None))[1][0][0]
            c.commit()
        return inv

    def test_revoke_and_rotate_work_on_own_invitations_and_are_not_found_for_another_organisations_or_the_operators(
        self, world, ops
    ):
        org_a, _a, token_a = fresh_org(world.conn)
        org_b, _b, token_b = fresh_org(world.conn)
        mine = self._staff_invitation(world, token_a)
        theirs = self._staff_invitation(world, token_b, "theirs@h.test")
        operator_row = _insert_invitation(
            world.conn,
            org_a,
            "first@h.test",
            purpose="initial_administrator",
            proposed_roles=["Administrator"],
            created_by_user=None,
            created_by_operator=ops.a1,
        )
        new_hash = tokens()[1]
        with web_conn(token_a) as c:
            _err(run(c, "SELECT public.tenant_invitation_revoke(%s)", (theirs,)), "P0002", "no such invitation")
            _err(
                run(c, "SELECT public.tenant_invitation_rotate(%s, %s, NULL)", (theirs, new_hash)),
                "P0002",
                "no such invitation",
            )
            _err(
                run(c, "SELECT public.tenant_invitation_revoke(%s)", (operator_row,)), "P0002", "no such invitation"
            )  # the OPERATOR's invitation of the same organisation
            _err(
                run(c, "SELECT public.tenant_invitation_rotate(%s, %s, NULL)", (operator_row, new_hash)),
                "P0002",
                "no such invitation",
            )
            got = run(c, "SELECT public.tenant_invitation_rotate(%s, %s, '5 days'::interval)", (mine, new_hash))
            assert got[0] == "ok"
            _err(
                run(c, "SELECT public.tenant_invitation_rotate(%s, %s, '15 days'::interval)", (mine, tokens()[1])),
                "22023",
                "invalid_expiry",
            )
            assert run(c, "SELECT public.tenant_invitation_revoke(%s)", (mine,))[1] == [(True,)]
            assert run(c, "SELECT public.tenant_invitation_revoke(%s)", (mine,))[1] == [(False,)]
            _err(
                run(c, "SELECT public.tenant_invitation_rotate(%s, %s, NULL)", (mine, tokens()[1])),
                "55000",
                "invitation_not_open",
            )
            c.commit()
        assert world.conn.execute(
            "SELECT status, revoked_by_user IS NOT NULL FROM staff_invitations WHERE invitation_id = %s", (theirs,)
        ).fetchone() == ("pending", False)
        assert (
            world.conn.execute(
                "SELECT status FROM staff_invitations WHERE invitation_id = %s", (operator_row,)
            ).fetchone()[0]
            == "pending"
        )
        del org_b

    def test_a_password_reset_invitation_targets_a_user_of_the_organisation_other_than_the_caller(self, world):
        org, admin, token = fresh_org(world.conn)
        other_org, other_admin, _t = fresh_org(world.conn)
        member = new_user(world.conn, org, "member@h.test", role="Orderer")
        disabled = new_user(world.conn, org, "gone@h.test", role="Orderer")
        world.conn.execute("UPDATE users SET disabled = true WHERE user_id = %s", (disabled,))
        system = new_user(world.conn, org, "system@h.test", role="Orderer")
        world.conn.execute("UPDATE users SET is_system_account = true WHERE user_id = %s", (system,))
        before = last_log_id(world.conn)
        with web_conn(token) as c:
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (other_admin, tokens()[1])),
                "P0002",
                "no such user",
            )  # another organisation's user
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (admin, tokens()[1])),
                "55000",
                "user_not_resettable",
            )  # not their own
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (disabled, tokens()[1])),
                "55000",
                "user_not_resettable",
            )
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (system, tokens()[1])),
                "55000",
                "user_not_resettable",
            )
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, '15 days')", (member, tokens()[1])),
                "22023",
                "invalid_expiry",
            )
            got = run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (member, tokens()[1]))
            assert got[0] == "ok"
            _err(
                run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (member, tokens()[1])),
                "23505",
                "invitation_already_pending",
            )
            c.commit()
        row = world.conn.execute(
            "SELECT purpose, target_user_id, email, proposed_roles, created_by_user FROM staff_invitations WHERE invitation_id = %s",
            (got[1][0][0],),
        ).fetchone()
        assert row == ("password_reset", member, "member@h.test", [], admin)
        (log,) = audit_rows(world.conn, "password_reset_invited", since=before)
        assert log[2] == admin and log[8]["target_user_id"] == str(member)
        del other_org


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# 5. LOOKUP AND ACTIVATION (the authenticator)
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════

ACTIVATE = "SELECT * FROM public.auth_invitation_activate(%s, %s, %s, %s, %s::text[], %s, NULL)"
GENERIC = "invalid or expired invitation"


def _activate(
    digest_, name="Ada Admin", password=PWHASH, secret="encrypted-secret", step=41, backups=("b1", "b2", "b3")
):
    c = login_as(AUTH)
    try:
        got = run(c, ACTIVATE, (digest_, password, secret, step, list(backups), name))
        if got[0] == "ok":
            c.commit()
        return got
    finally:
        c.close()


def _lookup(digest_):
    c = login_as(AUTH)
    try:
        return run(c, "SELECT * FROM public.auth_invitation_lookup(%s)", (digest_,))
    finally:
        c.close()


class TestLookup:
    def test_a_valid_token_returns_what_the_page_needs_and_never_the_hash_or_the_creator(self, world, ops):
        org = _pending_org(world, ops, "Lookup Hospital")
        raw, digest_ = tokens()
        with platform_conn(ops.t1) as c:
            inv = _invite(c, org, "who@h.test", digest_)[1][0][0]
            c.commit()
        got = _lookup(digest_)
        assert got[0] == "ok" and len(got[1]) == 1
        row = got[1][0]
        assert (
            row[:5] == (inv, org, "Lookup Hospital", "who@h.test", "initial_administrator")
            and row[5] == ["Administrator"]
            and row[7] is None
        )
        c = login_as(AUTH)
        try:
            cursor = c.execute("SELECT * FROM public.auth_invitation_lookup(%s)", (digest_,))
            assert [d.name for d in cursor.description] == [
                "invitation_id",
                "org_id",
                "org_name",
                "email",
                "purpose",
                "proposed_roles",
                "expires_at",
                "target_user_id",
            ]
        finally:
            c.close()
        del raw

    @pytest.mark.parametrize(
        "case", ("unknown", "short", "revoked", "accepted", "expired", "suspended", "derived_expired")
    )
    def test_every_non_usable_token_is_zero_rows_with_no_reason(self, world, ops, case):
        org = _pending_org(world, ops)
        raw, digest_ = tokens()
        with platform_conn(ops.t1) as c:
            inv = _invite(c, org, f"{case}@h.test", digest_)[1][0][0]
            c.commit()
        conn = world.conn
        if case == "revoked":
            conn.execute(
                "UPDATE staff_invitations SET status = 'revoked', revoked_at = now(), revoked_by_operator = %s WHERE invitation_id = %s",
                (ops.a1, inv),
            )
        elif case == "accepted":
            user = new_user(conn, org, "someone@h.test", role="Orderer")
            conn.execute(
                "UPDATE staff_invitations SET status = 'accepted', accepted_at = now(), accepted_user_id = %s WHERE invitation_id = %s",
                (user, inv),
            )
        elif case == "expired":
            conn.execute(
                "UPDATE staff_invitations SET status = 'expired', created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 day' WHERE invitation_id = %s",
                (inv,),
            )
        elif case == "derived_expired":
            conn.execute(
                "UPDATE staff_invitations SET created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 second' WHERE invitation_id = %s",
                (inv,),
            )
        elif case == "suspended":
            conn.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (org,))
        arg = {"unknown": sha(b"nobody"), "short": digest_[:8]}.get(case, digest_)
        assert _lookup(arg) == ("ok", [])
        del raw


class TestActivationOfAnInitialAdministrator:
    def _invited(self, world, ops, email="boss@h.test"):
        org = _pending_org(world, ops)
        raw, digest_ = tokens()
        with platform_conn(ops.t1) as c:
            inv = _invite(c, org, email, digest_)[1][0][0]
            c.commit()
        return org, inv, raw, digest_

    def test_one_transaction_creates_the_user_the_factor_the_role_consumes_the_token_and_activates_the_organisation(
        self, world, ops
    ):
        org, inv, _raw, digest_ = self._invited(world, ops)
        assert world.conn.execute(
            "SELECT status, disabled FROM organisations WHERE org_id = %s", (org,)
        ).fetchone() == ("pending", True)
        before = last_log_id(world.conn)
        got = _activate(digest_)
        assert got[0] == "ok" and got[1][0][1] == org
        user = got[1][0][0]
        u = world.conn.execute(
            "SELECT email, full_name, password_hash, password_reset_required, totp_secret, totp_enrolled_at IS NOT NULL, totp_last_used_step, disabled, is_system_account, org_id "
            "FROM users WHERE user_id = %s", (user,)
        ).fetchone()  # fmt: skip
        assert u == ("boss@h.test", "Ada Admin", PWHASH, False, "encrypted-secret", True, 41, False, False, org)
        assert (
            world.conn.execute(
                "SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NULL", (user,)
            ).fetchone()[0]
            == 3
        )
        roles = world.conn.execute(
            "SELECT role, assigned_by, basis, revoked_at FROM role_assignments WHERE user_id = %s", (user,)
        ).fetchall()
        assert roles == [
            ("Administrator", user, None, None)
        ]  # the new user is their own first assigner: nobody else is there yet
        assert world.conn.execute(
            "SELECT status, accepted_user_id, accepted_at IS NOT NULL FROM staff_invitations WHERE invitation_id = %s",
            (inv,),
        ).fetchone() == ("accepted", user, True)
        assert world.conn.execute(
            "SELECT status, disabled FROM organisations WHERE org_id = %s", (org,)
        ).fetchone() == ("active", False)
        actions = [(r[4], r[2], r[3]) for r in audit_rows(world.conn, org=org, since=before)]
        assert ("role_assigned", user, "Administrator") in actions
        assert (
            ("invitation_accepted", user, None) in actions
            and ("user_activated", user, None) in actions
            and ("second_factor_enrolled", user, None) in actions
        )
        text = str([r[8] for r in audit_rows(world.conn, org=org, since=before)])
        assert PWHASH not in text and "encrypted-secret" not in text and "'b1'" not in text and "p" * 20 not in text

    def test_the_new_account_can_be_given_a_session_straight_away_through_the_existing_minting_path(self, world, ops):
        org, _inv, _raw, digest_ = self._invited(world, ops)
        user = _activate(digest_)[1][0][0]
        world.conn.execute(
            "UPDATE users SET auth_verified_at = now() WHERE user_id = %s", (user,)
        )  # what the authenticator writes after verifying the first factor
        a = login_as(AUTH)
        try:
            got = run(
                a,
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                (user, org, sha(b"fresh session token")),
            )
            assert got[0] == "ok", got
            a.commit()
        finally:
            a.close()
        with web_conn(
            b"fresh session token"
        ) as c:  # and the request role binds that session as the new organisation's Administrator
            assert run(c, "SELECT count(*) FROM public.users")[1] == [(1,)]

    def test_the_token_is_single_use_a_replay_is_the_generic_refusal_and_creates_nothing(self, world, ops):
        org, _inv, _raw, digest_ = self._invited(world, ops)
        assert _activate(digest_)[0] == "ok"
        before = digest(
            world.conn, ("users", "role_assignments", "totp_backup_codes", "audit_log", "staff_invitations")
        )
        _err(_activate(digest_), "28000", GENERIC)
        _err(_activate(digest_, name="Mallory"), "28000", GENERIC)
        assert (
            digest(world.conn, ("users", "role_assignments", "totp_backup_codes", "audit_log", "staff_invitations"))
            == before
        )
        assert world.conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (org,)).fetchone()[0] == 1

    def test_two_simultaneous_activations_with_one_token_produce_exactly_one_user(self, world, ops):
        org, _inv, _raw, digest_ = self._invited(world, ops)
        results: list = []
        barrier = threading.Barrier(2)

        def attempt():
            c = login_as(AUTH)
            try:
                barrier.wait(timeout=10)
                got = run(c, ACTIVATE, (digest_, PWHASH, "enc", 1, ["b1"], "Racer"))
                if got[0] == "ok":
                    c.commit()
                else:
                    c.rollback()
                results.append(got)
            finally:
                c.close()

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        assert sorted(r[0] for r in results) == ["err", "ok"], results
        assert [r for r in results if r[0] == "err"][0][1] == "28000"
        assert world.conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (org,)).fetchone()[0] == 1

    @pytest.mark.parametrize("case", ("expired", "revoked", "suspended", "unknown", "short_hash", "null_hash"))
    def test_every_cause_of_a_dead_token_is_the_same_sqlstate_and_text_and_changes_nothing(self, world, ops, case):
        org, inv, raw, digest_ = self._invited(world, ops, email=f"{case}@h.test")
        conn = world.conn
        if case == "expired":
            conn.execute(
                "UPDATE staff_invitations SET created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 second' WHERE invitation_id = %s",
                (inv,),
            )
        elif case == "revoked":
            with platform_conn(ops.t1) as c:
                run(c, "SELECT public.platform_revoke_invitation(%s)", (inv,))
                c.commit()
        elif case == "suspended":
            with platform_conn(ops.t1) as c:
                run(c, "SELECT public.platform_set_organisation_status(%s, 'suspended', 'r')", (org,))
                c.commit()
        arg = {"unknown": sha(b"nobody"), "short_hash": digest_[:5], "null_hash": None}.get(case, digest_)
        before = digest(conn, ("users", "role_assignments", "audit_log"))
        _err(_activate(arg), "28000", GENERIC)
        assert digest(conn, ("users", "role_assignments", "audit_log")) == before
        del raw

    @pytest.mark.parametrize(
        "kwargs, sqlstate",
        (
            ({"password": None}, "22023"),
            ({"secret": None}, "22023"),
            ({"backups": ()}, "22023"),
            ({"name": "n" * 201}, "22023"),
        ),
    )
    def test_missing_credentials_are_refused_before_anything_is_consumed(self, world, ops, kwargs, sqlstate):
        _org, inv, _raw, digest_ = self._invited(world, ops, email=f"args{len(str(kwargs))}@h.test")
        _err(_activate(digest_, **kwargs), sqlstate)
        assert (
            world.conn.execute("SELECT status FROM staff_invitations WHERE invitation_id = %s", (inv,)).fetchone()[0]
            == "pending"
        )  # still usable

    def test_an_organisation_that_already_has_an_administrator_cannot_gain_a_second_through_an_initial_administrator_token(
        self, world, ops
    ):
        org, _inv, _raw, digest_ = self._invited(world, ops)
        new_user_id = new_user(
            world.conn, org, "someone.else@h.test", role="Administrator"
        )  # an Administrator appeared by another route meanwhile
        world.conn.execute("UPDATE organisations SET status = 'active' WHERE org_id = %s", (org,))
        _err(_activate(digest_), "28000", GENERIC)
        assert world.conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (org,)).fetchone()[0] == 1
        del new_user_id

    def test_a_user_that_took_the_address_meanwhile_is_a_duplicate_not_a_second_account(self, world, ops):
        org, _inv, _raw, digest_ = self._invited(world, ops, email="race@h.test")
        new_user(world.conn, org, "RACE@h.test", role="Orderer")
        got = _activate(digest_)
        assert got[0] == "err" and got[1] == "23505" and "user_email_in_use" in got[2], got


class TestActivationOfAStaffMember:
    def _invite_staff(self, world, token, email, roles, basis=None):
        with web_conn(token) as c:
            raw, digest_ = tokens()
            inv = run(c, CREATE, (email, digest_, roles, basis, None))[1][0][0]
            c.commit()
        return inv, digest_

    def test_the_roles_come_from_the_invitation_row_assigned_by_the_inviting_administrator_with_the_recorded_basis(
        self, world
    ):
        org, admin, token = fresh_org(world.conn)
        inv, digest_ = self._invite_staff(world, token, "interp@h.test", ["Interpreter", "Approver"], "qualification 7")
        before = last_log_id(world.conn)
        got = _activate(digest_, name="Ivan Interpreter")
        assert got[0] == "ok"
        user = got[1][0][0]
        roles = sorted(
            world.conn.execute(
                "SELECT role, assigned_by, basis FROM role_assignments WHERE user_id = %s", (user,)
            ).fetchall()
        )
        assert roles == [
            ("Approver", admin, "qualification 7"),
            ("Interpreter", admin, None),
        ]  # assigned_by is the inviting Administrator, never the invitee
        assert world.conn.execute(
            "SELECT status, accepted_user_id FROM staff_invitations WHERE invitation_id = %s", (inv,)
        ).fetchone() == ("accepted", user)
        assert (
            world.conn.execute("SELECT status FROM organisations WHERE org_id = %s", (org,)).fetchone()[0] == "active"
        )
        assigned = [r for r in audit_rows(world.conn, "role_assigned", org=org, since=before)]
        assert {(r[2], r[3], r[8]["role"]) for r in assigned} == {
            (admin, "Administrator", "Approver"),
            (admin, "Administrator", "Interpreter"),
        }

    def test_there_is_no_way_to_ask_for_a_different_role_at_activation_the_function_has_no_role_argument(self, world):
        signature = world.conn.execute(
            "SELECT pg_get_function_identity_arguments(p.oid) FROM pg_proc p WHERE p.proname = 'auth_invitation_activate'"
        ).fetchone()[0]
        assert "role" not in signature.lower() and "org" not in signature.lower()
        assert (
            signature
            == "p_hash bytea, p_password_hash text, p_totp_secret text, p_totp_step bigint, p_backup_hashes text[], p_full_name text, p_ip inet"
        )

    def test_an_invitation_outlives_neither_the_inviters_administrator_role_nor_their_account(self, world):
        org, admin, token = fresh_org(world.conn)
        second_admin = new_user(world.conn, org, "second@h.test", role="Administrator")
        _inv1, h_revoked = self._invite_staff(world, token, "a1@h.test", ["Orderer"])
        with web_conn(insert_session(world.conn, second_admin, org)) as c:
            h_second = tokens()[1]
            run(c, CREATE, ("a2@h.test", h_second, ["Orderer"], None, None))
            c.commit()
        world.conn.execute(
            "UPDATE role_assignments SET revoked_at = now(), revoked_by = %s WHERE user_id = %s AND role = 'Administrator'",
            (second_admin, admin),
        )
        _err(_activate(h_revoked), "28000", GENERIC)  # the first administrator lost the role: their invitation is dead
        world.conn.execute("UPDATE users SET disabled = true WHERE user_id = %s", (second_admin,))
        _err(_activate(h_second), "28000", GENERIC)  # the second one was deactivated
        assert (
            world.conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (org,)).fetchone()[0] == 2
        )  # nobody was created

    def test_a_resent_invitation_works_with_the_new_token_only(self, world):
        org, _admin, token = fresh_org(world.conn)
        inv, old_hash = self._invite_staff(world, token, "resend@h.test", ["Orderer"])
        new_hash = tokens()[1]
        with web_conn(token) as c:
            assert run(c, "SELECT public.tenant_invitation_rotate(%s, %s, NULL)", (inv, new_hash))[0] == "ok"
            c.commit()
        _err(_activate(old_hash), "28000", GENERIC)
        assert _activate(new_hash)[0] == "ok"
        del org


class TestPasswordResetByInvitation:
    def _resettable(self, world):
        org, admin, token = fresh_org(world.conn)
        member = new_user(world.conn, org, "member@h.test", role="Orderer")
        world.conn.execute(
            "UPDATE users SET totp_secret = 'keep-this-factor', totp_enrolled_at = now(), failed_login_attempts = 4, locked_until = now() + interval '1 hour', password_reset_required = true WHERE user_id = %s",
            (member,),
        )
        member_session = insert_session(world.conn, member, org)
        digest_ = tokens()[1]
        with web_conn(token) as c:
            run(c, "SELECT public.tenant_password_reset_invite(%s, %s, NULL)", (member, digest_))
            c.commit()
        return org, admin, member, member_session, digest_

    def test_the_person_sets_their_own_password_every_session_ends_the_factor_stays_and_the_token_is_single_use(
        self, world
    ):
        org, _admin, member, member_session, digest_ = self._resettable(world)
        before = last_log_id(world.conn)
        a = login_as(AUTH)
        try:
            got = run(
                a, "SELECT * FROM public.auth_password_reset_complete(%s, %s, NULL)", (digest_, "$2b$04$" + "r" * 53)
            )
            assert got[0] == "ok" and got[1] == [(member, org)]
            a.commit()
            _err(
                run(
                    a,
                    "SELECT * FROM public.auth_password_reset_complete(%s, %s, NULL)",
                    (digest_, "$2b$04$" + "s" * 53),
                ),
                "28000",
                GENERIC,
            )
        finally:
            a.close()
        row = world.conn.execute(
            "SELECT password_hash, password_reset_required, failed_login_attempts, locked_until, totp_secret FROM users WHERE user_id = %s",
            (member,),
        ).fetchone()
        assert row == ("$2b$04$" + "r" * 53, False, 0, None, "keep-this-factor")
        assert (
            world.conn.execute(
                "SELECT count(*) FROM sessions WHERE user_id = %s AND terminated_at IS NULL", (member,)
            ).fetchone()[0]
            == 0
        )
        c = login_as(WEB)
        try:
            from clinical.tests.verify_data11_support import token_hash

            got = run(c, "SELECT * FROM public.bind_tenant_by_hash(%s)", (token_hash(member_session),))
            assert got[0] == "err" and got[1] == "28000"
        finally:
            c.close()
        (log,) = audit_rows(world.conn, "password_reset_completed", since=before)
        assert (log[1], log[2]) == (org, member) and "r" * 20 not in str(log[8])

    def test_a_reset_token_cannot_activate_an_account_and_an_activation_token_cannot_reset_a_password(self, world, ops):
        _org, _admin, _member, _s, reset_hash = self._resettable(world)
        _err(_activate(reset_hash), "28000", GENERIC)  # purpose password_reset is not an activation
        org2 = _pending_org(world, ops)
        digest_ = tokens()[1]
        with platform_conn(ops.t1) as c:
            _invite(c, org2, "x@h.test", digest_)
            c.commit()
        a = login_as(AUTH)
        try:
            _err(
                run(a, "SELECT * FROM public.auth_password_reset_complete(%s, %s, NULL)", (digest_, PWHASH)),
                "28000",
                GENERIC,
            )
        finally:
            a.close()

    @pytest.mark.parametrize("case", ("target_disabled", "suspended", "revoked", "expired"))
    def test_a_dead_reset_token_is_the_generic_refusal_and_the_password_is_unchanged(self, world, case):
        org, admin, member, _s, digest_ = self._resettable(world)
        if case == "target_disabled":
            world.conn.execute("UPDATE users SET disabled = true WHERE user_id = %s", (member,))
        elif case == "suspended":
            world.conn.execute("UPDATE organisations SET status = 'suspended' WHERE org_id = %s", (org,))
        elif case == "revoked":
            world.conn.execute(
                "UPDATE staff_invitations SET status = 'revoked', revoked_at = now(), revoked_by_user = %s WHERE token_hash = %s",
                (admin, digest_),
            )
        else:
            world.conn.execute(
                "UPDATE staff_invitations SET created_at = now() - interval '5 days', last_sent_at = now() - interval '4 days', expires_at = now() - interval '1 second' WHERE token_hash = %s",
                (digest_,),
            )
        old = world.conn.execute("SELECT password_hash FROM users WHERE user_id = %s", (member,)).fetchone()[0]
        a = login_as(AUTH)
        try:
            _err(
                run(
                    a,
                    "SELECT * FROM public.auth_password_reset_complete(%s, %s, NULL)",
                    (digest_, "$2b$04$" + "z" * 53),
                ),
                "28000",
                GENERIC,
            )
            _err(
                run(a, "SELECT * FROM public.auth_password_reset_complete(%s, NULL, NULL)", (digest_,)),
                "22023",
                "password hash",
            )
        finally:
            a.close()
        assert world.conn.execute("SELECT password_hash FROM users WHERE user_id = %s", (member,)).fetchone()[0] == old
