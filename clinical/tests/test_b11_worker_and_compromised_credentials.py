"""
B11 -- THE BACKGROUND WORKER UNDER ITS REAL ROLE, and CREDENTIALS THAT ARE SCOPED WRONGLY OR COMPROMISED. Scratch PostgreSQL only, REAL logins.

  W. THE WORKER   the real `ExceptionRetryWorker` loop, connected as `clinical_worker`, processes BOTH organisations (a system principal is created for
                  each, one organisation per transaction, no starvation of the second); the worker bound for A reads none of B; it cannot bind two
                  organisations in one transaction, cannot re-use one job for two organisations, and cannot call the binders it must not have.
  C. COMPROMISED  (each ends REFUSED)
       * the request role presenting a token that is not live, was never issued, is of the other kind, or is the hash instead of the token;
       * the request role given a Session object that names A and carries B's token (identity claimed by hand);
       * the request role trying to take the worker's binding, the authenticator's minting, or any session-table access;
       * the worker trying to take the request role's binding or to mint a session;
       * the authenticator trying to bind a tenant, read a clinical table, or mint for a user it has not just verified;
       * the retired provisioning role trying to enter an existing organisation.
"""

import logging
import uuid

import pytest

from clinical.data_access import BcryptHasher, DataAccess, Session, SessionExpired
from clinical.session_tokens import encode_token
from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    APP,
    AUTH,
    WEB,
    WORKER,
    insert_session,
    login_as,
    new_token,
    outcome,
    psycopg,
    token_hash,
    world,
)

# ruff: noqa: F811


class TestTheRealWorkerLoopServesBothOrganisations:
    def test_both_organisations_are_processed_one_system_principal_each(self, world, caplog):
        from geper.api.exception_retry_worker import ExceptionRetryWorker

        caplog.set_level(logging.DEBUG)
        connection = login_as(WORKER)
        try:
            dao = DataAccess(connection, password_hasher=BcryptHasher(rounds=4), tenant_mode="worker")
            ExceptionRetryWorker(dao)._process_all_orgs()
        finally:
            connection.close()
        processed = [r.getMessage() for r in caplog.records if "Processed retry queue for org" in r.getMessage()]
        errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
        assert not errors, errors
        assert any(str(world.a) in m for m in processed) and any(str(world.b) in m for m in processed), processed
        for org in (world.a, world.b):
            assert (
                world.conn.execute(
                    "SELECT count(*) FROM users WHERE org_id = %s AND is_system_account", (org,)
                ).fetchone()[0]
                == 1
            )

    def test_the_worker_bound_for_a_reads_none_of_bs_rows_by_id(self, world):
        connection = login_as(WORKER)
        try:
            dao = DataAccess(connection, password_hasher=BcryptHasher(rounds=4), tenant_mode="worker")
            system_a = dao._create_system_session(world.a)
            b_order = world.conn.execute(
                "SELECT order_id FROM orders WHERE org_id = %s LIMIT 1", (world.b,)
            ).fetchone()[0]
            b_sample = world.conn.execute(
                "SELECT sample_id FROM samples WHERE org_id = %s LIMIT 1", (world.b,)
            ).fetchone()[0]
            assert dao.get_order(system_a, b_order) is None
            assert dao.get_sample(system_a, b_sample) is None
        finally:
            connection.close()

    def test_one_transaction_cannot_bind_two_organisations_and_one_job_cannot_serve_two(self, world):
        ps = psycopg()
        connection = login_as(WORKER)
        try:
            connection.execute("SELECT public.worker_job_bind(%s, %s)", (f"job-{uuid.uuid4().hex[:8]}", world.a))
            with pytest.raises(ps.errors.InsufficientPrivilege):
                connection.execute("SELECT public.worker_job_bind(%s, %s)", (f"job-{uuid.uuid4().hex[:8]}", world.b))
            connection.rollback()
            job = f"shared-{uuid.uuid4().hex[:8]}"
            connection.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.a))
            connection.commit()
            with pytest.raises(ps.Error):
                connection.execute("SELECT public.worker_job_bind(%s, %s)", (job, world.b))
            connection.rollback()
        finally:
            connection.close()


