"""
PIPE-08 downstream-effect measurement (offline, re-runnable, read-only; nothing in the repository is modified).

    PYTHONPATH=<repo> python docs/review/pipe08_fixtures/measure_downstream_effects.py [--json out.json]

Replays the recorded public NCBI responses (`pipe08_downstream_recorded_responses.json.gz`, captured by
`capture_downstream_responses.py`, SHA-256 verified against `pipe08_downstream_manifest.json`) through the REAL, unmodified
`DbSNPClient`, `ClinVarClient` and `InterpretationEngine`. A request the recording does not hold is a hard failure (listed and exit 1).

For each of the 22 authentic GRCh37 VCF-style queries (ten well-known rsIDs) it runs, on a GRCh37 run:

  TODAY   : dbSNP flag OFF  -> rsid None  -> `ClinVarClient.query_variant(variant, rsid=None, assembly="GRCh37")`
  FLAGGED : dbSNP flag ON   -> rsid <rsID the flagged match gives> -> `query_variant(variant, rsid=<that rsID>, ...)`

and compares: dbSNP block, ClinVar candidate UID sets / match_status / primary record, the interpretation engine output
(`InterpretationEngine.interpret`, fed only dbSNP + ClinVar; every other stage is absent in both arms) -- evidence line, legacy
score, ACMG classification and BP6, confidence score and label, priority score, evidence_sources -- and the LIMS / report fields
that read the dbSNP block. The ONLY input that differs between the two arms is the dbSNP result and, through the rsID, the ClinVar
result; the exit status is 0 when the recording is complete and every replayed request was served.

Limits: 22 queries on 10 rsIDs; ClinVar and dbSNP content is as of the capture date; stages other than dbSNP and ClinVar are
deliberately absent, so absolute confidence and priority values are NOT those of a full run (see the deltas, not the levels).
"""

import argparse
import copy
import dataclasses
import gzip
import hashlib
import json
import pathlib
import sys
from unittest import mock

import requests

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "geper"))

from config import CONFIG, DbSNPConfig  # noqa: E402
from database import dbsnp_client  # noqa: E402
from database.clinvar_client import ClinVarClient  # noqa: E402
from database.dbsnp_client import DbSNPClient  # noqa: E402
from pipeline.interpretation import InterpretationEngine  # noqa: E402
from pipeline.vcf_parser import Variant  # noqa: E402
from report import clinical_report_builder, export_lims  # noqa: E402

GZ = HERE / "pipe08_downstream_recorded_responses.json.gz"
MANIFEST = HERE / "pipe08_downstream_manifest.json"
IGNORED_PARAMS = {"tool", "email", "api_key"}
UNSET = object()


def request_key(url, params):
    kept = sorted((k, str(v)) for k, v in (params or {}).items() if k not in IGNORED_PARAMS)
    return json.dumps([url, kept], separators=(",", ":"))


class Replay:
    """Strict offline stand-in for `requests.get`: serves recorded responses, records anything it cannot serve."""

    def __init__(self, responses):
        self.by_key = {r["key"]: r for r in responses}
        self.misses = []
        self.served = set()

    def get(self, url, params=None, timeout=None, **_kwargs):
        key = request_key(url, params)
        stored = self.by_key.get(key)
        if stored is None:
            self.misses.append(key)
            raise AssertionError(f"request not in the recording: {key}")
        self.served.add(key)
        response = mock.Mock()
        response.status_code = stored["status"]
        response.text = stored["text"]
        response.headers = {}
        response.raise_for_status = lambda: None
        return response


def load_recording():
    raw = GZ.read_bytes()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if hashlib.sha256(raw).hexdigest() != manifest["recorded_responses_gz_sha256"]:
        raise SystemExit("recorded responses file does not match the SHA-256 in the manifest")
    payload = json.loads(gzip.decompress(raw))
    for r in payload["responses"]:
        if hashlib.sha256(r["text"].encode("utf-8")).hexdigest() != r["sha256"]:
            raise SystemExit(f"response hash mismatch: {r['url']} {r['params']}")
    return payload, manifest


def parse_vcf(text):
    chrom, pos, ref, alt = text.split("-", 3)
    return Variant(chrom, int(pos), ".", ref, alt, None, None)


