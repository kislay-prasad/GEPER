"""Enumerate SYNTHETIC evidence profiles through the REAL ConfidenceEngine and PrioritizationEngine and count how many cross a
label/category threshold when the only change is dbSNP position_only -> matched (what the PIPE-08 flag changes for the engines).
This is an enumeration of the profile space, NOT a prevalence in any patient population."""

import itertools
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "geper"))
from collections import Counter
from pipeline.confidence_engine import ConfidenceEngine
from pipeline.prioritization_engine import PrioritizationEngine

ce, pe = ConfidenceEngine(), PrioritizationEngine()


def cv(status, review, sig="Pathogenic"):
    return (
        None
        if status is None
        else {"match_status": "matched", "primary_record": {"review_status": review, "clinical_significance": sig}}
    )


clinvar = {
    "none": None,
    "single_submitter": cv(1, "criteria provided, single submitter"),
    "multi_no_conflict": cv(1, "criteria provided, multiple submitters, no conflicts"),
    "expert_panel": cv(1, "reviewed by expert panel"),
    "no_criteria": cv(1, "no assertion criteria provided"),
}
gnomad = {
    "skipped_or_unavailable": None,
    "absent": {"found": False, "error": None},
    "af_present": {"found": True, "global_af": 1e-5, "error": None},
}
clingen = {
    "none": None,
    "gene_validity": {"found": True, "gene_validity": {"classification": "Definitive"}, "error": None},
}
am = {
    "none": None,
    "likely_pathogenic": {"found": True, "am_class": "likely_pathogenic", "error": None},
    "benign": {"found": True, "am_class": "likely_benign", "error": None},
}
mms = {"none": None, "splice_altering": {"predicted": True, "variants": [{"prediction": "splice-altering"}]}}
uni = {"none": None, "reviewed": {"found": True, "reviewed": True, "error": None}}
ipr = {"none": None, "domain": {"found": True, "error": None, "affected_domains": ["x"], "protein_position": 10}}
dna = {"no_dna_model": [], "one_dna_model": ["HyenaDNA"]}
acmg_classes = ["Pathogenic", "Likely Pathogenic", "Uncertain Significance", "Likely Benign", "Benign"]
keys = ["clinvar", "gnomad", "clingen", "alphamissense", "mmsplice", "uniprot", "interpro", "dna"]
grids = [clinvar, gnomad, clingen, am, mms, uni, ipr, dna]
n = 0
conf_cross = Counter()
conf_delta = Counter()
prio_cross = Counter()
prio_n = 0
examples = {}
for combo in itertools.product(*[list(g.items()) for g in grids]):
    kw = dict(
        clinvar_result=combo[0][1],
        gnomad_result=combo[1][1],
        clingen_result=combo[2][1],
        alphamissense_result=combo[3][1],
        mmsplice_result=combo[4][1],
        uniprot_result=combo[5][1],
        interpro_result=combo[6][1],
        dna_models_used=combo[7][1],
    )
    off = ce.score(dbsnp_result={"match_status": "position_only"}, **kw)
    on = ce.score(dbsnp_result={"match_status": "matched"}, **kw)
    n += 1
    conf_delta[round(on.score - off.score, 4)] += 1
    if off.label != on.label:
        conf_cross[f"{off.label} -> {on.label}"] += 1
        examples.setdefault(
            f"{off.label} -> {on.label}",
            {"profile": {k: c[0] for k, c in zip(keys, combo)}, "off": round(off.score, 3), "on": round(on.score, 3)},
        )
    for cls in acmg_classes:
        pkw = dict(
            acmg_classification=cls, triggered_rule_codes=[], **{k: v for k, v in kw.items() if k != "uniprot_result"}
        )
        po = pe.score(confidence_score=off.score, dbsnp_result={"match_status": "position_only"}, **pkw)
        pn = pe.score(confidence_score=on.score, dbsnp_result={"match_status": "matched"}, **pkw)
        prio_n += 1
        if po.category != pn.category:
            prio_cross[f"{po.category} -> {pn.category}"] += 1
            examples.setdefault(
                "PRIORITY " + f"{po.category} -> {pn.category}",
                {
                    "acmg": cls,
                    "profile": {k: c[0] for k, c in zip(keys, combo)},
                    "off": round(po.score, 3),
                    "on": round(pn.score, 3),
                },
            )
print(
    "evidence profiles enumerated:",
    n,
    "(clinvar 5 x gnomad 3 x clingen 2 x alphamissense 3 x mmsplice 2 x uniprot 2 x interpro 2 x dna 2)",
)
print("confidence delta, distinct values -> count:", dict(conf_delta))
print(
    "confidence LABEL crossings:",
    dict(conf_cross),
    "total",
    sum(conf_cross.values()),
    "of",
    n,
    f"({100 * sum(conf_cross.values()) / n:.1f}%)",
)
print(
    "priority (profile x 5 ACMG classes) =",
    prio_n,
    "; CATEGORY crossings:",
    dict(prio_cross),
    "total",
    sum(prio_cross.values()),
    f"({100 * sum(prio_cross.values()) / prio_n:.1f}%)",
)
print("examples:")
print(json.dumps(examples, indent=1))
