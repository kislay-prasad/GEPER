# GEPER Backend Integration + E2E Closure — Final Report

Scope: backend only (UI out of scope). Branch `c3-ps1-assembly-identity`, base commit `6492ad9` (CI #682 9/9 green). **No source code was changed for this task**; this report is the only repo change. No push, no CI run, no production/hospital DB, no deployment.

## Stage status

| # | Stage | Status | Summary |
|---|---|---|---|
| 1 | Bridge integration (`bridge/combined_pipeline.py`) | **PASS** (one handoff gap, see F-a) | FASTQ → Kim → VCF → GEPER → report ran end to end with exit 0. Resume, timeout and missing-input paths exercised for real. |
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

## Findings (none fixed; all need a decision)
- **F-a** Kim VCF has no `##assembly=` header, but the clinical worker's `validate_vcf_build` requires one; the E2E needed a header added to a VCF copy. Suggested fix: the bridge writes the header when the build is known.
- **F-b** The clinical worker requires the single VCF sample column to equal the platform sample UUID; pass the UUID as `--sample-id`.
- **F-c** Local Ensembl cache is protein-coding only, so MT-TL1 (non-coding) never resolves; gene-level evidence is skipped and the classification stays Uncertain while ClinVar says Pathogenic.
- **F-d** Worker default `GEPER_AI_ONLY=true` disables BLAST unless overridden.
- **F-e** Evo2 not run (no GPU).
- **F-f** Docker Hub 429 → mirror.gcr.io (digests verified).
- **F-g** `processing-api` unhealthy due to the disk-low readiness gate (environmental).

## Remaining work
1. Decide on F-a (bridge `##assembly=` header) and F-c (non-coding gene resolution), both of which need a clinical/engineering decision.
2. Re-run the full `geper/` suite and CI after those changes (a push/CI run needs user authorisation).
3. Update the register/tracker with CI #682 and recompute headline counts (stale docs from the earlier task).
4. Run the E2E with GPU for the Evo2 path and on a paired-end real-size sample.

## Commit
Docs-only local commit; hash recorded in git history (`git log -1 -- docs/BACKEND_INTEGRATION_E2E_FINAL_REPORT.md`). Not pushed.
