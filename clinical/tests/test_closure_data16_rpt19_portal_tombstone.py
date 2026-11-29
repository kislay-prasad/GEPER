# ruff: noqa: F811
"""
Closure sprint, DATA-16 / RPT-19: the portal report readers and tombstoned rows -- RE-AUTHORED TO THE FOUNDER'S DECISION.

WHAT THIS FILE WAS. Last sprint it proved a CAPABILITY, switched OFF by default, because "what a tombstoned report means to the
patient" (register D-13 / E7 / IDN-20, w135 card W135-C4) was an open ruling: with `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS` unset
a tombstoned report still appeared exactly as before, and with it set the four readers skipped it.

WHAT IT IS NOW. The founder has decided (DATA-16 and RPT-19): a withdrawn report is removed from patient access and replaced by a
withdrawal notice, with the internal history left exactly as it was. So the OFF default and the switch are gone, and these rows pin
the decided behaviour for the TOMBSTONE signals (a tombstone on the report, its interpretation, its VCF, or its portal release
events), at the data layer, with the cross-tenant rows kept. The retraction signal, the HTTP routes, the notice, the audit rows and
the preservation proofs are in `test_closure_data16_rpt19_withdrawn_reports.py`.

REPLACED, NOT WEAKENED. "A tombstoned report is still listed everywhere by default" (the OFF behaviour) is now "a tombstoned report
is a bare withdrawal item in the list and the single read, and absent from the trend and the genome list, by default"; "the class
attribute is the plain statement" stays and now also asserts the statement carries no switch.
"""

import pytest

from clinical.data_access import portal_report_is_withdrawn
from clinical.tests.test_w135_patient_report_access import (  # noqa: F401  (fixtures and helpers)
    PASSWORD,
    _pipeline,
    _tombstone,
    clinical_dsn,
    conn,
    dao,
    reset_the_login_throttle,
    vcf,
    world,
)

# The retired switch. It must change NOTHING any more, whatever it is set to.
RETIRED_SWITCH = "CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS"


def _session(dao, org, which="first_email"):
    return dao.patient_login(org[which], org["org_id"], PASSWORD)


def _view(dao, session):
    """Everything the portal report readers return for this patient, as comparable data."""
    listed = dao.list_my_released_reports(session)
    trend = dao.list_my_report_trend(session)
    genome = dao.list_my_genome_analyses(session)
    return {
        "list": sorted(r["report_id"] for r in listed if not portal_report_is_withdrawn(r)),
        "withdrawn": sorted(r["report_id"] for r in listed if portal_report_is_withdrawn(r)),
        "trend": sorted(p["report_id"] for p in trend),
        "genome": sorted(rid for g in genome for rid in g["report_ids"]),
    }


def _single(dao, session, report_id):
    """('report'|'withdrawn'|None, report_id): what the single read answers."""
    from clinical.data_access import NotFoundError

    try:
        item = dao.get_my_released_report(session, report_id)
    except NotFoundError:
        return None
    return ("withdrawn" if portal_report_is_withdrawn(item) else "report"), item["report_id"]


class TestTheDefaultIsTheDecidedBehaviourAndThereIsNoSwitch:
    @pytest.mark.parametrize("value", [None, "", "0", "off", "no", "1", "true", "on"])
    def test_a_tombstoned_report_is_withdrawn_whatever_the_retired_switch_says(
        self, dao, conn, world, vcf, monkeypatch, value
    ):
        if value is None:
            monkeypatch.delenv(RETIRED_SWITCH, raising=False)
        else:
            monkeypatch.setenv(RETIRED_SWITCH, value)
        org = world["a"]
        _, kept = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _, purged = _pipeline(dao, org, org["first_patient"], vcf, "released")
        conn.commit()
        session = _session(dao, org)
        assert _view(dao, session)["list"] == sorted([kept, purged]), (
            "positive control: both stand before the tombstone"
        )
        _tombstone(conn, org["org_id"], purged)
        view = _view(dao, session)
        assert view == {"list": [kept], "withdrawn": [purged], "trend": [kept], "genome": [kept]}, view
        assert _single(dao, session, purged) == ("withdrawn", purged)
        assert _single(dao, session, kept) == ("report", kept)

    def test_the_switch_and_its_helpers_no_longer_exist(self):
        import clinical.data_access as module

        assert not hasattr(module, "portal_hides_tombstoned_reports")
        assert not hasattr(module, "_PortalReleasedReportsSql")
        assert not hasattr(module, "_PORTAL_HIDE_TOMBSTONED_ENV")

    def test_the_shared_statement_is_one_plain_text_and_decides_no_row_by_withdrawal(self):
        from clinical.data_access import DataAccess

        shared = DataAccess._MY_RELEASED_REPORTS_SQL
        assert isinstance(shared, str)
        select_list, separator, row_source = shared.partition("FROM patients p ")
        assert separator
        assert "AS withdrawn_at" in select_list
        # the withdrawal is a projection; which rows come back is decided by release alone
        assert "tombston" not in row_source.lower() and "retract" not in row_source.lower(), row_source


