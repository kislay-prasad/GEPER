"""
DATA-11 independent-verification (V1): CONNECTION POOLING AND TRANSACTION ISOLATION of the tenant binding.

The binding is a row in `clinical_private.tenant_binding` keyed by (backend pid, transaction id). These tests show, with real logins, that

  * a connection reused by another request (commit, rollback, savepoint rollback, an error mid-transaction, an autocommit statement)
    carries no binding into its next transaction;
  * a TRANSACTION-POOLER is simulated in-process (PgBouncer is not installed here and could not be fetched through the proxy): ONE server
    connection serves a sequence of logical clients, each in its own BEGIN..COMMIT/ROLLBACK, with and without a `DISCARD ALL` reset query;
  * two backends bound at the same time never see each other's binding (the key includes the pid);
  * an aborted or killed transaction leaves no usable binding; stale rows bind nothing; the in-band clean-up and `purge_tenant_binding()`
    work, and no application role can call the purge.

Scratch PostgreSQL only.
"""

import threading

import pytest

from clinical.tests.verify_data11_support import (  # noqa: F401  (fixtures and helpers)
    AUTH,
    WEB,
    WORKER,
    bind_statement,
    login_as,
    outcome,
    psycopg,
    superuser,
    world,
)

# ruff: noqa: F811


def _visible_orgs(c):
    return {r[0] for r in c.execute("SELECT org_id FROM patients").fetchall()}


def _bind(c, w, org, role=WEB):
    sql, params = bind_statement(role, w, org)
    c.execute(sql, params).fetchall()


def _binding_rows(world, pid):
    return world.conn.execute(
        "SELECT count(*) FROM clinical_private.tenant_binding WHERE backend_pid = %s", (pid,)
    ).fetchone()[0]


@pytest.mark.parametrize("role", (WEB, WORKER))
class TestAReusedConnectionStartsUnbound:
    def test_after_commit(self, world, role):
        c = login_as(role)
        try:
            _bind(c, world, "a", role)
            assert _visible_orgs(c) == {world.a}
            c.commit()
            assert _visible_orgs(c) == set()  # the next transaction on the same backend: nothing
            assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
            c.rollback()
        finally:
            c.close()

    def test_after_rollback_and_after_an_error_in_the_middle_of_a_bound_transaction(self, world, role):
        ps = psycopg()
        c = login_as(role)
        try:
            _bind(c, world, "a", role)
            c.rollback()
            assert _visible_orgs(c) == set()
            c.rollback()
            _bind(c, world, "a", role)
            with pytest.raises(ps.Error):
                c.execute("SELECT 1/0")
            c.rollback()  # the aborted transaction is rolled back by the driver/pooler
            assert _visible_orgs(c) == set()
            assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
            c.rollback()
        finally:
            c.close()

    def test_a_savepoint_rollback_undoes_a_binding_made_inside_it(self, world, role):
        c = login_as(role)
        try:
            c.execute("SAVEPOINT s")
            _bind(c, world, "a", role)
            assert _visible_orgs(c) == {world.a}
            c.execute("ROLLBACK TO SAVEPOINT s")
            assert _visible_orgs(c) == set(), "a binding made inside a rolled-back savepoint survived it"
            _bind(c, world, "b", role)  # and the transaction may now bind the OTHER organisation
            assert _visible_orgs(c) == {world.b}
            c.rollback()
        finally:
            c.close()

    def test_autocommit_statements_are_each_their_own_transaction(self, world, role):
        c = login_as(role, autocommit=True)
        try:
            sql, params = bind_statement(role, world, "a")
            c.execute(sql, params).fetchall()  # its own transaction: committed and over
            assert c.execute("SELECT count(*) FROM patients").fetchone()[0] == 0
            assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
        finally:
            c.close()

    def test_a_second_bind_to_another_organisation_in_the_same_transaction_is_refused_even_after_a_savepoint(
        self, world, role
    ):
        ps = psycopg()
        c = login_as(role)
        try:
            _bind(c, world, "a", role)
            c.execute("SAVEPOINT s")
            with pytest.raises(ps.errors.InsufficientPrivilege):
                _bind(c, world, "b", role)
            c.execute("ROLLBACK TO SAVEPOINT s")
            assert _visible_orgs(c) == {world.a}
            c.rollback()
        finally:
            c.close()

    def test_a_prepared_statement_planned_for_one_tenant_is_not_reused_for_another(self, world, role):
        c = login_as(role)
        try:
            c.execute("SET plan_cache_mode = force_generic_plan")
            c.execute("PREPARE p AS SELECT org_id FROM patients")
            c.commit()
            for _ in range(3):
                for org in ("a", "b"):
                    _bind(c, world, org, role)
                    assert {r[0] for r in c.execute("EXECUTE p").fetchall()} == {getattr(world, org)}
                    c.commit()
                assert c.execute("EXECUTE p").fetchall() == []
                c.commit()
        finally:
            c.close()


