# Clinical, Legal/Privacy and governance approval packages (six decisions)

**Prepared 2026-11-28 by GEPER Engineering (verification sprint worker V5). Branch `c3-ps1-assembly-identity`, HEAD `903cade`, about 426 uncommitted paths in the working tree (other workers edit concurrently).**

**What this document is.** Six self-contained decision packages for the people who must decide. Each states the decision asked, who decides (by role), the
exact behaviour in the code today with `file:line` and the default, what each option would change (with output produced from the real code where it was possible
to produce it), the risks, the evidence that exists, the evidence that is MISSING, the exact rollback, the validation needed after approval, and a **blank**
sign-off block.

**What this document is not.**
* It is **not an approval** of anything and **no approval of any kind has been obtained** for any of the six items. Every sign-off block below is blank on purpose
  and must be filled only by the named role, in their own hand. Engineering does not fill them.
* It states **no legal conclusion** (no statement of what DPDP, GDPR, NABL, ISO 15189, CDSCO or any other rule requires) and **no clinical conclusion**. Where a
  repository document quotes such a rule, it is cited as that document's text, not as a finding.
* It **recommends nothing** on the clinical, legal or privacy substance. Where an earlier repository document carries a recommendation (for example the lock-mode
  comparison's section 5), the package says so and attributes it.
* It changes **no logic, no default and no flag**. `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` and `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` remain OFF.
* Examples marked **(synthetic)** use the repository's own synthetic test document or invented dates. Nothing was run against a hospital system or patient data.
  Anything marked **(emulated)** ran against a test double, not against the real service it stands for.

The approval tracker (every outstanding approval and external action, deduplicated) is in
[`APPROVAL_TRACKER.md`](APPROVAL_TRACKER.md). The operator checklist for the hospital DBA is
[`HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`](HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md).

**Update 2026-11-29 (closure mission, worker W7).** The two blocker registers extend this file and supersede its recommendation-free wording where they add an
**engineering recommendation (labelled as such)**: [`B5_LEGAL_PRIVACY_DECISION_REGISTER.md`](B5_LEGAL_PRIVACY_DECISION_REGISTER.md) (this file's items 3, 4 and 5, plus retention,
erasure versus immutability, the local unlinked path and legal holds; all AWAITING AUTHORISED REVIEW) and
[`B6_CLINICAL_DECISION_REGISTER.md`](B6_CLINICAL_DECISION_REGISTER.md) (this file's items 1, 2 and 6, plus the clinical use of unlinked runs; all AWAITING CLINICAL REVIEW). Two facts in this
file changed on 2026-11-29: the short-PDF wrapped-UUID defect described in section 2.4 (VF-13) is **fixed** (flag OFF output byte-identical, content hash unchanged; B6 item CL-2), and the
`APPROVAL_TRACKER.md` was extended (VF-xx rows and a B1-B12 column). Nothing else in this file was changed; no approval was obtained for any item.

| # | Decision | Default today | Decider (role) |
|---|---|---|---|
| 1 | PIPE-08: enable the GRCh37 dbSNP attribution rule, whose side effect moves confidence and priority scores | OFF (`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`) | Clinical owner, with the founder's authorisation |
| 2 | RPT-02: print the Platform Sample ID on the signed report | OFF (`CLINICAL_REPORT_PLATFORM_SAMPLE_ID`) | Clinical owner |
| 3 | RPT-02: the privacy-preserving patient identifier format (and the related audit-log and DOB treatment) | nothing printed; no format exists | Clinical owner AND Legal/Privacy officer (both) |
| 4 | D-07: Object Lock mode of the final-artefact store (Governance or Compliance), the erasure interaction, the legal-hold workflow | not configured; fails closed | Hospital Legal/Privacy officer, then the founder |
| 5 | D-07: staging retention duration | not configured; fails closed | Founder, from Clinical and Legal/Privacy bounds |
| 6 | Model and reference updates and clinical re-validation (change control) | integrity pins exist; no change-control or re-validation procedure exists | Quality manager with the laboratory director; founder |

---

## Evidence log (commands actually run for this document)

All on 2026-11-28 (UTC), from `/home/user/GEPER`, venv `.../scratchpad/fixmgr/venv_s4/bin/python`.

| Ref | Command / action | Result |
|---|---|---|
| E1 | `pytest geper/tests/test_pipe08_dbsnp_grch37_prev_assembly.py geper/tests/test_rpt02_platform_sample_id_on_the_final_report.py` (22:47) | **35 passed, 422 subtests passed** |
| E2 | `python docs/review/pipe08_fixtures/measure_downstream_effects.py` (offline replay of 66 recorded NCBI responses; 66 served, 0 missing, 0 unused) (22:47) | 22 queries, 21 attributed; confidence rises 5.3125 or 6.25; priority rises 0.4219 or 0.5515; 0 of 22 label or classification changes (every label is Low in this fixture set) |
| E3 | `geper/pipeline/confidence_engine.py::ConfidenceEngine.score` called twice per input set with `dbsnp_result` = `position_only` vs `matched` on synthetic inputs (script `.../verify/v5/label_cross.py`) | +6.25 in every case; **a label crossing occurs** (Low to Moderate) when the rest of the evidence puts the score inside the band (section 1.5) |
| E4 | `report.final_render_cli.render` run twice on the repository's synthetic document `tests.test_signoff._make_document()`, with and without `identity.platform_sample_id`; PDFs read with `pdftotext -layout` (script `.../verify/v5/render_both.py`) | the two renderings in section 2.4; `content_hash` identical in both |
| E5 | `pytest clinical/tests/test_stab_rpt02_platform_sample_id.py test_stab_rpt02_d02_vcf_sample.py test_stab_d07_artifact_store.py` against the scratch cluster (port 54365, `CLINICAL_TEST_DB_DISPOSABLE=1`, `CLINICAL_REQUIRE_DB=1`) | **60 passed** |
| E6 | `pytest clinical/tests/test_stab_d07_final_artifact_gate.py clinical/tests/test_closure_data10_retention_policy_range.py` (same cluster) | **59 passed** |
| E7 | `settings_from_environment(...)` with seven environments; `S3ObjectStore` driven through a recording fake client in both modes (**emulated**) | outputs in sections 4.3 and 5.3 |
| E8 | The two read-only staging-retention queries of `RPT01_D07_STAGING_RETENTION_PROPOSAL.md` section 4, run on a scratch database with all 23 migrations applied (port 54375) | both execute without error; **empty database, so they return no rows or values**; they prove the SQL is valid against the real schema, not what a hospital's numbers are |
| E9 | `pytest geper/tests/test_pipe12_*` (22:54) | **299 passed** |
| E10 | A synthetic render of the local (unlinked) path with `patient_meta` containing a fake name (script `.../verify/v5/render_named.py`) | section 3.2: the local path can still print Patient Name, Date of Birth, Gender |

Scripts and raw outputs are under `/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify/v5/` (not in the repository).

---

# Package 1. PIPE-08: GRCh37 dbSNP attribution, and its effect on confidence and priority

## 1.1 The decision asked

Whether the GRCh37 dbSNP rule (`GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`) may be switched ON in any clinical environment. The rule is built, verified on 10 rsIDs / 22
queries, default OFF and enabled nowhere. **It does not touch any ACMG criterion or classification. It does change, on GRCh37 runs, the dbSNP lines in the report,
the evidence-source lists, the LIMS columns, the confidence score (always upward, by up to 6.25 points of 100), the priority score (up to about 0.55 of 100) and, near a
threshold, the confidence label and priority category.** That score effect is a side effect that the original proposal did not list; the register entry names it as the
remaining item (`GEPER_BACKEND_MASTER_REGISTER.md`, entry PIPE-08, REMAINING).

A note on the wording of the request this package answers: PIPE-08 in the register is the dbSNP matching defect, not a splice-predictor or evidence-source-degradation
entry. The confidence/priority effect described here is what that rule does to the scores. I found **no dependency of the rule on splice predictors** (the AI/splice
category `_ai_quality`, `geper/pipeline/confidence_engine.py:320`, is untouched), and the only "degradation" interaction is the one in section 1.4 (a failed dbSNP lookup).

## 1.2 Who must decide

* **Clinical owner** (laboratory director or clinical genomics lead, as named by `GEPER_BACKEND_MASTER_REGISTER.md` PIPE-08 and
  `docs/review/PIPE08_GRCH37_DBSNP_PROPOSAL.md` section 8): review of the GRCh37 report-content and score change.
* **Founder**: authorisation to enable (`PIPE08_GRCH37_DBSNP_PROPOSAL.md` section 8).
* Change control: `VALIDATION_STUDY_DESIGN.md` EJ-17 (re-validation trigger) is **unfilled** (package 6); until it is filled the repository has no rule that says whether this
  flag counts as a change needing re-validation.

## 1.3 Exact current behaviour, with references

| What | Where | Default |
|---|---|---|
| The flag: `GRCH37_PREV_ASSEMBLY_MATCH: bool = _env_flag("GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH", False)`; evaluated **once at import** of `geper/config.py` (frozen dataclass default), so changing it needs a process restart | `geper/config.py:795-811` (class `DbSNPConfig`, field at line 811) | **OFF** |
| The rule is active only when the flag is ON **and** the run is GRCh37 (`_position_field(assembly) == "POSITION_GRCH37"`) | `geper/database/dbsnp_client.py:328-332` (`_prev_assembly_rule_active`) | inactive |
| With the rule active, a candidate matches when the SPDI alleles at the `chrpos_prev_assm` (GRCh37) position equal the query; missing or malformed `chrpos_prev_assm` or `spdi` returns "could not check" (`None`), never a guess | `dbsnp_client.py:272-305` (`_variant_match`), `:335-` (`_variant_match_grch37_prev_assembly`); `chrpos_prev_assm` is also copied into each candidate record, only when active, `:448-451` | inactive |
| The assembly reaches the client from the orchestrator | `geper/pipeline/orchestrator.py:2848-2860` (`_run_dbsnp_stage`) | n/a |
| The rsID, once attributed, feeds ClinVar (`{rsid}[rs]` union) and the 1000 Genomes SAS rsID hint | `orchestrator.py:2871-2872`, `:2972-2991` | no rsID on GRCh37 today |
| **Confidence effect.** A `matched` dbSNP result adds source "dbSNP", presence 1.0 and quality 0.6 to the Population Evidence category | `geper/pipeline/confidence_engine.py:258-310` (dbSNP branch `:295-304`) | `position_only` adds nothing |
| Category weights `POPULATION_WEIGHT` 2.5 of a total 12.0 (3.0+2.5+2.0+1.5+1.0+1.0+1.0); label thresholds Moderate 40, High 65, Very High 85 (all environment-tunable) | `geper/config.py:1999-2005`, `:2017-2019` | as listed |
| **Priority effect.** `_confidence_factor` is `weight x (confidence/100)` with `CONFIDENCE_WEIGHT` 1.5 of a total 17.0; priority thresholds Moderate 35, High 60, Critical 80 | `geper/pipeline/prioritization_engine.py:228-243`; `geper/config.py:2056`, `:2076-2078` | follows the confidence score |
| Evidence line text | `geper/pipeline/interpretation.py:161-166` | "Not catalogued in dbSNP under this exact allele ..." |
| LIMS column `dbsnp_rsid` | `geper/report/export_lims.py:614-621` | empty on GRCh37 |
| The flag does not appear in either Compose file or `.env.clinical.example` (grep returned no hit): enabling it means adding the variable to the submission worker's environment. It is not stripped from the engine subprocess (checked: `engine_environment()` keeps `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`, `geper/api/submission_worker.py:386-407`) | `docker-compose.processing.yml:41` (the shared `environment:` block has no entry) | n/a |

**The precise arithmetic of the confidence effect.** Population Evidence contribution is `weight x presence x quality`, with `presence = (number of populated sources) / 2` and
`quality` the mean of the per-source qualities (`confidence_engine.py:300-310`). Adding the matched-dbSNP source (presence part 1.0, quality part 0.6) raises the contribution by
exactly `0.3 x POPULATION_WEIGHT` = 0.75 **whatever gnomAD says** (verified algebraically for a present, absent and skipped gnomAD, and numerically in E3: +6.25 in all eight
combinations). Divided by the total weight 12.0 that is **+6.25 points of 100, before the conflict-penalty multiplier**. The priority score then rises by `1.5 x 6.25 / 17.0` = up to
**0.55** points (`CONFIDENCE_WEIGHT` / sum of the eleven priority weights). Both are always upward. The same +6.25 is **already** given today to a GRCh38 run in which the dbSNP
match succeeds, and to any run whose VCF carries an `rs` identifier in the ID column (`dbsnp_client.py:153-170`): with the flag OFF, a GRCh37 run therefore scores systematically
lower than the same evidence on GRCh38 (derived from the code; the register's measurement "GRCh38 identical with the flag on and off, 21 of 22" in
`PIPE08_GRCH37_DBSNP_PROPOSAL.md` section 10.2 is the test evidence for the GRCh38 side).

## 1.4 Degradation behaviour (what happens when the dbSNP source is unavailable)

* If the dbSNP stage raises an `ExternalAPIError`, the stage returns `{"rsid": None, "found": False, "error": ...}` (`orchestrator.py:2862-2869`). The confidence engine reads
  `match_status`, finds none, and writes "Variant not found in dbSNP (may be novel/private, or lookup was unavailable)" (`confidence_engine.py:303-304`): **an outage and a genuine
  absence score the same** (no +6.25).
* With the flag ON, the +6.25 therefore depends on NCBI being reachable at run time (E-utilities for the search; the Variation Services host `api.ncbi.nlm.nih.gov` for the extra
  `detail` call, which if it fails leaves `detail = None` but still `matched`: `dbsnp_client.py:455-463`). Two runs of the same GRCh37 VCF can differ by up to 6.25 confidence points
  depending on NCBI availability. (The other external sources, gnomAD and ClinVar, already have the same live-dependence; this adds one more.)

## 1.5 What changes under each option (measured and reproduced)

**Options.** 1A keep OFF (today). 1B enable, per environment, as reviewed. 1C enable only on stated conditions (for example only after a full-run comparison on a representative
GRCh37 case set, or only in a validation environment). 1D do not enable and ask Engineering for a different design in which dbSNP attribution does not move confidence or priority
(**new work; not authorised; no estimate exists**).

**Measured (E2, reproduced today; offline replay of 66 recorded NCBI responses through the real `DbSNPClient`, `ClinVarClient` and `InterpretationEngine`; only dbSNP and ClinVar
supplied, every other stage absent in both arms).** Selected rows of the 22 (full table: `PIPE08_GRCH37_DBSNP_PROPOSAL.md` section 10.3):

| GRCh37 query | dbSNP flag OFF -> ON | Confidence score OFF -> ON | Priority score OFF -> ON | ClinVar primary record | BP6 / ACMG |
|---|---|---|---|---|---|
| 17-7578406-C-A (TP53) | none -> rs28934578 | 10.625 -> 15.9375 | 18.314 -> 18.736 | VCV000182963 Likely pathogenic, unchanged | not_triggered; classification unchanged |
| 17-7578406-C-G (TP53) | none -> rs28934578 | 0.0 -> 6.25 | 6.176 -> 6.728 | none, unchanged | not_evaluated; unchanged |
| 11-5248232-T-G (HBB) | none -> rs334 | 6.375 -> 11.6875 | 6.859 -> 7.281 | VCV000015175 Likely benign, unchanged | triggered -> triggered |
| 1-11856378-G-C (MTHFR) | none -> rs1801133 | 0.0 -> 6.25 | 6.176 -> 6.728 | none; **3 non-matching records added to the candidate list (2 -> 5)** | not_evaluated, **rationale text differs** |
| 17-41209082-G-GG (BRCA1) | none -> none (homopolymer limit, stays unattributed) | 0.0 -> 0.0 | 6.176 -> 6.176 | none | unchanged |

Totals of E2: ClinVar result differs (beyond the extra query term) in 2 of 22; **BP6 status differs 0 of 22; ACMG classification differs 0 of 22**; evidence line changes 21 of
22; `evidence_sources` gains "dbSNP" in 21 of 22; confidence label changes 0 of 22 and priority category changes 0 of 22 **only because every other stage is absent in this
fixture set (all labels Low)**.

**A label crossing, produced with the real engine on synthetic inputs (E3, not patient data).** With ClinVar absent, gnomAD absent, and AlphaMissense, MMSplice, UniProt and
InterPro results present:

```
no dbSNP attribution (flag OFF):   confidence 35.208  label Low
dbSNP attributed     (flag ON):    confidence 41.458  label Moderate     (+6.25, crosses the 40 threshold)
```

The same inputs with gnomAD present give 37.292 Low -> 43.542 Moderate. With a single-submitter ClinVar record added (42.708 -> 48.958) there is no crossing. In general **any
variant whose confidence lies within 6.25 points below 40, 65 or 85 changes label, and any variant within about 0.55 points below a priority threshold (35, 60, 80) changes
priority category; in a case-level run a priority change can change `case_rank`** (`geper/pipeline/case_prioritization.py`). The size of that population in real GRCh37 cases is
**not measured**.

**What the report shows to a clinician (flag OFF -> ON).**

| Report element | OFF | ON |
|---|---|---|
| Interpretation evidence line | "Not catalogued in dbSNP under this exact allele (4 other rsID(s) exist at this genomic position, but do not match this allele)." | "Catalogued in dbSNP as rs113488022." |
| Markdown `### dbSNP`; Population Evidence lines in both PDFs | "dbSNP: not found" | "dbSNP: catalogued as rsN" |
| `dbsnp` block of `geper_results.json` | `rsid: null, found: false, match_status: position_only, detail: null` | `rsid` set, `found: true`, `matched`, `detail` (one extra NCBI request), new `chrpos_prev_assm` key per candidate |
| LIMS CSV/JSON `dbsnp_rsid`, `evidence_sources`, confidence and priority columns | empty / without dbSNP / lower | rsID / with dbSNP / higher |
| Indian-population frequency source (1000 Genomes SAS) | rsID resolved from coordinates on the GRCh37 Ensembl host (PIPE-17; SNVs only) | the dbSNP rsID is used as the hint, **including for indels the fallback does not resolve** (what Ensembl returns for an indel rsID was not examined; not measured) |
| Provenance | no dbSNP record on GRCh37 | `detail.dbsnp_build` recorded as `VERSION_KNOWN` (not measured; the detail call is stubbed in E2) |

A GRCh37 re-analysis after enabling is **not byte-comparable** with the original report of the same case.

## 1.6 Risks and failure modes

* A confidence label or priority category (and so case ranking) can change for a patient near a threshold: Clinical must decide whether that is acceptable and whether previously
  released GRCh37 reports need review.
* Upward-only: no case is lowered. The effect is a correction towards what GRCh38 already does, but it is still a change to a signed clinical document's content.
* Dependence on a non-contract NCBI field (`chrpos_prev_assm`); if it disappears the rule fails safe to "could not check" (documented in the proposal section 9), i.e. the scores drop back
  without any error.
* The attribution is verified on ten rsIDs only (no MNVs, no sites where GRCh37 and GRCh38 reference bases differ, no minus-strand cases beyond the ten); it proves the rule on those
  records, not that no GRCh37 variant is mis-attributed (proposal section 9).
* The 1000 Genomes indel behaviour and `dbsnp_build` provenance are unmeasured.

## 1.7 Evidence available / evidence MISSING

| Available | MISSING |
|---|---|
| 27 unit tests and 10 fixtures; 35 passed today (E1); six named mutations each fail at least one test (proposal section 10.2) | A **full-run** comparison on a representative GRCh37 case set with every stage present, so that labels and categories are real (proposal section 10.5 says it was not done) |
| Offline downstream replay, reproduced today (E2) | Frequency of cases within 6.25 confidence points of a threshold in the hospital's real GRCh37 population |
| A LIVE NCBI check at the time of the work (rs429358 and rs334 on GRCh37: no rsID with the flag off, the right rsID with it on; GRCh38 identical) | A fresh live check at enablement time (not run for this package: no network call was made) |
| The C3 protected files are untouched (`sha256sum -c` recorded as OK in the proposal, section 10.7) | A Clinical review record (none exists) |
| | A decision on whether enabling counts as a change needing re-validation (EJ-17 unfilled) |

## 1.8 Exact rollback

Unset `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` (or set it to `0`) in the **submission worker's** environment and restart the worker (the flag is read at import). No data migration is
involved. **Reports generated while the flag was ON are not regenerated and are not recalled**; a decision on those is a separate Clinical act. (`PIPE08_GRCH37_DBSNP_PROPOSAL.md`
section 10.6.)

## 1.9 Validation needed after approval

1. Add the variable to the worker service `environment:` of `docker-compose.processing.yml` (not present today) and confirm with a run that `geper_results.json` carries `match_status: matched` for a known GRCh37 test variant.
2. Re-run `python docs/review/pipe08_fixtures/measure_downstream_effects.py` in the target environment image (it must still print 0 of 22 ACMG/BP6 changes).
3. Clinical reviews a defined set of full-run GRCh37 reports side by side (flag OFF versus ON) and records which labels or categories moved.
4. Confirm the eight protected C3 files by `sha256sum -c` against the recorded hashes.

## 1.10 Sign-off (to be completed by the decider; Engineering has not filled it)

| Field | Entry |
|---|---|
| Approver role | |
| Approver name (own hand) | |
| Date | |
| Decision (1A / 1B / 1C / 1D / other) | |
| Conditions (environments, case-set review, re-analysis policy) | |
| Founder authorisation (role, date) | |

---

# Package 2. RPT-02: Platform Sample ID on the signed report

## 2.1 The decision asked

Whether the final signed report (both PDFs and the signed results JSON) may carry a **"Platform Sample ID"** row, i.e. whether `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` may be switched ON. The
founder's decision of record (`GEPER_DECISION_RECONCILIATION.md` section 10) is that the signed report carries the platform sample ID; the register keeps the switch OFF "pending Clinical
review of how it appears" (`GEPER_BACKEND_MASTER_REGISTER.md` RPT-02).

## 2.2 Who must decide

**Clinical owner** (review of how the identifier appears on a clinical document). The patient-identifier part is package 3 and also needs Legal/Privacy.

## 2.3 Exact current behaviour, with references

| What | Where | Default |
|---|---|---|
| Switch read at **each finalise** (not at import): `os.environ.get("CLINICAL_REPORT_PLATFORM_SAMPLE_ID")` in `1/true/yes/on` (case-insensitive); any other value, including empty, is OFF | `clinical/data_access.py:14796-14800` | **OFF** |
| The Compose file passes the variable through, empty by default; `.env.clinical.example` documents it | `docker-compose.clinical.yml:203`; `.env.clinical.example:59` | empty = OFF |
| With it ON, the identity block is the platform sample UUID of the interpretation's own VCF's sequencing run; if it cannot be resolved the finalise **refuses** (no render, no store write) | `clinical/data_access.py:14802-14821` (`_final_report_identity`), called at `:14893` | `{}` while OFF |
| The renderer writes it into the signed JSON as `platform_sample_id` | `geper/report/final_render_cli.py:84-87` | absent |
| Full PDF row "Platform Sample ID" beside the VCF-derived "Sample ID" | `geper/report/summary.py:1025-1026`; value set at `:2976` | absent |
| Short PDF row | `geper/report/summary_short.py:437-438`; `:789` | absent |
| It is **not** part of the content hash; the stored artefact's own SHA-256 binds what was printed | `geper/report/models.py:380` (`compute_content_hash` reads only clinical content); observed in E4 | n/a |
| D-02 (decided, enforced at submission): the VCF must have exactly one sample column and it must equal the platform sample UUID, else `vcf_multi_sample` / `vcf_sample_mismatch` and the engine does not run | `clinical/data_access.py:10844-10890` (`validate_vcf_sample_column`) | enforced |
| Already-finalised reports are unaffected (the switch only changes new finalise acts) | by construction of `finalise_report` (`:14836`) | n/a |

## 2.4 The two renderings (E4; synthetic document; PDFs read with `pdftotext -layout`)

The synthetic platform sample UUID is `7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11`.

**Full PDF, header table (page 1).**

OFF (today):
```
   Patient                                           De-identified / Research Sample
   Sample ID                                         SAMPLE01
   Run ID                                            BIJ-RUN-20260806T00000
   Genome Reference Build                            GRCh38
   Report Generated                                  2026-08-06 05:30 IST
   PDF Rendered                                      2026-11-29 04:16 IST
```
ON:
```
   Patient                                           De-identified / Research Sample
   Sample ID                                         SAMPLE01
   Platform Sample ID                                7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11
   Run ID                                            BIJ-RUN-20260806T00000
   Genome Reference Build                            GRCh38
   Report Generated                                  2026-08-06 05:30 IST
   PDF Rendered                                      2026-11-29 04:16 IST
```

**Short PDF, header block.**

OFF:
```
  Patient                       De-identified / Research Sample               Sample ID                  SAMPLE01
  Run ID                        BIJ-RUN-20260806T00000                        Reference Build            GRCh38
  Variants Reported             3                                             Report Generated           2026-08-06 05:30 IST
  PDF Rendered                  2026-11-29 04:16 IST
```
ON:
```
  Patient                       De-identified / Research Sample               Sample ID                  SAMPLE01
                                7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b
  Platform Sample ID                                                          Run ID                     BIJ-RUN-20260806T00000
                                6a11
  Reference Build               GRCh38                                        Variants Reported          3
  Report Generated              2026-08-06 05:30 IST                          PDF Rendered               2026-11-29 04:16 IST
```
**Observation for the reviewer: in the short PDF the 36-character UUID wraps onto a second line, and the table cells re-flow (the short report's fields move).** The rest of the full PDF
differs only by reflow of later pages (the diff of the extracted text shows paragraphs moving across a page boundary). Layout is renderer code; changing it is new work. **Update 2026-11-29 (W7): fixed.** The optional row now has its own full-width row in the short PDF
(`geper/report/summary_short.py::_build_identity_block`); with the flag OFF the short and full PDFs and the signed JSON are byte-identical to the pre-fix output (reportlab invariant mode, frozen
clock), the content hash is unchanged, and `geper/tests/test_vf13_short_pdf_platform_sample_id_layout.py` pins both (negative control: 2 tests fail with the fix removed). The two renderings above show the
pre-fix layout for the record; the flag stays OFF and the Clinical review of the row is still outstanding (`B6_CLINICAL_DECISION_REGISTER.md` CL-2).

**Signed JSON.** The only differing key is `platform_sample_id: "7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11"` (present ON, absent OFF). `content_hash` is
`222cebe0e5b33b74f2346fb5cd789196169d04cf111e075964349e93f91f949e` in **both** renders (version 3), so the sealed canonical hash is unchanged; the stored artefact's SHA-256 differs.

**Observation (derived from D-02, not run end to end here).** For a run that passed D-02 the VCF sample column already equals the platform UUID, so the report would show the same UUID
in "Sample ID" and in "Platform Sample ID" (possibly in a different textual form: braces, `urn:uuid:`, upper case are accepted by D-02, `SECURITY_REVIEW_2026-11-28.md` finding 10).

## 2.5 What changes under each option

* **2A keep OFF.** Nothing changes. A signed report carries no platform identifier; the report is tied to the platform record only through the VCF-derived Sample ID (which for submitted
  runs equals the platform UUID by D-02) and the run id.
* **2B enable.** Rows as in 2.4 on every newly finalised report. A new failure mode: a report whose sample cannot be resolved cannot be finalised (`ValueError`, E5 test
  `test_with_the_switch_on_a_sample_that_cannot_be_resolved_refuses_and_stores_nothing`), which would block sign-off of such a record until repaired.
* **2C enable after a layout decision** (for example the wrap in the short PDF). New renderer work; not authorised.

## 2.6 Risks and failure modes

* A new identifier on a signed clinical document changes what a clinician reads (the reason for default OFF, as for PIPE-08).
* Mixed populations: reports finalised before and after the switch differ in layout; the stored objects are immutable, so there is no in-place correction (new report version needed).
* The UUID is not a patient identifier; whether it is sufficient identification on a report is a Clinical question (the register's RPT-02 evidence line cites "ISO 15189 7.4.1.7 expects
  patient identification on a report"; that clause text was not verified, per `GEPER_CLINICAL_PLATFORM_SPEC.md:1155`'s own flag on ISO citations).

## 2.7 Evidence available / MISSING

| Available | MISSING |
|---|---|
| 5 renderer tests (`geper/tests/test_rpt02_platform_sample_id_on_the_final_report.py`, 35 passed with PIPE-08 in E1); 5 service tests and 17 D-02 tests (`clinical/tests/test_stab_rpt02_*.py`, 60 passed with the store tests in E5); negative controls recorded in the register | A Clinical review of the rendered rows |
| The two renderings above (E4) | A rendering of a real finalised report from the slim image (the image was not built by this worker; the register says it had never been built at the time of writing) |
| | A decision on the short-PDF wrap |

## 2.8 Exact rollback

Unset `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` (the Compose file reads it at `docker-compose.clinical.yml:203`) and recreate the API container. New reports are then finalised without the row.
**Reports finalised while it was ON are immutable objects in the lock store (package 4) and keep the row**; correcting one needs a new report version, a separate act.

## 2.9 Validation needed after approval

1. Finalise one synthetic report with the switch ON in the target image; read both PDFs and the JSON; confirm the row and that `content_hash` equals the one the approval sealed.
2. Confirm D-02 refusal behaviour for a multi-sample VCF and a mismatched name is unchanged.
3. Clinical reads the rendered row on the full and short PDF and records acceptance of the layout.

## 2.10 Sign-off (blank)

| Field | Entry |
|---|---|
| Approver role | |
| Approver name (own hand) | |
| Date | |
| Decision (2A / 2B / 2C / other) | |
| Conditions | |

---

# Package 3. The privacy-preserving patient identifier (format) and related identity treatment

## 3.1 The decision asked

The founder's decision of record is that the signed report carries the platform sample ID **and an approved privacy-preserving patient identifier, never the full name**, and that the
**format needs Clinical and Legal/Privacy approval** (`GEPER_DECISION_RECONCILIATION.md` row 13 and section 10). **No format has been approved and nothing is derived, guessed or printed**
(`clinical/data_access.py:14790-14794`, `CLINICAL_DEPLOYMENT.md:126-127`). The decision asked is: (a) what, if anything, identifies the patient on the signed report; (b) what identifier the
audit log may carry (new and existing rows); (c) how date of birth and initials are treated everywhere an identifier appears.

## 3.2 Who must decide

**Both** the Clinical owner and the Hospital Legal/Privacy officer (the register: "CLINICAL (identifier and de-identification contract)"; the reconciliation: "Clinical + Legal/Privacy (format)").
The data controller's own policy (the hospital) is outside this repository.

## 3.3 Exact current behaviour, with references

**What the signed (server-rendered) report prints about the patient.**
* The server renders the final PDFs with `patient_meta = {"physician": <approver's signing identity>}` only (`geper/report/final_render_cli.py:84-107`: `identity` carries at most
  `platform_sample_id`; `patient_meta` has only the physician). The patient block is therefore the safe default: **"Patient: De-identified / Research Sample"** (`geper/report/summary.py:119`,
  `_parse_patient_meta` `:350-443`); no name, date of birth or gender row is printed (`:1012`-ff, `_build_patient_header_table`). The physician appears in the AI-disclosure footer
  ("... has been reviewed by Dr ..., Reg. No. ..., <hospital>"), not as a patient-block row (observed in E4).
* The renderer's input has no field that could carry a name (test `test_the_render_input_never_carries_a_patient_name_or_any_patient_identifier`, E5).
* **The local (unlinked) path can still print a name.** `geper.review.signoff` merges the physician into an existing `geper_patient_meta.json` and renders with it
  (`geper/review/signoff.py:818-872`), and `generate_pdf` prints `Patient Name`, `Date of Birth`, `Gender` and `Referring Physician` whenever the file carries a `patient_name`. Observed on a
  **synthetic** name (E10):
  ```
    Patient Name                                    SYNTHETIC Example Name
    Date of Birth                                   1990-01-01
    Gender                                          F
    Referring Physician                             Dr Identity Check
    Sample ID                                       SAMPLE01
    Run ID                                          BIJ-RUN-20260806T00000
  ```
  That block is bound into the content hash (RPT-20, content hash version 3, `geper/report/patient_binding.py:1-60`). Legal/Privacy should know this path exists for unlinked runs; linked runs are
  rendered server-side (the register records that the typed patient-meta sidecar no longer appears on linked PDFs, `GEPER_DECISION_RECONCILIATION.md` section 7).
* The LIMS export carries the VCF-derived `sample_id` and no patient identifier (`geper/report/export_lims.py:380`, `:864`; grep for patient fields found none).

**What the platform stores and shows about patients.**
* `patients(patient_id UUID, org_id, name TEXT NOT NULL, dob DATE NOT NULL, sex, created_at, disabled)` (`clinical/schema.sql:335-345`). A table `external_identifiers(patient_id, id_type, id_value)` exists
  (`schema.sql:350-357`) but **no code reads it for a report** (`data_access.py:8201` says staff enrolment "deliberately does not consult external_identifiers").
* The patient portal returns the authenticated patient's **own** `name`, `dob`, `sex` to that patient (`clinical/portal_endpoints.py:133-148`, `:390-396`).
* **Audit log, new rows (AUTH-07, founder decision):** `patient_created` records only `sex`; the patient is named by `resource_id` (the patient UUID) (`data_access.py:4815-4821`). Patient-portal enrolment
  records `patient_id` only (DATA-14). Both audit writers also withhold the keys `dob`, `date_of_birth`, `birth_date`, `patient_name`, `patient_dob`, `patient_date_of_birth`, `full_name`, `patient_email`
  at any depth as `[withheld: patient identifier]` (`audit_details_for_write`, per `CLOSURE_SPRINT_2026-11-29.md` Appendix B, DATA-14).
* **Audit log, existing rows:** append-only by grant; **rows written before AUTH-07 may hold the patient name and date of birth, and rows before DATA-14 the portal e-mail**, and cannot be changed
  by the application. The register classes the treatment of existing rows as `MIGRATION / privacy and legal ruling` (AUTH-07 `needs_decision`). A read-only sizing tool exists,
  `clinical/audit_payload_exposure_report.py` (it counts payload-where-an-identifier-belongs rows; **whether it counts the pre-AUTH-07 name/date rows was not checked**).
* Record UUIDs appear in URL paths and therefore in access logs; `CLINICAL_DEPLOYMENT.md:1247-1255` calls them "sensitive identifiers" and says whether they count as personal data is a regulatory question.

## 3.4 Options (no choice is made here)

None of the following is implemented; the seam for any of them is `geper/report/final_render_cli.py` (the `identity` input), `geper/report/summary.py:_build_patient_header_table`, and a **new
content-hash version** ("a new hash version, never retroactive": `GEPER_DECISION_SHEET.md:37`).

| Option | What it would print | What exists in the code today to support it | Questions only the deciders can answer |
|---|---|---|---|
| 3A Print no patient identifier (status quo) | "De-identified / Research Sample" and the Sample ID (+ Platform Sample ID if package 2 is approved) | everything | Is identification by sample id sufficient for the receiving clinician and for the laboratory's accreditation? |
| 3B The platform patient UUID (`patients.patient_id`) | a UUID | the value exists | Is a UUID acceptable as an identifier on paper, when UUIDs are treated as sensitive in logs? |
| 3C A hospital identifier (for example an MRN) from `external_identifiers` | a hospital number | table exists; no reader, no vocabulary of `id_type` values | Is a hospital number a "privacy-preserving" identifier or a direct one? Who controls which `id_type`? |
| 3D Initials plus a date-of-birth element (year or full date) | for example initials and a year | `patients.name`, `patients.dob` | Do initials or any DOB element meet "privacy-preserving"? The AUTH-07 decision removed name and DOB from new audit entries, which points the other way for the log (an observation, not a ruling) |
| 3E A keyed pseudonym (a keyed hash of the patient id, key under custody) | an opaque code | none (new code and a new key-custody procedure) | Who holds the key, how it rotates, whether the hospital can re-identify |
| 3F A laboratory accession number | an order or accession number | order ids exist; no accession field was found | Whether an accession is issued by the laboratory system, not by GEPER |

For each option the deciders also fix: the printed label; whether it appears in the JSON, the full PDF, the short PDF and the LIMS export; whether the content hash binds it (RPT-20 binds the printed
patient block today); and how a change of identifier is handled (a legitimate change needs a **new report version**, no retroactive rewrite, `GEPER_DECISION_RECONCILIATION.md` section 11).

## 3.5 Risks and failure modes

* A direct identifier printed on a PDF travels with the file (email, print, upload to a LIMS); the object store keeps it for the lock period (package 4), and under Compliance mode it cannot be
  removed before the lock date.
* A printed identifier must stay equal to the platform record: the repository's own earlier defect (RPT-09) was a corrupt patient-meta file silently becoming "De-identified"; the server-side
  path removes that, the local path remains.
* Existing audit rows with names/DOB remain readable by an Auditor of the organisation until a ruling and a mechanism exist.
* The portal shows full name and DOB to the patient: that is their own record; whether it must be minimised is a Legal/Privacy question.

## 3.6 Evidence available / MISSING

| Available | MISSING |
|---|---|
| Code references above; the render of the de-identified block (E4) and of the local named block (E10) | Any approved format; any Clinical or Legal/Privacy statement |
| Tests: the render input carries no patient name (E5); AUTH-07/DATA-14 audit tests (`clinical/tests/test_closure_data14_audit_details_bounds.py`, 16) | A count of existing audit rows holding name/DOB on a hospital database (the sizing tool must be run by the hospital against its own database) |
| | A written hospital policy on identifiers on reports, and on whether UUIDs in logs count as personal data |

## 3.7 Rollback

Not applicable until something is implemented. If an identifier were later approved and built, rollback is "do not enable it"; reports already finalised keep what they printed (immutable).

## 3.8 Validation needed after approval

A new content-hash version with positive and negative tests; a render of every layout; confirmation that no patient name reaches the render input; a check that the audit log carries the approved
identifier form only; Legal/Privacy sign-off on the audit-log treatment of existing rows (and, if a mechanism is chosen, a migration with rollback and a DBA runbook entry).

## 3.9 Sign-off (blank; two roles must both sign)

| Field | Clinical owner | Legal/Privacy officer |
|---|---|---|
| Approver name (own hand) | | |
| Date | | |
| Decision (3A-3F / other; printed label; where printed) | | |
| Audit-log treatment (new rows; existing rows) | | |
| Conditions | | |

---

# Package 4. D-07: Object Lock mode, retention, legal holds and erasure

## 4.1 The decision asked

Which **Object Lock mode** (`GOVERNANCE` or `COMPLIANCE`) the final-artefact store uses, with the retention rule and the legal-hold workflow, and how the store relates to **patient-data
deletion requests**. The founder's D-07 decision (`GEPER_DECISION_RECONCILIATION.md` section 8-9) is "immutable, versioned object storage with object lock; hashes in PostgreSQL" and
explicitly **did not select the mode**; it asked that the mode not be finalised until Legal/Privacy has been heard (`RPT01_D07_LOCK_MODE_COMPARISON.md`, status line).

## 4.2 Who must decide

**Hospital Legal/Privacy officer** (the comparison's section 3 questions are theirs), then the **founder**. The hospital also designates who holds the `Legal and Privacy` role (package 4 sign-off
block) and who holds any storage bypass right.

## 4.3 Exact current behaviour, with references

| What | Where | Default |
|---|---|---|
| Final signed JSON and both PDFs are written to an S3 bucket with Object Lock, after sign-off, at finalise; PostgreSQL stores only SHA-256, size, key and version id (migration 0019) | `clinical/artifact_store.py:1-40`, `:237-340`; `clinical/data_access.py:14836-14960`; `clinical/migrations/0019_report_final_artifacts.sql` | not configured |
| Valid modes: `("GOVERNANCE", "COMPLIANCE")`; **no default**: unset mode, bucket or staging days raises `ArtifactStoreNotConfigured` | `artifact_store.py:42`, `:351-398` | **no value** |
| Configuration is by environment variables `CLINICAL_ARTIFACT_STORE=s3`, `..._S3_BUCKET`, `..._S3_PREFIX`, `..._S3_REGION`, `..._LOCK_MODE`, `..._STAGING_RETENTION_DAYS`, passed through Compose empty by default | `artifact_store.py:351-356`; `docker-compose.clinical.yml:196-201`; `.env.clinical.example:49-54` | empty |
| **Fail closed:** with nothing or something invalid configured, finalising and every release (portal, LIMS, external) are refused: HTTP 409 `final_artifact_not_ready` or 503 `final_artifact_store_unavailable` | `data_access.py:14690-14712` (`_artifact_settings`), `:15031-` (`_require_final_artifact_verified`, the release gate), `clinical/final_report.py` | refuses |
| Object written with `ObjectLockMode=<configured mode>` and `ObjectLockRetainUntilDate = finalise time + staging days` | `artifact_store.py:279-296`; `data_access.py:14928-14930` | n/a |
| At the **first release** the lock is **extended** (never shortened) to `first release + the report's own retention_days` (ruling D3: the clock starts at release) | `data_access.py:15071-15110` (`_extend_final_artifact_retention`); `artifact_store.py:314-325` | n/a |
| Retention days: 1825 (5 years) for an adult, 3650 (10 years) for a minor at collection; per-organisation override accepted between 1 and 36,500 days (DATA-10, configurable by `CLINICAL_RETENTION_POLICY_MIN_DAYS` / `_MAX_DAYS`). The defaults are "a floor the product chose ... NOT a legal finding" | `clinical/retention.py:153-161`; `data_access.py:173-174`, `:9789-9822` | 1825 / 3650 |
| **No delete and no overwrite method exists** in the store interface; credentials given to the service must carry no delete-version and no bypass-governance right | `artifact_store.py:91-110`; `docs/CLINICAL_DEPLOYMENT.md:101-103` | structural |
| Legal hold: role `Legal and Privacy` (migration 0020); place with reason, scope and optional reference; **release needs a request by one person and an authorisation by a different person**; append-only event table; a held report is never tombstoned; the hold is mirrored to the store's legal-hold flag | `data_access.py:15112-15240` (`place_legal_hold` `:15161`, `request_legal_hold_release` `:15191`, `review_legal_hold_release` `:15212`); `clinical/migrations/0020_legal_hold_workflow.sql` | no role holder assigned |
| Tombstoning (retention) is a PostgreSQL flag only; **nothing in the application ever removes an object**; content redaction of tombstoned rows is "NOT implemented here" | `clinical/retention.py:1-60` (rulings D4, D7) | n/a |
| **No scheduler runs retention**; "Records are kept indefinitely" until someone runs it | `CLINICAL_DEPLOYMENT.md:23`, `:1505` | not scheduled |
| **No patient-data erasure or anonymisation function exists** in `clinical/data_access.py` (searched: no `erase`, `anonymi*sation`, patient delete); patients can be disabled (`patients.disabled`) | grep, 2026-11-28 | none |
| Backups, WAL, replicas and dumps are not addressed by retention ("their erasure is an unresolved policy item") | `clinical/retention.py:725-737` | n/a |

**Observed (emulated, E7): both modes, through the real `S3ObjectStore` with a recording fake client.** Only `ObjectLockMode` differs; every other request is identical, and the interface refuses a
shorter retention in both modes:

```
=== mode GOVERNANCE
  put_object            Key=final/org/report/full.pdf ChecksumAlgorithm=SHA256 ObjectLockMode=GOVERNANCE ObjectLockRetainUntilDate=2026-12-28 00:00:00+00:00
  put_object_retention  VersionId=v-001 Retention={'Mode': 'GOVERNANCE', 'RetainUntilDate': 2031-12-28}
  put_object_legal_hold VersionId=v-001 LegalHold={'Status': 'ON'}
  shorten attempt -> REFUSED: retention can only be extended, never shortened
=== mode COMPLIANCE
  put_object            ... ObjectLockMode=COMPLIANCE ...
  put_object_retention  VersionId=v-001 Retention={'Mode': 'COMPLIANCE', 'RetainUntilDate': 2031-12-28}
  put_object_legal_hold VersionId=v-001 LegalHold={'Status': 'ON'}
  shorten attempt -> REFUSED: retention can only be extended, never shortened
```
This proves the request shapes the code sends. **It does not prove how any real store behaves.**

**Observed: configuration refusals (E7).**
```
nothing set                        -> None   (store not configured)
store only                         -> ArtifactStoreNotConfigured: ... needs explicit settings with no default: CLINICAL_ARTIFACT_S3_BUCKET, CLINICAL_ARTIFACT_LOCK_MODE, CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS
bad mode ("WORM")                  -> ArtifactStoreNotConfigured: CLINICAL_ARTIFACT_LOCK_MODE must be one of ('GOVERNANCE', 'COMPLIANCE')
other provider ("minio")           -> ArtifactStoreNotConfigured: ... not a supported provider; supported: 's3' only
valid ('governance'/'compliance')  -> accepted case-insensitively
```

## 4.4 The two modes, as the product's documentation states them (from `RPT01_D07_LOCK_MODE_COMPARISON.md`, citing Amazon S3 documentation read 2026-11-28; **other providers: unverified**)

| | Governance | Compliance |
|---|---|---|
| Who can delete or shorten before the date | A principal with `s3:BypassGovernanceRetention` who sends the bypass header | Nobody, including the account's root user (only closing the whole account) |
| Extend | yes | yes |
| Legal hold | independent of retention; blocks permanent deletion of that version even for a bypass holder | same |
| Effect of a wrong (too long) date | correctable only through the bypass right | not correctable |
| Early erasure obligation before the date | can be honoured by storage administrators | cannot be honoured |
| Weaker or stronger guarantee against a privileged insider | weaker | stronger |
| Hash tamper-**evidence** (PostgreSQL hash, verify on read, reconciliation) | identical | identical |

GEPER-side consequences stated in the comparison (attributed to it): the mode is recorded per stored object (`report_final_artifacts.lock_mode`), not a runtime switch; a retention policy
set shorter later does **not** shorten what is already stored; choosing Governance and later needing Compliance leaves existing objects Governance; **choosing Compliance and later needing an
erasure route is the irreversible direction**.

## 4.5 What the Hospital Legal/Privacy officer must decide (a list, not an answer)

1. **Retention versus erasure.** May a signed clinical report ever have to be erased before its retention date (a data-subject request, a court order, a mistaken record), by whom, through what
   process? (Comparison section 3 question 1: if yes, Compliance cannot serve that request.)
2. **Tamper-resistance.** Must the hospital be able to show that not even its own administrators could have altered a signed report? (Question 2: if yes, this points to Compliance.)
3. **Retention schedule.** What does the hospital's schedule require for signed reports, and may it be shorter than the product floor (1825 / 3650 days, not a legal finding)? Which numbers go
   into the per-organisation setting (`set_retention_policy`, accepted range 1 to 36,500 days unless overridden)?
4. **Interaction with patient-data deletion requests.** Because (a) no erasure or anonymisation function exists in the platform, (b) tombstoning does not touch stored objects, (c) the application
   has no delete right on the store by design, and (d) a legal hold blocks deletion even where a bypass exists, a deletion request that covers a signed report cannot be fulfilled **by the
   application** in either mode. What the hospital's written position is on: the objects (and the PostgreSQL rows that reference them: `patients`, `report_final_artifacts`, `audit_log`, whose rows
   are append-only); backups and WAL; a documented break-glass bypass procedure in Governance mode (nothing is shipped; the bypass principal, its audit and its two-person control would have to be
   designed and are not in the repository); and whether a held report's erasure request waits for the two-person hold release.
5. **Legal holds.** Who holds the `Legal and Privacy` role (granted by an Administrator through the existing role assignment); what matter reference a hold must carry; whether "a different
   authorised person reviews the release" (Engineering's reading of the founder's wording, `RPT01_D07_OBJECT_STORAGE_DESIGN.md` section 11) is the intended control; whether a hold may span a patient
   (today one hold is per report; a patient-wide hold is one hold per report with a shared reference).
6. **Which store.** Only Amazon S3 is implemented; no on-premises or other provider is supported until the contract passes against it (`artifact_store.py:20-24`).

## 4.6 What changes under each option

* **4A Governance.** Objects can be removed or shortened by a principal holding bypass rights (not the service). An erasure obligation inside the lock window can be honoured **only** through
  a procedure the hospital must write and the repository does not contain, and never while a legal hold is on. The guarantee against a privileged insider is weaker; tamper-evidence is unchanged.
* **4B Compliance.** No early removal by anyone; an erasure obligation inside the window **cannot** be honoured; a mistaken retention date on a wrong object stays. Strongest tamper-resistance.
  Irreversible for objects written.
* **4C Defer.** Leave unconfigured (today). No report can be finalised or released (fail closed), i.e. **no signed report can reach the patient portal or a LIMS** until a mode and a staging
  period are configured. This is the current state of every deployment.
* **The earlier recommendation in the repository** (`RPT01_D07_LOCK_MODE_COMPARISON.md` section 5, attributed to it; not repeated here as Engineering's recommendation): obtain the answers to
  questions 1 and 2 first; if erasure before the date can be required, Governance with tightly controlled and audited bypass is the only mode that can serve it; if not, and the insider question
  is "yes", Compliance is the stronger fit.

## 4.7 Risks and failure modes

* Wrong mode chosen: Compliance cannot be undone for objects already written; Governance leaves a bypass right that is only as strong as its control.
* A store credential with delete or bypass rights given to the service would defeat the design (`CLINICAL_DEPLOYMENT.md:101-103` forbids it; the application cannot check it).
* Never-released and orphaned artefacts (retracted before release, cancelled, failed finalise) keep patient-derived content until the staging date (package 5), and in Compliance cannot be removed earlier.
* Provider behaviour is unverified: the real S3 contract run (`scripts/run_artifact_store_contract.py`) has not been run; MinIO and on-premises behaviour is unknown.
* Backups, replicas and WAL carry the same content and are outside this mechanism.

## 4.8 Evidence available / MISSING

| Available | MISSING |
|---|---|
| 32 store tests and 36 gate tests with six negative controls; E5 and E6 re-ran them today (60 and 59 passed) | **Any real S3 bucket run**: `scripts/run_artifact_store_contract.py` not run; whether S3 accepts the SHA-256 checksum header and returns the version id as the code expects is "botocore model only" |
| Request shapes in both modes (E7, emulated) | Behaviour of Object Lock on any provider the hospital will actually use |
| The written comparison and its Legal/Privacy question list | **Legal/Privacy input of any kind** |
| Legal-hold workflow tests | A designated `Legal and Privacy` role holder and Legal/Privacy confirmation of the workflow |
| | A written break-glass bypass procedure (Governance) or a written refusal position (Compliance) |
| | A hospital retention schedule and the numbers for `set_retention_policy` |

## 4.9 Exact rollback

* **Before any object is written:** unset `CLINICAL_ARTIFACT_STORE` (or any of the mode, bucket, staging variables): the pipeline fails closed again; nothing is written or released.
* **After objects exist:** there is no rollback of an object lock. Compliance objects stay locked until their date; Governance objects until the bypass holder acts. Rolling back migrations 0019 and 0020
  drops the **reference** tables only (the DBA runbook says to `pg_dump -t report_final_artifacts -t report_legal_hold_events` first); **the objects in the store are never deleted by a rollback**.
* Changing the configured mode later affects **new** writes only (the mode is recorded per object).

## 4.10 Validation needed after approval

1. Create the bucket with **versioning and Object Lock enabled before the first sign-off**; give the service identity put, get-by-version, head, list-versions, put-object-retention and put-object-legal-hold, and **not** delete-version or bypass-governance-retention (`MIGRATION_0014_0017_DBA_RUNBOOK.md` section 7b).
2. Run `scripts/run_artifact_store_contract.py` against a **disposable** bucket in the chosen mode (not run to date).
3. Finalise and release one synthetic report; confirm the object's mode and retain-until by `head_object`, the extension at first release, a refused shortening, and a legal-hold place and (two-person) release.
4. Run `GET /review/final-artifacts/reconciliation` (Administrator or Auditor) and confirm it reports nothing missing, corrupt or short.
5. Have the credential policy reviewed by the person who will hold bypass rights (if any).

## 4.11 Sign-off (blank)

| Field | Hospital Legal/Privacy officer | Founder |
|---|---|---|
| Approver name (own hand) | | |
| Date | | |
| Decision (4A / 4B / 4C / other) | | |
| Written position on erasure requests inside the lock window | | |
| Retention schedule values | | |
| Legal-hold role holders designated; workflow confirmed (Y/N) | | |
| Store provider | | |
| Conditions | | |

---

# Package 5. D-07: staging retention duration

## 5.1 The decision asked

The value of `CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS`: the initial lock period given to a final artefact when it is written, which must cover the interval between finalise and first release, and
which also fixes how long never-released and orphaned artefacts stay locked. The founder said not to invent the number and that they will approve it
(`RPT01_D07_STAGING_RETENTION_PROPOSAL.md` status line). **No number is proposed here.**

## 5.2 Who must decide

**Founder**, choosing a value at least the **Clinical** maximum acceptable approval-to-first-release delay (plus a stated margin) and at most the **Legal/Privacy** ceiling on holding
patient-derived content that never reaches release. If the two bounds do not overlap, that conflict is the finding to escalate (proposal section 4 step 4).

## 5.3 Exact current behaviour, with references

| What | Where | Default |
|---|---|---|
| Setting: `CLINICAL_ARTIFACT_STAGING_RETENTION_DAYS`, a positive whole number of days; empty, zero, negative or non-numeric raises `ArtifactStoreNotConfigured` | `clinical/artifact_store.py:356`, `:365-398` | **none: no default anywhere** |
| Where it is configured: the API container environment (`docker-compose.clinical.yml:201`, `.env.clinical.example:54`); the process reads it through `cached_settings_from_environment` once per distinct configuration | `artifact_store.py:402-415` | empty |
| Use: `retain_until = written_at + timedelta(days=staging_days)` at finalise | `clinical/data_access.py:14928-14930` | n/a |
| At first release the lock is extended to `first release + retention_days` only if that is later than the current date; it is never shortened | `data_access.py:15071-15110` | n/a |
| Without it, finalise refuses and release is refused (fail closed) | `data_access.py:14692-14712` | refuses |

**Worked example of the rule, with invented dates (synthetic).** Finalise on 2026-12-01 with staging value `N`; first release on 2026-12-04; an adult report (`retention_days` 1825).
Lock after finalise: 2026-12-01 + N days. At release: target 2026-12-04 + 1825 days = 2031-12-03; the lock becomes max(2026-12-01 + N, 2031-12-03) (extended only when the staged date is earlier).
If the report is never released, the lock stays at 2026-12-01 + N days and nothing in the software later extends or removes it.

## 5.4 What the value controls (from the proposal, attributed)

* **Too short:** if the staging date passes before the first release, the lock lapses; if something outside the software then removes the unlocked object, the release gate refuses (fail closed) and
  the report must be re-finalised. No wrong report is ever released; the cost is delay and a re-render. (Whether S3 allows setting a new retention on a version whose lock has already lapsed was
  **not verified**.)
* **Too long:** objects that never lead to release (retracted before release, cancelled, orphans from a failed finalise) stay for that long with no retention clock of record; in Compliance mode
  they cannot be removed earlier. If Governance is chosen an over-long period is correctable through a controlled bypass, lowering the cost of erring long.
* What would change the answer: same-day release practice versus a clinical review round; automatic release; a second reviewer before release.

## 5.5 Options

5A Leave unconfigured (today: nothing finalises or releases). 5B Set a value derived by the method below. 5C Set per-environment values (a short one in a validation environment and the hospital's
derived one in production). The number itself is the founder's.

**The method (the proposal's, with the queries verified to run: E8).** (1) Clinical states the longest acceptable approval-to-first-release delay. (2) The hospital DBA runs the two read-only
queries on its own database and returns only percentiles and a count (they return no patient data):

```sql
SELECT percentile_cont(ARRAY[0.5, 0.9, 0.99, 1.0]) WITHIN GROUP (ORDER BY extract(epoch FROM (fr.first_release - r.approved_at)) / 86400.0) AS days_p50_p90_p99_max
  FROM reports r
  JOIN (SELECT report_id, org_id, MIN(released_at) AS first_release FROM release_events GROUP BY report_id, org_id) fr
    ON fr.report_id = r.id AND fr.org_id = r.org_id
 WHERE r.approved_at IS NOT NULL;
SELECT count(*) AS never_released, max(extract(epoch FROM (now() - r.approved_at)) / 86400.0) AS oldest_days
  FROM reports r
 WHERE r.state = 'approved' AND NOT EXISTS (SELECT 1 FROM release_events e WHERE e.report_id = r.id AND e.org_id = r.org_id);
```
Observed on the scratch database after all 23 migrations (empty database):
```
 days_p50_p90_p99_max
----------------------
 (null)
 never_released | oldest_days
              0 | (null)
```
(3) Legal/Privacy states how long never-released content may be held and whether a retracted or cancelled report's artefact must be removable earlier. (4) The founder chooses.

## 5.6 Risks and failure modes

As in 5.4. Additionally: a value chosen before the mode (package 4) may be wrong for it, because the cost of erring long differs between Governance and Compliance; decide package 4 first.
**Current deployments cannot release any report until this is set**, which is a release blocker for any pilot.

## 5.7 Evidence available / MISSING

| Available | MISSING |
|---|---|
| The code path and its refusals (E7); gate tests (59 passed, E6) | **The real interval between approval and first release in any hospital** (exists only in the hospital's database; the proposal says it was not guessed) |
| The two queries, valid against the real schema (E8) | Clinical's stated maximum; Legal/Privacy's ceiling |
| | Behaviour of a lapsed lock on a real provider (not verified) |

## 5.8 Exact rollback

Unset or change the variable and recreate the API container. A changed value affects **new** writes only; existing objects keep the staging date they were written with (it can be extended, never
shortened, in either mode; shortened only through a Governance bypass).

## 5.9 Validation needed after approval

Finalise a synthetic report and read back `retain_until` by `head_object`; release it and confirm the extension to `release + retention_days`; finalise a second and leave it unreleased, and confirm
its date is `finalise + N`. After the first month in use, re-run the two queries and compare with the chosen N.

## 5.10 Sign-off (blank)

| Field | Founder | Clinical (maximum delay) | Legal/Privacy (ceiling) |
|---|---|---|---|
| Name (own hand) | | | |
| Date | | | |
| Bound stated (days) | n/a | | |
| Value chosen (days) | | n/a | n/a |
| Conditions | | | |

---

# Package 6. Model and reference updates and clinical validation (change control)

## 6.1 The decision asked

What the hospital and GEPER treat as a **change** to the validated system (a model checkpoint, a reference-data source, an ACMG rule, a configuration value, an image), what re-validation each
requires, who approves it, and when. **No such procedure exists in the repository.** The only controls are integrity controls on model bytes (PIPE-12) and an unfilled expert-judgement token for
the re-validation trigger (EJ-17).

## 6.2 Who must decide

**Quality manager together with the laboratory director** for the trigger list and cadence (`VALIDATION_STUDY_DESIGN.md:1982-1996`, EJ-17 "DECIDED-BY"); the **engineering lane** advises on what is
a material change "but the decision is not theirs"; the **founder** ratifies. Who signs the validation report is EJ-18. The **clinical-expert role is recorded as unfilled** and as a hard gate
(`EXPERT_PACKAGE/CLINICAL_EXPERT_BRIEF.md` item 1: no threshold is set and no concordance result interpreted until the role is filled).

## 6.3 How a model update enters today (exact)

1. A person edits `geper/pipeline/models/checkpoint_manifest.json` (49 artifacts, 4 bundles, 2 refused as `not_yet_pinned`; counts read from the file) and, for a reference, the loader constant and the
   Dockerfile **in the same reviewed change** (`docs/MODEL_CHECKPOINT_INTEGRITY.md` section 7 "Update procedure": fetch from the authoritative source, download twice and compare, cross-check any
   published checksum, edit the manifest, wire a new loader if new, run `cd geper && python -m pytest tests/test_pipe12_*`, **get the manifest change reviewed in a commit before it is deployed**; "the manifest
   is code: do not hot-edit it on a server").
2. At run time every loader verifies the bytes on disk against the manifest before parsing and again on every reuse, **failing closed** with no bypass switch
   (`geper/pipeline/models/checkpoint_integrity.py`; per loader in `docs/MODEL_CHECKPOINT_INTEGRITY.md` section 2). Four movable references are pinned to immutable identifiers: SpliceFormer
   commit `2c225dc23794007d7fc0db6b710b5addf2330303`, RNA-FM revision `91d4a46d28d8054a7b429955e8fc0c253ba0afd6`, SPiP reference commit `cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0`, MMSplice wheel
   2.4.0 (`--require-hashes`); SPiP transcriptome files cannot be pinned by identifier (SHA-256 only) (`MODEL_CHECKPOINT_INTEGRITY.md`, "Pinned references").
3. ESM-2 and Evo 2 are **not pinned and refused**: they are unavailable until a reviewed manifest entry exists.
4. A changed or unexpected byte stream makes the model **unavailable** and the run proceeds without that model "as it does for any other failed model load" (section 5 of that document); the report then
   states the model status through the existing model-status machinery.
5. Reference **data** (ClinVar, gnomAD, dbSNP, ClinGen, UniProt, ...) is queried live and is not pinned by this manifest; the run document records code version, resolved model versions, database versions with an
   identifiability status and retrieval mode (`GEPER_CLINICAL_PLATFORM_SPEC.md` section 28, an IMPLEMENTED claim that this worker did not re-verify beyond reading `geper/pipeline/provenance.py`'s design).

## 6.4 What the current process guarantees, and does not

| Guarantee (evidence) | Does NOT guarantee |
|---|---|
| The bytes a loader uses equal the bytes GEPER hashed on the recorded date; truncation, substitution and cache alteration are refused (299 PIPE-12 tests passed today, E9; 27 mutations each caught, per the document) | **That the bytes are what the model authors published**: 0 of 49 artifacts are publisher-authenticated; 16 have an independent second channel (10 SpliceFormer checkpoints, 5 MMSplice `.h5` and `layers.py`); 33 have only a same-origin checksum (`PIPE12_AUTHENTICITY_ASSESSMENT.md` section 1). Digests are GEPER's own trust-on-first-use, "no second person has reproduced them yet" |
| A pinned reference cannot silently move (tag/branch/main replaced by commit/revision/hash) | **That the weights are good**, scientifically or clinically ("Integrity is not validation") |
| Fail closed with no bypass | That a *different* model or version gives equivalent predictions; no regression comparison is required by any code or CI job (the only workflow, `.github/workflows/pytest.yml`, has no manifest or validation gate; no `CODEOWNERS` file exists) |
| An update must pass the PIPE-12 tests and a commit review | **That the report records which manifest digest was verified**: I found no code that writes the manifest or its digests into the run document (only the opt-in `GEPER_VERIFY_MODEL_HASHES` post-hoc check, `geper/pipeline/orchestrator.py:1089`, compares a cache with its own sidecar) |
| | Third-party-port fidelity: Enformer and Borzoi are community ports; fidelity to the originals "cannot be checked" |
| | Anything about reference data or code (ACMG rules, thresholds, configuration): all are change triggers under EJ-17's own list |

## 6.5 Validation documents in the repository, and their status

| Document | What it is | State |
|---|---|---|
| `VALIDATION_BASELINE_2026-08-21.md` (tag `validation-baseline-2026-08-21`, `470a993`) | what the baseline establishes | "ESTABLISHED: reporting integrity. **NOT ESTABLISHED: analytical or clinical validation. No concordance study against ground truth. No inter-run reproducibility measurement. No external QA panel. This is absent, not partial.**" (lines 12-31). The working tree has moved on: HEAD `903cade`, about 426 uncommitted paths |
| `VALIDATION_STUDY_DESIGN.md` | study designs S1 (ACMG concordance), S2 (GIAB variant calling), S3 (external QA); acceptance-criteria structure; 25 `EXPERT-JUDGEMENT-REQUIRED` tokens, **EJ-17 (re-validation trigger and cadence, `:1982`) unfilled**, EJ-18 (signatory) unfilled, EJ-19 (which configuration is certified) unfilled | design only; no study run |
| `VALIDATION_READINESS_RUBRIC.md` | rubric; D1 Analytical and Clinical Validation, weight 30, "sits at zero across all three sub-criteria" (`:975-980`) | ratified rubric, unscored |
| `geper/GROUND_TRUTH_DATASET_AUDIT.md` | inventory of obtainable ground-truth datasets | definition work |
| `geper/REPRODUCIBILITY_PROTOCOL.md` | inter-run reproducibility protocol | "DEFINITION ONLY ... NO MEASUREMENT RUNS PERFORMED" |
| `EXPERT_PACKAGE/CLINICAL_EXPERT_BRIEF.md` | ten expert decisions, role unfilled | reconciled 2026-09-10; not re-verified |
| `GEPER_CLINICAL_PLATFORM_SPEC.md:1155` | "ISO 15189 7.3.3 and 7.6.3 a) `[UNVERIFIED-AGAINST-ISO-TEXT]` both require change control" | requirement quoted, clause text unverified |

## 6.6 The change-control gap, stated

* EJ-17's own minimum trigger list (`VALIDATION_STUDY_DESIGN.md:1982-1990`) names: a change to any ACMG rule implementation; a change to any configuration value the validation certified; a new
  or upgraded model plugin entering an evidence path; a ClinVar release advance beyond a stated interval; elapsed time. **None is implemented as a gate**, and the decision (cadence, who) is blank.
* Both default-OFF flags in this document (PIPE-08, RPT-02) are configuration changes of that kind; today nothing records that they were assessed against a validation.
* There is no versioned "validated configuration" artefact to compare a running deployment against (EJ-19 unfilled).
* There is no record linking a report to the model manifest digests that were checked when it was produced (6.4).

## 6.7 Options

6A Adopt the repository's own trigger list (EJ-17) as the change-control policy, fill EJ-17 to EJ-19, and define the re-validation scope per trigger (Quality manager/lab director). 6B Adopt a narrower
policy (for example "model weights and ACMG rules only"). 6C Defer: operate without a change-control procedure (not a position the repository's documents support: the platform spec says change control is
required, citing unverified ISO clauses). Engineering input, if asked: the technical instruments that could implement a policy are a manifest-change CI check requiring a recorded re-validation reference,
stamping the manifest hash into the run document, and a "validated configuration" snapshot; **none is built and none is authorised**.

## 6.8 Risks

* Silent drift: a manifest edit, a loader constant, a configuration default or a live reference source changes what the report says with no recorded assessment.
* Trust-on-first-use digests: an upstream compromise before GEPER's first hash would be pinned as correct.
* ESM-2 and Evo 2 would enter an evidence path only through a manifest change; the hospital's change policy must say who may approve that.

## 6.9 Evidence available / MISSING

| Available | MISSING |
|---|---|
| Integrity manifest, verifier, 299 tests (E9), authenticity assessment (0 of 49 authenticated) | Any analytical or clinical validation result (S1, S2, S3 not run) |
| The update procedure (section 7 of `MODEL_CHECKPOINT_INTEGRITY.md`) | A change-control policy; EJ-17, EJ-18, EJ-19; the clinical-expert role |
| Study designs and rubric | An independent second-person re-derivation of the digests; publisher signatures; ESM-2 and Evo 2 pins; functional-equivalence tests of the Enformer and Borzoi ports against originals; real MMSplice scoring on real data (PIPE-07 external gate) |

## 6.10 Exact rollback (of a model update)

Revert the manifest/loader/Dockerfile commit and redeploy the previous image; the previous digest set then applies. A report produced under the newer set is not recalled or regenerated automatically;
whether to re-issue it is a Clinical decision. The immutable stored artefacts keep their content.

## 6.11 Validation needed after approval of a policy

For each future change: a recorded decision per the trigger table; the PIPE-12 tests; a regression comparison on a defined truth set (S1 when it exists) with acceptance criteria set by the expert role;
a dated record of the digest set in force; Quality-manager approval before deployment.

## 6.12 Sign-off (blank)

| Field | Quality manager | Laboratory director | Founder |
|---|---|---|---|
| Name (own hand) | | | |
| Date | | | |
| Decision (6A / 6B / 6C / other) | | | |
| Trigger list and cadence adopted (EJ-17) | | | |
| Configuration certified (EJ-19) | | | |
| Validation report signatory and standing (EJ-18) | | | |
| Conditions | | | |
