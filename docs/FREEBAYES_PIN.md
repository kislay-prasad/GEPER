# FreeBayes: pinned, checksum-verified build

Kim calls variants with **FreeBayes only** (no fallback caller; `kim_pipeline/pipeline/variant_calling/freebayes_runner.py`). This file records
how the binary used for the real-caller tests was obtained, and why it can be trusted.

| Item | Value |
|---|---|
| Version | 1.3.10 (`freebayes --version` -> `version:  v1.3.10`) |
| Source | `https://github.com/freebayes/freebayes/releases/download/v1.3.10/freebayes-1.3.10-src.tar.gz` |
| Source sha256 (pinned in `scripts/build_freebayes.sh`) | `f828738176b38987d40cd8180d68d77af90163384f4ed9a16bb05cfa2fdb5a71` |
| Independent pin | the bioconda recipe `recipes/freebayes/meta.yaml` (version 1.3.10) carries the same sha256; it was read from `raw.githubusercontent.com` and compared |
| Build | `scripts/build_freebayes.sh <prefix>`: downloads the tarball, **aborts on any checksum mismatch**, compiles with Meson/Ninja (release), checks the built binary reports `v1.3.10` |
| Build deps (OS packages) | `build-essential meson ninja-build pkg-config zlib1g-dev liblzma-dev libhts-dev libwfa2-dev libsimde-dev` |

## Why built from source, and what was NOT done

* No downloaded binary was executed or installed. An attempt to run the project's prebuilt static release binary was refused by the
  environment's security policy; it was not worked around. The source tarball is data until it has been verified; only the binary compiled
  here from the verified source is ever run.
* The build uses FreeBayes' own vendored vcflib/SeqLib/fastahack/smithwaterman (`-Dprefer_system_deps=false`). **Do not link the distro's
  libvcflib**: a first build against Ubuntu's vcflib 1.0.9 produced a binary that aborts with a `std::vector` bounds assertion as soon as an
  alternate allele is genotyped (a version mismatch with the vcflib this FreeBayes release was written for). The vendored build calls
  variants correctly on the same data.
* The compiled binary's sha256 depends on the toolchain, so it is not pinned in the repository. Build output on this sandbox
  (Ubuntu 24.04, g++ 13, meson 1.12.1): `0bd0b7bf19f95a313a7c08da86e1ab0d678dde7a43e786f8b64c7ce020545ac4` (identical across two builds, i.e.
  reproducible on the same toolchain). The binary is never committed.
* The repository's full (non-slim) `Dockerfile` builds FreeBayes from the upstream git tag; that path is unchanged and was not rebuilt here.

## Using it

    scripts/build_freebayes.sh "$HOME/.local/geper-tools"
    export PATH="$HOME/.local/geper-tools/bin:$PATH"
    PYTHONPATH=kim_pipeline:. pytest kim_pipeline/tests/test_freebayes_real.py kim_pipeline/tests/test_coverage_breadth.py

Without `freebayes` on `PATH` those tests skip with an explicit reason; they never substitute another caller.

## What the real-caller tests prove (and do not)

`kim_pipeline/tests/test_freebayes_real.py` (19 tests): on a deterministic synthetic sample (a pseudo-random reference plus transitions at
known positions) the real aligner + real FreeBayes + bcftools normalisation/filter recover **exactly** the injected SNVs (no missed, no extra
call, hom-alt genotype); a reference-identical sample yields a valid *empty* result; a BAM of another sample, a corrupt BAM and a failing
FreeBayes process are errors (never an empty VCF, no completion recorded); the VCF validator rejects empty, binary, truncated, wrong-sample,
multi-sample, bad POS/REF, short-record, foreign-contig and past-contig-end files and accepts header-only and well-formed ones.
This is a software test on synthetic data: it says nothing about FreeBayes' accuracy on real genomes (indels, structural variants,
low-complexity regions, runtime at scale).
