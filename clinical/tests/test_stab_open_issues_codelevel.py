# ruff: noqa: F811
"""
Open-register code-level fixes that need no new decision (the register entry for each says what was and was not done).

* DATA-16 / RPT-19 (performance half): the patient-portal REPORT readers no longer load every report's whole `run_document` just to
  discard it; the one reader that needs documents (`list_my_genome_analyses`) fetches them in a second statement that re-binds
  the session's patient and organisation. (The tombstone half of both entries is NOT done: it is an open ruling, E7/IDN-20.)

Real database; fixtures are the consent-characterisation world (a released report for a patient with a portal login).
"""

import pytest

from clinical.tests.test_consent_characterization import (  # noqa: F401  (fixtures)
    PASSWORD,
    _to_state,
    clinical_dsn,
    conn,
    dao,
    reset_the_login_throttle,
    vcf,
    world,
)


def _recording(dao, monkeypatch):
    seen = []
    real = dao._query

    def spy(sql, params=()):
        seen.append(" ".join(str(sql).split()))
        return real(sql, params)

    monkeypatch.setattr(dao, "_query", spy)
    return seen


class TestThePortalReportReadersDoNotLoadTheRunDocument:
    def test_the_shared_statement_no_longer_selects_the_document(self):
        from clinical.data_access import DataAccess

        shared = DataAccess._MY_RELEASED_REPORTS_SQL
        assert "i.run_document" not in shared, "the shared portal statement reads the whole run document again"
        assert "NULL::jsonb AS run_document" in shared

    def test_list_detail_and_trend_read_no_document(self, dao, conn, world, vcf, monkeypatch):
        org = world["a"]
        ctx = _to_state(dao, org, vcf, "released")
        session = dao.patient_login(org["patient_email"], org["org_id"], PASSWORD)
        seen = _recording(dao, monkeypatch)
        listed = dao.list_my_released_reports(session)
        one = dao.get_my_released_report(session, ctx["result"].report_id)
        trend = dao.list_my_report_trend(session)
        assert len(listed) == 1 and one and len(trend) == 1
        assert seen, "nothing was recorded -- the spy is not in the path and this test would pass vacuously"
        assert not [s for s in seen if "run_document" in s and "NULL::jsonb AS run_document" not in s], seen

    def test_the_genome_reader_still_returns_the_stored_document(self, dao, conn, world, vcf, monkeypatch):
        org = world["a"]
        ctx = _to_state(dao, org, vcf, "released")
        session = dao.patient_login(org["patient_email"], org["org_id"], PASSWORD)
        with conn.cursor() as cur:
            cur.execute("SELECT run_document FROM interpretations WHERE id = %s", (ctx["result"].interpretation_id,))
            stored = cur.fetchone()[0]
        seen = _recording(dao, monkeypatch)
        analyses = dao.list_my_genome_analyses(session)
        assert len(analyses) == 1
        assert analyses[0]["run_document"] == stored and stored, "the genome reader lost its document"
        assert analyses[0]["report_ids"] == [ctx["result"].report_id]
        documents = [s for s in seen if s.startswith("SELECT i.id, i.run_document")]
        assert len(documents) == 1
        # the second statement is bound to the session's patient and organisation, not only to ids
        assert "p.patient_id = %s AND p.org_id = %s" in documents[0]

    def test_a_retracted_report_contributes_no_document_and_no_second_read(self, dao, conn, world, vcf, monkeypatch):
        org = world["a"]
        ctx = _to_state(dao, org, vcf, "released")
        dao.retract_report(
            org["staff"], ctx["result"].report_id, "RPT characterisation: retract to prove the read is skipped"
        )
        session = dao.patient_login(org["patient_email"], org["org_id"], PASSWORD)
        seen = _recording(dao, monkeypatch)
        assert dao.list_my_genome_analyses(session) == []
        assert not [s for s in seen if s.startswith("SELECT i.id, i.run_document")]


# ═════════════════════════════════════════════════════════════════════════════
# DATA-10 (overflow half): a huge stored retention value must not break the purge of the other rows
# ═════════════════════════════════════════════════════════════════════════════

import datetime as _dt  # noqa: E402

from clinical.tests.test_phase_7_commit4_retention import (  # noqa: E402,F401  (fixtures)
    NOW,
    _full_chain,
    _release,
    _set_vcf_policy,
    org_a,
    retention,
    session_a,
)


