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
  D. THE MEASUREMENT (ONB-70)   the burst measurement counts the connections of THE APPLICATION UNDER TEST, not every `clinical_web`
                            backend on the cluster, and does not count a backend whose client-side `close()` has already returned
                            (see "WHAT ONB-70 WAS" below). It is itself proved: it reports a gate of bound+1 and a connection that
                            leaks past the gate, it ignores a foreign `clinical_web` connection, and it does not fail on backends
                            that are slow to exit (a relay that delays the client's Terminate message reproduces the failure of the
                            old measurement deterministically).

WHAT ONB-70 WAS (measured, F1.md F-2 and ONB70.md). The burst test once failed with `peak clinical_web connections 4, bound 3`. The
application never held a fourth connection: the gate acquires a slot before `psycopg.connect` and releases it after `connection.close()`
has RETURNED, so at most `bound` connections are open on the client side at any instant (measured over 200 bursts under load: a
client-side peak of exactly 3 every time). `close()` sends PostgreSQL's Terminate message and closes the socket; the SERVER'S backend
process exits some milliseconds later, longer when the host is loaded (up to 33 ms measured at load average 10). A new request that took
the freed slot connected while the previous backend was still listed in `pg_stat_activity`, and a sampler that counts every
`clinical_web` backend on the cluster saw bound+1 backends: the old assertion measured server-side process teardown (and anything else
that logs in as `clinical_web` to the same database), not the application's bound. The product is not changed: the bound is documented as
connections OPEN per process and role, which is exactly what the client-side record shows.