class TestATransactionPoolerSimulation:
    """ONE server connection, many logical clients, each client's transaction is BEGIN..COMMIT or BEGIN..ROLLBACK, the pool may or may not
    run `DISCARD ALL` between clients (server_reset_query). The property: a client's view is exactly what ITS OWN bind gave it."""

    @pytest.mark.parametrize("reset", (None, "DISCARD ALL"))
    def test_a_long_interleaved_sequence_of_clients_never_sees_a_neighbours_tenant(self, world, reset):
        ps = psycopg()
        server = login_as(WEB, autocommit=True)
        server.prepare_threshold = None  # as behind a real pooler (see clinical/tests/rem_pooler_harness.py): no server-side prepared statements
        try:
            script = [
                "a",
                "b",
                None,
                "a",
                "x",
                "b",
                "b",
                None,
                "a",
                "x",
                "a",
                "b",
                "x",
                None,
            ] * 6  # None = anonymous, x = forged token
            seen = []
            for step, who in enumerate(script):
                server.execute("BEGIN")
                try:
                    if who in ("a", "b"):
                        sql, params = bind_statement(WEB, world, who)
                        server.execute(sql, params).fetchall()
                    elif who == "x":
                        with pytest.raises(ps.errors.InvalidAuthorizationSpecification):
                            server.execute("SELECT * FROM public.bind_tenant_by_hash(%s)", (b"\x01" * 32,))
                        server.execute("ROLLBACK")
                        server.execute("BEGIN")
                    orgs = {r[0] for r in server.execute("SELECT org_id FROM patients").fetchall()}
                    seen.append((who, orgs))
                    expected = {getattr(world, who)} if who in ("a", "b") else set()
                    assert orgs == expected, (step, who, orgs)
                finally:
                    server.execute("COMMIT" if step % 3 else "ROLLBACK")
                if reset:
                    server.execute(reset)
            assert len(seen) == len(script) and {w for w, _ in seen} == {"a", "b", None, "x"}
        finally:
            server.close()

    def test_interleaved_clients_on_two_backends_each_hold_only_their_own_binding(self, world):
        a, b = login_as(WEB), login_as(WEB)
        try:
            _bind(a, world, "a")
            _bind(b, world, "b")
            for _ in range(5):
                assert _visible_orgs(a) == {world.a} and _visible_orgs(b) == {world.b}
            a.rollback()
            assert _visible_orgs(b) == {world.b}  # a's rollback did not touch b's binding
            assert _visible_orgs(a) == set()
            b.rollback()
            # the same token on two backends is two independent bindings
            _bind(a, world, "a")
            _bind(b, world, "a")
            pids = {
                r[0]
                for r in world.conn.execute(
                    "SELECT backend_pid FROM clinical_private.tenant_binding WHERE org_id = %s", (world.a,)
                )
            }
            assert len(pids) >= 2
            a.rollback()
            b.rollback()
        finally:
            a.close()
            b.close()

    def test_many_threads_each_with_its_own_connection_see_only_their_own_tenant(self, world):
        errors = []

        def work(org):
            try:
                c = login_as(WEB)
                try:
                    for _ in range(15):
                        _bind(c, world, org)
                        assert _visible_orgs(c) == {getattr(world, org)}
                        c.commit()
                        assert _visible_orgs(c) == set()
                        c.rollback()
                finally:
                    c.close()
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=work, args=("a" if i % 2 else "b",)) for i in range(8)]
        [t.start() for t in threads]
        [t.join(60) for t in threads]
        assert not errors, errors


