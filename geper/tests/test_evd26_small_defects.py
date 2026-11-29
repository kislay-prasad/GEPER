"""
EVD-26: small, independent defects (parts a, b, d, e, f). Part (c), dbSNP rs-ID allele verification, is deliberately NOT
changed here: its `match_status` is consumed by interpretation and confidence scoring, so it needs a clinical ruling.

No network, no database.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path
from unittest import mock

import pytest
import requests

from config import CONFIG
from database.blast_client import _BlastDiskCache
from pipeline.conservation.models import ConservationAnnotation
from pipeline.conservation.provider import CompositeConservationProvider

REPO_ROOT = Path(__file__).resolve().parents[2]


# ── (a) a partial conservation failure is visible, and `error` keeps its meaning ──────────────────────────────────
class _Stub:
    def __init__(self, annotation):
        self._annotation = annotation

    def query(self, chrom, pos, ref, alt, build):
        return self._annotation


def _ann(**kw):
    base = dict(chrom="17", pos=1, ref="A", alt="G", build="GRCh38", source="local_bigwig", found=False)
    base.update(kw)
    return ConservationAnnotation(**base)


class TestPartialConservationFailure:
    def test_one_score_found_and_one_failed_reports_the_failure_without_setting_error(self):
        provider = CompositeConservationProvider(
            {
                "phylop": _Stub(_ann(found=True, phylop_score=2.5)),
                "phastcons": _Stub(_ann(error="HTTP 503")),
            }
        )
        result = provider.query("17", 1, "A", "G", "GRCh38")
        assert result.found is True and result.phylop_score == 2.5
        assert result.error is None  # unchanged: a found result is not an errored result
        assert "phastcons" in result.partial_error and "HTTP 503" in result.partial_error
        assert result.to_dict()["partial_error"] == result.partial_error

    def test_every_score_failing_still_sets_error_and_no_partial_error(self):
        provider = CompositeConservationProvider(
            {"phylop": _Stub(_ann(error="a")), "phastcons": _Stub(_ann(error="b"))}
        )
        result = provider.query("17", 1, "A", "G", "GRCh38")
        assert result.found is False and result.error is not None and result.partial_error is None

    def test_no_failure_leaves_both_none(self):
        provider = CompositeConservationProvider({"phylop": _Stub(_ann(found=True, phylop_score=1.0))})
        result = provider.query("17", 1, "A", "G", "GRCh38")
        assert result.error is None and result.partial_error is None


# ── (b) AlphaMissense provenance uses the same build mapping as the model ─────────────────────────────────────────
class TestAlphaMissenseProvenanceGenomeLabel:
    @pytest.mark.parametrize(
        "assembly,expected",
        [("GRCh37", "hg19"), ("hg19", "hg19"), ("b37", "hg19"), ("GRCh38", "hg38"), (None, "hg38"), ("hg38", "hg38")],
    )
    def test_the_provenance_label_is_the_models_label(self, assembly, expected):
        from models.alphamissense import resolve_genome_label

        assert resolve_genome_label(assembly) == expected

    @pytest.mark.parametrize(
        "assembly,expected", [("hg19", "hg19"), ("b37", "hg19"), ("GRCh37", "hg19"), ("GRCh38", "hg38")]
    )
    def test_the_orchestrator_uses_the_models_label_for_the_catalogue(self, assembly, expected):
        from types import SimpleNamespace

        from pipeline.orchestrator import GeperPipeline

        seen = []
        fake = SimpleNamespace(
            sequence_context_gen=SimpleNamespace(assembly=assembly),
            _capture_bootstrapped_dataset_provenance=lambda source, configured, auto_path: seen.append(
                (source, auto_path)
            ),
        )
        original = CONFIG.alphamissense.ENABLED
        object.__setattr__(
            CONFIG.alphamissense, "ENABLED", True
        )  # frozen dataclass: bypass for this test, restore below
        try:
            with mock.patch(
                "pipeline.orchestrator.alphamissense_catalogue_cache_path", side_effect=lambda label: f"<{label}>"
            ):
                GeperPipeline._capture_bootstrapped_datasets_provenance(fake)
        finally:
            object.__setattr__(CONFIG.alphamissense, "ENABLED", original)
        assert ("AlphaMissense catalogue", f"<{expected}>") in seen


# ── (d) the coverage document's line anchors point at the criteria they name ──────────────────────────────────────
class TestCoverageDocumentAnchors:
    def test_every_cited_line_range_contains_its_criterion(self):
        doc = (REPO_ROOT / "ACMG_CRITERIA_COVERAGE.md").read_text(encoding="utf-8").splitlines()
        source = (REPO_ROOT / "geper" / "pipeline" / "acmg_rules.py").read_text(encoding="utf-8").splitlines()
        checked = 0
        for line in doc:
            row = re.match(r"\| \*\*(P[SMP]\d|B[SPS]\d)\*\* \|.*`acmg_rules\.py:(\d+)-(\d+)`", line)
            if not row:
                continue
            code, first, last = row.group(1), int(row.group(2)), int(row.group(3))
            block = "\n".join(source[first - 1 : last])
            assert code in block, f"{code}: acmg_rules.py:{first}-{last} does not contain it"
            checked += 1
        assert checked == 9

    def test_the_never_integrated_constant_is_where_the_document_says(self):
        doc = (REPO_ROOT / "ACMG_CRITERIA_COVERAGE.md").read_text(encoding="utf-8")
        source = (REPO_ROOT / "geper" / "pipeline" / "acmg_rules.py").read_text(encoding="utf-8").splitlines()
        line = int(re.search(r"`_NEVER_INTEGRATED_ACMG_CODES` \(`acmg_rules\.py:(\d+)`\)", doc).group(1))
        assert source[line - 1].startswith("_NEVER_INTEGRATED_ACMG_CODES")


# ── (e) the PVS1 transcript-lookup error carries no request URL ───────────────────────────────────────────────────
class TestPvs1ErrorIsSanitised:
    def test_a_failed_lookup_returns_a_fixed_sentence_and_logs_the_detail(self):
        from pipeline.pvs1.lookup import TranscriptLookup

        secret_url = "https://rest.ensembl.org/lookup/symbol/homo_sapiens/BRCA1?token=SECRET123"
        with (
            mock.patch(
                "pipeline.pvs1.lookup.requests.get", side_effect=requests.ConnectionError(f"failed: {secret_url}")
            ),
            mock.patch("pipeline.pvs1.lookup.time.sleep"),
            mock.patch("pipeline.pvs1.lookup.logger") as log,
        ):
            result = TranscriptLookup(cache=None)._fetch_live("BRCA1", "GRCh38")
        assert result["found"] is False and result["error"]
        assert "SECRET123" not in result["error"] and "http" not in result["error"]
        assert "BRCA1" in result["error"]
        assert any("SECRET123" in str(call) for call in log.warning.call_args_list)  # the detail is still in the log


# ── (f) a BLAST disk-cache row past its maximum age is a miss ─────────────────────────────────────────────────────
class TestBlastDiskCacheMaxAge:
    def _age_row(self, path, key, seconds):
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE blast_cache SET created_at = ? WHERE cache_key = ?", (time.time() - seconds, key))

    def test_a_row_older_than_the_maximum_age_is_a_miss(self, tmp_path):
        path = str(tmp_path / "b.sqlite")
        cache = _BlastDiskCache(path, max_age_seconds=3600)
        cache.set("k", {"hits": []})
        assert cache.get("k") == {"hits": []}
        self._age_row(path, "k", 7200)
        assert cache.get("k") is None

    def test_a_younger_row_is_still_served(self, tmp_path):
        path = str(tmp_path / "b.sqlite")
        cache = _BlastDiskCache(path, max_age_seconds=3600)
        cache.set("k", {"hits": [1]})
        self._age_row(path, "k", 60)
        assert cache.get("k") == {"hits": [1]}

    @pytest.mark.parametrize("unlimited", [None, 0, -1])
    def test_without_a_maximum_age_nothing_ages_out(self, tmp_path, unlimited):
        path = str(tmp_path / "b.sqlite")
        cache = _BlastDiskCache(path, max_age_seconds=unlimited)
        cache.set("k", {"hits": [2]})
        self._age_row(path, "k", 10 * 365 * 86400)
        assert cache.get("k") == {"hits": [2]}  # the behaviour before the knob existed

    def test_the_default_configuration_ages_rows_out_after_thirty_days(self):
        # PIPE-16 changed this expectation. It used to assert a default of 0 (a persisted result replayed for ever), which was
        # the defect: the knob existed (EVD-26(f)) but its default left the cache unbounded. 0 is still the explicit way to
        # say "never expires" (test_without_a_maximum_age_nothing_ages_out above); only the DEFAULT changed.
        assert CONFIG.api.BLAST_DISK_CACHE_MAX_AGE_DAYS == 30
