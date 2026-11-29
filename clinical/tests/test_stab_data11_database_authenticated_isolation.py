"""
DATA-11, the stronger architecture (migration 0022), tested with REAL LOGINS as `clinical_web`, `clinical_worker`, `clinical_auth` and the
legacy roles on a disposable scratch PostgreSQL.

What is claimed, and what each class proves:
  * DENY BY DEFAULT: with no binding, the web and worker roles see and write nothing on ANY organisation-scoped table (derived from the
    catalogue, so a table added later is covered or the test fails).
  * THE ORGANISATION COMES FROM THE DATABASE: it is taken from a live session found by the SHA-256 of a bearer token; setting the old
    `clinical.org_id` does nothing; one transaction binds one organisation; the binding dies with the transaction and does not reach
    another connection.
  * SESSIONS CANNOT BE FORGED BY THE REQUEST-HANDLING ROLES: no privilege on the session tables, no EXECUTE on the minting functions, no
    way to read or write the binding; only the authenticator mints; only the worker binds a system tenant; tokens are stored hashed.
  * NO ESCALATION: no readable password hashes or TOTP secrets, no membership of another role, no DDL, no policy changes.
  * THE LEGACY ROLES ARE UNCHANGED, and the rollback restores the state after 0021.

What is NOT claimed: that the running application uses any of this (it does not yet; the cutover is separate work), that a compromised
authenticator is harmless (it can mint for anyone), or that a compromised web process is harmless (it can use the tokens it has seen).
"""

import hashlib
import secrets
import uuid

import pytest

from clinical import migrate

from clinical.tests.test_privilege_boundary import (  # noqa: F401  (fixtures and helpers)
    _LOCAL_TEST_PASSWORD,
    DSN,
    conn,
    dao,
    seeded,
    tenant,
)
from clinical.tests.test_stab_data11_tenant_isolation import NOW, world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

NEW_ROLES = ("clinical_web", "clinical_worker", "clinical_auth")
BIND = "SELECT * FROM public.bind_tenant(%s)"


def _psycopg():
    return pytest.importorskip("psycopg", reason="psycopg not installed")


def _login(role):
    psycopg = _psycopg()
    return psycopg.connect(DSN, user=role, password=_LOCAL_TEST_PASSWORD, autocommit=False)


@pytest.fixture()
def roles(conn, world):
    """The three new roles can log in (the migration creates them NOLOGIN; the DBA grants LOGIN per the runbook)."""
    for role in NEW_ROLES:
        conn.execute(f"ALTER ROLE {role} LOGIN PASSWORD '{_LOCAL_TEST_PASSWORD}'")
    conn.commit()
    return world


def org_scoped_tables(conn):
    return sorted(
        r[0]
        for r in conn.execute(
            "SELECT c.table_name FROM information_schema.columns c JOIN information_schema.tables t "
            "ON t.table_schema = c.table_schema AND t.table_name = c.table_name AND t.table_type = 'BASE TABLE' "
            "WHERE c.table_schema = 'public' AND c.column_name = 'org_id' AND c.table_name <> 'tenant_binding'"
        )
    )


@pytest.fixture()
def tokens(conn, roles):
    """Live sessions for A's user and B's user minted through the authenticator, an expired and a terminated one, and the tokens."""
    auth = _login("clinical_auth")
    out = {}
    try:
        for label, org, user in (("a", roles["a"], roles["user_a"]), ("b", roles["b"], roles["user_b"])):
            token = secrets.token_bytes(32)
            # a session is minted only straight after the authenticator verified that user (single-use mark; migration 0022)
            auth.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s AND org_id = %s", (user, org))
            auth.execute(
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'test')",
                (user, org, hashlib.sha256(token).digest()),
            )
            out[label] = token
        auth.commit()
    finally:
        auth.close()
    for label, ended in (("expired", False), ("terminated", True)):
        token = secrets.token_bytes(32)
        conn.execute(
            "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, terminated_at, terminated_by, token_hash) "
            "VALUES (%s, %s, now() - interval '2 days', %s, now() - interval '2 days', %s, %s, %s)",
            (
                roles["user_a"],
                roles["a"],
                NOW if not ended else NOW.replace(year=2099),
                NOW if ended else None,
                roles["user_a"] if ended else None,
                hashlib.sha256(token).digest(),
            ),
        )
        out[label] = token
    conn.commit()
    return out


