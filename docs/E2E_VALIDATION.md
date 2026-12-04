# End-to-end validation: what is automated, what is not

Workstream WS6. This document says which parts of the backend chain

    paired FASTQ -> Kim pipeline -> QC -> VCF -> GEPER -> persistence -> report

are exercised by an automated test on every run, exactly which links in those tests are REAL product code and which are
SIMULATED, and which checks can only be done in a real hospital or laboratory environment.

**This is a software integration test on simulated, deterministic data. It is not a hospital, clinical or analytical
validation, and nothing here says anything about the accuracy of alignment, variant calling, interpretation or any
threshold.**

## 1. The automated tests

| Test module | What it drives | Needs |
|---|---|---|
| `bridge/tests/test_e2e_fastq_to_vcf_bridge.py` (24 tests) | the real bridge `run_combined`, real Kim `analyze --mode vcf_only`, real VCF parser, `report/negative_result.py` | Python only, no database |
| `geper/api/tests/test_e2e_fastq_to_report.py` (16 tests) | the VCF Kim produced -> real API -> real worker -> real PostgreSQL -> real clinical HTTP service and audit log | PostgreSQL (`CLINICAL_TEST_DSN`, disposable) |
| support: `bridge/tests/e2e_synthetic.py`, `geper/api/tests/e2e_engine.py` | deterministic FASTQ/reference writers; the labelled stand-ins | none |

Run (from the repository root; the database tests need a disposable PostgreSQL, see `geper/api/tests/conftest.py`):

    PYTHONPATH=.:geper pytest bridge/tests/test_e2e_fastq_to_vcf_bridge.py
    CLINICAL_TEST_DSN=... CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=.:geper \
        pytest geper/api/tests/test_e2e_fastq_to_report.py

No test is skipped in this suite. With `CLINICAL_REQUIRE_DB` set, a missing database is a failure, not a skip.

## 2. Real versus simulated, link by link

| Link | In the automated tests | Notes |
|---|---|---|
| FASTQ data | **SIMULATED** | `e2e_synthetic.write_paired_fastq`: pseudo-random bases from a fixed seed over a 2 kb synthetic contig; never real or patient data |
| Paired-FASTQ validation (record counts, read-name pairing across every record, swapped R1/R2, malformed records) | **REAL** | `kim_pipeline/pipeline/fastq/validator.py` through the real runner |
| FASTQ QC (Q30, mean quality, thresholds, `stop_on_failure`) | **REAL** | `kim_pipeline/pipeline/qc/stage.py` is pure Python |
| Startup tool check (aligner, caller, samtools present) | **REAL** in the refusal test, **SIMULATED** (bypassed) elsewhere | with PATH emptied the real `main.py` exits 3 and the bridge raises; in the other tests the check is replaced because the binaries are not installed |
| Alignment | **SIMULATED** | `StandInAlignmentStage` writes a placeholder, no alignment. Its mean depth is computed from the FASTQ (bases / reference length), not asserted |
| Variant calling | **SIMULATED** | `StandInVariantCallingStage` writes the records the test asks for (REF from the synthetic reference), with a freebayes-like header and no `##assembly=` line |
| Kim orchestration: config, reference resolution, checkpoint, input manifest, resume refusal, genome-build detection | **REAL** | `kim_pipeline/main.py` and `PipelineRunner`, run as the bridge runs them (subprocess) |
| Bridge: subprocess handling, QC translation to `{status, value, reason}`, assembly identity, `##assembly=` declaration on a copy of the VCF | **REAL** | `bridge/combined_pipeline.py`, `bridge/assembly_identity.py` |
| VCF parsing (valid, zero records, no `#CHROM`, malformed record) | **REAL** | `geper/pipeline/vcf_parser.py` |
| QC contract consumers | **REAL** | `report.summary._parse_qc_metrics`, `api.submission_worker._qc_metrics_validated` |
| Negative-result classification, QC gate and rendering | **REAL** | `report/negative_result.py` (`evaluate_qc`, `qc_gate`, `build_negative_result_document`, `render_markdown`), the final PDFs (`final_render_cli`). In the platform module the engine stand-in calls these real functions for its zero-record path. The real `GeperPipeline` / `geper/main.py` path (exit codes 0/4/1) is covered by `geper/tests/test_negative_result_orchestrator.py` and `test_negative_result_cli.py`, which need the model stack (they run in the full venv, are skipped with an explicit reason on a light host) |
| GEPER engine (annotation, AI models, ACMG, confidence, report text) | **SIMULATED** | `e2e_engine.py`: real argument parser (built from the real `geper/main.py` syntax tree), real VCF parser, real `_parse_qc_metrics`, real `JSONResultBuilder`; a placeholder interpretation named `SIMULATED-ENGINE` with no ACMG class. A zero-record VCF exits 1 as the orchestrator does by default; with `--negative-result-report` it writes the REAL negative-result document and exits 0 / 4 like the CLI. No model, no live service |
| HTTP API, submission store, worker (preflight: consent, identity, LIMS QC status, VCF header/build/sample column; output validation; timeouts; retry scheduler; requeue) | **REAL** | `geper/api/*`, SQLite store, real subprocess via `spawn_tracked` |
| Persistence | **REAL** | PostgreSQL 16, the real schema, RLS, constraints |
| Report retrieval and tenant isolation | **REAL** | the real clinical FastAPI app and `DataAccess`, staff login with a real session cookie |
| Audit log | **REAL** | `clinical/data_access.py::auditable`, outcome semantics `success` / `denied` |
| Artifact object store (immutable signed artefacts) | **SIMULATED** | in-memory test double, as in the rest of the suite; not exercised by these tests (no sign-off) |

