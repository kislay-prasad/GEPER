# PIPE-12 second-reviewer protocol: independent re-derivation of every pinned digest

Written by closure worker W4, 2026-11-29. **Self-contained**: it can be followed by a person (or an agent) who has not read any other GEPER
document. It describes one procedure, one script and the acceptance rules.

**Status of this protocol: NOT YET EXECUTED BY ANYONE INDEPENDENT.** Worker W4 wrote the script and ran it once, on the same sandbox network that
produced the pins (a self-check of the script, recorded in section 9 below and in the PIPE-12 report, section 11.13). That run is **not** the independent re-derivation. The lead will spawn
a separate verifier agent that follows this document without having read W4's work; until that verifier (or a second person on another
network) has completed section 4 and filled in section 8, no claim of independent reproduction may be made for any digest.

## 1. What is being checked, and what a "match" means

GEPER refuses to load a model checkpoint, a reference dataset or an R package unless the bytes on disk have a SHA-256 equal to the one written
in `geper/pipeline/models/checkpoint_manifest.json` (the **manifest**: 62 artefacts at the time of writing). Those digests were all produced by
GEPER's own tooling from downloads made from one machine. This protocol asks a second person, on a different machine and network, to rebuild each digest
**from the publishers' hosts** and compare, so that "the pin is wrong", "the host served something else that day" and "one network was
intercepted" are each excluded or exposed.

A **match** means: the bytes the host serves today hash to the manifest's value, and (where the host publishes its own digest for the file) the host's digest agrees too.
It does **not** mean the authors released those bytes: no checkpoint weight in the manifest is signed by its publisher, and a digest computed by anybody is
never publisher authentication. Do not describe any result of this protocol as "authenticated by the publisher".

Independence rules (all must hold, or the run does not count as independent):

1. A different person (or a different agent instance) from whoever created or last edited the manifest.
2. A different machine and, if at all possible, a different network egress (different ISP or proxy) from the one used to create the pins.
3. The reviewer uses **only** the script and the manifest named below, and the hosts' own pages; they do not import GEPER code, do not run GEPER's loaders, and do
   not copy digests from any GEPER document into their own comparison.
4. The reviewer records, before running anything, the SHA-256 of the two files they were handed (section 3), and compares them with the values given to them by the
   lead **through a different channel** from the one that delivered the files.

## 2. Prerequisites

* Python 3.9 or newer and nothing else installed (the script uses the standard library only). No GEPER checkout, no torch, no network proxy tool.
* HTTPS access to: `huggingface.co` (and its CDN hosts, e.g. `*.hf.co`), `raw.githubusercontent.com`, `zenodo.org`, `pypi.org` and
  `files.pythonhosted.org`, `cran.r-project.org`, `storage.googleapis.com`, `sourceforge.net` (and its mirror `*.dl.sourceforge.net`).
  If a corporate proxy is in the way, set `HTTPS_PROXY` (and, for a private CA, `SSL_CERT_FILE`); **never** disable certificate verification: a run with
  verification off is not valid.
* Bandwidth and time (measured on the sandbox network, 2026-11-29; yours will differ): the default run streams about 6.6 GB and writes nothing to disk except the report. W4's run of everything except the two SourceForge files and Evo 2, with ESM-2 included (8.4 GB), took 9 minutes; the two SourceForge transcriptomes
  (about 390 MB each) are served at 0.3 to 0.4 MB/s per stream, so a default run takes 45 to 60 minutes in total (use `--only` to split it into two runs started in parallel: one with `--only 'spip\.transcriptome'` and one with the negative lookahead `--only '^(?!spip\.transcriptome)'`).
  The two largest files are **skipped by default** (ESM-2 weights 2.6 GB and Evo 2 weights 13 GB are above `--large-bytes 1500000000`): the script then checks the host's own digest and
  two HTTP Range requests and reports `NOT_REHASHED`. Add `--include-large` to download and hash them as well (about 15.6 GB more).

## 3. Obtain and fingerprint the two files

You need exactly two files from the repository checkout under review:

| File | Role |
|---|---|
| `geper/pipeline/models/checkpoint_manifest.json` | the claim: every artefact, its source URL, its pinned SHA-256 and size |
| `scripts/pipe12_rederive_manifest.py` | the checker (standard library only; read it before running: it is about 670 lines and makes only HTTPS GET requests) |

1. `sha256sum geper/pipeline/models/checkpoint_manifest.json scripts/pipe12_rederive_manifest.py` (or `python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" <file>`).
2. Write both values in section 8 and compare them with the values the lead gave you out of band. If they differ, stop: you hold different files from the ones under review.
3. Read the script. It must perform only HTTP GET requests (and Range GETs) and write nothing but the `--report` file.

