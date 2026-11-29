"""
Batch 1A regression tests (fix register: EVD-02, EVD-04, EVD-12, EVD-13, EVD-17).

One rule is tested throughout: a lookup that FAILED must never read as a lookup that found nothing. No network,
no PostgreSQL, no model packages: every external call is replaced by a local stand-in.
"""

import unittest
from unittest import mock

from utils.exceptions import ExternalAPIError
from utils.ncbi_eutils import complete_esearch_idlist, validated_esummary_result


class TestValidatedEsummaryResult(unittest.TestCase):
    OK = {"result": {"uids": ["1", "2"], "1": {"title": "a"}, "2": {"title": "b"}}}

    def test_a_complete_answer_is_returned_unchanged(self):
        self.assertIs(validated_esummary_result(self.OK, ["1", "2"], source="t"), self.OK["result"])

    def test_top_level_error_bodies_are_failures(self):
        for body in ({"error": "API rate limit exceeded"}, {"ERROR": "invalid uid"}):
            with self.subTest(body=body), self.assertRaises(ExternalAPIError):
                validated_esummary_result(body, ["1"], source="t")

    def test_missing_or_malformed_result_is_a_failure(self):
        for body in ({}, {"result": None}, {"result": {}}, {"result": {"uids": "x"}}, ["not", "a", "dict"]):
            with self.subTest(body=body), self.assertRaises(ExternalAPIError):
                validated_esummary_result(body, ["1"], source="t")

    def test_a_per_record_error_is_a_failure(self):
        body = {"result": {"uids": ["1"], "1": {"uid": "1", "error": "cannot get document summary"}}}
        with self.assertRaises(ExternalAPIError):
            validated_esummary_result(body, ["1"], source="t")

    def test_fewer_records_than_requested_is_a_failure_not_an_empty_result(self):
        with self.assertRaises(ExternalAPIError) as ctx:
            validated_esummary_result(self.OK, ["1", "2", "3"], source="t")
        self.assertIn("2 of 3", str(ctx.exception))

    def test_messages_name_the_database_and_never_the_record_ids(self):
        with self.assertRaises(ExternalAPIError) as ctx:
            validated_esummary_result({"error": "x"}, ["9999"], source="DbSNPClient", database="dbSNP")
        self.assertIn("dbSNP", str(ctx.exception))
        self.assertNotIn("9999", str(ctx.exception))

    def test_the_clinvar_esearch_messages_are_unchanged_by_the_database_parameter(self):
        with self.assertRaises(ExternalAPIError) as ctx:
            complete_esearch_idlist({"error": "x"}, source="S")
        self.assertEqual(str(ctx.exception), "S: ClinVar search returned an error response (no result set).")
        with self.assertRaises(ExternalAPIError) as ctx:
            complete_esearch_idlist({"error": "x"}, source="S", database="dbSNP")
        self.assertIn("dbSNP search", str(ctx.exception))


class TestGnomadNoProviderIsAFailedLookupNotAbsence(unittest.TestCase):
    """EVD-02."""

    def test_both_providers_declining_gives_an_error_not_not_found(self):
        from pipeline.gnomad.provider import CompositeGnomadProvider

        local, graphql = mock.Mock(name="local"), mock.Mock(name="graphql")
        local.name, graphql.name = "local", "graphql"
        local.query.return_value = None
        graphql.query.return_value = None
        with mock.patch("pipeline.gnomad.provider.CONFIG") as fake_config:
            fake_config.gnomad.OFFLINE_MODE = False
            ann = CompositeGnomadProvider(local_provider=local, graphql_provider=graphql).query(
                "1", 100, "A", "G", "GRCh37"
            )
        self.assertFalse(ann.found)
        self.assertIsNotNone(ann.error)
        self.assertIn("GRCh37", ann.error)

    def test_pm2_is_not_evaluated_for_that_result_and_it_is_not_cached(self):
        from pipeline.acmg_rules import ACMGRuleEngine
        from pipeline.gnomad.lookup import GnomadLookup
        from pipeline.gnomad.provider import CompositeGnomadProvider
        from pipeline.vcf_parser import Variant

        local, graphql = mock.Mock(), mock.Mock()
        local.name, graphql.name = "local", "graphql"
        local.query.return_value = None
        graphql.query.return_value = None
        lookup = GnomadLookup(provider=CompositeGnomadProvider(local_provider=local, graphql_provider=graphql))
        variant = Variant(chrom="1", pos=100, variant_id=".", ref="A", alt="G", qual=None, filter_status=None, info={})
        with mock.patch("pipeline.gnomad.provider.CONFIG") as fake_config:
            fake_config.gnomad.OFFLINE_MODE = False
            result = lookup.query_variant(variant, assembly="GRCh37")
            again = lookup.query_variant(variant, assembly="GRCh37")
        self.assertIsNotNone(result["error"])
        self.assertNotEqual(again.get("source"), "cache")
        self.assertEqual(ACMGRuleEngine._pm2(result).status, "not_evaluated")

    def test_a_genuine_not_found_from_a_provider_that_answered_is_still_absence(self):
        from pipeline.acmg_rules import ACMGRuleEngine
        from pipeline.gnomad.models import GnomadAnnotation

        absent = GnomadAnnotation.not_found("1", 100, "A", "G", "GRCh38", "graphql").to_dict()
        absent["skipped"] = False
        self.assertEqual(ACMGRuleEngine._pm2(absent).status, "triggered")