### 2a. Real-component tests (added in the fast-track closure)

Two further modules replace stand-ins by real components wherever this sandbox can run them. They skip, with an explicit reason, on a host without
torch, minimap2 and samtools.

| Link | `bridge/tests/test_e2e_real_components.py` | `geper/tests/test_negative_result_subprocess.py` |
|---|---|---|
| Alignment | **REAL**: minimap2 + samtools (OS packages) through Kim's `AlignmentStage`; asserts 800/800-class mapping from the BAM and a coverage measured from it | n/a (VCF input) |
| Variant caller | **REAL**: FreeBayes 1.3.10 built from checksum-verified source (`docs/FREEBAYES_PIN.md`) + bcftools norm/filter + VCF validation, through Kim's `VariantCallingStage` and Kim's real startup dependency check | n/a (VCF input) |
| Kim QC, checkpoint, bridge | **REAL** | n/a |
| GEPER engine | **REAL** `geper/main.py` subprocess (`GeperPipeline`, VCF parser, negative-result builder, writers); the zero-record input needs no network and no model weights (all evidence sources and models disabled by environment flags) | **REAL** `geper/main.py` subprocess, no mocks |
| Outcomes asserted | all three QC metrics measured by real code (`bases_at_20x` 91.5, equal to an independent computation); exit 0 scoped negative with attestation derived from Kim's real checkpoint; `bases_at_20x` below a configured value (exit 4, `qc_failed`); a low-coverage sample (exit 4); default mode stays fail-closed | exit 0 scoped negative; failed QC (4); unresolved QC (no QC, missing metric, `not_run`, non-finite) (4); thresholds not configured (4); not attested (4); default mode (1); malformed VCF (garbage, no `#CHROM`, bad gzip magic, empty, truncated gzip) never a negative |

The slim clinical image was built and exercised (`scripts/verify_slim_image.sh`): imports, `final_render_cli` rendering signed JSON + full + short
PDFs offline from a REAL engine negative document (both PDFs contain the "not evidence that the person has no genetic condition" statement),
`qc_gate` inside the image, bootstrap + migrations 1-25 + verify, `/healthz` and `/readyz` 200.

### 2b. The platform worker with the REAL engine (`geper/api/tests/test_e2e_real_engine.py`)

