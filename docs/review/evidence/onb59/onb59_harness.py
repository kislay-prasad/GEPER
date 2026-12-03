"""ONB-59 real-model validation harness.

Runs ONE real GEPER model class (geper/models/* or geper/pipeline/models/*_plugin.py) through its
real load() + predict() (i.e. the real _load_impl/_infer_impl, real integrity checks, real download
code), twice in the same process on identical input, and writes a JSON record.

usage: python onb59_harness.py <model> <tag> <out_dir>
  model in: hyenadna | rna_fm | esm2 | splicebert | spliceformer | mmsplice
No stand-in engine, no mocks, no GEPER_ALLOW_STANDIN_ENGINE.
"""

import hashlib
import json
import os
import platform
import random
import resource
import sys
import time

import numpy as np
import torch

model_name, tag, out_dir = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out_dir, exist_ok=True)


def rss_mb():
    with open("/proc/self/status") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024.0
    return None


def peak_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0  # Linux: KiB


def synth_dna(n, seed):
    rng = random.Random(seed)
    return "".join(rng.choice("ACGT") for _ in range(n))


# Fixed, deterministic synthetic inputs (documented in the report as synthetic, not biological claims).
DNA_4096 = synth_dna(4096, 5901)
RNA_240 = synth_dna(240, 5902)
# GFP-like protein typed from memory as an arbitrary valid amino-acid string; its identity is immaterial.
PROT = (
    "MSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKF"
    "EGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITHGMDELYK"
)
SPL_REF = synth_dna(1000, 5903)
_c = len(SPL_REF) // 2
SPL_ALT = SPL_REF[:_c] + {"A": "C", "C": "G", "G": "T", "T": "A"}[SPL_REF[_c]] + SPL_REF[_c + 1 :]
SPF_REF = synth_dna(10000, 5904)
_c2 = len(SPF_REF) // 2
SPF_ALT = SPF_REF[:_c2] + {"A": "C", "C": "G", "G": "T", "T": "A"}[SPF_REF[_c2]] + SPF_REF[_c2 + 1 :]

rec = {
    "model": model_name,
    "tag": tag,
    "torch": torch.__version__,
    "torch_threads": torch.get_num_threads(),
    "cpu_count": os.cpu_count(),
    "platform": platform.platform(),
    "python": sys.version.split()[0],
    "device_cuda_available": torch.cuda.is_available(),
}
try:
    import transformers

    rec["transformers"] = transformers.__version__
except Exception:  # noqa: BLE001
    pass

rss0 = rss_mb()
t0 = time.time()
if model_name == "hyenadna":
    from models.hyenadna import HyenaDNAModel as Cls

    obj = Cls()
    args, kwargs = (DNA_4096,), {}
    rec["input"] = {"kind": "synthetic DNA", "len": len(DNA_4096), "sha256": hashlib.sha256(DNA_4096.encode()).hexdigest()}
elif model_name == "rna_fm":
    from models.rna_fm import RNAFMModel as Cls

    obj = Cls()
    args, kwargs = (RNA_240,), {}
    rec["input"] = {"kind": "synthetic RNA(ACGT->ACGU in model)", "len": len(RNA_240), "sha256": hashlib.sha256(RNA_240.encode()).hexdigest()}
elif model_name == "esm2":
    from models.esm2 import ESM2Model as Cls

    obj = Cls()
    args, kwargs = (PROT,), {}
    rec["input"] = {"kind": "protein", "len": len(PROT), "sha256": hashlib.sha256(PROT.encode()).hexdigest()}
elif model_name == "splicebert":
    os.environ["GEPER_ENABLE_SPLICEBERT"] = "true"
    from pipeline.models.splicebert_plugin import SpliceBERTPlugin as Cls

    obj = Cls()
    args, kwargs = (SPL_REF, SPL_ALT), {"strand": "+"}
    rec["input"] = {"kind": "synthetic ref/alt SNV window", "len": len(SPL_REF), "ref_sha256": hashlib.sha256(SPL_REF.encode()).hexdigest(), "alt_sha256": hashlib.sha256(SPL_ALT.encode()).hexdigest()}
elif model_name == "spliceformer":
    from pipeline.models.spliceformer_plugin import SpliceFormerPlugin as Cls

    obj = Cls()
    args, kwargs = (SPF_REF, SPF_ALT), {"strand": "+"}
    rec["input"] = {"kind": "synthetic ref/alt SNV window", "len": len(SPF_REF), "ref_sha256": hashlib.sha256(SPF_REF.encode()).hexdigest(), "alt_sha256": hashlib.sha256(SPF_ALT.encode()).hexdigest()}
