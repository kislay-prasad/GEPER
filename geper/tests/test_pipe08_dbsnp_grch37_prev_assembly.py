"""
PIPE-08: dbSNP rsID attribution on GRCh37 through `chrpos_prev_assm`, behind the default-OFF flag
`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` (`config.DbSNPConfig`).

BEFORE: dbSNP's esummary `spdi` is on GRCh38, so `DbSNPClient._variant_match` compared a GRCh37 query position with a GRCh38
SPDI position and never matched (0 of 22 GRCh37 queries on the fixtures); every GRCh37 run reported `position_only` with no rsID.

AFTER (flag ON and a GRCh37 run only): the SPDI alleles are placed at the GRCh37 position dbSNP publishes in `chrpos_prev_assm`
and compared in bare form with the query. Every other combination (flag OFF, GRCh38, unspecified or unrecognised build) is the
previous behaviour, unchanged.

Fixtures: `fixtures/dbsnp_grch37/captured_records.json`, public dbSNP esummary records, Ensembl GRCh37 mappings and Ensembl variant
recoder VCF-style queries for ten well-known rsIDs (captured read-only 2026-11-28, SHA-256 per response inside the file). Ten
records are evidence for the rule on those records only, not that no GRCh37 variant is mis-attributed.
"""

import dataclasses
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
GEPER_DIR = os.path.dirname(HERE)
sys.path.insert(0, GEPER_DIR)

from config import CONFIG, DbSNPConfig  # noqa: E402
from database import dbsnp_client  # noqa: E402
from database.dbsnp_client import DbSNPClient, DbSNPMatchStatus  # noqa: E402
from pipeline.vcf_parser import Variant  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "dbsnp_grch37", "captured_records.json")

# The one fixture record neither rule attributes on EITHER build: BRCA1 c.5266dup, a duplication inside a G-run written right-aligned
# by the capture source. A pre-existing comparator limit, not introduced and not claimed to be fixed by PIPE-08.
KNOWN_HOMOPOLYMER_LIMIT = "rs80357906"

GRCH37_SPELLINGS = ("GRCh37", "grch37", "hg19", "b37", "GRCh_37", "hg-19")
UNMATCHED_BUILDS = (None, "", "GRCh38", "hg38", "b38", "hg18", "GRCh36", "T2T-CHM13", "GRCh37.p13", "garbage")


def _load():
    with open(FIXTURE, encoding="utf-8") as handle:
        return json.load(handle)["records"]


RECORDS = _load()


def _variant(text, variant_id="."):
    chrom, pos, ref, alt = text.split("-", 3)
    return Variant(chrom=chrom, pos=int(pos), variant_id=variant_id, ref=ref, alt=alt, qual=None, filter_status=None)


def _queries(record, build):
    """The authentic VCF-style queries Ensembl's variant recoder gave for this rsID on `build` (LRG records are not genomic)."""
    return [_variant(s) for s in record["variant_recoder"][build]["vcf_strings"] if not s.startswith("LRG")]


def _entry(record, **overrides):
    entry = dict(record["dbsnp_esummary_subset"])
    entry["uid"] = str(entry["snp_id"])
    entry.update(overrides)
    return entry


def _config(flag):
    return dataclasses.replace(CONFIG, dbsnp=DbSNPConfig(GRCH37_PREV_ASSEMBLY_MATCH=flag))


class _FlagMixin:
    """Run a block with the flag forced ON or OFF on the config the client reads (the real CONFIG is frozen)."""

    def flag(self, value):
        patcher = mock.patch.object(dbsnp_client, "CONFIG", _config(value))
        patcher.start()
        self.addCleanup(patcher.stop)

    def setUp(self):
        # The "could not check" INFO line is once per process; make each test start from a clean state.
        patcher = mock.patch.object(dbsnp_client, "_PREV_ASSEMBLY_SKIP_LOGGED", False)
        patcher.start()
        self.addCleanup(patcher.stop)