No stand-in anywhere in this module. REAL: Kim (real aligner, real FreeBayes, real `bases_at_20x`), the bridge, the API, `SubmissionStore`, the
`InterpretationWorker` (preflight, QC/consent/identity checks, `spawn_tracked` of `geper/main.py`, exit-code handling, output validation,
persistence) against a real PostgreSQL, the clinical HTTP service, the audit log, and the real `geper/main.py` subprocess.

| Case | Asserted |
|---|---|
| successful, empty result | real Kim sidecar (all three metrics `found`) + completion attested -> worker runs the real engine -> persisted DRAFT negative (`no_variants_in_validated_scope`, `run_complete`, attestation true, scoped statement), document passes `validate_engine_output`, engine outputs on disk, audit rows `success`, the engine judged the QC Kim measured (91.5) |
| incomplete (no attestation) | exception `vcf_no_variants` kept, engine never run, nothing recorded |
| incomplete (a metric `not_run`) | same |
| below threshold | measured value under the configured minimum -> `qc_failed`, engine never run, nothing recorded |
| failed analysis | a record the real parser refuses -> the engine's non-zero exit is surfaced (`... exit code ...`), nothing recorded, `engine_stderr.log` kept |
| variant-bearing (opt-in `E2E_REAL_MODELS=1`: loads the model weights, ~2 min) | one injected SNV is called by real FreeBayes, the real engine interprets it, a DRAFT report with `variant_count` 1 is persisted; the interpretation content is not clinically meaningful (evidence sources off) |

**Still not real here:** blastn, a LIMS (fixture rows), live evidence databases (switched off or unreachable), a GPU, a sequencer, an IdP, TLS.
Variant calling is exercised on synthetic data only; nothing says anything about its accuracy on real genomes.

## 3. Scenario coverage

| # | Scenario | Automated check | Where |
|---|---|---|---|
| 1 | Valid sample with variants | paired FASTQ -> Kim -> sidecar (depth 40x computed, Q30 100 measured, `bases_at_20x` `not_run`) -> VCF with `##assembly=GRCh38` -> real parser reads 1 record -> API -> worker -> draft report with the right patient/order/sample, VCF hash recorded, document passes the worker's output validation -> report status and sign-off state read over HTTP | both modules |
| 2 | Negative sample (**now automated through the real platform**, owner decision) | zero-record VCF, default engine path aborts (bridge stage `geper`). Through the platform: with QC resolved (all three metrics measured against **explicitly configured** thresholds, LIMS `passed`) and a valid `caller_manifest` the engine runs the negative pathway and the result is **persisted as a draft report** (retrievable over HTTP, no claims, `run_complete`, `review_status: draft`); the final signed render prints the headline, outcome and the not-a-clearance statement in both PDFs. **Not** persisted, exception `vcf_no_variants` kept, engine never run: completion not attested (no manifest, an invalid or tampered manifest, or the removed boolean flag), no QC, missing / `not_run` / `error` metrics, Kim's own sidecar (no `bases_at_20x`), thresholds not configured. A measurement below a configured threshold contradicts LIMS `passed` and records `qc_failed`. Headerless, truncated-gzip and wrong-sample VCFs keep their own exceptions (`vcf_header_*`, `vcf_unreadable`, `vcf_sample_mismatch`) even with everything attested. A VCF with variants is unchanged. The worker also rejects any engine document whose negative block is not an established negative | bridge module, platform module |
| 3 | QC failure | (test-only thresholds configured) 20x depth and Q30 = 0 give `qc_failed` with the failing metrics in the reasons, outranking a missing attestation; Kim's own threshold (Phred 10) stops the run before any VCF exists; LIMS QC `failed` stops the platform before the engine and records `qc_failed` | both |
| 4 | Malformed inputs fail closed | truncated R2, record cut mid-way, mis-paired names, swapped R1/R2, not-a-FASTQ, missing aligner/caller binaries (real Kim), VCF without `#CHROM` (assembly step), VCF with a bad POS (real parser, engine exit 1), conflicting assembly, malformed QC payloads (worker refuses, nothing recorded), VCF for another sample (D-02) | both |
| 5 | Retry / recovery | unchanged inputs: every Kim stage skipped on resume; changed R1, R2, reference (same mtime) or configuration: resume refused with the changed field named and the checkpoint left unchanged; `--no-resume` after a change recomputes; a run that failed at the engine resumes without re-running completed stages; worker: transient hang -> real timeout -> `bij_ai_timeout` -> real retry scheduler -> exactly one draft, failure kept; repaired input + operator requeue -> exactly one draft | both |
| 6 | Multi-tenant isolation | tenant B reads tenant A's report, revision and sign-off state: the same 404 body as for a random id; A's patient, order and sample by B: the same 404 as for an absent id, and the audit row is `denied`, filed under B, carrying only the id B supplied and no details | platform module |
| 7 | Audit | A's own reads are `success`; the pipeline writes (`sequencing_run_created`, `vcf_created`, `interpretation_created`) are `success` under A; no row of either tenant contains patient name, date of birth, indication, genomic content, VCF text or the password; B's rows contain none of A's identifiers except ids B itself supplied | platform module |

