# GEPER backend — final acceptance (closure sprint)

Date of execution: 2026-12-03. Branch `backend-closure-final`, based on `master` `1acfaa0`. Source verified: commit `abc8b1e` and the image built from it.
Scope: backend only. No UI, no clinical-rule change, no production or hospital deployment. Everything below was executed in a disposable
sandbox; each line says what was run and what was observed. Nothing here is a mock presented as an integration result.

Status words: **PASS** (executed, observed), **PASS (limited)** (executed, with a stated limit on what it proves), **BLOCKED** (needs something outside
this repository or sandbox), **LIMITATION** (a deliberate, documented absence; never filled with invented evidence).

## 1. Result at a glance

| # | Requirement | Status |
|---|---|---|
| WP1 | Clean Docker rebuild from committed source, test-only packages removed | PASS |
| WP1 | Compose bring-up, migrations 1-25 from an empty database, API readiness, worker connectivity | PASS |
| WP1 | Storage and restart behaviour (container restart, DB outage, full `down`/`up` without `-v`) | PASS |
| WP2 | Paired-end FASTQ -> Kim -> VCF -> GEPER -> clinical database (3 samples through the full bridge, 1 more Kim-only, all persisted) | PASS |
| WP2 | Report generation and output artefacts | PASS |
| WP2 | Retry / outage recovery | PASS |
| WP2 | Checkpoint / resume | PASS (limited, see 4.4) |
| WP2 | Failure handling (malformed input, empty VCF, bad QC contract) | PASS |
| WP3 | Authentication, session handling, origin guard | PASS |
| WP3 | Organisation / tenant isolation (API and database level) | PASS (one over-strict script assertion explained, see 5.3) |
| WP3 | Patient / sample / order relationships, audit logging, retention, authorisation boundaries | PASS |
| WP4 | Configured model loading and inference (CPU models) | PASS |
| WP4 | External database integrations (ClinGen ERepo, ClinVar, Ensembl, MaveDB, dbSNP, remote BLAST) | PASS (live, from the sandbox) |
| WP4 | GPU-only models (Evo2, SpliceBERT, Enformer, Borzoi, SpliceFormer) | LIMITATION: not executed |
| WP4 | Mitochondrial population / evidence source (MITOMAP, HelixMTdb, ...) | LIMITATION: absent; ACMG stays VUS |
| CI | Full relevant CI on the branch | PASS (9/9 jobs, section 8) |

## 2. Fixes made in this sprint (genuine blockers)

1. **Service image shipped test-only packages** (`pytest`, `pytest-cov`, `pytest-anyio`, `coverage`, `pypdf`). `Dockerfile` now uninstalls them after the
   model-stack lock install and fails the build if any is still importable. Verified in the rebuilt image: `pytest`, `pytest_cov`, `coverage`, `pypdf`
   are all absent; `torch`, `transformers`, `fastapi` present. CI installs its own dev lock, so no test depends on the image carrying them.
2. **Kim stopped at the tool-version stamp on a real Debian image.** `samtools --version` prints a Latin-1 «BUILDPATH» banner; `subprocess.run(..., text=True)`
   decoded it as UTF-8 and raised, so the stage failed on every paired-end run in the container. `kim_pipeline/pipeline/variant_calling/tool_versions.py`
   now decodes with `errors="replace"`. Regression test added
   (`test_a_non_utf8_byte_in_the_samtools_version_banner_does_not_stop_the_stamp`, a shell stub that prints `\xabBUILDPATH\xbb`).
3. **No paired-end test input existed.** `test_data/generate_paired_dataset.py` (deterministic, seeded from the sample name) writes simulated 2 x 150 bp
   R1/R2 from the delivered rCRS reference with a chosen variant. These are simulated reads, not sequencing data; they are evidence of plumbing, not of
   clinical performance.

No other defect required a code change. Items that are observations rather than blockers are in section 6.

## 3. WP1 — production image, compose, migrations, restart

* **Clean rebuild.** Build context is `git archive HEAD` (committed source only; the untracked `logs/` is not in it). Built with `--network host` and the
  sandbox proxy as build args; the base is the pinned Python image plus the sandbox proxy CA. Images `geper:rebuilt` (`sha256:f1a66cc8...`) and
  `geper-clinical:rebuilt`. The `/app` Kim fix is present in the image (checked by grep).
* **Runtime hardening observed** on running containers: read-only root filesystem, non-root user (worker 10002, clinical API 10001), `cap_drop ALL`,
  `no-new-privileges`, tmpfs `/tmp`.
* **Migrations.** `clinical-init` bootstrap + migrate + verify against an empty PostgreSQL 16 volume: `schema_migrations` = 25 rows, init exits 0.
* **Readiness.** Processing API `/readyz` 200 and clinical API `/readyz` 200 (both before and after the restart test); containers report `healthy`.
* **Worker connectivity.** Worker and retry-worker reach the clinical DB over the `geper-clinical_db` network and process jobs end to end.
* **Restart behaviour.**
  * DB outage: see 4.3.
  * Full `docker compose down` (no `-v`) of both stacks, then `up -d`: clinical DB volume survived (2 interpretations before and after at that point,
    25 migrations), init re-ran idempotently, both APIs healthy within seconds.
  * Model caches and state live in named volumes (`proc_geper_hf_cache`, `proc_geper_model_cache`, `proc_geper_state`, `proc_geper_output`, `proc_geper_logs`).
    Wiping the HF cache volume earlier forced a clean re-download of RNA-FM and HyenaDNA, which succeeded.
