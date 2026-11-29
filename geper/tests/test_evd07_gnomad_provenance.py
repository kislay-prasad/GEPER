"""
EVD-07: gnomAD provenance describes what actually served the lookup.

THE DEFECT. `_capture_stage_provenance` recorded `VERSION_KNOWN` with the static GraphQL `datasetId` for EVERY
non-skipped gnomAD result: an error, an answer served by a locally-provisioned VCF (whose release GEPER cannot know) and a
cache replay all claimed "gnomad_r4". A report could therefore name a release the data never came from, and a local file's
identity was never recorded.

THE FIX under test (`GeperPipeline._capture_gnomad_provenance`): an error is UNKNOWN; a GraphQL answer is VERSION_KNOWN with
the dataset id; a local-VCF answer is TIMESTAMP_ONLY with a file identity stamp and no claimed release or hash; a cache replay
is TIMESTAMP_ONLY; a hg19/b37 spelling still resolves the right dataset id; the per-source counts are carried in the notes.

No network, no database.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from config import CONFIG
from pipeline.orchestrator import GeperPipeline
from pipeline.provenance import RunProvenanceCollector, VersionStatus, local_file_stamp


def _fake_self(assembly: str = "GRCh38"):
    return SimpleNamespace(
        provenance=RunProvenanceCollector(),
        sequence_context_gen=SimpleNamespace(assembly=assembly),
        ai_only=False,
    )


@pytest.fixture
def set_local_vcf():
    """GnomadConfig is a frozen dataclass: bypass the freeze for one test and always restore the original value."""
    original = CONFIG.gnomad.GRCH38_LOCAL_VCF

    def _set(path: str) -> None:
        object.__setattr__(CONFIG.gnomad, "GRCH38_LOCAL_VCF", path)

    yield _set
    object.__setattr__(CONFIG.gnomad, "GRCH38_LOCAL_VCF", original)


def _capture(fake_self, gnomad_result):
    GeperPipeline._capture_stage_provenance(
        fake_self,
        clinvar_result=None,
        dbsnp_result=None,
        gnomad_result=gnomad_result,
        uniprot_result=None,
        interpro_result=None,
        alphafold_result=None,
        functional_evidence_result=None,
    )
    return fake_self.provenance.get("gnomAD")


class TestWhatServedTheLookupIsWhatIsRecorded:
    def test_a_graphql_answer_is_version_known(self):
        record = _capture(_fake_self(), {"found": True, "skipped": False, "source": "graphql"})
        assert record.status is VersionStatus.VERSION_KNOWN
        assert record.version == "gnomad_r4"

    @pytest.mark.parametrize("spelling", ["hg19", "b37", "GRCh37", "grch37"])
    def test_a_grch37_spelling_still_resolves_the_dataset_id(self, spelling):
        record = _capture(_fake_self(spelling), {"found": True, "skipped": False, "source": "graphql"})
        assert record.status is VersionStatus.VERSION_KNOWN
        assert record.version == "gnomad_r2_1"

    def test_a_failed_query_is_unknown_and_never_names_a_release(self):
        record = _capture(_fake_self(), {"found": False, "skipped": False, "source": "graphql", "error": "HTTP 503"})
        assert record.status is VersionStatus.UNKNOWN
        assert record.version is None
        assert "HTTP 503" in record.notes

    def test_a_local_vcf_answer_never_claims_the_graphql_release(self, tmp_path, set_local_vcf):
        vcf = tmp_path / "gnomad.sites.vcf.bgz"
        vcf.write_bytes(b"x" * 123)
        (tmp_path / "gnomad.sites.vcf.bgz.tbi").write_bytes(b"i" * 7)
        set_local_vcf(str(vcf))
        record = _capture(_fake_self(), {"found": True, "skipped": False, "source": "local_index"})
        assert record.status is VersionStatus.TIMESTAMP_ONLY
        assert record.version is None and record.content_hash is None
        assert record.endpoint == str(vcf)
        assert "123 bytes" in record.notes and "7 bytes" in record.notes
        assert "No release version or content hash" in record.notes

    def test_a_cache_replay_does_not_claim_a_release(self):
        record = _capture(_fake_self(), {"found": True, "skipped": False, "source": "cache"})
        assert record.status is VersionStatus.TIMESTAMP_ONLY
        assert record.version is None
        assert "not recorded" in record.notes

    def test_a_result_without_a_source_does_not_claim_a_release(self):
        record = _capture(_fake_self(), {"found": True, "skipped": False})
        assert record.status is VersionStatus.TIMESTAMP_ONLY
        assert record.version is None

    def test_a_skipped_result_records_nothing(self):
        record = _capture(_fake_self(), {"skipped": True, "found": False})
        assert record.status is VersionStatus.NOT_CONSULTED

    def test_a_later_failure_does_not_downgrade_a_known_release(self):
        fake = _fake_self()
        _capture(fake, {"found": True, "skipped": False, "source": "graphql"})
        record = _capture(fake, {"found": False, "skipped": False, "source": "graphql", "error": "timeout"})
        assert record.status is VersionStatus.VERSION_KNOWN  # the collector's existing "never downgrade" rule

    def test_a_mixed_run_says_so_in_the_notes(self, tmp_path, set_local_vcf):
        vcf = tmp_path / "g.vcf.bgz"
        vcf.write_bytes(b"x")
        set_local_vcf(str(vcf))
        fake = _fake_self()
        _capture(fake, {"found": True, "skipped": False, "source": "local_index"})
        _capture(fake, {"found": True, "skipped": False, "source": "local_index"})
        record = _capture(fake, {"found": True, "skipped": False, "source": "graphql"})
        assert record.status is VersionStatus.VERSION_KNOWN
        assert "graphql=1" in record.notes and "local_index=2" in record.notes


class TestLocalFileStamp:
    def test_unconfigured_missing_and_present_paths_never_raise(self, tmp_path):
        assert "no local file path" in local_file_stamp(None)
        assert "could not be inspected" in local_file_stamp(str(tmp_path / "missing.vcf.bgz"))
        present = tmp_path / "f.vcf.bgz"
        present.write_bytes(b"abc")
        stamp = local_file_stamp(str(present))
        assert "3 bytes" in stamp and "modified" in stamp and "index" not in stamp

    def test_the_stamp_is_not_a_hash(self, tmp_path):
        present = tmp_path / "f.vcf.bgz"
        present.write_bytes(b"abc")
        assert "sha256" not in local_file_stamp(str(present)).lower()
        assert os.path.getsize(present) == 3
