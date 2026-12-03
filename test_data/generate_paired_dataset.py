#!/usr/bin/env python3
"""Generate a SIMULATED paired-end FASTQ set (R1/R2) from the real rCRS for the Kim -> GEPER bridge.

These are simulated reads, not sequencing data: a fixed 16,569 bp reference (the same one reference.fasta carries), fragments tiled
across it, 2 x 150 bp, R2 the reverse complement of the fragment end, Phred 40 with rare Phred 20 error bases. They exist so the
paired-end path (`--r1 --r2`) of bridge/run_combined.py can be run end to end with a known, real mitochondrial variant per sample.
Nothing here is evidence of clinical performance.

    python3 generate_paired_dataset.py OUT_DIR SAMPLE_NAME POS:REF>ALT [POS:REF>ALT ...]
    python3 generate_paired_dataset.py OUT_DIR NEGATIVE            # no variant (reference reads)

Deterministic: the seed is derived from SAMPLE_NAME. Writes OUT_DIR/SAMPLE_NAME_R1.fastq and _R2.fastq and copies nothing else.
"""

from __future__ import annotations

import hashlib
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
READ = 150
FRAGMENT = 300
STEP = 9
ERR = 0.001
BASES = "ACGT"


def load_reference() -> str:
    """The delivered reference.fasta (position 3107 already resolved), so reads and reference cannot disagree."""
    lines = (HERE / "reference.fasta").read_text().splitlines()
    return "".join(x.strip() for x in lines if not x.startswith(">")).upper()


def revcomp(s: str) -> str:
    return s.translate(str.maketrans("ACGT", "TGCA"))[::-1]


def parse_variant(text: str) -> tuple[int, str, str]:
    m = re.fullmatch(r"(\d+):([ACGT])>([ACGT])", text)
    if not m:
        raise SystemExit(f"bad variant {text!r}; expected POS:REF>ALT, e.g. 3243:A>G")
    return int(m.group(1)), m.group(2), m.group(3)


def noisy(rng: random.Random, window: str) -> tuple[str, str]:
    bases, quals = [], []
    for b in window:
        if rng.random() < ERR:
            b = rng.choice([x for x in BASES if x != b])
            quals.append("5")
        else:
            quals.append("I")
        bases.append(b)
    return "".join(bases), "".join(quals)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    out, name, variants = Path(argv[0]), argv[1], argv[2:]
    out.mkdir(parents=True, exist_ok=True)
    ref = load_reference()
    donor = list(ref)
    if variants != [] and name.upper() != "NEGATIVE":
        for text in variants:
            pos, r, a = parse_variant(text)
            if donor[pos - 1] != r:
                raise SystemExit(f"reference base at {pos} is {donor[pos - 1]}, not {r}")
            donor[pos - 1] = a
    donor_s = "".join(donor)
    rng = random.Random(int(hashlib.sha256(name.encode()).hexdigest()[:12], 16))
    n1 = n2 = 0
    with open(out / f"{name}_R1.fastq", "w") as f1, open(out / f"{name}_R2.fastq", "w") as f2:
        for i, start in enumerate(range(0, len(donor_s) - FRAGMENT + 1, STEP)):
            frag = donor_s[start : start + FRAGMENT]
            if i % 2:  # alternate which strand the fragment is read from
                frag = revcomp(frag)
            s1, q1 = noisy(rng, frag[:READ])
            s2, q2 = noisy(rng, revcomp(frag)[:READ])
            f1.write(f"@{name}.{i:05d}/1\n{s1}\n+\n{q1}\n")
            f2.write(f"@{name}.{i:05d}/2\n{s2}\n+\n{q2}\n")
            n1 += 1
            n2 += 1
    print(f"{name}: {n1} read pairs, variants={variants if name.upper() != 'NEGATIVE' else []}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
