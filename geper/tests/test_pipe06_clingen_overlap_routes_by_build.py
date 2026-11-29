"""
PIPE-06: the ClinGen gene-overlap fallback is a COORDINATE lookup and must be sent to the Ensembl host of the sample's build.

BEFORE: `_fetch_overlapping_genes("17", 41276044, "GRCh37")` called https://rest.ensembl.org/overlap/region/... (the GRCh38 host),
so a GRCh37 coordinate was evaluated against GRCh38 gene models; the gene symbol it returned seeds ClinGen, HPO, Orphanet, UniProt
and PP4 inputs. Reproduced with `requests.get` patched before the fix.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import CONFIG  # noqa: E402
from pipeline.clingen import utils  # noqa: E402


def _called_url(build):
    fake = mock.Mock()
    fake.raise_for_status.return_value = None
    fake.json.return_value = []
    with (
        mock.patch.object(utils.requests, "get", return_value=fake) as get,
        mock.patch.object(utils.HEALTH, "is_offline", return_value=False),
    ):
        utils._fetch_overlapping_genes("17", 41276044, build)
    return get.call_args[0][0]


class TestTheHostFollowsTheBuild(unittest.TestCase):
    def test_grch37_goes_to_the_grch37_host(self):
        for spelling in ("GRCh37", "hg19", "b37", "GRCh37.p13"):
            self.assertTrue(
                _called_url(spelling).startswith("https://grch37.rest.ensembl.org/overlap/region/"), spelling
            )

    def test_grch38_goes_to_the_configured_default_host(self):
        for spelling in ("GRCh38", "hg38", "b38"):
            self.assertTrue(
                _called_url(spelling).startswith(CONFIG.api.ENSEMBL_REST_BASE + "/overlap/region/"), spelling
            )

    def test_an_unspecified_build_keeps_the_default_host(self):
        self.assertTrue(_called_url(None).startswith(CONFIG.api.ENSEMBL_REST_BASE))

    def test_the_coordinate_and_species_are_unchanged(self):
        self.assertTrue(_called_url("GRCh37").endswith("/overlap/region/homo_sapiens/17:41276044-41276044"))


if __name__ == "__main__":
    unittest.main()
