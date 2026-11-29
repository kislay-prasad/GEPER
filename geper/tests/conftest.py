"""
geper/tests/conftest.py
───────────────────────

RPT-22 (founder decision: digitally signed local run manifests). The production policy is ALWAYS ON: `review/manifest_signing.py`
refuses to sign or to trust a manifest without a signing key kept OUTSIDE the run directory, and nothing (no environment variable,
argument or file) switches that off. The older tests were written when the manifest was plain JSON; they do not exercise key
management and need a key to exist. So, per test, this fixture does not weaken the policy: it gives each test its OWN temporary key
directory (a new Ed25519 key, registry and 0600 private key, outside the test's run directories) through its OWN `MonkeyPatch`
(so a test's `monkeypatch.undo()` cannot drop it). The tests that ARE about key management (test_rpt22_manifest_signing.py) replace
the directory themselves, and a structural test there proves the pin lives only in the conftests.
"""

from __future__ import annotations

import shutil
import tempfile

import pytest


@pytest.fixture(autouse=True, scope="session")
def _session_manifest_signing_key_dir():
    """The same pin at SESSION scope, for code that runs outside any function-scoped fixture: unittest `setUpClass` hooks (the protected
    C3 full-engine harness runs its sign-off driver subprocess from `setUpClass` and passes this process's environment on, minus
    `GEPER_*` variables). Every individual test then replaces it with its OWN directory (the fixture below), so no test shares a key."""
    try:
        from review import manifest_signing
    except ImportError:
        yield None
        return
    key_dir = tempfile.mkdtemp(prefix="geper-session-signing-keys-")
    manifest_signing.generate_key(key_dir)
    pin = pytest.MonkeyPatch()
    pin.setenv(manifest_signing.KEY_DIR_ENV, key_dir)
    try:
        yield key_dir
    finally:
        pin.undo()
        shutil.rmtree(key_dir, ignore_errors=True)


@pytest.fixture(autouse=True)
def _manifest_signing_key_dir():
    try:
        from review import manifest_signing
    except ImportError:  # the geper package's own dependencies are absent: nothing here can sign
        yield None
        return
    key_dir = tempfile.mkdtemp(prefix="geper-signing-keys-")
    manifest_signing.generate_key(key_dir)
    pin = pytest.MonkeyPatch()
    pin.setenv(manifest_signing.KEY_DIR_ENV, key_dir)
    try:
        yield key_dir
    finally:
        pin.undo()
        shutil.rmtree(key_dir, ignore_errors=True)
