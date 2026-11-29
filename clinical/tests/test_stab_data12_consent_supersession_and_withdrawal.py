"""
DATA-12: consent supersession and withdrawal can no longer lose history.

BEFORE (reproduced by the audit): `record_consent(patient B, supersedes_id=<patient A's consent>)` returned success and recorded a
consent that replaced nothing; two consents superseding the same old one overwrote `superseded_by` (the first successor was lost);
simultaneous withdrawals overwrote `withdrawn_at`/`withdrawn_by` (the first withdrawal time was lost).
FOUNDER DECISION (DATA-12): a supersedes pointer that names nothing of this patient/organisation is a 404. NOT changed: the consent scope vocabulary (a clinical ruling) -- only its length/NUL bounds (AUTH-09).
"""

import datetime
import threading
import uuid

import pytest

from clinical.data_access import NotFoundError
from clinical.tests.test_w162_registration_and_consent import (  # noqa: F401  (fixtures)
    clinical_dsn,
    conn,
    dao,
    world,
)


def _row(conn, consent_id):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT superseded_by, withdrawn_at, withdrawn_by FROM consents WHERE consent_id = %s", (consent_id,)
        )
        row = cur.fetchone()
    conn.commit()
    return row


def test_a_normal_supersession_still_links_old_to_new(dao, conn, world):
    a = world["a"]
    new = dao.record_consent(a["orderer"], a["patient"], "testing", a["consent"])
    conn.commit()
    assert _row(conn, a["consent"])[0] == new


def test_a_pointer_at_nothing_of_this_patient_is_a_404_and_records_nothing(dao, conn, world):
    """FOUNDER DECISION (DATA-12): unknown, another patient's and another organisation's consent are the SAME refusal."""
    a = world["a"]
    other = dao.create_patient(a["orderer"], "Other Patient", datetime.date(1985, 5, 5), "M")
    other_consent = dao.record_consent(a["orderer"], other, "testing")
    conn.commit()
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM consents WHERE patient_id = %s", (a["patient"],))
        before = cur.fetchone()[0]
    conn.commit()
    for pointer in (other_consent, world["b"]["consent"], uuid.uuid4()):
        with pytest.raises(NotFoundError):
            dao.record_consent(a["orderer"], a["patient"], "testing", pointer)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM consents WHERE patient_id = %s", (a["patient"],))
        assert cur.fetchone()[0] == before, "a refused supersession must not leave a consent behind"
    conn.commit()
    assert _row(conn, other_consent)[0] is None and _row(conn, world["b"]["consent"])[0] is None


def test_a_consent_that_was_already_superseded_cannot_be_superseded_again(dao, conn, world):
    a = world["a"]
    first = dao.record_consent(a["orderer"], a["patient"], "testing", a["consent"])
    conn.commit()
    with pytest.raises(ValueError, match="already been superseded"):
        dao.record_consent(a["orderer"], a["patient"], "testing", a["consent"])
    conn.commit()
    assert _row(conn, a["consent"])[0] == first, "the first successor must not be overwritten"


def test_a_second_withdrawal_is_not_found_and_keeps_the_first_time(dao, conn, world):
    a = world["a"]
    c = dao.record_consent(a["orderer"], a["patient"], "research")
    conn.commit()
    dao.withdraw_consent(a["orderer"], c)
    conn.commit()
    first = _row(conn, c)
    with pytest.raises(NotFoundError):
        dao.withdraw_consent(a["orderer"], c)
    conn.commit()
    assert _row(conn, c) == first


def test_simultaneous_withdrawals_act_once(clinical_dsn, dao, conn, world):
    import psycopg

    from clinical.data_access import BcryptHasher, DataAccess, SystemClock

    a = world["a"]
    c = dao.record_consent(a["orderer"], a["patient"], "research")
    conn.commit()
    results = []

    def go():
        connection = psycopg.connect(clinical_dsn, autocommit=False)
        try:
            other = DataAccess(connection, clock=SystemClock(), password_hasher=BcryptHasher(rounds=4))
            other.withdraw_consent(a["orderer"], c)
            results.append("ok")
        except NotFoundError:
            results.append("refused")
        finally:
            connection.close()

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(results) == ["ok", "refused", "refused", "refused"], results


# pytest fixtures are imported from the module that defines them (the repo-wide idiom); F811 is the idiom, not a defect.
# ruff: noqa: F811
