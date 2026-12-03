"""ONB-59: cross-process reproducibility summary. usage: python onb59_compare.py <raw_dir> <out_json>
For each model compares the saved float64 output vectors of processes A, B, C (each process ran predict twice)."""

import hashlib
import itertools
import json
import os
import sys

import numpy as np

raw, out = sys.argv[1], sys.argv[2]
models = ["hyenadna", "rna_fm", "esm2", "splicebert", "spliceformer", "mmsplice"]
summary = {}
for m in models:
    vecs = {}
    recs = {}
    for t in "ABC":
        jp = os.path.join(raw, f"{m}_{t}.json")
        if not os.path.exists(jp):
            continue
        recs[t] = json.load(open(jp))
        for i in (1, 2):
            vecs[f"{t}{i}"] = np.load(os.path.join(raw, f"{m}_{t}_run{i}.npy"))
    if not vecs:
        summary[m] = "no runs"
        continue
    pairs = {}
    for a, b in itertools.combinations(sorted(vecs), 2):
        va, vb = vecs[a], vecs[b]
        pairs[f"{a}_vs_{b}"] = {
            "max_abs_diff": float(np.max(np.abs(va - vb))) if va.shape == vb.shape else None,
            "bitwise_equal": bool(np.array_equal(va, vb)),
        }
    summary[m] = {
        "vector_hashes": {k: hashlib.sha256(v.tobytes()).hexdigest() for k, v in vecs.items()},
        "n_floats": {k: int(v.size) for k, v in vecs.items()},
        "all_bitwise_equal": all(p["bitwise_equal"] for p in pairs.values()),
        "worst_max_abs_diff": max(p["max_abs_diff"] for p in pairs.values()),
        "pairs": pairs,
        "load_seconds": {t: r["load_seconds"] for t, r in recs.items()},
        "peak_rss_mb": {t: r["peak_rss_mb"] for t, r in recs.items()},
    }
json.dump(summary, open(out, "w"), indent=2)
for m, s in summary.items():
    if isinstance(s, dict):
        print(m, "all_bitwise_equal=", s["all_bitwise_equal"], "worst_max_abs_diff=", s["worst_max_abs_diff"])
    else:
        print(m, s)
