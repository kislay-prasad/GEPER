"""
PIPE-08b (sibling of PIPE-06): the 1000 Genomes SAS stage's rsID RESOLUTION is a coordinate lookup and must be sent to the Ensembl
host of the sample's build.

BEFORE: `_resolve_rsid` always used the configured default host (GRCh38). Measured live, read-only, on 22 verified GRCh37 queries
(ten well-known rsIDs; fixtures and method in docs/review/pipe08_fixtures/): 0 resolved to the right rsID, 21 to none, and 1 to a
WRONG rsID (TP53 17-7577121-G-A, rs121913343, came back as rs1246790916), whose population frequencies would then be reported for
a different variant. The rsID -> frequency call is keyed by rsID and is not rerouted.

The C3 GRCh37 harness switches this stage off (`GEPER_ENABLE_1000GENOMES_SAS=false`), so nothing protected is touched or affected.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from annotation import thousand_genomes_sas as m  # noqa: E402
from config import CONFIG  # noqa: E402

# the shape `/overlap/region` returns (see test_thousand_genomes_sas.py), one matching candidate
_PAYLOAD = [{"source": "dbSNP", "start": 41276044, "end": 41276044, "alleles": ["A", "G"], "id": "rs-test"}]


def _called(assembly, *, via_query=False):
    seen = []

    def fake_get(url, params):
        seen.append(url)
        return _PAYLOAD if "/overlap/region/" in url else {}

    with (
        mock.patch.object(m, "_get", side_effect=fake_get),
        mock.patch.object(m, "_fetch_population_frequencies", return_value={"SAS": 0.01}),
    ):
        if via_query:
            variant = mock.Mock(chrom="17", pos=41276044, ref="A", alt="G")
            m.ThousandGenomesSASLookup().query_variant(variant, assembly=assembly)
        else:
            m._resolve_rsid("17", 41276044, "A", "G", assembly=assembly)
    return [u for u in seen if "/overlap/region/" in u][0]


class TestTheHostFollowsTheBuild(unittest.TestCase):
    def test_grch37_spellings_go_to_the_grch37_host(self):
        for spelling in ("GRCh37", "hg19", "b37", "GRCh37.p13"):
            self.assertTrue(_called(spelling).startswith("https://grch37.rest.ensembl.org/overlap/region/"), spelling)

    def test_grch38_and_unspecified_keep_the_configured_default_host(self):
        for spelling in ("GRCh38", "hg38", "b38", None, "T2T-CHM13"):
            self.assertTrue(
                _called(spelling).startswith(CONFIG.api.ENSEMBL_REST_BASE.rstrip("/") + "/overlap/region/"), spelling
            )

    def test_the_stage_passes_the_runs_assembly_through(self):
        self.assertTrue(_called("GRCh37", via_query=True).startswith("https://grch37.rest.ensembl.org/"))
        self.assertTrue(_called("GRCh38", via_query=True).startswith(CONFIG.api.ENSEMBL_REST_BASE.rstrip("/")))

    def test_the_coordinate_and_region_are_unchanged(self):
        self.assertTrue(_called("GRCh37").endswith("/overlap/region/human/17:41276044-41276044"))

    def test_the_rsid_to_frequency_call_is_not_rerouted(self):
        seen = []
        with mock.patch.object(m, "_get", side_effect=lambda url, params: seen.append(url) or {}):
            try:
                m._fetch_population_frequencies("rs699", "G")
            except Exception:  # noqa: BLE001 - only the URL it asked for matters here
                pass
        self.assertTrue(seen and all(u.startswith(CONFIG.api.ENSEMBL_REST_BASE.rstrip("/")) for u in seen), seen)


if __name__ == "__main__":
    unittest.main()