* **Sandbox-specific, not product defects:** the sandbox needs an outbound-proxy forwarder and a CA in the base image. A normal host does not.

## 4. WP2 — paired-end end-to-end

### 4.1 Samples

Simulated paired-end reads (2 x 150 bp, 1,808 pairs each) from the rCRS, one known mitochondrial variant per sample, run through
`bridge/run_combined.py --r1 --r2` inside `geper:rebuilt` (CPU, models loaded, live remote services), then submitted to the processing API with the
organisation's own API key.

| Sample | Variant (GRCh38 chrM) | Org | Bridge exit | Worker job | Persisted |
|---|---|---|---|---|---|
| PE_MELAS | m.3243A>G | org 1 | 0 | complete | interpretation + vcf + sequencing_run |
| PE_NARP | m.8993T>G | org 1 | 0 | complete | same |
| PE_LHON | m.11778G>A | org 1 | 0 | complete | same |
| PE_ORG2 | (Kim stage + bridge assembly-identity step only) | org 2 | n/a | complete | interpretation + vcf + sequencing_run in org 2 |
| NEGATIVE | no variant | org 1 | GEPER stage exit 1 (see 4.5) | failed cleanly | exception row, no interpretation |

PE_ORG2 did not run the GEPER stage inside the bridge (it was created to prove a second organisation's worker path), so it is not counted as a full
bridge run. The VCF was produced by Kim from the reads and declared GRCh38 by `bridge.assembly_identity`, then the worker ran GEPER on it.

### 4.2 Persistence (verified in the database, not from the API's own reply)

After all submissions: `interpretations` 4 (org 1: 3, org 2: 1), `vcfs` 4, `sequencing_runs` 4, `reports` 4, `interpretations.retention_days` = 1825.
Every interpretation row carries `org_id`, the sample's `submission_key`, and a link to its VCF. Re-submitting identical content (PE_NARP, new
submission key) **deduplicated onto the existing interpretation** (no duplicate row), i.e. the worker is idempotent on content.
`python -m clinical.maintenance verify-reports` -> `RESULT: CONSISTENT` (4 reports, 0 inconsistent, 0 sealed-but-mismatching).
`maintenance status` -> binding rows 153, worker jobs 18.

### 4.3 Retry and outage recovery

Stopped the clinical DB, submitted a job, observed:
* the job stayed `queued` (accepted by the API, not lost);
* the worker logged `Clinical database unreachable (n/3); not claiming work`, then exited fail-closed after 3; the retry-worker refused to start
  (`failed to resolve host 'clinical-db'`); the restart policy kept both cycling without claiming anything;
* the DB was started again; about 50 seconds later the job went `complete` and the interpretation was written once.

Backoff for counted exception retries (30/60/120/240/480/900/900 s, up to 6 attempts) is the configured behaviour of the retry-worker; the outage test
above exercised the claim-side fail-closed path, not a counted-exception retry.

### 4.4 Checkpoint / resume

* Identical inputs, same mount paths, re-run: `resume=True completed=['alignment','fastq_validation','qc','variant_calling']`, every stage logged
  `SKIPPED (checkpoint)`, run finished in 0.0 s and returned the same VCF path.
* A changed reference on resume is refused: `Reference version mismatch on resume`.
* **Limit:** an attempt to prove that *changed reads* are detected did not do so. The harness substitution of the R1 file was not applied to the resumed
  run (the script reads a fixed `/pe/PE_MELAS_R1.fastq`), so that run was effectively an identical-input resume and proves nothing about read-change
  detection. What the checkpoint records beyond sample id and reference was not inspected, so I make no claim either way about replaced reads.
  If detection of replaced reads under the same sample id is a requirement, it needs its own test and probably a read-fingerprint in the checkpoint.
* **Follow-up (checkpoint input integrity):** `checkpoint.json` now carries an `input_manifest` (SHA-256 and size of R1, R2 and the reference, pipeline
  version, SHA-256 of the canonical configuration, mode). A resume that would reuse completed stages is refused with `Cannot resume: inputs or configuration
  changed ... (<fields>)` (CLI exit 1, no stage runs, nothing reused) if any of those differ; `mode` is recorded but not compared, so a `vcf_only` run can
  be continued as `full`. A legacy checkpoint with completed stages and no manifest is refused ("no input manifest"): restart without `--resume`; there is
  deliberately no override flag. Paired validation now checks every read name (not the first 1,000) and rejects swapped R1/R2 (declared mate numbers).
  Tests: `kim_pipeline/tests/test_checkpoint_input_integrity.py`. The reference is hashed on each run (streaming), which costs one sequential read of the FASTA.
* Bridge stage timeouts (`GEPER_BRIDGE_STAGE_TIMEOUT_SECONDS`) are covered by `bridge/tests/test_stab_job15_timeouts_and_missing_results.py`, which
  ran in the suite below. I did not provoke a live timeout in the container.

### 4.5 Failure handling (all fail closed; no report, no interpretation, no fabricated result)

| Case | Observed |
|---|---|
| R2 shorter than R1 | `FastqValidationError: Paired-end record count mismatch: R1 1,808 vs R2 1,000`; bridge exit 1 |
| Not a FASTQ | `Header line does not start with '@'`; exit 1 |
| Quality length != sequence length | `Quality length (140) != sequence length (150)`; exit 1 |
| Too few reads | QC failure, exit 1 |
| Zero-variant VCF through the bridge | `GEPER pipeline aborted: ... contained no usable variant records.`; exit 1 |
| Zero-variant VCF through the API | **superseded by the owner decision (docs/NEGATIVE_RESULT_REPORTS.md):** `vcf_no_variants` is kept unless QC (explicitly configured thresholds) and a validated caller manifest (`docs/CALLER_MANIFEST.md`) are established, in which case a negative-result DRAFT is recorded |
| Wrong `qc_metrics` shape through the API | worker refused (`qc_metrics['mean_coverage_depth'] must be a real number`), exception recorded |

