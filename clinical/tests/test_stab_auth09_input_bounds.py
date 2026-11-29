"""
AUTH-09 (the cases the audit reproduced): over-long / empty / NUL patient names and out-of-range list parameters are answered 400
AFTER the role gate (a caller without the role still gets 403 first), never a stored 2 MB name and never a 500.
"""

from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    STAFF_COOKIE,
    _staff_cookie,
    client,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    world,
)


def _cookie(client, world, who="orderer_email"):
    a = world["a"]
    return {STAFF_COOKIE: _staff_cookie(client, a["org_id"], a[who])}


def _register(client, cookies, name):
    return client.post("/clinic/patients", json={"name": name, "dob": "1990-01-01", "sex": "F"}, cookies=cookies)


def test_a_normal_name_still_registers(client, world):
    assert _register(client, _cookie(client, world), "Ada Lovelace").status_code == 201


def test_a_huge_name_an_empty_name_and_a_nul_name_are_400_and_nothing_is_stored(client, world, conn):
    cookies = _cookie(client, world)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM patients")
        before = cur.fetchone()[0]
    conn.commit()
    for bad in ("x" * 2_000_000, "", "   ", "ab\x00cd"):
        response = _register(client, cookies, bad)
        assert response.status_code == 400, (len(bad), response.status_code)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM patients")
        assert cur.fetchone()[0] == before
        cur.execute("SELECT coalesce(max(length(details::text)), 0) FROM audit_log")
        assert cur.fetchone()[0] < 100_000, "the huge value must not have reached the append-only audit log"
    conn.commit()


def test_the_failed_attempt_with_a_nul_byte_still_leaves_its_own_audit_row(client, world, conn):
    """BEFORE: the NUL byte made PostgreSQL refuse the audit JSON, so the failed attempt left NO audit row at all."""
    cookies = _cookie(client, world)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM audit_log WHERE action = 'patient_created' AND outcome <> 'success'")
        before = cur.fetchone()[0]
    conn.commit()
    assert _register(client, cookies, "ab\x00cd").status_code == 400
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*), bool_and(details::text NOT LIKE '%%u0000%%') FROM audit_log WHERE action = 'patient_created' AND outcome <> 'success'"
        )
        count, clean = cur.fetchone()
    conn.commit()
    assert count == before + 1 and clean


def test_the_role_gate_still_answers_first(client, world):
    """A caller without the Orderer role gets the same 403 for a bad body as for a good one."""
    cookies = _cookie(client, world, "auditor_email")
    assert (
        _register(client, cookies, "x" * 2_000_000).status_code == _register(client, cookies, "Ada").status_code == 403
    )


def test_out_of_range_paging_and_search_parameters_are_400_not_500(client, world):
    cookies = _cookie(client, world, "orderer_email")
    for query in (
        "/clinic/patients?offset=9223372036854775808",
        "/clinic/patients?q=%00ab",
        "/clinic/orders?created_from=9999-12-31&created_to=9999-12-31",
    ):
        response = client.get(query, cookies=cookies)
        assert response.status_code == 400, (query, response.status_code, response.text)


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