@pytest.fixture()
def web(roles):
    c = _login("clinical_web")
    yield c
    c.close()


@pytest.fixture()
def worker(roles):
    c = _login("clinical_worker")
    yield c
    c.close()


@pytest.fixture()
def auth(roles):
    c = _login("clinical_auth")
    yield c
    c.close()


# ── deny by default ──────────────────────────────────────────────────────────


class TestDeniedByDefault:
    @pytest.mark.parametrize("role", ["clinical_web", "clinical_worker"])
    def test_unbound_nothing_is_visible_or_writable_on_any_organisation_scoped_table(self, conn, roles, role):
        psycopg = _psycopg()
        tables = org_scoped_tables(conn)
        assert len(tables) >= 38, tables
        populated = [t for t in tables if conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] > 0]  # noqa: S608 - catalogue names
        assert len(populated) >= 15, "guard: enough tables hold rows that 'sees nothing' means something"
        c = _login(role)
        try:
            for table in tables:
                try:
                    seen = c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608 - catalogue names
                except psycopg.errors.InsufficientPrivilege:
                    c.rollback()  # no privilege at all is also denial
                    continue
                assert seen == 0, f"{role} sees {seen} rows of {table} while unbound"
                for write in (f"DELETE FROM {table}",):  # noqa: S608
                    try:
                        assert c.execute(write).rowcount == 0, table
                    except psycopg.errors.InsufficientPrivilege:
                        c.rollback()
            assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
        finally:
            c.close()

    def test_unbound_an_insert_is_refused_by_the_policy(self, web, roles):
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            web.execute(
                'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (roles["a"], "unbound")
            )

    def test_every_organisation_scoped_table_is_covered_by_the_deny_by_default_policy(self, conn):
        tables = org_scoped_tables(conn)
        for table in tables:
            row = conn.execute(
                "SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (f"public.{table}",)
            ).fetchone()
            assert row[0] is True, f"{table}: row-level security is not enabled"
            policies = {
                (p, tuple(sorted(r)))
                for p, r in conn.execute(
                    "SELECT policyname, roles FROM pg_policies WHERE schemaname='public' AND tablename=%s", (table,)
                )
            }
            names = {p for p, _ in policies}
            assert "tenant_bound" in names and "auth_all" in names, (table, names)
            tenant = next(r for p, r in policies if p == "tenant_bound")
            assert set(tenant) == {"clinical_web", "clinical_worker"}, (table, tenant)

    def test_the_policy_reads_the_binding_and_never_the_setting_the_application_can_change(self, conn):
        quals = [
            (q or "") + (w or "")
            for q, w in conn.execute(
                "SELECT qual, with_check FROM pg_policies WHERE schemaname='public' AND policyname='tenant_bound'"
            )
        ]
        assert quals and all("bound_tenant" in q for q in quals)
        assert not any("current_setting" in q or "org_context" in q for q in quals)


# ── the binding ──────────────────────────────────────────────────────────────


