"""
A per-test timeout for the thread / process / subprocess / database-lock tests (register TST-N14).

WHY THIS EXISTS. CI had job-level timeouts only (60 to 90 minutes). A test that waits for a thread, a child process, a
socket or a database lock that never arrives (a real deadlock, an engine stand-in that never exits, a lock-order
inversion) therefore held the whole job to its ceiling and reported nothing about WHICH test hung. This module gives
every test its own ceiling, makes the hang a FAILURE of that test with the stacks of every thread in the output, and
needs no package beyond pytest itself (no `pytest-timeout`: nothing is added to any requirements file or lock).

HOW IT IS USED. A conftest.py imports the hook:

    from shared.pytest_per_test_timeout import pytest_configure, pytest_runtest_protocol  # noqa: F401

(importing the names into a conftest is how pytest picks hooks up from it, the same way `geper/_test_hygiene.py` is wired).
A conftest that already defines its own `pytest_configure` imports only `pytest_runtest_protocol` and calls
`register_marker(config)` from its own `pytest_configure`.

BEHAVIOUR.
  * Default ceiling per test, setup and teardown included: 300 s. It is far above the slowest test in any suite (the
    slowest measured is about 13 s) and below every job ceiling; a CI runner that is slow does not hit it.
  * `GEPER_TEST_TIMEOUT_SECONDS=<n>` changes the default; `0` switches the mechanism off (a debugger session).
  * `@pytest.mark.per_test_timeout(<seconds>)` gives one test (or a whole class / module through the usual marker
    scopes) its own ceiling, either way (a test that is legitimately long, or one that must be held to a tighter limit).
  * What happens at the ceiling: the stacks of ALL threads are written to stderr, then `PerTestTimeout` is raised in the
    main thread (POSIX: SIGALRM via an interval timer, which also interrupts `Thread.join`, `Lock.acquire`, `sleep`,
    socket and subprocess waits). `PerTestTimeout` derives from `BaseException` so a test double or provider that
    swallows `Exception` cannot turn a hang into a pass. The test is reported FAILED (never skipped, never passed).
  * Backstop: `faulthandler.dump_traceback_later(limit + 30 s, exit=True)` also arms, for a hang the signal cannot
    interrupt (a C call that never returns). It writes the stacks and ends the process with a non-zero status: the run
    is lost but it is loud, and the job does not sit at its ceiling. On a platform without SIGALRM (Windows) the
    backstop is the only mechanism.

It never masks a real failure: it only ever adds a failure, and it is disarmed (timer cancelled, previous handler
restored) when each test finishes.
"""

from __future__ import annotations

import faulthandler
import os
import signal
import sys
import threading
from contextlib import contextmanager
from typing import Iterator

import pytest

ENV_VAR = "GEPER_TEST_TIMEOUT_SECONDS"
DEFAULT_SECONDS = 300.0
BACKSTOP_GRACE_SECONDS = 30.0
MARKER = "per_test_timeout"


class PerTestTimeout(BaseException):
    """Raised in the main thread when a test exceeds its ceiling. BaseException on purpose: see the module docstring."""


def default_limit(environ=None) -> float:
    """The ceiling for a test with no marker: `GEPER_TEST_TIMEOUT_SECONDS` when it is a number, else 300. 0 disables."""
    environ = os.environ if environ is None else environ
    raw = (environ.get(ENV_VAR) or "").strip()
    if not raw:
        return DEFAULT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        # A typo must not silently disable the guard: say so and keep the default.
        sys.stderr.write(f"{ENV_VAR}={raw!r} is not a number; using the default of {DEFAULT_SECONDS:g} s\n")
        return DEFAULT_SECONDS
    return max(value, 0.0)


def limit_for(item) -> float:
    """The ceiling for one test item: its nearest `per_test_timeout` marker, else the default."""
    marker = item.get_closest_marker(MARKER)
    if marker is not None and marker.args:
        try:
            return max(float(marker.args[0]), 0.0)
        except (TypeError, ValueError):
            raise pytest.UsageError(f"{MARKER} marker needs a number of seconds, got {marker.args[0]!r}") from None
    return default_limit()


def _can_use_alarm() -> bool:
    return hasattr(signal, "setitimer") and threading.current_thread() is threading.main_thread()


@contextmanager
def time_limit(seconds: float, label: str = "test") -> Iterator[None]:
    """Raise `PerTestTimeout` in the main thread if the body runs longer than `seconds` (0 or less: no limit)."""
    if seconds <= 0:
        yield
        return
    armed_alarm = _can_use_alarm()
    previous_handler = None

    if armed_alarm:

        def on_alarm(signum, frame):  # noqa: ARG001
            sys.stderr.write(f"\n=== {label} exceeded its {seconds:g} s ceiling; stacks of all threads follow ===\n")
            sys.stderr.flush()
            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
            raise PerTestTimeout(
                f"{label} exceeded its {seconds:g} s per-test ceiling (shared/pytest_per_test_timeout.py)"
            )

        previous_handler = signal.signal(signal.SIGALRM, on_alarm)
        signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        faulthandler.dump_traceback_later(seconds + BACKSTOP_GRACE_SECONDS, exit=True, file=sys.stderr)
    except (ValueError, OSError, RuntimeError):  # stderr without a file descriptor (some capture setups)
        pass
    try:
        yield
    finally:
        if armed_alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler if previous_handler is not None else signal.SIG_DFL)
        faulthandler.cancel_dump_traceback_later()


def register_marker(config) -> None:
    """Register the `per_test_timeout` marker. A conftest that already defines `pytest_configure` calls this from it."""
    config.addinivalue_line(
        "markers",
        f"{MARKER}(seconds): override the per-test ceiling of shared/pytest_per_test_timeout.py for this test "
        f"(default {DEFAULT_SECONDS:g} s, env {ENV_VAR}; 0 disables it).",
    )


def pytest_configure(config) -> None:
    register_marker(config)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):  # noqa: ARG001
    with time_limit(limit_for(item), label=item.nodeid):
        yield
