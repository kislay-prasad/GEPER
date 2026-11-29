"""OPS-N02: the HPO gene-to-phenotype file is fetched over TLS only."""

from unittest import mock

from config import CONFIG
from pipeline.hpo import bootstrap


def test_the_default_download_url_is_https():
    assert CONFIG.hpo.DOWNLOAD_URL.startswith("https://")


def test_a_plain_http_url_is_refused_without_any_request(tmp_path):
    with mock.patch.object(bootstrap.requests, "get") as get:
        assert bootstrap._download("http://example.org/genes_to_phenotype.txt", str(tmp_path / "x.txt")) is False
    get.assert_not_called()
    assert not (tmp_path / "x.txt").exists()


def test_an_https_url_is_still_fetched_and_cached_atomically(tmp_path):
    response = mock.Mock(text="a\tb\n1\t2\n", status_code=200, headers={"Last-Modified": "x", "ETag": "y"})
    response.raise_for_status = mock.Mock()
    with mock.patch.object(bootstrap.requests, "get", return_value=response) as get:
        assert bootstrap._download("https://example.org/g.txt", str(tmp_path / "x.txt")) is True
    get.assert_called_once()
    assert (tmp_path / "x.txt").read_text() == "a\tb\n1\t2\n"


# ── OPS-N02 (hashing): the cache is re-verified against the SHA-256 recorded at fetch time ──


def _fetched(tmp_path, body="a\tb\n1\t2\n"):
    response = mock.Mock(text=body, status_code=200, headers={"Last-Modified": "x", "ETag": "y"})
    response.raise_for_status = mock.Mock()
    dest = tmp_path / "x.txt"
    with mock.patch.object(bootstrap.requests, "get", return_value=response):
        assert bootstrap._download("https://example.org/g.txt", str(dest)) is True
    return dest


def test_the_sidecar_records_the_sha256_of_what_was_fetched(tmp_path):
    import hashlib
    import json

    dest = _fetched(tmp_path)
    sidecar = json.loads((tmp_path / "x.txt.provenance.json").read_text())
    assert sidecar["hash_algorithm"] == "sha256"
    assert sidecar["content_hash"] == hashlib.sha256(dest.read_bytes()).hexdigest()


def test_an_untouched_cache_verifies_and_a_tampered_one_does_not(tmp_path):
    dest = _fetched(tmp_path)
    assert bootstrap._cache_matches_its_recorded_hash(str(dest)) is True
    assert bootstrap._is_fresh(str(dest)) is True
    dest.write_text("a\tb\n1\tEVIL\n")  # same length, different bytes, still 'fresh' by mtime
    assert bootstrap._cache_matches_its_recorded_hash(str(dest)) is False
    assert bootstrap._is_fresh(str(dest)) is False


def test_a_cache_with_no_sidecar_is_accepted_as_before(tmp_path):
    dest = tmp_path / "hand.txt"
    dest.write_text("a\tb\n")
    assert bootstrap._cache_matches_its_recorded_hash(str(dest)) is True


def test_a_tampered_cache_is_not_used_even_as_the_stale_fallback(tmp_path, monkeypatch):
    dest = _fetched(tmp_path)
    dest.write_text("tampered\n")
    monkeypatch.setattr(bootstrap, "_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(bootstrap, "_CACHE_FILENAME", "x.txt")
    monkeypatch.setattr(bootstrap, "_download", lambda url, path: False)  # the refresh fails
    assert bootstrap.ensure_genes_to_phenotype_file() is None