def flag_config(value):
    return dataclasses.replace(CONFIG, dbsnp=DbSNPConfig(GRCH37_PREV_ASSEMBLY_MATCH=value))


def stub_detail(self, rsid):
    # Variation Services (api.ncbi.nlm.nih.gov) is not part of the recording; this stands in for a successful detail fetch.
    return {"rsid": rsid, "genes": None, "mane_select": False, "raw_present": True, "dbsnp_build": None}


def run_dbsnp(variant, flag):
    with (
        mock.patch.object(dbsnp_client, "CONFIG", flag_config(flag)),
        mock.patch.object(DbSNPClient, "_fetch_variation_detail", stub_detail),
    ):
        return DbSNPClient().lookup_variant(variant, assembly="GRCh37")


def uid_set(clinvar_result):
    return sorted(r["uid"] for r in clinvar_result.get("records") or [])


def added_records(today, flagged):
    """ClinVar records the rsID search added to the candidate set, with the fields that decide whether they could be evidence."""
    have = {r["uid"] for r in today.get("records") or []}
    return [
        {
            "uid": r["uid"],
            "accession": r.get("accession"),
            "variant_match": r.get("variant_match"),
            "eligible_for_variant_classification": r.get("eligible_for_variant_classification"),
            "record_role": r.get("record_role"),
            "significance": r.get("clinical_significance"),
        }
        for r in flagged.get("records") or []
        if r["uid"] not in have
    ]


def primary_summary(clinvar_result):
    p = clinvar_result.get("primary_record")
    if not p:
        return None
    return {
        "uid": p["uid"],
        "accession": p.get("accession"),
        "significance": p.get("clinical_significance"),
        "review_status": p.get("review_status"),
    }


def interpret(variant, dbsnp_result, clinvar_result):
    """The REAL InterpretationEngine, fed only the dbSNP and ClinVar results (all other stages absent, identically in both arms)."""
    variant_dict = {"chrom": variant.chrom, "pos": variant.pos, "ref": variant.ref, "alt": variant.alt}
    return InterpretationEngine().interpret(
        variant_dict=variant_dict,
        dna_models_used=[],
        clinvar_result=copy.deepcopy(clinvar_result),
        dbsnp_result=copy.deepcopy(dbsnp_result),
        protein_result={"skipped": True, "reason": "not part of the PIPE-08 measurement"},
        blast_result={"skipped": True, "reason": "not part of the PIPE-08 measurement"},
    )


def evidence_line(interpretation, needle):
    return next((e for e in interpretation.get("supporting_evidence") or [] if needle in e), None)


def summarise_interpretation(interp):
    acmg = interp.get("acmg_evaluation") or {}
    bp6 = (acmg.get("all_criteria") or {}).get("BP6") or {}
    block = interp.get("interpretation_result") or {}
    return {
        "dbsnp_line": evidence_line(interp, "dbSNP"),
        "clinvar_line": evidence_line(interp, "ClinVar"),
        "legacy_score": interp.get("legacy_pre_acmg_significance_score"),
        "acmg_classification": acmg.get("classification"),
        "bp6": bp6.get("status"),
        "bp6_rationale": bp6.get("rationale"),
        "confidence_score": block.get("confidence_score"),
        "confidence_label": block.get("confidence_label"),
        "priority_score": block.get("priority_score"),
        "priority_category": block.get("priority_category"),
        "evidence_sources": sorted(block.get("evidence_sources") or []),
    }


def lims_and_report_fields(dbsnp_result):
    """What the LIMS export and the clinical report builder read from the dbSNP block (same functions the pipeline calls)."""
    vr = {"dbsnp": copy.deepcopy(dbsnp_result), "gnomad": {}}
    pop = export_lims._population_frequency(vr)
    report_pop = clinical_report_builder._population_evidence({"dbsnp": dbsnp_result, "gnomad": {}})
    return {
        "lims_dbsnp_rsid": pop.dbsnp_rsid,
        "report_dbsnp_found": report_pop["dbsnp"]["found"],
        "report_dbsnp_rsid": report_pop["dbsnp"]["rsid"],
    }