class TestGeneResolutionFailureIsNotGenelessness(unittest.TestCase):
    """EVD-12."""

    def _variant(self):
        from pipeline.vcf_parser import Variant

        return Variant(
            chrom="19", pos=1177000, variant_id=".", ref="A", alt="G", qual=None, filter_status=None, info={}
        )

    def test_failure_has_its_own_status_error_and_is_not_memoised(self):
        from pipeline.clingen.lookup import ClinGenLookup

        lookup = ClinGenLookup()
        calls = []

        def failing(*a, **k):
            calls.append(1)
            return None

        with (
            mock.patch("pipeline.clingen.utils._fetch_overlapping_genes", failing),
            mock.patch("pipeline.clingen.utils._fetch_overlapping_genes_local", return_value=None),
            mock.patch("pipeline.clingen.utils.CONFIG") as fake_config,
        ):
            fake_config.clingen.OFFLINE_MODE = False
            first = lookup.query_variant(self._variant(), assembly="GRCh38")
            second = lookup.query_variant(self._variant(), assembly="GRCh38")
        self.assertEqual(first["gene_resolution_status"], "failed")
        self.assertIsNotNone(first["error"])
        self.assertEqual(len(calls), 2, "a failed resolution must be retried, not memoised")
        self.assertEqual(second["gene_resolution_status"], "failed")

    def test_a_genuinely_gene_less_position_stays_not_found_with_no_error(self):
        from pipeline.clingen.lookup import ClinGenLookup

        lookup = ClinGenLookup()
        with (
            mock.patch("pipeline.clingen.utils._fetch_overlapping_genes", return_value=[]),
            mock.patch("pipeline.clingen.utils._fetch_overlapping_genes_local", return_value=None),
            mock.patch("pipeline.clingen.utils.CONFIG") as fake_config,
        ):
            fake_config.clingen.OFFLINE_MODE = False
            result = lookup.query_variant(self._variant(), assembly="GRCh38")
        self.assertEqual(result["gene_resolution_status"], "not_found")
        self.assertIsNone(result["error"])


class TestTranscriptWithoutCdsIsNotCached(unittest.TestCase):
    """EVD-13."""

    PAYLOAD = {
        "biotype": "protein_coding",
        "Transcript": [
            {
                "id": "ENST_TEST",
                "biotype": "protein_coding",
                "is_canonical": 1,
                "strand": 1,
                "seq_region_name": "1",
                "start": 100,
                "end": 400,
                "Translation": {"start": 150, "end": 350, "length": 66},
                "Exon": [{"start": 100, "end": 200}, {"start": 300, "end": 400}],
            }
        ],
    }

    class _Resp:
        def __init__(self, status, body=None):
            self.status_code, self._body = status, body

        def raise_for_status(self):
            import requests

            if self.status_code >= 400:
                raise requests.HTTPError(f"{self.status_code}")

        def json(self):
            return self._body

    @staticmethod
    def _config(fake_config):
        fake_config.pvs1.ENABLED = True
        fake_config.pvs1.OFFLINE_MODE = False
        fake_config.pvs1.MAX_RETRIES = 1
        fake_config.pvs1.QUERY_TIMEOUT_SECS = 5
        fake_config.pvs1.RETRY_BACKOFF_SECS = 0
        fake_config.api.ENSEMBL_REST_BASE = "https://rest.ensembl.org"

    def _lookup(self):
        from pipeline.pvs1.cache import TranscriptCache
        from pipeline.pvs1.lookup import TranscriptLookup

        return TranscriptLookup(cache=TranscriptCache())

    def test_cds_failure_marks_the_result_and_skips_the_cache(self):
        get_calls = []

        def fake_get(url, **kw):
            get_calls.append(url)
            if "/lookup/symbol/" in url:
                return self._Resp(200, self.PAYLOAD)
            return self._Resp(503)

        lookup = self._lookup()
        with (
            mock.patch("pipeline.pvs1.lookup.requests.get", fake_get),
            mock.patch("pipeline.pvs1.lookup.CONFIG") as fake_config,
            mock.patch.object(type(lookup), "_fetch_local", return_value=None),
        ):
            self._config(fake_config)
            first = lookup.query_gene("TESTGENE", build="GRCh37")
            second = lookup.query_gene("TESTGENE", build="GRCh37")
        self.assertTrue(first["found"])
        self.assertTrue(first.get("cds_sequence_missing"))
        self.assertIn("could not be fetched", first["warning"])
        self.assertNotEqual(second.get("source"), "cache")
        self.assertEqual(sum("/lookup/symbol/" in u for u in get_calls), 2)

    def test_a_complete_result_is_still_cached(self):
        def fake_get(url, **kw):
            if "/lookup/symbol/" in url:
                return self._Resp(200, self.PAYLOAD)
            return self._Resp(200, {"seq": "ATG" * 66})

        lookup = self._lookup()
        with (
            mock.patch("pipeline.pvs1.lookup.requests.get", fake_get),
            mock.patch("pipeline.pvs1.lookup.CONFIG") as fake_config,
            mock.patch.object(type(lookup), "_fetch_local", return_value=None),
        ):
            self._config(fake_config)
            first = lookup.query_gene("TESTGENE", build="GRCh37")
            second = lookup.query_gene("TESTGENE", build="GRCh37")
        self.assertFalse(first.get("cds_sequence_missing", False))
        self.assertEqual(second.get("source"), "cache")


