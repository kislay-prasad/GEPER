# ruff: noqa: E402  (the imports must follow the sys.path set-up and the environment defaults)
"""LIVE GRCh37 run of the real GeperPipeline (the engine class main.py builds), model weights NOT loaded (same disclosure as the
protected C3 driver: no GPU/weights here), real network for ClinVar/dbSNP/gnomAD/Ensembl/UniProt/InterPro/... The PIPE-08 flag is
whatever the process environment says; this script never sets or patches it.
usage: live_run.py OUTDIR VCFLINES_FILE   (VCFLINES_FILE: one 'chrom-pos-ref-alt' per line)"""

import json
import os
import pathlib
import sys
import time
import traceback
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "geper"))
out, listfile = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
ASSEMBLY = os.environ.get("W7_ASSEMBLY", "GRCh37")  # GRCh37 (default) or GRCh38 (parity control run)
os.environ.setdefault("GEPER_CACHE_DIR", os.path.join(out, "cache"))
from config import CONFIG
from utils.exceptions import ModelLoadError
import pipeline.orchestrator as orch


def _no_weights(self):
    raise ModelLoadError("AI model weights are not loaded in this comparison (no GPU / no weights in the sandbox)")


_keep = {
    k for k in os.environ.get("W7_KEEP_MODELS", "").split(",") if k
}  # models left REAL (e.g. alphamissense: a lookup table)
for _key, cls in orch.MODEL_REGISTRY.items():
    if _key not in _keep:
        mock.patch.object(cls, "_load_impl", _no_weights).start()
print("models left real:", sorted(_keep) or "none", flush=True)
vcf = os.path.join(out, "input.vcf")
with open(vcf, "w") as fh:
    fh.write(f"##fileformat=VCFv4.2\n##reference={ASSEMBLY}\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n")
    for line in open(listfile):
        line = line.strip()
        if not line:
            continue
        c, p, r, a = line.split("-", 3)
        fh.write(f"{c}\t{p}\t.\t{r}\t{a}\t.\t.\t.\n")
print(
    "assembly:", ASSEMBLY, "| PIPE-08 flag seen by this process:", CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH, flush=True
)
t0 = time.time()
status = {"flag": CONFIG.dbsnp.GRCH37_PREV_ASSEMBLY_MATCH, "aborted": None}
try:
    from pipeline.orchestrator import GeperPipeline

    p = GeperPipeline(
        assembly=ASSEMBLY,
        output_dir=os.path.join(out, "run"),
        ai_only=True,
        enable_profiling=False,
        blast_disk_cache=False,
        blast_enable_prefetch=False,
        mmsplice_enable_prefetch=False,
    )
    p.run(vcf, resume=False)
except BaseException as exc:
    status["aborted"] = f"{type(exc).__name__}: {str(exc)[:500]}"
    traceback.print_exc(limit=8)
status["seconds"] = round(time.time() - t0, 1)
json.dump(status, open(os.path.join(out, "status.json"), "w"), indent=1)
print("DONE", status, flush=True)