class TestTheBinding:
    def test_a_live_token_binds_its_organisation_and_only_that(self, conn, web, roles, tokens):
        row = web.execute(BIND, (tokens["a"],)).fetchone()
        assert row[0] == roles["a"] and row[1] == "staff" and row[2] == roles["user_a"]
        assert web.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["a"],)).fetchone()[0] >= 1
        assert web.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["b"],)).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["b"],)).fetchone()[0] >= 1, "guard"

    def test_every_table_shows_the_bound_organisation_nothing_of_the_other(self, conn, roles, tokens):
        psycopg = _psycopg()
        c = _login("clinical_web")
        try:
            c.execute(BIND, (tokens["b"],))
            checked = 0
            for table in org_scoped_tables(conn):
                if conn.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (roles["a"],)).fetchone()[0] == 0:  # noqa: S608
                    continue
                try:
                    leaked = c.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (roles["a"],)).fetchone()[0]  # noqa: S608
                except psycopg.errors.InsufficientPrivilege:
                    c.rollback()
                    c.execute(BIND, (tokens["b"],))
                    continue
                assert leaked == 0, f"bound to B, the web role sees {leaked} of A's rows in {table}"
                checked += 1
            assert checked >= 12, "guard: the sweep covered many populated tables"
        finally:
            c.close()

    def test_cross_tenant_writes_are_refused(self, conn, web, roles, tokens):
        psycopg = _psycopg()
        web.execute(BIND, (tokens["a"],))
        assert web.execute("UPDATE users SET disabled = disabled WHERE org_id = %s", (roles["b"],)).rowcount == 0
        assert web.execute("UPDATE samples SET qc_status = qc_status WHERE org_id = %s", (roles["b"],)).rowcount == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            web.execute(
                'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (roles["b"], "cross")
            )
        web.rollback()
        web.execute(BIND, (tokens["a"],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            web.execute("INSERT INTO users (org_id, email, password_hash) VALUES (%s, 'x@b.test', 'x')", (roles["b"],))
        web.rollback()
        web.execute(BIND, (tokens["a"],))
        web.execute(
            'INSERT INTO audit_log (org_id, "timestamp", action) VALUES (%s, now(), %s)', (roles["a"], "own_ok")
        )

    def test_the_old_setting_does_nothing(self, conn, web, roles, tokens):
        web.execute("SELECT set_config('clinical.org_id', %s, true)", (str(roles["a"]),))
        assert web.execute("SELECT count(*) FROM users").fetchone()[0] == 0
        web.execute(BIND, (tokens["b"],))
        web.execute("SELECT set_config('clinical.org_id', %s, true)", (str(roles["a"]),))
        assert web.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["a"],)).fetchone()[0] == 0
        web.execute("SELECT set_config('clinical.org_id', '', true)")
        assert web.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["b"],)).fetchone()[0] >= 1

    def test_one_transaction_cannot_be_bound_to_two_organisations(self, web, tokens):
        web.execute(BIND, (tokens["a"],))
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            web.execute(BIND, (tokens["b"],))

    def test_rebinding_the_same_organisation_is_idempotent(self, web, roles, tokens):
        web.execute(BIND, (tokens["a"],))
        assert web.execute(BIND, (tokens["a"],)).fetchone()[0] == roles["a"]

    @pytest.mark.parametrize("which", ["expired", "terminated"])
    def test_an_expired_or_terminated_session_does_not_bind(self, web, tokens, which):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (tokens[which],))

    @pytest.mark.parametrize("token", [None, b"", b"short", b"x" * 15])
    def test_an_absent_short_or_malformed_token_does_not_bind(self, web, roles, token):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (token,))

    def test_an_unknown_token_does_not_bind_and_the_session_id_is_not_a_credential(self, conn, web, roles, tokens):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (secrets.token_bytes(32),))
        web.rollback()
        session_id = conn.execute(
            "SELECT session_id FROM sessions WHERE token_hash = %s", (hashlib.sha256(tokens["a"]).digest(),)
        ).fetchone()[0]
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (session_id.bytes,))  # the identifier readable elsewhere cannot be used to bind

    def test_the_binding_ends_with_the_transaction_and_does_not_reach_another_connection(self, roles, tokens):
        first, second = _login("clinical_web"), _login("clinical_web")
        try:
            first.execute(BIND, (tokens["a"],))
            assert first.execute("SELECT count(*) FROM users").fetchone()[0] >= 1
            assert second.execute("SELECT count(*) FROM users").fetchone()[0] == 0
            first.commit()
            assert first.execute("SELECT count(*) FROM users").fetchone()[0] == 0
        finally:
            first.close()
            second.close()

    def test_a_session_ended_through_the_database_can_no_longer_bind(self, web, tokens):
        assert web.execute("SELECT public.session_end(%s)", (tokens["a"],)).fetchone()[0] is True
        web.commit()
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (tokens["a"],))

    def test_touching_a_live_session_works_and_a_dead_one_does_not(self, web, tokens):
        assert web.execute("SELECT public.session_touch(%s)", (tokens["a"],)).fetchone()[0] is True
        assert web.execute("SELECT public.session_touch(%s)", (tokens["expired"],)).fetchone()[0] is False


