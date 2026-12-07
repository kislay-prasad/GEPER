# 07 · Report Testing

**Method:** `qa/pipeline/test_qa_report.py` (report document integrity + negative-result wording, 17 tests) plus the existing report suites (`geper/tests/test_report_*`, `test_negative_result_*`, `test_rpt02_*`; `clinical/tests/test_stab_rpt01_*`, `test_stab_rpt02_*`, `test_stab_rpt07_release_verifies_integrity`).
**Verdict:** PASS for what could be executed. **Visual PDF layout and a real signed final PDF from a full run were not reviewed by a human in this cycle**; the only real-engine end-to-end gate is red for a known fixture reason (QA-BUG-005).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| REP-01 | Report generation (JSON / markdown / PDF renderer) | produced from the results document | **PASS** via existing `test_report_generated_vs_pdf_rendered`, `test_report_consistency`, `test_report_prints_recorded_values_only`, `test_stab_rpt01_final_report` |
| REP-02 | Patient and sample information correct and bound to the right patient | sample id on the final report; patient metadata hashed into content | **PASS** via `test_rpt02_platform_sample_id_on_the_final_report`, `test_stab_rpt02_platform_sample_id`, `patient_binding` tests |
| REP-03 | Variant details and evidence present | per-variant ACMG trace, evidence, references | **PASS** via `test_report_references`, `test_protein_stage_evidence_and_report` |
| REP-04 | **Negative result** report | states validated scope, QC table, reference build, version and an explicit *not-a-clearance* statement; `run_complete = true` only for the two established outcomes | **PASS** |
| REP-05 | **Incomplete analysis** (failed QC, missing QC, caller not attested, no thresholds configured, degraded run, unanalysed VCF records) | never a recordable negative (`run_complete = false`) | **PASS** (6/6) |
| REP-06 | Report download | permitted roles only; kind-specific (`full`/`short`/results); retracted reports served only through the retraction route | **PASS** — anonymous 401/403 on every `final-report/{kind}` route; wrong-role gates via existing `test_stab_rpt01_rpt04_routes` |
| REP-07 | Content integrity hash | deterministic; changes on any clinical-content change (classification, candidate classification, variant coordinate); ignores workflow-only fields (`review_status`, timestamps) | **PASS** |
| REP-08 | Wrong / missing / unknown-version hash | never verifies (fail closed) | **PASS** (5 bad values + version 99) |
| REP-09 | Report versioning | revisions chained, one chain head per report (migration `0012_report_chain_uniqueness`); presented-artefact digests verified at release | **PASS** via `test_dbp11_migration_0012_report_chain_uniqueness`, `test_stab_rpt07_release_verifies_integrity`, `report_revision_shape` |
| REP-10 | Report text must not overstate | "no variants detected" only with established QC + attested caller | **PASS** |

## Limits
* No HTTP route creates a report (reports enter through the processing worker); report-creation → approval → release was therefore verified at the data-access level (existing `test_phase_6_*`), not as one black-box HTTP journey.
* Human proof-reading of PDF output and clinical wording remains a clinical-reviewer task.
