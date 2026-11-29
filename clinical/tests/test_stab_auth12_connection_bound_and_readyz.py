"""
AUTH-12. Anonymous requests each opened their own PostgreSQL connection (up to the framework's 40-thread pool), and `/readyz`, which is
anonymous too, opened one or two connections and read the migration files and the catalogue on EVERY call.

What is proved here, on the production default (bound tenancy, real `clinical_web` / `clinical_auth` logins on scratch PostgreSQL):

  A. THE CONNECTION BOUND   N concurrent requests, each carrying a well-formed but unknown session token (the anonymous case that DID open
                            a connection), never hold more than the configured number of `clinical_web` connections, measured from
                            `pg_stat_activity` and not from the application's own bookkeeping. The same run with the bound removed
                            exceeds it (the measurement can see the thing it measures). A request that cannot get a slot is a 503 with
                            `Retry-After`, never the 401; no slot leaks on any path (success, refusal, connect failure, handler error).
  B. THE PROBE              `/readyz` does its database work at most once per cache window, success or failure, single-flight under
                            concurrency, per configuration; the window ends; 0 turns it off. The opt-in minimal body keeps reason and
                            detail out of the anonymous response and writes them to the server log.
  C. NEGATIVE CONTROLS      each of the above fails when its control is removed.

Run on scratch PostgreSQL only.
"""

import threading
import time

import pytest

from clinical.session_tokens import encode_token, new_token
from clinical.tests.test_privilege_boundary import DSN, conn, dao, seeded, tenant  # noqa: F401  (fixtures and helpers)
from clinical.tests.test_stab_data11_application_cutover import http  # noqa: F401  (fixture)
from clinical.tests.test_stab_data11_tenant_isolation import world  # noqa: F401  (fixtures)

# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811

# `clinical_web` is the role every request connection logs in as under the bound default; counting its backends is counting the
# connections the request path holds, independent of anything the application says about itself.
_WEB_BACKENDS = "SELECT count(*) FROM pg_stat_activity WHERE usename = 'clinical_web' AND datname = current_database()"