class TestCompromisedOrMisScopedCredentialsEndRefused:
    def test_the_request_role_refuses_every_token_that_is_not_live_and_of_the_right_kind(self, world):
        web = login_as(WEB)
        try:
            dao = DataAccess(web, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
            dead = new_token()
            world.conn.execute(
                "INSERT INTO sessions (user_id, org_id, created_at, expires_at, last_activity_at, idle_timeout_minutes, token_hash, terminated_at, terminated_by) "
                "VALUES (%s, %s, now(), now() + interval '8 hours', now(), 30, %s, now(), %s)",
                (world.user_a, world.a, token_hash(dead), world.user_a),
            )
            for presented in (
                encode_token(dead),
                encode_token(new_token()),
                token_hash(new_token()).hex(),
                str(uuid.uuid4()),
                "",
                None,
            ):
                with pytest.raises(SessionExpired):
                    dao.session_valid(presented)
                web.rollback()
        finally:
            web.close()

    def test_a_session_object_that_names_a_but_carries_bs_token_is_refused(self, world):
        web = login_as(WEB)
        try:
            dao = DataAccess(web, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
            raw_b = insert_session(world.conn, world.user_b, world.b)
            sid_b = world.conn.execute(
                "SELECT session_id FROM sessions WHERE token_hash = %s", (token_hash(raw_b),)
            ).fetchone()[0]
            forged = Session(session_id=sid_b, user_id=world.user_a, org_id=world.a, token=encode_token(raw_b))
            with pytest.raises(SessionExpired):
                dao.get_user(forged, world.user_a)
        finally:
            web.close()

    @pytest.mark.parametrize(
        "role, sql",
        [
            (WEB, "SELECT public.worker_job_bind('x', %s::uuid)"),
            (WEB, "SELECT public.bind_system_tenant(%s::uuid)"),
            (WEB, "SELECT public.mint_session(%s::uuid, %s::uuid, '\\x00'::bytea, interval '1 hour', 30, NULL, NULL)"),
            (WEB, "SELECT * FROM sessions"),
            (WEB, "SELECT * FROM patient_sessions"),
            (WEB, "SELECT password_hash FROM users"),
            (WORKER, "SELECT public.bind_retention_tenant(%s::uuid)"),
            (
                WORKER,
                "SELECT public.mint_session(%s::uuid, %s::uuid, '\\x00'::bytea, interval '1 hour', 30, NULL, NULL)",
            ),
            (WORKER, "SELECT * FROM sessions"),
            (WORKER, "SELECT public.bind_system_tenant(%s::uuid)"),
            (AUTH, "SELECT * FROM public.bind_tenant_by_hash('\\x00'::bytea)"),
            (AUTH, "SELECT public.worker_job_bind('x', %s::uuid)"),
            (AUTH, "SELECT count(*) FROM samples"),
            (AUTH, "SELECT count(*) FROM patients"),
            (AUTH, "SELECT count(*) FROM audit_log"),
            (AUTH, "SELECT count(*) FROM role_assignments"),
            (AUTH, "SELECT count(*) FROM sessions"),
        ],
    )
    def test_the_role_cannot_take_what_belongs_to_another_role(self, world, role, sql):
        connection = login_as(role)
        try:
            params = tuple(world.a for _ in range(sql.count("%s")))
            got = outcome(connection, (None, ()), sql, params or None)
            assert got[0] == "err" and got[1] == "42501", (role, sql, got[:2])
        finally:
            connection.close()

    def test_the_authenticator_cannot_mint_for_a_user_it_has_not_just_verified(self, world):
        ps = psycopg()
        auth = login_as(AUTH)
        try:
            with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                auth.execute(
                    "SELECT public.mint_session(%s, %s, %s, interval '1 hour', 30, NULL, NULL)",
                    (world.user_a, world.a, token_hash(new_token())),
                )
        finally:
            auth.rollback()
            auth.close()

    def test_the_retired_provisioning_role_cannot_enter_an_existing_organisation(self, world):
        app = login_as(APP)
        try:
            got = outcome(
                app,
                (None, ()),
                "INSERT INTO users (user_id, org_id, email, password_hash, password_changed_at, created_at, updated_at) "
                "VALUES (%s, %s, %s, 'x', now(), now(), now())",
                (uuid.uuid4(), world.a, f"intruder-{uuid.uuid4().hex[:6]}@org.test"),
            )
            assert got[0] == "err" and got[1] == "42501", got[:2]
        finally:
            app.close()
