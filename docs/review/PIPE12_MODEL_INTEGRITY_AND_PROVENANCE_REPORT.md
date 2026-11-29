# PIPE-12 model and artefact integrity: live verification and provenance report

Written by verification worker V4, 2026-11-28 (UTC 22:44 to about 23:35; read-only against the repository). **Edited by closure worker W4 on 2026-11-29**
(blocker B10): the V4 measurements below are kept as measured on 2026-11-28; every place where W4 moved a status or added a result is marked **W4**, and section 11 is
the W4 closure record (what changed, with exact commands and results). W4 changed repository files; they are listed in section 11.1. Companion to `PIPE12_AUTHENTICITY_ASSESSMENT.md` (the earlier desk assessment, which this report re-checks against the live hosts) and
`docs/MODEL_CHECKPOINT_INTEGRITY.md`. Covers PIPE-12 (pinned references for models and tools), PIPE-07 (Ensembl build handling) and PIPE-16 (BLAST cache
identity and remote deadline). Nothing here is a clinical validation, a legal opinion, an independent assessment or a statement that a model is scientifically
good: authenticity and integrity are not validity.

Raw outputs and the scripts that produced them: `/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify/V4_evidence/`
(ephemeral scratch area, not part of the repository; the commands are listed below so every result can be reproduced).

## 1. Results at a glance