## 4. Findings from writing these tests

None of these is fixed here; each is either a documented limitation or a product decision.

1. **QC gating is now explicit-threshold only (owner decision; supersedes the earlier finding that the platform accepted any QC when LIMS said
   `passed`).** With no `GEPER_QC_*_PASS_MIN` configured a Kim sidecar at 20x is UNRESOLVED, not failed and not passed: the variant
   path proceeds and the draft carries a reviewer-visible `qc_assessment` / "QC unresolved" flag;
   `test_below_threshold_run_metrics_with_no_configured_threshold_are_unresolved_and_flagged_but_not_blocked` pins that. With
   thresholds configured, a measurement that contradicts LIMS `passed` blocks with `qc_failed`. Approving the thresholds is a
   laboratory / clinical-owner task (`NEGATIVE_RESULT_REPORTS.md`).
2. **The platform now routes valid zero-variant orders to the negative-result pathway** when QC and completion are established
   (scenario 2); otherwise it keeps the `vcf_no_variants` exception. The earlier pinned behaviour was replaced, not deleted.
   Writing the scenario found two gaps in the signed output of a zero-variant draft, both fixed: the PDFs printed nothing about
   the negative, and the content hash did not cover the negative statement.
3. **Reading a report is not audited** (`report_status_read` / `report_read` are `auditable=False`). A cross-tenant probe of a report
   id therefore returns the unchanged 404 and leaves no audit row at all; only patient, order, consent, sample and user lookups carry
   the `denied` outcome. The test asserts that no `success` row is written for the probe. Whether reads of reports should be audited
   is a compliance decision.
4. **Kim now measures `bases_at_20x`** from the BAM (`docs/QC_BRIDGE_CONTRACT.md`), so a real Kim run CAN reach `no_variants_in_validated_scope` when every metric meets an explicitly configured threshold (asserted through the real bridge and the real worker). A Kim checkpoint without a measurement record (stand-in alignment, older checkpoint) still yields `not_run` and fails closed at exit 4 with `qc_not_assessed:bases_at_20x`; the stand-in-based tests below assert exactly that.
5. **Bridge reference-version message versus manifest message.** Changing a reference file's content AND mtime is refused by the
   older mtime stamp (`Reference version mismatch on resume`); changing content with the mtime preserved is refused by the manifest
   hash (`reference_sha256`). Both refuse; the test fixes the mtime to exercise the manifest.
6. No defect was found in production code by these tests.

## 5. What requires a real hospital or laboratory environment (NOT done, NOT claimed)