# ── tokens are stored hashed ─────────────────────────────────────────────────


class TestTokensAreHashed:
    def test_the_database_holds_only_the_sha256_never_the_token(self, conn, roles, tokens):
        row = conn.execute(
            "SELECT token_hash, s::text FROM sessions s WHERE token_hash = %s", (hashlib.sha256(tokens["a"]).digest(),)
        ).fetchone()
        assert bytes(row[0]) == hashlib.sha256(tokens["a"]).digest()
        assert (
            tokens["a"].hex() not in row[1]
            and tokens["a"].hex() not in conn.execute("SELECT string_agg(s::text, ' ') FROM sessions s").fetchone()[0]
        )
        assert len(tokens["a"]) == 32 and len(row[0]) == 32

    def test_a_stored_hash_must_be_32_bytes(self, conn, roles):
        with pytest.raises(_psycopg().errors.CheckViolation):
            conn.execute(
                "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, token_hash) "
                "VALUES (%s, %s, now(), now() + interval '1 hour', now(), %s)",
                (roles["user_a"], roles["a"], b"short"),
            )
        conn.rollback()


# ── session forgery ──────────────────────────────────────────────────────────


class TestSessionsCannotBeForgedByTheRequestHandlingRoles:
    @pytest.mark.parametrize("role", ["clinical_web", "clinical_worker"])
    @pytest.mark.parametrize(
        "table", ["sessions", "patient_sessions", "totp_backup_codes", "clinical_private.tenant_binding"]
    )
    def test_no_privilege_on_the_session_credential_and_binding_tables(self, roles, role, table):
        c = _login(role)
        try:
            for sql in (
                f"SELECT * FROM {table}",  # noqa: S608
                f"INSERT INTO {table} DEFAULT VALUES",  # noqa: S608
                f"UPDATE {table} SET org_id = org_id"
                if table != "totp_backup_codes"
                else f"UPDATE {table} SET used_at = used_at",  # noqa: S608
                f"DELETE FROM {table}",  # noqa: S608
            ):
                with pytest.raises(_psycopg().errors.InsufficientPrivilege):
                    c.execute(sql)
                c.rollback()
        finally:
            c.close()

    @pytest.mark.parametrize("role", ["clinical_web", "clinical_worker"])
    def test_they_cannot_mint_a_session_of_either_kind(self, roles, role):
        c = _login(role)
        try:
            for sql in (
                "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, 'x')",
                "SELECT public.mint_patient_session(%s, %s, %s, interval '1 hour', 30, NULL, 'x')",
            ):
                with pytest.raises(_psycopg().errors.InsufficientPrivilege):
                    c.execute(sql, (roles["user_a"], roles["a"], hashlib.sha256(b"x").digest()))
                c.rollback()
        finally:
            c.close()

    def test_the_web_role_cannot_bind_a_system_tenant_or_call_internals(self, web, roles):
        for sql, args in (
            ("SELECT public.bind_system_tenant(%s)", (roles["a"],)),
            ("SELECT public._tenant_bind(%s, 'staff', NULL)", (roles["a"],)),
            ("SELECT public.purge_tenant_binding()", ()),
        ):
            with pytest.raises(_psycopg().errors.InsufficientPrivilege):
                web.execute(sql, args)
            web.rollback()

    def test_only_the_worker_binds_a_system_tenant_through_a_job_and_then_sees_only_that_organisation(self, conn, worker, roles):
        # DATA-11 final closure (0023): the worker no longer calls `bind_system_tenant`; it binds through a job (test_closure_data11_residual_risks.py)
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            worker.execute("SELECT public.bind_system_tenant(%s)", (roles["a"],))
        worker.rollback()
        assert worker.execute("SELECT public.worker_job_bind('db-test-a-' || %s::text, %s)", (roles["a"], roles["a"])).fetchone()[0] == roles["a"]
        assert worker.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["a"],)).fetchone()[0] >= 1
        assert worker.execute("SELECT count(*) FROM users WHERE org_id = %s", (roles["b"],)).fetchone()[0] == 0
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            worker.execute("SELECT public.worker_job_bind('db-test-b-' || %s::text, %s)", (roles["b"], roles["b"]))

    def test_the_system_binder_refuses_an_unknown_or_disabled_organisation(self, conn, worker, roles):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            worker.execute("SELECT public.worker_job_bind('db-test-c-' || %s::text, %s)", (uuid.uuid4(), uuid.uuid4()))
        worker.rollback()
        conn.execute("UPDATE organisations SET disabled = true WHERE org_id = %s", (roles["b"],))
        conn.commit()
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            worker.execute("SELECT public.worker_job_bind('db-test-d-' || %s::text, %s)", (roles["b"], roles["b"]))

    def test_the_authenticator_mints_only_for_an_active_user_of_that_organisation_within_limits(
        self, conn, auth, roles
    ):
        psycopg = _psycopg()
        good = hashlib.sha256(secrets.token_bytes(32)).digest()
        mint = "SELECT public.mint_session(%s, %s, %s, %s::interval, %s, NULL, 'ua')"

        def verified(user, org):  # the single-use mark the authenticator writes after verifying a user's credentials
            auth.execute("UPDATE users SET auth_verified_at = now() WHERE user_id = %s AND org_id = %s", (user, org))
            auth.commit()

        verified(roles["user_a"], roles["a"])
        assert auth.execute(mint, (roles["user_a"], roles["a"], good, "1 hour", 30)).fetchone()[0]
        auth.commit()  # kept, so the reuse case below is a genuine duplicate
        for args, error in (
            (
                (roles["user_a"], roles["b"], hashlib.sha256(b"1").digest(), "1 hour", 30),
                psycopg.errors.InvalidAuthorizationSpecification,
            ),
            (
                (uuid.uuid4(), roles["a"], hashlib.sha256(b"2").digest(), "1 hour", 30),
                psycopg.errors.InvalidAuthorizationSpecification,
            ),
            ((roles["user_a"], roles["a"], b"short", "1 hour", 30), psycopg.errors.InvalidParameterValue),
            (
                (roles["user_a"], roles["a"], hashlib.sha256(b"3").digest(), "25 hours", 30),
                psycopg.errors.InvalidParameterValue,
            ),
            (
                (roles["user_a"], roles["a"], hashlib.sha256(b"4").digest(), "1 hour", 0),
                psycopg.errors.InvalidParameterValue,
            ),
            (
                (roles["user_a"], roles["a"], good, "1 hour", 30),
                psycopg.errors.UniqueViolation,
            ),  # a hash cannot be reused
        ):
            verified(roles["user_a"], roles["a"])
            with pytest.raises(error):
                auth.execute(mint, args)
            auth.rollback()
        conn.execute("UPDATE users SET disabled = true, auth_verified_at = now() WHERE user_id = %s", (roles["user_b"],))
        conn.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            auth.execute(mint, (roles["user_b"], roles["b"], hashlib.sha256(b"5").digest(), "1 hour", 30))

    def test_the_authenticator_has_no_direct_access_to_the_session_tables_or_the_binding(self, auth):
        for table in ("sessions", "patient_sessions", "clinical_private.tenant_binding"):
            with pytest.raises(_psycopg().errors.InsufficientPrivilege):
                auth.execute(f"SELECT * FROM {table}")  # noqa: S608
            auth.rollback()

    def test_the_authenticator_cannot_bind_a_tenant_or_read_application_data(self, auth, roles):
        for sql in ("SELECT * FROM public.bind_tenant(%s)", "SELECT public.bind_system_tenant(%s)"):
            with pytest.raises(_psycopg().errors.InsufficientPrivilege):
                auth.execute(sql, (roles["a"].bytes if "bind_tenant" in sql else roles["a"],))
            auth.rollback()
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            auth.execute("SELECT count(*) FROM reports")


