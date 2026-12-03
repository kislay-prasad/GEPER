# GEPER Backend Integration + E2E Closure — Final Report

**Scope:** backend integration and end-to-end verification only; UI work was out of scope.

**Merged commit:** `446129f4bdf304095380edd550dcdb7cf275feed` on `master`  
**CI:** GitHub Actions workflow run [#683](https://github.com/kislay-prasad/GEPER/actions/runs/47173681951) completed successfully: **9/9 jobs passed**.  
**No production deployment or hospital/production database validation is claimed.**

## Final status

| Area | Status | Evidence / limitation |
|---|---|---|
| VCF assembly identity | **PASS** | Bridge validates build evidence and writes `##assembly=GRCh38` only to a GEPER input copy. Unknown, missing, conflicting, unsupported, or unrecognized build evidence is rejected. |
| MT-TL1 resolution | **PASS** | Mitochondrial local-cache misses now fall through to live Ensembl lookup; regression coverage uses the m.3243A>G case. |
| Processing API readiness | **PASS** | Disk-low and world-writable scratch-directory causes were resolved; processing API and worker were healthy and readiness returned 200 at the end of the run. |
| Combined FASTQ-to-clinical workflow | **PASS, with environment deviations** | Workflow completed and persisted interpretation `e09fe714-e0ca-4b7f-bb11-2eea25328e0b`; generated JSON, Markdown, and full/short PDF reports. Worker image was not rebuilt; working-tree pipeline and bridge were mounted read-only for the verification run. |
| GitHub Actions | **PASS** | Run #683 for commit `446129f`: all 9 jobs succeeded, including `geper/ pytest`, clinical PostgreSQL tests, Kim tests, Compose validation, lint, dependency audit, mypy, shared tests, and secret scan. |
| Clinical classification | **OPEN / REVIEW REQUIRED** | GEPER still reports m.3243A>G as Uncertain Significance while the expert-panel ClinVar record is Pathogenic. The disagreement is surfaced as a Critical conflict; no ACMG rule was changed and no label was forced. |
| Evo2 | **NOT RUN** | GPU was unavailable in the verification environment. |
| gnomAD mitochondrial population evidence | **NOT TESTED / NOT INTEGRATED** | gnomAD was skipped for this mitochondrial dataset by design. |

## 1. VCF assembly identity

The bridge now collects build evidence from:
- explicit operator `--assembly` declaration;
- Kim's detected genome build in its checkpoint;
- reference FASTA chr1 length (using the index when available or scanning the reference);
- any existing `##assembly=` declaration in the VCF.

It rejects unrecognized spellings, conflicting sources, missing build identity, builds other than GRCh38, and unrecognized chr1 lengths. Only after validation does it write `##assembly=GRCh38` to a copy named `filtered_variants.assembly.vcf`; Kim's original VCF is left untouched. The decision and evidence are recorded in `assembly_identity.json`.

**Mitochondrial-only reference limitation:** rCRS is identical between GRCh37 and GRCh38 and cannot independently establish the assembly. For the mitochondrial-only test reference, the record explicitly says the build is operator-declared only.

Regression coverage is in:
- `bridge/assembly_identity.py`
- `bridge/tests/test_assembly_identity.py`
- updated `bridge/combined_pipeline.py` and `bridge/tests/test_bridge.py`

Round 2 bridge tests: **55 passed**.

## 2. MT-TL1 resolution and clinical interpretation

The root cause was a local Ensembl GTF cache containing protein-coding genes only. A local miss on the mitochondrial contig was treated as authoritative, preventing the live lookup that can resolve MT-TL1.

The fix changes mitochondrial local misses to fall through to the existing live Ensembl lookup; nuclear miss behavior is unchanged. The ClinGen resolution explanation no longer incorrectly describes a non-coding mitochondrial tRNA gene as protein-coding. If live lookup is unavailable, the result is reported as failed rather than silently treating the locus as gene-less.

The real m.3243A>G case now resolves to:
- gene: `MT-TL1`;
- biotype: `Mt_tRNA`;
- ClinGen gene-disease validity: `Definitive` (Mitochondrial Diseases GCEP).

Regression coverage: `geper/tests/test_mt_trna_gene_resolution.py`. The mitochondrial regression group reported **67 passed** (288 subtests).

### Classification remains unresolved

GEPER's ACMG classification remains **Uncertain Significance**. The expert-panel ClinVar Pathogenic record is retained as a cross-reference and the report raises a **Critical** conflict. No ACMG rules were changed and no Pathogenic label was hardcoded.

The engine does not apply PP5 because it would reuse another classification as evidence. Several relevant criteria are not evaluable with the currently integrated evidence for this mitochondrial tRNA variant, including mitochondrial population frequency, mitochondrial predictor coverage, functional evidence, phenotype/HPO, and segregation evidence. Integrating a mitochondrial population source (for example, gnomAD-mt or MITOMAP) and tRNA-specific evidence requires a separate clinical/engineering decision and validation.

## 3. Processing API readiness and Docker

The readiness failure was caused by free disk space falling below the configured 256 MiB threshold. Docker build cache and anonymous volumes consumed the available space. A later readiness failure was caused by a scratch VCF directory being world-writable; the platform correctly rejected that permission state. Disk space and permissions were restored.

At the end of the Round 2 verification:
- processing API `/healthz` and `/readyz` returned 200;
- processing API, processing worker, retry worker, clinical API, and clinical database were healthy;
- clinical schema migrations were at version 25.

**Verification deviation:** the worker image was not rebuilt for the final worker-path run. The working-tree `geper/pipeline` and `bridge` were mounted read-only into the recreated worker. The worker's network access also required a temporary host-side proxy forwarder and a scratch Compose override outside the repository. These are test-environment accommodations, not committed application configuration.

## 4. Combined end-to-end run

The validated test dataset contains a mitochondrial reference and reads for m.3243A>G.

The combined bridge run completed. Kim's VCF remained unchanged; the bridge created a GRCh38-declared copy for GEPER after validating the operator declaration and available evidence. GEPER produced result JSON, Markdown, and full/short PDF reports.

The processing API accepted the submission and the worker completed interpretation:
- interpretation ID: `e09fe714-e0ca-4b7f-bb11-2eea25328e0b`;
- persisted interpretation row includes gene `MT-TL1`, assembly `GRCh38`, and ACMG classification `Uncertain Significance`;
- worker output included `geper_results.json`, `geper_report.md`, full and short PDFs, benchmark files, and clinical-link markers.

This verifies the tested environment and fixture path. It is not a claim of production deployment, validation against a production hospital database, or clinical release approval.

## 5. Test and CI evidence

### Round 2 local verification

| Suite / check | Result |
|---|---:|
| `bridge/tests` | **55 passed** |
| Mitochondrial regression group | **67 passed**, 288 subtests |
| `kim_pipeline` | **1436 passed, 9 skipped** |
| Clinical suite on PostgreSQL 16 | **6720 passed, 2 skipped** |
| `geper/` suite in constrained sandbox | **5851 passed, 11 failed, 402 skipped, 50 deselected** |
| Ruff check / format on changed files | **Passed** |

The 11 local `geper/` failures occurred in `test_tool_version_provenance`, `test_onb87_hyenadna_offline_no_git`, and `test_worker_clinical_dsn_fail_closed`. The same 11 were observed on an untouched checkout of the prior HEAD in the same constrained sandbox; they were attributed to missing git/network/writable-output capabilities in that environment, but were not individually diagnosed there. Do not treat that local run as fully green.

### GitHub Actions after push to master

Commit: `446129f4bdf304095380edd550dcdb7cf275feed`  
Workflow: [pytest, run #683](https://github.com/kislay-prasad/GEPER/actions/runs/47173681951)  
Result: **9/9 jobs passed**, including the `geper/ pytest` job. This is the authoritative post-push CI result for this commit.

## 6. External-service and model limitations

- Ensembl, ClinVar, ClinGen ERepo, and MaveDB reported healthy in the recorded worker verification.
- Thirty live-network tests passed in the Round 2 run.
- No biology-service rate limit or outage was observed in that run.
- gnomAD was not exercised for this mitochondrial dataset because the mitochondrial callset is separate.
- Evo2 was not run because no GPU was available.

## 7. Files committed

Commit `446129f4bdf304095380edd550dcdb7cf275feed` includes these eight files:
1. `bridge/assembly_identity.py` (new)
2. `bridge/combined_pipeline.py`
3. `bridge/tests/test_assembly_identity.py` (new)
4. `bridge/tests/test_bridge.py`
5. `geper/pipeline/clingen/utils.py`
6. `geper/pipeline/ensembl/provider.py`
7. `geper/tests/test_mt_trna_gene_resolution.py` (new)
8. `docs/BACKEND_INTEGRATION_E2E_FINAL_REPORT.md`

Runtime `logs/` and scratch material were excluded. The push to `master` was a plain fast-forward; no force push was used.

## Remaining work

1. Decide whether to integrate mitochondrial population-frequency and tRNA-specific evidence, with clinical validation, before changing the m.3243A>G classification.
2. Run Evo2 verification in a GPU-capable environment.
3. Repeat the combined workflow with a paired-end, representative-size dataset.
4. Perform deployment-specific validation before any production or hospital use.