Run on scratch PostgreSQL only.
"""

import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager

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
# ONB-70: the same view, but one row per backend with its application_name, so that a measurement can count the connections of THE
# APPLICATION UNDER TEST (the test gives it a unique `application_name` through its own DSN, a standard libpq parameter) and not
# whatever else on the cluster happens to log in as `clinical_web`.
_WEB_BACKEND_ROWS = (
    "SELECT pid, application_name FROM pg_stat_activity WHERE usename = 'clinical_web' AND datname = current_database()"
)

_SAMPLE_INTERVAL_SECONDS = 0.002
_TEARDOWN_TIMEOUT_SECONDS = (
    10.0  # how long a closed connection's backend may take to leave the server before the test says so
)
_TERMINATE = b"X\x00\x00\x00\x04"  # the PostgreSQL wire message a closing client sends last


def _web_backends(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(_WEB_BACKENDS)
        count = cur.fetchone()[0]
    conn.rollback()
    return count


def _unknown_but_well_formed_token() -> str:
    return encode_token(new_token())


def _slow_validation(monkeypatch, seconds: float) -> None:
    """Make session validation take long enough for requests to overlap, then refuse like any unknown token does."""
    from clinical import data_access

    real = data_access.DataAccess.session_valid

    def slow(self, session_id):
        time.sleep(seconds)
        return real(self, session_id)

    monkeypatch.setattr(data_access.DataAccess, "session_valid", slow)


@pytest.fixture()
def slow_validation(monkeypatch):
    _slow_validation(monkeypatch, 0.25)


def _burst(http_client_factory, count: int):
    """`count` concurrent anonymous requests; returns (threads, status codes, error list)."""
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


# ONB-70. THE MEASUREMENT.
#
# What the product bounds is the number of connections the process holds OPEN (a slot is taken before `psycopg.connect` and given
# back after `connection.close()` has returned). What `pg_stat_activity` lists is the SERVER's view, and a backend whose client has
# closed is listed until its process has exited, a few milliseconds later and longer on a loaded host. Counting every `clinical_web`
# backend on the cluster therefore measured process teardown and every other login of that role, and failed once with 4 against a
# bound of 3 although the application never held 4. The measurement below keeps the server's view as the source of the count and
# removes exactly the two things that are not the application's connections:
#
#   1. other logins: the application under test connects with a unique `application_name` (set in its DSN by the test), and only
#      backends carrying it are counted;
#   2. a backend whose CLIENT has already finished closing: the test records, at the driver boundary (`psycopg.connect`, not in the
#      application), when each connection of the application opened and when its `close()` returned. A backend that the server still
#      lists, but whose `close()` had returned by the time the snapshot query came back, was already closed on the client side when it
#      was listed and is not held. Everything else counts: a connection that is open, one that is being closed, one whose backend the
#      record does not know (a connection opened by another path, or still in its handshake), and one that was never closed. So every
#      counted backend was open on the client side at the instant of the snapshot: a gate that holds can never be reported over its
#      bound, and a connection outside the gate, a gate that is too large, or a connection that is not closed always is.
#
# The record also gives the exact client-side peak (intervals from connect to close, no sampling), which the tests assert as well:
# the sampled count catches what the record cannot know about; the record catches what a sampler could miss between two samples.
#
# After the burst the test waits, with a timeout and a message, until the server no longer lists any backend of the application: the
# deterministic form of "and every connection was closed afterwards".


class _ConnectionLedger:
    """The test's record of the connections the application under test opens: pid, when each connect began, when its close returned."""

    def __init__(self, app_name: str) -> None:
        self.app_name = app_name
        self._lock = threading.Lock()
        self._records: list[dict] = []

    def install(self, monkeypatch) -> None:
        import psycopg

        real_connect = psycopg.connect
        ledger = self

        def recording_connect(*args, **kwargs):
            conninfo = args[0] if args else kwargs.get("conninfo", "")
            if ledger.app_name not in str(conninfo):  # not the application under test (the fixtures, the sampler)
                return real_connect(*args, **kwargs)
            record = {"pid": None, "started": time.perf_counter(), "closed": None}
            with ledger._lock:
                ledger._records.append(record)
            try:
                connection = real_connect(*args, **kwargs)
            except BaseException:
                record["closed"] = time.perf_counter()  # it never opened: it holds nothing
                raise
            record["pid"] = connection.info.backend_pid
            real_close = connection.close

            def close(*close_args, **close_kwargs):
                try:
                    return real_close(*close_args, **close_kwargs)
                finally:
                    record["closed"] = time.perf_counter()

            connection.close = close
            return connection

        monkeypatch.setattr(psycopg, "connect", recording_connect)

    def add_for_test(self, pid, started, closed) -> None:
        """The same record a real connection leaves (used to test the classification itself, deterministically)."""
        with self._lock:
            self._records.append({"pid": pid, "started": started, "closed": closed})

    def held(self, visible_pids, snapshot_ended: float) -> list:
        """Of the application's backends the server lists, those it still HOLDS: all but a backend whose `close()` had returned by the
        time the snapshot query came back (the snapshot is taken somewhere inside that query, so such a backend was already closed
        on the client side when it was listed, and is only waiting for its process to exit). Every counted backend was therefore open
        on the client side at the instant of the snapshot, which is why the count can never exceed a gate that holds, and why a
        connection the record does not know (opened by another path, or still in its handshake) or never closed is counted."""
        with self._lock:
            finished = {r["pid"] for r in self._records if r["closed"] is not None and r["closed"] < snapshot_ended}
        return [pid for pid in visible_pids if pid not in finished]

    def connections_opened(self) -> int:
        with self._lock:
            return sum(1 for r in self._records if r["pid"] is not None)

    def peak_open(self) -> int:
        """The most connections open at once on the client side (connect began .. close returned), from the record alone."""
        with self._lock:
            events = []
            for r in self._records:
                events.append((r["started"], 1))
                events.append((r["closed"] if r["closed"] is not None else float("inf"), -1))
        peak = current = 0
        for _, delta in sorted(events):
            current += delta
            peak = max(peak, current)
        return peak


