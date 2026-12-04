# Negative-result reports and QC gating

Code: `geper/report/negative_result.py` (outcomes, `evaluate_qc`, `qc_gate`, `classify_outcome`); engine wiring:
`GeperPipeline(negative_result_report=..., variant_caller_completed=...)` and the CLI flags `--negative-result-report` /
`--variant-caller-completed` in `geper/main.py`; platform routing: `geper/api/submission_worker.py::_clinical_preflight` and
`clinical/data_access.py::validate_order_for_submission` (steps 4b and 9). Owner decisions implemented here: a valid zero-variant
sample is reported as a negative **only when QC and analysis completeness are established**; the report states its validated
scope and limitations and never implies that a negative excludes all genetic conditions; invalid, incomplete or failed-QC samples
never receive a negative report.

## Four distinct outcomes

| Outcome | When | May say |
|---|---|---|
| `no_variants_in_validated_scope` | well-formed VCF, 0 records, caller completion attested, all 3 QC metrics measured **against explicitly configured thresholds** and >= threshold | no variants detected in the analysed scope (never "no condition") |
| `no_reportable_variants` | records analysed, none Pathogenic / Likely Pathogenic / VUS | variants exist in the JSON; none met the reporting policy |
| `qc_failed` | any measured QC metric below its explicitly configured threshold | nothing: absence of calls is not interpretable |
| `analysis_incomplete` | QC absent/not_run/error/non-finite, **a threshold not explicitly configured**, caller completion not attested, engine degraded, or unanalysed VCF records | nothing |

A missing fact never produces a clean negative. QC failure outranks incomplete; reasons from both are recorded. Every report carries
the not-a-clearance statement, QC table, reference build, pipeline version, scope, limitations and provenance. `run_complete` is
`true` in the document **only** for the two established outcomes: `qc_failed` / `analysis_incomplete` documents are written as an
audit trail but are never recordable.

## QC gating: explicit thresholds only (no invented numbers)

`CONFIG.qc_report` still carries the original placeholder numbers (30 / 90 / 85); they were never approved. They are used **only**
for the PASS/WARNING display column of the QC table, which has always carried a placeholder caveat. **Gating never consumes them.**
A threshold is *explicitly configured* only when its environment variable is set to a finite number
(`QCReportConfig.explicit_threshold`, read at call time). A metric whose threshold is not configured is **UNRESOLVED**: it is neither
passed nor failed, whatever its value.

### Thresholds that need laboratory / clinical-owner approval

| Metric (`qc_metrics` key) | Env variable that makes it explicit | Current placeholder default (display only, NOT used for gating) | Producer | Note |
|---|---|---|---|---|
| `mean_coverage_depth` | `GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN` | 30.0 (x) | Kim alignment stage (samtools coverage) | |
| `bases_at_20x` | `GEPER_QC_BASES_AT_20X_PASS_MIN` | 90.0 (% of bases) | **none**: Kim never computes it (`not_run`) | A run from Kim **cannot** satisfy a configured `bases_at_20x` threshold; it can never reach `no_variants_in_validated_scope` until a producer exists or the owner decides otherwise. A LIMS/third-party submission may supply it |
| `q30_score` | `GEPER_QC_Q30_SCORE_PASS_MIN` | 85.0 (% of bases) | Kim QC stage | |

Until all three are configured, **no** negative report can be produced, by design. The values must come from the laboratory's assay
validation (`VALIDATION_STUDY_DESIGN.md`); engineering does not choose them. The tests configure `30/90/85` in their own fixtures
**as test-only values**, labelled as such.

### The conservative QC gate (`qc_gate`)

A submitted LIMS `passed` (`samples.qc_status`) is never trusted on its own; it is checked against whatever measurements the
submission (`qc_metrics`, canonical `{status, value, reason}` or the legacy flat numbers) carries. Only a `found`, finite value can
be judged. State, evaluated in the clinical preflight (`_clinical_preflight`) before the engine runs:

| State | Condition | Negative pathway | Variant pathway |
|---|---|---|---|
| `blocked` | a `found` measurement is below an explicitly configured threshold. If LIMS says `passed` this is a **contradiction**: the measurement wins | blocked | **blocked** with the existing exception reason `qc_failed` (no new code, no migration); no engine run, nothing recorded |
| `resolved` | all three metrics `found`, thresholds explicitly configured, all met, LIMS `passed` | **permitted** (with completion attested) | unchanged; document carries `qc_assessment.overall = pass` |
| `unresolved` | anything else: missing / `not_run` / `error` / unverifiable (malformed) measurement, or threshold not configured | blocked: exception `vcf_no_variants` (see below) | proceeds as before (no hard block); the document carries `qc_assessment` and a reviewer-visible **"QC unresolved"** line in Reviewer Attention (Markdown, full PDF, short PDF) |

Rationale for treating a contradiction as a block rather than "unresolved": a measured value below an approved threshold is
affirmative evidence of poor data, whereas a status flag is an assertion; trusting the flag over the number would let a
low-coverage sample through on the strength of a checkbox. A failing metric blocks even if another metric is missing.

## How a zero-variant order is routed through the platform

1. API: optional additive field `variant_caller_completed` (strict boolean) on `POST /interpretations`, stored in the geper/api
   SQLite store (`submissions.variant_caller_completed`, added in place by a backward-compatible `ALTER TABLE ADD COLUMN`; the
   CLINICAL PostgreSQL schema is untouched, so no clinical migration). **Absent, `null`, `false` and every pre-existing row = NOT
   attested (fail closed).** A replay of a key with a different attestation is a `409` conflict like any other change of work.
   `bridge/combined_pipeline.py::variant_caller_completed_from_kim_checkpoint` derives it from Kim's checkpoint for the combined
   workflow (`variant_calling` in `completed_stages` and a recorded `filtered_vcf_path`; anything else is `False`);
   `run_combined(negative_result_report=True)` passes it, default off.