def _store_huge_policy_directly(conn, session, days):
    """DATA-10 (closure): `set_retention_policy` now REFUSES a value outside its sanity range, so the pre-existing huge row this
    class is about (written before the range existed, or by an operator) is stored directly. The purge guard it exercises is
    unchanged."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO retention_policies (org_id, artefact_class, retention_days, created_at, created_by) "
            "VALUES (%s, 'vcf', %s, now(), %s) ON CONFLICT (org_id, artefact_class) DO UPDATE SET retention_days = EXCLUDED.retention_days",
            (session.org_id, days, session.user_id),
        )
    conn.commit()


class TestAHugeRetentionValueDoesNotBreakThePurge:
    HUGE = 2147483647  # INTEGER maximum; a stored row of this size must not break the purge (set_retention_policy now refuses it)

    @pytest.mark.parametrize("artefact_class", ["report", "run_document", "vcf"])
    def test_the_expired_row_is_still_purged_and_the_huge_one_is_left_alone(
        self, dao, conn, session_a, retention, artefact_class
    ):
        dao._create_system_session(session_a.org_id)
        _set_vcf_policy(dao, session_a, 30)
        expired = _full_chain(dao, conn, session_a, suffix="expired")
        _release(conn, session_a, expired["report_id"], NOW - _dt.timedelta(days=31))
        _store_huge_policy_directly(conn, session_a, self.HUGE)
        huge = _full_chain(dao, conn, session_a, suffix="huge")
        _release(conn, session_a, huge["report_id"], NOW - _dt.timedelta(days=31))

        # the unguarded statement raised DatetimeFieldOverflow here, for the whole organisation, whatever the class
        result = retention.purge_expired(session_a.org_id, artefact_class, now=NOW)

        key = {"report": "report_id", "run_document": "interp_id", "vcf": "vcf_id"}[artefact_class]
        assert huge[key] not in result.tombstoned_ids
        if artefact_class == "report":
            assert expired[key] in result.tombstoned_ids

    def test_a_far_future_clock_still_does_not_overflow_with_the_huge_value(self, dao, conn, session_a, retention):
        dao._create_system_session(session_a.org_id)
        _store_huge_policy_directly(conn, session_a, self.HUGE)
        chain = _full_chain(dao, conn, session_a, suffix="far")
        _release(conn, session_a, chain["report_id"], NOW)
        result = retention.purge_expired(session_a.org_id, "report", now=NOW.replace(year=2099))
        assert chain["report_id"] not in result.tombstoned_ids  # 10,000 years is "never" for any practical clock


# ═════════════════════════════════════════════════════════════════════════════
# AUTH-16: a password over bcrypt's 72-byte limit still costs one bcrypt check and is still refused
# ═════════════════════════════════════════════════════════════════════════════


class TestAnOverLongPasswordSpendsTheBcryptWorkAndIsRefused:
    @staticmethod
    def _hasher_and_hash():
        from clinical.data_access import BcryptHasher

        hasher = BcryptHasher(rounds=4)  # the cost is irrelevant to what is checked; 4 keeps the test fast
        return hasher, hasher.hash("correct horse battery staple")

    @staticmethod
    def _count_checks(monkeypatch):
        import bcrypt

        calls = []
        real = bcrypt.checkpw

        def spy(password, hashed):
            calls.append(len(password))
            return real(password, hashed)

        monkeypatch.setattr(bcrypt, "checkpw", spy)
        return calls

    def test_a_correct_password_still_verifies_and_a_wrong_one_does_not(self):
        hasher, hashed = self._hasher_and_hash()
        assert hasher.verify("correct horse battery staple", hashed) is True
        assert hasher.verify("wrong horse battery staple", hashed) is False

    def test_a_password_of_exactly_72_bytes_is_still_checked_normally(self):
        from clinical.data_access import BcryptHasher

        hasher = BcryptHasher(rounds=4)
        password = "p" * 72
        assert hasher.verify(password, hasher.hash(password)) is True

    @pytest.mark.parametrize("length", [73, 100, 5000])
    def test_an_over_long_password_is_refused_and_the_bcrypt_work_is_spent(self, monkeypatch, length):
        hasher, hashed = self._hasher_and_hash()
        calls = self._count_checks(monkeypatch)
        assert hasher.verify("x" * length, hashed) is False
        assert calls == [72], f"expected exactly one bcrypt check of 72 bytes, saw {calls}"

    def test_an_over_long_password_whose_first_72_bytes_are_the_real_password_is_not_accepted(self, monkeypatch):
        from clinical.data_access import BcryptHasher

        hasher = BcryptHasher(rounds=4)
        real_password = "r" * 72
        hashed = hasher.hash(real_password)
        assert hasher.verify(real_password + "extra", hashed) is False  # truncation must never become acceptance

    def test_the_unknown_address_path_spends_the_same_work(self, monkeypatch):
        from clinical.data_access import _DUMMY_HASH, BcryptHasher

        calls = self._count_checks(monkeypatch)
        assert BcryptHasher(rounds=4).verify("y" * 200, _DUMMY_HASH) is False
        assert calls == [72]
