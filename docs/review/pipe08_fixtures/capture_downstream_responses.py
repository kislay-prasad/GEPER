"""
PIPE-08 downstream-effect capture (PUBLIC data only, read-only network, rsIDs and coordinates only).

Records, for the 22 authentic GRCh37 VCF-style queries of `captured_records.json` (ten well-known rsIDs), every HTTP response the REAL
`DbSNPClient` and the REAL `ClinVarClient` receive on a GRCh37 run:

  * dbSNP: the `POSITION_GRCH37` esearch and the esummary of every candidate UID (eutils.ncbi.nlm.nih.gov);
  * ClinVar: the `chrpos37` positional esearch, the `{rsid}[rs]` esearch, the esummary of the candidate union, and the efetch VCV XML
    `_fetch_submitters` requests (eutils.ncbi.nlm.nih.gov).

The clients are driven unmodified; only `requests.get` is replaced by a recorder that sends a sanitised request (no repository
data, no contact e-mail, generic `tool` name) at <= ~2 requests/second and stores the raw response text. The dbSNP Variation Services
detail call (`api.ncbi.nlm.nih.gov`) is NOT made: `_fetch_variation_detail` is stubbed (it only supplies `dbsnp_build`).

Output (next to this file):
  pipe08_downstream_recorded_responses.json.gz   every raw response (deterministic gzip, mtime 0)
  pipe08_downstream_manifest.json                key, URL, params, byte size and SHA-256 of every response, plus the SHA-256 of the .gz

Run (network required, ~2-4 minutes):
  PYTHONPATH=<repo> python docs/review/pipe08_fixtures/capture_downstream_responses.py
Replay and measurement (offline): measure_downstream_effects.py.
"""

import dataclasses
import datetime
import gzip
import hashlib
import json
import pathlib
import sys
import time
from unittest import mock
from urllib.parse import urlparse

import requests

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "geper"))

from config import CONFIG, DbSNPConfig  # noqa: E402
from database import dbsnp_client  # noqa: E402
from database.clinvar_client import ClinVarClient  # noqa: E402
from database.dbsnp_client import DbSNPClient  # noqa: E402
from pipeline.vcf_parser import Variant  # noqa: E402

RECORDS = HERE / "captured_records.json"
OUT_GZ = HERE / "pipe08_downstream_recorded_responses.json.gz"
OUT_MANIFEST = HERE / "pipe08_downstream_manifest.json"
ALLOWED_HOSTS = {"eutils.ncbi.nlm.nih.gov"}
IGNORED_PARAMS = {"tool", "email", "api_key"}
SLEEP_SECS = 0.45  # ~2 requests/second, under NCBI's 3/s unauthenticated limit

_real_get = requests.get


def request_key(url, params):
    """Identity of a request: URL plus its parameters minus the client-identification ones."""
    kept = sorted((k, str(v)) for k, v in (params or {}).items() if k not in IGNORED_PARAMS)
    return json.dumps([url, kept], separators=(",", ":"))


class FakeResponse:
    def __init__(self, stored):
        self.status_code = stored["status"]
        self.text = stored["text"]
        self.headers = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return json.loads(self.text)


class Recorder:
    def __init__(self):
        self.store = {}
        self.network_calls = 0

    def get(self, url, params=None, timeout=None, **_kwargs):
        host = urlparse(url).hostname
        if host not in ALLOWED_HOSTS:
            raise AssertionError(f"capture refuses to call {host}")
        key = request_key(url, params)
        if key not in self.store:
            safe = {k: v for k, v in (params or {}).items() if k not in IGNORED_PARAMS}
            safe["tool"] = "geper_pipe08_fixture_capture"
            for attempt in range(1, 6):
                time.sleep(SLEEP_SECS)
                self.network_calls += 1
                response = _real_get(url, params=safe, timeout=90)
                if response.status_code == 429:
                    time.sleep(3 * attempt)
                    continue
                break
            response.raise_for_status()
            self.store[key] = {
                "key": key,
                "url": url,
                "params": {k: str(v) for k, v in sorted(safe.items())},
                "status": response.status_code,
                "text": response.text,
            }
        return FakeResponse(self.store[key])


def grch37_queries():
    data = json.loads(RECORDS.read_text(encoding="utf-8"))
    out = []
    for rec in data["records"]:
        for text in rec["variant_recoder"]["GRCh37"]["vcf_strings"]:
            if text.startswith("LRG"):
                continue
            chrom, pos, ref, alt = text.split("-", 3)
            out.append((rec["rsid"], text, Variant(chrom, int(pos), ".", ref, alt, None, None)))
    return out


def main() -> int:
    recorder = Recorder()
    queries = grch37_queries()
    flag_on = dataclasses.replace(CONFIG, dbsnp=DbSNPConfig(GRCH37_PREV_ASSEMBLY_MATCH=True))
    summary = []
    stub_detail = lambda self, rsid: {"rsid": rsid, "stub": True}  # noqa: E731 - Variation Services is not called
    with (
        mock.patch.object(requests, "get", recorder.get),
        mock.patch.object(DbSNPClient, "_fetch_variation_detail", stub_detail),
        mock.patch.object(dbsnp_client, "CONFIG", flag_on),
    ):
        for expected_rsid, text, variant in queries:
            rs_on = DbSNPClient().lookup_variant(variant, assembly="GRCh37")["rsid"]
            clinvar_client_instance = ClinVarClient()
            clinvar_client_instance.query_variant(variant, rsid=None, assembly="GRCh37")
            if rs_on:
                clinvar_client_instance.query_variant(variant, rsid=rs_on, assembly="GRCh37")
            summary.append((text, expected_rsid, rs_on))
            print(
                f"{text:<26} fixture rsID {expected_rsid:<12} flagged dbSNP rsID {rs_on}  (responses so far {len(recorder.store)})",
                flush=True,
            )

    responses = sorted(recorder.store.values(), key=lambda r: r["key"])
    for r in responses:
        raw = r["text"].encode("utf-8")
        r["sha256"] = hashlib.sha256(raw).hexdigest()
        r["bytes"] = len(raw)
    payload = {
        "captured_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "source": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils (public, read-only)",
        "queries": [{"vcf": t, "fixture_rsid": e, "flagged_dbsnp_rsid": r} for t, e, r in summary],
        "responses": responses,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with open(OUT_GZ, "wb") as raw_out, gzip.GzipFile(fileobj=raw_out, mode="wb", mtime=0) as gz:
        gz.write(blob)
    gz_sha = hashlib.sha256(OUT_GZ.read_bytes()).hexdigest()
    manifest = {
        "captured_at_utc": payload["captured_at_utc"],
        "source": payload["source"],
        "recorded_responses_file": OUT_GZ.name,
        "recorded_responses_gz_sha256": gz_sha,
        "response_count": len(responses),
        "network_calls_made": recorder.network_calls,
        "queries": payload["queries"],
        "responses": [{k: r[k] for k in ("url", "params", "status", "bytes", "sha256")} for r in responses],
    }
    OUT_MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"\nwrote {OUT_GZ.name} ({OUT_GZ.stat().st_size} bytes, sha256 {gz_sha}) and {OUT_MANIFEST.name}; "
        f"{len(responses)} responses, {recorder.network_calls} network calls"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
