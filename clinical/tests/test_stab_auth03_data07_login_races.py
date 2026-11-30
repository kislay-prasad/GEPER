"""
AUTH-03 / DATA-07: the login counters and one-time codes are compare-and-set, not read-modify-write.
(Stabilisation sprint, register ids AUTH-03 and DATA-07.)

BEFORE (reproduced by the audit against a real PostgreSQL):
  * AUTH-03: eight parallel wrong passwords registered as ONE failed attempt (`failed_login_attempts = 1, locked_until NULL`),
    because each login read the counter, added one in Python and wrote the result back. An attacker got K guesses per lockout
    round instead of one.
  * DATA-07: one TOTP code, or one backup code, could be accepted by two simultaneous logins: the replay check used the step
    read at the start of login and the UPDATE that records the step / marks the code used did not check that it had won.

HOW THESE ROWS RACE: threads, each on its OWN connection and transaction, released together by a barrier; the same real
`DataAccess.login` an HTTP request calls. The assertions are on the database afterwards, not on timing.
"""

import threading

import pytest

from clinical.data_access import AuthenticationError, DataAccess, BcryptHasher, MAX_FAILED_LOGIN_ATTEMPTS
from clinical.tests.test_identity import (  # noqa: F401  (fixtures)
    DSN,
    FakeClock,
    FixedTotpVerifier,
    ReversibleCipher,
    admin_session,
    clock,
    conn,
    dao,
    org_a,
    requires_db,
)

PASSWORD = "a sufficiently long password"


def _fresh_dao(connection, clock):
    return DataAccess(
        connection,
        clock=clock,
        password_hasher=BcryptHasher(rounds=4),
        totp_verifier=FixedTotpVerifier(),
        secret_cipher=ReversibleCipher(),
    )


def _race(n, clock, work):
    """Run `work(dao, i)` in n threads on n separate connections; return the list of outcomes (value or exception name)."""
    import psycopg

    barrier = threading.Barrier(n)
    outcomes = [None] * n

    def run(i):
        c = psycopg.connect(DSN, autocommit=False)
        try:
            d = _fresh_dao(c, clock)
            barrier.wait(30)
            try:
                outcomes[i] = work(d, i)
            except Exception as exc:  # noqa: BLE001 -- the outcome IS the observation
                outcomes[i] = type(exc).__name__
        finally:
            c.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    return outcomes


@requires_db
class TestLockoutCountsEveryParallelFailure:
    def test_parallel_wrong_passwords_are_all_counted_and_the_account_locks(self, dao, conn, clock, org_a):
        dao.create_user(org_a, "victim@a.example", PASSWORD)
        conn.commit()
        n = MAX_FAILED_LOGIN_ATTEMPTS + 3
        outcomes = _race(n, clock, lambda d, i: d.login("victim@a.example", org_a, f"wrong-{i}"))
        assert all(o == "AuthenticationError" for o in outcomes), outcomes
        with conn.cursor() as cur:
            cur.execute("SELECT failed_login_attempts, locked_until FROM users WHERE email = %s", ("victim@a.example",))
            attempts, locked_until = cur.fetchone()
        conn.rollback()
        # No lost update: the account locks and the counter reaches at least the lock threshold (it was 1 before the fix). It is NOT required to equal n:
        # the data layer deliberately does not count a login against an account that is ALREADY locked (a locked account is not driven further, w139), so a
        # thread that happens to read the row after the lock committed is refused without counting. Under CPU load that happened in 3 of 30 runs (final campaign F3:
        # `assert 7 == 8`), so the old `attempts == n` was a timing assumption, not the invariant.
        assert MAX_FAILED_LOGIN_ATTEMPTS <= attempts <= n, "parallel failures must not be lost (was 1 before the fix)"
        assert locked_until is not None, "and the account must be locked"

    def test_the_right_password_is_refused_while_locked(self, dao, conn, clock, org_a):
        dao.create_user(org_a, "victim2@a.example", PASSWORD)
        conn.commit()
        _race(MAX_FAILED_LOGIN_ATTEMPTS, clock, lambda d, i: d.login("victim2@a.example", org_a, f"wrong-{i}"))
        with pytest.raises(AuthenticationError):
            dao.login("victim2@a.example", org_a, PASSWORD)

    def test_sequential_behaviour_is_unchanged(self, dao, conn, org_a):
        dao.create_user(org_a, "seq@a.example", PASSWORD)
        for i in range(MAX_FAILED_LOGIN_ATTEMPTS - 1):
            with pytest.raises(AuthenticationError):
                dao.login("seq@a.example", org_a, f"wrong-{i}")
        with conn.cursor() as cur:
            cur.execute("SELECT failed_login_attempts, locked_until FROM users WHERE email = 'seq@a.example'")
            assert cur.fetchone() == (MAX_FAILED_LOGIN_ATTEMPTS - 1, None)
        assert dao.login("seq@a.example", org_a, PASSWORD).user_id, (
            "a correct login below the limit still works and resets"
        )
        with conn.cursor() as cur:
            cur.execute("SELECT failed_login_attempts FROM users WHERE email = 'seq@a.example'")
            assert cur.fetchone()[0] == 0


@requires_db
class TestOneTimeCodesAreSpentOnce:
    def test_one_totp_code_opens_exactly_one_of_two_simultaneous_logins(self, dao, conn, clock, org_a, admin_session):
        target = dao.create_user(org_a, "mfa@a.example", PASSWORD)
        dao.enrol_totp(admin_session, target)
        conn.commit()
        outcomes = _race(
            2, clock, lambda d, i: d.login("mfa@a.example", org_a, PASSWORD, totp_code=FixedTotpVerifier.VALID)
        )
        sessions = [o for o in outcomes if not isinstance(o, str)]
        assert len(sessions) == 1, f"one code must open exactly one session, got {outcomes}"
        assert [o for o in outcomes if isinstance(o, str)] == ["AuthenticationError"]

    def test_one_backup_code_opens_exactly_one_of_two_simultaneous_logins(self, dao, conn, clock, org_a, admin_session):
        target = dao.create_user(org_a, "codes@a.example", PASSWORD)
        codes = dao.enrol_totp(admin_session, target).backup_codes
        conn.commit()
        outcomes = _race(2, clock, lambda d, i: d.login("codes@a.example", org_a, PASSWORD, totp_code=codes[0]))
        sessions = [o for o in outcomes if not isinstance(o, str)]
        assert len(sessions) == 1, f"one backup code must open exactly one session, got {outcomes}"
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM totp_backup_codes WHERE user_id = %s AND used_at IS NOT NULL", (target,))
            assert cur.fetchone()[0] == 1

    def test_sequential_replay_is_still_refused(self, dao, org_a, admin_session):
        target = dao.create_user(org_a, "seqmfa@a.example", PASSWORD)
        dao.enrol_totp(admin_session, target)
        assert dao.login("seqmfa@a.example", org_a, PASSWORD, totp_code=FixedTotpVerifier.VALID).user_id == target
        with pytest.raises(AuthenticationError):
            dao.login("seqmfa@a.example", org_a, PASSWORD, totp_code=FixedTotpVerifier.VALID)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