# ── privilege escalation ─────────────────────────────────────────────────────


class TestNoEscalation:
    @pytest.mark.parametrize("role", ["clinical_web", "clinical_worker"])
    def test_secrets_are_not_readable_but_the_rest_of_users_is(self, conn, roles, tokens, role):
        psycopg = _psycopg()
        c = _login(role)
        try:
            c.execute(BIND, (tokens["a"],))
            assert c.execute("SELECT count(*) FROM users").fetchone()[0] >= 1
            c.execute("SELECT user_id, email, full_name, disabled FROM users")
            for column in ("password_hash", "totp_secret"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute(f"SELECT {column} FROM users")  # noqa: S608
                c.rollback()
                c.execute(BIND, (tokens["a"],))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT * FROM users")
            c.rollback()
            c.execute(BIND, (tokens["a"],))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT password_hash FROM patient_logins")
        finally:
            c.close()

    @pytest.mark.parametrize(
        "target", ["clinical_auth", "clinical_app", "clinical_retention", "clinical_worker", "postgres"]
    )
    def test_the_web_role_cannot_become_another_role(self, web, target):
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            web.execute(f"SET ROLE {target}")

    def test_the_web_role_cannot_change_the_policies_the_schema_or_the_roles(self, web):
        psycopg = _psycopg()
        for sql in (
            "ALTER TABLE users DISABLE ROW LEVEL SECURITY",
            "DROP POLICY tenant_bound ON users",
            "CREATE POLICY open ON users FOR ALL TO clinical_web USING (true)",
            "CREATE TABLE escape (x int)",
            "ALTER ROLE clinical_web BYPASSRLS",
            "CREATE ROLE sneaky",
            "DROP FUNCTION public.bound_tenant()",
            "CREATE OR REPLACE FUNCTION public.bound_tenant() RETURNS uuid LANGUAGE sql AS $$ SELECT NULL::uuid $$",
            "GRANT SELECT ON sessions TO clinical_web",
        ):
            with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedObject)):
                web.execute(sql)
            web.rollback()

    def test_the_new_roles_are_not_superusers_and_do_not_bypass_row_level_security(self, conn):
        for role in NEW_ROLES:
            row = conn.execute(
                "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = %s", (role,)
            ).fetchone()
            assert row == (False, False, False, False), (role, row)

    def test_the_definer_functions_pin_their_search_path_and_are_not_executable_by_public(self, conn):
        names = (
            "bind_tenant",
            "bind_system_tenant",
            "bound_tenant",
            "mint_session",
            "mint_patient_session",
            "session_touch",
            "session_end",
            "_tenant_bind",
            "purge_tenant_binding",
        )
        for name in names:
            row = conn.execute(
                "SELECT prosecdef, proconfig, has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p "
                "WHERE p.proname = %s AND p.pronamespace = 'public'::regnamespace",
                (name,),
            ).fetchone()
            assert row[0] is True, f"{name} is not SECURITY DEFINER"
            assert row[1] and any(c.startswith("search_path=") for c in row[1]), f"{name} does not pin its search_path"
            assert row[2] is False, f"{name} is executable by PUBLIC"