def sas_rsid_hint(dbsnp_result):
    # The expression `Orchestrator._run_thousand_genomes_sas_stage` evaluates (pipeline/orchestrator.py), copied verbatim.
    return dbsnp_result.get("rsid") if dbsnp_result.get("found") else None


def diff_keys(a, b, ignore=()):
    return sorted(k for k in set(a) | set(b) if k not in ignore and a.get(k) != b.get(k))


def measure():
    payload, manifest = load_recording()
    replay = Replay(payload["responses"])
    rows = []
    with mock.patch.object(requests, "get", replay.get):
        for q in payload["queries"]:
            variant = parse_vcf(q["vcf"])
            today_db = run_dbsnp(variant, flag=False)
            flag_db = run_dbsnp(variant, flag=True)
            cv_today = ClinVarClient().query_variant(variant, rsid=today_db["rsid"], assembly="GRCh37")
            cv_flag = ClinVarClient().query_variant(variant, rsid=flag_db["rsid"], assembly="GRCh37")
            i_today = interpret(variant, today_db, cv_today)
            i_flag = interpret(variant, flag_db, cv_flag)
            s_today, s_flag = summarise_interpretation(i_today), summarise_interpretation(i_flag)
            cv_diff = diff_keys(cv_today, cv_flag, ignore=("query",))
            acmg_diff = diff_keys(i_today.get("acmg_evaluation") or {}, i_flag.get("acmg_evaluation") or {})
            rows.append(
                {
                    "vcf": q["vcf"],
                    "fixture_rsid": q["fixture_rsid"],
                    "dbsnp_today": {"rsid": today_db["rsid"], "match_status": today_db["match_status"]},
                    "dbsnp_flagged": {"rsid": flag_db["rsid"], "match_status": flag_db["match_status"]},
                    "clinvar_queries_today": cv_today["query"],
                    "clinvar_queries_flagged": cv_flag["query"],
                    "clinvar_uids_today": uid_set(cv_today),
                    "clinvar_uids_flagged": uid_set(cv_flag),
                    "clinvar_match_status": [cv_today["match_status"], cv_flag["match_status"]],
                    "clinvar_primary_today": primary_summary(cv_today),
                    "clinvar_primary_flagged": primary_summary(cv_flag),
                    "clinvar_records_added_by_rsid_search": added_records(cv_today, cv_flag),
                    "clinvar_result_keys_that_differ": cv_diff,
                    "clinvar_anything_differs": bool(cv_diff),
                    "acmg_evaluation_keys_that_differ": acmg_diff,
                    "interpretation_today": s_today,
                    "interpretation_flagged": s_flag,
                    "interpretation_fields_that_differ": diff_keys(s_today, s_flag),
                    "sas_rsid_hint": [sas_rsid_hint(today_db), sas_rsid_hint(flag_db)],
                    "lims_report_today": lims_and_report_fields(today_db),
                    "lims_report_flagged": lims_and_report_fields(flag_db),
                }
            )
    unused = sorted(set(replay.by_key) - replay.served)
    return rows, replay, unused, manifest