| Check | Why it cannot be automated here |
|---|---|
| Real sequencer FASTQ (real read names, adapters, base-quality profiles, index reads, multi-lane, gzip, hundreds of millions of reads) | only synthetic 400-pair files are used |
| Accuracy of the aligner and variant caller on real data (concordance against a truth set, indels, structural variants, runtime) | the tools now RUN for real on synthetic data (`docs/FREEBAYES_PIN.md`); only synthetic SNVs are checked, never real genomes |
| Real GPU model stack and live annotation services (HyenaDNA, Evo2, ESM2, RNA-FM, AlphaMissense, Ensembl, ClinVar, gnomAD, BLAST) in the same chain | not installed; the engine is a stand-in. `test_processing_real_engine.py` (opt-in, live network) is the only test that runs `geper/main.py` |
| The real engine against live services inside the worker | the worker now runs the real `geper/main.py` (section 2b) but with evidence sources off or unreachable, never against live ClinVar/gnomAD/Ensembl |
| Accuracy of any interpretation, ACMG classification, report wording | no truth set; not in scope |
| Clinical approval of the QC thresholds (mean depth, bases at 20x, Q30) and of the negative-result policy (reportable classes, VUS handling, callable regions) | gating uses ONLY explicitly configured thresholds; the placeholders (30 / 90 / 85) are display defaults, not approved; validation needs a study (`VALIDATION_STUDY_DESIGN.md`) |
| Clinical definition of `bases_at_20x` (target, MAPQ/BQ floors) | measured from the BAM with documented defaults (`docs/QC_BRIDGE_CONTRACT.md`); the definition is for the clinical owner to approve (`docs/CLINICAL_CONFIGURATION_DECISIONS.md` D2) |
| Real LIMS: sample accessioning, QC status entry, order flow, result return | the LIMS is represented by fixture rows |
| Real identity provider, MFA, session policy, SSO | passwords and the test authenticator only |
| Real network and TLS: reverse proxy, certificates, origin guard behind the real proxy, cross-site behaviour, outage and failover | in-process client; no TLS terminator |
| Real data volumes and concurrency: many simultaneous submissions, large VCFs, queue fairness under load, storage growth, retention | tiny files, one worker |
| Container image, process hardening and restart behaviour on the real host | not built here |
| Immutable object store, backup and restore, key custody ceremony | in-memory test double |
| Human review workflow: interpreters and approvers signing real reports | not part of this chain test |

## 6. Limitations of the simulation itself

* Coverage is a single number derived from base counts over a 2 kb contig; it carries no information about per-region callability.
* The stand-in caller reports the variants it is told to; a "valid sample with variants" proves the data path, not that the variants
  would be called from the reads.
* The engine stand-in's document is shaped by the real writer, so a change to that writer is caught, but the interpretation content
  is a placeholder with no ACMG class.
* The PostgreSQL used is disposable and has default privileges for the test owner; the production restricted roles
  (`clinical_web`, `clinical_worker`, `clinical_auth`) are exercised by the separate bound-role suites, not here.

## 2c. Final closure round: stand-ins, named

Stand-ins that remain in the automated end-to-end tests (all in test code, none in production code):

| Stand-in | Where | What is real |
|---|---|---|
| Aligner | `bridge/tests/e2e_synthetic.py::StandInAlignmentStage` | Replaced by real minimap2/samtools when `E2E_REAL_ALIGNER=1` |
| Variant caller | `StandInVariantCallingStage` | Writes a real-structure caller manifest naming `SIMULATED-STANDIN`; replaced by real FreeBayes when `E2E_REAL_CALLER=1` |
| Engine | `geper/api/tests/e2e_engine.py` | Wraps the real negative-result builder, the real VCF parser and the real manifest validator; the real `geper/main.py` runs in `test_e2e_real_engine.py` (empty-result paths always; the variant-bearing run with `E2E_REAL_MODELS=1`) |
| Reads and genome | synthetic | Not clinical material; nothing here is clinical validation |

New in this round: caller manifest end to end (Kim writes, bridge, engine and worker validate); D4 contradiction records; D3 classification through the worker; D5 audit rows for portal reads.
