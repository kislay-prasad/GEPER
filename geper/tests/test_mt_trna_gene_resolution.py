"""
Regression: m.3243A>G (MT:3243 A>G, MELAS) sits in MT-TL1, a Mt_tRNA gene.

Root cause (found in the combined E2E run): the self-provisioned Ensembl GTF cache holds protein-coding genes only,
and `LocalDatasetEnsemblProvider.genes_overlapping` answered `[]` for MT:3243 -- which `resolve_gene_symbol_detail`
treats as an authoritative "no gene overlaps this position", so the live Ensembl lookup never ran and no gene,
transcript or ClinGen evidence was resolved. On the mitochondrial contig a clean local miss is not authoritative
(24 of 37 mt genes are tRNA/rRNA), so it must fall through to the live answer.

The live fixture below is the verbatim Ensembl REST `overlap/region/human/MT:3243-3243?feature=gene` response
(GRCh38, retrieved during this task).
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from pipeline.clingen.utils import GeneResolutionStatus, resolve_gene_symbol_detail
from pipeline.ensembl.provider import LocalDatasetEnsemblProvider

_LIVE_MT_TL1_FEATURES = [
    {
        "biotype": "Mt_tRNA",
        "description": "mitochondrially encoded tRNA-Leu (UUA/G) 1 [Source:HGNC Symbol;Acc:HGNC:7490]",
        "feature_type": "gene",
        "seq_region_name": "MT",
        "end": 3304,
        "external_name": "MT-TL1",
        "version": 1,
        "gene_id": "ENSG00000209082",
        "strand": 1,
        "assembly_name": "GRCh38",
        "canonical_transcript": "ENST00000386347.1",
        "logic_name": "mt_genbank_import_homo_sapiens",
        "id": "ENSG00000209082",
        "start": 3230,
        "source": "insdc",
    }
]

_MT_ND1_ROW = {
    "gene_symbol": "MT-ND1",
    "chrom": "MT",
    "gene_start": 3307,
    "gene_end": 4262,
    "strand": 1,
    "transcript": None,
}


class TestMtTrnaGeneResolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls._path = tempfile.mkstemp(suffix=".jsonl")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(_MT_ND1_ROW) + "\n")

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls._path)

    def _provider(self):
        return LocalDatasetEnsemblProvider(local_file_path=self._path, auto_fetch=False)

    def test_local_cache_is_not_authoritative_for_a_mt_trna_position(self):
        self.assertIsNone(self._provider().genes_overlapping("MT", 3243))
        self.assertIsNone(self._provider().genes_overlapping("chrM", 3243))

    def test_local_cache_still_answers_inside_a_protein_coding_mt_gene(self):
        matches = self._provider().genes_overlapping("MT", 3500)
        self.assertEqual({m["external_name"] for m in matches}, {"MT-ND1"})

    def test_nuclear_clean_miss_stays_authoritatively_empty(self):
        self.assertEqual(self._provider().genes_overlapping("19", 1), [])

    def test_m3243a_g_resolves_to_mt_tl1_via_live_fallback(self):
        provider = self._provider()
        fake_response = mock.Mock()
        fake_response.json.return_value = _LIVE_MT_TL1_FEATURES
        fake_response.raise_for_status.return_value = None
        with (
            mock.patch("pipeline.clingen.utils.genes_overlapping", provider.genes_overlapping),
            mock.patch("pipeline.clingen.utils.requests.get", return_value=fake_response) as fake_get,
            mock.patch("pipeline.clingen.utils.HEALTH.is_offline", return_value=False),
        ):
            result = resolve_gene_symbol_detail("MT", 3243, "GRCh38")
        self.assertIn("/MT:3243-3243", fake_get.call_args[0][0])
        self.assertEqual(result.status, GeneResolutionStatus.RESOLVED)
        self.assertEqual(result.gene_symbol, "MT-TL1")
        self.assertIn("non-protein-coding", result.reason)
        self.assertNotIn("Exactly one protein-coding", result.reason)

    def test_live_outage_is_failed_not_a_silent_gene_less_locus(self):
        provider = self._provider()
        with (
            mock.patch("pipeline.clingen.utils.genes_overlapping", provider.genes_overlapping),
            mock.patch("pipeline.clingen.utils._fetch_overlapping_genes", return_value=None),
        ):
            result = resolve_gene_symbol_detail("MT", 3243, "GRCh38")
        self.assertEqual(result.status, GeneResolutionStatus.FAILED)


if __name__ == "__main__":
    unittest.main()
