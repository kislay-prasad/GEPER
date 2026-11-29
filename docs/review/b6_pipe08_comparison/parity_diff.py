"""GRCh38 parity control: the same variants, same engine configuration, run on GRCh38 (the PIPE-08 flag is irrelevant there) versus the
GRCh37 arms OFF and ON. Variants are paired by (dbSNP rsID, variant type, alt allele for SNVs): the rsID of a GRCh37 variant is taken from
the flag-ON arm (the OFF arm has none), the rsID of a GRCh38 variant is what the GRCh38 engine attributed. (Pairing by transcript c.
notation is NOT used: the engine can select a different transcript on each build.)
usage: parity_diff.py G37_OFF_DIR G37_ON_DIR G38_DIR"""

import json
import sys
from collections import Counter


def load(d):
    doc = json.load(open(f"{d}/run/geper_results.json"))
    out = {}
    for v in doc["variants"]:
        x = v["variant"]
        out[(x["chrom"], x["pos"], x["ref"], x["alt"])] = v
    return out


def pkey(v):
    x = v["variant"]
    rs = (v.get("dbsnp") or {}).get("rsid")
    return (rs, x.get("variant_type"), x["alt"] if x.get("variant_type") == "SNV" else "")


def ir(v):
    return v["interpretation_result"]


off, on, g38 = load(sys.argv[1]), load(sys.argv[2]), load(sys.argv[3])
by38 = {pkey(v): v for v in g38.values()}
rows = []
for k, von in on.items():
    pk = pkey(von)
    v38 = by38.get(pk)
    if v38 is None or pk[0] is None:
        print("unpaired GRCh37 variant:", k, pk)
        continue
    rows.append((k, pk, ir(off[k]), ir(von), ir(v38)))
print("variants paired:", len(rows), "of", len(on), "GRCh37 /", len(g38), "GRCh38")
off_eq = sum(abs(r[2]["confidence_score"] - r[4]["confidence_score"]) < 1e-6 for r in rows)
on_eq = sum(abs(r[3]["confidence_score"] - r[4]["confidence_score"]) < 1e-6 for r in rows)
cls_eq = sum(r[2]["acmg_classification"] == r[4]["acmg_classification"] for r in rows)
print(
    "confidence GRCh37-OFF == GRCh38:",
    off_eq,
    "| GRCh37-ON == GRCh38:",
    on_eq,
    "| ACMG classification GRCh37 == GRCh38:",
    cls_eq,
    "of",
    len(rows),
)
n = len(rows)
print(
    "mean |GRCh37-OFF minus GRCh38|:",
    round(sum(abs(r[2]["confidence_score"] - r[4]["confidence_score"]) for r in rows) / n, 3),
    "| mean |GRCh37-ON minus GRCh38|:",
    round(sum(abs(r[3]["confidence_score"] - r[4]["confidence_score"]) for r in rows) / n, 3),
)
print(
    "GRCh37-OFF lower than GRCh38 in:",
    sum(r[2]["confidence_score"] < r[4]["confidence_score"] - 1e-9 for r in rows),
    "| GRCh37-ON lower than GRCh38 in:",
    sum(r[3]["confidence_score"] < r[4]["confidence_score"] - 1e-9 for r in rows),
    "| ON higher than GRCh38 in:",
    sum(r[3]["confidence_score"] > r[4]["confidence_score"] + 1e-9 for r in rows),
)
print(
    "label agreement with GRCh38: OFF",
    sum(r[2]["confidence_label"] == r[4]["confidence_label"] for r in rows),
    "| ON",
    sum(r[3]["confidence_label"] == r[4]["confidence_label"] for r in rows),
    "of",
    n,
)
print(
    "distribution of (GRCh38 - GRCh37-OFF):",
    dict(sorted(Counter(round(r[4]["confidence_score"] - r[2]["confidence_score"], 2) for r in rows).items())),
)
print(
    "distribution of (GRCh38 - GRCh37-ON):",
    dict(sorted(Counter(round(r[4]["confidence_score"] - r[3]["confidence_score"], 2) for r in rows).items())),
)
for k, pk, a, b, c in rows:
    print(
        f"  {str(pk[0]):13s} {pk[1]:9s} {pk[2]:2s} GRCh37 {k[0]}:{k[1]:<9d} conf OFF {a['confidence_score']:7.3f} ON {b['confidence_score']:7.3f} GRCh38 {c['confidence_score']:7.3f} | labels {a['confidence_label']}/{b['confidence_label']}/{c['confidence_label']} | ACMG {a['acmg_classification']}/{c['acmg_classification']}"
    )