class TestTheBindingTableLifecycle:
    def test_a_read_only_transaction_cannot_bind_and_therefore_sees_nothing(self, world):
        c = login_as(WEB)
        try:
            c.execute("SET TRANSACTION READ ONLY")
            with pytest.raises(psycopg().errors.ReadOnlySqlTransaction):
                _bind(c, world, "a")
            c.rollback()
            assert _visible_orgs(c) == set()
            c.rollback()
        finally:
            c.close()

    def test_a_killed_backend_leaves_no_binding_from_an_unfinished_transaction(self, world):
        c = login_as(WEB)
        pid = c.execute("SELECT pg_backend_pid()").fetchone()[0]
        _bind(c, world, "a")
        assert _visible_orgs(c) == {world.a}
        world.conn.execute("SELECT pg_terminate_backend(%s)", (pid,))
        try:
            c.execute("SELECT 1")
        except psycopg().Error:
            pass
        assert _binding_rows(world, pid) == 0  # the INSERT was part of the uncommitted transaction
        c.close()

    def test_the_binder_cleans_its_own_backends_finished_rows_in_band(self, world):
        c = login_as(WEB)
        pid = c.execute("SELECT pg_backend_pid()").fetchone()[0]
        c.commit()
        try:
            for _ in range(6):
                _bind(c, world, "a")
                c.commit()
            assert _binding_rows(world, pid) == 1  # six committed bound transactions, one row (the last)
            # an unbound transaction leaves that last row in place but it can bind nothing: the key includes the transaction id
            assert _visible_orgs(c) == set()
            c.rollback()
            assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
            c.rollback()
        finally:
            c.close()

    def test_a_stale_row_for_this_very_backend_binds_nothing_and_the_purge_removes_dead_and_old_rows(self, world):
        conn = world.conn
        c = login_as(WEB)
        try:
            pid = c.execute("SELECT pg_backend_pid()").fetchone()[0]
            c.rollback()
            conn.execute(
                "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind) VALUES (%s, '1', %s, 'staff')",
                (pid, world.b),
            )
            assert _visible_orgs(c) == set()  # a row exists for this backend, but for another transaction id
            c.rollback()
            dead_pid = 2_000_000_000
            conn.execute(
                "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind) VALUES (%s, '7', %s, 'system')",
                (dead_pid, world.a),
            )
            conn.execute(
                "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind, bound_at) VALUES (%s, '8', %s, 'system', now() - interval '2 days')",
                (pid, world.a),
            )
            fresh_live = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
            conn.execute(
                "INSERT INTO clinical_private.tenant_binding (backend_pid, xact_id, org_id, principal_kind) VALUES (%s, '9', %s, 'system')",
                (fresh_live, world.a),
            )
            removed = conn.execute("SELECT public.purge_tenant_binding()").fetchone()[0]
            assert removed >= 2
            left = {
                (r[0], r[1])
                for r in conn.execute(
                    "SELECT backend_pid, xact_id FROM clinical_private.tenant_binding WHERE backend_pid IN (%s, %s, %s)",
                    (pid, dead_pid, fresh_live),
                )
            }
            assert (dead_pid, "7") not in left and (pid, "8") not in left  # dead backend and day-old row are gone
            assert (fresh_live, "9") in left  # a recent row of a live backend is kept
            conn.execute("DELETE FROM clinical_private.tenant_binding WHERE backend_pid IN (%s, %s)", (pid, fresh_live))
        finally:
            c.close()

    @pytest.mark.parametrize("role", (WEB, WORKER, AUTH))
    def test_no_application_role_can_call_the_purge_or_touch_the_binding_table(self, world, role):
        c = login_as(role)
        try:
            for sql in (
                "SELECT public.purge_tenant_binding()",
                "DELETE FROM clinical_private.tenant_binding",
                "SELECT * FROM clinical_private.tenant_binding",
                "SELECT public._tenant_bind(gen_random_uuid(), 'staff', NULL)",
            ):
                got = outcome(c, (None, ()), sql)
                assert got[0] == "err" and got[1] == "42501", (role, sql, got[:2])
        finally:
            c.close()

    def test_the_real_data_access_layer_on_one_pooled_connection_serves_a_b_and_nobody_in_any_order(self, world):
        from clinical.data_access import BcryptHasher, DataAccess, SessionExpired
        from clinical.session_tokens import encode_token

        c = login_as(WEB)
        try:
            web = DataAccess(c, password_hasher=BcryptHasher(rounds=4), tenant_mode="web")
            tok_a, tok_b = encode_token(world.token_a), encode_token(world.token_b)
            for token, expected in (
                (tok_a, world.a),
                (tok_b, world.b),
                (tok_b, world.b),
                (tok_a, world.a),
                (encode_token(b"\x02" * 32), None),
                (tok_a, world.a),
                (None, None),
            ):
                if expected is None:
                    with pytest.raises(SessionExpired):
                        web.session_valid(token)
                    c.rollback()
                else:
                    assert web.session_valid(token).org_id == expected
                assert c.execute("SELECT public.bound_tenant()").fetchone()[0] is None
                c.rollback()
        finally:
            c.close()