class _BackendSampler:
    """Samples the server's view every few milliseconds, on its own connection, DURING the burst."""

    def __init__(self, ledger: _ConnectionLedger) -> None:
        import psycopg

        self.ledger = ledger
        self._connection = psycopg.connect(DSN, autocommit=True)  # the owner login: never a `clinical_web` backend
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self.peak_held = 0  # the application's backends that the application still holds (what the bound is about)
        self.peak_visible = 0  # the application's backends the server lists, held or still exiting
        self.peak_naive = 0  # every `clinical_web` backend of the database: what the measurement counted before ONB-70
        self.samples = 0
        self._burst_peak = 0

    def _snapshot(self):
        rows = self._connection.execute(_WEB_BACKEND_ROWS).fetchall()
        ended = time.perf_counter()
        ours = [pid for pid, app in rows if app == self.ledger.app_name]
        return ended, len(rows), ours

    def _run(self) -> None:
        while not self._stop.is_set():
            ended, naive, ours = self._snapshot()
            held = len(self.ledger.held(ours, ended))
            with self._lock:
                self.samples += 1
                self.peak_naive = max(self.peak_naive, naive)
                self.peak_visible = max(self.peak_visible, len(ours))
                self.peak_held = max(self.peak_held, held)
                self._burst_peak = max(self._burst_peak, held)
            time.sleep(_SAMPLE_INTERVAL_SECONDS)

    def start(self) -> None:
        self._thread.start()

    def take_burst_peak(self) -> int:
        with self._lock:
            peak, self._burst_peak = self._burst_peak, 0
        return peak

    def wait_until_gone(self, timeout: float = _TEARDOWN_TIMEOUT_SECONDS) -> float:
        """Poll until the server lists no backend of the application, or fail saying which ones stayed and for how long."""
        began = time.perf_counter()
        deadline = began + timeout
        while True:
            _, _, ours = self._snapshot()
            if not ours:
                return time.perf_counter() - began
            if time.perf_counter() >= deadline:
                raise AssertionError(
                    f"{len(ours)} backend(s) of the application under test (application_name {self.ledger.app_name!r}, pids "
                    f"{sorted(ours)}) were still on the server {timeout:.1f}s after the burst: a connection was not closed, or the "
                    "server is not reaping closed connections"
                )
            time.sleep(_SAMPLE_INTERVAL_SECONDS)

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)
        self._connection.close()


class _DelayedTerminateRelay:
    """A TCP relay between the application and PostgreSQL that holds back the client's Terminate message, so that the server's backend
    outlives the client's closed connection for `delay` seconds: backend teardown that is slow, made deterministic (ONB-70)."""

    def __init__(self, delay: float) -> None:
        from psycopg.conninfo import conninfo_to_dict

        target = conninfo_to_dict(DSN)
        host = target.get("hostaddr") or target.get("host") or ""
        if not host or host.startswith("/"):
            raise AssertionError("the relay needs a TCP DSN (a host name or address), not a unix socket")
        self._upstream = (host, int(target.get("port") or 5432))
        self.delay = delay
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(64)
        self.port = self._listener.getsockname()[1]
        self._sockets: list = []
        self._closing = False
        self.terminates_delayed = 0
        self._accepting = threading.Thread(target=self._accept, daemon=True)
        self._accepting.start()

    def _accept(self) -> None:
        while not self._closing:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            try:
                server = socket.create_connection(self._upstream, timeout=10)
                server.settimeout(None)
            except OSError:
                client.close()
                continue
            self._sockets += [client, server]
            threading.Thread(target=self._pump, args=(client, server, True), daemon=True).start()
            threading.Thread(target=self._pump, args=(server, client, False), daemon=True).start()

    def _pump(self, source, sink, from_client: bool) -> None:
        try:
            while True:
                chunk = source.recv(65536)
                if not chunk:
                    break
                if from_client and chunk == _TERMINATE:
                    self.terminates_delayed += 1
                    time.sleep(self.delay)
                sink.sendall(chunk)
        except OSError:
            pass
        finally:
            for sock in (sink, source):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self) -> None:
        self._closing = True
        self._listener.close()
        for sock in self._sockets:
            try:
                sock.close()
            except OSError:
                pass


@contextmanager
def _relay(delay: float):
    relay = _DelayedTerminateRelay(delay)
    try:
        yield relay
    finally:
        relay.close()


class _Measurement:
    def __init__(self) -> None:
        self.codes: list = []
        self.errors: list = []
        self.per_burst_peak_held: list = []
        self.peak_held = 0
        self.peak_visible = 0
        self.peak_naive = 0
        self.peak_open = 0
        self.connections_opened = 0
        self.samples = 0
        self.teardown_seconds = 0.0