def _web_backends(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(_WEB_BACKENDS)
        count = cur.fetchone()[0]
    conn.rollback()
    return count


def _unknown_but_well_formed_token() -> str:
    return encode_token(new_token())


@pytest.fixture()
def slow_validation(monkeypatch):
    """Make session validation take long enough for requests to overlap, then refuse like any unknown token does."""
    from clinical import data_access

    real = data_access.DataAccess.session_valid

    def slow(self, session_id):
        time.sleep(0.25)
        return real(self, session_id)

    monkeypatch.setattr(data_access.DataAccess, "session_valid", slow)


def _burst(http_client_factory, count: int):
    """`count` concurrent anonymous requests; returns (status codes, error list)."""
    codes, errors = [], []
    lock = threading.Lock()
    start = threading.Barrier(count)

    def one():
        client = http_client_factory()
        try:
            start.wait(timeout=10)
            response = client.get("/auth/me", cookies={"clinical_session": _unknown_but_well_formed_token()})
            with lock:
                codes.append(response.status_code)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(repr(exc))

    threads = [threading.Thread(target=one) for _ in range(count)]
    for thread in threads:
        thread.start()
    return threads, codes, errors


def _client_factory():
    from fastapi.testclient import TestClient

    from clinical.app import app

    return lambda: TestClient(app, base_url="https://testserver", client=("203.0.113.7", 45678))


def _peak_web_backends_during(conn, threads) -> int:
    peak = 0
    while any(thread.is_alive() for thread in threads):
        peak = max(peak, _web_backends(conn))
        time.sleep(0.01)
    for thread in threads:
        thread.join()
    return peak


# ═══════════════════════════════════════════════════════════════════════════
# A. THE CONNECTION BOUND
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.bound_tenancy
class TestTheConnectionBound:
    LIMIT = 3
    BURST = 24

    def test_a_burst_of_anonymous_requests_never_holds_more_connections_than_the_bound(
        self, conn, http, monkeypatch, slow_validation
    ):
        from clinical import endpoints

        monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", str(self.LIMIT))
        monkeypatch.setenv(
            "CLINICAL_CONNECTION_WAIT_SECONDS", "30"
        )  # nobody is shed in this test: all are served, in turns
        endpoints._reset_connection_gates()
        assert _web_backends(conn) == 0
        threads, codes, errors = _burst(_client_factory(), self.BURST)
        peak = _peak_web_backends_during(conn, threads)
        assert not errors, errors
        assert codes.count(401) == self.BURST, codes  # every one of them was served, and every one refused identically
        assert 1 <= peak <= self.LIMIT, f"peak clinical_web connections {peak}, bound {self.LIMIT}"
        assert _web_backends(conn) == 0  # and every connection was closed afterwards

    def test_the_same_burst_without_the_bound_exceeds_it_so_the_measurement_is_what_it_claims(
        self, conn, http, monkeypatch, slow_validation
    ):
        from clinical import endpoints

        monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", "1000")  # NEGATIVE CONTROL: effectively no bound
        endpoints._reset_connection_gates()
        threads, codes, errors = _burst(_client_factory(), self.BURST)
        peak = _peak_web_backends_during(conn, threads)
        assert not errors and codes.count(401) == self.BURST, (codes, errors)
        assert peak > self.LIMIT, (
            f"the unbounded burst peaked at only {peak}: this test would not have caught the defect"
        )

    def test_a_request_that_cannot_get_a_slot_is_a_503_with_retry_after_not_the_generic_401(self, http, monkeypatch):
        from clinical import endpoints

        monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", "1")
        monkeypatch.setenv("CLINICAL_CONNECTION_WAIT_SECONDS", "0")
        endpoints._reset_connection_gates()
        gate = endpoints._connection_gate("web")
        assert gate.acquire(0)  # the only slot is held
        try:
            busy = http.get("/auth/me", cookies={"clinical_session": _unknown_but_well_formed_token()})
            assert busy.status_code == 503 and busy.headers["retry-after"] == "1"
            assert busy.json() == {"detail": "The service is busy. Try again shortly."}
            # a caller that presents NO credential never needed a connection and is refused as always, saturated or not
            assert http.get("/auth/me", cookies={}).status_code == 401
        finally:
            gate.release()
        # the slot came back: the same request is served (and refused as an unknown token) again
        assert http.get("/auth/me", cookies={"clinical_session": _unknown_but_well_formed_token()}).status_code == 401

    def test_no_slot_leaks_on_any_path(self, http, world, monkeypatch):
        from clinical import endpoints

        monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", "1")
        monkeypatch.setenv("CLINICAL_CONNECTION_WAIT_SECONDS", "0")
        endpoints._reset_connection_gates()
        token = _unknown_but_well_formed_token()
        # refusal path, many times over a bound of ONE: a leak on the first would make the second a 503
        for _ in range(15):
            assert http.get("/auth/me", cookies={"clinical_session": token}).status_code == 401
        # a successful, authenticated request
        assert (
            http.post(
                "/auth/login", json={"email": "priv@org.test", "org_id": str(world["a"]), "password": "password"}
            ).status_code
            == 204
        )
        for _ in range(5):
            assert http.get("/auth/me").status_code == 200
        # the database is unreachable: the connect fails after the slot was taken
        import psycopg

        with monkeypatch.context() as patched:

            def refuse(*args, **kwargs):
                raise psycopg.OperationalError("connection refused")

            patched.setattr(psycopg, "connect", refuse)
            for _ in range(5):
                assert http.get("/auth/me", cookies={"clinical_session": token}).status_code == 401
        # a handler that raises after the dependency resolved (the unexpected-failure handler answers 500 as JSON)
        from clinical import data_access

        with monkeypatch.context() as patched:

            def explode(self, session_id):
                raise RuntimeError("boom")

            patched.setattr(data_access.DataAccess, "session_valid", explode)
            for _ in range(5):
                try:
                    http.get("/auth/me", cookies={"clinical_session": token})
                except RuntimeError:
                    pass  # the test client re-raises server errors; the dependency's `finally` has already run
        # after all of that the bound of ONE is not exhausted
        gate = endpoints._connection_gate("web")
        assert gate.acquire(0)
        gate.release()
        assert http.get("/auth/me", cookies={"clinical_session": token}).status_code == 401

    def test_the_login_routes_have_their_own_bound_and_cannot_starve_the_request_role(self, http, world, monkeypatch):
        from clinical import endpoints

        monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", "1")
        monkeypatch.setenv("CLINICAL_MAX_AUTH_CONNECTIONS", "1")
        monkeypatch.setenv("CLINICAL_CONNECTION_WAIT_SECONDS", "0")
        endpoints._reset_connection_gates()
        assert endpoints._connection_gate("web") is not endpoints._connection_gate("auth")
        web_gate = endpoints._connection_gate("web")
        assert web_gate.acquire(0)  # the request role is saturated
        try:
            login = http.post(
                "/auth/login", json={"email": "priv@org.test", "org_id": str(world["a"]), "password": "password"}
            )
            assert login.status_code == 204  # the authenticator is a different gate
        finally:
            web_gate.release()
        auth_gate = endpoints._connection_gate("auth")
        assert auth_gate.acquire(0)  # now the authenticator is saturated
        try:
            assert http.get("/auth/me").status_code == 200  # requests are unaffected
            http.cookies.clear()
            busy = http.post(
                "/auth/login", json={"email": "priv@org.test", "org_id": str(world["a"]), "password": "password"}
            )
            assert busy.status_code == 503 and "set-cookie" not in busy.headers
        finally:
            auth_gate.release()

    @pytest.mark.parametrize("variable", ["CLINICAL_MAX_WEB_CONNECTIONS", "CLINICAL_MAX_AUTH_CONNECTIONS"])
    @pytest.mark.parametrize("value", ["0", "-3", "many", "2.5"])
    def test_a_limit_that_is_not_a_positive_whole_number_refuses_to_start_naming_the_variable(
        self, monkeypatch, variable, value
    ):
        from clinical import endpoints

        monkeypatch.setenv(variable, value)
        endpoints._reset_connection_gates()
        role = "web" if "WEB" in variable else "auth"
        with pytest.raises(ValueError, match=variable):
            endpoints._connection_gate(role)

    def test_the_defaults_leave_headroom_in_the_framework_thread_pool(self):
        from clinical import endpoints

        assert endpoints._DEFAULT_MAX_WEB_CONNECTIONS < 40 and endpoints._DEFAULT_MAX_AUTH_CONNECTIONS < 40
        assert endpoints._DEFAULT_MAX_WEB_CONNECTIONS + endpoints._DEFAULT_MAX_AUTH_CONNECTIONS <= 64


# ═══════════════════════════════════════════════════════════════════════════
# B. THE READINESS PROBE
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture()
def probe_spy(monkeypatch):
    """Count the expensive part of the probe (`migrate.inspect_state`: file discovery, checksums, catalogue)."""
    from clinical import app as clinical_app

    calls = {"n": 0}
    real = clinical_app.migrate.inspect_state

    def counted(connection):
        calls["n"] += 1
        return real(connection)

    monkeypatch.setattr(clinical_app.migrate, "inspect_state", counted)
    return calls


@pytest.fixture()
def fake_clock(monkeypatch):
    from clinical import app as clinical_app

    now = {"t": 1000.0}
    cache = clinical_app._READINESS_CACHE
    monkeypatch.setattr(cache, "_clock", lambda: now["t"])
    cache.clear()
    return now


@pytest.mark.bound_tenancy
class TestTheReadinessProbeIsCached:
    def test_many_probes_in_one_window_do_the_database_work_once(self, http, monkeypatch, probe_spy, fake_clock):
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        assert [http.get("/readyz").status_code for _ in range(12)] == [200] * 12
        assert probe_spy["n"] == 1

    def test_the_window_ends(self, http, monkeypatch, probe_spy, fake_clock):
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        http.get("/readyz")
        fake_clock["t"] += 29.0
        http.get("/readyz")
        assert probe_spy["n"] == 1
        fake_clock["t"] += 2.0
        http.get("/readyz")
        assert probe_spy["n"] == 2

    def test_a_failure_is_remembered_too_so_an_outage_is_not_probed_in_a_loop(self, http, monkeypatch, fake_clock):
        from clinical import app as clinical_app

        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        calls = {"n": 0}

        def failing(connection):
            calls["n"] += 1
            raise RuntimeError("catalogue unreadable")

        with monkeypatch.context() as patched:
            patched.setattr(clinical_app.migrate, "inspect_state", failing)
            responses = [http.get("/readyz") for _ in range(6)]
        assert {r.status_code for r in responses} == {503} and calls["n"] == 1
        assert responses[0].json()["reason"] == "schema_state_unreadable"
        # still inside the window the failure is what is served, although the database has recovered
        assert http.get("/readyz").status_code == 503
        # the window ends and the next probe sees the recovery
        fake_clock["t"] += 31.0
        assert http.get("/readyz").status_code == 200

    def test_zero_turns_the_cache_off(self, http, monkeypatch, probe_spy, fake_clock):
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "0")
        for _ in range(5):
            assert http.get("/readyz").status_code == 200
        assert probe_spy["n"] == 5

    def test_concurrent_probes_in_one_window_are_one_probe(self, http, monkeypatch, probe_spy, fake_clock):
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        codes = []
        lock = threading.Lock()
        factory = _client_factory()

        def one():
            code = factory().get("/readyz").status_code
            with lock:
                codes.append(code)

        threads = [threading.Thread(target=one) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert codes == [200] * 16 and probe_spy["n"] == 1

    def test_a_different_configuration_is_never_answered_from_another_ones_result(
        self, http, monkeypatch, probe_spy, fake_clock
    ):
        from psycopg.conninfo import make_conninfo

        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        assert http.get("/readyz").status_code == 200
        monkeypatch.setenv("CLINICAL_WEB_DSN", make_conninfo(DSN, user="clinical_web", password="not-the-password"))
        assert http.get("/readyz").status_code == 503  # not served from the earlier success
        assert probe_spy["n"] == 1  # (the second probe never reached inspect_state: it could not connect)

    def test_a_missing_dsn_is_reported_at_once_not_from_the_cache(self, http, monkeypatch, fake_clock):
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "30")
        assert http.get("/readyz").status_code == 200
        monkeypatch.delenv("CLINICAL_AUTH_DSN")
        missing = http.get("/readyz")
        assert missing.status_code == 503 and "CLINICAL_AUTH_DSN" in missing.text

    def test_NEGATIVE_CONTROL_with_the_cache_off_the_defect_is_back(self, http, monkeypatch, probe_spy, fake_clock):
        """The first test above fails if the cache is off: this is that run, asserted as the defect it is."""
        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", "0")
        for _ in range(12):
            http.get("/readyz")
        assert probe_spy["n"] == 12  # one catalogue read per anonymous call

    @pytest.mark.parametrize("value", ["-1", "soon", "301"])
    def test_an_unusable_cache_setting_is_refused_naming_the_variable(self, http, monkeypatch, value):
        from clinical import app as clinical_app

        monkeypatch.setenv("CLINICAL_READYZ_CACHE_SECONDS", value)
        with pytest.raises(ValueError, match="CLINICAL_READYZ_CACHE_SECONDS"):
            clinical_app._readiness_cache_seconds()

    def test_the_default_is_a_few_seconds_and_the_production_path_has_it_on(self, monkeypatch):
        from clinical import app as clinical_app

        monkeypatch.delenv("CLINICAL_READYZ_CACHE_SECONDS", raising=False)
        assert 1 <= clinical_app._readiness_cache_seconds() <= 30


