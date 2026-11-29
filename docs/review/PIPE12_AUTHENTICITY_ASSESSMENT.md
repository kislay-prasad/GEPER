# PIPE-12 authenticity assessment of the pinned model artifacts

Date of live queries: 2026-11-28. Read-only research; nothing in the repository other than this file was changed.
Subject: `geper/pipeline/models/checkpoint_manifest.json` (49 artifacts, 4 bundles, 2 not-yet-pinned) and
`docs/MODEL_CHECKPOINT_INTEGRITY.md`.

The question here is not "are the bytes unchanged since we hashed them" (PIPE-12 answers that) but "are they the bytes the
model authors published". Every figure below was retrieved live from the upstream source named next to it, not recalled.

## 1. Summary for the founder

**Short answer: none of the 49 pinned artifacts is cryptographically authenticated by its publisher. 16 of 49 have a genuine
second channel that matches. The other 33 are only "the host agrees with itself".**

| Category | Meaning | Artifacts | Count |
|---|---|---|---:|
| A. Authenticity verified | Publisher signature/attestation actually verified | none (see 1.1 for a code-only exception) | **0** |
| B. Independent second channel | Same bytes served through different infrastructure, matches our digest | SpliceFormer 10 replicate checkpoints; MMSplice 5 `.h5` weights + `layers.py` | **16** |
| C. Same-origin checksum | Checksum from the same host that serves the file | SpliceBERT 19 (archive + 18 members); Enformer 2; Borzoi 2; HyenaDNA 2; RNA-FM/mRNA-FM 2; SPiP 6 | **33** |
| D. Local only | Nothing upstream to compare | none (every artifact has at least a host-side value) | **0** |
| Not pinned | ESM-2 `model.safetensors`, Evo 2 `evo2_7b_base` | refused by the loader today | 2 |

(Totals: 0 + 16 + 33 + 0 = 49 manifest artifacts. The 4 bundles are groupings of the same files and are not counted separately.)

**What this means in plain terms.**