class TestEverySignalWithdraws:
    def test_a_tombstoned_interpretation_a_tombstoned_vcf_or_tombstoned_release_events_each_withdraw_on_their_own(
        self, dao, conn, world, vcf
    ):
        org = world["a"]
        _, by_release = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _, by_interpretation = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _, by_vcf = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _, kept = _pipeline(dao, org, org["first_patient"], vcf, "released")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE org_id = %s LIMIT 1", (org["org_id"],))
            actor = cur.fetchone()[0]
            cur.execute(
                "UPDATE release_events SET tombstoned_at = now(), tombstoned_by = %s WHERE org_id = %s AND report_id = %s",
                (actor, org["org_id"], by_release),
            )
            cur.execute(
                "UPDATE interpretations SET tombstoned_at = now(), tombstoned_by = %s WHERE org_id = %s AND id = "
                "(SELECT interpretation_id FROM reports WHERE org_id = %s AND id = %s)",
                (actor, org["org_id"], org["org_id"], by_interpretation),
            )
            cur.execute(
                "UPDATE vcfs SET tombstoned_at = now(), tombstoned_by = %s WHERE org_id = %s AND id = "
                "(SELECT i.vcf_id FROM reports r JOIN interpretations i ON i.org_id = r.org_id AND i.id = r.interpretation_id "
                "  WHERE r.org_id = %s AND r.id = %s)",
                (actor, org["org_id"], org["org_id"], by_vcf),
            )
        conn.commit()
        view = _view(dao, _session(dao, org))
        assert view["list"] == [kept], view
        assert view["withdrawn"] == sorted([by_release, by_interpretation, by_vcf]), view
        assert view["trend"] == [kept] and view["genome"] == [kept], view

    def test_a_live_portal_release_event_after_a_tombstoned_one_keeps_the_report_standing(self, dao, conn, world, vcf):
        """Only a report with NO live portal delivery record left is withdrawn on that signal: a re-release after the first
        record was tombstoned (the partial unique index allows exactly that) leaves a live one."""
        from clinical.data_access import PORTAL_RELEASE_CONSUMER

        org = world["a"]
        _, report_id = _pipeline(dao, org, org["first_patient"], vcf, "released")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users WHERE org_id = %s LIMIT 1", (org["org_id"],))
            actor = cur.fetchone()[0]
            cur.execute(
                "UPDATE release_events SET tombstoned_at = now(), tombstoned_by = %s WHERE org_id = %s AND report_id = %s",
                (actor, org["org_id"], report_id),
            )
        conn.commit()
        assert _view(dao, _session(dao, org))["withdrawn"] == [report_id], (
            "positive control: no live portal record, withdrawn"
        )
        dao._release_report(org["staff"], report_id, consumer=PORTAL_RELEASE_CONSUMER, actor_id=org["staff"].user_id)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FILTER (WHERE tombstoned_at IS NULL), count(*) FROM release_events "
                "WHERE org_id = %s AND report_id = %s AND consumer = 'patient_portal'",
                (org["org_id"], report_id),
            )
            live, total = cur.fetchone()
        assert (live, total) == (1, 2), "premise: one tombstoned and one live portal delivery record"
        assert _view(dao, _session(dao, org))["list"] == [report_id]


class TestNothingElseIsTouched:
    def test_nothing_changes_for_a_patient_with_no_withdrawn_report(self, dao, conn, world, vcf):
        org = world["a"]
        _, mine = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _pipeline(dao, org, org["second_patient"], vcf, "released")
        conn.commit()
        view = _view(dao, _session(dao, org))
        assert view == {"list": [mine], "withdrawn": [], "trend": [mine], "genome": [mine]}

    def test_the_other_patient_of_the_same_organisation_is_untouched(self, dao, conn, world, vcf):
        org = world["a"]
        _, mine = _pipeline(dao, org, org["first_patient"], vcf, "released")
        _, theirs = _pipeline(dao, org, org["second_patient"], vcf, "released")
        conn.commit()
        _tombstone(conn, org["org_id"], mine)
        first = _view(dao, _session(dao, org))
        assert first["list"] == [] and first["withdrawn"] == [mine], first
        second = _view(dao, _session(dao, org, "second_email"))
        assert second["list"] == [theirs] and second["withdrawn"] == [], (
            "another patient's withdrawal reached this patient"
        )

    def test_a_tombstone_in_one_organisation_does_not_touch_the_other_with_the_same_patient_email(
        self, dao, conn, world, vcf
    ):
        a, b = world["a"], world["b"]
        _, a_report = _pipeline(dao, a, a["first_patient"], vcf, "released")
        _, b_report = _pipeline(dao, b, b["first_patient"], vcf, "released")
        conn.commit()
        _tombstone(conn, a["org_id"], a_report)
        a_view = _view(dao, _session(dao, a))
        assert a_view["list"] == [] and a_view["withdrawn"] == [a_report]
        b_view = _view(dao, _session(dao, b))
        assert b_view == {"list": [b_report], "withdrawn": [], "trend": [b_report], "genome": [b_report]}
        # and the reverse: B's tombstone leaves a live A report alone
        _, a_live = _pipeline(dao, a, a["first_patient"], vcf, "released")
        conn.commit()
        _tombstone(conn, b["org_id"], b_report)
        assert _view(dao, _session(dao, a))["list"] == [a_live]
        assert _view(dao, _session(dao, b))["list"] == []
        # the identical address in the other tenant never sees the foreign report by id either, not even as a notice
        assert _single(dao, _session(dao, b), a_live) is None
        assert _single(dao, _session(dao, a), b_report) is None

    def test_the_statement_still_reads_no_document_and_stays_bound_to_the_session(
        self, dao, conn, world, vcf, monkeypatch
    ):
        org = world["a"]
        _pipeline(dao, org, org["first_patient"], vcf, "released")
        conn.commit()
        seen = []
        real = dao._query

        def spy(sql, params=()):
            seen.append(" ".join(str(sql).split()))
            return real(sql, params)

        monkeypatch.setattr(dao, "_query", spy)
        session = _session(dao, org)
        dao.list_my_released_reports(session)
        dao.list_my_report_trend(session)
        statements = [s for s in seen if "AS withdrawn_at" in s]
        assert statements, "the withdrawal projection never reached the database"
        for sql in statements:
            assert "p.patient_id = %s AND p.org_id = %s" in sql
            assert "i.run_document" not in sql
