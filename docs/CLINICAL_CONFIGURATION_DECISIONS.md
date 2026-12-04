# Clinical configuration decision register

Purpose: list every clinical decision the backend currently has to make **by default**, what the code does today, how it fails, where a
clinical owner changes it, and what the owner must decide. **Nothing here is an approval.** No threshold, class list or policy below has
been approved by a clinical owner; the defaults are the conservative ones (fail closed: when in doubt, no negative report, no pass).
`scripts/clinical_config_status.py` prints what each decision resolves to in a given environment (`--require-configured` is a deployment
gate for D1, not an approval); `geper/tests/test_clinical_config_status.py` pins that the documented behaviours are the real ones.

| # | Decision | Current behaviour (safe default) | Fail-closed behaviour | Where it is changed | Needs clinical-owner approval |
|---|---|---|---|---|---|
| D1 | The three QC threshold values | **No value is shipped.** `GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN`, `GEPER_QC_BASES_AT_20X_PASS_MIN`, `GEPER_QC_Q30_SCORE_PASS_MIN` must each be set explicitly (finite number). The 30/90/85 constants in `geper/config.py` are display-only placeholders and never gate. | Unset/blank/partial = the metric is *unresolved*: no negative report is possible and variant runs show "QC unresolved". A non-numeric value stops the process at start-up. | environment variables (deployment) | **Yes**: the three numbers, per assay/instrument, with the validation evidence behind them. |
| D2 | Is `bases_at_20x` mandatory, or is another metric acceptable? | Mandatory, together with mean coverage and Q30: all three must be *found* and meet their configured minimum (`report/negative_result.py::QC_METRICS`, `evaluate_qc`). No alternative metric is accepted or substituted. Kim now **measures** it from the BAM (below). | A missing / `not_run` / `error` / non-finite / out-of-range metric is *not assessed* and blocks any clean negative (exit 4, `analysis_incomplete`). | code constant `QC_METRICS` (a change is a code change plus tests, deliberately not an environment switch) | **Yes**: confirm the metric, or name an acceptable alternative and its definition. |
| D3 | Does caller-completion attestation need a log/manifest? | A boolean attestation. Through the bridge it is *derived* from Kim's checkpoint (`variant_calling` in `completed_stages` **and** a non-empty `filtered_vcf_path`); Kim additionally refuses to record completion unless the caller's VCF passes structural validation for this sample (header, single sample column equal to the run sample, record syntax, contigs/positions inside the reference; `kim_pipeline/pipeline/variant_calling/vcf_validation.py`). Through the platform API the submitter's `variant_caller_completed` (strict boolean) is taken as given: **no log or manifest is required or checked**. | Absent/false = the exception stays (`vcf_no_variants`), nothing recorded; a malformed/foreign-sample caller VCF = Kim stage error, no checkpoint completion. | `bridge/combined_pipeline.py::variant_caller_completed_from_kim_checkpoint`, `geper/api/submission_worker.py` | **Yes**: is a boolean enough for the platform path, or must a signed caller log / manifest (tool, version, command, input hashes) accompany it? |
| D4 | Which variant classes are reportable; is a VUS-only run negative? | Reportable = Pathogenic, Likely Pathogenic, **Uncertain Significance** (`REPORTABLE_CLASSES`). So a VUS-only run is **not** a negative (outcome never `no_reportable_variants`); a variant with no usable class counts as reportable. | Unknown/absent class counts as reportable. | `geper/report/negative_result.py::REPORTABLE_CLASSES` | **Yes**: the list, the VUS-only rule and the wording of the report text (scope/limitations are clinical text). |
| D5 | Must a below-threshold measurement block even when LIMS says QC passed? | Yes, for both pathways: a *found* measurement below a configured threshold overrides a LIMS `passed` (`qc_failed`, no engine run, nothing recorded). A LIMS `failed` also blocks. | measurement wins over the LIMS flag | `geper/api/submission_worker.py::_clinical_preflight` | **Yes**: confirm the rule (it is the conservative choice; relaxing it is a policy change). |
| D6 | Patient-portal report-read auditing and audit volume | Staff report reads are audited (success + denied; one narrow row per read, `docs/BACKEND_GAPS_CLOSURE.md` "Report-read auditing"). Successful **patient-portal** reads are **not** audited (only the withdrawn-report notice is). `audit_log` is append-only and retention-exempt; rows are never sampled or de-duplicated. | an audit-insert failure fails the staff read (nothing is served unrecorded) | `clinical/data_access.py` (`@auditable`), partitioning would be a migration | **Yes**: whether patient reads must be audited, retention/partitioning for the resulting volume (estimate in the gaps-closure doc: ~860k rows/day at 100 reports polled every 10 s), and any redaction/retention rule. |

## What Kim now measures for D2 (technical, not a clinical choice)

`bases_at_20x` = percentage of target bases with depth >= 20, from the real BAM (`kim_pipeline/pipeline/alignment/coverage_breadth.py`;
the full definition is in `docs/QC_BRIDGE_CONTRACT.md`). Defaults that a clinical owner may want to change (they are configuration,
`alignment.coverage_breadth.{min_mapq,min_baseq,target_bed}` in Kim's config, not approved values): mapping-quality floor 20,
base-quality floor 20 (the same floors Kim's FreeBayes stage uses); target = non-N bases of every reference contig (WGS-style) unless a
target BED (capture design) is supplied. Duplicates and secondary/QC-fail/unmapped reads are never counted and read-pair overlap
counts once. The value is floored (not rounded) to 4 decimals. If the measurement cannot be made it is recorded as an error and the
metric stays unresolved: it is never inferred from mean depth or any other field.

## Mechanisms that exist so the owner can decide without code changes

* D1 thresholds: environment variables above. Verified by `geper/tests/test_qc_gating.py`, the subprocess tests and the real-component tests.
* D2 coverage definition parameters: Kim config `alignment.coverage_breadth` (above).
* `scripts/clinical_config_status.py [--require-configured]`: reports the resolved state of D1-D6; exits 1 while D1 is unset.
* D2-D6 stay code constants on purpose: each would change what a clinical report may claim, so a change should be reviewed code with tests,
  not an environment toggle that could be set by accident.

## Decisions the owner must take before any clinical use (checklist)

1. Approve the three QC thresholds (D1) with the validation evidence.
2. Confirm `bases_at_20x` as mandatory, its definition (target, MAPQ/BQ floors, duplicate handling) or name the alternative (D2).
3. Decide whether a boolean attestation suffices on the platform path or a caller log/manifest is required (D3).
4. Approve the reportable classes, the VUS-only rule and the negative-report wording (D4).
5. Confirm the "measurement beats LIMS passed" rule (D5).
6. Rule on patient-portal read auditing and the audit retention/partitioning policy (D6).

Nothing in the repository, its tests or its reports is a clinical validation.