* The strongest evidence: the 10 SpliceFormer checkpoints and the MMSplice weights, because a copy of the same bytes lives
  somewhere else (Zenodo for SpliceFormer; the authors' GitHub repository for MMSplice) and matches our digests exactly. A
  compromise of only one of the two hosting channels, or a poisoned download on our side, would show up as a mismatch.
* The weakest: Enformer and Borzoi. The files we pin are **third-party PyTorch ports** (by individual community
  maintainers), not files published by DeepMind or Calico. Even a perfect match against HuggingFace says nothing about whether
  the port is faithful to the original; no byte-level comparison with the originals is possible. RNA-FM, HyenaDNA and SpliceBERT
  are the authors' own uploads but have no second channel at all.
* In every case an attacker who controlled the author's account (HuggingFace, Zenodo, GitHub, SourceForge) could change the file
  and the checksum together. None of these authors sign their releases, and none of the pinned digests are quoted in a paper,
  README or any other place we could find.
* The practical risk is lowest where the reference is immutable and the host is reputable (HF commit SHAs, Zenodo record,
  git commit SHAs), and highest where the loader follows a movable reference (RNA-FM `main`, SPiP `master`, and, notably,
  SpliceFormer's production path which uses the movable tag `v1.0.0`, see section 2).
* **Nothing here says the weights are scientifically or clinically good.** Authenticity is also not validation.

### 1.1 The one thing that was verified cryptographically (code, not weights)

`borzoi-pytorch==0.5.1` (the Python package that loads Borzoi; Dockerfile lines 264-289) carries a PEP 740 PyPI attestation from
a GitHub Actions trusted publisher. It was verified with
`pypi-attestations verify pypi --repository https://github.com/johahi/borzoi-pytorch pypi:borzoi_pytorch-0.5.1-py3-none-any.whl`
-> `OK: borzoi_pytorch-0.5.1-py3-none-any.whl`. This proves the wheel was built by that repository's `publish.yml`. It is not a
model weight and is not in the manifest, so it does not change the A count for weights. No other package checked
(`mmsplice` 2.4.0 wheel and sdist, `evo2` 0.6.0 wheel and sdist, `enformer-pytorch` 0.8.12, `rna-fm` 0.2.2) has any attestation
(PyPI integrity endpoint returned 404 "No provenance available").

## 2. Per-family evidence table

"Match" means: value retrieved live today equals the digest GEPER pinned (SHA-256 unless stated). "Reference" is what the loader
actually follows, with the file and line that sets it.

| Family / ids | Cat. | Evidence (exact URL queried) and what was retrieved | Match | Reference immutability (loader) |
|---|---|---|---|---|
| **SpliceFormer** `spliceformer.transformer_encoder_40k_171022_0..9` (10) | **B** | Zenodo record 14019451 `https://zenodo.org/api/records/14019451` (GitHub-to-Zenodo archive of tag v1.0.0, created 2024-10-31, creator B. A. Jonsson); its zip `https://zenodo.org/api/records/14019451/files/benniatli/Spliceformer-v1.0.0.zip/content` downloaded (148,315,754 B, md5 `79f23ea4bbdf4dfd744b669b1efe6105` = Zenodo md5). All 10 `Results/PyTorch_Models/transformer_encoder_40k_171022_*` members have identical size and SHA-256 to our pins. The zip comment is `2c225dc23794007d7fc0db6b710b5addf2330303`, our pinned commit. | **Yes, 10/10** | **Mixed.** `spliceformer/loader.py:48` pins the commit, but the production path `pipeline/models/spliceformer_plugin.py:242` passes `CONFIG.splicing.SPLICEFORMER_SOURCE_REF`, whose default is the tag `v1.0.0` (`config.py:2370`). Live: `git ls-remote https://github.com/benniatli/Spliceformer.git` shows `refs/tags/v1.0.0` = `2c225dc2...` (lightweight tag, no peeled line) and `main` = `875b6a00...`. The tag can be moved by the owner; the digest refuses a changed file. |
| **MMSplice** `mmsplice.{Acceptor,Donor,Exon,Intron3,Intron5}.h5`, `mmsplice.layers.py` (6) | **B** | (1) PyPI `https://pypi.org/pypi/mmsplice/2.4.0/json`: wheel sha256 `d70a3a28...b60a` (re-downloaded, 62,420,667 B, matches) and sdist sha256 `e467f5a9...c0ed` (re-downloaded). (2) GitHub `https://github.com/gagneurlab/mmsplice` (blobless clone, `git cat-file blob HEAD:mmsplice/models/*.h5` and `mmsplice/layers.py`, HEAD = `31513da` "Version 2.4 (#67)", 2023-05-23, same day as the PyPI upload). Wheel members, sdist members and the GitHub blobs are byte-identical for all 6 files and equal our pins. Git history: the five `.h5` last changed 2019-08-12 (`96cd911`), `layers.py` 2021-11-12 (`0cc5721`). | **Yes, 6/6 on all three sources** | **Weak.** `Dockerfile:339` installs `mmsplice==2.4.0` by version only (no `--require-hashes`); the runtime fallback `pipeline/models/mmsplice/loader.py:63,115` runs `pip install --no-deps mmsplice` with no version at all. A PyPI version is immutable in practice (a file cannot be re-uploaded under the same name) but nothing in GEPER pins the wheel hash. Digests still refuse different content. GitHub has no `v2.4.0` tag (tags stop at `v0.2.7`). |
| **SpliceBERT** `splicebert.archive.models.tar.gz` + 18 members (3 checkpoints x 6 files) (19) | **C** | Zenodo `https://zenodo.org/api/records/7995778`: record published 2023-06-02, `revision: 2`, last modified the same day, `is_last: true`, only version of concept 7995777; file `models.tar.gz` size 217,605,407, `checksum md5:a51911d7d59fa6f0b07db4abaa820d84`. Re-downloaded today from `https://zenodo.org/api/records/7995778/files/models.tar.gz/content`: md5 matches, SHA-256 `2d07fb04...6662` matches the pin, and all 18 pinned members match; the only unlisted member is `models/README.md`. The authors' GitHub README (`https://raw.githubusercontent.com/biomed-AI/SpliceBERT/main/README.md`, line 18 and 33) and `download.sh` link the same DOI and URL, but quote no digest. | **Yes (md5 and SHA-256)** | **Good.** `splicebert/loader.py:32` pins record `7995778` (overridable by env `GEPER_SPLICEBERT_ZENODO_RECORD`, `config.py:2387`, but any other record needs its own manifest entry). The 18 members are derived from the archive and inherit its evidence. |
| **HyenaDNA** `hyenadna.hyenadna-medium-450k-seqlen.{config.json,weights.ckpt}` (2) | **C** | `https://huggingface.co/api/models/LongSafari/hyenadna-medium-450k-seqlen/tree/820fe013ec58c0f87f8caba21af0c48fdc8d0ddd?recursive=1`: `weights.ckpt` 165,322,737 B, `lfs.oid` `3e315ab5...a1b`; `config.json` is a plain git blob (oid `a0f877c0...`, I re-derived the git blob SHA-1 from the downloaded bytes: equal). Model `sha` (HEAD of `main`) = `820fe013...` = pinned. Commit list shows no signature field. | **Yes** | **Good.** Weights commit `models/hyenadna.py:117`, checked out at `:412`; code commit `:80`. Live HF `main` and GitHub `main` still equal both pins. |
| **Enformer** `hf:EleutherAI/enformer-official-rough:{config.json,pytorch_model.bin}` (2) | **C** | `https://huggingface.co/api/models/EleutherAI/enformer-official-rough/tree/affe5713ae9017460706a44108289b13c5fee16c?recursive=1`: `pytorch_model.bin` 1,005,149,571 B, `lfs.oid` `99b09d60...439c` (metadata only; file not re-downloaded); `config.json` git-blob check as above. Commits are by HF user `lucidrains` (an individual), repo README says "official weights released by Deepmind, ported over to Pytorch". | **Yes** | **Good.** `pipeline/models/enformer_plugin.py:80` (commit SHA, used at `:278-279`); live `main` = pinned. Repo id is env-overridable (`config.py:2351`) but digests exist only for this repo. |
| **Borzoi** `hf:johahi/borzoi-replicate-0:{config.json,model.safetensors}` (2) | **C** | `https://huggingface.co/api/models/johahi/borzoi-replicate-0/tree/521db103372769581b8d1d616e6a3b496da490c5?recursive=1`: `model.safetensors` 743,692,788 B, `lfs.oid` `d839593c...2f75` (metadata only). Repo README is a 53-byte stub; the port's GitHub README (`johahi/borzoi-pytorch`) says "Ported weights (with permission)". Calico's original is a Keras `.h5` on GCS (`https://storage.googleapis.com/seqnn-share/borzoi/f0/model0_best.h5`, from `calico/borzoi` README); not byte-comparable. | **Yes** | **Good.** `pipeline/models/borzoi_plugin.py:82` (commit SHA, used `:293-294`); live `main` = pinned. Repo is a personal account, not Calico. |
| **RNA-FM / mRNA-FM** `rna-fm.rna_fm_t12`, `rna-fm.mrna_fm_t12` (2) | **C** | `https://huggingface.co/api/models/cuhkaih/rnafm/tree/main?recursive=1`: `RNA-FM_pretrained.pth` 1,194,424,423 B `lfs.oid` `5b5d7d87...5e99`; `mRNA-FM_pretrained.pth` 957,183,401 B `lfs.oid` `41332452...f7624f`. HF account `cuhkaih` created the repo 2025-05-26; the authors' GitHub README (`ml4bio/RNA-FM`, line 222) links `huggingface.co/cuhkaih/rnafm`, which corroborates who owns the account but quotes no digest. The README's other listed HF repo `ml4bio/RNA-FM` returns "Invalid username or password" (does not exist). The original `https://proj.cse.cuhk.edu.hk/rnafm/api/download?...` still returns HTTP 403. | **Yes** | **Movable.** `models/rna_fm.py:229-232` calls `hf_hub_download` with no `revision`, so it follows `main` (live `main` = `91d4a46d...`, files unchanged since the May 2025 upload). Digest refuses changes. |
| **SPiP GitHub files** `spip.{model,RefFiles,dataRefSeqhg19,dataRefSeqhg38}.RData` (4) | **C** | `https://github.com/LBGC-CFB/SPiP` (blobless clone, `git cat-file blob origin/master:RefFiles/<file>`): all 4 equal our pins (a third download, over the git protocol rather than raw.githubusercontent). Same host as the loader's source, so not independent. Git shows each file last changed 2019-03-01 (RefFiles), 2020-02-05 (dataRefSeq*), 2021-04-22 (model); `master` = `cae95fe0...` (2023-04-19), unsigned. | **Yes** | **Movable.** `pipeline/models/spip/loader.py:51` uses branch `master`. Pinning to commit `cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0` would be immutable. |
| **SPiP transcriptome** `spip.transcriptome_hg19.RData`, `..._hg38.RData` (2) | **C** | SourceForge file listing `https://sourceforge.net/projects/splicing-prediction-pipeline/files/transcriptome/` (`net.sf.files` JSON): hg19 sha256 `13c5261e...a760ec`, hg38 sha256 `99030c65...f1b0f1ab` (plus sha1, md5). SourceForge both serves and lists them. The authors' GitHub README (lines 8, 49-50) links these same URLs, which corroborates the location only. Files not re-downloaded (385 MB, 395 MB, over the 300 MB limit). | **Yes** | **Movable.** `spip/loader.py:52-55`: a SourceForge `/download` URL with no version. Any uploader with project rights can replace a file. |
| **ESM-2** `facebook/esm2_t33_650M_UR50D` `model.safetensors` | not pinned | `https://huggingface.co/api/models/facebook/esm2_t33_650M_UR50D/tree/08e4846e537177426273712802403f7ba8261b6c?recursive=1` (the API now redirects 307 to `biohub/esm2_t33_650M_UR50D`, same revision): `model.safetensors` 2,609,506,392 B, `lfs.oid` `a08adabb949fa67ad3c14b509d04fd60368b35007b0095e3358f81200c4f4db0`. That revision is commit "Adding `safetensors` variant of this model (#2)" by the HF `SFconvertbot`; the PyTorch weights were uploaded by HF staff (`Rocketknight1`), not Meta. Meta's original `.pt` is at `https://dl.fbaipublicfiles.com/fair-esm/models/esm2_t33_650M_UR50D.pt` (HEAD: 2,604,537,549 B, S3 multipart ETag, no content hash). | no digest in GEPER | `models/esm2.py:26` pins commit `08e4846e...` (live `main` equal), but the loader refuses to run until a digest is pinned. If pinned from the LFS oid it would be C; the file is a bot conversion of a conversion. |
| **Evo 2** `evo2_7b_base` | not pinned | `https://huggingface.co/api/models/arcinstitute/evo2_7b_base/tree/074097e9dc788e8bfe045d6495b9f6153a7c6bfc?recursive=1`: `evo2_7b_base.pt` 13,006,429,947 B, `lfs.oid` `d8a0e775a5d849921b8725837c6a3cbc71fa15e712f4189a2ed52ef955aad29b`. Uploaded 2025-02-16 by individual HF user `gbrixi` into the `arcinstitute` org; unchanged since (later commits are README only). Package `evo2==0.6.0` (`requirements.txt:108`) has no PyPI attestation. | no digest in GEPER | GEPER sets no revision (the `evo2` package fetches); refused today. Would be C if pinned from the oid. |

Cross-cutting observations:

* **No signatures anywhere.** None of the HuggingFace tree listings at the pinned revisions contains a signature or sigstore
  file, and the HF commits API returns no signature/verification field. Zenodo records carry no signature. GitHub commits for
  the pinned SpliceFormer commit `2c225dc2...` and SPiP `master` are unsigned (`git verify-commit`, `%G?` = `N`).
* **GitHub "signed" commits are not author signatures.** The pinned HyenaDNA code commit `d553021b...` and MMSplice `31513da`
  carry a valid signature by GitHub's `web-flow` key (`4AEE18F83AFDEB23`, obtained from keyserver.ubuntu.com; reported
  "expired" now but valid when made). That key signs merges done in the GitHub web UI. It attests that GitHub performed the
  merge, not that the named author or the weights are genuine. HyenaDNA's commit is code, which is outside the manifest anyway.
* **Authenticity of an artifact does not follow from the publisher's reputation.** Enformer, Borzoi and ESM-2 are
  conversions made by people other than the original model owners (section 3, threat T6).

## 3. What this does and does not protect against

| # | Threat | Covered by PIPE-12 alone | Covered given the evidence above |
|---|---|---|---|
| T1 | File altered or corrupted on our disk/cache after first hash | Yes | Yes |
| T2 | Corrupted or truncated transfer | Yes | Yes |
| T3 | Upstream host later swaps the file under the same reference (movable tag/branch, replaced upload) | Yes, refused at load (digest mismatch) | Yes |
| T4 | Our first download (2026-11-28) was served a bad file by a poisoned mirror, proxy, DNS or CDN, and we pinned it | No | Detected for the 16 B artifacts (an independent channel agrees). For the 33 C artifacts, only if the attacker did not also control the host's own checksum. I re-fetched the SpliceBERT archive and the SpliceFormer/MMSplice files today over the same network: matching, but this shares our network path, so it only argues against a transient attack. |
| T5 | Upstream account compromised (HF, Zenodo, GitHub, SourceForge) and weights changed, then checksum published by the same host | No | Not for C. For B: only if the second channel predates the compromise. Zenodo 14019451 was archived 2024-10-31 and MMSplice's GitHub history shows the weights unchanged since 2019/2021, so a swap after those dates would be visible. A compromise before them is not excluded. |
| T6 | The artifact is a third-party port or conversion that is not faithful to the original (Enformer, Borzoi, ESM-2 safetensors) | No | No. The files are authentic only to the porter's account; fidelity needs a functional test, not a hash. |
| T7 | The model authors themselves published a malicious or defective model | No | No. Out of scope for any hash. |
| T8 | Pickle/`.h5`/`.RData` content that executes code on load (`.pth`, `.ckpt`, `.bin`, `.RData`, `layers.py`) | No (integrity is not safety) | No. A matching digest of a hostile pickle still runs. Safetensors (Borzoi) is the only non-executable format among the pinned weights. |
| T9 | Attacker edits the manifest or loader code | No | Out of scope (review and deployment controls). |
| T10 | Dependency code (`evo2`, `rna-fm`, `enformer-pytorch`, `mmsplice`, `borzoi-pytorch` wheels) tampered | No | Only `borzoi-pytorch` 0.5.1 has a verifiable attestation (section 1.1). The others are unauthenticated and not hash-pinned in `Dockerfile`/`requirements.txt`. |

## 4. Remediation options, ranked by cost

"Self" = GEPER can do alone. "Authors" = needs the model authors or a platform owner.

| Rank | Option | Cost | Who | What it buys | Weakness |
|---:|---|---|---|---|---|
| 1 | Make the SpliceFormer production path use the pinned commit: change `config.py:2370` default (and the env override) to the 40-hex SHA, or have `spliceformer_plugin.py:242` ignore a tag. | Minutes | Self | Removes the one place where a movable tag is the effective reference. | Digest already protects; this removes noise. |
| 2 | Pin movable references: RNA-FM `hf_hub_download(..., revision="91d4a46d28d8054a7b429955e8fc0c253ba0afd6")` (`models/rna_fm.py:229`); SPiP `master` -> commit `cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0` (`spip/loader.py:51`); install `mmsplice==2.4.0` with a wheel hash (`--require-hashes`, `Dockerfile:339`) and use the same version in the runtime fallback (`mmsplice/loader.py:115`). | Hours | Self | Immutable references everywhere that supports them; mismatches become a clear "upstream moved" instead of a silent re-pin. | No authenticity gain by itself. |
| 3 | Record the second-channel evidence found here in the manifest (`upstream_crosscheck`): Zenodo 14019451 for SpliceFormer, `gagneurlab/mmsplice@31513da` for MMSplice, with the exact commands, so the B status is reproducible and reviewed. | Hours | Self | Turns this document's finding into a controlled, testable claim. | Same-author caveat (section 3, T5). |
| 4 | Two-person, two-network re-derivation: a second person re-hashes every artifact from a different network and machine and signs off in the manifest PR. Large files (RNA-FM 1.2 GB, Enformer 1.0 GB) must be downloaded in full. | 1-2 days plus bandwidth | Self | Defeats T4 (a poisoned first fetch on one network). | Does not help against T5/T6; same upstream account. |
| 5 | Mirror verified copies into a GEPER-controlled, versioned artifact store (private bucket with object lock and versioning), record digests there, and sign the manifest (Sigstore/cosign or GPG, key held by the release owner). Loaders fetch from the mirror, not the upstream. | 1-2 weeks | Self | Makes later upstream changes irrelevant; gives GEPER its own signed provenance chain ("we vouch for these bytes as of date X, derived from upstream commit Y"). Also resolves availability (RNA-FM upstream is 403; SourceForge is slow). | GEPER becomes the root of trust; it still vouches for whatever it first copied (T4-T6). |
| 6 | Vendor the small files into the repository (the 10 SpliceFormer files at 4.7 MB each, MMSplice 5 `.h5` + `layers.py`, SPiP GitHub files 26 MB) with Git LFS or a release asset. | Days | Self | Reviewable, diffable and covered by repository controls. | Repository growth; licence check needed for redistribution (the repo already has `DATA_SOURCE_LICENSE_AUDIT.md`, `PACKAGING_REDISTRIBUTION_LICENSE_AUDIT.md`). |
| 7 | Functional-equivalence tests for ports: run Enformer (TF Hub original) vs the HF port, Borzoi `.h5` vs `johahi` safetensors, ESM-2 `.pt` vs HF safetensors on fixed inputs and pin golden outputs and tolerances. | 1-3 weeks (needs TF and GPU environments) | Self | The only evidence that addresses T6. | Does not prove authenticity of the originals either. |
| 8 | Pin ESM-2 and Evo 2 after GEPER hashes them in full (2.6 GB and 13 GB), using the same procedure as section 7 of the integrity doc. | Days, mostly download time | Self | Closes the two refused models with C-grade evidence. | C-grade only; Evo 2 is 13 GB, so use an environment that allows it. |
| 9 | Ask authors to publish signed digests: a `SHA256SUMS` file signed with a key published on their institution's site or in the paper, or a Sigstore signature/model-transparency attestation on the release. Zenodo record text or the GitHub release notes can carry the digest in two places. | Weeks to never | Authors | The only route to category A for weights. | None of the 8 upstream families currently does this; response is not in GEPER's control. |
| 10 | Ask HuggingFace-hosting authors to enable signed commits and to tag release revisions; ask SPiP authors to publish a GitHub release with checksums, and to put the transcriptome files in a versioned archive (Zenodo) instead of SourceForge. | Weeks | Authors | Immutability and a second channel for SPiP and RNA-FM. | Same dependency. |
| 11 | Verify PEP 740 attestations in the build for packages that have them (`borzoi-pytorch`; re-check others as they adopt trusted publishing), using `pypi-attestations verify pypi --repository <repo> pypi:<file>` as a Docker build step that fails closed. | Hours | Self | Real category A, but for code only. | Only covers packages that publish attestations; `mmsplice`, `evo2`, `enformer-pytorch`, `rna-fm` currently do not. |

Recommended minimum (self-serve, about a week): options 1, 2, 3 and 4, then 5 if clinical use depends on authenticity claims
beyond "unchanged since our review". Options 9 and 10 are worth sending as requests in parallel at no cost, but the platform
should not depend on them.

## 5. External dependencies and approvals

* **Model authors / platform owners** (options 9, 10): the SpliceBERT (Sun Yat-sen University / Peng Cheng Lab), SpliceFormer
  (deCODE Genetics), HyenaDNA (Stanford/HazyResearch), RNA-FM (CUHK AIH / `ml4bio`), SPiP (LBGC-CFB), MMSplice (Gagneur lab),
  Evo 2 (Arc Institute) and ESM-2 (Meta / HF) maintainers. For Enformer and Borzoi the relevant owners are DeepMind and Calico
  (originals) and the individual porters (`lucidrains`, `johahi`).
* **Licence review** before mirroring or vendoring (options 5, 6): the artifact licences differ (CC-BY-4.0 for SpliceBERT,
  Enformer and Borzoi repos; BSD-3-Clause HyenaDNA; Apache-2.0 RNA-FM; others per the existing audit documents). Redistribution
  needs sign-off from whoever owns that audit.
* **Infrastructure and key custody** (option 5): a storage account with object lock, a signing key and a named release owner;
  needs a decision on who holds the key and how it is rotated.
* **Second person and second network** (option 4): a reviewer outside the original session and an independent connection.
* **Bandwidth/hardware**: Evo 2 (13 GB) and ESM-2 (2.6 GB) downloads; a GPU environment for functional-equivalence tests.
* **Review path**: every manifest change goes through a reviewed pull request (integrity doc section 7); this document makes
  no manifest change.

## 6. Limits of this assessment

* Not re-downloaded (metadata only, because of the 300 MB limit): Enformer `pytorch_model.bin`, Borzoi `model.safetensors`,
  HyenaDNA `weights.ckpt`, RNA-FM and mRNA-FM `.pth`, SPiP transcriptomes. For these, "match" means the host's published SHA-256
  equals our pin, not that I re-hashed the bytes. Re-downloaded and re-hashed today: SpliceBERT archive (md5 and SHA-256, 18
  members), SpliceFormer files via Zenodo, MMSplice wheel and sdist, SPiP GitHub files, and the three small HF `config.json`.
* Zenodo's rule that files of a published version cannot change was not independently confirmed in this session; the evidence
  is that the record shows no modification after 2023-06-02 and the loader comment at `splicebert/loader.py:28-31`.
* The GitHub REST API was not available to this session (403, repository not attached), so GitHub evidence comes from `git`
  over HTTPS and `raw.githubusercontent.com`; release assets and GitHub artifact attestations for the upstream repositories were
  not queried.
* Paper supplements were not searched for digests. None of the READMEs, record descriptions or repositories read quote a digest.
* The original DeepMind Enformer and Calico Borzoi files, and Meta's ESM-2 `.pt`, were not hashed (formats differ from the
  ports; the ESM-2 original is 2.6 GB).
* `web-flow` key validity was checked against a key from a public keyserver, not from GitHub itself (the GitHub endpoint was
  blocked).

## 7. Resolution of the four mutable references (2026-11-28)

Findings 6 of the security review and options 1 and 2 of section 4 are done: the SpliceFormer production path now defaults to the pinned commit
`2c225dc2...` (the tag `v1.0.0` resolved to it, re-checked with `git ls-remote`); RNA-FM passes the HuggingFace revision `91d4a46d...` (matches the
API's current sha); SPiP fetches GitHub files at commit `cae95fe0...` (the same commit `master` pointed to); MMSplice is installed as `mmsplice==2.4.0` with
its wheel SHA-256 by `pip --require-hashes`, in the Dockerfile and in the runtime fallback, and the loader refuses another version. Every loader refuses an
unapproved identifier instead of falling back, and each check has a negative-control test.

What this changes in the A/B/C/D counts above: **nothing**. Pinning an identifier removes silent drift; it adds no authentication. Still zero artifacts are
publisher-authenticated; the 16 and 33 stand as classified; the two SourceForge transcriptome files of SPiP cannot be pinned to an identifier at all.
Details: `docs/MODEL_CHECKPOINT_INTEGRITY.md`, section "Pinned references".