# ── missing context and the legacy roles ─────────────────────────────────────


class TestMissingContext:
    def test_a_statement_with_no_binding_behaves_as_denied_for_reads_and_writes(self, web, roles):
        assert web.execute("SELECT count(*) FROM patients").fetchone()[0] == 0
        assert web.execute("UPDATE users SET disabled = disabled").rowcount == 0
        with pytest.raises(_psycopg().errors.InsufficientPrivilege):
            web.execute(
                "INSERT INTO users (org_id, email, password_hash) VALUES (%s, 'unbound@a.test', 'x')",
                (roles["a"],),
            )

    def test_a_failed_bind_leaves_the_transaction_unbound(self, web, roles):
        with pytest.raises(_psycopg().errors.InvalidAuthorizationSpecification):
            web.execute(BIND, (secrets.token_bytes(32),))
        web.rollback()
        assert web.execute("SELECT public.bound_tenant()").fetchone()[0] is None


# (The legacy roles' behaviour before the cutover migration is evidence in test_stab_data11_isolation_review.py and
# test_stab_data11_tenant_isolation.py, which run on the pre-0023 state; what they can do AFTER it is asserted in
# test_stab_data11_application_cutover.py.)


def _legacy(role):
    return _login(role)


# ── rollback ─────────────────────────────────────────────────────────────────


