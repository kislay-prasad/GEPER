"""
W9 (B11 closure mission): the opt-in `CLINICAL_TEST_BOUND_ROLES_MFA=1` mode of the bound-role harness (clinical/tests/bound_roles.py).

THE GAP. W5's mass run kept the suite's MFA pin: the mandatory second factor (AUTH-15, the production state) was OFF for ~5,000 tests, so
their logins were password logins. This mode removes the pin (`staff_mfa_mandatory()` is then True, the production default), enrols the
accounts a test builds the moment they are first used, and gives their logins the current code. These tests prove the mechanism itself, in
BOTH modes (the default run and the option), so that the numbers the option produces mean what they say:

  * the option is opt-in, read by the TEST harness only, and absent from every production module;
  * the policy is exactly as the option says (pin ON by default, production default under the option);
  * an enrolled factor is a real one: an encrypted TOTP secret the production verifier accepts, a current code, the replay mark cleared;
  * an account that already has a factor is never re-enrolled, a system account is never enrolled, a code the test presents is never replaced.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import re

import pyotp
import pytest

from clinical.data_access import FernetSecretCipher, PyOtpVerifier, staff_mfa_mandatory
from clinical.tests import bound_roles
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    clinical_dsn,
    conn,
    dao,
    reset_the_login_throttle,
)

__fixtures__ = (clinical_dsn, conn, dao, reset_the_login_throttle)

ROOT = pathlib.Path(__file__).resolve().parents[2]


class TestTheOptionIsOptInAndTestOnly:
    def test_no_production_module_reads_the_option_or_the_harness(self):
        offenders = []
        for top in ("clinical", "geper", "shared", "kim_pipeline", "bridge", "scripts", "bin", "diagnostics"):
            for path in (ROOT / top).rglob("*.py"):
                posix = path.relative_to(ROOT).as_posix()
                if (
                    "/tests/" in posix
                    or "/test/" in posix
                    or path.name.startswith(("test_", "conftest"))
                    or "site-packages" in posix
                ):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                if "CLINICAL_TEST_BOUND_ROLES" in text or "bound_roles" in text:
                    offenders.append(posix)
        assert offenders == [], offenders

    def test_the_policy_is_what_the_option_says(self, request):
        """Default run: the suite's pin keeps the policy OFF. Under the option (and for a test not exempted from it): the production default,
        ON, with nothing pinned. The same assertion holds in both modes, which is the point: it cannot pass by accident in one of them."""
        assisted = bound_roles.mfa_assist_for(request.node.nodeid, False)
        assert staff_mfa_mandatory() is assisted
        assert bound_roles._ACTIVE.mfa is assisted

    def test_without_the_option_nothing_is_assisted_for_any_test(self, monkeypatch):
        monkeypatch.delenv(bound_roles.MFA_ENV, raising=False)
        assert bound_roles.mfa_requested() is False
        assert bound_roles.mfa_assist_for("clinical/tests/test_anything.py::test_x", False) is False

    def test_the_option_does_nothing_without_the_bound_roles_option(self, monkeypatch):
        monkeypatch.delenv(bound_roles.ENV, raising=False)
        monkeypatch.setenv(bound_roles.MFA_ENV, "1")
        assert bound_roles.mfa_requested() is False

    def test_a_mandatory_mfa_test_and_an_exempt_test_are_never_assisted(self, monkeypatch):
        monkeypatch.setenv(bound_roles.ENV, "1")
        monkeypatch.setenv(bound_roles.MFA_ENV, "1")
        assert bound_roles.mfa_assist_for("clinical/tests/test_anything.py::test_x", False) is True
        assert (
            bound_roles.mfa_assist_for("clinical/tests/test_anything.py::test_x", True) is False
        )  # carries @pytest.mark.mandatory_mfa
        exempt = next(iter(bound_roles_classification().EXEMPT_TESTS))
        assert (
            bound_roles.mfa_assist_for(f"clinical/tests/{exempt}", False) is False
        )  # exempt from the harness altogether

    def test_the_pin_still_lives_in_the_conftest_and_only_there(self):
        text = (ROOT / "clinical" / "tests" / "conftest.py").read_text(encoding="utf-8")
        # (assembled, so that this file does not itself look like a second place that pins the policy: test_closure_auth15_mandatory_mfa.py scans for that)
        assert "pin.setattr(data_access_module, " + chr(34) + "_STAFF_MFA_" + "MANDATORY" + chr(34) + ", False)" in text
        assert "mfa_assist_for" in text, "the option may only SKIP the pin; it never sets the policy"
        assert not re.search(r"_STAFF_MFA_MANDATORY\"?\s*,?\s*=?\s*True", text), (
            "the harness never turns the policy on by assignment"
        )


def bound_roles_classification():
    from clinical.tests import bound_roles_classification as c

    return c


class TestAnAssistedFactorIsARealFactor:
    def _user(self, dao, conn, label):
        org = dao.create_organisation(f"W9 {label}")
        email = f"{label}@w9.example"
        user = dao.create_user(org, email, "password")
        conn.commit()
        return org, email, user

    def _row(self, conn, user):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT totp_secret, totp_enrolled_at, totp_last_used_step FROM users WHERE user_id = %s", (user,)
            )
            return cur.fetchone()

    def test_enrolling_writes_an_encrypted_secret_the_production_verifier_accepts_a_current_code_for(self, dao, conn):
        _org, _email, user = self._user(dao, conn, "enrol")
        secret = bound_roles._ensure_enrolled(conn, user)
        conn.commit()
        stored, enrolled_at, last_step = self._row(conn, user)
        assert secret and stored and stored != secret and enrolled_at is not None and last_step is None
        assert FernetSecretCipher([bound_roles.MFA_KEY]).decrypt(stored) == secret
        now = dt.datetime.now(dt.timezone.utc)
        assert PyOtpVerifier().matching_step(secret, pyotp.TOTP(secret).at(now), now) is not None
        assert PyOtpVerifier().matching_step(secret, "000000", now) is None

    def test_an_enrolled_account_is_not_enrolled_again_and_the_secret_is_the_same(self, dao, conn):
        _org, _email, user = self._user(dao, conn, "again")
        first = bound_roles._ensure_enrolled(conn, user)
        conn.commit()
        before = self._row(conn, user)
        assert bound_roles._ensure_enrolled(conn, user) == first
        conn.commit()
        assert self._row(conn, user) == before

    def test_a_factor_enrolled_by_the_test_itself_is_left_alone_and_unassisted(self, dao, conn):
        _org, _email, user = self._user(dao, conn, "own")
        own = pyotp.random_base32()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET totp_secret = %s, totp_enrolled_at = now() WHERE user_id = %s",
                (FernetSecretCipher([bound_roles.MFA_KEY]).encrypt(own), user),
            )
        conn.commit()
        assert bound_roles._ensure_enrolled(conn, user) is None, (
            "the harness does not know this secret, so it cannot (and does not) assist"
        )
        assert bound_roles._login_code(conn, _email, _org) is None

    def test_a_system_account_is_never_enrolled(self, dao, conn):
        org = dao.create_organisation("W9 system")
        system = dao._create_system_session(org)
        conn.commit()
        assert bound_roles._ensure_enrolled(conn, system.user_id) is None
        assert self._row(conn, system.user_id)[0] is None

    def test_the_login_code_is_current_and_clears_the_replay_mark(self, dao, conn):
        org, email, user = self._user(dao, conn, "code")
        code = bound_roles._login_code(conn, email, org)
        conn.commit()
        secret = bound_roles._SECRETS[str(user)]
        assert code == pyotp.TOTP(secret).now()
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET totp_last_used_step = 999999999 WHERE user_id = %s", (user,))
        conn.commit()
        bound_roles._login_code(conn, email, org)
        conn.commit()
        assert self._row(conn, user)[2] is None, (
            "a test that logs in many times inside one 30-second step is not refused as a replay"
        )

    def test_an_unknown_account_gets_no_code(self, dao, conn):
        org = dao.create_organisation("W9 unknown")
        conn.commit()
        assert bound_roles._login_code(conn, "nobody@w9.example", org) is None

    def test_a_login_through_the_data_access_layer_works_in_both_modes_with_no_code_given(self, dao, conn, request):
        """In the default run the policy is OFF and a password login works; under the option it is ON and the harness supplies the code. Either
        way the call a test makes is the same, and the result is a real session."""
        org, email, user = self._user(dao, conn, "daologin")
        session = dao.login(email, org, "password")
        assert session.user_id == user and session.org_id == org
        assisted = bound_roles.mfa_assist_for(request.node.nodeid, False)
        enrolled = self._row(conn, user)[1] is not None
        assert enrolled is assisted
        if assisted:
            # and a code the test presents itself is never replaced: a WRONG one is refused (the harness does not paper over it)
            from clinical.data_access import AuthenticationError

            with pytest.raises(AuthenticationError):
                dao.login(email, org, "password", "000000")
