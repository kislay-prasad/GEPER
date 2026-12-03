# GEPER Backend Integration + E2E Closure — Final Report

Scope: backend only (UI out of scope). Branch `c3-ps1-assembly-identity`, base commit `6492ad9` (CI #682 9/9 green). **No source code was changed for this task**; this report is the only repo change. No push, no CI run, no production/hospital DB, no deployment.

## Stage status

| # | Stage | Status | Summary |
|---|---|---|---|
| 1 | Bridge integration (`bridge/combined_pipeline.py`) | **PASS** (F-a assembly handoff fixed in Round 2, uncommitted) | FASTQ → Kim → VCF → GEPER → report ran end to end with exit 0. Resume, timeout and missing-input paths exercised for real. |
| 2 | Docker (processing + clinical compose) | **PASS with deviations** | Both images built; both stacks launched; migrations 1–25 applied; DB connectivity and worker→clinical-DB link verified. `processing-api` healthcheck reports unhealthy (F-g, environmental). |
| 3 | E2E on `test_data/` | **PASS** | VCF, annotation, evidence assembly, interpretation, JSON, Markdown and both PDFs produced; clinical DB record persisted via the worker path. |
| 4 | External integrations | **PASS (no genuine failures observed)** | Ensembl, ClinVar, ClinGen, MaveDB healthy in the run; 30 `live_network` tests passed; gnomAD intentionally skipped for MT; Evo2 not run (no GPU). |
| 5 | Final validation | **PASS (partial scope, stated below)** | bridge 30/30; kim_pipeline 1436 passed after env fixes; clinical 6720 passed (earlier in session). Full `geper/` suite not re-run in this pass. |

## Stage 1 — Bridge
- Read `bridge/combined_pipeline.py` (610 lines) and `bridge/run_combined.py`. Kim runs as a subprocess (`main.py analyze --mode vcf_only`), the bridge reads `variant_calling.filtered_vcf_path` from `checkpoint.json`, forwards the detected genome build to GEPER, and writes a QC sidecar. Stage timeout via `GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS` (default 6 h).
- Real runs inside `geper:latest` (network disabled, Kim stage only):
  - Run 1 ok (0.3–0.7 s); run 2 on the same output dir ok (0.2 s, checkpoint resume).
  - Resume with a changed reference path/mtime is **refused** ("Reference version mismatch on resume") — the guard works.
  - `GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS=0.3` on a fresh dir → `BridgeError: kim stage timed out after 0.3s`.
  - Missing FASTQ → `BridgeError: Kim pipeline exited with code 1`.
- `bridge/tests`: **30 passed**.
- No bridge code change was needed.

## Stage 2 — Docker
- Built `geper:latest` (4.32 GB, freebayes 1.3.10 from source) and `geper-clinical:slim`.
- Deviations (environmental, not code): sandbox TLS interception required `--network host`, `HTTPS_PROXY` build arg and a harness base image carrying the proxy CA (`geper-harness-base:pinned`); Docker Hub anonymous pulls returned 429, so `mirror.gcr.io` was used with digests verified identical for python and postgres.
- Clinical stack (`geper-clinical`): migrations 1–25 applied, `/health` and `/ready` 200, networks `geper-clinical_db` (internal) and `geper-clinical_app`.
- Processing stack: api, worker, retry-worker up; worker and retry-worker healthy; worker connected to the clinical DB. Compose override (scratch only) joined the processing services to the clinical DB network.
- Finding F-g: `processing-api` shows unhealthy. Cause confirmed: `/readyz` returns 503 `{"status":"not_ready","problems":["disk_low:store","disk_low:vcf_root"]}` because the sandbox disk allowance was exhausted; `/healthz` is 200. This is the readiness gate working correctly, not a defect. After pruning 9.2 GB of Docker build cache the allowance recovered (4.8 GB free); the unhealthy state was not re-observed to clear.

## Stage 3 — E2E (test_data: 16,569 bp rCRS reference, 1,825 reads, m.3243A>G MELAS)
- Combined CLI run: exit 0. Kim VCF: `MT 3243 A>G QUAL 593.4 PASS AF=1 DP=17`; QC mean depth 16.52×, Q30 99.9 %.
- GEPER: `run_status complete`, 1 variant, outputs: `geper_results.json` (394 KB), `geper_report.md` (40 KB), `geper_report_full.pdf`, `geper_report_short.pdf`, benchmark json/md.
- Evidence: ClinVar matched (rs199474657, 1 matched record); BLAST remote (core_nt) returned mitochondrial hits; AlphaMissense and gnomAD skipped for mtDNA by design.
- Result: ACMG "Uncertain Significance", Critical review priority, 0 criteria triggered (27/28 not evaluable). ClinVar records Pathogenic. This is **not changed** (no clinical rule changes allowed); see F-c.
- Worker path (Docker): submission via `POST /interpretations` returned `status complete`, interpretation `cbc1cdcd-1a5e-4177-9a86-7ede674c062a`; the `interpretations` row exists in the clinical DB (org `00000000-0000-4000-8000-000000000001`, vcf `3e138145-…`, retention 1825 days, `run_document` ≈ 278 KB). Worker output dir holds the full artefact set plus `clinical_link*.json`.
- Fixture: synthetic org/order/sample rows (scratch SQL, not committed).

## Stage 4 — External services
- Worker run `service_health`: ClinGen ERepo Healthy (623 ms), ClinVar Healthy (254 ms, 3 successes), Ensembl Healthy (549 ms, 4 successes), MaveDB healthy.
- Earlier curl probes and 30 `live_network` tests passed. No rate-limit (429) or outage was observed against the biology services; the only 429 was Docker Hub (infrastructure, worked around).
- gnomAD: skipped for MT by design (separate callset), so not exercised by this dataset; not claimed as tested.
- Evo2/DNA language models: not run (no GPU) — BLOCKED for that component.

## Stage 5 — Validation counts
- `bridge/tests`: 30 passed.
- `kim_pipeline`: 1436 passed, 9 skipped (after installing psutil, pypdf, setuptools, python-multipart in the scratch test venv and putting the repo root on `PYTHONPATH`; the 2 residual failures were `No module named 'shared'` and passed with the repo root on the path).
- Clinical suite: 6720 passed on PG15/16/17 (earlier in this session, commit `6492ad9`).
- `geper/` full suite: **not re-run in this pass** (its venv was no longer present and disk was exhausted); the earlier collected count was 6252 tests. The real E2E exercised the geper code in the built image.

## Round 2 — blocker fixes (working tree, NOT committed, NOT pushed)

Fixes below are uncommitted changes on `c3-ps1-assembly-identity` (base `6492ad9`, report commit `f92822f`). All test counts in this section were produced in this round.

### Blocker 1 — VCF assembly identity: FIXED (PASS)
- New `bridge/assembly_identity.py`, wired into `bridge/combined_pipeline.py::run_combined`. Evidence sources: operator `--assembly`, Kim `detected_genome_build`, reference-FASTA `chr1` length (`.fai` or scan), and any `##assembly=` already in the VCF.
- Refused with `BridgeError [assembly]`: unknown spelling, two sources naming different builds, no build established (including a mitochondrial-only reference, which cannot establish one by itself), any verified build other than GRCh38, an unrecognised chr1 length.
- `##assembly=GRCh38` is written only after those checks pass, to a **copy** (`filtered_variants.assembly.vcf`); Kim's own VCF is untouched. The decision and its evidence are recorded in `<kim>/<sample>/assembly_identity.json`; `CombinedPipelineResult` gains `geper_input_vcf` and `assembly`.
- Honest limit: for the MT-only test reference the only evidence is the operator's declaration (rCRS is identical in GRCh37 and GRCh38); the record says "Operator-declared only" rather than claiming independent verification.
- Behaviour change: a run with no establishable build now fails instead of proceeding with no assembly. Three existing bridge tests that pinned the old behaviour were updated (two now assert refusal), five more now pass `assembly="GRCh38"`.
- Tests: `bridge/tests/test_assembly_identity.py` (valid and invalid declarations) + updated `bridge/tests/test_bridge.py`. **`bridge/tests`: 55 passed.**

### Blocker 2 — MT-TL1 / m.3243A>G: FIXED (PASS); ClinVar-vs-ACMG disagreement is legitimate, not a defect
- Search for a "static Ensembl 116 mitochondrial gene table": **none exists in the repository** (searched code, data and git history). Nothing was reused or invented. What exists is `kim_pipeline/pipeline/annotation/mt_gff3_bootstrap.py`, which serves Kim's own annotation stage, not GEPER gene resolution.
- Root cause: the self-provisioned Ensembl GTF cache keeps protein-coding genes only. `LocalDatasetEnsemblProvider.genes_overlapping` returned `[]` for MT:3243; `resolve_gene_symbol_detail` treats that as authoritative, so the live Ensembl lookup never ran (the live API returns MT-TL1, biotype `Mt_tRNA`, 3230-3304). Result: no gene, no transcript, no ClinGen evidence.
- Fix (`geper/pipeline/ensembl/provider.py`): on the MT contig a clean local miss returns `None` (not authoritative), so the existing live fallback runs. Nuclear misses still return `[]`. `geper/pipeline/clingen/utils.py`: the resolution reason no longer calls a non-coding gene "protein-coding". If the live lookup is down the result is `FAILED`, not a silent gene-less locus.
- Test: `geper/tests/test_mt_trna_gene_resolution.py` using the verbatim live Ensembl response. Mitochondrial regression group (5 files): **67 passed, 288 subtests**.
- Re-run on the real case (combined bridge run, `e2e4`, and the Docker worker path): `transcript.gene_symbol = MT-TL1`, `gene_biotype = Mt_tRNA`; ClinGen now returns a gene-disease validity record (MT-TL1 "Definitive", Mitochondrial Diseases GCEP); interpretation text cites it.
- Classification is still **Uncertain Significance**, and that is the engine behaving as designed, with the disagreement preserved and surfaced:
  - ClinVar (VCV000009589, expert panel) = Pathogenic is kept in `clinvar_crossreference` ("cross-reference only; not an input to the combining rules").
  - PP5 is deliberately not applied (ClinGen SVI, Biesecker & Harrison 2018: circular); BP6 is evaluated but excluded from the points.
  - Remaining criteria cannot run for this variant: PM2/BA1/BS1 (no gnomAD mitochondrial callset integrated), PP3/BP4/BP7 (nuclear predictors, no mt coverage), PS1/PM1/PM4/PM5/BP1/BP3 (tRNA gene, no protein), PS3/BS3 (no functional-assay evidence found), PP4 (no HPO supplied), PP1/BS4 (no segregation data), PS2/PM3/PM6/PS4/BS2/BP2/BP5/PP2 (not integrated). Points: pathogenic 0, benign 0.
  - The report states the conflict and floors review priority to Critical: "GEPER classification disagrees with an expert-panel ClinVar classification". No rule was changed and no label forced.
- Not fixed, needs a clinical/engineering decision: integrating a mitochondrial population source (e.g. MITOMAP/gnomAD-mt) or tRNA-specific evidence would be needed for GEPER's own points to move.

### Blocker 3 — processing-api readiness: ROOT CAUSES FOUND AND RESOLVED (PASS)
- Original `disk_low:store`/`vcf_root`: free space on the shared sandbox volume fell below `GEPER_MIN_FREE_BYTES` (256 MiB; `df` showed 122 MB free). Cause: build cache (9.2 GB) plus anonymous volumes that every `docker run geper:latest` copies up from the image (`model_cache` 3.9 GB, HF cache 1.2 GB). Freed by pruning build cache and scratch PostgreSQL data; later test runs bind empty directories over those volume paths. `/readyz` then returned 200 and the container reported healthy.
- A second, self-inflicted readiness failure appeared mid-round: I had `chmod 777` the scratch VCF directory, and the platform correctly refused it (`vcf_root_world_writable`, `/readyz` 503; the worker refused to start). Restored to 755; API and worker healthy again. This is the guard working as designed.
- Disk filled completely twice during the round (the disk-full events lost some tool output and killed one clinical run and one E2E run, both re-run).
- The Docker daemon itself died once; it was restarted with the original flags and the compose containers came back via their restart policy.

### Blocker 4 — final verification (this round)
| Check | Result |
|---|---|
| `bridge/tests` | **55 passed** |
| mitochondrial regression group (5 files incl. new test) | **67 passed**, 288 subtests |
| `kim_pipeline` | **1436 passed**, 9 skipped, 399 subtests |
| `geper/` (exact CI command: `-c pytest.ini tests/ api/tests/ ../bridge/tests` + the 18 documented C3 `--deselect`s, run in `geper:latest` with the working tree mounted, no network) | **5851 passed, 11 failed, 402 skipped, 50 deselected** |
| clinical suite, PG16 | **6720 passed, 2 skipped** (fresh, PG16, 41m54s; PG15/17 not re-run this round) |
| ruff check / format on every changed file | pass |
- The 11 `geper/` failures are in `test_tool_version_provenance.py`, `test_onb87_hyenadna_offline_no_git.py` and `api/tests/test_worker_clinical_dsn_fail_closed.py`. The **identical 11 fail on an untouched `git archive HEAD` copy** in the same container, so they are not caused by this round's changes; they depend on `git` / network / a writable submission output root that this sandbox container does not provide. They were not diagnosed further and are not claimed fixed or passing. 348 of the skipped tests need `CLINICAL_TEST_DSN` (they run in the clinical suite).
- A run without the CI `--deselect`s additionally errors on the 17 documented protected C3 tests (`sample_identity_missing`, by design); those exclusions were not touched.
- Combined FASTQ -> clinical-database re-run:
  - Bridge (`run_combined --assembly GRCh38`, patched code): exit 0; `assembly_identity.json` written; `##assembly=GRCh38` present only in the `.assembly.vcf` copy; GEPER results/report/PDFs produced (`e2e4`). A first attempt (`e2e3`) failed with ENOSPC while downloading the Ensembl GTF during a disk-full event and is not counted.
  - Docker worker path: Kim ran with the platform sample UUID as sample id, the bridge produced the `##assembly=GRCh38` VCF (no manual edit), and `POST /interpretations` returned `complete`, interpretation `e09fe714-e0ca-4b7f-bb11-2eea25328e0b`. The `interpretations` row exists (org `00000000-0000-4000-8000-000000000001`, retention 1825, `run_document` 347 KB, gene MT-TL1, assembly GRCh38, ACMG Uncertain Significance). Worker output holds `geper_results.json`, `geper_report.md`, full and short PDFs, benchmark files and clinical-link markers.
  - Deviations for that run (be explicit): the worker image was **not rebuilt**; the working-tree `geper/pipeline` and `bridge` were bind-mounted read-only into the recreated worker. The worker container had lost direct internet access, so it was given the sandbox proxy through a small host-side forwarder plus `HF_HUB_OFFLINE=1`. These live only in the scratch compose override outside the repo. An earlier job (`5534c80a`) hung on an unreachable host and was marked failed when the worker was recreated; the clean submission is `c172d7df`.
- Docker stacks: both healthy at the end (clinical-db, clinical-api, processing-api, processing-worker, processing-retry-worker); clinical DB `schema_migrations` = 25 rows, max 25; processing `/healthz` and `/readyz` 200. Clinical API answers on `/healthz`/`/readyz` (`/health`, `/ready` return 404 there).

## Findings from Round 1 (status updated in Round 2)
- **F-a — FIXED in Round 2 (uncommitted).** Kim VCF has no `##assembly=` header, but the clinical worker's `validate_vcf_build` requires one; the E2E needed a header added to a VCF copy. Suggested fix: the bridge writes the header when the build is known.
- **F-b** The clinical worker requires the single VCF sample column to equal the platform sample UUID; pass the UUID as `--sample-id`.
- **F-c — gene resolution FIXED in Round 2 (uncommitted); VUS vs ClinVar Pathogenic remains by design and is surfaced as a Critical conflict.** Local Ensembl cache is protein-coding only, so MT-TL1 (non-coding) never resolves; gene-level evidence is skipped and the classification stays Uncertain while ClinVar says Pathogenic.
- **F-d** Worker default `GEPER_AI_ONLY=true` disables BLAST unless overridden.
- **F-e** Evo2 not run (no GPU).
- **F-f** Docker Hub 429 → mirror.gcr.io (digests verified).
- **F-g — RESOLVED in Round 2.** `processing-api` unhealthy: disk-low readiness gate (environmental), later also a self-inflicted world-writable VCF root; both fixed (see Blocker 3).

## Remaining work
1. Review and approve the Round 2 changes; commit and push them (a push/CI run needs user authorisation; nothing from Round 2 is committed).
2. Run CI on the pushed commit (the geper job in this sandbox still shows 11 environment-dependent failures that also fail on HEAD).
2b. Decide whether to integrate a mitochondrial population/evidence source so GEPER's own ACMG points can reflect m.3243A>G.
3. Update the register/tracker with CI #682 and recompute headline counts (stale docs from the earlier task).
4. Run the E2E with GPU for the Evo2 path and on a paired-end real-size sample.

## Commit
Docs-only local commit; hash recorded in git history (`git log -1 -- docs/BACKEND_INTEGRATION_E2E_FINAL_REPORT.md`). Not pushed.
