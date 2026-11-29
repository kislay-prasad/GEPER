"""PIPE-12 closure (W4, item 5): every run document records the manifest identity and the verified artefacts that were used.

Where: `report/json_builder.py::JSONResultBuilder._build_document` -> top-level key `artifact_integrity` (built by
`pipeline/models/checkpoint_integrity.py::run_stamp`, fed by every successful `verify_file`).

Hash effect (determined here, not assumed):
  * `content_hash` (report/models.py, versions 1, 2 and 3) is computed from a FIXED list of clinical fields; `artifact_integrity` is not one of
    them, so it changes NO content hash, for any version, on any document, and a document written before the key existed verifies exactly as
    before. Proved below by computing each version with and without the key and with the key altered.
  * the BYTES of a newly written geper_results.json change (a new top-level key), hence the sign-off manifest's `results_json_sha256` for NEW runs
    only. Nothing stored is rewritten.
"""

import hashlib
import json

import pytest

from pipeline.models import checkpoint_integrity as integrity
from report.json_builder import JSONResultBuilder
from report.models import SUPPORTED_CONTENT_HASH_VERSIONS, compute_content_hash


@pytest.fixture(autouse=True)
def _clean_registry():
    integrity.reset_verified_artifacts()
    yield
    integrity.reset_verified_artifacts()


