"""
DATA-06: a release and a retraction of the same report take turns, so every consumer released to is owed its retraction notice.
(Stabilisation sprint.)

BEFORE (reproduced by the audit): `_release_report` read the report and its retraction with no lock; `retract_report` takes
FOR NO KEY UPDATE on the report row. Release read "approved, not retracted", the retraction ran and committed (its consumer list
did not yet contain this release), and the release then committed: a consumer received the report AFTER the retraction and no
`retraction_notifications` row was ever written for it, so "who still has to be told" silently missed them.

NOW: the release reads the report FOR SHARE, which conflicts with FOR NO KEY UPDATE. DETERMINISTIC ROW: the retraction is paused
inside its transaction after its INSERT (it then holds the report row), the release is started and must be BLOCKED (proved from
pg_stat_activity), the retraction commits, and the release then sees the retraction and records its own notification debt.
"""

# ruff: noqa: F811
import threading
import time

from clinical.data_access import PORTAL_RELEASE_CONSUMER, BcryptHasher, DataAccess
from clinical.tests.test_w156_retraction_reachability import (  # noqa: F401  (fixtures)
    DSN,
    clinical_dsn,
    conn,
    dao,
    reader,
    reset_the_login_throttle,
    vcf,
    world,
)


def _fresh():
    import psycopg

    c = psycopg.connect(DSN, autocommit=False, connect_timeout=10)
    return DataAccess(c, password_hasher=BcryptHasher(rounds=4)), c


def _scalar(sql, params=()):
    import psycopg

    with psycopg.connect(DSN) as c:
        return c.execute(sql, params).fetchone()[0]


def test_a_release_racing_a_retraction_waits_and_then_owes_its_own_notice(world, monkeypatch):
    a = world["a"]
    report = a["approved_report"]
    approver = a["approver"]
    paused, resume = threading.Event(), threading.Event()
    original = DataAccess._record_retraction_notification_debts

    def pause(self, *args, **kwargs):
        if not paused.is_set():
            paused.set()
            assert resume.wait(60)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DataAccess, "_record_retraction_notification_debts", pause)
    results = {}
    release_pid = {}

    def retract():
        d, c = _fresh()
        try:
            results["retract"] = ("ok", d.retract_report(approver, report, "found to be wrong"))
        except Exception as exc:  # noqa: BLE001
            results["retract"] = ("error", exc)
        finally:
            c.close()

    def release():
        d, c = _fresh()
        try:
            release_pid["pid"] = c.execute("SELECT pg_backend_pid()").fetchone()[0]
            c.rollback()
            results["release"] = ("ok", d.release_report(approver, report))
        except Exception as exc:  # noqa: BLE001
            results["release"] = ("error", exc)
        finally:
            c.close()

    t1 = threading.Thread(target=retract)
    t1.start()
    assert paused.wait(30), "the retraction never reached its INSERT"
    t2 = threading.Thread(target=release)
    t2.start()
    deadline = time.time() + 20
    blocked = False
    while time.time() < deadline and not blocked:
        pid = release_pid.get("pid")
        if pid:
            blocked = _scalar("SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s", (pid,)) is True
        time.sleep(0.05)
    assert blocked, "the release was not blocked by the retraction in flight: it reads past an uncommitted retraction"
    resume.set()
    t1.join(60)
    t2.join(60)
    assert results["retract"][0] == "ok", results
    # RPT-13 (founder decision: block future exports) REPLACED ruling E3 here: the release that waited behind the retraction no longer
    # goes through and owes its own notice; it is REFUSED once the retraction commits (the blocking above is unchanged and is the point
    # of this test: it must read the retraction, not past it).
    from clinical.data_access import ReportRetractedError

    assert results["release"][0] == "error" and isinstance(results["release"][1], ReportRetractedError), results
    # nothing was delivered to the portal consumer by the refused release, so no notification debt can be owed for it
    assert (
        _scalar(
            "SELECT count(*) FROM release_events WHERE org_id = %s AND report_id = %s AND consumer = %s",
            (a["org_id"], report, PORTAL_RELEASE_CONSUMER),
        )
        == 0
    ), "a release was recorded for a retracted report"
