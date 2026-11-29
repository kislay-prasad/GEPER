"""PIPE-12 closure (W4): AlphaMissense catalogue pins carry SHA-256 + size, and cache REUSE re-verifies the BYTES (not a sidecar).

Verification worker V4 (2026-11-28, docs/review/PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md section 5.3) wrote a 50-byte file of its own
next to a provenance sidecar claiming the pinned MD5; `_ensure_local_catalogue` returned the path ("Found existing cached AlphaMissense
catalogue"). The sidecar is a note GEPER wrote at download time, not evidence about the file. This module is the regression for that
finding, plus the equality of the in-code pins with the manifest, a fresh-download check and the same checks on the real pins' shape.

The real 643 MB files are not used here: a synthetic pin (generation, MD5, SHA-256, size of a small stand-in) is substituted through the
same code path, which is the point of routing reuse through `integrity.verify_file`.
"""

import base64
import hashlib
import json
import types

import pytest

from models import alphamissense
from pipeline.models import checkpoint_integrity as integrity

GOOD = b"chrom\tpos\tref\talt\tgenome\tuniprot\ttranscript\tprotein_variant\tam_pathogenicity\tam_class\n" * 20
EVIL = b"x" * len(GOOD)  # same size, different bytes


def _synthetic(monkeypatch, tmp_path, build="hg38"):
    sha = hashlib.sha256(GOOD).hexdigest()
    md5_raw = hashlib.md5(GOOD).digest()
    pin = {
        "generation": "1691073413649109",
        "md5": base64.b64encode(md5_raw).decode(),
        "sha256": sha,
        "size_bytes": len(GOOD),
    }
    monkeypatch.setitem(alphamissense._CATALOGUE_PINS, build, pin)
    manifest = {
        "schema_version": 1,
        "artifacts": {alphamissense.catalogue_artifact_id(build): {"sha256": sha, "size_bytes": len(GOOD)}},
        "bundles": {},
        "not_yet_pinned": {},
    }
    monkeypatch.setattr(integrity, "load_default_manifest", lambda: manifest)
    monkeypatch.setattr(
        alphamissense,
        "CONFIG",
        types.SimpleNamespace(
            CACHE_DIR=str(tmp_path), alphamissense=types.SimpleNamespace(CACHE_SUBDIR="am", AUTO_DOWNLOAD=True)
        ),
    )
    monkeypatch.delenv("GEPER_ALPHAMISSENSE_HG38_URL", raising=False)
    monkeypatch.delenv("GEPER_ALPHAMISSENSE_HG19_URL", raising=False)
    alphamissense._RESOLVED_LOCAL_PATH.clear()
    alphamissense._REFUSED_CATALOGUES.clear()
    return pin


def _seed(tmp_path, data, build="hg38", sidecar_md5_hex=None):
    path = tmp_path / "am" / f"AlphaMissense_{build}.tsv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    (tmp_path / "am" / f"AlphaMissense_{build}.tsv.gz.tbi").write_bytes(b"index")
    if sidecar_md5_hex is not None:
        path.with_name(path.name + ".provenance.json").write_text(
            json.dumps(
                {"url": "https://example.invalid", "content_hash": sidecar_md5_hex, "hash_algorithm": "gcs-etag-md5"}
            )
        )
    return path


def _resolve(build="hg38"):
    return alphamissense._ensure_local_catalogue(
        f"https://storage.googleapis.com/dm_alphamissense/AlphaMissense_{build}.tsv.gz", build, "tabix"
    )


# ------------------------------------------------------------------------------------------------------ the V4 regression


def test_a_substituted_file_next_to_a_sidecar_that_claims_the_pinned_md5_is_refused(monkeypatch, tmp_path):
    pin = _synthetic(monkeypatch, tmp_path)
    pinned_md5_hex = base64.b64decode(pin["md5"]).hex()
    _seed(tmp_path, EVIL, sidecar_md5_hex=pinned_md5_hex)  # the bytes are not the pinned bytes; the sidecar lies
    with pytest.raises(alphamissense.ModelInferenceError, match="does not match the pinned content"):
        _resolve()
    assert "hg38" not in alphamissense._RESOLVED_LOCAL_PATH


def test_a_50_byte_file_with_a_matching_sidecar_is_refused_by_size(monkeypatch, tmp_path):
    pin = _synthetic(monkeypatch, tmp_path)
    _seed(tmp_path, b"A" * 50, sidecar_md5_hex=base64.b64decode(pin["md5"]).hex())
    with pytest.raises(alphamissense.ModelInferenceError, match="pinned size"):
        _resolve()


def test_one_flipped_byte_in_the_cached_catalogue_is_refused_with_no_sidecar_at_all(monkeypatch, tmp_path):
    _synthetic(monkeypatch, tmp_path)
    tampered = bytearray(GOOD)
    tampered[10] ^= 0x01
    path = _seed(tmp_path, bytes(tampered))
    with pytest.raises(alphamissense.ModelInferenceError, match="does not match"):
        _resolve()
    assert path.exists()  # refused, never silently deleted


def test_the_pristine_cached_file_is_accepted_even_without_a_sidecar(monkeypatch, tmp_path):
    _synthetic(monkeypatch, tmp_path)
    path = _seed(tmp_path, GOOD)  # no sidecar: the bytes are the evidence now
    assert _resolve() == str(path)
    assert alphamissense._RESOLVED_LOCAL_PATH["hg38"] == str(path)