def _state(connection):
    """What 0022 changes, in a form that can be compared before it and after its rollback: which tables have row-level security,
    every policy, the function names, the session-table columns, and the legacy roles' table privileges."""
    q = connection.execute
    return {
        "rls": sorted(
            r[0]
            for r in q(
                "SELECT relname FROM pg_class WHERE relkind = 'r' AND relrowsecurity AND relnamespace = 'public'::regnamespace"
            )
        ),
        "policies": sorted(
            tuple(map(str, r))
            for r in q(
                "SELECT tablename, policyname, roles, cmd, qual, with_check FROM pg_policies WHERE schemaname = 'public'"
            )
        ),
        "functions": sorted(r[0] for r in q("SELECT proname FROM pg_proc WHERE pronamespace = 'public'::regnamespace")),
        "tables": sorted(r[0] for r in q("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")),
        "session_columns": sorted(
            tuple(r)
            for r in q(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name IN ('sessions', 'patient_sessions')"
            )
        ),
        "indexes": sorted(r[0] for r in q("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")),
        "legacy_privileges": sorted(
            tuple(r)
            for r in q(
                "SELECT grantee, table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE table_schema = 'public' AND grantee IN ('clinical_app', 'clinical_retention')"
            )
        ),
        "new_role_privileges": sorted(
            tuple(r)
            for r in q(
                "SELECT grantee, table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE table_schema = 'public' AND grantee IN ('clinical_web', 'clinical_worker', 'clinical_auth')"
            )
        ),
    }


def test_each_rollback_restores_the_state_before_its_migration_and_each_migration_can_be_applied_again():
    from clinical.tests.migration_db import connect as mconnect
    from clinical.tests.migration_db import scratch_database

    rollbacks = __import__("pathlib").Path(__file__).resolve().parents[1] / "migrations_rollback"
    rollback_22 = (rollbacks / "0022_database_authenticated_tenant_isolation.rollback.sql").read_text(encoding="utf-8")
    rollback_23 = (rollbacks / "0023_application_cutover_legacy_role_retirement.rollback.sql").read_text(encoding="utf-8")
    versions = [m for m in migrate.discover()]
    at_21 = tuple(m for m in versions if m.version <= 21)
    at_22 = tuple(m for m in versions if m.version <= 22)
    # MIGRATION 0024 (hospital onboarding) sits ON TOP of 0023: this test is about 0022 and 0023, so it migrates to 23 and no further; the rollback of 0024 and
    # its replay are proved in test_onb_db_migration.py and test_verify_data11_migrations_and_rollback.py (rollback order is 0024, then 0023, then 0022).
    at_23 = tuple(m for m in versions if m.version <= 23)
    keys = ("rls", "policies", "functions", "tables", "session_columns", "indexes", "legacy_privileges")
    with scratch_database("data11_rollback") as dsn:
        with mconnect(dsn) as c:
            migrate.migrate(c, at_21)
            c.commit()
            before_22 = _state(c)
            migrate.migrate(c, at_22)
            c.commit()
            during_22 = _state(c)
            assert (
                during_22 != before_22
                and "bind_tenant" in during_22["functions"]
                and len(during_22["policies"]) > len(before_22["policies"])
            )
            migrate.migrate(c, at_23)
            c.commit()
            during_23 = _state(c)
            assert during_23 != during_22 and "bind_retention_tenant" in during_23["functions"]
            assert not c.execute("SELECT has_table_privilege('clinical_app', 'samples', 'SELECT')").fetchone()[0]

            # 0023's rollback returns EXACTLY the state after 0022 (privileges included, from the snapshot)
            c.execute(rollback_23)
            c.commit()
            after_23 = _state(c)
            for key in (*keys, "new_role_privileges"):
                assert after_23[key] == during_22[key], f"{key} differs after the rollback of 0023"
            # 0022's rollback then returns the state after 0021
            c.execute(rollback_22)
            c.commit()
            after_22 = _state(c)
            assert after_22["new_role_privileges"] == []
            for key in keys:
                assert after_22[key] == before_22[key], f"{key} differs after the rollback of 0022"

            # both migrations replay
            c.execute("DELETE FROM schema_migrations WHERE version IN (22, 23)")
            c.commit()
            migrate.migrate(c, at_23)
            c.commit()
            assert _state(c) == during_23