@pytest.mark.bound_tenancy
class TestTheMinimalBody:
    def test_by_default_the_documented_body_is_unchanged(self, http, monkeypatch):
        monkeypatch.delenv("CLINICAL_AUTH_DSN")
        body = http.get("/readyz").json()
        assert body["reason"] == "dsn_not_configured" and "CLINICAL_AUTH_DSN" in body["detail"]

    def test_when_asked_the_anonymous_body_says_only_not_ready_and_the_log_keeps_the_reason(
        self, http, monkeypatch, caplog
    ):
        monkeypatch.setenv("CLINICAL_READYZ_MINIMAL", "1")
        monkeypatch.delenv("CLINICAL_AUTH_DSN")
        with caplog.at_level("WARNING", logger="clinical.readyz"):
            response = http.get("/readyz")
        assert response.status_code == 503 and response.json() == {"status": "not_ready"}
        assert "dsn_not_configured" in caplog.text and "CLINICAL_AUTH_DSN" in caplog.text

    def test_a_probe_failure_is_minimal_too_and_names_no_exception_type(self, http, monkeypatch, caplog):
        from clinical import app as clinical_app

        monkeypatch.setenv("CLINICAL_READYZ_MINIMAL", "1")
        monkeypatch.setattr(clinical_app.migrate, "inspect_state", lambda c: (_ for _ in ()).throw(RuntimeError("x")))
        with caplog.at_level("WARNING", logger="clinical.readyz"):
            response = http.get("/readyz")
        assert response.status_code == 503 and response.json() == {"status": "not_ready"}
        assert "RuntimeError" not in response.text and "schema_state_unreadable" in caplog.text

    def test_the_ready_body_is_unchanged_in_both_modes(self, http, monkeypatch):
        assert http.get("/readyz").json() == {"status": "ready", "database": "ok", "schema": "ok"}
        monkeypatch.setenv("CLINICAL_READYZ_MINIMAL", "1")
        assert http.get("/readyz").json() == {"status": "ready", "database": "ok", "schema": "ok"}
