"""
Shared support for the older HTTP suites that re-author their Approver-grant / Administrator-revocation rows for HOSPITAL ONBOARDING (migration 0024, WP4, design D5).
NOT a test module.

Over HTTP, granting `Approver` and revoking `Administrator` now need a FRESH authenticator code of the calling Administrator's own (`totp_code` in the body; the
data layer's `assign_role_confirmed` / `revoke_role_confirmed` refuse without one). The older suites build their Administrators with a password and no factor
(the mandatory-factor policy is pinned off for them), so a row that exercises one of those two acts gives its Administrator a real factor AFTER the sessions it
needs exist (an enrolled account cannot `login` without a code) and sends a real code. Nothing is mocked: the key, the factor and the code are the production ones.
"""

from __future__ import annotations

import base64
import os

import pyotp

KEY = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii")  # the key the suite's second-factor tests use


def enable_step_up(monkeypatch, connection, user_id) -> str:
    """Give `user_id` an enrolled authenticator (on `connection`, committed) and make sure the app can decrypt it. Returns the secret.
    The key already configured (by the bound+MFA harness) is kept; otherwise the suite's key is set for this test."""
    from clinical.data_access import FernetSecretCipher

    key = os.environ.get("CLINICAL_TOTP_SECRET_KEYS") or KEY
    monkeypatch.setenv("CLINICAL_TOTP_SECRET_KEYS", key)
    secret = pyotp.random_base32()
    connection.execute(
        "UPDATE users SET totp_secret = %s, totp_enrolled_at = now(), totp_last_used_step = NULL WHERE user_id = %s",
        (FernetSecretCipher([key]).encrypt(secret), user_id),
    )
    connection.commit()
    return secret


def fresh_code(user_id, secret: str) -> str:
    """The current code of `secret`, with the account's replay guard cleared first (the suite uses one account for many acts inside one 30-second step)."""
    import psycopg

    with psycopg.connect(os.environ["CLINICAL_TEST_DSN"], autocommit=True, connect_timeout=10) as owner:
        owner.execute("UPDATE users SET totp_last_used_step = NULL WHERE user_id = %s", (user_id,))
    return pyotp.TOTP(secret).now()