## 4. Procedure

Record first: the date and time (UTC), your name or agent identifier, the machine, the network (provider or ASN), `python3 --version`.

**Step 1: default run** (about 6.6 GB; no large files):

```
python3 scripts/pipe12_rederive_manifest.py \
    --manifest geper/pipeline/models/checkpoint_manifest.json \
    --report rederive_report.json 2>&1 | tee rederive.log
echo "exit status: $?"
```

Expected on a healthy network (what W4 saw; yours should be identical in the `counts`): every artefact `MATCH` except the two large ones (`hf:facebook/esm2_t33_650M_UR50D:model.safetensors`
and `hf:arcinstitute/evo2_7b_base:evo2_7b_base.pt`), which are `NOT_REHASHED`, so the exit status is 1 unless you add `--allow-not-rehashed`. Any `MISMATCH`, `HOST_DISAGREES` or `ERROR` is a finding
(section 6).

**Step 2: the large files** (optional, strongly preferred for ESM-2; Evo 2 needs 13 GB of transfer and a few minutes of hashing):

```
python3 scripts/pipe12_rederive_manifest.py --manifest geper/pipeline/models/checkpoint_manifest.json \
    --include-large --max-download-gb 30 --only 'esm2|evo2' --report rederive_large.json
```

**Step 3: the host-metadata-only pass** (30 seconds; independent of step 1 because it asks every host what it says without downloading anything):

```
python3 scripts/pipe12_rederive_manifest.py --manifest geper/pipeline/models/checkpoint_manifest.json \
    --no-download --allow-not-rehashed --report rederive_meta.json
```

**Step 4: the hash-pinned Python dependency lock** (`geper/requirements-model-stack.lock`, 122 requirements (120 resolved + borzoi-pytorch and mmsplice), if it was delivered to you):

```
python3 scripts/pipe12_lock_survey.py geper/requirements-model-stack.lock > lock_survey.json
```

Check in `lock_survey.json`: every package other than `torch`, `torchvision`, `torchaudio` (PyTorch CPU index; they have no PyPI release) has `"hash_in_index": true` and an
empty `"unknown_hashes"` (a lock hash that PyPI does not list for that version is a finding). To verify the PEP 740 attestations of the wheels that have one, in a throw-away
virtual environment: `python3 -m venv /tmp/att && /tmp/att/bin/pip install pypi-attestations`, then for each file with a non-null `attestation` in the survey:
`/tmp/att/bin/pypi-attestations verify pypi --repository https://github.com/<publisher repository from the survey> pypi:<filename>`. Expected: `OK` for every one. To prove the lock installs
(optional, 3.5 GB of disk, Linux x86_64, CPython 3.12): `python3.12 -m venv /tmp/v && /tmp/v/bin/pip install --no-cache-dir --require-hashes --no-deps --index-url
https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r geper/requirements-model-stack.lock`.

**Step 5: spot-check three digests by hand with a tool that is not the script** (this guards against a bug in the script itself). For example:
`curl -sL "https://huggingface.co/EleutherAI/enformer-official-rough/resolve/affe5713ae9017460706a44108289b13c5fee16c/config.json" | sha256sum` must equal the manifest's value for
`hf:EleutherAI/enformer-official-rough:config.json`; `curl -sL https://cran.r-project.org/src/contrib/foreach_1.5.2.tar.gz | sha256sum` that of `cran:foreach_1.5.2.tar.gz`; and
`curl -sL "https://storage.googleapis.com/dm_alphamissense/AlphaMissense_hg19.tsv.gz?generation=1691073495414540" | sha256sum` that of `alphamissense.AlphaMissense_hg19.tsv.gz`.
Pick at least one artefact of each of: Hugging Face, GitHub raw, Zenodo, PyPI wheel member, CRAN, GCS, SourceForge across your spot checks over time; three is the minimum for this run.

## 5. How to read the report

`rederive_report.json` has a `summary` (manifest SHA-256, counts per status, bytes downloaded, number of artefacts that were compared with a digest the **host itself publishes**) and one record
per artefact: pinned and computed SHA-256 and size, `status`, `host_checks` (each with `agrees`: true, false or null when the comparison was not possible), `notes`.

| Status | Meaning | Counts as |
|---|---|---|
| `MATCH` | computed digest and size equal the pin; every available host digest agrees | evidence for the pin |
| `MISMATCH` | computed digest or size differs from the pin | **finding**: the pin is wrong, or the host serves other bytes today |
| `HOST_DISAGREES` | computed equals the pin but the host's own published digest for the file differs | **finding**: host metadata and bytes disagree |
| `NOT_REHASHED` | bytes not downloaded (large file or `--no-download`) | weaker evidence: only host metadata and Range probes. State it; never write "re-derived" for it |
| `ERROR` | unreachable host or unusable response | not evidence either way; retry from another network or record as not verified |

