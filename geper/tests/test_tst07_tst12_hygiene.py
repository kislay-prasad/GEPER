"""
TST-07 (network hermeticity) and TST-12 (silent skips): the opt-in hooks in `geper/_test_hygiene.py`.

OFF by default: a plain run behaves exactly as before. `GEPER_BLOCK_NETWORK=1` fails any test that attempts a non-loopback
connection or lookup (even if the code swallowed the error); `GEPER_REQUIRE_DEPS=1` fails a skip whose reason is not on the
allow-list. Pure helpers are unit-tested; the two environment switches are proved end to end in real pytest subprocesses
(because the behaviour lives in a conftest hook).
"""

from __future__ import annotations

import os
import pathlib
import socket
import subprocess
import sys
import textwrap

import pytest

import _test_hygiene as hygiene

GEPER = pathlib.Path(__file__).resolve().parent.parent


class TestHelpers:
    @pytest.mark.parametrize("host", ["127.0.0.1", "127.9.9.9", "::1", "localhost", "", None, "::1%lo"])
    def test_loopback_hosts(self, host):
        assert hygiene.is_loopback_host(host)

    @pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "203.0.113.5", "10.0.0.1", "2001:db8::1"])
    def test_everything_else_is_not_loopback(self, host):
        assert not hygiene.is_loopback_host(host)

    def test_skip_allow_list(self):
        assert hygiene.skip_is_allowed("enformer-pytorch is not installed -- optional, config-gated integration")
        assert hygiene.skip_is_allowed("SpliceBERT checkpoint not present at x")
        assert not hygiene.skip_is_allowed("FastAPI / httpx not installed")
        assert not hygiene.skip_is_allowed("mypy is not installed in this environment")
        assert hygiene.skip_is_allowed("mypy is not installed", ["mypy is not installed"])
        assert not hygiene.skip_is_allowed("", [])

    def test_extra_patterns_come_from_the_environment(self):
        assert hygiene.extra_skip_patterns({"GEPER_ALLOWED_SKIP_PATTERNS": " a , ,b"}) == ["a", "b"]
        assert hygiene.extra_skip_patterns({}) == []


class TestTheGuardItself:
    def test_a_non_loopback_attempt_is_recorded_and_refused_and_loopback_still_works(self):
        attempts: list = []
        undo = hygiene.install_network_guard(attempts)
        try:
            with pytest.raises(hygiene.NetworkBlocked):
                socket.create_connection(("203.0.113.5", 9), timeout=1)
            with pytest.raises(hygiene.NetworkBlocked):
                socket.getaddrinfo("example.com", 80)
            server = socket.socket()
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            client = socket.create_connection(server.getsockname(), timeout=2)  # loopback: allowed
            client.close()
            server.close()
            socket.getaddrinfo("localhost", 80)  # allowed
        finally:
            undo()
        assert len(attempts) == 2
        # undone: the real functions are back (a lookup of a loopback name works and no new attempt is recorded)
        socket.getaddrinfo("localhost", 80)
        assert len(attempts) == 2


def _run_pytest(tmp_path, source, **env):
    (tmp_path / "conftest.py").write_text(
        "from _test_hygiene import _geper_block_network, pytest_runtest_makereport  # noqa: F401\n"
        "def pytest_configure(config):\n"
        "    config.addinivalue_line('markers', 'live_network: exempt')\n",
        encoding="utf-8",
    )
    (tmp_path / "test_probe.py").write_text(textwrap.dedent(source), encoding="utf-8")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GEPER_") and k != "PYTEST_ADDOPTS"}
    clean.update(env, PYTHONPATH=str(GEPER), PYTHONDONTWRITEBYTECODE="1")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-q",
            "-rs",
            "-o",
            "addopts=",
            str(tmp_path / "test_probe.py"),
        ],
        cwd=tmp_path,
        env=clean,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.stdout + result.stderr


NETWORK_PROBE = """
    import socket
    import pytest

    def test_swallows_a_network_attempt():
        try:
            socket.getaddrinfo("definitely-not-a-real-host.example", 80)
        except Exception:
            pass  # the code under test degrades gracefully, as most providers do

    @pytest.mark.live_network
    def test_marked_live_network_is_exempt():
        try:
            socket.getaddrinfo("definitely-not-a-real-host.example", 80)
        except Exception:
            pass
"""

SKIP_PROBE = """
    import pytest

    def test_skips_for_a_required_package():
        pytest.skip("FastAPI / httpx not installed")

    def test_skips_an_optional_integration():
        pytest.skip("borzoi-pytorch is not installed -- optional, config-gated integration")

"""


class TestEndToEnd:
    def test_network_guard_is_off_by_default(self, tmp_path):
        out = _run_pytest(tmp_path, NETWORK_PROBE)
        assert "2 passed" in out and "failed" not in out, out

    def test_network_guard_fails_a_test_that_swallowed_an_attempt_but_exempts_live_network(self, tmp_path):
        out = _run_pytest(tmp_path, NETWORK_PROBE, GEPER_BLOCK_NETWORK="1")
        # the violation is reported at teardown, so it shows as an error on the offending test; the exempt one passes
        assert "2 passed" in out and "1 error" in out, out
        assert "non-loopback network attempt" in out and "test_swallows_a_network_attempt" in out

    def test_skip_guard_is_off_by_default(self, tmp_path):
        out = _run_pytest(tmp_path, SKIP_PROBE)
        assert "2 skipped" in out and "failed" not in out, out

    def test_skip_guard_fails_only_a_skip_that_is_not_on_the_allow_list(self, tmp_path):
        out = _run_pytest(tmp_path, SKIP_PROBE, GEPER_REQUIRE_DEPS="1")
        assert "1 failed" in out and "1 skipped" in out, out
        assert "FastAPI / httpx not installed" in out

    def test_an_extra_allowed_pattern_lets_that_skip_through(self, tmp_path):
        out = _run_pytest(
            tmp_path, SKIP_PROBE, GEPER_REQUIRE_DEPS="1", GEPER_ALLOWED_SKIP_PATTERNS="httpx not installed"
        )
        assert "failed" not in out and "2 skipped" in out, out
