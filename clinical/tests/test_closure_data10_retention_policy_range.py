# ruff: noqa: F811
"""
Closure sprint, DATA-10: `set_retention_policy` accepts only a whole number of days inside a technical sanity range.

THE RANGE IS NOT A RETENTION POLICY. The floor and the ceiling a clinical or legal owner would set (for example a floor at the
product defaults of 1825 / 3650 days, a ceiling in years) are counsel-pending and are decided nowhere in code: the defaults here
(1 .. 36,500 days) only keep an absurd number out, and are configuration constants a deployment can change
(`RETENTION_POLICY_MIN_DAYS` / `RETENTION_POLICY_MAX_DAYS`, env `CLINICAL_RETENTION_POLICY_MIN_DAYS` / `..._MAX_DAYS`).
Whatever the configuration, the range stays under the purge SQL's overflow guard, so no accepted value can make `purge_expired` fail.
"""

import pytest

import clinical.data_access as da
from clinical.tests.test_phase_7_commit4_retention import (  # noqa: F401  (fixtures)
    conn,
    dao,
    org_a,
    retention,
    session_a,
)


def _policy_rows(conn, org_id):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("SELECT retention_days, retention_days_minor FROM retention_policies WHERE org_id = %s", (org_id,))
        return cur.fetchall()


@pytest.mark.parametrize("days", [2147483647, 36_501, 3_650_000, 10**12])
def test_an_absurd_adult_value_is_refused_and_stores_nothing(dao, conn, session_a, days):
    with pytest.raises(ValueError, match="between"):
        dao.set_retention_policy(session_a, "vcf", days)
    assert _policy_rows(conn, session_a.org_id) == []


@pytest.mark.parametrize("days", [2147483647, 36_501])
def test_an_absurd_minor_value_is_refused_and_stores_nothing(dao, conn, session_a, days):
    with pytest.raises(ValueError, match="between"):
        dao.set_retention_policy(session_a, "vcf", 3650, retention_days_minor=days)
    assert _policy_rows(conn, session_a.org_id) == []


@pytest.mark.parametrize("bad", ["30", 30.5, True, None, [30]])
def test_a_non_number_is_a_value_error_not_a_type_error(dao, session_a, bad):
    with pytest.raises(ValueError):
        dao.set_retention_policy(session_a, "vcf", bad)


@pytest.mark.parametrize("days", [0, -1, -2147483648])
def test_non_positive_values_keep_their_refusal(dao, session_a, days):
    with pytest.raises(ValueError, match="positive"):
        dao.set_retention_policy(session_a, "vcf", days)


@pytest.mark.parametrize("adult,minor", [(1, None), (30, 60), (1825, 3650), (36_500, 36_500)])
def test_values_inside_the_range_are_stored_exactly_as_before(dao, conn, session_a, adult, minor):
    dao.set_retention_policy(session_a, "vcf", adult, minor)
    conn.commit()
    assert _policy_rows(conn, session_a.org_id) == [(adult, minor)]


def test_the_default_range_sits_far_below_the_purge_overflow_guard():
    assert 1 <= da.RETENTION_POLICY_MIN_DAYS <= da.RETENTION_POLICY_MAX_DAYS < da.RETENTION_PURGE_OVERFLOW_GUARD_DAYS
    assert (
        da.RETENTION_PURGE_OVERFLOW_GUARD_DAYS == 3_650_000
    )  # the number every purge statement in retention.py caps at


def test_the_purge_sql_still_uses_the_same_guard_number():
    import pathlib

    text = (pathlib.Path(da.__file__).parent / "retention.py").read_text(encoding="utf-8")
    assert text.count("LEAST(") >= 4 and f"{da.RETENTION_PURGE_OVERFLOW_GUARD_DAYS}) * INTERVAL" in text


def test_the_bounds_are_configurable_by_the_deployment_and_a_bad_override_is_ignored(monkeypatch):
    read = da._retention_bound_from_env
    monkeypatch.setenv("CLINICAL_X", "1825")
    assert read("CLINICAL_X", 1) == 1825
    for bad in ("0", "-5", "99999999999", "3650001", "not a number", "", "  "):
        monkeypatch.setenv("CLINICAL_X", bad)
        assert read("CLINICAL_X", 36_500) == 36_500, bad
    monkeypatch.delenv("CLINICAL_X")
    assert read("CLINICAL_X", 7) == 7
    monkeypatch.setenv("CLINICAL_X", "3650000")
    assert read("CLINICAL_X", 7) == 3_650_000  # the guard itself is the largest override accepted


def test_a_configured_floor_is_enforced(dao, session_a, monkeypatch):
    monkeypatch.setattr(da, "RETENTION_POLICY_MIN_DAYS", 1825)
    with pytest.raises(ValueError, match="between 1825"):
        dao.set_retention_policy(session_a, "vcf", 30)
    dao.set_retention_policy(session_a, "vcf", 1825)


def test_the_role_gate_still_answers_first(dao, org_a, session_a):
    from clinical.data_access import AuthorizationError

    dao.create_user(org_a, "plain@retention.example", "a sufficiently long password")
    plain = dao.login("plain@retention.example", org_a, "a sufficiently long password")
    with pytest.raises(AuthorizationError):
        dao.set_retention_policy(plain, "vcf", 2147483647)