def test_the_check_runs_on_the_bytes_once_per_process_and_a_refusal_is_not_rehashed(monkeypatch, tmp_path):
    _synthetic(monkeypatch, tmp_path)
    _seed(tmp_path, EVIL)
    calls = []
    real = integrity.verify_file
    monkeypatch.setattr(integrity, "verify_file", lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(3):
        with pytest.raises(alphamissense.ModelInferenceError):
            _resolve()
    assert len(calls) == 1, "a refused catalogue must be hashed once per process, not once per variant"


def test_a_deployer_override_url_is_outside_the_pin_by_design(monkeypatch, tmp_path):
    _synthetic(monkeypatch, tmp_path)
    monkeypatch.setenv("GEPER_ALPHAMISSENSE_HG38_URL", "https://mirror.example/AlphaMissense_hg38.tsv.gz")
    path = _seed(tmp_path, EVIL)
    assert _resolve() == str(path)  # explicit deployer choice (documented): not verified, exactly as before W4


# ------------------------------------------------------------------------------------------------------ fresh download


class _Response:
    def __init__(self, data, md5_header):
        self._data = data
        self.headers = {"Content-Length": str(len(data)), "x-goog-hash": f"md5={md5_header}", "ETag": '"abc"'}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size=1):
        yield self._data


def test_a_download_whose_header_md5_matches_but_whose_bytes_do_not_is_refused_and_deleted(monkeypatch, tmp_path):
    pin = _synthetic(monkeypatch, tmp_path)
    monkeypatch.setattr(
        alphamissense.requests, "get", lambda *a, **k: _Response(EVIL, pin["md5"])
    )  # header claims the pinned MD5
    monkeypatch.setattr(alphamissense, "_run_tabix_index", lambda *a, **k: None)
    with pytest.raises(alphamissense.ModelInferenceError, match="pinned SHA-256/size"):
        _resolve()
    final = tmp_path / "am" / "AlphaMissense_hg38.tsv.gz"
    assert not final.exists() and not (final.with_name(final.name + ".part")).exists()


def test_a_download_with_the_pinned_bytes_is_accepted_and_requested_at_the_pinned_generation(monkeypatch, tmp_path):
    pin = _synthetic(monkeypatch, tmp_path)
    urls = []
    monkeypatch.setattr(
        alphamissense.requests, "get", lambda url, *a, **k: urls.append(url) or _Response(GOOD, pin["md5"])
    )
    monkeypatch.setattr(alphamissense, "_run_tabix_index", lambda *a, **k: None)
    resolved = _resolve()
    assert resolved.endswith("AlphaMissense_hg38.tsv.gz")
    assert urls and f"generation={pin['generation']}" in urls[0]


# ------------------------------------------------------------------------------------------------------ the shipped pins


@pytest.mark.parametrize("build", ["hg38", "hg19"])
def test_the_in_code_pins_equal_the_manifest_entries_digest_for_digest(build):
    pin = alphamissense._CATALOGUE_PINS[build]
    entry = integrity.require_pinned(alphamissense.catalogue_artifact_id(build))
    assert entry["sha256"] == pin["sha256"] and entry["size_bytes"] == pin["size_bytes"]
    assert (
        entry["md5"] == base64.b64decode(pin["md5"]).hex()
    )  # the host's MD5 (base64 in code, hex in the manifest) is the same digest
    reference = entry["provenance"]["pinned_reference"]
    assert reference["identifier_kind"] == "gcs_object_generation" and reference["identifier"] == pin["generation"]
    assert f"generation={pin['generation']}" in entry["source_url"]
    # second host: the same files are served by Zenodo record 10813168 with identical md5, size and (W4's stream) SHA-256
    assert reference["evidence_class"] == "independently_cross_checked"
    second = entry["provenance"]["second_host_crosscheck"]
    assert second["value"] == pin["sha256"] and "zenodo.org/api/records/10813168/" in second["source"]


def test_the_independently_stated_live_values_equal_the_pins():
    """Independent statement of what the GCS JSON API returned on 2026-11-29 and what two full streamed downloads gave (W4)."""
    live = {
        "hg38": (
            "1691073413649109",
            642961469,
            "n9Fnc18Wobh9pus+TCX8tQ==",
            "9fd167735f16a1b87da6eb3e4c25fcb5",
            "0516cfd71c0767ac8f9c469252d429000e94e02c008b6e3a46d4b4646fcd3475",
        ),
        "hg19": (
            "1691073495414540",
            622293310,
            "PxT7oIxgsJqQoq4Ut4AuTA==",
            "3f14fba08c60b09a90a2ae14b7802e4c",
            "4404a16553e3c878d671b35b1fbd6a7ceb39a9adb2e779e34c22a0d57f366569",
        ),
    }
    for build, (generation, size, md5_b64, md5_hex, sha256) in live.items():
        pin = alphamissense._CATALOGUE_PINS[build]
        assert (pin["generation"], pin["size_bytes"], pin["md5"], pin["sha256"]) == (generation, size, md5_b64, sha256)
        assert base64.b64decode(md5_b64).hex() == md5_hex
