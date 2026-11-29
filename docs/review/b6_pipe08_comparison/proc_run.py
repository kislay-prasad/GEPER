"""One PROCESS = one arm. The flag is whatever the real environment says at import (GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH): this
script never patches CONFIG and never sets the variable. Replays the 66 recorded NCBI responses through the real DbSNPClient,
ClinVarClient and InterpretationEngine (helpers imported from the repository's own measure_downstream_effects.py)."""

import importlib.util
import json
import pathlib
import sys
from unittest import mock

import requests

ROOT = pathlib.Path(__file__).resolve().parents[3]

spec = importlib.util.spec_from_file_location(
    "mde", str(ROOT / "docs/review/pipe08_fixtures/measure_downstream_effects.py")
)
mde = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mde)
CONFIG = mde.CONFIG
out_path = sys.argv[1]
payload, manifest = mde.load_recording()
replay = mde.Replay(payload["responses"])
rows = []
with (
    mock.patch.object(requests, "get", replay.get),
    mock.patch.object(mde.DbSNPClient, "_fetch_variation_detail", mde.stub_detail),
):
    for q in payload["queries"]:
        v = mde.parse_vcf(q["vcf"])
        db = mde.DbSNPClient().lookup_variant(v, assembly="GRCh37")  # the process's own real flag
        cv = mde.ClinVarClient().query_variant(v, rsid=db["rsid"], assembly="GRCh37")
        interp = mde.interpret(v, db, cv)
        acmg = interp.get("acmg_evaluation") or {}
        crit = {
            k: {"status": c.get("status"), "strength": c.get("strength"), "rationale": c.get("rationale")}
            for k, c in (acmg.get("all_criteria") or {}).items()
        }
        block = interp.get("interpretation_result") or {}
        rows.append(
            {
                "vcf": q["vcf"],
                "rsid": db["rsid"],
                "match_status": db["match_status"],
                "clinvar_uids": mde.uid_set(cv),
                "clinvar_primary": mde.primary_summary(cv),
                "acmg_classification": acmg.get("classification"),
                "criteria": crit,
                "confidence_score": block.get("confidence_score"),
                "confidence_label": block.get("confidence_label"),
                "priority_score": block.get("priority_score"),
                "priority_category": block.get("priority_category"),
                "evidence_sources": sorted(block.get("evidence_sources") or []),
                "dbsnp_line": mde.evidence_line(interp, "dbSNP"),
            }
        )
json.dump(
    {
        "flag_seen_by_this_process": CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH,
        "served": len(replay.served),
        "misses": len(replay.misses),
        "rows": rows,
    },
    open(out_path, "w"),
    indent=1,
    sort_keys=True,
)
print(
    "flag",
    CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH,
    "served",
    len(replay.served),
    "misses",
    len(replay.misses),
    "rows",
    len(rows),
)