**Note on the empty VCF (superseded):** the product owner has since decided that a valid zero-variant sample is routed to the negative-result pathway when QC and
analysis completeness are established; see `docs/NEGATIVE_RESULT_REPORTS.md`. Everything else is still rejected with an explicit exception.

**Note on QC shape:** the bridge's `qc_metrics.json` sidecar is the rich `{status,value,reason}` form; the API contract is a flat `{metric: number}`.
An integrator posting the sidecar verbatim is rejected (correctly). The bridge/API contract is not documented in one place; this is a documentation
gap, not a bug.

## 5. WP3 — clinical backend: authentication, tenants, relationships, audit, retention

Run against the live clinical API (100 routes from `app.openapi()`), two freshly provisioned organisations per run, real enrolment, passwords and TOTP.

### 5.1 Unauthenticated route census
98 non-public operations answered 401, 8 returned 422 and 2 returned 200 (the public routes); **0 unexpected**.

### 5.2 Authentication
Uniform 401 for wrong password and for unknown user (same body); forged and tampered session tokens 401; credentials from one organisation against
another organisation's id 401; logout revokes the session server-side (cookie then 401); cross-site state-changing request refused by the origin guard
(`403 forbidden_origin`).

### 5.3 Tenant isolation
49 of 50 live checks PASS: cross-tenant GET of patient, order, consent, sample, user profile and patient consents all refused (404) in both directions;
cross-tenant QC write, order cancellation, administrator disable, order for another tenant's patient and an order using another tenant's test
definition all refused; list endpoints hold only the caller's rows; the audit view of the first tenant contains none of the other's identifiers.

The one FAIL, "beta audit view holds none of alpha's identifiers", was investigated and is **an over-strict script assertion, not a leak.** The two rows
in beta's own audit log that mention an alpha identifier are beta's own refused requests: `staff_user_read` on a user id beta supplied, and
`user_disabled` (outcome `error`) with `target_user_id` beta supplied. They are stored under beta's `org_id`, contain no alpha data, and are visible
only to beta. A cross-tenant leak would show alpha *data*, which was not found.

Database level: RLS is enabled on the tenant tables; the application roles (`clinical_web`, `clinical_worker`, `clinical_auth`) are not table owners,
not superusers and not `BYPASSRLS`; with no tenant bound, `clinical_web` sees **zero** tenant rows (fail-closed); `audit_log` is append-only
(an `UPDATE` as `clinical_web` is refused). RLS is *enabled* but not `FORCE`d, which is safe here because the application roles do not own the tables.

**Update (RRA-01, backend-gaps-closure):** report reads are now audited too: a staff read of an own-organisation report is `success`, a cross-tenant or unknown id is `denied` under the caller's organisation with the id the caller supplied (HTTP answer unchanged); see `docs/BACKEND_GAPS_CLOSURE.md`, 'Report-read auditing'.

### 5.4 Relationships, audit, retention
* Orphan checks: every sample's order exists in the same organisation; every order's patient, consent and test are in the same organisation.
* `audit_log` holds events for both tenants, each under its own `org_id` (33 and 30 rows in that run), and neither contains the other's patient name or
  indication text.
* Interpretation retention: `retention_days = 1825` on every persisted interpretation; `maintenance verify-reports` consistent (4.2).

## 6. Observations to carry forward (none blocks acceptance)

1. **Audit semantics.** A refused cross-tenant lookup (404) is recorded as `staff_patient_read` / `staff_order_read` / `staff_consent_list` /
   `staff_user_read` with **outcome `success`**, under the caller's own organisation. No data is exposed, but a compliance reviewer reading the audit
   log will see successful reads for records the caller never received. Recording the real outcome is a small change in the audit decorator, but it
   alters audit semantics, so I did not make it without a decision.
2. **Bridge/API QC shape mismatch** (4.5).
3. **HyenaDNA loading** needs `git` + `git-lfs` and a **writable `HOME`** (`git lfs install`). The service containers set `HOME=/tmp` (tmpfs). A custom
   driver that does not will see HyenaDNA reported unavailable. That was my own harness fault during this sprint, not an image defect.
4. **Resume is not read-aware** (4.4), unverified rather than known-broken.
5. The `geper/` suite has pre-existing environment-dependent failures when run outside the CI container (host without numpy / git-lfs / a clinical DSN);
   they are not caused by this sprint and are covered by the CI job in section 8, which runs in the intended environment.

## 7. WP4 — AI / evidence

### 7.1 Model loading and inference (clean image, CPU, from the real runs)

| Component | Status in `geper_results.json` -> `model_checkpoints` |
|---|---|
| HyenaDNA `hyenadna-medium-450k-seqlen` (pinned revision `820fe013...`) | **used**, returned a result (3/3 samples) |
| RNA-FM `rna_fm_t12` | **used** (3/3) |
| ESM2 | skipped (no trusted transcript for an mtDNA variant) |
| MMSplice, AlphaMissense, SpliceFormer, SpliceBERT, gnomAD (nuclear) | skipped for mtDNA by the compartment gate, reason recorded per variant |
| Evo2 | disabled (GPU / unsupported here) |
| Enformer, Borzoi | skipped: no result produced (GPU-scale) |