2. Preflight (`validate_order_for_submission`): consent, identity, order, LIMS QC, VCF file (intact gzip), header, build and sample
   column all still run first. At step 9 a zero-record VCF is let through **only if** the worker states the pathway is permitted (QC
   gate `resolved` AND completion attested) **and** `validate_vcf_zero_records_wellformed` proves the file is read to its end, has a
   `#CHROM` header and no record lines. Otherwise `vcf_no_variants` is raised exactly as before, now with the blocking reasons in the
   exception text (`variant_caller_completion_not_attested`, `qc_threshold_not_configured:<metric>`, ...). A malformed, headerless,
   truncated or wrong-sample VCF never qualifies and keeps its own earlier exception.
3. Engine: the worker adds `--negative-result-report --variant-caller-completed` **only** on that proven path. The engine re-judges
   QC and completion itself; if either does not hold it still writes the audit document but exits **4**, and the worker would refuse
   it anyway (`validate_engine_output`: `negative_result_not_established` / `run_incomplete`).
4. Persistence: the established negative is recorded by the unchanged `record_pipeline_result` as the interpretation's
   `run_document` plus a **draft** report (`review_status: draft`, no reviewer). It needs human sign-off like any other draft.

### How an empty-variant result is recorded and rendered (investigated)

* `record_pipeline_result` stores `run_document` as JSONB and a draft `reports` row; it does not inspect variants, so zero variants
  record fine. `validate_engine_output` accepts `variants: []` with `variant_count: 0`; the negative document now carries
  `run_complete`, `input_vcf_absolute_path`, `qc_metrics` and `variants: []` so it satisfies the same contract.
* Sign-off / final rendering (`clinical/final_report.py` -> `geper/report/final_render_cli.py`) ran on such a document but **did not
  state anything about the negative** (the PDFs printed only "No variants were analyzed") and the **content hash did not cover the
  negative statement** (so it could be edited after signature). Both fixed: both PDFs and the Markdown print the headline, outcome,
  reasons, scope, the not-a-clearance statement and the limitations (`negative_result_lines`), and content-hash **version 3** now
  includes the `negative_result` block when present. Documents without that block hash exactly as before; versions 1 and 2 are
  untouched.
* A draft for a variant run carries `qc_assessment` (additive key; not hashed: it is a reviewer caveat, and the QC values
  themselves already are).

## Fail-closed behaviour

* Default `negative_result_report=False` / no CLI flag: a zero-record VCF still aborts with `PipelineError` (exit 1).
* Malformed input (no `#CHROM`, bad records, truncated gzip) raises in the parser in both modes and never becomes a negative.
* A plain VCF cannot prove the caller finished; completion must be attested (`--variant-caller-completed`, or the submission field).
* Exit codes of the CLI with `--negative-result-report`: 0 established, 4 audit document written but no negative statement
  established, 1 aborted (unchanged), 3 degraded (unchanged).

## Tests

* `geper/tests/test_qc_gating.py`: explicit-threshold concept, `evaluate_qc`, `qc_gate` (blocked / resolved / unresolved, contradiction,
  missing / not_run / error / unverified, unconfigured), reviewer flag, hash coverage, signed PDFs.
* `geper/tests/test_negative_result_reports.py`, `..._orchestrator.py`, `..._cli.py`: outcomes, `GeperPipeline.run()`, the real CLI
  exit codes. The orchestrator and CLI modules need the model stack (they run in the full venv; skipped with an explicit reason on a
  light host).
* `geper/api/tests/test_e2e_fastq_to_report.py`: through the real platform and PostgreSQL: valid negative persisted as a draft
  (retrievable over HTTP, final render states the limits); QC failed; QC unresolved (missing, not_run, error, Kim's sidecar,
  thresholds not configured); completion not attested; malformed, truncated-gzip and wrong-sample VCFs; contradicted LIMS pass for
  zero- and with-variants VCFs; variants unchanged. **Updated by the owner decision:** the earlier tests pinned "a zero-variant order is
  refused with `vcf_no_variants`" and "the platform accepts QC when LIMS passed"; they now assert the behaviour above.
* `geper/api/tests/test_variant_caller_completed_field.py`, `clinical/tests/test_zero_variant_preflight.py`,
  `bridge/tests/*`.

## Decisions still for the product / clinical owner

1. **Approve the three QC thresholds** (table above) and who owns them; set them in the deployment (`GEPER_QC_*_PASS_MIN`). Until
   then every zero-variant order is held with `vcf_no_variants` and a variant run is flagged "QC unresolved". Decide how Kim-produced
   runs should satisfy `bases_at_20x` (a producer, a different metric, or LIMS-supplied).
2. Reportable classes (`REPORTABLE_CLASSES`: P, LP, VUS) and whether a VUS-only run is "negative".
3. Whether the attestation `variant_caller_completed` from the submitter is an acceptable evidence of completeness for a LIMS
   submission, or a stronger proof (a caller log / manifest) is required. It attests the caller finished, not callability.
4. Per-region callability is not assessed; the wording of the limitations is a clinical text decision.
5. The contradiction rule (a measurement below a configured threshold blocks a LIMS `passed`) applies to the variant pathway too;
   confirm that is the intended scope.