def _manifest_with(tmp_path, artifact_id, data):
    manifest = {
        "schema_version": 1,
        "artifacts": {
            artifact_id: {
                "sha256": hashlib.sha256(data).hexdigest(),
                "size_bytes": len(data),
                "provenance": {
                    "pinned_reference": {
                        "source_url": "https://huggingface.co/org/model/resolve/" + "a" * 40 + "/weights.bin",
                        "identifier_kind": "huggingface_revision",
                        "identifier": "a" * 40,
                        "retrieved_on": "2026-11-29",
                        "verification_method": "synthetic test reference",
                        "evidence_class": "same_origin_checksum",
                    }
                },
            }
        },
        "bundles": {},
        "not_yet_pinned": {},
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return manifest, path


def test_a_run_document_carries_the_manifest_identity_computed_from_the_exact_manifest_bytes():
    document = JSONResultBuilder(input_vcf_path="x.vcf").build()
    stamp = document["artifact_integrity"]
    assert stamp["schema"] == integrity.STAMP_SCHEMA == "geper-artifact-integrity-v1"
    expected = hashlib.sha256(integrity.MANIFEST_PATH.read_bytes()).hexdigest()
    assert stamp["manifest"]["sha256"] == expected
    assert stamp["manifest"]["file"] == "checkpoint_manifest.json"
    assert stamp["manifest"]["schema_version"] == 1
    assert stamp["manifest"]["artifact_count"] == len(integrity.load_default_manifest()["artifacts"])
    assert stamp["manifest"]["not_yet_pinned_count"] == 0
    assert (
        stamp["verified_artifacts"] == [] and stamp["verified_artifact_count"] == 0
    )  # nothing verified yet: said, not omitted
    assert "not publisher authentication" in stamp["scope"]


def test_every_artefact_a_loader_verified_appears_with_the_digest_it_matched_and_survives_a_json_round_trip(tmp_path):
    data = b"pinned bytes"
    artifact_id = "hf:org/model:weights.bin"
    manifest, path = _manifest_with(tmp_path, artifact_id, data)
    weights = tmp_path / "weights.bin"
    weights.write_bytes(data)
    integrity.verify_file(weights, artifact_id, manifest)
    stamp = integrity.run_stamp(path)
    (item,) = stamp["verified_artifacts"]
    assert item["artifact_id"] == artifact_id
    assert item["sha256"] == hashlib.sha256(data).hexdigest() and item["size_bytes"] == len(data)
    assert item["evidence_class"] == "same_origin_checksum"
    assert item["pinned_reference"] == {"identifier_kind": "huggingface_revision", "identifier": "a" * 40}
    assert item["verified_at"].endswith("+00:00")
    assert json.loads(json.dumps(stamp)) == stamp


def test_a_failed_verification_is_not_stamped_as_used(tmp_path):
    data = b"pinned bytes"
    manifest, _ = _manifest_with(tmp_path, "hf:org/model:weights.bin", data)
    weights = tmp_path / "weights.bin"
    weights.write_bytes(b"pinned byteZ")
    with pytest.raises(integrity.CheckpointDigestMismatchError):
        integrity.verify_file(weights, "hf:org/model:weights.bin", manifest)
    assert integrity.run_stamp()["verified_artifacts"] == []


def test_the_written_results_file_contains_the_stamp_and_the_artefacts_verified_by_a_real_loader_call(
    tmp_path, monkeypatch
):
    """End to end through the real `verify_hf_files` and the real `JSONResultBuilder.write`: the file on disk lists the verified file."""
    data = b"x" * 40
    artifact_id = "hf:org/model:config.json"
    manifest, _ = _manifest_with(tmp_path, artifact_id, data)
    snapshot = tmp_path / "cache" / "models--org--model" / "snapshots" / ("b" * 40)
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_bytes(data)
    integrity.verify_hf_files("org/model", "b" * 40, tmp_path / "cache", ["config.json"], manifest)
    out = tmp_path / "geper_results.json"
    JSONResultBuilder(input_vcf_path="x.vcf").write(str(out))
    on_disk = json.loads(out.read_text())
    ids = [a["artifact_id"] for a in on_disk["artifact_integrity"]["verified_artifacts"]]
    assert ids == [artifact_id]
    assert (
        on_disk["artifact_integrity"]["manifest"]["sha256"]
        == hashlib.sha256(integrity.MANIFEST_PATH.read_bytes()).hexdigest()
    )


def test_an_unreadable_manifest_is_recorded_as_an_error_rather_than_stopping_the_run_or_vanishing(tmp_path):
    stamp = integrity.run_stamp(tmp_path / "does_not_exist.json")
    assert stamp["manifest"] is None and "error" in stamp and stamp["verified_artifacts"] == []


@pytest.mark.parametrize("version", SUPPORTED_CONTENT_HASH_VERSIONS)
def test_the_stamp_changes_no_content_hash_for_any_hash_version(version, tmp_path):
    base = {
        "variants": [
            {
                "variant": {"chrom": "17", "pos": 43094464, "ref": "G", "alt": "A", "id": "v1"},
                "clinvar": {
                    "primary_record": {"clinical_significance": "Pathogenic", "review_status": "criteria provided"}
                },
            }
        ],
        "assembly": "GRCh38",
        "patient_meta_sha256": "c" * 64,
    }
    without = compute_content_hash(dict(base), version)
    stamped = dict(base, artifact_integrity=integrity.run_stamp())
    assert compute_content_hash(stamped, version) == without
    altered = dict(
        base, artifact_integrity={"manifest": {"sha256": "0" * 64}, "verified_artifacts": [{"artifact_id": "tampered"}]}
    )
    assert (
        compute_content_hash(altered, version) == without
    )  # not covered: altering it never invalidates an approved report


def test_the_builders_own_document_hashes_the_same_with_and_without_its_stamp():
    document = JSONResultBuilder(input_vcf_path="x.vcf", assembly="GRCh38").build()
    stripped = {k: v for k, v in document.items() if k != "artifact_integrity"}
    for version in SUPPORTED_CONTENT_HASH_VERSIONS:
        assert compute_content_hash(document, version) == compute_content_hash(stripped, version)


def test_the_bytes_of_a_new_results_file_do_change_so_the_effect_on_results_json_sha256_is_for_new_runs_only(tmp_path):
    builder = JSONResultBuilder(input_vcf_path="x.vcf", assembly="GRCh38")
    document = builder.build()
    with_stamp = json.dumps(document, sort_keys=True).encode()
    without = json.dumps({k: v for k, v in document.items() if k != "artifact_integrity"}, sort_keys=True).encode()
    assert hashlib.sha256(with_stamp).hexdigest() != hashlib.sha256(without).hexdigest()