def _measure(
    monkeypatch, *, limit: int, count: int, bursts: int = 1, relay_port: int | None = None, after_bursts=None
) -> _Measurement:
    """Run `bursts` bursts of `count` concurrent anonymous requests against the real application with a gate of `limit`, and measure
    the connections of the application under test (see the block comment above). Waits for every backend to leave the server."""
    from psycopg.conninfo import make_conninfo

    from clinical import endpoints

    app_name = f"geper-test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("CLINICAL_MAX_WEB_CONNECTIONS", str(limit))
    monkeypatch.setenv(
        "CLINICAL_CONNECTION_WAIT_SECONDS", "30"
    )  # nobody is shed in these tests: all are served, in turns
    changes = {"application_name": app_name}
    if relay_port is not None:
        changes.update(
            host="127.0.0.1", port=str(relay_port), sslmode="disable"
        )  # sslmode: the relay must see the Terminate message
    monkeypatch.setenv("CLINICAL_WEB_DSN", make_conninfo(os.environ["CLINICAL_WEB_DSN"], **changes))
    endpoints._reset_connection_gates()

    ledger = _ConnectionLedger(app_name)
    ledger.install(monkeypatch)
    sampler = _BackendSampler(ledger)
    result = _Measurement()
    sampler.start()
    try:
        factory = _client_factory()
        for _ in range(bursts):
            threads, codes, errors = _burst(factory, count)
            for thread in threads:
                thread.join()
            result.codes += codes
            result.errors += errors
            result.per_burst_peak_held.append(sampler.take_burst_peak())
        if after_bursts is not None:
            after_bursts()  # a control that holds connections open releases them here, so that the wait below is the real one
        result.teardown_seconds = sampler.wait_until_gone()
    finally:
        sampler.stop()
    result.peak_held = sampler.peak_held
    result.peak_visible = sampler.peak_visible
    result.peak_naive = sampler.peak_naive
    result.samples = sampler.samples
    result.peak_open = ledger.peak_open()
    result.connections_opened = ledger.connections_opened()
    return result