elif model_name == "mmsplice":
    from pipeline.models.mmsplice.loader import MMSpliceModel as Cls

    obj = Cls()
    MMS = synth_dna(400, 5905)  # 100 nt intron + 200 nt exon + 100 nt intron, synthetic
    args, kwargs = (MMS,), {"overhang": (100, 100)}
    rec["input"] = {"kind": "synthetic overhanged-exon window", "len": len(MMS), "overhang": [100, 100], "sha256": hashlib.sha256(MMS.encode()).hexdigest()}
else:
    raise SystemExit("unknown model")

rec["class"] = f"{Cls.__module__}.{Cls.__name__}"
rec["is_available"] = bool(Cls.is_available())
rec["import_seconds"] = round(time.time() - t0, 3)

t1 = time.time()
obj.load()
rec["load_seconds"] = round(time.time() - t1, 3)
rec["rss_mb_after_load"] = round(rss_mb(), 1)
rec["peak_rss_mb_after_load"] = round(peak_mb(), 1)
rec["rss_mb_before"] = round(rss0, 1)
if model_name == "mmsplice":
    n_params = sum(int(m.count_params()) for m in obj._keras_models.values())
    rec["param_dtype"] = "keras (see tensorflow version)"
    import tensorflow as _tf
    import keras as _k
    rec["tensorflow"] = _tf.__version__
    rec["keras"] = _k.__version__
else:
    n_params = sum(p.numel() for p in obj.model.parameters())
rec["n_parameters"] = int(n_params)
if model_name != "mmsplice":
    rec["param_dtype"] = str(next(obj.model.parameters()).dtype)
meta = obj.metadata().__dict__ if hasattr(obj, "metadata") and callable(getattr(obj, "metadata", None)) else None


def flatten(res):
    """Collect every float in the result (excluding the meta/timing block) into one float64 vector."""
    vals = []

    def walk(x):
        if isinstance(x, bool):
            return
        if isinstance(x, (int, float)):
            vals.append(float(x))
        elif isinstance(x, (list, tuple)):
            for y in x:
                walk(y)
        elif isinstance(x, dict):
            for k in sorted(x):
                if k == "meta":
                    continue
                walk(x[k])

    walk(res)
    return np.array(vals, dtype=np.float64)


runs = []
vecs = []
for i in (1, 2):
    t = time.time()
    res = obj.predict(*args, **kwargs)
    wall = time.time() - t
    vec = flatten(res)
    vecs.append(vec)
    runs.append(
        {
            "run": i,
            "predict_wall_seconds": round(wall, 4),
            "n_floats": int(vec.size),
            "finite": bool(np.isfinite(vec).all()),
            "output_sha256": hashlib.sha256(vec.tobytes()).hexdigest(),
            "min": float(vec.min()),
            "max": float(vec.max()),
            "mean": float(vec.mean()),
            "std": float(vec.std()),
            "first8": [float(v) for v in vec[:8]],
            "non_float_summary": {k: v for k, v in res.items() if k in ("classification", "embedding_dim", "num_tokens", "num_residues", "truncated", "score", "confidence")},
        }
    )
    np.save(os.path.join(out_dir, f"{model_name}_{tag}_run{i}.npy"), vec)
    if i == 1:
        rec["first_result_keys"] = sorted(res.keys())
        rec["first_result_meta"] = res.get("meta")
rec["runs"] = runs
rec["within_process_max_abs_diff_run1_vs_run2"] = float(np.max(np.abs(vecs[0] - vecs[1]))) if vecs[0].size == vecs[1].size else None
rec["within_process_bitwise_equal"] = bool(np.array_equal(vecs[0], vecs[1]))
rec["rss_mb_end"] = round(rss_mb(), 1)
rec["peak_rss_mb"] = round(peak_mb(), 1)
rec["total_wall_seconds"] = round(time.time() - t0, 3)
with open(os.path.join(out_dir, f"{model_name}_{tag}.json"), "w") as fh:
    json.dump(rec, fh, indent=2, default=str)
print(json.dumps({k: rec[k] for k in ("model", "tag", "load_seconds", "peak_rss_mb", "n_parameters", "within_process_bitwise_equal")}, default=str))
