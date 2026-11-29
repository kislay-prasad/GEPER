import json
import sys
from collections import Counter

a = json.load(open(sys.argv[1]))
b = json.load(open(sys.argv[2]))
assert a["flag_seen_by_this_process"] is False and b["flag_seen_by_this_process"] is True
n = len(a["rows"])
print("queries", n)
crit_total = 0
crit_changes = []
status_changes = []
rat_changes = []
for ra, rb in zip(a["rows"], b["rows"]):
    assert ra["vcf"] == rb["vcf"]
    for k in sorted(set(ra["criteria"]) | set(rb["criteria"])):
        ca, cb = ra["criteria"].get(k), rb["criteria"].get(k)
        crit_total += 1
        if ca != cb:
            (
                status_changes
                if (ca or {}).get("status") != (cb or {}).get("status")
                or (ca or {}).get("strength") != (cb or {}).get("strength")
                else rat_changes
            ).append((ra["vcf"], k, ca, cb))
print("criteria evaluated across arms (per-criterion cells):", crit_total)
print("ACMG criterion STATUS/STRENGTH differs:", len(status_changes))
print("ACMG criterion rationale text only differs:", [(v, k) for v, k, *_ in rat_changes])
print(
    "ACMG classification differs:",
    sum(ra["acmg_classification"] != rb["acmg_classification"] for ra, rb in zip(a["rows"], b["rows"])),
    "of",
    n,
)
print(
    "rsID attributed OFF->ON:", sum(bool(r["rsid"]) for r in a["rows"]), "->", sum(bool(r["rsid"]) for r in b["rows"])
)
print(
    "ClinVar candidate UID set differs:",
    [
        (ra["vcf"], len(ra["clinvar_uids"]), len(rb["clinvar_uids"]))
        for ra, rb in zip(a["rows"], b["rows"])
        if ra["clinvar_uids"] != rb["clinvar_uids"]
    ],
)
print(
    "ClinVar primary record differs:",
    sum(ra["clinvar_primary"] != rb["clinvar_primary"] for ra, rb in zip(a["rows"], b["rows"])),
)
cd = [round(rb["confidence_score"] - ra["confidence_score"], 4) for ra, rb in zip(a["rows"], b["rows"])]
pd = [round(rb["priority_score"] - ra["priority_score"], 4) for ra, rb in zip(a["rows"], b["rows"])]

print("confidence deltas (distinct: count):", dict(Counter(cd)))
print("priority deltas (distinct: count):", dict(Counter(pd)))
print(
    "confidence label changes:",
    sum(ra["confidence_label"] != rb["confidence_label"] for ra, rb in zip(a["rows"], b["rows"])),
    "| priority category changes:",
    sum(ra["priority_category"] != rb["priority_category"] for ra, rb in zip(a["rows"], b["rows"])),
)
print(
    "labels OFF:",
    dict(Counter(r["confidence_label"] for r in a["rows"])),
    "| categories OFF:",
    dict(Counter(r["priority_category"] for r in a["rows"])),
)
print("per-query:")
for ra, rb in zip(a["rows"], b["rows"]):
    print(
        f"  {ra['vcf']:28s} rsid {str(ra['rsid']):12s}->{str(rb['rsid']):12s} conf {ra['confidence_score']:.4f}->{rb['confidence_score']:.4f} ({ra['confidence_label']}->{rb['confidence_label']})  prio {ra['priority_score']:.3f}->{rb['priority_score']:.3f} ({ra['priority_category']}->{rb['priority_category']})"
    )