def render(rows, replay, unused, manifest):
    out = []
    out.append(
        f"recording: {manifest['response_count']} responses, captured {manifest['captured_at_utc']}, "
        f"gz sha256 {manifest['recorded_responses_gz_sha256']}"
    )
    out.append(
        f"replayed requests served: {len(replay.served)}; not in the recording: {len(replay.misses)}; "
        f"recorded but never requested in replay: {len(unused)}\n"
    )
    head = (
        "vcf (GRCh37)",
        "dbSNP today",
        "dbSNP flagged",
        "ClinVar UIDs t/f",
        "CV status",
        "CV primary today -> flagged",
        "CV differs",
        "dbSNP line changes",
        "conf score/label",
        "BP6",
        "ACMG",
    )
    out.append(" | ".join(head))
    for r in rows:
        t, f = r["interpretation_today"], r["interpretation_flagged"]
        uids = f"{len(r['clinvar_uids_today'])}/{len(r['clinvar_uids_flagged'])}" + (
            "" if r["clinvar_uids_today"] == r["clinvar_uids_flagged"] else " DIFF"
        )
        pt, pf = r["clinvar_primary_today"], r["clinvar_primary_flagged"]
        primary = (
            (f"{pt['uid']} {pt['significance']}" if pt else "none")
            + " -> "
            + (f"{pf['uid']} {pf['significance']}" if pf else "none")
        )
        out.append(
            " | ".join(
                [
                    r["vcf"],
                    f"{r['dbsnp_today']['rsid']} ({r['dbsnp_today']['match_status']})",
                    f"{r['dbsnp_flagged']['rsid']} ({r['dbsnp_flagged']['match_status']})",
                    uids,
                    "/".join(r["clinvar_match_status"]),
                    primary,
                    "YES" if r["clinvar_anything_differs"] else "no",
                    f"{t['dbsnp_line']!r} -> {f['dbsnp_line']!r}" if t["dbsnp_line"] != f["dbsnp_line"] else "same",
                    f"{t['confidence_score']}/{t['confidence_label']} -> {f['confidence_score']}/{f['confidence_label']}",
                    f"{t['bp6']} -> {f['bp6']}",
                    f"{t['acmg_classification']} -> {f['acmg_classification']}",
                ]
            )
        )
    n = len(rows)
    out.append("")
    out.append(f"queries: {n}; attributed by flagged dbSNP: {sum(1 for r in rows if r['dbsnp_flagged']['rsid'])}")
    out.append(
        f"ClinVar result differs (anything other than the extra query term): {sum(r['clinvar_anything_differs'] for r in rows)} of {n}"
    )
    out.append(
        f"ClinVar candidate UID set differs: {sum(r['clinvar_uids_today'] != r['clinvar_uids_flagged'] for r in rows)} of {n}"
    )
    out.append(f"ACMG evaluation differs: {sum(bool(r['acmg_evaluation_keys_that_differ']) for r in rows)} of {n}")
    out.append(
        f"BP6 status differs: {sum(r['interpretation_today']['bp6'] != r['interpretation_flagged']['bp6'] for r in rows)} of {n}"
    )
    out.append(
        f"ACMG classification differs: {sum(r['interpretation_today']['acmg_classification'] != r['interpretation_flagged']['acmg_classification'] for r in rows)} of {n}"
    )
    c_deltas = sorted(
        {
            round(r["interpretation_flagged"]["confidence_score"] - r["interpretation_today"]["confidence_score"], 4)
            for r in rows
            if r["interpretation_flagged"]["confidence_score"] != r["interpretation_today"]["confidence_score"]
        }
    )
    p_deltas = sorted(
        {
            round(r["interpretation_flagged"]["priority_score"] - r["interpretation_today"]["priority_score"], 4)
            for r in rows
            if r["interpretation_flagged"]["priority_score"] != r["interpretation_today"]["priority_score"]
        }
    )
    out.append(f"confidence-score increase when dbSNP flips (distinct values, points of 100): {c_deltas}")
    out.append(f"priority-score increase when dbSNP flips (distinct values): {p_deltas}")
    out.append(
        "confidence label changes: "
        + str(
            sum(
                r["interpretation_today"]["confidence_label"] != r["interpretation_flagged"]["confidence_label"]
                for r in rows
            )
        )
        + f" of {n}; priority category changes: "
        + str(
            sum(
                r["interpretation_today"]["priority_category"] != r["interpretation_flagged"]["priority_category"]
                for r in rows
            )
        )
        + f" of {n}"
        f" (every confidence label here is {sorted({r['interpretation_today']['confidence_label'] for r in rows})}: the other stages are absent, so a label"
        " crossing cannot occur in this measurement; see the analytic bound in the proposal)"
    )
    out.append(
        "interpretation fields that differ, with the count of queries: "
        + json.dumps(
            {
                k: sum(k in r["interpretation_fields_that_differ"] for r in rows)
                for k in sorted({k for r in rows for k in r["interpretation_fields_that_differ"]})
            }
        )
    )
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", help="write the full per-query results to this file")
    args = parser.parse_args()
    rows, replay, unused, manifest = measure()
    print(render(rows, replay, unused, manifest))
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(rows, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 1 if replay.misses else 0


if __name__ == "__main__":
    sys.exit(main())
