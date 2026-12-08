# ruff: noqa: F811, F401, F403, E402, E731, E741, PGH004, B018
"""QA area 10 (pipeline): large FASTQ / VCF timing and peak RSS. Usage: python perf_pipeline.py fastq|vcf N"""

import gzip
import os
import random
import resource
import sys
import tempfile
import time

mode, n = sys.argv[1], int(sys.argv[2])
root = os.path.join(os.path.dirname(__file__), "..", "..")
random.seed(1)
d = tempfile.mkdtemp(dir="/var/tmp")
if mode == "fastq":
    sys.path.insert(0, os.path.join(root, "kim_pipeline"))
    from pipeline.fastq.validator import FastqValidator

    def gen(path, mate):
        with gzip.open(path, "wt", compresslevel=1) as f:
            for i in range(n):
                s = "".join(random.choices("ACGT", k=150))
                f.write(f"@read{i}/{mate}\n{s}\n+\n{'I' * 150}\n")

    t = time.time()
    gen(d + "/1.fastq.gz", 1)
    gen(d + "/2.fastq.gz", 2)
    g = time.time() - t
    sz = (os.path.getsize(d + "/1.fastq.gz") + os.path.getsize(d + "/2.fastq.gz")) / 1e6
    t = time.time()
    FastqValidator().validate_paired(d + "/1.fastq.gz", d + "/2.fastq.gz")
    v = time.time() - t
    print(
        f"FASTQ paired {n} read-pairs x150bp  gz_size={sz:.0f}MB  validate={v:.1f}s  peakRSS={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f}MB"
    )
else:
    sys.path.insert(0, os.path.join(root, "geper"))
    from pipeline.vcf_parser import VCFParser

    p = d + "/big.vcf"
    with open(p, "w") as f:
        f.write("##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n")
        for i in range(n):
            f.write(f"{1 + i % 22}\t{1000 + i}\t.\tA\tG\t50\tPASS\t.\n")
    t = time.time()
    v = VCFParser(p).parse()
    e = time.time() - t
    print(
        f"VCF {n} records  size={os.path.getsize(p) / 1e6:.0f}MB parse={e:.1f}s ({n / e:.0f} rec/s) parsed={len(v)} peakRSS={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f}MB"
    )