| Issue | Classification | Basis |
|---|---|---|
| PIPE-12 | **FIXED BUT NOT VERIFIED** (W4, 2026-11-29: engineering items closed, three items still outside engineering's reach) | The integrity mechanism works and was verified end to end (section 4), re-run on the final tree by W4 (section 11.8). **Closed by W4**: ESM-2 and Evo 2 pinned from verified revisions and wired (11.2, 11.3); AlphaMissense reuse re-hashes the bytes and carries SHA-256 pins (11.4); the two SourceForge transcriptomes re-hashed (11.5); SPiP's R packages pinned by SHA-256, opt-in gated and verified before `R CMD INSTALL` (11.5); the manifest identity and every used digest are stamped in the run document (11.7). **Still open**: (a) no second person on another network has re-derived the digests (the lead spawns that verifier; protocol and script: `PIPE12_SECOND_REVIEWER_PROTOCOL.md`; NOT done); (b) no weight is publisher-authenticated (external: needs publisher signatures that do not exist); (c) Evo 2: the 13 GB file was not re-hashed by W4 and a GPU load was not run; (d) SPiP end to end (R and the R installs) was not run (no R here). |
| OPS-N04 | **FIXED, NOT VERIFIED** (W4) | Hash-pinned lock `geper/requirements-model-stack.lock` (122 requirements, every file hashed) produced; installed with `--require-hashes` in a temporary venv: installed set equals the lock; Dockerfile now installs it (11.6). Not done: no image was built (Docker is another worker's), the CI workflow still installs unhashed, and the register's decision on WHICH DATE's resolution is the validated baseline is open. |
| PIPE-07 | **FIXED AND VERIFIED** | Build parameter honoured end to end against the real Ensembl service for both builds; guard refuses a real wrong-build answer; real MMSplice scoring identical on GRCh37 and GRCh38 coordinates (section 8). Not run, by instruction: the protected C3 engine test. |
| PIPE-16 | **FIXED AND VERIFIED** | Tests plus negative controls plus one real NCBI qblast under the deadline logic (section 9). Residual by design: remote `nt` has no readable version, bounded by a 30-day expiry. |

Trust categories **as of V4, 2026-11-28** (49 pinned artefacts and 2 unpinned ones; definitions in section 2) and **final, after W4, 2026-11-29** (62 pinned artefacts, none unpinned):

| Category | V4 count | **Final count (W4)** | Artefacts (final) |
|---|---:|---:|---|
| 1 publisher-authenticated | 0 weights | **0** weights or data | (code only, not in the manifest: 56 PyPI packages of the lock have a PEP 740 attestation, all 65 attested wheel files verified by W4, 11.9) |
| 2 independently cross-checked | 16 | **22** | SpliceFormer 10 (GitHub and Zenodo), MMSplice 6 members (PyPI wheel and GitHub blobs), **AlphaMissense 2 (GCS and Zenodo record 10813168), CRAN R packages 4 (CRAN and the Debian archive)** |
| 3 same-origin checksum | 15 | **22** | SpliceBERT archive 1, Enformer 2, Borzoi 2, HyenaDNA 2, RNA-FM and mRNA-FM 2, SPiP 6, **ESM-2 5, Evo 2 1, CRAN `codetools` 1** |
| 4 trust-on-first-use | 18 | **18** | SpliceBERT per-member digests |
| 5 unpinned or unavailable | 2 | **0** | (was: ESM-2 `model.safetensors`, Evo 2 `evo2_7b_base.pt`) |

Notes (W4). **AlphaMissense** is category 2 because the two catalogues are also served by a second host, Zenodo record 10813168 ("Predictions for AlphaMissense", creators Jun Cheng et al., Google DeepMind), with identical md5 and size, and W4 streamed both files from
Zenodo: SHA-256 equal to the GCS-derived pins (11.4). The deposit is under the authors' names but its depositor was not verified, so it is a second host, not a signature. **CRAN packages**: CRAN publishes only an MD5; the Debian archive serves the same tarballs byte for byte as
its upstream sources (11.5). Category 2 here, as everywhere in this report, means "two hosts agree", not "authenticated"; for SpliceFormer both hosts are the author's own accounts.
Rows 2 to 4 sum to 62 (22 + 22 + 18); category 1 is empty for weights and data.

The earlier assessment counted the 18 SpliceBERT members with the same-origin group (33 = 15 + 18). I separate them because the host (Zenodo) publishes a
digest for the archive only; the member digests were computed by GEPER from the archive. They are covered by the archive digest (any member change changes
the archive), and I re-derived all 18 from a fresh download.

## 2. Method and the five categories

Everything below was measured in this session against the live hosts; nothing is quoted from memory. For each manifest artefact I (a) read the pin
(`geper/pipeline/models/checkpoint_manifest.json`, schema 1), (b) asked the hosting service for its own metadata (Hugging Face tree API at the pinned
revision, PyPI JSON, Zenodo records API, SourceForge listing, GitHub through git), (c) re-derived the SHA-256 from bytes by a separate download where the
transfer was practical, (d) looked for a second independent source and (e) ran the repository's own loader against the real file.

* **1 publisher-authenticated**: a signature or attestation by the publisher, verified by me with a key or identity I can name.
* **2 independently cross-checked**: two different hosts agree on the digest. I note when both hosts are controlled by the same authors.
* **3 same-origin checksum**: the digest comes from the host that serves the file (HF LFS oid, PyPI JSON, Zenodo md5, SourceForge listing, a git blob oid on the
  same GitHub).
* **4 trust-on-first-use**: the digest in the repository was computed locally and no host publishes one for that file.
* **5 unpinned or unavailable**.

A hash that GEPER (or I) computed is never described as publisher authentication. A match proves "these are the bytes GEPER pinned", not "these are the
bytes the authors released". The one cryptographic publisher check that exists anywhere in this stack is the Sigstore attestation of a code package.

## 3. What is pinned, verified, and where

### 3.1 Per-family table

"Verified at" lists the code location of each gate: **D** = after download and before the file takes its real name or is extracted, **R** = on every reuse of a
cache, **L** = immediately before the parser (`torch.load`, `from_pretrained`, Keras `load_model`, execution of `layers.py`, R `load()`). All line numbers are in
`/home/user/GEPER`.

| Family (artefacts) | Pinned URL or repository | Immutable revision pinned | Pin recorded in | Verified at | Live check (2026-11-28) |
|---|---|---|---|---|---|
| SpliceFormer (10 `transformer_encoder_40k_171022_N`) | `raw.githubusercontent.com/benniatli/Spliceformer/<sha>/Results/PyTorch_Models/...` | git commit `2c225dc23794007d7fc0db6b710b5addf2330303` (`spliceformer/loader.py:48`, `config.py:2379-2380`); lightweight tag `v1.0.0` = same commit, `main` has moved to `875b6a00` | manifest 10 entries; loader `APPROVED_SOURCE_REFS` | D `spliceformer/loader.py:182`; R+L `:217`; unapproved ref refused `:55-62,148-165` | commit and tag resolve (git ls-remote); 10/10 bytes == Zenodo 14019451 and == GitHub raw at the commit |
| SpliceBERT (archive + 18 members, 3 checkpoints x 6 files) | `zenodo.org/record/7995778/files/models.tar.gz` | Zenodo record 7995778 (revision 2, last modified 2023-06-02); default checkpoint `SpliceBERT.1024nt` | manifest archive + 18 + 3 bundles | D archive digest before extraction `splicebert/loader.py:164`; extracted files `:189`; R `is_checkpoint_cached` `:104-120`; L `:259` | md5 `a51911d7...` == Zenodo; sha256 `2d07fb04...6662` == pin; 18/18 members == pins; no unsafe member names |
| HyenaDNA (`config.json`, `weights.ckpt`) | `huggingface.co/LongSafari/hyenadna-medium-450k-seqlen` | HF commit `820fe013ec58c0f87f8caba21af0c48fdc8d0ddd` (`models/hyenadna.py:116`, checked out at `:399-412`); code commit `d553021b483b82980aa4b868b37ec2d4332e198a` (Dockerfile:404-407) | manifest 2 + bundle | D and R `models/hyenadna.py:435` (bundle verify after clone and on reuse; a bad fresh clone is deleted); L before `torch.load` `:449` | LFS oid == pin; `main` == pinned commit; the repo's vendored `geper/hyena-dna/standalone_hyenadna.py` is byte-identical to upstream at `d553021b` (sha256 `9121af5e...`) |
| RNA-FM and mRNA-FM (2 `.pth`) | `huggingface.co/cuhkaih/rnafm` | HF commit `91d4a46d28d8054a7b429955e8fc0c253ba0afd6` (`models/rna_fm.py:143`, approved-set `:144`) | manifest 2 | R `models/rna_fm.py:602`; D mirror copy `:657` (a bad copy is deleted); torch.hub route prefetched and verified `:416-421`; weights-only unpickling forced `:440-488` | LFS oids == pins; `main` == pinned; upstream CUHK URL still 403; no second source |
| Enformer (`config.json`, `pytorch_model.bin`) | `huggingface.co/EleutherAI/enformer-official-rough` (community port by an individual) | HF commit `affe5713ae9017460706a44108289b13c5fee16c` (`enformer_plugin.py:80`) | manifest 2 | D, R and L-before-`from_pretrained` via `checkpoint_integrity.verify_hf_files` (`enformer_plugin.py:278`, `checkpoint_integrity.py:368-413`); transformers 4.56.2 reads the `.bin` with `weights_only=True` | LFS oid == pin; `main` == pinned; no second source; not byte-comparable with DeepMind's original |
| Borzoi (`config.json`, `model.safetensors`) | `huggingface.co/johahi/borzoi-replicate-0` (community port; the code allows any `johahi/` repo but only this one has a digest) | HF commit `521db103372769581b8d1d616e6a3b496da490c5` (`borzoi_plugin.py:82`) | manifest 2 | D, R, L via `verify_hf_files` (`borzoi_plugin.py:293`); safetensors is not executable | LFS oid == pin; `main` == pinned; no second source |
| MMSplice (5 `.h5` + `layers.py`) | PyPI `mmsplice==2.4.0` wheel | wheel sha256 `d70a3a281b9433b89e6a8612cc2ca2611f54c35b90f46e16772b2868ec94b60a` (Dockerfile:358-359, `mmsplice/loader.py:75-77`); version refusal `:98-107` | manifest 6 | L: all six files verified before `layers.py` is executed and before Keras loads them (`mmsplice/loader.py:441-443`); runtime fallback installs with `--require-hashes --no-deps` (`:82-84`) | PyPI JSON wheel and sdist digests == pins and == my `pip download --no-cache-dir`; wheel members == pins == GitHub blobs at `gagneurlab/mmsplice@31513da`; no GitHub tag for 2.4.0 |
| SPiP, GitHub files (4 `.RData`) | `raw.githubusercontent.com/LBGC-CFB/SPiP/<sha>/RefFiles/...` | git commit `cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0` (`spip/loader.py:76`, `_GITHUB_RAW_BASE`); `master` still points at it | manifest 4 | D `spip/loader.py:186`; R `:245`; movable refs refused (`require_pinned_github_url`, `:80`) | raw and git blobs at the commit == pins; the vendored R sources (`vendor/SPiPv2.1_main.r`, `VPN_table.txt`, `VPP_table.txt`, libs) are identical to upstream at the commit after CRLF to LF normalisation |
| SPiP, SourceForge (2 transcriptomes) | `sourceforge.net/projects/splicing-prediction-pipeline/files/transcriptome/<f>/download` | **none** (the URL carries no version) | manifest 2 | D and R as above | SourceForge's own listing sha256 == pins. **W4 re-hashed both files in full** (11.5): hg19 by 12 parallel Range requests and again by one plain stream, hg38 by Range requests (and one plain stream, see 11.5): all equal the pins. Still no immutable identifier |
| ESM-2, 5 files (`model.safetensors`, `config.json`, `special_tokens_map.json`, `tokenizer_config.json`, `vocab.txt`) | `huggingface.co/facebook/esm2_t33_650M_UR50D` (HTTP 307 to `biohub/esm2_t33_650M_UR50D`, same commit and digests under both names) | HF commit `08e4846e537177426273712802403f7ba8261b6c` (`models/esm2.py`, tip of `main` since 2023-03-21) | manifest 5 (**W4**) | D, R and L via `verify_hf_files(strict_snapshot=True)` (`models/esm2.py`); a planted extra file in the snapshot is refused; any other repo id or revision is refused before any network access | host LFS oid, V4's stream and W4's stream of the 2,609,506,392 bytes all `a08adabb...f4db0`; the four small files' git blob ids from the host equal the git blob ids of the bytes W4 downloaded under both names. The file is a conversion by the Hugging Face SFconvertbot, not Meta's upload (11.2) |
| Evo 2 `evo2_7b_base.pt` | `huggingface.co/arcinstitute/evo2_7b_base` | HF commit `074097e9dc788e8bfe045d6495b9f6153a7c6bfc` (`models/evo2.py::EVO2_PINNED_WEIGHTS`) | manifest 1 (**W4**) | GEPER fetches and verifies the file on every load, then gives it to the package through `Evo2(variant, local_path=...)`; any other variant is refused before any network access | host LFS oid in three places (API tree, git-lfs pointer at the pinned commit, `x-linked-etag`) == V4's full 13,006,429,947-byte stream `d8a0e775...ad29b`; two Range probes confirm the size. **W4 did not re-hash the 13 GB file** (11.3); a GPU load was not run |
| AlphaMissense catalogues (2 `.tsv.gz`) | `storage.googleapis.com/dm_alphamissense/AlphaMissense_<build>.tsv.gz` | GCS generation 1691073413649109 (hg38) and 1691073495414540 (hg19) | manifest 2 (**W4**) and `models/alphamissense.py::_CATALOGUE_PINS` (generation, MD5, SHA-256, size) | D: `?generation=`, MD5 header, then SHA-256 and size of the `.part`; **R: every process's first reuse re-hashes the BYTES** (11.4); `GEPER_ALPHAMISSENSE_*_URL/_LOCAL` overrides stay outside the pin by design | GCS JSON API and `x-goog-hash` MD5 == pins; **W4's SHA-256 of both full files** (11.4) == pins; **the same files at Zenodo record 10813168 have identical md5 and size** |
| Docker base `python:3.12-slim-bookworm@sha256:782412e8...` (Dockerfile:68, `clinical/Dockerfile.slim:52`) and `postgres:16@sha256:f1c3376c...` (docker-compose.clinical.yml:96) | Docker Hub | image digests | text | pulled by digest | both digests still resolve on registry-1.docker.io (HTTP 200, `Docker-Content-Digest` equals the pin). The `3.12-slim-bookworm` tag has since moved to `44cf1793...`, which is why the digest pin matters. Not signature-verified (category 3) |
| `borzoi-pytorch==0.5.1`, `enformer-pytorch==0.8.12`, `rna-fm==0.2.2`, `evo2==0.6.0`, `transformers==4.56.2`, `torch==2.7.1+cpu` and 116 more (code) | PyPI and download.pytorch.org | **W4: exact versions AND SHA-256 of every file** in `geper/requirements-model-stack.lock` (119 packages) | the lock; `Dockerfile` installs it with `--require-hashes --no-deps` | pip, at install time | installed in a temp venv: installed set == lock (11.6); PyPI file digests in section 3.2; 56 packages have PEP 740 attestations (11.9) |
| SPiP R packages `iterators`, `codetools`, `foreach`, `doParallel`, `randomForest` (**W4**) | `cran.r-project.org/src/contrib/<name>_<version>.tar.gz` (then `.../Archive/<name>/`) | exact CRAN versions in `spip/loader.py::CRAN_PACKAGE_PINS` | manifest 5 (`cran:<name>_<version>.tar.gz`, SHA-256 and MD5) | D: SHA-256 verified before `R CMD INSTALL`; install only if `GEPER_AUTO_INSTALL` allows | CRAN's own `PACKAGES` MD5sum == W4's MD5; Posit Package Manager snapshot 2026-11-28: all members identical except `DESCRIPTION` and `MD5` (11.5) |
| freebayes (tool, built in the image) | `github.com/freebayes/freebayes` | tag `v1.3.10` (lightweight tag = commit `b0d8efd9...`, Dockerfile:199-203) | text | none | tag resolves |

### 3.2 PyPI and attestations (code packages)

`scripts/pypi_meta.py` queried the PyPI JSON API and the PEP 740 integrity endpoint for each pinned package.

| Package | File sha256 (wheel) | PEP 740 attestation |
|---|---|---|
| mmsplice 2.4.0 | `d70a3a28...b60a` (== pin; sdist `e467f5a9...c0ed`) | none (404) |
| borzoi-pytorch 0.5.1 | `a7ed251e013e1eed320a3998ddb6484e7aab7fdf81d52755ad880ae7da0f26fa` | **yes**: publisher GitHub, repository `johahi/borzoi-pytorch`, workflow `publish.yml` |
| enformer-pytorch 0.8.12 | `6d939dc5...aea1` | none |
| rna-fm 0.2.2 | `4fff7289...e0b4` | none |
| evo2 0.6.0 | `9765a9dd...65f3` | none |
| transformers 4.56.2 | `79c03d0e...6dde` | none |
| torch 2.7.1 cp312 manylinux x86_64 | `c33360cf...1fc` | none |

`pypi-attestations 0.0.32 verify pypi --repository https://github.com/johahi/borzoi-pytorch pypi:borzoi_pytorch-0.5.1-py3-none-any.whl` printed `OK`; with a
wrong repository it printed `Verification failed: provenance was signed by repository "johahi/borzoi-pytorch", expected "someone-else/borzoi-pytorch"`. The
named identity is a GitHub Actions workflow of that repository (Sigstore). This verifies **the wheel**, which is code, and nothing in the build performs the
check: Dockerfile:316 pins the version only.

## 4. Loader integrity requirement, tested concretely

Requirement: a checkpoint is checked **before it is trusted at download time, on reuse of a cached copy, and before it is loaded into memory**. Each loader
was run in a temporary environment (torch 2.7.1+cpu, transformers 4.56.2, tensorflow-cpu 2.21.0, the repo's packages) with its **own code path against the real
file**, then tampered. `mock` objects only replaced the parser to count calls. Results (raw output in `out/e2e_*.txt`, `out/mmsplice_*.txt`):

| Loader | Download-time | Reuse of cache | Before load | Absent or unpinned pin |
|---|---|---|---|---|
| SpliceFormer | real download from the pinned commit verified; a response with wrong bytes leaves nothing under the real name | 1-byte flip in the cache refused (`CheckpointDigestMismatchError`), file kept | `torch.load` calls = 0 on the tampered file; real load into the vendored model OK (1,132,689 parameters) | unpinned checkpoint name: 0 network calls; refs `v1.0.0`, `main`, `875b6a00...`: refused, 0 network calls |
| SpliceBERT | archive verified before extraction; junk archive refused and removed; `filter="data"` extraction | `is_checkpoint_cached` refuses a tampered `pytorch_model.bin`, directory kept | `from_pretrained` not called on tampered files; real load OK (BertForMaskedLM, 19.7 M parameters) | unpinned checkpoint: 0 network calls |
| HyenaDNA | real git-lfs clone at the pinned revision verified | tampered `config.json` and tampered `weights.ckpt` refused, directory kept | `torch.load` calls = 0; real load OK | unmapped model name: 0 subprocess calls |
| RNA-FM | real fetch at the pinned revision (1.19 GB) verified | tampered cached file refused, not quarantined, kept | `torch.load` calls = 0; real load OK (99.5 M parameters) | unpinned variant refused before any read |
| Enformer | real fetch (1.0 GB) at the pinned revision verified; a bad fresh file is deleted | tampered blob refused, kept | `from_pretrained` calls = 0; real load OK (251 M parameters) | any other repo id: `CheckpointNotPinnedError`, 0 downloads |
| Borzoi | real fetch (743 MB) verified | tampered blob refused, kept | `from_pretrained` calls = 0; real load OK (186 M parameters) | any other repo id: refused, 0 downloads |
| MMSplice | wheel installed with `pip --require-hashes` (a one-digit change to the hash: install refused; no hash: refused) | tampered `layers.py` and tampered `Donor.h5` (copies of the real files) refused | `layers.py` exec calls = 0; real TensorFlow load of the 5 submodels from the pristine files OK; real scoring (section 8) | versions 2.3.0, 2.4.1 and missing refused |
| SPiP | 3 real GitHub files downloaded through the loader and verified; movable refs refused with 0 network calls | tampered cached `model.RData` refused by `prepare_runtime_dir`, file kept | (R `load()` not run: no R here) | unpinned genome: refused with 0 network calls |
| ESM-2, Evo 2 | n/a | n/a | refused with `CheckpointNotPinnedError`, `from_pretrained` calls = 0 | this is the fail-closed path |

Manifest validator: missing, empty, 63-hex and upper-case digests, an unknown id, and a `publisher_authenticated` claim without a signature record are all
refused (`out/failclosed.txt`). The 299-test PIPE-12 set passes in the repository's venv and in my venv. Fresh mutations (pytest plugins, repository
untouched): verify_file disabled -> 64 failed; any reference approved -> 65 failed; unpinned accepted -> 16 failed; unlisted files tolerated -> 2 failed.

## 5. Findings

### 5.1 The pins are authentic to their hosts, not to their publishers
Every pinned digest equals the hosting service's own value, and every re-derivation I ran equals the pin. That removes "the pin is wrong" and "the file
drifted" and nothing else. See sections 1 and 7 for who has not yet re-derived.

### 5.2 ESM-2 and Evo 2 (OPEN at V4; **CLOSED by W4 for the pins and the wiring**, see 11.2 and 11.3)
**W4 status:** both are pinned and wired; ESM-2 real load and tamper tests ran (11.8); Evo 2 was not re-hashed by W4 and a GPU load is not verified. The V4 text below is the historical finding.
Both are refused by design. I re-derived both host digests (section 3.1) but did **not** pin them: the register's NEXT ACTION calls for a reviewed change. A
complete ESM-2 pin also needs the loader to verify `config.json`, `tokenizer_config.json` and `special_tokens_map.json` and to fetch at the pinned revision
(switch `models/esm2.py:39-42` to `verify_hf_files`, as Enformer/Borzoi do). Until then ESM-2 cannot run, and the `Dockerfile.bridge-ready` ESM-2 seed
(`HF_HUB_CACHE=/app/model_cache_seed`) is not covered by any digest, so `scripts/verify_offline_models.py` cannot pass for ESM-2 once the loader refuses it.

### 5.3 AlphaMissense reuse is not integrity-checked (OPEN at V4; **FIXED AND VERIFIED by W4**, see 11.4)
**W4 status:** reuse re-hashes the bytes; V4's own substitution is a regression test and was re-run against the real 622 MB file (11.4, 11.8). The V4 text below is the historical finding.
`models/alphamissense.py:374-397` compares the MD5 recorded in the provenance sidecar with the pin on reuse. I wrote a 50-byte file of my own bytes next to a
sidecar claiming the pinned MD5; `_ensure_local_catalogue` returned the path ("Found existing cached AlphaMissense catalogue"). The file is a data table
(tabix-read), not executable, so this is an integrity gap, not a code-execution one, but it feeds a clinical evidence score. The files are only 0.6 GB (the
"about 9 GB" in the code comments and the register is wrong: live sizes 642,961,469 B and 622,293,310 B), so hashing on reuse is cheap. Recommendation: hash the file
on reuse, or record the digest in the manifest like the other artefacts. The register lists this file as an explicit exemption; no change was made.

### 5.4 SPiP (OPEN items at V4, product feature disabled in the image; **(a) and (b) closed by W4**, see 11.5)
**W4 status:** (a) both SourceForge files re-hashed, equal to the pins (the URL still has no immutable identifier); (b) the R packages are pinned by SHA-256, verified before `R CMD INSTALL`, and gated by `GEPER_AUTO_INSTALL`. Not verified: a real R install and a real SPiP run (no R in this environment). The V4 text below is the historical finding.
(a) The two SourceForge files have no immutable identifier and I could not re-hash them. SourceForge was reachable from this sandbox (contrary to the brief), but
the transfer ran at about 0.1 MB/s and the first attempt was reset; the listing's sha256 equals the pins (same host). (b) The R packages `foreach`,
`doParallel`, `randomForest` are installed from `cloud.r-project.org` at runtime with no version or hash (`spip/loader.py:27,130-160`) and the install is not
gated by `GEPER_AUTO_INSTALL` (the closure report lists this as not covered). The shipped image sets `GEPER_ENABLE_SPIP=false` (Dockerfile:687), so the exposure
is for non-image runs.

### 5.5 Python dependencies are version-pinned, not hash-pinned (OPEN at V4, owned by OPS-N04; **hash lock produced by W4**, see 11.6)
**W4 status:** `geper/requirements-model-stack.lock` hashes every file of 122 requirements and the Dockerfile installs it with `--require-hashes`; PEP 740 attestations were checked for every package (11.9). Not done: an image build, the CI workflow, the baseline-date decision.
Only `mmsplice` is installed with `--require-hashes`. `enformer-pytorch`, `borzoi-pytorch`, `transformers`, `torch`, `rna-fm` and `evo2` are fixed by version only;
`clinical/requirements.lock` states "NOT HASH-PINNED". `borzoi-pytorch` could be verified with `pypi-attestations` in the build (category 1 for that wheel).

### 5.6 Residual risks that remain by design
Time-of-check to time-of-use: every loader verifies a file, then the parser opens it again, so a writer to the cache between the two can defeat the check.
No signature exists for any weight; the 16 category-2 rows rely on hosts controlled by the same authors. The standalone Kaggle script
(`geper/kaggle_bp7_verification/bp7_kaggle_verification.py:447,507-545`) downloads and loads SpliceFormer and SpliceBERT with no digest; it is not a product
path. HF org renames (ESM-2 moved from `facebook/` to `biohub/`) are followed transparently by the hub client.

### 5.7 A note on the earlier assessment
Reproduced exactly: 16 cross-checked artefacts, SpliceFormer tag equals the pinned commit, `main` branches of HyenaDNA, Enformer, Borzoi, RNA-FM and the SPiP
`master` unchanged since the pins, `borzoi-pytorch` attested and the others not, RNA-FM's CUHK endpoint 403. Added by this report: the bytes of the five large HF
files were re-hashed in full, the ESM-2 and Evo 2 digests were re-derived, every loader was run against its real file, and the PIPE-07 and PIPE-16 live checks.

## 6. Provenance and licences

**W4:** the per-artefact licence facts, licence-text hashes, the conflicts and the questions for Legal are now in `docs/review/MODEL_LICENCE_REVIEW_FOR_LEGAL.md` (no legal conclusions; sign-off block blank). The table below is V4's and is kept; it was not re-derived.

Licence text is as stated by the host, model card or LICENSE file read today (`out/licences.txt`). I give no legal conclusion; "Legal review" marks a case
where the licence on the artefact comes from a party other than the original model owner, differs between code and weights, or is unclear. **No artefact is
gated, non-commercial or research-only** according to the texts above; none carries such a restriction on its host page. Attribution obligations of CC-BY-4.0
apply to the four CC-BY artefacts.

| Artefact | Provenance (who published) | Code licence | Weights or data licence (as stated) | Flag |
|---|---|---|---|---|
| SpliceFormer | B. A. Jonsson, GitHub `benniatli/Spliceformer`, Zenodo 14019451 (created 2024-10-31) | MIT (LICENSE) | Zenodo record: CC-BY-4.0 | Plugin metadata says "MIT" only; CC-BY-4.0 attribution on the Zenodo archive -> Legal review (attribution) |
| SpliceBERT | K. Chen et al., Zenodo 7995778 | BSD-3-Clause | Zenodo: CC-BY-4.0 | attribution; disabled by default |
| HyenaDNA | HazyResearch / LongSafari | Apache-2.0 | HF card: BSD-3-Clause | code and weights licences differ (both permissive) |
| RNA-FM / mRNA-FM | CUHK AIH account `cuhkaih` (corroborated by the authors' README) | MIT (`ml4bio/RNA-FM`) | HF card: Apache-2.0 | code MIT vs weights Apache-2.0 -> Legal review (minor) |
| Enformer | **community port** by an individual (`lucidrains`) under `EleutherAI/enformer-official-rough`; original is DeepMind's | MIT (`enformer-pytorch`) | HF card: CC-BY-4.0 | licence label applied by a third party to a conversion -> **Legal review** |
| Borzoi | **community port** (`johahi`, "with permission"); original is Calico's | Apache-2.0 (`borzoi-pytorch`) | HF card: CC-BY-4.0; Calico's original has no explicit weight licence (per the repo's own audit note) | third-party port, permission claim unverified here -> **Legal review** |
| MMSplice | Gagneur lab; PyPI and GitHub | MIT | same repository, MIT | none seen |
| SPiP | LBGC-CFB (file header: Center Francois Baclesse and Normandie University), GitHub and SourceForge | MIT | `model.RData`, `RefFiles.RData`, `dataRefSeq*`, `transcriptome_*` are derived from RefSeq and genome data; no separate data licence found | data-derivation licence not stated -> **Legal review**; disabled in the image |
| ESM-2 | Meta (original), HF org moved to `biohub` | MIT | HF card: MIT | none seen; unpinned |
| Evo 2 | Arc Institute | Apache-2.0 | HF card: Apache-2.0 | none seen; unpinned |
| AlphaMissense | Google DeepMind | Apache-2.0 | README: predictions CC BY 4.0 | attribution; repository audit already covers it |
| Base images and tools | Docker Official Images; freebayes (not re-read) | per image | per image | not reviewed here |

## 7. Limits of this verification

**W4 additions (2026-11-29).** (1) W4 ran from the same sandbox and the same proxy as the original derivation, so W4's re-hashing is a second measurement by a different agent on the same network, not the second-network, second-person re-derivation this section asks for; that is
`PIPE12_SECOND_REVIEWER_PROTOCOL.md`, **not yet executed by anyone independent**. (2) The 13 GB Evo 2 weights, the original Meta/DeepMind/Calico files and the SPiP/R runtime were not exercised. (3) No Docker image was built from the new Dockerfile. (4) AlphaMissense's `.tbi` index and any
deployer-provisioned `*_LOCAL` catalogue are outside the digest. (5) The Kim pipeline's own AI engine (`kim_pipeline/pipeline/ai/engine.py`: DNABERT-2 with `trust_remote_code=True` and ESM-2 35M, revisions pinned, no file digests) is NOT covered by the manifest: open, outside this register item's list, see 11.12.


* The digests were re-derived by one agent from one sandbox network, through the same proxy as the original derivation. This defeats "the pin is wrong" and "the file
  drifted since", and a transient attack on the first download; it does **not** replace a second person on a second network, nor does it address a compromise of the
  upstream accounts (categories 3 and 4) or of both hosts of a category-2 pair before their dates (Zenodo 2024-10-31; MMSplice GitHub history).
* The SourceForge transcriptomes were not re-hashed; ESM-2 and Evo 2 were hashed but not pinned; the original DeepMind, Calico and Meta files were not compared with the
  ports (formats differ), so fidelity of the Enformer, Borzoi and ESM-2 conversions is untested (it needs a functional-equivalence test, not a hash).
* The R run of SPiP and Keras inference beyond the one scoring below were not exercised.
* GitHub Actions has never run this uncommitted tree; CI is not evidence for any of this.
* Network behaviour observed: SourceForge reachable (slow); `grch37.rest.ensembl.org` reachable (the name `rest.grch37.ensembl.org` is a proxy 502); GitHub git
  over HTTPS works while its REST API returns 403; Zenodo 1.4 to 13 MB/s; Hugging Face about 20-30 MB/s.
* Disk deviation: my first Zenodo script selected the wrong file (an 8.6 GB `data.tar.gz`) and downloaded it before I noticed; it was deleted and the check re-run with
  the correct 217 MB file. Peak scratch use exceeded the 3 GB limit for a few minutes.

## 8. PIPE-07: Ensembl build handling

Acceptance (register): the build parameter is honoured end to end. Date 2026-11-28, Ensembl release 116 on both REST hosts (`/info/data`), GRCh38.p14 on the main host,
GRCh37.p13 on the dedicated host.

1. Guard tests: `pytest geper/tests/test_pipe07_ensembl_build_guard.py` -> 21 passed. Negative control (a pytest plugin replacing both guard calls with no-ops, the
   repository untouched): 6 failed, control 21 passed. Opt-in live tests: `pytest -m live_network geper/tests/test_pipe07_ensembl_build_selection_live.py` -> 2 passed.
2. Real end to end (`scripts/pipe07_e2e.py`, repo's own `SequenceContextGenerator` and `MMSpliceService._fetch_overlapping_exons`), BRCA1 codon-24 windows from the C3
   capture (GRCh37 17:41275774-41276281, GRCh38 17:43123757-43124264):
   * `SequenceContextGenerator(assembly="GRCh37")` against `rest.ensembl.org` returns a 508 bp sequence **equal** to the recorded capture response (id
     `chromosome:GRCh37:17:41275774:41276281:1`), equal to `grch37.rest.ensembl.org`, and equal to the GRCh38 window at the GRCh38 coordinates.
   * The same numbers with no build parameter on the main host return `chromosome:GRCh38:...` and a **different** sequence; `require_sequence_build` refuses it
     ("... GRCh38 although GRCh37 was requested ... the sequence was NOT used").
   * `/overlap/region` with `coord_system_version=GRCh37` -> assembly_name {GRCh37}; without -> {GRCh38}; `require_feature_build` refuses the latter. Exon
     ENSE00003559512 is 41276034-41276132 (GRCh37) and 43124017-43124115 (GRCh38): the same offset, 1,847,983, as the windows.
3. Real MMSplice scoring (`scripts/mmsplice_e2e.py`; pinned wheel installed with `--require-hashes`, real TensorFlow, real h5 weights, real Ensembl): BRCA1
   17:41276033 C>A (GRCh37) and 17:43124016 C>A (GRCh38), donor +1 of that exon: `delta_logit_psi -6.1028`, `donor_score -8.1366`, "Strong donor site loss",
   **identical** on both builds. The GRCh38 coordinate sent to the GRCh37 service gives `supported: false` (no exon at that place). This closes the register's
   "real MMSplice scoring on real data" gap for one locus; it is a consistency check, not a clinical validation of MMSplice.
4. Not done, by instruction: the protected C3 full-engine test (it needs torch; the eight protected files were only read, never written).

## 9. PIPE-16: BLAST cache identity, expiry and deadline

1. `pytest geper/tests/test_pipe16_blast_cache_identity_expiry_and_deadline.py geper/tests/test_evd26_small_defects.py geper/tests/test_blast_client_*.py
   geper/tests/test_provenance_cache_replay.py geper/tests/test_pipe07_*` -> 105 passed. Negative controls reproduced with plugins: fingerprint removed -> 3 failed
   (12 passed); the deadline wrapper removed -> `test_a_call_that_overruns_is_abandoned_not_waited_for` fails after 30 s.
2. Direct demonstration (`scripts/pipe16_cache.py`): a 31-day-old cache row is physically deleted on reopen, a 29-day row kept, `max_age=0` keeps everything; the local
   database fingerprint changes when a volume is rebuilt and the cache keys differ; defaults 30 days and 900 s.
3. **One real NCBI qblast** (`scripts/pipe16_qblast.py`) through `BLASTClient(mode="remote")` with the default 900 s budget: submitted 2026-11-28 22:55:58 UTC, one
   request, a 64 bp public BRCA1 reference sequence, `blastn` against `nt`; answered in 61.6 s with 3 hits (top hit the RefSeqGene record NG_005905.2 for BRCA1,
   identity 64/64, E 2.3e-22). NCBI reported the database as **`core_nt`** although `nt` was requested; GEPER's key carries `nt` and no version. A second identical search from
   a new client was served from the disk cache in 0.0 s (live 0, replay 1), so NCBI saw exactly one request.
4. The deadline against a service that never answers (`scripts/pipe16_stall.py`): **emulated**, not NCBI. A local socket that accepts and never replies, with the real Biopython `qblast`
   code, `GEPER_BLAST_REMOTE_TIMEOUT_SECS=6`, MAX_RETRIES 3: `ExternalAPIError: Remote BLAST did not finish within 6s` after 6.0 s (one budget across all retries); the
   stuck thread is abandoned. The deadline firing against the real NCBI was not exercised (that would need NCBI to stall).
5. Residual, accepted by design: no readable remote `nt` version (bounded by the 30-day expiry); the abandoned thread keeps polling NCBI until NCBI answers; sequence windows leave the
   host (documented operator decision, flag for PRODUCTION review).

## 10. Reproduction

```
cd /home/user/GEPER
PY=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/fixmgr/venv_s4/bin/python
export PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1
$PY -m pytest -p no:cacheprovider -q --no-header -W ignore --tb=short geper/tests/test_pipe12_*.py        # 299 passed
$PY -m pytest ... geper/tests/test_pipe07_ensembl_build_guard.py geper/tests/test_pipe16_blast_cache_identity_expiry_and_deadline.py
$PY -m pytest ... -m live_network geper/tests/test_pipe07_ensembl_build_selection_live.py                  # needs network
# live checks and loader runs: V4_evidence/scripts/{live_meta,pypi_meta,streamhash,zen_gh2,stream_url,licences,
#   e2e_spliceformer,e2e_splicebert,e2e_hyenadna,e2e_rnafm,e2e_hf_plugin,e2e_spip,mmsplice_e2e,mmsplice_tamper,
#   pipe07_e2e,pipe16_qblast,pipe16_stall,pipe16_cache,failclosed,am_reuse}.py  (need a venv with torch 2.7.1+cpu,
#   transformers 4.56.2, tensorflow-cpu, enformer-pytorch, borzoi-pytorch, rna-fm, torchvision, intervaltree)
pypi-attestations verify pypi --repository https://github.com/johahi/borzoi-pytorch pypi:borzoi_pytorch-0.5.1-py3-none-any.whl
pip install --no-deps --require-hashes --only-binary=:all: -r <file with: mmsplice==2.4.0 --hash=sha256:d70a3a28...b60a>
```

## Appendix A. One row per manifest artefact

Columns: the pin in the repository, the host's own digest, the second source, and what I re-derived. Category as in section 2.

| artifact id | pinned reference | pinned sha256 (prefix) | bytes | host's own digest | second source | my re-derivation 2026-11-28 | cat. |
|---|---|---|---:|---|---|---|:-:|
| `hf:EleutherAI/enformer-official-rough:config.json` | HF `EleutherAI/enformer-official-rough` @ `affe5713ae90` | `ad7a0e07b2fe40fd…` | 439 | HF tree git-blob SHA-1 == SHA-1 of bytes | none (HF only) | streamed sha256 == pin | 3 |
| `hf:EleutherAI/enformer-official-rough:pytorch_model.bin` | HF `EleutherAI/enformer-official-rough` @ `affe5713ae90` | `99b09d602e195d89…` | 1,005,149,571 | HF LFS oid == pin (sha256) | none (HF only) | streamed sha256 == pin | 3 |
| `hf:johahi/borzoi-replicate-0:config.json` | HF `johahi/borzoi-replicate-0` @ `521db1033727` | `36abbcd288215e1d…` | 380 | HF tree git-blob SHA-1 == SHA-1 of bytes | none (HF only) | streamed sha256 == pin | 3 |
| `hf:johahi/borzoi-replicate-0:model.safetensors` | HF `johahi/borzoi-replicate-0` @ `521db1033727` | `d839593c3350bc3a…` | 743,692,788 | HF LFS oid == pin (sha256) | none (HF only) | streamed sha256 == pin | 3 |
| `hyenadna.hyenadna-medium-450k-seqlen.config.json` | HF `LongSafari/hyenadna-medium-450k-seqlen` @ `820fe013ec58` | `bd0e2fe64c4ec1e9…` | 536 | HF tree git-blob SHA-1 == SHA-1 of bytes | none (HF only) | streamed sha256 == pin | 3 |
| `hyenadna.hyenadna-medium-450k-seqlen.weights.ckpt` | HF `LongSafari/hyenadna-medium-450k-seqlen` @ `820fe013ec58` | `3e315ab560f99e26…` | 165,322,737 | HF LFS oid == pin (sha256) | none (HF only) | streamed sha256 == pin | 3 |
| `mmsplice.Acceptor.h5` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `e696c29ead85b167…` | 104,208 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `mmsplice.Donor.h5` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `d1e17b9fd7462e49…` | 268,760 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `mmsplice.Exon.h5` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `aea7f0aff45e14e8…` | 45,248 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `mmsplice.Intron3.h5` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `f52a1100429752c0…` | 70,484 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `mmsplice.Intron5.h5` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `84738869bd2a1d07…` | 70,436 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `mmsplice.layers.py` | PyPI `mmsplice==2.4.0` wheel sha256 `d70a3a28…` | `11baa6b203541461…` | 15,173 | PyPI JSON wheel sha256 == pip-downloaded sha256 | GitHub gagneurlab/mmsplice@31513da blob == pin | wheel member sha256 == pin | 2 |
| `rna-fm.mrna_fm_t12` | HF `cuhkaih/rnafm` @ `91d4a46d28d8` | `413324520d35f00b…` | 957,183,401 | HF LFS oid == pin | none (authors' CUHK URL answers 403) | streamed sha256 == pin | 3 |
| `rna-fm.rna_fm_t12` | HF `cuhkaih/rnafm` @ `91d4a46d28d8` | `5b5d7d87b37c291e…` | 1,194,424,423 | HF LFS oid == pin | none (authors' CUHK URL answers 403) | streamed sha256 == pin | 3 |
| `spip.RefFiles.RData` | git `cae95fe0…` (= master HEAD) | `cbec36d80ac20ecb…` | 14,532,123 | git blob @ commit == pin (same host GitHub) | none | re-downloaded raw AND git blob, sha256 == pin | 3 |
| `spip.dataRefSeqhg19.RData` | git `cae95fe0…` (= master HEAD) | `b3f312f373b7d243…` | 3,192,515 | git blob @ commit == pin (same host GitHub) | none | re-downloaded raw AND git blob, sha256 == pin | 3 |
| `spip.dataRefSeqhg38.RData` | git `cae95fe0…` (= master HEAD) | `86de41515ade7a40…` | 3,460,988 | git blob @ commit == pin (same host GitHub) | none | re-downloaded raw AND git blob, sha256 == pin | 3 |
| `spip.model.RData` | git `cae95fe0…` (= master HEAD) | `5fd6ec3746678293…` | 5,183,796 | git blob @ commit == pin (same host GitHub) | none | re-downloaded raw AND git blob, sha256 == pin | 3 |
| `spip.transcriptome_hg19.RData` | SourceForge `/download` (no immutable id) | `13c5261e8368c924…` | 385,813,776 | SourceForge listing sha256 == pin (same host) | none | NOT re-hashed (SF throughput ~0.1 MB/s) | 3 |
| `spip.transcriptome_hg38.RData` | SourceForge `/download` (no immutable id) | `99030c6553756f25…` | 395,232,385 | SourceForge listing sha256 == pin (same host) | none | NOT re-hashed (SF throughput ~0.1 MB/s) | 3 |
| `splicebert.SpliceBERT-human.510nt.config.json` | member of Zenodo 7995778 archive | `9f3fb3b5f5a500b0…` | 677 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT-human.510nt.pytorch_model.bin` | member of Zenodo 7995778 archive | `7d9e7b6d53f2e42e…` | 77,828,395 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT-human.510nt.special_tokens_map.json` | member of Zenodo 7995778 archive | `303df45a03609e4e…` | 112 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT-human.510nt.tokenizer.json` | member of Zenodo 7995778 archive | `0c18f86f10b70b48…` | 1,904 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT-human.510nt.tokenizer_config.json` | member of Zenodo 7995778 archive | `327f753eb82710c9…` | 275 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT-human.510nt.vocab.txt` | member of Zenodo 7995778 archive | `ba67bacb61d3de7d…` | 41 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.config.json` | member of Zenodo 7995778 archive | `51ea51e42951f18c…` | 685 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.pytorch_model.bin` | member of Zenodo 7995778 archive | `2ad91428c318e6c4…` | 78,883,755 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.special_tokens_map.json` | member of Zenodo 7995778 archive | `b6d346be366a7d1d…` | 125 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.tokenizer.json` | member of Zenodo 7995778 archive | `b380c8c93ba20313…` | 2,792 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.tokenizer_config.json` | member of Zenodo 7995778 archive | `a8f9a3828553689c…` | 457 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.1024nt.vocab.txt` | member of Zenodo 7995778 archive | `ba67bacb61d3de7d…` | 41 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.config.json` | member of Zenodo 7995778 archive | `0e0daa1f987decd9…` | 657 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.pytorch_model.bin` | member of Zenodo 7995778 archive | `b3a48c768a029dc6…` | 77,828,395 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.special_tokens_map.json` | member of Zenodo 7995778 archive | `303df45a03609e4e…` | 112 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.tokenizer.json` | member of Zenodo 7995778 archive | `0c18f86f10b70b48…` | 1,904 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.tokenizer_config.json` | member of Zenodo 7995778 archive | `327f753eb82710c9…` | 275 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.SpliceBERT.510nt.vocab.txt` | member of Zenodo 7995778 archive | `ba67bacb61d3de7d…` | 41 | none (no per-member digest published) | none | member bytes from re-downloaded archive == pin | 4 |
| `splicebert.archive.models.tar.gz` | Zenodo 7995778 `models.tar.gz` | `2d07fb041c3784a5…` | 217,605,407 | Zenodo md5 `a51911d7…` == md5 of download | none (README/DOI link, no digest) | re-downloaded, sha256 == pin | 3 |
| `spliceformer.transformer_encoder_40k_171022_0` | git `2c225dc2…` (= tag v1.0.0) | `ca3f4f4388838255…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_1` | git `2c225dc2…` (= tag v1.0.0) | `cbd5147101cc890f…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_2` | git `2c225dc2…` (= tag v1.0.0) | `0541a9cc3333920d…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_3` | git `2c225dc2…` (= tag v1.0.0) | `facbbc84e86e9e53…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_4` | git `2c225dc2…` (= tag v1.0.0) | `f1eecaa34a0542f6…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_5` | git `2c225dc2…` (= tag v1.0.0) | `44b7b4e521b4ba40…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_6` | git `2c225dc2…` (= tag v1.0.0) | `faf6cdaa09171c70…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_7` | git `2c225dc2…` (= tag v1.0.0) | `7bf3f017b1df8201…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_8` | git `2c225dc2…` (= tag v1.0.0) | `5b70b1b3fe61c473…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |
| `spliceformer.transformer_encoder_40k_171022_9` | git `2c225dc2…` (= tag v1.0.0) | `fb99e0ce580d1ca3…` | 4,677,821 | raw.githubusercontent @ commit == pin | Zenodo 14019451 zip member == pin (zip md5 == Zenodo md5) | re-downloaded, sha256 == pin | 2 |

Not in the manifest (category 5): `hf:facebook/esm2_t33_650M_UR50D:model.safetensors` (host oid and my sha256 `a08adabb...f4db0`), `evo2:evo2_7b_base` (`d8a0e775...ad29b`); see 3.1.


## 11. Closure record, worker W4 (blocker B10), 2026-11-29

Everything in this section was produced on 2026-11-29 (UTC 02:43 to about 04:30) from the same sandbox and proxy as V4's work. Raw outputs and scripts: `/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/W4_evidence/`
(`out/` and `scripts/`) and `.../scratchpad/w4/` (lock, survey, attestation and licence working files); the results file is `.../verify2/W4.md`. These paths are an ephemeral scratch area, not part of the repository.

### 11.1 What W4 changed in the repository

| Area | Files |
|---|---|
| Manifest and verifier | `geper/pipeline/models/checkpoint_manifest.json` (49 to 62 artefacts; `not_yet_pinned` now empty; new kinds `cran_source_tarball`, `gcs_object_generation`; optional `md5`; `second_host_crosscheck` blocks), `geper/pipeline/models/checkpoint_integrity.py` (`strict_snapshot`, run stamp, manifest identity, new reference kinds) |
| Loaders | `geper/models/esm2.py`, `geper/models/evo2.py`, `geper/models/alphamissense.py`, `geper/pipeline/models/spip/loader.py` |
| Run document | `geper/report/json_builder.py` (top-level key `artifact_integrity`) |
| Image and lock | `Dockerfile` (installs the hashed lock), `geper/requirements-model-stack.in`, `geper/requirements-model-stack.lock`, `scripts/deployment_package_manifest.py` (adds the lock, its input, the manifest and the verifier to the package hash set) |
| Tools | `scripts/pipe12_rederive_manifest.py` (second-reviewer script), `scripts/pipe12_lock_survey.py` |
| Tests added | `test_pipe12_w4_esm2_evo2_pins.py`, `test_pipe12_w4_alphamissense_reuse.py`, `test_pipe12_w4_spip_cran_pins.py`, `test_pipe12_w4_run_stamp.py`, `test_ops_n04_model_stack_lock.py` |
| Tests re-authored (each carries a comment naming the decision that replaced it) | `test_pipe12_checkpoint_integrity.py` (two tests), `test_pipe12_checkpoint_integrity_wiring.py` (ESM-2 and Evo 2 "fails closed" tests replaced by "verified then loaded / tampered refused / unpinned refused"), `test_pipe12_checkpoint_manifest_coverage.py`, `test_evo2.py`, `test_ops_n07_ci_and_image_pins.py` (one test), `test_transformers_pin_matches_image.py` (reads the pin from the lock the Dockerfile installs) |
| Documents | this report, `docs/MODEL_CHECKPOINT_INTEGRITY.md`, `docs/review/PIPE12_SECOND_REVIEWER_PROTOCOL.md`, `docs/review/MODEL_LICENCE_REVIEW_FOR_LEGAL.md` |

Not changed: `.github/workflows/pytest.yml` (CI still installs the requirements files with the constraints file, unhashed), `geper/requirements.txt`, `clinical/*` locks, the register and the eight protected C3 files.

### 11.2 ESM-2: pin from verified evidence (OPEN to CLOSED)

* Repository: `facebook/esm2_t33_650M_UR50D` answers HTTP 307 to `biohub/esm2_t33_650M_UR50D` (2026-11-29). The API at `/revision/08e4846e...` under either name returns the same `sha` `08e4846e537177426273712802403f7ba8261b6c`;
  `git ls-remote https://huggingface.co/facebook/esm2_t33_650M_UR50D` gives `HEAD` and `refs/heads/main` = that commit (a commit is immutable; the repo's `main` has not moved since 2023-03-21, "Adding `safetensors` variant of this model (#2)", authored under `Rocketknight1` with co-author `SFconvertbot`).
  Both names are recorded in the manifest (`repo_names_observed`, `repo_rename_note`); the manifest and the loader keep the name in `CONFIG.models.ESM2` (`facebook/...`), which the hub client follows; the alias `biohub/...` is NOT a pinned id, and a test proves that using it is refused.
* Files (host metadata via `?blobs=true`): `model.safetensors` 2,609,506,392 B, LFS oid `a08adabb949fa67ad3c14b509d04fd60368b35007b0095e3358f81200c4f4db0`; `config.json` 724 B, `special_tokens_map.json` 125 B, `tokenizer_config.json` 95 B, `vocab.txt` 93 B (git blob ids from the host; W4 downloaded each under both repo names, computed the git blob SHA-1 of the bytes: all equal the host's; SHA-256 pinned).
* **Re-hashed by W4**: `model.safetensors` streamed in full (not stored): SHA-256 `a08adabb...f4db0`, md5 `9595441349dfbef0f579bd2710f86df3`, 186 s, equal to the host oid and to V4's value of 2026-11-28.
* **Wiring**: `models/esm2.py` now calls `verify_hf_files(model_id, revision, cache_dir, ESM2_PINNED_FILES, strict_snapshot=True)` before either `from_pretrained`; the snapshot may contain nothing else but `README.md` and `.gitattributes`, so a planted `added_tokens.json` is refused; revision `main` or any non-approved commit and any other repo id are refused with no network access.
* **Caveat recorded in the manifest**: the pinned `model.safetensors` is a conversion made by the Hugging Face conversion bot from `pytorch_model.bin`; W4 did not compare its tensors with `pytorch_model.bin` or with Meta's original file (an equivalence test, not a hash).
* Real run (`W4_evidence/scripts/w4_esm2_real.py`, locked venv): real load through `ESM2Model._load_impl` (19 s including the download), real inference (embedding dim 1280); a flipped bit in `vocab.txt` refused before any `from_pretrained` (calls 0), a flipped bit at offset 1,234,567 of the 2.6 GB weights refused (calls 0), a planted `added_tokens.json` refused, restored cache loads again, revision `main` and the `biohub/` alias refused with 0 hub calls.

### 11.3 Evo 2: pin with exactly what was and was not re-hashed (OPEN to CLOSED for the pin; real load NOT VERIFIED)

* `arcinstitute/evo2_7b_base` at commit `074097e9dc788e8bfe045d6495b9f6153a7c6bfc` (tip of `main`, "Update README.md" 2025-09-20; the weights were added by `e88bdccc` on 2025-02-16 and the oid has not changed). One file, `evo2_7b_base.pt`, 13,006,429,947 B.
* Evidence **without downloading the file**: (1) API tree: `lfs.sha256 = d8a0e775a5d849921b8725837c6a3cbc71fa15e712f4189a2ed52ef955aad29b`, size; (2) the git-lfs pointer served at `/raw/074097e9.../evo2_7b_base.pt` (`oid sha256:d8a0e775...`, `size 13006429947`); (3) the headers of `/resolve/074097e9.../evo2_7b_base.pt`
  (`x-repo-commit`, `x-linked-size`, `x-linked-etag` = the same oid); (4) two Range requests (first and last 4096 bytes) whose `Content-Range` totals equal the size. All five agree.
* **NOT re-hashed by W4** (13 GB, disk and transfer rule). The only full-byte measurement is V4's (2026-11-28, `evo2_hash.jsonl`: 13,006,429,947 bytes, SHA-256 equal to the host oid). The manifest says so (`digest_origin: host_published_lfs_oid_plus_prior_full_rehash`, `computed_by` and `method` carry the sentence), and a test fails if that wording is lost.
* **Wiring** (needed because the `evo2` package downloads and opens the file itself): `Evo2Model._verified_weights_path` fetches with `huggingface_hub` at the pinned revision, verifies on every load, and the package receives the verified path through `Evo2(variant, local_path=...)`, which is the code path the package itself uses for a file found in its repo directory. Any variant other than `evo2_7b_base` is refused before any network access. Not verified: a GPU load (no GPU here); the evo2 package was only exercised through mocks.

### 11.4 AlphaMissense: SHA-256 pins and reuse that checks the BYTES (OPEN to FIXED AND VERIFIED)

* Re-hash of both resources, streamed from the pinned GCS generation (nothing stored): hg38 `0516cfd71c0767ac8f9c469252d429000e94e02c008b6e3a46d4b4646fcd3475`, 642,961,469 B, md5 `9fd167735f16a1b87da6eb3e4c25fcb5` (= base64 `n9Fnc18Wobh9pus+TCX8tQ==`, the code's existing pin); hg19 `4404a16553e3c878d671b35b1fbd6a7ceb39a9adb2e779e34c22a0d57f366569`, 622,293,310 B, md5 `3f14fba08c60b09a90a2ae14b7802e4c` (= `PxT7oIxgsJqQoq4Ut4AuTA==`). GCS JSON API: generation, size and `md5Hash` equal.
* **Second host**: Zenodo record 10813168 lists both files with the same md5 and size; W4 streamed both: hg19 sha256 `4404a16553e3c878d671b35b1fbd6a7ceb39a9adb2e779e34c22a0d57f366569`, md5 `3f14fba08c60b09a90a2ae14b7802e4c`, 117 s; hg38 sha256 `0516cfd71c0767ac8f9c469252d429000e94e02c008b6e3a46d4b4646fcd3475`, md5 `9fd167735f16a1b87da6eb3e4c25fcb5`, 118 s: SHA-256 equal to the GCS-derived pins.
* **Cache reuse design** (`_ensure_local_catalogue`): the sidecar comparison is gone. The first reuse in a process streams SHA-256 over the file (size first) against the pin through `verify_file`; the result is kept in memory for the process (success in `_RESOLVED_LOCAL_PATH`, refusal in `_REFUSED_CATALOGUES` so a tampered file is hashed once per process, not once per variant).
  Justification for no (size, mtime, hash) record: any record stored beside the file can be rewritten together with the file, which is exactly V4's attack; a record would need its own integrity protection (a signature key), while a streaming SHA-256 of 0.6 GB costs about half a second here (measured below), so the simplest control is also the strongest. A new process re-checks.
  A fresh download is verified as a `.part` (MD5 header, then SHA-256 and size) before it takes its name. Deployer overrides (`GEPER_ALPHAMISSENSE_*_URL`, `*_LOCAL`) stay outside the pin by design. The `.tbi` index is not hashed (a bad index can hide rows, not add one).
* **Real run** (`W4_evidence/scripts/w4_alphamissense_real.py`, real pins, hg19, `tabix` indexing stubbed): fresh download verified in 26 s; reuse of the pristine cache accepted after hashing 622 MB in **0.5 s**; one flipped bit at offset 300,000,000 with the sidecar still claiming the pinned MD5: **refused**;
  **V4's own demonstration** (a 50-byte file of its own bytes next to a sidecar carrying the pinned MD5): **refused** (V4 recorded "Found existing cached AlphaMissense catalogue"); restored file accepted again. The same cases are unit tests (`test_pipe12_w4_alphamissense_reuse.py`) with a synthetic pin, plus a fresh-download case whose headers lie (right MD5, wrong bytes) and is refused and deleted.

### 11.5 SPiP: SourceForge files re-hashed, R packages pinned and gated

* **SourceForge transcriptomes** (385,813,776 B and 395,232,385 B), re-hashed in full by W4 on 2026-11-29: hg19 by 12 parallel Range requests (SHA-256 `13c5261e8368c9248875ef93444e9bc553f43eb71ca4a0ef2070460af5a760ec`) and again by one plain sequential stream (sha256 `13c5261e8368c9248875ef93444e9bc553f43eb71ca4a0ef2070460af5a760ec`, md5 `d386f30d0c3dd46d680ea461c03baeb6`, 1271 s); hg38 by Range requests (SHA-256 `99030c6553756f25cc62316845d7b39a866d9e152eaf608738ffe3fe99b0f1ab`) and one plain stream (sha256 `99030c6553756f25cc62316845d7b39a866d9e152eaf608738ffe3fe99b0f1ab`, md5 `a2023b83191341911a7dc12cc4aa14af`, 1273 s).
  All equal the manifest pins and the SHA-256 SourceForge's own listing (`net.sf.files`, page of `/files/transcriptome/`) shows; the md5 of the plain streams also equals the listing's md5. Nothing about the URL changed: it is still unversioned and replaceable by a project member (`none_movable_download_url`), so the category stays 3.
* **R packages** (new): `foreach 1.5.2`, `doParallel 1.0.17`, `randomForest 4.7-1.2` and their non-base dependencies `iterators 1.0.14` and `codetools 0.2-20` are CRAN source tarballs pinned by SHA-256 (manifest ids `cran:<name>_<version>.tar.gz`; sizes 89,758 / 164,254 / 81,974 / 300,266 / 38,683 B). CRAN publishes only an MD5 (`src/contrib/PACKAGES` `MD5sum`): equal to W4's. The same four non-recommended tarballs also come from the Debian archive (`pool/main/r/r-cran-*/..orig.tar.gz`) and are byte-identical to CRAN's (same SHA-256), a second distributor; `codetools` has no Debian counterpart (it ships inside R) and
  stays same-origin. The Posit Package Manager snapshot of 2026-11-28 repackages the tarballs (different bytes); the extracted trees are identical except `DESCRIPTION` (`Repository: RSPM`, an `Encoding` line) and `MD5`; recorded as corroboration of contents, not as a byte match.
* **Loader** (`spip/loader.py::ensure_r_packages`): installs only when `auto_install_enabled()` (PIPE-11: `GEPER_AUTO_INSTALL`; off outside Colab; returns False with the reason logged otherwise), installs the pinned dependency closure in dependency order into `R_LIBS_USER`, fetches each tarball from `src/contrib/` then `src/contrib/Archive/<package>/` (CRAN moves a superseded version there under the same file name) and **verifies the SHA-256 before `R CMD INSTALL` runs**; a mismatch deletes the download and installs nothing from it. The old `install.packages(..., repos="https://cloud.r-project.org")` expression is gone (a test scans the module for it).
  Not verified: a real R install or a real SPiP run (no R here); R's own `R CMD INSTALL` compiles `randomForest` (needs a compiler) and was exercised only through fakes.

### 11.6 OPS-N04: the hash-pinned lock

* **Input** `geper/requirements-model-stack.in` (torch, torchvision and torchaudio `+cpu`; `-r requirements.txt`; `-r ../kim_pipeline/requirements.txt`; `enformer-pytorch==0.8.12`; `transformers==4.56.2`; `intervaltree~=3.1.0`); **command** (uv 0.11.32): `uv pip compile geper/requirements-model-stack.in --python-version 3.12 --python-platform x86_64-manylinux_2_28 --generate-hashes --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match --exclude-newer 2026-11-29T12:00:00Z -c geper/requirements.constraints.txt --no-header`.
  `borzoi-pytorch==0.5.1` (declares `transformers>=4.57.6`) and `mmsplice==2.4.0` (pins `cyvcf2<=0.30.15`) are not resolvable with the rest and are installed `--no-deps` by the Dockerfile; their **wheel** hashes were appended by hand from the PyPI JSON API and equal the pins elsewhere (`a7ed251e...` for borzoi, `d70a3a28...` for mmsplice; a test compares the latter with the loader).
* **Result**: 122 requirements (120 resolved by uv + the two hand-appended wheels), each an exact pin with at least one SHA-256 (about 210 KB). The 15 pins of `requirements.constraints.txt` were honoured. The model stack is the exact set the Dockerfile has always pinned: `torch 2.7.1+cpu`, `torchvision 0.22.1+cpu`, `torchaudio 2.7.1+cpu`, `transformers 4.56.2`, `enformer-pytorch 0.8.12`, `borzoi-pytorch 0.5.1`, `rna-fm 0.2.2`, `evo2 0.6.0`, `mmsplice 2.4.0`, `tensorflow 2.21.0` (the Dockerfile installs plain `tensorflow`, as `requirements.txt` says). The libraries `requirements.txt` leaves open-ended resolved to the versions of 2026-11-29 (for example numpy 2.5.5, pandas 3.1.1, accelerate 1.16.0): **adopting this lock changes any such library that the last image build resolved earlier, so the baseline-date decision in the register (OPS-N04 `needs_decision`) is still needed**, and the geper suite must be re-run on it.
* **CUDA variants**: no Dockerfile in the repository uses a CUDA torch (the only torch install is the CPU index; `DOCKER.md` and CI assert no CUDA package). The cu128 install in `requirements.txt` comments (Evo 2 on a GPU host) has NO lock; none was produced because nothing consumes it.
* **Install test** (temporary venv, CPython 3.12.3, Linux x86_64, 2026-11-29, 2 min 48 s, 3.5 GB): `pip install --no-cache-dir --require-hashes --no-deps --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r geper/requirements-model-stack.lock` exited 0; `pip freeze` equalled the lock (119 packages at the first resolution; the 120th line is pip itself); the lock was then regenerated because `cryptography>=42.0.0` had been added to `requirements.txt` by another change (RPT-22), which added `cryptography 50.0.2`, `cffi 2.1.1` and `pycparser 3.12`, and the install was repeated on the same venv (it installed exactly those three with hashes enforced; 122 requirements now);
  `pip check` reports only the two documented conflicts (borzoi vs transformers 4.56.2; mmsplice's missing `cyvcf2`, `kipoiseq`, `pyranges`, which GEPER does not use); imports of torch, transformers, tensorflow, enformer_pytorch, borzoi_pytorch, `fm` (rna-fm) and `vortex` (vtx) succeed. The V4 per-family scripts were then run against this venv (11.8).
* **`--require-hashes` negative controls** (`pip download --no-deps --require-hashes six==1.17.0`): correct hash downloads; one hexadecimal digit changed: "THESE PACKAGES DO NOT MATCH THE HASHES"; no hash: "Hashes are required in --require-hashes mode".
* **Dockerfile** (not built; W3 owns Docker): one `COPY geper/requirements-model-stack.lock` and one `RUN pip install ... --require-hashes --no-deps --index-url cpu --extra-index-url pypi -r ...`; the separate unhashed installs of torch, the two requirements files, enformer-pytorch, borzoi-pytorch, intervaltree and the final transformers pin are removed (the hashed mmsplice instruction stays, as a no-op, because the PIPE-12 mmsplice tests parse it). `test_ops_n04_model_stack_lock.py` asserts: every lock line has a well-formed hash, no range or option line, every pin of the requirements and constraints files is in the lock, the extras are at the Dockerfile's versions, no CUDA package, and the Dockerfile has no other unhashed package install; the checker itself has negative controls.
  Packages that publish only a source distribution (for example `antlr4-python3-runtime`, `intervaltree`) are built by pip from the hashed sdist during the install.

### 11.7 Manifest stamping: where, what, and the effect on hashes

* **Where**: `report/json_builder.py::JSONResultBuilder._build_document` writes a top-level `artifact_integrity` object into every run document (`geper_results.json`), built by `checkpoint_integrity.run_stamp()`. **What**: `schema` (`geper-artifact-integrity-v1`), `scope` (a statement that a match is not publisher authentication), `manifest` (file name, **SHA-256 of the manifest's exact bytes**, size, schema version, counts of artefacts, bundles and isolated records) and `verified_artifacts`: one record per artefact that THIS PROCESS verified against the manifest
  (every loader goes through `verify_file`, which records on success): `artifact_id`, the SHA-256 it matched, size, UTC time, the manifest's `evidence_class` and the immutable reference. A failed verification is never recorded. If the manifest cannot be read, the field carries an `error` instead of silently vanishing.
* **Scope caveat**: the record is per process: in a long-lived API process that keeps a model resident across runs it lists that model's files (what the process loaded); a model the run did not load does not appear.
* **Hash effect, determined (not assumed)**: `report/models.py::_extract_clinical_content` reads a fixed list of fields and `artifact_integrity` is not one of them, so **no `content_hash` changes for any `content_hash_version` (1, 2 or 3)**: tested by computing each version with the key absent, present, and altered. Documents written before the key existed verify exactly as before and nothing stored is rewritten.
  The bytes of a NEWLY written `geper_results.json` change (a new top-level key), hence the sign-off manifest's `results_json_sha256` for new runs only. The stamp therefore sits in the document but outside the signed clinical content; if the lead wants it inside what the sign-off signs, that is a decision for the next content-hash version (4), which W4 did not make.
* Tests: `test_pipe12_w4_run_stamp.py` (10): manifest identity equals the file's SHA-256, verified artefacts appear with the digest they matched and survive a JSON round trip, failures are not stamped, the written results file lists a real `verify_hf_files` call, an unreadable manifest is recorded as an error, the three hash versions are unchanged.

### 11.8 Tamper rejection re-run on the final tree

V4's per-family scripts (copied unchanged, except that `mmsplice_tamper.py` reads the locked venv's `mmsplice`) were run against the final tree in the venv installed from the hashed lock (so the loaders ran against the locked torch 2.7.1+cpu, transformers 4.56.2 and tensorflow 2.21.0), plus two new scripts. Outputs: `W4_evidence/out/`.

| Family | Before load / on reuse / at download time (real files, real code paths) | Output |
|---|---|---|
| SpliceFormer | real download from the pinned commit verified; real `load_state_dict`; 1 flipped byte refused with `torch.load` calls 0; truncation refused; `v1.0.0`, `main`, `875b6a00` refused with 0 network calls; unpinned checkpoint refused before download; a wrong-bytes response leaves nothing under the real name | `e2e_spliceformer.txt` |
| SpliceBERT | real archive download verified before extraction; real `from_pretrained` (BertForMaskedLM); reuse check; tampered cache refused by `is_checkpoint_cached` and by `build_model_and_tokenizer`; junk archive refused and removed | `e2e_splicebert.txt` |
| HyenaDNA | real git-lfs clone verified and loaded; reuse verified; tampered `config.json` and `weights.ckpt` refused before `torch.load` (calls 0); unpinned variant refused before the clone | `e2e_hyenadna.txt` |
| RNA-FM | real fetch (1.19 GB) verified and loaded (99,521,546 parameters); reuse re-verified; tampered file refused before unpickling (calls 0), not quarantined | `e2e_rnafm.txt` |
| Enformer | real download (1.0 GB) verified and loaded (251,221,292 parameters); reuse; tampered blob refused before `from_pretrained` (calls 0) | `e2e_hf_plugin_enformer.txt` |
| Borzoi | real download (743 MB) verified and loaded (185,892,699 parameters); reuse; tampered blob refused (calls 0) | `e2e_hf_plugin_borzoi.txt` |
| MMSplice | tampered `layers.py` and tampered `Donor.h5` (1 bit) refused before `layers.py` was executed (exec calls 0); versions 2.3.0, 2.4.1 and missing refused | `mmsplice_tamper.txt` |
| SPiP | 3 real GitHub files verified by the loader; movable refs refused with 0 network calls; tampered cached `model.RData` refused on reuse; unpinned genome refused before any fetch. **Not re-run**: the SourceForge download through the loader (0.3 MB/s; the files were re-hashed by other means, 11.5) and R's `load()` | `e2e_spip.txt` |
| **ESM-2 (new)** | real load through `ESM2Model._load_impl`, real inference; flipped bit in `vocab.txt` and in the 2.6 GB weights refused (calls 0); planted `added_tokens.json` refused; revision `main` and the `biohub/` alias refused (hub calls 0) | `w4_esm2_real.txt` |
| **AlphaMissense (new)** | real 622 MB download verified; reuse hash 0.5 s; flipped bit refused; V4's substitution refused | `w4_alphamissense_real.txt` |
| Evo 2 (new) | unit tests only (no GPU): unpinned variant refused with 0 network calls; tampered weights refused before the package is constructed; verified path handed over by `local_path` | `test_pipe12_checkpoint_integrity_wiring.py` |
| CRAN R packages (new) | fakes only (no R): a tampered tarball is never given to `R CMD INSTALL`; nothing installed when `GEPER_AUTO_INSTALL` is off | `test_pipe12_w4_spip_cran_pins.py` |

### 11.9 Publisher authenticity: PEP 740 attestations of the lock, and TOFU

* **Survey** (`scripts/pipe12_lock_survey.py`, 122 requirements): every package except the three `+cpu` torch packages (PyTorch index, no PyPI release) has `hash_in_index: true` and **no lock hash unknown to PyPI**. 56 packages have a PEP 740 attestation for the file(s) a CPython 3.12 Linux x86_64 install picks (including `borzoi-pytorch`); 63 have none; the 3 `+cpu` torch packages are not on PyPI. Not attested (among the model-stack ones): `tensorflow`, `transformers`, `enformer-pytorch`, `rna-fm`, `evo2`, `vtx`, `mmsplice`, `accelerate`, `safetensors`, `einops`, `huggingface-hub`, `keras`, `h5py`, `protobuf`, `psycopg`, `reportlab`, `fastapi`.
* **Verification** (temporary venv, `pypi-attestations 0.0.32`, `sigstore 4.6.0`): `pypi-attestations verify pypi --repository https://github.com/<publisher repository> pypi:<file>` for all **65** attested files (some packages have two installable wheels): **65 of 65 `OK`**. For 62 of the 65 the publisher repository also appears among the package's PyPI project URLs; the three that do not are `numpy` (`numpy/numpy-release`), `scipy` (`scipy/scipy-release`) and `scikit-learn` (`scikit-learn/scikit-learn-release`), the projects' separate release repositories. The verification proves "this wheel was built by that workflow of that repository", which identifies the builder, not the wheel's authors' intent; it applies to CODE wheels only (no model weight has an attestation).
* **Which pins can be upgraded**: the 56 attested packages' wheels (code, not in the manifest) could be moved to "publisher-attested" by running `pypi-attestations verify` in the image build against the exact hashed files; the lock alone does not do that, and W4 did not wire it into the Dockerfile. No weight or data pin can be upgraded today: none of the publishers signs anything.
* **Trust-on-first-use and same-origin pins, and the independent evidence that would change each**:

| Pins | Category | Basis today | What independent evidence would convert it |
|---|---|---|---|
| SpliceBERT 18 members | 4 (TOFU) | GEPER computed them from the archive; no host lists per-member digests; covered by the archive digest | per-file digests published by the authors in a channel they control and sign (a signed release or a README digest list), or a second archive copy from a different host (the authors' repository points back to Zenodo) |
| SpliceBERT archive | 3 | Zenodo md5 plus GEPER's SHA-256 | a second host serving the archive, or an author-signed digest |
| HyenaDNA 2, Enformer 2, Borzoi 2, RNA-FM 2 | 3 | Hugging Face LFS oid (same host); Enformer and Borzoi are third-party conversions | a second host or the authors' own copy with the same bytes (RNA-FM: the CUHK endpoint now answers 403 and the repository the README names does not resolve); for the two ports, a functional-equivalence test against DeepMind's TF-Hub weights and Calico's originals (formats differ, so a hash cannot do it) |
| ESM-2 5 | 3 | Hugging Face (same host); the weights are a bot conversion | Meta's original `pytorch_model.bin`/`.pt` and a tensor-by-tensor equality test with the safetensors file; a second host |
| Evo 2 1 | 3 | Hugging Face (same host); W4 did not re-hash | a full-file re-hash by a second party; a second host or an Arc Institute signature |
| SPiP: 4 GitHub files | 3 | GitHub raw at a commit | a second host or an author-signed release |
| SPiP: 2 SourceForge files | 3 | SourceForge listing sha256 (same host), now re-hashed by W4 | a versioned, immutable location (a release asset at a tag) or an author-signed digest |
| CRAN `codetools` | 3 | CRAN MD5sum (same host) | the same file from R's own sources (it ships with R) or another distributor |
| SpliceFormer 10, MMSplice 6, AlphaMissense 2, CRAN 4 | 2 | two hosts agree (for SpliceFormer both are the author's accounts; for AlphaMissense and CRAN the second host's depositor or distributor identity was not verified) | a signature by the publisher over the file (none exists) |

### 11.10 Negative controls

Each new control was broken by an exact text replacement, its tests were run (they must fail), and the exact text was restored by the reverse replacement (byte identity asserted), then the tests were run again (`W4_evidence/negative_controls.py`; outputs `out/negative_controls*.txt`). All twelve behaved: AlphaMissense reuse check removed (4 failures), AlphaMissense fresh-download SHA-256 check removed (1), ESM-2 strict snapshot disabled (1), run-stamp recording removed (3), digest comparison in `verify_file` disabled (12), CRAN tarball verification removed (1), `GEPER_AUTO_INSTALL` gate removed (1), Evo 2 `local_path` hand-over removed (1), ESM-2 verification call removed (3), `artifact_integrity` key removed (3), an unhashed line appended to the lock (1), `--require-hashes` removed from the Dockerfile (2).

### 11.11 Tests and static checks (final tree)

New tests: 55 passed in 0.86s. All `test_pipe12_*.py`: 351 passed in 3.46s. `geper/tests` and `shared/tests` together, except the protected C3 file `test_c3_grch37_full_engine.py` (not run): **3 failed, 4961 passed, 82 skipped, 2795 subtests passed in 375.49s (0:06:15)** (`HF_HUB_OFFLINE=1`). The three failures are not in W4's files and are not caused by them: `test_b2_secret_scan_allowlist.py::...CI_READINESS_PACKAGE.md` (another worker's document), `shared/tests/test_static_analysis_config.py::TestRuff` (the repository-wide ruff findings in other workers' files, listed above) and `shared/tests/test_per_test_timeout.py::...ceiling` (a wall-clock ceiling on a machine busy with several concurrent workers). An earlier run of `geper/tests` alone, before the last manifest and lock edits, gave 4883 passed, 82 skipped, 0 failed. `ruff check --no-cache .` reports 5 findings at the final check (it reported 19 earlier; other workers are fixing theirs), none in any file W4 touched (they are in `clinical/tests/*`, `scripts/staging_smoke_checks.py` and `geper/tests/test_b2_secret_scan_allowlist.py`); `mypy --config-file=mypy.ini` and `mypy --config-file=mypy-wide.ini`: no issues (14 and 181 source files).
One incident, disclosed: while re-authoring the ESM-2/Evo 2 wiring tests, a first test run without network isolation let the real loader start downloads into `/home/user/GEPER/model_cache` (8.3 GB of a partial Evo 2 file and the 2.6 GB ESM-2 weights); the disk reached 100 % for a few minutes. The two directories W4 had created there (and their lock files) were deleted at once and the tests were fixed to mock the network (`HF_HUB_OFFLINE=1` was used for every later run).

### 11.12 Open items after W4, each with what is missing and who owns it

| Item | Classification | What is missing | Owner |
|---|---|---|---|
| Second-party re-derivation of every digest | OPEN (outside engineering) | A second person or the verifier agent executes `PIPE12_SECOND_REVIEWER_PROTOCOL.md` on another network and fills section 8 | the lead spawns it |
| Publisher authentication of any weight or dataset | BLOCKED BY EXTERNAL (publishers) | None of the publishers signs files; see 11.9 for what would convert each pin | publishers; no engineering fix |
| Evo 2 weights re-hash and GPU load | OPEN | A full 13 GB SHA-256 by a party with the transfer budget, and a run on a GPU host | verifier / infrastructure |
| SPiP end to end and the R installs | BLOCKED BY INFRASTRUCTURE | R and a compiler; `R CMD INSTALL` and a SPiP run were exercised only through fakes | infrastructure |
| Image build from the hashed lock | OPEN | W3 (Docker) builds from the ready Dockerfile and runs the processing suite on it; the CI workflow still installs unhashed | W3 / lead |
| Baseline date of the lock | needs a decision (register OPS-N04 `needs_decision`) | The founder or lead states which resolution date is the validated baseline | founder / lead |
| Deployment-package hash | stale | `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` must be regenerated after the freeze (W4 added five paths to `scripts/deployment_package_manifest.py` and changed the Dockerfile) | lead |
| Kim pipeline AI engine | OPEN (found by W4, outside the manifest) | `kim_pipeline/pipeline/ai/engine.py` loads DNABERT-2 (`zhihan1996/DNABERT-2-117M` at `7bce263b...`, `trust_remote_code=True`: it executes code from the repository) and `facebook/esm2_t12_35M_UR50D` at `6fbf070e...` with a pinned revision but no file digests; pin every file (including the remote-code `.py` files) and verify before `from_pretrained`; not installed in the image (`[ai]` extra) but reachable when torch and transformers are present | a follow-up work item |
| Equivalence of the ports and the safetensors conversion | OPEN | tensor or functional comparison with the originals | scientific validation |
| Time-of-check to time-of-use | by design | the parser reopens the file after the check | deployment controls |

### 11.13 W4's own run of `scripts/pipe12_rederive_manifest.py` (NOT the independent re-derivation)

Run on 2026-11-29 from the sandbox that made the pins, against the final manifest (SHA-256 `e62a7a09384ea8ddba1fe35b2f1d9000642b21368ff05663d74d7b542cd445fb`). Main run (everything but the two SourceForge files): MATCH 59; 37 of 59 artefacts were also compared with a digest the host itself publishes; 8.4 GB downloaded in 549 s.
SourceForge pass: MATCH 2 (781 MB). Metadata-only pass (`--no-download`, no digests re-derived): 62 artefacts, all `NOT_REHASHED` by construction, host digests and Range totals agreeing where the host publishes them. Reports: `W4_evidence/out/rederive_final_main.json`, `rederive_final_sf.json`. By the protocol's own independence rules this is a self-check of the script, nothing more.
The Evo 2 weights were checked by metadata and Range probes only (`NOT_REHASHED`), as the protocol says for files above 1.5 GB without `--include-large`.

### 11.14 Reproduction (W4)

```
cd /home/user/GEPER; PY=<repo venv>; export PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
$PY -m pytest -p no:cacheprovider -q geper/tests/test_pipe12_*.py geper/tests/test_ops_n04_model_stack_lock.py geper/tests/test_evo2.py geper/tests/test_ops_n07_ci_and_image_pins.py geper/tests/test_transformers_pin_matches_image.py
python3 -I scripts/pipe12_rederive_manifest.py --manifest geper/pipeline/models/checkpoint_manifest.json --report rederive_report.json
python3 -I scripts/pipe12_lock_survey.py geper/requirements-model-stack.lock > survey.json
python3.12 -m venv /tmp/v && /tmp/v/bin/pip install --no-cache-dir --require-hashes --no-deps --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r geper/requirements-model-stack.lock
```

## Appendix B. W4 additions to the per-artefact table (Appendix A is V4's, unchanged except where marked)

| artifact id | pinned reference | pinned sha256 (prefix) | bytes | host's own digest | second source | W4 re-derivation 2026-11-29 | cat. |
|---|---|---|---:|---|---|---|:-:|
| `hf:facebook/esm2_t33_650M_UR50D:model.safetensors` | HF `facebook/esm2_t33_650M_UR50D` (= `biohub/...`) @ `08e4846e537177426273712802403f7ba8261b6c` | `a08adabb949fa67a...` | 2,609,506,392 | HF LFS oid == pin | none (HF only) | streamed sha256 == pin (186 s) | 3 |
| `hf:facebook/esm2_t33_650M_UR50D:config.json` | same | `539095c22efc52a0...` | 724 | git blob id == blob sha1 of the bytes | none | sha256 == pin, under both repo names | 3 |
| `hf:facebook/esm2_t33_650M_UR50D:special_tokens_map.json` | same | `3aedcd4211c0d43a...` | 125 | git blob id | none | same | 3 |
| `hf:facebook/esm2_t33_650M_UR50D:tokenizer_config.json` | same | `7e9161ecdb548ec4...` | 95 | git blob id | none | same | 3 |
| `hf:facebook/esm2_t33_650M_UR50D:vocab.txt` | same | `0b82cc0a7c7cf9e5...` | 93 | git blob id | none | same | 3 |
| `hf:arcinstitute/evo2_7b_base:evo2_7b_base.pt` | HF `arcinstitute/evo2_7b_base` @ `074097e9dc788e8bfe045d6495b9f6153a7c6bfc` | `d8a0e775a5d84992...` | 13,006,429,947 | HF LFS oid (API, git-lfs pointer, `x-linked-etag`) == pin | none | **NOT re-hashed by W4** (V4's full stream equals it); Range probes equal the size | 3 |
| `alphamissense.AlphaMissense_hg38.tsv.gz` | GCS generation 1691073413649109 | `0516cfd71c0767ac...` | 642,961,469 | GCS md5Hash == md5 | Zenodo 10813168: md5, size, SHA-256 equal | streamed sha256 == pin (both hosts) | 2 |
| `alphamissense.AlphaMissense_hg19.tsv.gz` | GCS generation 1691073495414540 | `4404a16553e3c878...` | 622,293,310 | GCS md5Hash == md5 | Zenodo 10813168: md5, size, SHA-256 equal | streamed sha256 == pin (both hosts) | 2 |
| `cran:iterators_1.0.14.tar.gz` | CRAN `iterators` 1.0.14 | `cef3075a0930e1408...` | 300,266 | CRAN MD5sum == md5 | Debian `orig.tar.gz` byte-identical | sha256 == pin | 2 |
| `cran:foreach_1.5.2.tar.gz` | CRAN `foreach` 1.5.2 | `56338d8753f9f68f2...` | 89,758 | CRAN MD5sum == md5 | Debian byte-identical | sha256 == pin | 2 |
| `cran:doParallel_1.0.17.tar.gz` | CRAN `doParallel` 1.0.17 | `b96a25ad105a654d7...` | 164,254 | CRAN MD5sum == md5 | Debian byte-identical | sha256 == pin | 2 |
| `cran:randomForest_4.7-1.2.tar.gz` | CRAN `randomForest` 4.7-1.2 | `aad33227b648bad50...` | 81,974 | CRAN MD5sum == md5 | Debian byte-identical | sha256 == pin | 2 |
| `cran:codetools_0.2-20.tar.gz` | CRAN `codetools` 0.2-20 | `3be6f375ec178723d...` | 38,683 | CRAN MD5sum == md5 | none | sha256 == pin | 3 |
| `spip.transcriptome_hg19.RData` (V4 row updated) | SourceForge `/download` (no immutable id) | `13c5261e8368c924...` | 385,813,776 | SourceForge listing sha256 == pin | none | **re-hashed**: 12-range assembly and a plain stream == pin | 3 |
| `spip.transcriptome_hg38.RData` (V4 row updated) | SourceForge `/download` (no immutable id) | `99030c6553756f25...` | 395,232,385 | SourceForge listing sha256 == pin | none | **re-hashed**: 12-range assembly and a plain stream == pin | 3 |

The V4 Appendix A rows for the two SourceForge files above say "NOT re-hashed"; Appendix B supersedes them. The closing line of Appendix A ("Not in the manifest (category 5)") is superseded: nothing is category 5 any more.
