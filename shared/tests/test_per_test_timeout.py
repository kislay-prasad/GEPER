"""
TST-N14: the per-test ceiling (shared/pytest_per_test_timeout.py) really turns a hang into a failure of that test, does not
disturb a test that finishes, and is wired into every suite that spawns threads, processes or database sessions.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from shared import pytest_per_test_timeout as ptt

REPO = Path(__file__).resolve().parent.parent.parent
posix_only = pytest.mark.skipif(not hasattr(ptt.signal, "setitimer"), reason="SIGALRM interval timer is POSIX only")


class TestTheHelperItself:
    def test_default_and_environment_parsing(self):
        assert ptt.default_limit({}) == ptt.DEFAULT_SECONDS == 300.0
        assert ptt.default_limit({ptt.ENV_VAR: "12.5"}) == 12.5
        assert ptt.default_limit({ptt.ENV_VAR: "0"}) == 0.0
        assert ptt.default_limit({ptt.ENV_VAR: "-4"}) == 0.0
        # a typo keeps the guard ON at the default instead of silently disabling it
        assert ptt.default_limit({ptt.ENV_VAR: "ten"}) == ptt.DEFAULT_SECONDS

    @posix_only
    def test_a_blocked_main_thread_is_interrupted_with_a_timeout_that_cannot_be_swallowed(self):
        gate = threading.Event()  # never set: the main thread waits for something that never happens
        started = time.monotonic()
        swallowed = False
        with pytest.raises(ptt.PerTestTimeout) as caught:
            with ptt.time_limit(0.5, label="toy"):
                try:
                    gate.wait(30)
                except Exception:  # noqa: BLE001  a provider / test double that swallows Exception
                    swallowed = True
        assert not swallowed, "PerTestTimeout must not be an Exception subclass"
        assert not isinstance(caught.value, Exception)
        assert time.monotonic() - started < 10
        assert "toy" in str(caught.value) and "0.5" in str(caught.value)

    @posix_only
    def test_it_interrupts_a_join_on_a_thread_that_never_ends_and_a_child_process_wait(self):
        stop = threading.Event()
        worker = threading.Thread(target=stop.wait, args=(30,), daemon=True)
        worker.start()
        try:
            with pytest.raises(ptt.PerTestTimeout):
                with ptt.time_limit(0.5):
                    worker.join()
        finally:
            stop.set()
            worker.join(5)
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            with pytest.raises(ptt.PerTestTimeout):
                with ptt.time_limit(0.5):
                    child.wait()
        finally:
            child.kill()
            child.wait(10)

    def test_a_body_that_finishes_is_untouched_and_the_timer_and_handler_are_restored(self):
        before = ptt.signal.getsignal(ptt.signal.SIGALRM) if hasattr(ptt.signal, "SIGALRM") else None
        with ptt.time_limit(30):
            value = sum(range(10))
        assert value == 45
        if before is not None:
            assert ptt.signal.getsignal(ptt.signal.SIGALRM) is before
            assert ptt.signal.getitimer(ptt.signal.ITIMER_REAL)[0] == 0.0, "the interval timer must be disarmed"

    def test_zero_means_no_limit(self):
        with ptt.time_limit(0):
            time.sleep(0.05)

    @pytest.mark.per_test_timeout(123)
    def test_the_marker_overrides_the_default(self, request):
        assert ptt.limit_for(request.node) == 123.0

    def test_no_marker_means_the_default(self, request, monkeypatch):
        monkeypatch.delenv(ptt.ENV_VAR, raising=False)
        assert ptt.limit_for(request.node) == ptt.DEFAULT_SECONDS

    def test_this_suite_runs_under_the_ceiling(self, request):
        """The plugin hook is registered for THIS session (shared/tests/conftest.py), not just importable."""
        hook = request.config.pluginmanager.hook.pytest_runtest_protocol
        impls = [i for i in hook.get_hookimpls() if i.function is ptt.pytest_runtest_protocol]
        assert impls, "shared.pytest_per_test_timeout.pytest_runtest_protocol is not registered in this session"
        # exactly once: two registrations would nest two timers, and the inner one disarming would cancel the outer
        assert len(impls) == 1, f"the per-test timeout hook is registered {len(impls)} times"


def _run_pytest(tmp_path: Path, test_source: str, *, env_extra: dict, timeout: float = 120):
    (tmp_path / "conftest.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(REPO)!r})\n"
        "from shared.pytest_per_test_timeout import pytest_configure, pytest_runtest_protocol  # noqa: F401\n",
        encoding="utf-8",
    )
    (tmp_path / "test_toy.py").write_text(textwrap.dedent(test_source), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env.update(env_extra)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--no-header", "--tb=short", str(tmp_path)],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(tmp_path),
        timeout=timeout,
    )
    return done, time.monotonic() - started


@posix_only
class TestEndToEndThroughARealPytestRun:
    def test_a_hanging_test_fails_with_thread_stacks_while_its_neighbours_pass(self, tmp_path):
        done, elapsed = _run_pytest(
            tmp_path,
            """
            import threading, time

            def test_before():
                assert True

            def test_hangs():
                threading.Event().wait(600)

            def test_swallows_exceptions_but_still_times_out():
                try:
                    threading.Event().wait(600)
                except Exception:
                    pass

            def test_after():
                time.sleep(0.05)
            """,
            env_extra={"GEPER_TEST_TIMEOUT_SECONDS": "1"},
        )
        out = done.stdout + done.stderr
        assert done.returncode == 1, out
        assert "2 failed, 2 passed" in out, out
        assert "PerTestTimeout" in out and "exceeded its 1 s per-test ceiling" in out, out
        assert "stacks of all threads follow" in out and "test_toy.py" in out, out
        assert elapsed < 60, f"the hang was not cut short ({elapsed:.1f}s)"

    def test_the_marker_gives_one_test_a_longer_ceiling_than_the_default(self, tmp_path):
        done, _ = _run_pytest(
            tmp_path,
            """
            import time, pytest

            @pytest.mark.per_test_timeout(30)
            def test_slow_but_allowed():
                time.sleep(2.5)

            def test_default_ceiling_applies_to_this_one():
                time.sleep(2.5)
            """,
            env_extra={"GEPER_TEST_TIMEOUT_SECONDS": "1"},
        )
        out = done.stdout + done.stderr
        assert "1 failed, 1 passed" in out, out
        assert "test_default_ceiling_applies_to_this_one" in out and "PerTestTimeout" in out, out

    def test_a_timeout_of_zero_disables_the_guard(self, tmp_path):
        done, _ = _run_pytest(
            tmp_path,
            """
            import time

            def test_runs_past_what_would_have_been_the_ceiling():
                time.sleep(1.5)
            """,
            env_extra={"GEPER_TEST_TIMEOUT_SECONDS": "0"},
        )
        assert done.returncode == 0, done.stdout + done.stderr


class TestEverySuiteThatNeedsItIsWired:
    SUITES = {
        "geper (tests/ and api/tests/)": "geper/conftest.py",
        "clinical": "clinical/tests/conftest.py",
        "kim_pipeline": "kim_pipeline/tests/conftest.py",
        "shared": "shared/tests/conftest.py",
        "bridge": "bridge/tests/conftest.py",
    }

    @pytest.mark.parametrize("suite", sorted(SUITES))
    def test_the_suites_conftest_installs_the_hook(self, suite):
        text = (REPO / self.SUITES[suite]).read_text(encoding="utf-8")
        assert "pytest_runtest_protocol" in text and "shared.pytest_per_test_timeout" in text, suite