# ═══════════════════════════════════════════════════════════════════════════
# A. THE CONNECTION BOUND
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.bound_tenancy
class TestTheConnectionBound:
    LIMIT = 3
    BURST = 24
    STRESS_BURSTS = 30  # ONB-70: sized so that the repetition stays well under 15 s

    def test_a_burst_of_anonymous_requests_never_holds_more_connections_than_the_bound(
        self, conn, http, monkeypatch, slow_validation
    ):
        # ONB-70: re-authored, not loosened. The bound is still `LIMIT` exactly; what changed is WHAT is counted (the connections of
        # the application under test, see "THE MEASUREMENT" above) and that the end state is waited for instead of read at once.
        result = _measure(monkeypatch, limit=self.LIMIT, count=self.BURST)
        assert not result.errors, result.errors
        assert result.codes.count(401) == self.BURST, (
            result.codes
        )  # every one of them was served, and every one refused identically
        assert result.connections_opened == self.BURST  # one connection per request, none of them unaccounted for
        assert 1 <= result.peak_held <= self.LIMIT, (
            f"peak clinical_web connections held {result.peak_held}, bound {self.LIMIT} "
            f"(listed by the server incl. exiting backends: {result.peak_visible}; every clinical_web backend: {result.peak_naive})"
        )
        assert result.peak_open <= self.LIMIT, (
            f"open on the client side at once: {result.peak_open}, bound {self.LIMIT}"
        )
        # and every connection was closed afterwards: `_measure` returned only after the server listed no backend of the application

    def test_the_same_burst_without_the_bound_exceeds_it_so_the_measurement_is_what_it_claims(
        self, conn, http, monkeypatch, slow_validation
    ):
        # ONB-70: measured with the same instrument as the test above (the connections of the application under test).
        result = _measure(monkeypatch, limit=1000, count=self.BURST)  # NEGATIVE CONTROL: effectively no bound
        assert not result.errors and result.codes.count(401) == self.BURST, (result.codes, result.errors)
        assert result.peak_held > self.LIMIT, (
            f"the unbounded burst peaked at only {result.peak_held}: this test would not have caught the defect"
        )
        assert result.peak_open > self.LIMIT  # the client-side record sees it too

    def test_the_bound_holds_in_every_one_of_many_repeated_bursts(self, conn, http, monkeypatch):
        """ONB-70. One burst can pass by luck of timing; this repeats it with short validations (a fast churn of connect and close,
        the condition under which backends lag behind their closed connections) and asserts the bound in EVERY burst."""
        _slow_validation(monkeypatch, 0.02)
        result = _measure(monkeypatch, limit=self.LIMIT, count=12, bursts=self.STRESS_BURSTS)
        assert not result.errors, result.errors
        assert result.codes.count(401) == 12 * self.STRESS_BURSTS, result.codes
        assert len(result.per_burst_peak_held) == self.STRESS_BURSTS
        over = [(i, peak) for i, peak in enumerate(result.per_burst_peak_held) if peak > self.LIMIT]
        assert not over, f"bursts (index, peak held) over the bound of {self.LIMIT}: {over}"
        assert result.peak_open <= self.LIMIT, (
            f"open on the client side at once: {result.peak_open}, bound {self.LIMIT}"
        )
        assert 1 <= result.peak_held <= self.LIMIT

    def test_backends_that_outlive_their_closed_connection_are_not_held_connections(
        self, conn, http, monkeypatch, slow_validation
    ):
        """ONB-70, the failure itself, made deterministic: a relay holds back every client's Terminate message, so each backend stays on
        the server 150 ms after its client closed. Counting every backend (what the measurement did before) then exceeds the bound in
        any run, while the application never held more than the bound; the measurement now reports what the application held."""
        with _relay(0.15) as relay:
            result = _measure(monkeypatch, limit=self.LIMIT, count=12, relay_port=relay.port)
        assert not result.errors and result.codes.count(401) == 12, (result.codes, result.errors)
        assert relay.terminates_delayed >= 12, (
            "the relay did not see the connections close: the control is not exercising anything"
        )
        assert result.peak_naive > self.LIMIT, (
            f"with slow backend exit the old count (every backend) was only {result.peak_naive}: this control does not reproduce ONB-70"
        )
        assert (
            result.peak_visible > self.LIMIT
        )  # the server really did list more backends of the application than the bound
        assert result.peak_held <= self.LIMIT, f"held {result.peak_held}, bound {self.LIMIT}"
        assert result.peak_open <= self.LIMIT
        assert (
            result.teardown_seconds >= 0
        )  # and the wait for the last backends to leave returned (it fails with a message otherwise)

    def test_NEGATIVE_CONTROL_a_gate_one_larger_than_the_bound_is_reported_as_over_it(
        self, conn, http, monkeypatch, slow_validation
    ):
        """ONB-70. The measurement reports an application whose gate is `LIMIT` + 1: here the bound under test is `LIMIT`, the
        application is built with `LIMIT` + 1."""
        result = _measure(monkeypatch, limit=self.LIMIT + 1, count=self.BURST)
        assert result.peak_held == self.LIMIT + 1, f"held {result.peak_held}, the gate was {self.LIMIT + 1}"
        assert result.peak_held > self.LIMIT and result.peak_open > self.LIMIT

    def test_NEGATIVE_CONTROL_a_path_that_opens_a_connection_outside_the_gate_is_reported(
        self, conn, http, monkeypatch, slow_validation
    ):
        """ONB-70. Every connection the application opens is accompanied by a second one that nothing closes until the test ends (a
        path that acquires a connection outside the gate, or leaks one): the connections of the application under test then exceed
        the bound although the gate itself still holds, and the measurement reports it."""
        import psycopg

        leaked = []
        real_connect = psycopg.connect

        def connect_and_leak(*args, **kwargs):
            if "geper-test-" in str(
                args[0] if args else kwargs.get("conninfo", "")
            ):  # only the application's connections
                leaked.append(
                    real_connect(*args, **kwargs)
                )  # the extra one: same DSN, opened outside the gate's accounting
            return real_connect(*args, **kwargs)

        def release_the_leaks():
            while leaked:
                leaked.pop().close()

        monkeypatch.setattr(psycopg, "connect", connect_and_leak)  # installed BEFORE the measurement's record wraps it
        try:
            result = _measure(monkeypatch, limit=self.LIMIT, count=9, after_bursts=release_the_leaks)
            assert (
                result.peak_open <= self.LIMIT
            )  # the gate held: the record of the primary connections alone cannot see the leak
            assert result.peak_held > self.LIMIT, (
                f"the leak was not reported: held {result.peak_held}, bound {self.LIMIT}"
            )
        finally:
            release_the_leaks()

    def test_a_foreign_clinical_web_connection_is_not_counted_and_is_visible_to_the_old_count(
        self, conn, http, monkeypatch, slow_validation
    ):
        """ONB-70, baseline isolation. Another login as `clinical_web` on the same database (another test's fixture, a leftover pool,
        an operator) is open during the whole burst. The application's measurement ignores it; the count of every `clinical_web`
        backend sees it and would have failed the bound."""
        from clinical.tests.test_privilege_boundary import _connect_as

        foreign = _connect_as("clinical_web")
        try:
            result = _measure(monkeypatch, limit=self.LIMIT, count=self.BURST)
            assert not result.errors and result.codes.count(401) == self.BURST, (result.codes, result.errors)
            assert result.peak_naive >= self.LIMIT + 1, (
                "the foreign connection was not visible: the control proves nothing"
            )
            assert result.peak_held <= self.LIMIT, f"held {result.peak_held}, bound {self.LIMIT}"
            assert result.peak_open <= self.LIMIT
            assert _web_backends(conn) == 1  # the foreign connection is still there, and is the only one
        finally:
            foreign.close()

    def test_the_classification_of_a_listed_backend_is_held_unless_its_close_had_already_returned(self):
        """ONB-70, the rule itself, on a synthetic record (no timing): three connections open, one whose `close()` returned before the
        snapshot, one that returned after it, and one the record has never heard of."""
        ledger = _ConnectionLedger("geper-test-synthetic")
        ledger.add_for_test(pid=11, started=1.0, closed=None)  # open
        ledger.add_for_test(pid=12, started=1.0, closed=None)  # open
        ledger.add_for_test(
            pid=13, started=1.0, closed=2.0
        )  # closed before the snapshot: still listed, process not yet gone
        ledger.add_for_test(
            pid=14, started=1.0, closed=5.0
        )  # closed AFTER the snapshot returned: still held at the snapshot
        visible = [11, 12, 13, 14, 99]  # 99: unknown to the record (another path, or its handshake): never excused
        assert len(visible) == 5  # what counting every listed backend says
        assert sorted(ledger.held(visible, snapshot_ended=3.0)) == [11, 12, 14, 99]
        assert ledger.held([13], snapshot_ended=2.0) == [13]  # `closed` equal to the snapshot's end is not "before" it
        assert ledger.peak_open() == 4  # 11, 12, 13, 14 overlap in [1.0, 2.0)

    def test_waiting_for_the_backends_to_leave_fails_with_a_message_when_one_stays(self, conn, http):
        """ONB-70. The wait for teardown is bounded and says what stayed, instead of sleeping or sampling blindly."""
        import psycopg
        from psycopg.conninfo import make_conninfo

        app_name = f"geper-test-{uuid.uuid4().hex[:12]}"
        stuck = psycopg.connect(make_conninfo(os.environ["CLINICAL_WEB_DSN"], application_name=app_name))
        sampler = _BackendSampler(_ConnectionLedger(app_name))
        try:
            with pytest.raises(AssertionError, match=r"still on the server .* a connection was not closed"):
                sampler.wait_until_gone(timeout=0.3)
            stuck.close()
            assert sampler.wait_until_gone(timeout=_TEARDOWN_TIMEOUT_SECONDS) >= 0  # and returns once it is gone
        finally:
            sampler.stop()
            if not stuck.closed:
                stuck.close()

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
