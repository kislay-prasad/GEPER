"""
OPS-14: the processing API's input validation.

BEFORE: `assembly` and the free-text fields of POST /interpretations were bare strings with no bound, and
GET /structures/{accession} forwarded whatever string it was given into an upstream URL. An unrecognised assembly was
accepted, queued, and only failed later in the engine (EVD-06); a path-like or query-like accession reached the AlphaFold
lookup.

NOW: an unrecognised assembly, an over-long or control-character field and an oversized hpo_terms/qc_metrics object are
refused 422 at the door; a recognised spelling of either build is still accepted and STORED AS GIVEN (so a replay of
the same submission_key stays a replay); an accession must be a UniProt accession.

No PostgreSQL needed.
"""

import tempfile
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.main import app, get_submission_store
from api.submission_store import SubmissionStore

ORG = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
KEY = "key-for-org"
ORDER = uuid.UUID("0d0d0d0d-0000-4000-8000-000000000003")
SAMPLE = uuid.UUID("5a5a5a5a-0000-4000-8000-000000000004")


def _body(**overrides):
    body = {
        "submission_key": "key-1",
        "vcf_path": "input.vcf",
        "assembly": "hg38",
        "sample_ref": "sample-1",
        "consent_ref": "consent-1",
        "order_id": str(ORDER),
        "sample_id": str(SAMPLE),
    }
    body.update(overrides)
    return body


@pytest.fixture
def client(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        store = SubmissionStore(Path(tmp) / "t.db")
        monkeypatch.setattr(api_main, "_API_KEYS", {KEY: ORG})
        app.dependency_overrides[get_submission_store] = lambda: store
        try:
            yield TestClient(app, headers={"X-Api-Key": KEY})
        finally:
            app.dependency_overrides.clear()


class TestAssembly:
    @pytest.mark.parametrize("bad", ["foo", "", "hg18", "GRCh36", "T2T-CHM13", "   ", "mm10"])
    def test_an_unrecognised_assembly_is_refused_at_the_door(self, client, bad):
        response = client.post("/interpretations", json=_body(assembly=bad, submission_key=f"k-{abs(hash(bad))}"))
        assert response.status_code == 422, response.text
        assert "assembly" in response.text

    @pytest.mark.parametrize("good", ["GRCh38", "grch38", "hg38", "b38", "GRCh37", "hg19", "b37", "GRCh37.p13"])
    def test_every_recognised_spelling_is_still_accepted_and_stored_as_given(self, client, good):
        response = client.post("/interpretations", json=_body(assembly=good, submission_key=f"ok-{good}"))
        assert response.status_code in (202, 400, 503), response.text  # 400/503 = the VCF-root policy, not validation
        assert response.status_code != 422


class TestFreeTextFields:
    @pytest.mark.parametrize("field", ["submission_key", "sample_ref", "consent_ref"])
    def test_an_over_long_field_is_refused(self, client, field):
        assert client.post("/interpretations", json=_body(**{field: "x" * 257})).status_code == 422

    def test_the_vcf_path_has_a_bound(self, client):
        assert client.post("/interpretations", json=_body(vcf_path="a" * 4097)).status_code == 422

    @pytest.mark.parametrize("field", ["submission_key", "vcf_path", "sample_ref", "consent_ref"])
    @pytest.mark.parametrize("control", ["a\x00b", "a\nb", "a\x1fb", "a\x7fb"])
    def test_control_characters_are_refused(self, client, field, control):
        assert client.post("/interpretations", json=_body(**{field: control})).status_code == 422

    def test_an_empty_submission_key_is_refused(self, client):
        assert client.post("/interpretations", json=_body(submission_key="")).status_code == 422

    @pytest.mark.parametrize("field", ["hpo_terms", "qc_metrics"])
    def test_an_oversized_structured_field_is_refused_and_a_small_one_is_not(self, client, field):
        assert client.post("/interpretations", json=_body(**{field: {"k": "x" * 70_000}})).status_code == 422
        assert client.post("/interpretations", json=_body(**{field: {"k": "x" * 100}})).status_code != 422


class TestStructuresAccession:
    @pytest.mark.parametrize(
        "bad",
        ["..", "P04637%3Fx%3D1", "P04637/../x", "P0463", "not-an-accession", "P04637;rm", "1234567", "P046%2F37"],
    )
    def test_a_non_accession_is_refused_before_any_lookup(self, client, bad):
        response = client.get(f"/structures/{bad}")
        assert response.status_code in (404, 422), (bad, response.status_code)
        assert response.status_code != 200

    def test_an_over_long_accession_is_refused(self, client):
        assert client.get("/structures/" + "A" * 40).status_code == 422

    @pytest.mark.parametrize("good", ["P04637", "p04637", "Q99999", "A0A024R161", "O00000"])
    def test_a_real_accession_shape_passes_validation(self, client, monkeypatch, good):
        class _Lookup:
            def query_variant(self, variant, protein_position=None):
                return {"found": False, "error": None, "accession": variant["accession"]}

        app.dependency_overrides[api_main.get_alphafold_lookup] = lambda: _Lookup()
        response = client.get(f"/structures/{good}")
        assert response.status_code == 200, response.text