class TestNcbiEsummaryFailuresAreFailures(unittest.TestCase):
    """EVD-04 and EVD-17: the three error shapes, in each client that reads esummary."""

    BODIES = {
        "top-level error": {"error": "API rate limit exceeded"},
        "per-record error": {"result": {"uids": ["1"], "1": {"uid": "1", "error": "cannot get document summary"}}},
        "empty result": {"result": {"uids": []}},
    }

    def test_clinvar_client_esummary_batch_raises(self):
        from database.clinvar_client import ClinVarClient

        client = ClinVarClient()
        for name, body in self.BODIES.items():
            with self.subTest(body=name), mock.patch.object(client, "_request_json", return_value=body):
                with self.assertRaises(ExternalAPIError):
                    client._esummary_batch(["1"], None, "GRCh38")

    def test_dbsnp_client_esummary_and_esearch_raise(self):
        from database.dbsnp_client import DbSNPClient

        client = DbSNPClient()
        for name, body in self.BODIES.items():
            with self.subTest(body=name), mock.patch.object(client, "_request_json", return_value=body):
                with self.assertRaises(ExternalAPIError):
                    client._esummary(["1"], mock.Mock())
        with mock.patch.object(client, "_request_json", return_value={"esearchresult": {"ERROR": "bad term"}}):
            with self.assertRaises(ExternalAPIError):
                client._esearch("17[CHR] AND 1[POS]")
        # more matches than returned ids: a truncated candidate list is a failure, not the whole set
        trunc = {"esearchresult": {"count": "30", "idlist": ["1", "2", "3"]}}
        with mock.patch.object(client, "_request_json", return_value=trunc):
            with self.assertRaises(ExternalAPIError):
                client._esearch("17[CHR] AND 1[POS]")

    def test_codon_lookup_failure_is_an_error_result_and_is_not_cached(self):
        from pipeline.pvs1.utils import transcript_context_from_dict
        from pipeline.ps1_pm5.cache import ClinVarCodonCache
        from pipeline.ps1_pm5.lookup import ClinVarCodonLookup

        transcript = transcript_context_from_dict(
            {
                "transcript_id": "ENST_TEST",
                "chrom": "1",
                "strand": 1,
                "exons": [{"start": 100, "end": 400}],
                "cds_genomic_start": 100,
                "cds_genomic_end": 400,
                "protein_length": 100,
            }
        )
        for name, body in self.BODIES.items():
            lookup = ClinVarCodonLookup(cache=ClinVarCodonCache())
            with (
                self.subTest(body=name),
                mock.patch.object(lookup, "_esearch", return_value=["1"]),
                mock.patch.object(lookup, "_request_json", return_value=body),
            ):
                result = lookup.query_codon(transcript, 2, assembly="GRCh38")
                self.assertFalse(result["found"])
                self.assertIsNotNone(result["error"] or result.get("incomplete_reason"))
                self.assertIsNone(lookup.cache.get(f"codon:v{result.get('match_schema')}:GRCh38:ENST_TEST:2"))


if __name__ == "__main__":
    unittest.main()