HyenaDNA is fetched by pinned-revision `git lfs` clone then integrity-verified before load; RNA-FM from the mirror. Both loaded cold (cache volume
wiped) and warm.

### 7.2 External database integrations (live from the sandbox, per-run `service_health`)

| Service | PE_MELAS | PE_NARP | PE_LHON |
|---|---|---|---|
| ClinGen ERepo | Healthy (ok 1 / fail 0) | Healthy (1/0) | Healthy (1/0) |
| ClinVar | Healthy (3/0) | Healthy (3/0) | Healthy (3/0) |
| Ensembl | Healthy (6/0) | Healthy (3/0) | Healthy (3/0) |
| MaveDB | Healthy (0/0) | Healthy (1/0) | Healthy (1/0) |
| dbSNP | Healthy (3/0) | Healthy (3/0) | Healthy (3/0) |
| NCBI remote BLAST | completed (NARP ~minutes; LHON ~16 min in NCBI's queue) | | |

Remote BLAST latency is NCBI's queue, not GEPER. Bridge stage timeouts must be set above that for production use.
The sandbox has no GPU, no internal reference database and no clinician sign-off, so none of these results is a clinical validation.

### 7.3 ACMG behaviour

All three mitochondrial samples classify **Uncertain Significance**. Nothing is forced to Pathogenic from ClinVar or from a model score. ClinVar is
shown as a cross-reference only, and the Critical conflict flag is preserved.

### 7.4 Limitations (explicit; not worked around)

* **GPU-only models were not executed** (Evo2, SpliceBERT, Enformer, Borzoi, SpliceFormer). Their outputs are absent from every result and are marked
  disabled or skipped; no placeholder values were written.
* **No mitochondrial evidence source is integrated.** MITOMAP, HelixMTdb, gnomAD-mt and the mtDNA-specific ClinGen/ACMG rules are not queried. The
  compartment gate correctly skips nuclear-only predictors for mtDNA, but nothing replaces them, so m.3243A>G, m.8993T>G and m.11778G>A remain VUS in
  GEPER even though they are well-known pathogenic variants in the literature. This is the intended fail-safe, and it is also the single biggest gap
  for mitochondrial clinical use. It needs a licensed/available data source and a clinical-rules review; it is BLOCKED on that, not on engineering.

## 8. CI

CI run on the pushed branch (GitHub Actions workflow `pytest`, PR head `d3d304b`, which differs from `abc8b1e` only by adding this document). All nine
jobs completed with success:

| Job | Result |
|---|---|
| ruff (whole repository) | success |
| mypy (ACMG interpretation path) | success |
| shared/ pytest (process control) | success |
| secret scan (gitleaks) | success |
| dependency audit (pip-audit) | success |
| deployment files (Compose validation, slim image build) | success |
| geper/ pytest | success |
| clinical/ pytest (PostgreSQL) | success |
| kim_pipeline/ pytest | success |

Local runs on the same code: Kim + bridge suites, `1492 passed, 9 skipped, 399 subtests passed`; `ruff check` clean on the changed files;
Dockerfile-related static tests 30 passed, 1 failed on the host only because numpy is not installed there (that test runs in CI's full environment).

## 9. Blockers that remain (all external)

| Item | Why it is not closable here |
|---|---|
| Mitochondrial evidence source (MITOMAP / HelixMTdb / mt-specific rules) | needs a data licence/source decision and clinical review |
| GPU-only models | no GPU in this environment |
| Negative-result (no-variant) report | product/clinical decision, not an engineering fault |
| Audit outcome for refused lookups | audit-semantics decision (6.1) |
| Production / hospital deployment | explicitly not performed; needs approval |

## 10. Reproduction notes

* Build: `docker build --network host --build-arg HTTPS_PROXY=... --build-arg PYTHON_IMAGE=<pinned base> <git archive HEAD context>`.
* Paired-end input: `python3 test_data/generate_paired_dataset.py OUT_DIR NAME POS:REF>ALT`.
* Bridge: `bridge/run_combined.py --r1 R1.fastq --r2 R2.fastq ...` with a writable `HOME` and network on.
* Worker path: `POST /interpretations` on the processing API with `submission_key`, `vcf_path`, `assembly`, `sample_ref`, `consent_ref`, `order_id`,
  `sample_id` and a **flat** `qc_metrics`.
* Scratch scripts, keys, logs and generated data used for these runs are intentionally **not** committed.

## 11. Fast-track closure (branch `backend-gaps-closure`, local, not pushed)

Evidence is in `docs/BACKEND_GAPS_CLOSURE.md` (exact counts per suite, defects found and fixed, open owner decisions) and `docs/E2E_VALIDATION.md` section 2a (real
versus simulated components). Summary: GEPER CI-equivalent 6,541 passed / 0 failed / 11 skipped / 0 errors; Kim 1,467 / 0 / 5 / 0; clinical (PostgreSQL 16)
6,763 / 0 / 2 / 0; ruff and mypy clean; the slim clinical image builds and passes its runtime checks. These are software tests, not clinical validation.

## 12. Real-component closure round (branch `backend-gaps-closure`, local, not pushed)

Starts from `001b14a3869c8c6b2f74c549f132f212ea993504`. Detail: `docs/FREEBAYES_PIN.md`, `docs/QC_BRIDGE_CONTRACT.md` (`bases_at_20x`), `docs/E2E_VALIDATION.md` section 2b,
`docs/CLINICAL_CONFIGURATION_DECISIONS.md` (the owner-decision register D1-D6), `docs/TEST_ENVIRONMENT.md`.

| Item | Result |
|---|---|
| Real FreeBayes 1.3.10 | built from the upstream source tarball, sha256 `f828738176b38987d40cd8180d68d77af90163384f4ed9a16bb05cfa2fdb5a71` (pinned in `scripts/build_freebayes.sh` and independently in the bioconda recipe); vendored vcflib; the binary is never committed. 19 real-caller/validator tests + 15 coverage tests pass |
| VCF validation | Kim validates the caller's VCF (format, one sample equal to the run sample, contig/POS bounds); a zero-record VCF is valid, a missing/garbled/truncated/foreign-sample file fails the stage |
| `bases_at_20x` | measured from the real BAM (`samtools depth -s -G 0x704 -q20 -Q20`), percent of non-N reference bases (or a validated BED), floored to 4 decimals; a failure is `error`, never a number; the bridge turns anything not found/finite/0-100/20x into `error`. No threshold is asserted as clinical |
| Real engine in the worker | `geper/api/tests/test_e2e_real_engine.py`: worker + real Kim + the real `geper/main.py` (empty-result, no attestation, metric not_run, below threshold, failed analysis, and an opt-in variant-bearing run) |
| Clinical configuration | technical mechanisms and fail-closed behaviour only; `scripts/clinical_config_status.py` lists every undecided value; no value is invented |
| Test isolation fix | `bridge/tests/conftest.py` clears `E2E_REAL_ALIGNER`/`E2E_REAL_CALLER` before each test so stand-in tests cannot be flipped by an exported variable (12 tests failed in that configuration; found by the final verification, not by weakening anything) |

Final verification (software tests on synthetic data; not clinical validation):

| Run | passed | failed | skipped | errors |
|---|---|---|---|---|
| GEPER CI-equivalent (`geper/`, private PostgreSQL) | 6,567 | 0 | 12 | 0 |
| Kim suite (real aligner/caller binaries on PATH) | 1,503 | 0 | 3 | 0 |
| Clinical (PostgreSQL 16) | 6,763 | 0 | 2 | 0 |
| `bridge/tests`, with and without `E2E_REAL_*=1` | 122 / 122 | 0 / 0 | 0 | 0 |
| Real engine through the worker, `E2E_REAL_MODELS=1` | 6 | 0 | 0 | 0 |
| Real FreeBayes + coverage tests | 34 | 0 | 0 | 0 |

`ruff check` clean; `mypy --config-file mypy.ini` clean (14 files); `bandit -ll` on the changed sources clean; `pip-audit` on `clinical/requirements.lock`,
`clinical/requirements-dev.lock` and `geper/requirements.constraints.txt` found no known vulnerabilities. The slim clinical image was rebuilt and
`scripts/verify_slim_image.sh` passed against a private PostgreSQL 16 (non-root, no weights, offline render, QC gate, migrations to version 25 with verdict OK, `/healthz` 200, `/readyz` ready).

Skips are environmental: blastn and the `build` package are not installed; the PostgreSQL log tests refuse to run as root; GPU/model-weight tests need hardware or opt-in; the GEPER CI-equivalent run keeps its 18 pinned deselects.

Genuinely executed: minimap2, bwa, samtools, bcftools, FreeBayes 1.3.10, the coverage measurement, Kim's stages and its real dependency check, the bridge, the platform worker,
the real `geper/main.py`, PostgreSQL 16, the slim image. Simulated: the reads (deterministic synthetic), LIMS, live evidence databases, IdP/TLS, a sequencer, GPUs;
the older `geper/api/tests/test_e2e_fastq_to_report.py` still uses a stand-in aligner and engine (its docstring says so).
FreeBayes accuracy was checked on synthetic SNVs only. The full (non-slim) Dockerfile still builds FreeBayes from the git tag and was not rebuilt here.

**Acceptance.** The engineering criteria for this round are met. The backend is not cleared for clinical use: the QC thresholds, whether `bases_at_20x` is mandatory, caller-attestation
evidence, reportable variant classes (including VUS-only), whether below-threshold blocks a LIMS-passed sample, and patient-portal read auditing are owner decisions (register D1-D6) and fail closed until decided.

## 13. Final backend engineering closure (branch `backend-gaps-closure`, on top of 034cc47, local, not pushed)

Scope: the six decisions D1-D6 of the closure brief and the section-7 pipeline gaps. Decision status and approvals: `docs/FOUNDER_ENGINEERING_DECISIONS.md` (nothing in it is marked approved because it is implemented). Security review: `docs/BACKEND_SECURITY_REVIEW.md`. Caller manifest: `docs/CALLER_MANIFEST.md`.

| # | Item | Result |
|---|---|---|
| D1 | measured `bases_at_20x` mandatory | gate matrix (valid, missing, failed, invalid reference, below threshold, malformed, exact/just-below/just-above boundary, unconfigured threshold) in `geper/tests/test_qc_gating.py` (61 passed); Kim measures it from the real BAM and cross-checks against an independent computation (`kim_pipeline/tests/test_coverage_breadth.py`) |
| D2 | versioned caller manifest | `shared/caller_manifest.py`; the boolean flag and `--variant-caller-completed` removed (422 / CLI error); 42 manifest unit tests; real FreeBayes writes it and every rejection class is tested; resumed runs keep their run id |
| D3 | VUS reporting | `geper/report/findings_classification.py`; VUS-only, mixed, insufficient-evidence, incomplete and QC-failed are never negative-eligible; disclosure in JSON and both PDFs; covered by the content hash from version 3; the worker refuses a negative that lists a VUS; wording is an engineering draft |
| D4 | QC/LIMS contradiction | both directions block; record holds both source values and the reason; resolution is the role-gated exception flow; repeated updates, override attempts and missing measurements tested; **no table or migration added** |
| D5 | portal read audit | one append-only row per read (success and denied) under the caller's organisation, in the read's transaction; the D5 and D6 test files together are 28 tests, all passing; volume/index/retention proposals in `docs/PORTAL_READ_AUDIT_VOLUME.md` are not approved and not implemented |
| D6 | review workflow | verified against existing tests (`docs/REVIEW_WORKFLOW_VERIFICATION.md`); one gap closed: an incomplete analysis cannot be approved (`_require_analysis_complete`) |

### Defects found and fixed during this round

* The committed 034cc47 was **red in GitHub CI** (`geper/ pytest`: 3 failed, 4 errors) while the earlier local "CI-equivalent" runs were green, because the local runs did not set the workflow's hygiene variables (`GEPER_REQUIRE_DEPS=1`, `GEPER_REQUIRE_REAL_HEAVY_DEPS=1`, `GEPER_BLOCK_NETWORK=1`). Reproduced locally with them; the runner scripts now set them.
  * Fixed: `bridge/tests/conftest.py` sits outside pytest's rootdir, so its autouse fixture applied to every test in the combined session and used the shared `monkeypatch`, which delayed undoing a test's own `shutil.rmtree` patch past another fixture's teardown (two `test_signoff_publication_crash.py` teardown errors). The fixture now acts only on tests under `bridge/tests` and uses a private MonkeyPatch.
  * **Resolved (strict allow-list, per the closure brief):** five model-capability tests were skipped by design but failed under `GEPER_REQUIRE_DEPS=1`. `GEPER_ALLOWED_SKIP_PATTERNS` in `.github/workflows/pytest.yml` now gains exactly two patterns: Evo2 (needs CUDA, no CPU path) and SpliceBERT (deliberately disabled configuration, checkpoint unavailable). SpliceFormer, Enformer and Borzoi are **not** allow-listed: their real-inference tests carry the `real_model` marker, which `geper/pytest.ini` deselects by default (and `_test_hygiene.EXEMPT_MARKERS` exempts). The opt-in `E2E_REAL_MODELS` worker test carries the same marker. Run them with `GEPER_RUN_REAL_MODEL_TESTS=1 pytest -m real_model` (see `docs/MODEL_CAPABILITY.md`). `test_ci_command_keeps_optin_tests_out.py` now also asserts those tests stay out of the CI command. `GEPER_REQUIRE_DEPS=1` and visible skip reasons are unchanged.
* Slim image: the renderer imports the new `findings_classification.py`; it was added to `clinical/Dockerfile.slim` and its build-context allow-list (without it the renderer failed with `ModuleNotFoundError`; caught by the clinical suite).
* `analysis_incompleteness_reasons` was a public DAO method without an `@auditable` declaration; made private (structural audit test).
* A stale contract block (`GEPER_CLINICAL_PLATFORM_SPEC.md`) and the docs still described the removed boolean; migrated.

### Final verification (software tests on synthetic data; not clinical validation)

| Run | passed | failed | skipped | errors | note |
|---|---|---|---|---|---|
| GEPER CI-equivalent (`tests/ api/tests/ ../bridge/tests`), workflow hygiene env **with the strict allow-list**, private PostgreSQL 16, 18 pinned deselects | 6,660 | 0 | 6 | 0 | 54 deselected (18 pinned + opt-in markers). The 6 skips: Evo2 and SpliceBERT (allow-listed), SpliceBERT checkpoint-not-present (built-in pattern), 3 Windows-path-feature. Earlier run on the pre-allow-list tree: 6,660 passed, 3 failed, 4 skipped, 3 errors (the model-capability tests and the opt-in worker test) |
| Kim suite (real aligner/caller binaries on PATH) | 1,503 | 0 | 3 | 0 |
| Clinical (PostgreSQL 16) | 6,763 | 0 | 2 | 0 |
| `bridge/tests`, with and without `E2E_REAL_*=1` | 122 / 122 | 0 / 0 | 0 | 0 |
| Real engine through the worker, `E2E_REAL_MODELS=1` | 6 | 0 | 0 | 0 |
| Real FreeBayes + coverage tests | 34 | 0 | 0 | 0 |

`ruff check` clean; `mypy --config-file mypy.ini` clean (14 files); `bandit -ll` on the changed sources clean; `pip-audit` on `clinical/requirements.lock`,
`clinical/requirements-dev.lock` and `geper/requirements.constraints.txt` found no known vulnerabilities. The slim clinical image was rebuilt and
`scripts/verify_slim_image.sh` passed against a private PostgreSQL 16 (non-root, no weights, offline render, QC gate, migrations to version 25 with verdict OK, `/healthz` 200, `/readyz` ready).

Skips are environmental: blastn and the `build` package are not installed; the PostgreSQL log tests refuse to run as root; GPU/model-weight tests need hardware or opt-in; the GEPER CI-equivalent run keeps its 18 pinned deselects.

Genuinely executed: minimap2, bwa, samtools, bcftools, FreeBayes 1.3.10, the coverage measurement, Kim's stages and its real dependency check, the bridge, the platform worker,
the real `geper/main.py`, PostgreSQL 16, the slim image. Simulated: the reads (deterministic synthetic), LIMS, live evidence databases, IdP/TLS, a sequencer, GPUs;
the older `geper/api/tests/test_e2e_fastq_to_report.py` still uses a stand-in aligner and engine (its docstring says so).
FreeBayes accuracy was checked on synthetic SNVs only. The full (non-slim) Dockerfile still builds FreeBayes from the git tag and was not rebuilt here.

**Acceptance.** The engineering criteria for this round are met. The backend is not cleared for clinical use: the QC thresholds, whether `bases_at_20x` is mandatory, caller-attestation
evidence, reportable variant classes (including VUS-only), whether below-threshold blocks a LIMS-passed sample, and patient-portal read auditing are owner decisions (register D1-D6) and fail closed until decided.

## 13. Final backend engineering closure (branch `backend-gaps-closure`, on top of 034cc47, local, not pushed)

Scope: the six decisions D1-D6 of the closure brief and the section-7 pipeline gaps. Decision status and approvals: `docs/FOUNDER_ENGINEERING_DECISIONS.md` (nothing in it is marked approved because it is implemented). Security review: `docs/BACKEND_SECURITY_REVIEW.md`. Caller manifest: `docs/CALLER_MANIFEST.md`.

| # | Item | Result |
|---|---|---|
| D1 | measured `bases_at_20x` mandatory | gate matrix (valid, missing, failed, invalid reference, below threshold, malformed, exact/just-below/just-above boundary, unconfigured threshold) in `geper/tests/test_qc_gating.py` (61 passed); Kim measures it from the real BAM and cross-checks against an independent computation (`kim_pipeline/tests/test_coverage_breadth.py`) |
| D2 | versioned caller manifest | `shared/caller_manifest.py`; the boolean flag and `--variant-caller-completed` removed (422 / CLI error); 42 manifest unit tests; real FreeBayes writes it and every rejection class is tested; resumed runs keep their run id |
| D3 | VUS reporting | `geper/report/findings_classification.py`; VUS-only, mixed, insufficient-evidence, incomplete and QC-failed are never negative-eligible; disclosure in JSON and both PDFs; covered by the content hash from version 3; the worker refuses a negative that lists a VUS; wording is an engineering draft |
| D4 | QC/LIMS contradiction | both directions block; record holds both source values and the reason; resolution is the role-gated exception flow; repeated updates, override attempts and missing measurements tested; **no table or migration added** |
| D5 | portal read audit | one append-only row per read (success and denied) under the caller's organisation, in the read's transaction; the D5 and D6 test files together are 28 tests, all passing; volume/index/retention proposals in `docs/PORTAL_READ_AUDIT_VOLUME.md` are not approved and not implemented |
| D6 | review workflow | verified against existing tests (`docs/REVIEW_WORKFLOW_VERIFICATION.md`); one gap closed: an incomplete analysis cannot be approved (`_require_analysis_complete`) |

### Defects found and fixed during this round

* The committed 034cc47 was **red in GitHub CI** (`geper/ pytest`: 3 failed, 4 errors) while the earlier local "CI-equivalent" runs were green, because the local runs did not set the workflow's hygiene variables (`GEPER_REQUIRE_DEPS=1`, `GEPER_REQUIRE_REAL_HEAVY_DEPS=1`, `GEPER_BLOCK_NETWORK=1`). Reproduced locally with them; the runner scripts now set them.
  * Fixed: `bridge/tests/conftest.py` sits outside pytest's rootdir, so its autouse fixture applied to every test in the combined session and used the shared `monkeypatch`, which delayed undoing a test's own `shutil.rmtree` patch past another fixture's teardown (two `test_signoff_publication_crash.py` teardown errors). The fixture now acts only on tests under `bridge/tests` and uses a private MonkeyPatch.
  * **Resolved (strict allow-list, per the closure brief):** five model-capability tests were skipped by design but failed under `GEPER_REQUIRE_DEPS=1`. `GEPER_ALLOWED_SKIP_PATTERNS` in `.github/workflows/pytest.yml` now gains exactly two patterns: Evo2 (needs CUDA, no CPU path) and SpliceBERT (deliberately disabled configuration, checkpoint unavailable). SpliceFormer, Enformer and Borzoi are **not** allow-listed: their real-inference tests carry the `real_model` marker, which `geper/pytest.ini` deselects by default (and `_test_hygiene.EXEMPT_MARKERS` exempts). The opt-in `E2E_REAL_MODELS` worker test carries the same marker. Run them with `GEPER_RUN_REAL_MODEL_TESTS=1 pytest -m real_model` (see `docs/MODEL_CAPABILITY.md`). `test_ci_command_keeps_optin_tests_out.py` now also asserts those tests stay out of the CI command. `GEPER_REQUIRE_DEPS=1` and visible skip reasons are unchanged.
* Slim image: the renderer imports the new `findings_classification.py`; it was added to `clinical/Dockerfile.slim` and its build-context allow-list (without it the renderer failed with `ModuleNotFoundError`; caught by the clinical suite).
* `analysis_incompleteness_reasons` was a public DAO method without an `@auditable` declaration; made private (structural audit test).
* A stale contract block (`GEPER_CLINICAL_PLATFORM_SPEC.md`) and the docs still described the removed boolean; migrated.

### Final verification (software tests on synthetic data; not clinical validation)

| Run | passed | failed | skipped | errors | note |
|---|---|---|---|---|---|
| GEPER CI-equivalent (`tests/ api/tests/ ../bridge/tests`), workflow hygiene env, private PostgreSQL, 18 pinned deselects | 6,660 | 3 | 4 | 3 | the 3 failures and 2 of the errors are the model-capability tests above; the third error is the opt-in real-model worker test under `GEPER_REQUIRE_DEPS`. An earlier run without the hygiene variables and before the bridge fixture fix: 6,660 passed, 0 failed, 10 skipped, 2 errors (the two teardown errors, since fixed) |
| Kim suite (real aligner and FreeBayes on PATH) | 1,507 | 0 | 3 | 0 | skips: blastn missing (2), `build` package missing (1) |
| Clinical (PostgreSQL 16), re-run on the final tree | 6,791 | 0 | 2 | 0 | skips: PostgreSQL log capture is local-only when running as root |
| `bridge/tests` | 123 | 0 | 0 | 0 | |
| Real engine through the worker, `E2E_REAL_MODELS=1 -m real_model`, real FreeBayes | 1 (variant-bearing; the other 5 of the file run in the default run) | 0 | 0 | 0 | models from the local cache, CPU only, 189 s |
| `ruff` (changed files), `mypy` (strict 14 files, wide 187 files) | clean | | | | |

### Docker

* **Slim clinical image** (`clinical/Dockerfile.slim`): rebuilt from the current tree (sandbox-only CA shim, not committed) and passed `scripts/verify_slim_image.sh` against PostgreSQL 16: non-root, no model weights, renderer and negative-result modules import, offline render of signed JSON and both PDFs, bootstrap plus all migrations (schema version 25) and `/healthz` `/readyz` 200. The renderer input was the unit-test signing document, **not** a real engine document.
* **Full image** (`Dockerfile`): **not built.** The build got through apt and the pinned dependencies and failed at builder step 10/14 (the model-stack `pip install`) with `No space left on device`; this sandbox has about 6 GB free. No image, no runtime check, no `/readyz` check exists for the full image. It must be built and checked in an environment with enough disk (CI's "deployment files" job builds the slim image only).
* No migration was added in this round; the migration runner itself ran as part of the slim check.

### Verdicts

| Verdict | Status |
|---|---|
| Backend engineering | **Complete for D1-D6 and the verified pipeline gaps**, with one open engineering item that needs an environment: the full-image build (disk). CI hygiene is resolved (strict allow-list) |
| Synthetic end-to-end | **Complete** (stand-in aligner, caller and engine are named in `docs/E2E_VALIDATION.md`; the real-component runs use real minimap2/samtools/FreeBayes and the real engine on synthetic reads) |
| Clinical validation | **Pending** (no thresholds approved, no real data, wording unapproved) |
| Hospital validation | **Pending** |
| Production-deployment readiness | **Pending** (full image unverified; signing, retention, dependency-advisory and access decisions open) |

## 14. Report A-H (final closure; local, not pushed)

**A. Executive summary.** D1-D6 are implemented and tested. CI-equivalent suites pass with the strict allow-list. Governance approvals are all still open. The full Docker image is unbuilt (disk). No clinical or hospital validation exists.

**B. Git state.** Branch `backend-gaps-closure`; 6a56ae7 (fixture-leak fix and D1-D6) on top of 034cc47 (FreeBayes). The CI-hygiene changes are a further local commit. Nothing pushed; PR #55 untouched; `logs/` untracked.

**C. D1-D6.**

| D | Status |
|---|---|
| D1 measured `bases_at_20x` | Implemented and tested; **blocked on clinical-owner approval of the threshold** (none shipped, fails closed) |
| D2 caller manifest | Implemented and tested; signing and key custody awaiting governance approval |
| D3 VUS separation | Implemented and tested; wording awaiting clinical-owner approval |
| D4 QC/LIMS contradiction | Implemented and tested; resolver roles and evidence rules awaiting lab-owner approval |
| D5 portal read audit | Implemented and tested; retention, partitioning and patient visibility awaiting approval |
| D6 review workflow | Implemented and tested (verified requirement by requirement); reviewer roles awaiting clinical-owner approval |

**D. Test counts (exact).** GEPER CI-equivalent 6,660 passed / 0 failed / 6 skipped / 0 errors; Kim 1,507 passed / 3 skipped (blastn absent twice, `build` package absent once); clinical 6,791 passed / 2 skipped; real-model E2E 1 passed (opt-in); guard tests and model capability 89 passed / 2 skipped / 3 deselected; ruff clean; mypy 14 and 187 files clean. bandit and pip-audit were run in the earlier round on the same code (bandit counts equal the committed baseline; 24 advisories in `torch` and `transformers`) and not re-run after this round's changes, which touch only tests, pytest configuration, the workflow and docs. The Docker slim image was verified earlier in this closure and not rebuilt after this round for the same reason; the full image was never built (disk).

**E. Real versus simulated.** Real: minimap2, samtools, bcftools, FreeBayes, the engine through the real worker, PostgreSQL 16. Simulated: reads and reference are synthetic; the stand-in aligner, caller and engine in some suites are named in `docs/E2E_VALIDATION.md`. Not run: GPU, Evo2, SpliceBERT, the opt-in Enformer, Borzoi and SpliceFormer inference (this round), live evidence databases.

**F. Clinical readiness.** Not clinically validated. No thresholds, wording or reviewer roles approved; no real clinical data; MITOMAP and HelixMTdb are unavailable and nothing is fabricated for them (`docs/MTDNA_EVIDENCE.md`).

**G. Blockers and owners.** Clinical owner: coverage threshold, VUS wording, reviewer roles. Lab owner: capture design, contradiction resolvers. Compliance/security: manifest signing and key custody, audit retention and volume, `torch`/`transformers` advisories. Infrastructure: full-image build on a host with enough disk; GPU host for Evo2. Hospital: validation and deployment sign-off.

**H. Recommendation.** Accept the backend engineering work as complete for the stated scope; do not use for clinical reporting until section G is closed. Push only after your separate approval.