def _match_all(flag, build_of_queries, assembly):
    """{rsid: [match result per query]} for every fixture record, with the flag forced to `flag`."""
    out = {}
    with mock.patch.object(dbsnp_client, "CONFIG", _config(flag)):
        for rec in RECORDS:
            entry = _entry(rec)
            out[rec["rsid"]] = [DbSNPClient._variant_match(entry, v, assembly) for v in _queries(rec, build_of_queries)]
    return out


def _count_true(results):
    return sum(1 for rs in results.values() for r in rs if r is True)


def _count(results):
    return sum(len(rs) for rs in results.values())


class TestFlagDefault(unittest.TestCase):
    @unittest.skipIf(
        os.environ.get("GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH"), "the environment explicitly sets the flag in this run"
    )
    def test_the_flag_is_off_by_default(self):
        self.assertIs(CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH, False)
        self.assertIs(DbSNPConfig().GRCH37_PREV_ASSEMBLY_MATCH, False)

    def test_the_environment_variable_controls_it_in_a_fresh_interpreter(self):
        def read(value):
            env = {k: v for k, v in os.environ.items() if k != "GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH"}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            if value is not None:
                env["GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH"] = value
            done = subprocess.run(
                [sys.executable, "-c", "from config import CONFIG; print(CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH)"],
                cwd=GEPER_DIR,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            return done.stdout.strip()

        self.assertEqual(read(None), "False")
        self.assertEqual(read(""), "False")
        self.assertEqual(read("0"), "False")
        self.assertEqual(read("1"), "True")
        self.assertEqual(read("true"), "True")


class TestPositiveControls(_FlagMixin, unittest.TestCase):
    """Flag ON + GRCh37: every attributable GRCh37 query is attributed; the known homopolymer limit stays unattributed."""

    def setUp(self):
        super().setUp()
        self.flag(True)

    def test_every_attributable_grch37_query_is_attributed(self):
        for rec in RECORDS:
            entry = _entry(rec)
            queries = _queries(rec, "GRCh37")
            self.assertTrue(queries, f"{rec['rsid']}: no GRCh37 queries captured (the check would be vacuous)")
            for query in queries:
                with self.subTest(rsid=rec["rsid"], query=f"{query.chrom}-{query.pos}-{query.ref}-{query.alt}"):
                    result = DbSNPClient._variant_match(entry, query, "GRCh37")
                    if rec["rsid"] == KNOWN_HOMOPOLYMER_LIMIT:
                        self.assertIs(result, False)
                    else:
                        self.assertIs(result, True)

    def test_totals_match_the_measurement_in_the_proposal(self):
        results = _match_all(True, "GRCh37", "GRCh37")
        self.assertEqual((_count_true(results), _count(results)), (21, 22))

    def test_the_known_homopolymer_limit_is_unattributed_on_both_builds_and_both_flag_states(self):
        rec = next(r for r in RECORDS if r["rsid"] == KNOWN_HOMOPOLYMER_LIMIT)
        entry = _entry(rec)
        for flag in (True, False):
            with mock.patch.object(dbsnp_client, "CONFIG", _config(flag)):
                for query in _queries(rec, "GRCh38"):
                    self.assertIsNot(DbSNPClient._variant_match(entry, query, "GRCh38"), True)
        for query in _queries(rec, "GRCh37"):
            self.assertIsNot(DbSNPClient._variant_match(entry, query, "GRCh37"), True)

    def test_every_grch37_spelling_the_search_field_recognises_uses_the_rule(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        for spelling in GRCH37_SPELLINGS:
            self.assertEqual(DbSNPClient._position_field(spelling), "POSITION_GRCH37")
            for query in _queries(rec, "GRCh37"):
                with self.subTest(spelling=spelling):
                    self.assertIs(DbSNPClient._variant_match(_entry(rec), query, spelling), True)

    def test_a_multiallelic_rsid_attributes_each_of_its_alleles_and_no_other(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs28934578")  # TP53 C>A / C>G / C>T
        entry = _entry(rec)
        pos = 7578406
        for alt in "AGT":
            self.assertIs(DbSNPClient._variant_match(entry, _variant(f"17-{pos}-C-{alt}"), "GRCh37"), True)
        # C>AA is not an allele of the rsID
        self.assertIs(DbSNPClient._variant_match(entry, _variant(f"17-{pos}-C-AA"), "GRCh37"), False)


class TestNegativeControls(_FlagMixin, unittest.TestCase):
    """With flag ON + GRCh37 the rule must REFUSE a wrong allele, a wrong position, a GRCh38 query, and an unreadable record."""

    def setUp(self):
        super().setUp()
        self.flag(True)

    @staticmethod
    def _wrong_alt(query, entry):
        known_alts = {p.split(":", 3)[3].upper() for p in str(entry["spdi"]).split(",") if p.count(":") >= 3}
        if len(query.ref) == 1 and len(query.alt) == 1:
            unused = next((b for b in "ACGT" if b != query.ref.upper() and b not in known_alts), None)
            wrong = unused if unused else query.alt + "A"
        else:
            wrong = query.alt + "A"
        return dataclasses.replace(query, alt=wrong)

    def test_wrong_alt_allele_is_refused(self):
        for rec in RECORDS:
            entry = _entry(rec)
            for query in _queries(rec, "GRCh37"):
                with self.subTest(rsid=rec["rsid"], query=query.alt):
                    self.assertIsNot(DbSNPClient._variant_match(entry, self._wrong_alt(query, entry), "GRCh37"), True)

    def test_wrong_ref_allele_is_refused(self):
        for rec in RECORDS:
            entry = _entry(rec)
            for query in _queries(rec, "GRCh37"):
                if len(query.ref) != 1 or len(query.alt) != 1:
                    continue
                other_ref = next(b for b in "ACGT" if b != query.ref.upper() and b != query.alt.upper())
                with self.subTest(rsid=rec["rsid"]):
                    wrong = dataclasses.replace(query, ref=other_ref)
                    self.assertIsNot(DbSNPClient._variant_match(entry, wrong, "GRCh37"), True)

    def test_position_off_by_one_either_way_is_refused(self):
        for rec in RECORDS:
            entry = _entry(rec)
            for query in _queries(rec, "GRCh37"):
                for delta in (-1, 1):
                    with self.subTest(rsid=rec["rsid"], delta=delta):
                        moved = dataclasses.replace(query, pos=query.pos + delta)
                        self.assertIsNot(DbSNPClient._variant_match(entry, moved, "GRCh37"), True)

    def test_a_grch38_query_against_the_grch37_rule_is_refused(self):
        for rec in RECORDS:
            entry = _entry(rec)
            for query in _queries(rec, "GRCh38"):
                with self.subTest(rsid=rec["rsid"], pos=query.pos):
                    self.assertIsNot(DbSNPClient._variant_match(entry, query, "GRCh37"), True)

    def test_a_missing_chrpos_prev_assm_is_could_not_check_not_a_guess(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        entry = _entry(rec)
        del entry["chrpos_prev_assm"]
        for query in _queries(rec, "GRCh37"):
            self.assertIsNone(DbSNPClient._variant_match(entry, query, "GRCh37"))
        # ... and the GRCh38 reading of the very same entry is untouched by the rule
        self.assertIs(DbSNPClient._variant_match(entry, _queries(rec, "GRCh38")[0], "GRCh38"), True)

    def test_a_malformed_chrpos_prev_assm_is_could_not_check_not_a_guess(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        query = _queries(rec, "GRCh37")[0]
        for bad in (
            None,
            "",
            "   ",
            "11",
            "11:",
            ":5248232",
            "11:abc",
            "11:-5",
            "11:0",
            "11:5248232:1",
            "11:5.2",
            5248232,
            [],
            "11:٥",
        ):
            with self.subTest(value=repr(bad)):
                entry = _entry(rec, chrpos_prev_assm=bad)
                self.assertIsNone(DbSNPClient._variant_match(entry, query, "GRCh37"))

    def test_a_missing_or_unparseable_spdi_is_could_not_check(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        query = _queries(rec, "GRCh37")[0]
        for bad in (None, "", "not-an-spdi"):
            with self.subTest(spdi=repr(bad)):
                self.assertIsNone(DbSNPClient._variant_match(_entry(rec, spdi=bad), query, "GRCh37"))

    def test_the_skip_is_logged_once_at_info(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        query = _queries(rec, "GRCh37")[0]
        entry = _entry(rec, chrpos_prev_assm=None)
        with mock.patch.object(dbsnp_client.logger, "info") as info:
            for _ in range(3):
                DbSNPClient._variant_match(entry, query, "GRCh37")
        self.assertEqual(info.call_count, 1)
        self.assertIn("could not check", info.call_args[0][0])

    def test_a_missing_value_with_the_flag_off_or_on_grch38_is_not_reinterpreted(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        entry = _entry(rec, chrpos_prev_assm=None)
        query = _queries(rec, "GRCh38")[0]
        self.assertIs(DbSNPClient._variant_match(entry, query, "GRCh38"), True)  # flag ON, GRCh38: today's rule
        with mock.patch.object(dbsnp_client, "CONFIG", _config(False)):
            self.assertIs(DbSNPClient._variant_match(entry, query, "GRCh38"), True)
            self.assertIs(DbSNPClient._variant_match(entry, _queries(rec, "GRCh37")[0], "GRCh37"), False)


class TestBehaviourUnchangedOutsideFlagOnGrch37(_FlagMixin, unittest.TestCase):
    def test_grch38_is_identical_with_the_flag_on_and_off(self):
        for assembly in ("GRCh38", "hg38", "b38"):
            off = _match_all(False, "GRCh38", assembly)
            on = _match_all(True, "GRCh38", assembly)
            self.assertEqual(on, off, assembly)
            self.assertEqual((_count_true(on), _count(on)), (21, 22), assembly)

    def test_grch37_with_the_flag_off_is_todays_behaviour_zero_attributed(self):
        for assembly in GRCH37_SPELLINGS:
            results = _match_all(False, "GRCh37", assembly)
            self.assertEqual((_count_true(results), _count(results)), (0, 22), assembly)

    def test_grch37_with_the_flag_off_equals_the_rule_with_no_assembly_at_all(self):
        # `_variant_match(entry, variant)` (the pre-PIPE-08 call shape) and the flag-OFF GRCh37 call are the same function result.
        with mock.patch.object(dbsnp_client, "CONFIG", _config(False)):
            for rec in RECORDS:
                entry = _entry(rec)
                for query in _queries(rec, "GRCh37"):
                    self.assertEqual(
                        DbSNPClient._variant_match(entry, query, "GRCh37"), DbSNPClient._variant_match(entry, query)
                    )

    def test_unspecified_or_unrecognised_assembly_equals_todays_behaviour_with_the_flag_on(self):
        for assembly in UNMATCHED_BUILDS:
            for build in ("GRCh37", "GRCh38"):
                with self.subTest(assembly=assembly, queries=build):
                    self.assertEqual(_match_all(True, build, assembly), _match_all(False, build, assembly))

    def test_the_old_two_argument_call_shape_still_works(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        with mock.patch.object(dbsnp_client, "CONFIG", _config(True)):
            self.assertIs(DbSNPClient._variant_match(_entry(rec), _queries(rec, "GRCh38")[0]), True)


def _esummary_payload(entry):
    uid = entry["uid"]
    return {"result": {"uids": [uid], uid: entry}}


class TestLookupVariantEndToEnd(_FlagMixin, unittest.TestCase):
    """`lookup_variant` with the network layer mocked from the fixtures: rsid / found / match_status flip ONLY with flag ON + GRCh37."""

    def _lookup(self, rec, query, assembly, flag, entry=None):
        entry = entry or _entry(rec)
        detail = {"rsid": rec["rsid"], "genes": None, "dbsnp_build": "157"}
        with (
            mock.patch.object(dbsnp_client, "CONFIG", _config(flag)),
            mock.patch.object(DbSNPClient, "_esearch", return_value=[entry["uid"]]) as esearch,
            mock.patch.object(DbSNPClient, "_request_json", return_value=_esummary_payload(entry)) as request,
            mock.patch.object(DbSNPClient, "_fetch_variation_detail", return_value=detail),
        ):
            result = DbSNPClient().lookup_variant(query, assembly=assembly)
        return result, esearch, request

    def test_only_flag_on_with_grch37_attributes_the_rsid(self):
        for rec in RECORDS:
            if rec["rsid"] == KNOWN_HOMOPOLYMER_LIMIT:
                continue
            for query in _queries(rec, "GRCh37"):
                for flag in (False, True):
                    for assembly in ("GRCh37", "hg19", "GRCh38", None, "hg18"):
                        with self.subTest(rsid=rec["rsid"], flag=flag, assembly=assembly):
                            result, _, _ = self._lookup(rec, query, assembly, flag)
                            if flag and assembly in ("GRCh37", "hg19"):
                                self.assertEqual(result["rsid"], rec["rsid"])
                                self.assertTrue(result["found"])
                                self.assertEqual(result["match_status"], DbSNPMatchStatus.MATCHED.value)
                                self.assertEqual(result["matched_record_count"], 1)
                                self.assertEqual(
                                    result["primary_record"]["chrpos_prev_assm"],
                                    rec["dbsnp_esummary_subset"]["chrpos_prev_assm"],
                                )
                                self.assertEqual(result["detail"]["dbsnp_build"], "157")
                            else:
                                self.assertIsNone(result["rsid"])
                                self.assertFalse(result["found"])
                                self.assertEqual(result["match_status"], DbSNPMatchStatus.POSITION_ONLY.value)
                                self.assertIsNone(result["detail"])
                                self.assertEqual(result["matched_record_count"], 0)

    def test_the_grch37_search_field_and_assembly_reach_the_rule(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs429358")
        query = _queries(rec, "GRCh37")[0]
        result, esearch, _ = self._lookup(rec, query, "GRCh37", True)
        self.assertIn("[POSITION_GRCH37]", esearch.call_args[0][0])
        self.assertEqual(result["match_status"], "matched")

    def test_grch38_results_are_identical_with_the_flag_on_and_off(self):
        for rec in RECORDS:
            for query in _queries(rec, "GRCh38"):
                with self.subTest(rsid=rec["rsid"], pos=query.pos):
                    off, _, _ = self._lookup(rec, query, "GRCh38", False)
                    on, _, _ = self._lookup(rec, query, "GRCh38", True)
                    self.assertEqual(on, off)
                    self.assertNotIn("chrpos_prev_assm", on["records"][0])

    def test_with_the_flag_off_the_candidate_records_carry_no_new_field(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        for assembly in ("GRCh37", "GRCh38", None):
            result, _, _ = self._lookup(rec, _queries(rec, "GRCh37")[0], assembly, False)
            self.assertEqual(
                sorted(result["records"][0]),
                ["clinical_significance", "genes", "rsid", "spdi", "uid", "variant_match"],
            )

    def test_missing_prev_assembly_field_on_grch37_is_position_only_with_a_none_candidate(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs334")
        entry = _entry(rec)
        del entry["chrpos_prev_assm"]
        result, _, _ = self._lookup(rec, _queries(rec, "GRCh37")[0], "GRCh37", True, entry=entry)
        self.assertEqual(result["match_status"], DbSNPMatchStatus.POSITION_ONLY.value)
        self.assertIsNone(result["rsid"])
        self.assertIsNone(result["records"][0]["variant_match"])

    def test_the_vcf_id_shortcut_is_unchanged_by_the_flag(self):
        query = _variant("11-5248232-T-A", variant_id="rs334")
        results = []
        for flag in (False, True):
            with (
                mock.patch.object(dbsnp_client, "CONFIG", _config(flag)),
                mock.patch.object(DbSNPClient, "_esearch") as esearch,
                mock.patch.object(DbSNPClient, "_fetch_variation_detail", return_value=None),
            ):
                results.append(DbSNPClient().lookup_variant(query, assembly="GRCh37"))
                esearch.assert_not_called()
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["source"], "vcf_id_column")
        self.assertIsNone(results[0]["primary_record"]["variant_match"])


class TestTheOrchestratorStagePassesTheRunsAssemblyToTheClient(_FlagMixin, unittest.TestCase):
    """The integration point the unit tests above do not reach (found while verifying PIPE-08): `GeperPipeline._run_dbsnp_stage`
    must hand the run's resolved build to `DbSNPClient.lookup_variant`. If it stopped, a GRCh37 run would silently search the
    GRCh38 field and use the GRCh38 match rule again whatever the flag says, and no other test would notice."""

    @staticmethod
    def _stage_result(rec, assembly, flag):
        from types import SimpleNamespace

        from pipeline.orchestrator import GeperPipeline

        pipeline = GeperPipeline.__new__(GeperPipeline)
        pipeline.enable_profiling = False
        pipeline.sequence_context_gen = SimpleNamespace(assembly=assembly)
        pipeline.dbsnp_client = DbSNPClient()
        entry = _entry(rec)
        detail = {"rsid": rec["rsid"], "genes": None, "dbsnp_build": "157"}
        with (
            mock.patch.object(dbsnp_client, "CONFIG", _config(flag)),
            mock.patch.object(DbSNPClient, "_esearch", return_value=[entry["uid"]]) as esearch,
            mock.patch.object(DbSNPClient, "_request_json", return_value=_esummary_payload(entry)),
            mock.patch.object(DbSNPClient, "_fetch_variation_detail", return_value=detail),
        ):
            result = pipeline._run_dbsnp_stage(_queries(rec, "GRCh37")[0], [])
        return result, esearch

    def test_the_stage_hands_the_run_assembly_to_lookup_variant(self):
        from types import SimpleNamespace

        from pipeline.orchestrator import GeperPipeline

        for assembly in ("GRCh37", "GRCh38"):
            with self.subTest(assembly=assembly):
                pipeline = GeperPipeline.__new__(GeperPipeline)
                pipeline.enable_profiling = False
                pipeline.sequence_context_gen = SimpleNamespace(assembly=assembly)
                pipeline.dbsnp_client = mock.MagicMock()
                pipeline._run_dbsnp_stage(_variant("11-5248232-T-A"), [])
                self.assertEqual(pipeline.dbsnp_client.lookup_variant.call_args.kwargs, {"assembly": assembly})

    def test_a_grch37_run_with_the_flag_on_attributes_the_rsid_through_the_stage_and_with_it_off_does_not(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs429358")
        on, esearch_on = self._stage_result(rec, "GRCh37", True)
        off, esearch_off = self._stage_result(rec, "GRCh37", False)
        self.assertEqual((on["rsid"], on["match_status"]), (rec["rsid"], "matched"))
        self.assertEqual((off["rsid"], off["match_status"]), (None, "position_only"))
        for esearch in (esearch_on, esearch_off):
            self.assertIn("[POSITION_GRCH37]", esearch.call_args[0][0])

    def test_a_grch38_run_is_unchanged_by_the_flag_through_the_stage(self):
        rec = next(r for r in RECORDS if r["rsid"] == "rs429358")
        on, _ = self._stage_result(rec, "GRCh38", True)
        off, _ = self._stage_result(rec, "GRCh38", False)
        self.assertEqual(on, off)
        self.assertIsNone(on["rsid"])  # a GRCh37 query evaluated as GRCh38 does not match, flag or no flag


if __name__ == "__main__":
    unittest.main()