An artefact is **independently re-derived** only if its status is `MATCH` in a run that satisfies all four independence rules. The report's field `independent_host_digest_compared` says whether the host
published a digest that was also compared (true for Hugging Face LFS files, the Hugging Face non-LFS files through their git blob id, GCS, CRAN, Zenodo, PyPI and the SourceForge listing; false
for the files served only by `raw.githubusercontent.com`, where the second source is the Zenodo copy of the SpliceFormer checkpoints and nothing else for SPiP). Where it is false the evidence is "the same
bytes twice from one host" at best; say so.

Artefact families and the strongest evidence each can give (do not claim more):

| Family | Where the bytes come from | Independent digest the script compares | Trust category if everything matches |
|---|---|---|---|
| SpliceFormer (10) | GitHub raw at commit `2c225dc2` | Zenodo record 14019451 zip member (a different host) | 2: independently cross-checked (same authors on both hosts) |
| MMSplice (6 members) | PyPI wheel `mmsplice==2.4.0` | PyPI wheel digest; members of the wheel | 2 for the six members (GitHub blob corroboration is outside this script) |
| SpliceBERT (archive + 18 members) | Zenodo 7995778 | Zenodo md5 (archive only; the 18 member digests were computed by GEPER) | 3 (archive), 4 (members) |
| HyenaDNA, Enformer, Borzoi, RNA-FM (8 files) | Hugging Face at a pinned commit | Hugging Face LFS oid / git blob id (same host) | 3 |
| ESM-2 (5), Evo 2 (1) | Hugging Face at a pinned commit | Hugging Face LFS oid / git blob id (same host) | 3 |
| AlphaMissense (2) | Google Cloud Storage generation | GCS `md5Hash` (same host) | 3 |
| CRAN R packages (5) | cran.r-project.org | CRAN `PACKAGES` MD5sum (same host) | 3 |
| SPiP reference data (4 GitHub + 2 SourceForge) | GitHub raw at commit; SourceForge `/download` | SourceForge listing sha256 (same host); none for GitHub | 3 |

## 6. If something does not match

Do not edit the manifest and do not "fix" anything. Record the artefact id, the pinned and the computed values, the final host the bytes came from (`served_from` in the report), your network, and re-run that one artefact
(`--only '<id>'`) once more from a second network if possible. A persistent `MISMATCH` means the manifest entry (or what the host serves) changed after the pin; report it to the lead as an open finding.
A `HOST_DISAGREES` for a Hugging Face or GCS file is also reportable: GEPER's pin equals the bytes but the host's metadata does not describe them.

## 7. What the lead does with the result

The lead spawns the independent verifier agent and attaches its section 8 to the closure record. A trust category in the PIPE-12 report moves from "pinned by GEPER, not re-derived by a second party" to "re-derived by a second party on date D, network N"
**only** for artefacts whose record in that verifier's report is `MATCH`. Nothing in this protocol upgrades any artefact to "publisher-authenticated"; for that, see the list of what independent evidence would be needed,
per artefact, in `docs/review/PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md` section 7.

## 8. Reviewer's record (to be completed by the second reviewer; blank until then)

| Field | Value |
|---|---|
| Reviewer name or agent identifier | |
| Date and time (UTC) of the run | |
| Machine and operating system | |
| Network (provider / ASN) and whether it differs from the one that created the pins | |
| `python3 --version` | |
| SHA-256 of `checkpoint_manifest.json` as received | |
| SHA-256 of `pipe12_rederive_manifest.py` as received | |
| Values given by the lead through the other channel (equal?) | |
| Step 1 `counts` line from the report summary | |
| Step 2 (large files) run? result | |
| Step 3 (metadata only) `counts` | |
| Step 4 lock survey: packages with `hash_in_index` false (expected: the three `+cpu` torch packages only) | |
| Step 4 attestations verified OK / failed | |
| Step 5 hand spot checks (artefact id, command, equal?) | |
| Artefacts with `MISMATCH`, `HOST_DISAGREES` or `ERROR` | |
| Statements the reviewer is NOT willing to make | |
| Signature or identifier of the reviewer | |

## 9. Self-check of the script by its author (NOT an independent run)

W4 ran the script on 2026-11-29 from the sandbox that created the pins: see section 11.13 of `docs/review/PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md` for the recorded counts. That run proves the script works and that the manifest equals what the
hosts served to that sandbox that day; by the independence rules it proves nothing more.
