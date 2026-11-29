"""Compare two geper_results.json produced by live_run.py (arm OFF vs arm ON of GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH).
usage: fullrun_diff.py OFF_DIR ON_DIR   (each holds run/geper_results.json)"""

import json
import sys
from collections import Counter


def load(d):
    doc = json.load(open(f"{d}/run/geper_results.json"))
    out = {}
    for v in doc["variants"]:
        x = v["variant"]
        out[f"{x['chrom']}-{x['pos']}-{x['ref']}-{x['alt']}"] = v
    return doc, out


da, A = load(sys.argv[1])
db, B = load(sys.argv[2])
print(
    "run_status OFF/ON:",
    da.get("run_status"),
    db.get("run_status"),
    "| variants",
    len(A),
    len(B),
    "| code_version",
    da.get("code_version"),
)
keys = sorted(set(A) & set(B), key=lambda k: (k.split("-")[0].zfill(2), int(k.split("-")[1])))


def crit(v):
    return {
        k: (c.get("status"), c.get("strength"))
        for k, c in ((v["interpretation"].get("acmg_evaluation") or {}).get("all_criteria") or {}).items()
    }


def crit_txt(v):
    return {
        k: c.get("rationale")
        for k, c in ((v["interpretation"].get("acmg_evaluation") or {}).get("all_criteria") or {}).items()
    }


VOLATILE = {
    "query_timestamp",
    "retrieved_at",
    "fetched_at",
    "timestamp",
    "elapsed_s",
    "latency_ms",
    "generated_at",
    "inference_seconds",
    "duration_seconds",
    "seconds",
}


def scrub(x):
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [scrub(i) for i in x]
    return x


def cv_primary(v):
    p = (v.get("clinvar") or {}).get("primary_record") or {}
    return (p.get("uid"), p.get("clinical_significance"), p.get("review_status"))


def cv_uids(v):
    return sorted(r.get("uid") for r in ((v.get("clinvar") or {}).get("records") or []))


cv_primary_diff = []
cv_uid_diff = []
ai_present = Counter()
gn_present = 0
rows = []
ncrit = 0
status_changes = []
text_changes = []
stage_diff = Counter()
stage_diff_vars = {}
for k in keys:
    a, b = A[k], B[k]
    ia, ib = a["interpretation_result"], b["interpretation_result"]
    if cv_primary(a) != cv_primary(b):
        cv_primary_diff.append(k)
    if cv_uids(a) != cv_uids(b):
        cv_uid_diff.append((k, len(cv_uids(a)), len(cv_uids(b))))
    am = a.get("alphamissense") or {}
    ai_present["alphamissense_result" if not am.get("skipped") else "alphamissense_skipped_or_absent"] += 1
    gn_present += bool((a.get("gnomad") or {}).get("found"))
    ca, cb = crit(a), crit(b)
    ta, tb = crit_txt(a), crit_txt(b)
    for c in sorted(set(ca) | set(cb)):
        ncrit += 1
        if ca.get(c) != cb.get(c):
            status_changes.append((k, c, ca.get(c), cb.get(c)))
        elif ta.get(c) != tb.get(c):
            text_changes.append((k, c))
    for stage in (
        "clinvar",
        "gnomad",
        "uniprot",
        "interpro",
        "clingen",
        "alphamissense",
        "spliceformer",
        "conservation",
        "hpo",
        "orphanet",
        "thousand_genomes_sas",
        "indigenomes",
        "transcript",
        "dna_model_results",
        "sequence_context",
        "rna_analysis",
        "protein_analysis",
        "normalization",
        "mmsplice",
        "splicebert",
        "alphafold",
        "functional_evidence",
    ):
        if scrub(a.get(stage)) != scrub(b.get(stage)):
            stage_diff[stage] += 1
            stage_diff_vars.setdefault(stage, []).append(k)
    rows.append(
        dict(
            k=k,
            rs=(a["dbsnp"].get("rsid"), b["dbsnp"].get("rsid")),
            ms=(a["dbsnp"].get("match_status"), b["dbsnp"].get("match_status")),
            cls=(ia["acmg_classification"], ib["acmg_classification"]),
            conf=(ia["confidence_score"], ib["confidence_score"]),
            lab=(ia["confidence_label"], ib["confidence_label"]),
            pri=(ia["priority_score"], ib["priority_score"]),
            cat=(ia["priority_category"], ib["priority_category"]),
            rank=(ia.get("priority_rank"), ib.get("priority_rank")),
            out=(ia.get("interpretation_outcome"), ib.get("interpretation_outcome")),
            ev=(sorted(ia.get("evidence_sources") or []), sorted(ib.get("evidence_sources") or [])),
        )
    )
n = len(rows)
print("variants compared:", n)
print("rsID attributed OFF -> ON:", sum(bool(r["rs"][0]) for r in rows), "->", sum(bool(r["rs"][1]) for r in rows))
print(
    "per-criterion cells compared:",
    ncrit,
    "| criterion STATUS/STRENGTH differs:",
    len(status_changes),
    status_changes[:10],
)
print("criterion rationale-text-only differs:", text_changes)
print(
    "ACMG classification differs:",
    sum(r["cls"][0] != r["cls"][1] for r in rows),
    "of",
    n,
    "| interpretation_outcome differs:",
    sum(r["out"][0] != r["out"][1] for r in rows),
)
cd = [round(r["conf"][1] - r["conf"][0], 4) for r in rows]
pd_ = [round(r["pri"][1] - r["pri"][0], 4) for r in rows]
print("confidence deltas:", dict(Counter(cd)), "| priority deltas:", dict(Counter(pd_)))
print("confidence LABEL changes:", [(r["k"], r["lab"], r["conf"]) for r in rows if r["lab"][0] != r["lab"][1]])
print("priority CATEGORY changes:", [(r["k"], r["cat"], r["pri"]) for r in rows if r["cat"][0] != r["cat"][1]])
print("priority RANK (case rank) changes:", [(r["k"], r["rank"]) for r in rows if r["rank"][0] != r["rank"][1]])
print("evidence_sources gains dbSNP:", sum(("dbSNP" in r["ev"][1]) and ("dbSNP" not in r["ev"][0]) for r in rows))
print("labels OFF:", dict(Counter(r["lab"][0] for r in rows)), "| labels ON:", dict(Counter(r["lab"][1] for r in rows)))
print("ClinVar PRIMARY record differs:", cv_primary_diff, "| ClinVar candidate set differs:", cv_uid_diff)
print("stage coverage (OFF arm): ", dict(ai_present), "| gnomAD found:", gn_present, "of", n)
print("stage outputs that differ OFF vs ON (volatile timestamps scrubbed):", dict(stage_diff))
for s, vs in stage_diff_vars.items():
    if s not in ("clinvar", "thousand_genomes_sas"):
        print("  UNEXPECTED (live-data drift or flag effect?)", s, vs)
print("per-variant:")
for r in rows:
    print(
        f"  {r['k']:24s} rs {str(r['rs'][0]):11s}->{str(r['rs'][1]):12s} ACMG {r['cls'][0]}->{r['cls'][1]} | conf {r['conf'][0]:.3f}->{r['conf'][1]:.3f} {r['lab'][0]}->{r['lab'][1]} | prio {r['pri'][0]:.3f}->{r['pri'][1]:.3f} {r['cat'][0]}->{r['cat'][1]} rank {r['rank'][0]}->{r['rank'][1]}"
    )
