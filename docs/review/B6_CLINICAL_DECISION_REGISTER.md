# B6. Clinical decision register (PIPE-08 impact, full-run GRCh37 comparison, Platform Sample ID, unlinked sites-only runs, model-update re-validation)

**Prepared 2026-11-29 by GEPER Engineering (closure mission, worker W7). STATUS OF EVERY ITEM BELOW: AWAITING CLINICAL REVIEW. NO APPROVAL OF ANY KIND HAS BEEN OBTAINED.**

**What this document is.** The decision package for blocker **B6** of `FINAL_RELEASE_READINESS_ASSESSMENT.md` ("Clinical decisions: PIPE-08 confidence/priority effect of the dbSNP rule (and a
full-run GRCh37 comparison), Platform Sample ID presentation, clinical use of an unlinked sites-only run, model-update re-validation policy and who approves"). For each item it gives the
data, the test results, the limitations, the options, a **recommended option clearly labelled as an engineering recommendation**, the exact rollback, a **blank approval block** and the status.
It extends items 1, 2 and 6 of [`CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`](CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md), which stay valid.

**What this document is not.**
* It is **not an approval** and records none. Every approval block is blank on purpose and must be completed only by the named role, in their own hand.
* It makes **no clinical conclusion**. The measurements say what the software does; whether a change in a confidence label, a priority category or a printed identifier is acceptable on a
  clinical document is the Clinical owner's decision.
* It changes **no ACMG/AMP criterion, threshold, classification, transcript selection or default**. `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` and `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` are OFF in
  every environment and were never set in the shared environment: every comparison below ran in a **separate scratch process** whose environment carried the variable, or not, for that process only.
* One layout fix was made (item CL-2) under the stated condition (flag OFF output byte-identical, content hash unchanged, with a test and a negative control). Nothing else in the product changed.

Labels used below: **measured** (a number produced by running the real code today), **emulated** (a test double), **replayed** (recorded real responses served offline), **live** (real network
services reached through the sandbox proxy on 2026-11-29), **derived** (read from code, not run).

| ID | Item | Default today | Decider (role) | Status |
|---|---|---|---|---|
| CL-1 | PIPE-08: enable the GRCh37 dbSNP rule; its confidence (+6.25) and priority (up to +0.55) side effect, label crossings, ACMG impact | OFF | Clinical owner, with the founder's authorisation | AWAITING CLINICAL REVIEW |
| CL-2 | Platform Sample ID presentation on the signed report (incl. the wrapped-UUID defect VF-13) | OFF | Clinical owner | AWAITING CLINICAL REVIEW |
| CL-3 | Full-run GRCh37 comparison (flag OFF versus ON) with the real engine | not previously run | (evidence for CL-1) | AWAITING CLINICAL REVIEW |
| CL-4 | Clinical use and signability of unlinked sites-only runs (the B1 conflict) and what it means for the C3 validation harness | refused by RPT-10 | Clinical owner, with the founder (B1) | AWAITING CLINICAL REVIEW |
| CL-5 | Model and reference update re-validation policy; authorised approvers | integrity pins only; no change-control procedure | Quality manager with the laboratory director; founder ratifies | AWAITING CLINICAL REVIEW |

---

## Evidence produced for this register (2026-11-29, worker W7)

Scripts and raw outputs: `/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w7/` (outside the repository). The reusable scripts are copied into
[`b6_pipe08_comparison/`](b6_pipe08_comparison/README.md) (new directory; no existing file changed).

| Ref | What was run | Result |
|---|---|---|
| W7-C1 | **Separate-process replay.** `proc_run.py` in two processes: environment without the flag (process sees `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=False`) and with `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1` (process sees `True`); the 66 recorded NCBI responses replayed through the real `DbSNPClient`, `ClinVarClient`, `InterpretationEngine`; `proc_diff.py` compares | 22 queries on 10 rsIDs: **616 per-criterion cells, 0 ACMG criterion status/strength changes; 0 of 22 classification changes**; rsID attributed 0 to 21; ClinVar primary record differs 0; candidate set differs 2 (2 to 5 records); one BP6 rationale **text** differs; confidence +5.3125 (13) or +6.25 (8), 0 (1); priority +0.4219 (13), +0.5515 (8); 0 label and 0 category changes **in this fixture set only because every other stage is absent** |
| W7-C2 | **Evidence-profile sweep.** `profile_sweep.py`: the real `ConfidenceEngine` and `PrioritizationEngine` over 1,440 synthetic evidence profiles (ClinVar 5 x gnomAD 3 x ClinGen 2 x AlphaMissense 3 x MMSplice 2 x UniProt 2 x InterPro 2 x DNA-model 2) and 5 ACMG classes, changing only dbSNP `position_only` to `matched` | confidence delta **exactly +6.25 in all 1,440**; **label crossings Low to Moderate in 332 of 1,440 (23.1%)**; no Moderate-to-High or High-to-Very-High crossing in this grid; priority category crossings **Low to Moderate in 71 of 7,200 (1.0%)**. An enumeration of the profile space, **not** a prevalence in patients |
| W7-C3 | **Live full-engine runs, tier 1** (real `GeperPipeline`, GRCh37, 22 variants, live ClinVar / dbSNP / gnomAD / Ensembl / UniProt / InterPro / ClinGen / 1000 Genomes, SpliceFormer real on CPU; no other model weights) | see CL-3 |
| W7-C4 | **Live full-engine runs, tier 2** (26 variants; as tier 1 plus the real AlphaMissense catalogue, hg19 SHA-256 equal to the pinned manifest digest, and the real HyenaDNA checkpoint) | see CL-3 |
| W7-C7 | **GRCh38 parity control**: the same 22 variants through the real engine on GRCh38 (tier-2 configuration; `W7_ASSEMBLY=GRCh38`), compared with the GRCh37 arms | CL-3.3a: GRCh37-OFF lower than GRCh38 in 21 of 22; mean gap 9.93 to 4.64 with the flag; label agreement 11 to 19 of 22 |
| W7-C8 | Incidental findings of the live runs (AlphaMissense label vocabulary; BRCA1 transcript and classification per build) | CL-3.3b (reported, not changed) |
| W7-C5 | VF-13 layout fix: flag-OFF byte-identity against the pre-fix file, 5 new tests, negative control | see CL-2 |
| W7-C6 | `approve()` on a real live-engine result whose VCF has no sample column | `SignoffError ... (sample_identity_missing). ... Nothing has been changed.` (section CL-4) |

---

# CL-1. PIPE-08: the GRCh37 dbSNP rule and its confidence and priority effect

## CL-1.1 The decision asked
Whether `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` may be switched ON in any clinical environment. The rule is built and verified on 10 rsIDs / 22 queries, default OFF, enabled nowhere (register PIPE-08;
`PIPE08_GRCH37_DBSNP_PROPOSAL.md`; package 1 of `CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`). It fixes a real defect (a GRCh37 run never attributes a dbSNP rsID because the match compared a GRCh37 query
position with GRCh38 data), and has one side effect the original proposal did not list: it moves the confidence score and, through it, the priority score.

## CL-1.2 Who decides
**Clinical owner** (laboratory director or clinical genomics lead): whether the GRCh37 report-content and score change is acceptable. **Founder**: authorisation to enable (`PIPE08_GRCH37_DBSNP_PROPOSAL.md` section 8).
Whether enabling counts as a change needing re-validation is item CL-5 (EJ-17 is unfilled).

## CL-1.3 What the flag changes (derived from the code; details in package 1.3 and proposal 10.4)
Only on a GRCh37 run with the flag ON, when a dbSNP candidate's allele strings and its GRCh37 position (`chrpos_prev_assm`) equal the query: the run gains the dbSNP rsID, the evidence line
("Catalogued in dbSNP as rsN" instead of "Not catalogued ..."), the "dbSNP" evidence source, the LIMS `dbsnp_rsid` column, one extra ClinVar `{rsid}[rs]` search (extra candidate records, never a different primary
record in the measurements), the 1000 Genomes rsID hint, and the **Population Evidence confidence category**: a matched dbSNP adds presence 1.0 and quality 0.6, a contribution rise of exactly
`0.3 x POPULATION_WEIGHT` (2.5) = 0.75 of 12.0 total weight = **+6.25 confidence points before the conflict-penalty multiplier, whatever gnomAD says**, then +1.5 x 6.25 / 17 = **up to +0.55 priority points**.
No ACMG criterion reads dbSNP (`dbsnp_result` is read once, for the `evidence_queries_completed` gate, which tests `error` only).

## CL-1.4 What was measured today (separate processes, flag OFF versus ON; the default was never changed)

### (a) Offline replay of 22 GRCh37 queries (W7-C1; replayed; confirms V5's in-process result with the real environment variable)
```
queries 22 | per-criterion cells 616 | ACMG criterion STATUS/STRENGTH differs: 0 | ACMG classification differs: 0 of 22
rsID attributed OFF->ON: 0 -> 21 | ClinVar primary record differs: 0 | ClinVar candidate set differs: 1-11856378-G-A (2->5), 1-11856378-G-C (2->5)
BP6 rationale text only differs: 1-11856378-G-C
confidence deltas: {0.0: 1, 5.3125: 13, 6.25: 8} | priority deltas: {0.0: 1, 0.4219: 13, 0.5515: 8}
confidence label changes: 0 | priority category changes: 0 (all labels 'Low' here: every stage except dbSNP and ClinVar is absent)
```
Per-variant table: `scratchpad/verify2/w7/pipe08/proc_diff_output.txt`. The one query with no change (`17-41209082-G-GG`, BRCA1 c.5266dup, a homopolymer) stays unattributed in both arms (the rule's known limit, also on GRCh38).

### (b) Which evidence profiles cross a threshold (W7-C2; the real engines; synthetic profiles)
With all categories present the +6.25 moves a variant across a label boundary whenever its score lies within 6.25 points below it. In the grid: **332 of 1,440 profiles (23.1%) cross Low to Moderate (threshold 40)**; the
profiles that cross are those with 33.75 to 39.79 points before the flag (the whole grid spans 0 to 55.2, so no High or Very High threshold is reachable in it); an example from the real engine: no ClinVar, gnomAD absent, AlphaMissense likely_pathogenic, MMSplice splice-altering, UniProt reviewed, InterPro domain,
no DNA model: **35.208 (Low) to 41.458 (Moderate)**. Priority: **71 of 7,200 (1.0%)** profile-and-ACMG-class combinations cross Low to Moderate (threshold 35; example `Likely Pathogenic` with ClinGen validity, AlphaMissense, MMSplice, UniProt,
InterPro and a DNA model: **34.467 to 35.018**). **This is the size of the problem in the profile space, not how often it happens in patients**: that frequency needs the hospital's real GRCh37 case mix (not available).

### (c) Live full-engine runs (CL-3) give the in-situ numbers: in two live full-engine configurations the flag moved **confidence by +6.25 (or +5.31 / +4.38 where a conflict penalty applied) in all 22 and 26 attributed variants, the confidence label in 2 of 22 (tier 1) and 8 of 26 (tier 2) variants, the priority score by +0.31 to +0.55, no priority category, and no ACMG criterion** (CL-3.3).

## CL-1.5 ACMG criteria: is any affected?
**No criterion is affected, by two independent measurements and by construction.** (i) 616 per-criterion cells in the replay and 728 (tier 2, 26 variants) and 616 (tier 1, 22 variants) in the live runs: no criterion's status or strength differs between the OFF and ON processes; 0
classification differences. (ii) By construction: no criterion reads the dbSNP result or the ClinVar rsID union as an input to its decision (PS1/PM5/BP6 use ClinVar's own allele-and-position gate, which the rsID search never changes: the primary record was
identical in every query measured). The measured exception is **text only**: the BP6 `not_evaluated` rationale for MTHFR `1-11856378-G-C` mentions "5 other, non-matching ClinVar-catalogued variants" instead of 2 (extra records of the same rsID that
are not eligible). **Limit:** this is a statement about the 22 + live queries and the code read, not a proof for every GRCh37 variant; a case where the rsID search finds an eligible record the positional search missed is not excluded (the positional search already
covers the +-1 window for indels).

## CL-1.6 Limitations (stated plainly)
* 10 rsIDs, 22 queries, genes with heavy ClinVar curation; one capture date (replay). The live runs add real services but a small, hand-picked set.
* Absolute confidence and priority levels in the replay are **not** those of a full run (only dbSNP and ClinVar present); only the deltas carry over.
* **Live data is not frozen**: the two live arms ran within minutes of each other, so any difference outside dbSNP, ClinVar and the 1000 Genomes stage is drift or a service error and is reported as such (CL-3).
* The dbSNP Variation Services `detail` call (`api.ncbi.nlm.nih.gov`, the `dbsnp_build` provenance) is real in the live runs and stubbed in the replay.
* Frequency of cases within 6.25 confidence points below a threshold in the hospital's real GRCh37 population: **not measured, cannot be**.
* An NCBI outage during a run silently loses the +6.25 (an outage and a genuine absence score the same): two runs of the same GRCh37 VCF can differ by 6.25 confidence points depending on NCBI's availability (derived, package 1.4).
* Upward-only: no case is lowered. It brings a GRCh37 run closer to what the same evidence already scores on GRCh38: **measured** in CL-3.3a (22 paired variants: mean confidence gap to GRCh38 9.93 points with the flag OFF, 4.64 with it ON; label agreement 11 to 19 of 22). The remaining gap is **not** dbSNP: part of it is the AlphaMissense label-vocabulary gap of CL-3.3b, which this flag does not touch.

## CL-1.7 Options
* **1A Keep OFF** (today). GRCh37 runs keep no dbSNP rsID and score lower than the same evidence on GRCh38; no report changes.
* **1B Enable, per environment, as reviewed.** GRCh37 reports gain the rows and scores of CL-1.3; a re-analysis is not byte-comparable with the original report of the same case.
* **1C Enable on stated conditions**, for example: only in a validation environment first; only after Clinical has read a side-by-side set of full-run GRCh37 reports from the hospital's own case mix; previously released GRCh37 reports reviewed or not (a separate Clinical act); recorded in the change-control log (CL-5).
* **1D Do not enable; ask Engineering for a design in which dbSNP attribution does not move confidence or priority** (new work; not authorised; no estimate).

## CL-1.8 Engineering recommendation (ENGINEERING'S; the clinical acceptability is the Clinical owner's)
Technically the rule is sound and conservative (it needs allele and position to agree; failure is "could not check", never a guess; GRCh38 and every other path are byte-unchanged; no ACMG criterion moves). The one thing that needs a clinical decision is the score and label
movement. Engineering recommends **1C**: keep it OFF in production; enable it first in a validation environment; have Clinical read a side-by-side set of full-run GRCh37 reports (flag OFF versus ON; the scripts in `b6_pipe08_comparison/` produce the table) on the hospital's own case mix, and decide
(i) whether the +6.25 on a GRCh37 run is acceptable, given it is what GRCh38 already gets, and (ii) what happens to GRCh37 reports released before the switch. Engineering does **not** recommend 1D unless Clinical finds the score movement unacceptable on principle. Engineering also recommends that Clinical read CL-3.3b **before** deciding: enabling this flag does not make GRCh37 and GRCh38 scoring equivalent, because an independent, larger build-dependent gap (AlphaMissense labels on hg19) exists and is not covered by any current approval item.

## CL-1.9 Evidence available / evidence MISSING
| Available | MISSING |
|---|---|
| 35 unit/renderer tests (V5-E1), 27 PIPE-08 tests, 10 fixtures; six mutations fail tests; this register's W7-C1 and W7-C2 | A Clinical review record |
| W7-C3/C4 live full-engine runs (CL-3) | A run with every stage present (GPU-only and unpinned parts missing: CL-3.4) |
| Offline replay reproducible by anyone from the repository | Frequency of near-threshold cases in the hospital's real GRCh37 population |
| | A decision on whether enabling needs re-validation (EJ-17, CL-5) |

## CL-1.10 Exact rollback
Unset `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` (or `0`) in the **submission worker's** environment and restart the worker (read once at import). No data migration. **Reports generated while ON are not regenerated or recalled**; that is a separate Clinical decision. Add the variable to the worker's `environment:` block of `docker-compose.processing.yml` only when approved (it is not there today; the engine subprocess keeps it).

## CL-1.11 Validation needed after approval
Confirm `match_status: matched` for a known GRCh37 test variant in the target image; re-run `docs/review/pipe08_fixtures/measure_downstream_effects.py` in the target image (0 of 22 ACMG/BP6 changes expected); Clinical reads a defined side-by-side set; confirm the eight protected C3 files by `sha256sum`.

## CL-1.12 Approval block (blank; Engineering has not filled it)
| Field | Clinical owner | Founder (authorisation to enable) |
|---|---|---|
| Name and role (own hand) | | |
| Date | | |
| Decision (1A / 1B / 1C / 1D / other) | | |
| Environments and conditions | | |
| Policy for previously released GRCh37 reports | | |
| Recorded as a change under CL-5 (Y/N, reference) | | |

---

# CL-2. Platform Sample ID presentation (RPT-02) and the wrapped-UUID defect (VF-13)

## CL-2.1 The decision asked
Whether the final signed report (both PDFs and the signed JSON) may carry a **"Platform Sample ID"** row (`CLINICAL_REPORT_PLATFORM_SAMPLE_ID`, OFF). The founder's decision of record is that the signed report carries the platform sample ID; the register keeps the switch OFF "pending Clinical review of how it appears".
The patient-identifier part (what, if anything, identifies the patient) is B5 item LP-5 and needs Legal/Privacy as well.

## CL-2.2 Who decides
**Clinical owner.**

## CL-2.3 The two renderings from the real renderer (flag OFF versus ON; synthetic document; `pdftotext -layout`)
The synthetic platform sample UUID is `7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11`. Header of the **full PDF**:

OFF (default):
```
   Patient                                           De-identified / Research Sample
   Sample ID                                         SAMPLE01
   Run ID                                            BIJ-RUN-20260806T00000
   Genome Reference Build                            GRCh38
```
ON:
```
   Patient                                           De-identified / Research Sample
   Sample ID                                         SAMPLE01
   Platform Sample ID                                7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11
   Run ID                                            BIJ-RUN-20260806T00000
   Genome Reference Build                            GRCh38
```
Header of the **short PDF**:

OFF (default):
```
  Patient                       De-identified / Research Sample               Sample ID                  SAMPLE01
  Run ID                        BIJ-RUN-20260806T00000                        Reference Build            GRCh38
  Variants Reported             3                                             Report Generated           2026-08-06 05:30 IST
  PDF Rendered                  2026-11-29 08:18 IST
```
ON, **before the fix** (the VF-13 defect: the UUID broke in the middle of the identifier and the grid re-flowed):
```
  Patient                       De-identified / Research Sample               Sample ID                  SAMPLE01
                                7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b
  Platform Sample ID                                                          Run ID                     BIJ-RUN-20260806T00000
                                6a11
```
ON, **after the fix**:
```
  Patient                       De-identified / Research Sample               Sample ID                  SAMPLE01
  Platform Sample ID            7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11
  Run ID                        BIJ-RUN-20260806T00000                        Reference Build            GRCh38
  Variants Reported             3                                             Report Generated           2026-08-06 05:30 IST
  PDF Rendered                  2026-11-29 08:18 IST
```
Signed JSON: the only differing key is `platform_sample_id`; `content_hash` is `222cebe0e5b33b74f2346fb5cd789196169d04cf111e075964349e93f91f949e` (version 3) in both renders (the identifier is not part of the content hash; the stored artefact's own SHA-256 binds what was printed).
Rendered pages: `scratchpad/verify2/w7/render_before/` and `render_after/`; image of the fixed short PDF `short_on_after-1.png`.

## CL-2.4 The layout fix (made; the one product change of this register)
* **Change:** `geper/report/summary_short.py::_build_identity_block`: the optional "Platform Sample ID" pair is marked full-width and gets its own spanned row (the other pairs keep the two-pair grid; a half-filled row before it is padded, not dropped). Without a platform sample id the code path and the table are exactly what they were.
* **Condition met (flag OFF byte-identical, content hash unchanged):** `byte_identity.py` rendered the same synthetic document with the **pre-fix** file (a saved copy of the module) and the fixed file, in reportlab's invariant mode with a frozen clock: for the OFF render the **full PDF, the short PDF and the signed JSON are byte-identical** (SHA-256 equal), and the ON render's full PDF and signed JSON are byte-identical too; only the ON short PDF differs, as intended. Content hash identical OFF and ON.
* **Tests:** `geper/tests/test_vf13_short_pdf_platform_sample_id_layout.py`, 5 tests (UUID on one line; its own full-width row beside the Sample ID row; the OFF grid exactly as before with no span and the original column widths; no platform row and equal content hash; odd/even rows before the wide row padded). With the existing `test_rpt02_platform_sample_id_on_the_final_report.py`: **10 passed**. A wider `geper/tests` selection (`-k "short or summary or rpt02 or vf13 or signoff or pdf or patient_meta or identity"`, shared venv, no torch): **1,066 passed, 1 skipped**, and only the 4 errors of the protected `test_c3_grch37_full_engine.py` (the known baseline: no torch locally).
* **Negative control:** with the `"wide"` marker removed, **2 tests fail** (UUID contiguous on one line; own row); restored by reverse replacement; the 5 tests pass again. `ruff check` clean on the touched files; `mypy` unchanged by this change (an unrelated pre-existing `signoff.py` finding belongs to another worker).

## CL-2.5 A further finding that this fix deliberately does NOT address (new, VF-13b)
For a **D-02-compliant submitted run** the VCF sample column equals the platform sample UUID, so the **VCF-derived "Sample ID" cell itself carries the 36-character UUID**. Rendered by the real renderer with `vcf_samples = ["7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11"]` (`platform_id/submitted_shape_output.txt`):
```
== OFF / short PDF header                      (the DEFAULT, flag OFF, a run of the production shape)
  Patient                       De-identified / Research Sample               Sample ID
                                                                                                         a11            <- the UUID wraps mid-identifier in the 51 mm value cell
== ON / full PDF header
   Sample ID                                         7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11
   Platform Sample ID                                7d3c1c3e-5a52-4a0e-9b0b-0d8f3f2b6a11     <- the same value twice
```
* **Short PDF, flag OFF:** the "Sample ID" UUID of a submitted run wraps mid-identifier **in default output**. The identical mechanism as VF-13 applies; the same full-width-row treatment would fix it, but it changes the **default** short-PDF output for every submitted run (content hash unchanged), which the closure rules exclude from this worker's authority. **Left as is; flagged for Clinical and the founder** (presentation-only; CL-2 options 2C).
* **Redundancy:** for a run that passed D-02, "Sample ID" and "Platform Sample ID" print the same value (D-02 compares as UUIDs and also accepts braces, `urn:uuid:` and upper case, so the two may differ only in textual form; `SECURITY_REVIEW_2026-11-28.md` finding 10). The new row therefore adds information only for forms where they differ and for local runs.

## CL-2.6 Options
* **2A Keep OFF.** Nothing changes; a signed report is tied to the platform record only through the VCF-derived Sample ID (equal to the platform UUID for submitted runs by D-02) and the run id.
* **2B Enable.** The row of CL-2.3 on every newly finalised report. New failure mode: a report whose sample cannot be resolved cannot be finalised (`ValueError`), blocking sign-off of such a record until repaired.
* **2C Enable after (or together with) a decision on the VF-13b presentation:** full-width Sample ID on the short PDF for long sample ids (a default-output change; content hash unchanged), and/or drop the redundant row when it equals the Sample ID.
* **2D Enable, and standardise the printed form** (lower-case canonical UUID) in both rows (a renderer/validation change; new work).

## CL-2.7 Engineering recommendation (ENGINEERING'S)
**2C**: before enabling, decide the Sample-ID wrap (a pure layout change, hash unchanged) so that short-PDF output is clean for production-shaped runs whether or not the row is enabled; then decide whether the Platform Sample ID row is wanted on a run where it duplicates the Sample ID (Clinical's call: the founder's
decision of record says the report carries it). The row adds no analytical risk: it is not in the content hash and changes no clinical field.

## CL-2.8 Evidence available / MISSING
| Available | MISSING |
|---|---|
| 5 renderer tests + 5 new layout tests; 5 service tests; 17 D-02 tests; 60 + 135 clinical tests (V5-E5, W7-E1 passed); real renderings (CL-2.3, CL-2.5) | A Clinical review of the rendered rows |
| Byte-identity evidence for the fix (CL-2.4) | A rendering of a real finalised report from the slim image with the S3 path (B7) |
| | A decision on VF-13b and on the redundancy |

## CL-2.9 Exact rollback
Unset `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` and recreate the API container; new reports are then finalised without the row. Reports finalised while ON are immutable objects (B5 LP-1) and keep the row (a correction needs a new report version). The layout fix can be reverted by removing the `"wide"` marker and the three small blocks it enables (the OFF path never used them).

## CL-2.10 Approval block (blank)
| Field | Clinical owner |
|---|---|
| Name and role (own hand) | |
| Date | |
| Decision (2A / 2B / 2C / 2D / other) | |
| Decision on the short-PDF Sample-ID wrap (VF-13b) | |
| Conditions | |

---

# CL-3. Full-run GRCh37 comparison with the real engine (flag OFF versus ON)

## CL-3.1 The decision asked (what this evidence is for)
CL-1 needs a comparison "with every stage present, so labels and categories are real". This section records the strongest comparison this sandbox could run, what it shows, and exactly what was missing.

## CL-3.2 What was run
`live_run.py` (in `b6_pipe08_comparison/`) drives the **real** `geper.pipeline.orchestrator.GeperPipeline` (the class `main.py` constructs) on a GRCh37 VCF, with `assembly="GRCh37"`, `ai_only=True` (BLAST off), in a **temporary virtual environment under `/tmp`** (CPU torch 2.7.1,
transformers 4.56.2, the repository's pinned requirements subset; removed afterwards), **live network** for ClinVar, dbSNP (E-utilities and Variation Services), gnomAD, Ensembl (both builds), UniProt, InterPro, ClinGen (local dataset), 1000 Genomes via Ensembl, with SpliceFormer's real
pinned checkpoint downloaded, integrity-verified and run on CPU. The PIPE-08 flag is whatever the **process environment** says: arm OFF with the variable unset, arm ON with `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1`; the script never sets or patches it.
Variants: the 22 GRCh37 queries of the PIPE-08 fixtures (tier 1), and the same 22 plus the four GRCh37 BRCA1 variants of the protected C3 capture, `17-41276044-A-T`, `17-41276043-C-T`, `17-41276043-C-G`, `17-41276044-A-G` (tier 2; the capture was only read; the harness stubs dbSNP, so it never exercised this rule). The engine left-aligns indels, so three of the 22 appear in their normalised form (for example `17-41209082-G-GG` as `17-41209079-T-TG`).
`fullrun_diff.py` compares the two `geper_results.json` per variant: rsID, every ACMG criterion (status, strength, rationale), classification, confidence score and label, priority score, category and rank, evidence sources, and every other stage output (timestamps scrubbed) to separate the flag effect from live-data drift.

## CL-3.3 Results
Raw comparison outputs: `b6_pipe08_comparison/outputs/tier1_live_fullrun_diff_output.txt` and `tier2_live_fullrun_diff_output.txt` (per-variant tables). Date of the runs: 2026-11-29 02:57 to 03:52 UTC (tier 1 about 02:57-03:11, tier 2 03:10-03:25, GRCh38 control 03:35-03:52); code version `903cade77dd67eace49a7312b5221d84c4715025+dirty` (the uncommitted working tree); every run finished `run_status: complete`.

| | Tier 1: no AlphaMissense, no HyenaDNA (SpliceFormer real) | Tier 2: + real AlphaMissense catalogue (22 of 26 results: 17 pathogenic, 5 benign, 4 not eligible) and real HyenaDNA (26 of 26) |
|---|---|---|
| Variants compared (flag OFF process vs flag ON process) | 22 | 26 |
| rsID attributed OFF to ON | 0 to 22 | 0 to 26 |
| Per-criterion cells compared | 616 | 728 |
| **ACMG criterion status or strength differs** | **0** | **0** |
| ACMG classification differs; `interpretation_outcome` differs | 0 of 22; 0 | 0 of 26; 0 |
| Criterion rationale **text** only differs | 1 (BP6 of MTHFR `1-11856378-G-C`: "5 other records" instead of 2) | 1 (the same) |
| ClinVar primary record differs | 0 | 0 |
| ClinVar candidate set differs | 2 (MTHFR; 2 to 5 records) | 2 (the same) |
| Confidence delta (points of 100) | +6.25 in 17, +5.3125 in 4, +4.375 in 1 | +6.25 in 18, +5.3125 in 7, +4.375 in 1 |
| Priority delta | +0.5515 (17), +0.4219 (4), +0.3088 (1) | +0.5515 (18), +0.4219 (7), +0.3088 (1) |
| **Confidence label changes** | **2 of 22, both Low to Moderate** (`7-140453136-A-G` BRAF 34.375 to 40.625; `11-5248232-T-A` HBB 37.625 to 42.000) | **8 of 26: 7 Moderate to High** (`1-11856378-G-A` 60.625 to 66.875; `12-25398284-C-A/-C-T/-C-G` and `17-7577121-G-A/-G-T` 58.750 to 65.000; `17-7578406-C-T` 60.625 to 66.875) **and 1 Low to Moderate** (`19-45411941-T-C` 36.656 to 41.969) |
| Label distribution OFF to ON | Moderate 19, Low 3 to Moderate 21, Low 1 | Moderate 24, Low 2 to High 7, Moderate 18, Low 1 |
| Priority category changes; case-rank changes | 0; none (a single run assigns no case rank, `priority_rank` is null) | 0; none |
| "dbSNP" added to `evidence_sources` | 22 | 26 |
| Stage outputs that differ OFF vs ON (timings scrubbed) | ClinVar (the added `rsN[rs]` query term; 22) and the 1000 Genomes SAS stage (4 indels) | the same |
| Run-level provenance | dbSNP `not_consulted` (OFF) to `version_known`, "dbSNP build 157" (ON) | the same |

Reading the table (facts; the acceptability is Clinical's):
* **The +6.25 is universal and the label movement is not**: it depends on where the rest of the evidence puts the score. The same BRAF variant `7-140453136-A-G` crosses Low to Moderate in tier 1 (34.375 to 40.625) and does **not** cross in tier 2 (33.469 to 38.781), because the extra real evidence moved its base score. A fuller (GPU) run would move more variants, in either direction relative to a threshold.
* In tier 2 the crossings are **Moderate to High at the 65 threshold, for well-curated variants in TP53, KRAS and MTHFR** (the MTHFR variant is classified Benign: the label is about evidence completeness, not pathogenicity): each lands at or just above 65.0 after the flag (58.75 to 65.0 is exactly the +6.25).
* **1000 Genomes SAS stage, measured** (it was "not measured" in package 1): with the flag ON the dbSNP rsID is used as the hint for 4 indels the Ensembl fallback does not resolve (`17-41209079-T-TG`, `7-117199644-ATCT-A`, `7-117199644-A-ATCT`, `13-32914437-GT-G`); in all 4 the stage then reports "rsID rsN resolved but has no 1000 Genomes SAS/sub-population allele frequency recorded": **no new frequency was delivered, only a different reason text**.
* **dbSNP provenance** (also "not measured" before): with the flag ON the run records the dbSNP build in `provenance` ("dbSNP build 157", `version_known`) and the per-variant `detail.dbsnp_build` (for example `136` for the record of `rs76171189`); with the flag OFF dbSNP is recorded as `not_consulted` on GRCh37.
* **Multiple rsIDs for one allele** (new, from the live BRCA1 insertion): for the left-aligned `17-41209079-T-TG` dbSNP returned **six allele-matching rsIDs** (`rs80357906`, `rs76171189`, `rs431825413`, `rs397507246`, `rs397507247`, `rs1217805587`: merged or duplicate records with identical SPDI). The code prints **the lowest-numbered rsID** (`_select_primary`, a documented convention), here `rs76171189`, not the commonly cited `rs80357906`; the replay of the right-aligned fixture representation left this variant unattributed. Printing a different but equivalent rsID is a content point for Clinical (and the reason `matched_records` lists all six).
* Everything else the engine produced (gnomAD, UniProt, InterPro, ClinGen, AlphaMissense, SpliceFormer, HyenaDNA, transcript and conservation stages) was **identical between the two arms** once timings were scrubbed: no live-data drift between the arms was observed.


### CL-3.3a GRCh38 parity control: is the flag's effect "what GRCh38 already gets"?
`parity_diff.py` compares the tier-2 GRCh37 arms with a **GRCh38 run of the same 22 variants** (the GRCh38 coordinates of the same ten rsIDs from `captured_records.json`; same engine configuration; the flag is irrelevant on GRCh38). Variants are paired by (rsID, variant type, alt allele): 22 of 22 paired
(the four extra C3 BRCA1 variants have no GRCh38 counterpart in the capture). Raw output: `b6_pipe08_comparison/outputs/tier2_grch38_parity_output.txt`.
```
confidence, GRCh37-OFF lower than GRCh38 in 21 of 22; GRCh37-ON lower than GRCh38 in 18, higher in 1, equal in 3
mean |GRCh37 minus GRCh38| in confidence points: OFF 9.93  ->  ON 4.64
confidence LABEL agrees with GRCh38: OFF 11 of 22  ->  ON 19 of 22
ACMG classification GRCh37 == GRCh38: 21 of 22 (the exception is not the flag: CL-3.3b)
```
**What this shows (measured):** with the flag OFF a GRCh37 run scores **systematically lower** than the same variant on GRCh38 (the earlier statement in package 1 was derived from the code; it is now measured), and the flag closes about half of the gap. For TP53 `rs28934578` C>T the Population Evidence category is **identical** to GRCh38 with the flag ON (2.0 of 12) and was 0.75 lower with it OFF.
**The remaining gap is not dbSNP.** For the same TP53 variant the other 5.0 points come from the **AI Evidence category**: GRCh37 0.4 against GRCh38 1.0, because of the finding below.

### CL-3.3b Two incidental findings of the same runs (outside PIPE-08; REPORTED, NOT CHANGED: each would alter clinical interpretation or scoring, which this mission may not do)
1. **AlphaMissense class vocabulary differs by build and the code knows only the GRCh38 one.** The AlphaMissense catalogues label classes `likely_benign` / `ambiguous` / `likely_pathogenic` on **hg38** but `benign` / `ambiguous` / `pathogenic` on **hg19** (read from the first 3,000,000 rows of each downloaded file, whose SHA-256 equals the pinned digest:
   hg19 983,900 `pathogenic`, 1,681,007 `benign`, 335,089 `ambiguous`; hg38 982,358 `likely_pathogenic`, 1,681,040 `likely_benign`, 336,598 `ambiguous`). GEPER passes the label through unchanged (`models/alphamissense.py`) and **tests only the hg38 strings**: `pipeline/acmg_rules.py` (`_pp3_bp4`: `am_class == "likely_pathogenic"` / `"likely_benign"`, about lines 2186-2188; the PP3-reason helper, about 3012-3024),
   `pipeline/interpretation.py` (about 231-234) and `pipeline/confidence_engine.py` (`_ai_quality`: quality 1.0 only for the two `likely_*` strings, otherwise 0.4). Consequence on **GRCh37 (derived from the code and shown in the data)**: an AlphaMissense `pathogenic`/`benign` call is **not recognised as evidence for PP3/BP4** and scores AI quality 0.4 instead of 1.0
   (TP53 c.524G>A: `am_pathogenicity` 0.9857 is `likely_pathogenic` on hg38 and `pathogenic` on hg19; AI Evidence 1.0 versus 0.4; confidence 71.875 versus 66.875 with the flag ON). How many GRCh37 PP3/BP4 outcomes this changes was **not diagnosed** (PP3 differs between the builds in 1 of 22 pairs and BP4 in 1 of 22, but those pairs also differ in other build-dependent inputs; no attribution is claimed).
   **This is a pre-existing, build-dependent gap in what GRCh37 reports count as evidence, larger than the PIPE-08 effect, and it is independent of the flag.** Fixing it would change ACMG criterion outcomes on GRCh37, so it is a Clinical decision (tracker C-18), after which engineering can map the labels (tracker E-11). The register has no entry for it.
2. **The same variant gets a different transcript and a different classification on the two builds.** BRCA1 c.5266dup (the left-aligned insertion, `rs80357906` family): GRCh37 selected `ENST00000471181` (hgvs_c `c.5330delinsCA`), triggered PVS1 and PM1 and classified **Pathogenic**; GRCh38 selected `ENST00000357654` (`c.5267delinsCA`), triggered PM1 and PM2 and classified **Uncertain significance**; ClinVar's primary record is `VCV000017677` Pathogenic on both (PP5 is never evaluated).
   Transcript selection is outside this mission's authority and was not touched; it is reported as an observation for Clinical (tracker C-19) and for the lead.

## CL-3.4 What is missing for a truly full run (exact prerequisites)
| Missing | Why it matters here | What is needed |
|---|---|---|
| A GPU | Evo 2 has no practical CPU path (`no CUDA GPU detected`); Enformer and Borzoi are large | a CUDA GPU host |
| Evo 2 weights (13 GB), RNA-FM weights (2.1 GB), ESM-2 weights (2.6 GB), Enformer (1.0 GB) and Borzoi (0.74 GB) | feed the AI-consensus, sequence-context and structural categories of the confidence score | download exceeds this sandbox's 4 GB budget in total; `GEPER_AUTO_INSTALL=1` or a pre-built image with the pinned manifest |
| MMSplice (TensorFlow, the `mmsplice` package, a GRCh37 reference FASTA about 3 GB and a GTF) | feeds the splicing part of the AI category and PP3/BP4 | TensorFlow CPU or GPU, the reference files |
| `enformer-pytorch`, `borzoi-pytorch`, `rna-fm`, `evo2` packages | their plugins are skipped without them | the repository's own Docker image (`Dockerfile`) |
| SpliceBERT is disabled by default (`ENABLE_SPLICEBERT`) | not part of the default evidence path | none unless Clinical wants it |
| The hospital's own GRCh37 case mix | the frequency of near-threshold cases | cases from the hospital (not available here) |

**Exact commands for someone who has the hardware** (same two arms, real weights; replace the VCF with the case set; run each in its own process; compare with `fullrun_diff.py`):
```
# arm OFF (default) and arm ON, each a separate process / container; never set the variable in a shared environment
cd geper
python main.py --vcf cases_grch37.vcf --assembly GRCh37 --ai-only --output-dir out_off  --no-profiling
GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH=1 \
python main.py --vcf cases_grch37.vcf --assembly GRCh37 --ai-only --output-dir out_on   --no-profiling
python ../docs/review/b6_pipe08_comparison/fullrun_diff.py out_off out_on     # expects out_*/run/geper_results.json; with main.py use --output-dir <dir>/run
```
(`main.py --output-dir X` writes `X/geper_results.json`; `fullrun_diff.py` reads `<dir>/run/geper_results.json`, so either pass `--output-dir out_off/run` or adjust the path.) For AlphaMissense download `AlphaMissense_hg19.tsv.gz` (622,293,310 bytes, SHA-256
`4404a16553e3c878d671b35b1fbd6a7ceb39a9adb2e779e34c22a0d57f366569`, the pinned digest), `tabix -s 1 -b 2 -e 2 -f -S 3` it, and set `GEPER_ALPHAMISSENSE_HG19_LOCAL` to it.

## CL-3.5 Limitations
Live services answer today's data (ClinVar, gnomAD and UniProt change over time); a tiny, hand-picked variant set; the models listed in CL-3.4 absent, so confidence levels are lower than a fully equipped run's (the **+6.25 delta does not depend on them**, the **label crossing does**); the two arms ran minutes apart (drift is reported, not hidden);
the NCBI contact e-mail setting was the placeholder default (the pipeline warns; set `GEPER_NCBI_EMAIL` to a monitored address in production, tracker V-05).

## CL-3.6 Rollback
Nothing was changed in the repository except the files named in CL-2.4 and the new directory `b6_pipe08_comparison/`; the temporary virtual environment, the downloaded AlphaMissense file and the run directories are deleted when this register is finalised.

## CL-3.7 Approval block (blank; evidence only)
| Field | Clinical owner |
|---|---|
| Reviewed (Y/N); name and role (own hand); date | |
| Is the comparison sufficient for CL-1? If not, what further set is required | | 

---

# CL-4. Clinical use and signability of unlinked sites-only runs (the B1 conflict)

## CL-4.1 The decision asked, and why it is Clinical's as well as the founder's
The RPT-10 gate (`geper/review/signoff.py::structural_completeness_problems`, enforced by `approve()` before any write; no bypass) refuses to sign a run that is not a complete engine result, including a run **with no sample identity** (`vcf_samples` not a non-empty list of non-empty strings; code `sample_identity_missing`).
A **sites-only VCF** (no FORMAT/sample columns) is exactly such a run. The protected C3 full-engine driver (`geper/tests/c3_grch37_full_engine_driver.py`, which cannot be edited) writes a sites-only VCF and then calls the production `signoff.approve(...)`; with real dependencies that step raises
`SignoffError: sample_identity_missing`, the 17 protected C3 tests error and the CI job `geper` cannot be green (VF-05, blocker B1). The founder's instruction ("apply Option A as previously recorded") has **no recorded Option A** in the register, the reconciliation, the decision sheet or the transcript, so nobody may invent its meaning; worker W2 prepares the decision-independent material
(`B1_RPT10_DECISION_PACKAGE.md`, present: the exact failing path in 7 steps, six options OPT-1a, 1b, 2a, 2b, 3a, 3b that map to this register's CU-A to CU-D as OPT-1a = CU-A, OPT-1b and OPT-2a = CU-B, OPT-2b = CU-C, OPT-3a/3b = CU-D, and 14 characterisation tests in `geper/tests/test_b1_rpt10_gate_characterisation.py`; its engineering recommendation agrees with CL-4.4). **The clinical question inside it is: may an unlinked run with no sample identity ever be signed, and if so as what?**

## CL-4.2 What it means technically (measured today)
* **Real evidence (W7-C6).** A live engine run (GRCh37, 2 variants) on a sites-only VCF produced a result with `vcf_samples = []`, `run_complete = true`, `assembly = GRCh37`; `structural_completeness_problems` returns `['sample_identity_missing']` and `approve()` raises `SignoffError: This run cannot be signed off: it is not a complete engine result (sample_identity_missing). ... Nothing has been changed.` The run directory is untouched (draft Markdown and two draft PDFs only).
* **Linked runs cannot hit it.** Under D-02 (enforced at submission) a submitted run's VCF has exactly one sample column equal to the platform sample UUID, so a linked, server-rendered run always has a sample identity; the sites-only case exists only for **local, unlinked** runs (the C3 harness, a lab running the engine by hand).
* **What a draft from such a run looks like.** The unsigned draft PDFs print a "Sample ID" derived from the file name, with the DRAFT banner (the register's RPT-10 probe: `Sample: signoff_test ... Reference build: not specified ... This run did not complete`).
* **What the C3 harness validates.** C3 validates GRCh37 PS1/PM5 assembly identity on four BRCA1 variants through the full engine over **replayed** ClinVar/Ensembl responses with dbSNP stubbed "not found" and the AI weights stubbed out; it uses `approve()` only to produce the signed document and PDFs it then checks. It does **not** test sign-off of a clinical report; the identity-less VCF is a harness convenience, not a clinical case. The harness is also **no evidence for PIPE-08** (it stubs dbSNP).
* **Consequence for the harness today.** With real torch the harness's sign step is refused by a gate whose purpose (never sign a run with no sample identity) is a patient-safety rule; the two cannot both hold unless the gate, the driver, or the harness's input changes. Which of them changes is the founder's decision (the protected files are involved), informed by this section.

## CL-4.3 Options (summarised for Clinical; the decision mechanics are W2's package and the founder's)
* **CU-A Never sign a run without a sample identity (the gate as built).** Clinically the safest reading; the harness must then supply a sample identity (a protected-file change) or stop at the draft.
* **CU-B Sign an identity-less run only as a labelled non-clinical document** (for example a "VALIDATION ONLY -- no sample identity -- not for clinical use" banner on both PDFs and a marker in the signed JSON, bound into the content hash under a new version). New renderer and gate behaviour; Clinical owns the wording and the rule that such a document can never be released to a patient or LIMS.
* **CU-C Allow an identity-less sign-off only in a declared validation mode that cannot be reached from the clinical service** (a separate entry point or flag that the clinical worker never passes). New code, new risk surface: a bypass of a patient-safety gate; needs the security reviewer.
* **CU-D Keep the gate and change the harness's synthetic VCF to carry a sample column** (needs a change to a protected driver or a new, non-protected harness; the protected C3 files stay as the historical record).

## CL-4.4 Engineering recommendation (ENGINEERING'S)
**CU-A for any clinical-use path, without exception**: a signed clinical report with no sample identity is the failure the gate exists to prevent, and no clinical case requires it (every submitted run has one). The harness conflict is then a **test-infrastructure** question (CU-D or a non-protected successor harness) and belongs to the founder under B1. Engineering recommends **against CU-C**
because it creates a switchable path around a patient-safety gate; if Clinical wants identity-less validation documents at all, CU-B (visibly non-clinical and unreleasable) is the narrower mechanism. Engineering does not decide what "Option A" meant.

## CL-4.5 Evidence available / MISSING
| Available | MISSING |
|---|---|
| Gate code and 14 removal-case tests (`geper/tests/test_rpt_c_signoff_integrity.py`); live demonstration W7-C6; the protected driver text (read-only) | The founder's definition of "Option A" (nothing recorded) |
| D-02 enforcement tests (17) showing linked runs always carry a sample identity | A Clinical statement on whether any identity-less signed document is acceptable and under what label |
| | A green `geper` CI job with real dependencies (blocked by this, VF-05) |

## CL-4.6 Rollback
Not applicable (no change was made). Any option that relaxes the gate would be reverted by restoring it; nothing signed under a relaxed gate is recalled automatically (immutable).

## CL-4.7 Approval block (blank)
| Field | Clinical owner | Founder (B1) |
|---|---|---|
| Name and role (own hand) | | |
| Date | | |
| Decision (CU-A / CU-B / CU-C / CU-D / other) | | |
| Wording and release rule for any non-clinical signed document | | n/a |
| Meaning of "Option A" for the RPT-10 gate (founder's own words) | n/a | |

---

# CL-5. Model and reference updates: re-validation policy and authorised approvers

## CL-5.1 The decision asked
What the hospital and GEPER treat as a **change** to the validated system (a model checkpoint, a reference-data source, an ACMG rule, a configuration value, an image, a default-OFF flag), what re-validation each requires, who approves, and when. **No such procedure exists in the repository.** The only controls are integrity controls on model bytes (PIPE-12) and an unfilled expert-judgement token for the re-validation trigger (EJ-17, `VALIDATION_STUDY_DESIGN.md`).

## CL-5.2 Who decides
**Quality manager together with the laboratory director** (EJ-17 "DECIDED-BY"); the engineering lane advises on what is a material change "but the decision is not theirs"; the **founder** ratifies. EJ-18 (who signs a validation report) and EJ-19 (which configuration is certified) are unfilled. The **clinical-expert role is unfilled and a hard gate**
(`EXPERT_PACKAGE/CLINICAL_EXPERT_BRIEF.md` item 1). Roles only; no person is named here.

## CL-5.3 What a model or reference update touches (read from the code today)
| Change | What it touches | Reaches a clinical document? |
|---|---|---|
| **Model weights** (any pin in `geper/pipeline/models/checkpoint_manifest.json`; a loader; the Dockerfile) | The AI-evidence stages (AlphaMissense catalogue, MMSplice, SpliceFormer, SpliceBERT, HyenaDNA, Evo 2, RNA-FM, ESM-2, Enformer, Borzoi). **PP3/BP4 read the AlphaMissense, MMSplice, SpliceFormer and SpliceBERT outputs** (`pipeline/acmg_rules.py::_pp3_bp4`), so a model change **can change an ACMG criterion and a classification**, not only the confidence and priority scores | Yes: classification, criteria, confidence, priority, evidence text |
| **Reference data, live and unpinned** (ClinVar, gnomAD, dbSNP, UniProt, InterPro, ClinGen, HPO, Orphanet, 1000 Genomes) | PS1/PM5/BP6 (ClinVar), BA1/BS1/PM2 (gnomAD), PP4 (HPO), the confidence categories; **a service can change its answer between two runs of the same VCF** | Yes; recorded as a version and retrieval time in the run document's `provenance` list, but not pinned |
| **ACMG rule implementation, thresholds, point system** | Everything classified | Yes |
| **Configuration values the validation certifies** (confidence thresholds 40/65/85, priority 35/60/80, category weights, population thresholds, environment-tunable) | Labels, categories, rank | Yes |
| **A default-OFF flag switched ON** (PIPE-08, RPT-02) | CL-1 / CL-2 | Yes |
| **Image or dependency stack** (Python, torch, transformers, tabix, reportlab) | Numerical results of model inference; PDF rendering | Possibly |
| **Report templates and layout, content-hash version** | What a clinician reads; not the analysis | Yes (presentation) |

What a report records today about the versions in force (read from the real live run documents of 2026-11-29): `code_version` (git commit plus `+dirty` when uncommitted), `run_fingerprint` (VCF SHA-256, assembly, samples), `model_checkpoints` (identifier, status, resolved version, loaded artefact per model), a `provenance` list per source (status, version, retrieval time) and, **new since worker W4's change of the same day**, a top-level `artifact_integrity` block: the SHA-256 and size of the checkpoint manifest (`checkpoint_manifest.json`, 62 artefacts, 4 bundles, 0 not yet pinned at that time) and one record per artefact the process verified (id, SHA-256, size, time, evidence class). In the tier-2 live run of CL-3 it listed 4 verified artefacts (the AlphaMissense catalogue, the two HyenaDNA files, a SpliceFormer checkpoint); an artefact supplied through a `*_LOCAL` override is outside the pin by design and is not listed. The block is **not** part of the content hash (hash versions 1 to 3 are unchanged; W4 tested it) and is **not** a validated-configuration identifier (EJ-19): nothing yet says which configuration the validation certified.

## CL-5.4 What the current process guarantees, and does not
| Guarantee | Does NOT guarantee |
|---|---|
| The bytes a loader uses equal the bytes GEPER hashed on the recorded date; every loader refuses a mismatch before parsing (299 PIPE-12 tests; tamper tests on real checkpoints, `PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md`) | That the bytes are what the model authors published (no artefact is publisher-authenticated; `PIPE12_AUTHENTICITY_ASSESSMENT.md`); that the weights are good ("integrity is not validation") |
| A pinned reference cannot silently move (commit/revision/hash) | That a **different** model or version gives equivalent predictions: no regression comparison is required by any code or CI job (the only workflow has no manifest or validation gate; no `CODEOWNERS`) |
| An update must pass the PIPE-12 tests and be reviewed in a commit before deployment (`MODEL_CHECKPOINT_INTEGRITY.md` section 7); a run document now records the manifest digest and the artefacts verified in that process (`artifact_integrity`) | That the recorded digests correspond to a **validated** configuration (no validated-configuration identifier exists; EJ-19) |
| | Anything about reference data, rule code or configuration: all are change triggers under EJ-17's own list, none is gated |

## CL-5.5 The validation evidence that exists, and what is absent (statuses as in package 6.5)
Present: reporting integrity (`VALIDATION_BASELINE_2026-08-21.md`), the PIPE-12 integrity suite, the C3 PS1/PM5 identity harness (GRCh38 golden `geper/tests/fixtures/c3_ps1_pm5_grch38_golden.json`; GRCh37 replay; **currently not green with real torch because of CL-4**), the PIPE-08 replay (W7-C1). A validation **protocol** now exists (`CLINICAL_VALIDATION_PROTOCOL.md`, written 2026-11-29 by worker W6: dataset requirements, roles, acceptance-criteria wording to be set by Clinical; **nothing in it has been run**, EJ-17 stays "TO BE SET", and it keeps PIPE-08 and RPT-02 OFF during validation, consistent with class M4 below). Absent, "absent, not partial": an analytical or clinical concordance study against ground truth (S1), GIAB variant-calling (S2), an external QA scheme (S3), an inter-run reproducibility measurement, EJ-17 to EJ-19, the clinical-expert role.

## CL-5.6 A proposed change-control gate (for the Quality manager and the laboratory director to adopt, amend or reject; engineering's input only; none of the technical instruments is built or authorised)

| Class | Triggers | Re-validation required before it reaches a clinical report | Approver roles (all must approve) |
|---|---|---|---|
| **M1 Analysis logic** | any change to `acmg_rules.py`, the point system, a criterion's inputs, transcript selection, a certified threshold or weight | the full classification-concordance study (S1) on the frozen truth set; the C3 PS1/PM5 harness (GRCh38 golden and GRCh37) | Laboratory director; Quality manager; Clinical-expert role; founder ratifies |
| **M2 Model** | any manifest pin, new model entering an evidence path, loader or image change that alters inference | PIPE-12 tests; **numerical-equivalence run** of the new against the previous model on a fixed input set with a stated tolerance (new work); a **side-by-side report comparison** on a defined case set (as CL-1) with every changed criterion, label and category listed and reviewed; S1 re-run if any PP3/BP4 outcome moves | Quality manager; Clinical-expert role; laboratory director; security reviewer for provenance; Legal for licence changes (PIPE-12 lists them) |
| **M3 Reference data** | a ClinVar release advance beyond a stated interval; a gnomAD, dbSNP, UniProt, InterPro or ClinGen version or endpoint change; a client behaviour change | a regression comparison on a fixed variant set against the previous reference (the replay method of CL-1 generalised); version stamp in the report | Quality manager; Clinical-expert role |
| **M4 Default-OFF flag or feature** | enabling PIPE-08, RPT-02 or any similar flag | the side-by-side comparison of CL-1/CL-2; recorded decision | Clinical owner; Quality manager; founder (authorisation) |
| **M5 Configuration** | any value the validation certified (EJ-19) | S1 re-run if it can move a classification; otherwise the side-by-side comparison | Laboratory director; Quality manager |
| **M6 Platform** | image base, Python, torch, transformers, tabix, reportlab, database | the numerical-equivalence run; the PDF render comparison (hash of the content, visual review of both PDFs); the full automated suites | Quality manager; engineering lead for the build record |
| **M7 Presentation** | templates, layout, identifier rows, content-hash version | visual review of every layout; content-hash tests; **no** analytical re-validation if no clinical field moves | Clinical owner |
| **M8 Time** | the cadence set by EJ-17 (elapsed time with no change) | the S1 re-run on the current reference data | Quality manager; laboratory director |

**Technical instruments an approved policy could use** (none built, none authorised; each needs the founder's go-ahead): a CI check that fails when `checkpoint_manifest.json`, `acmg_rules.py`, `config.py` thresholds or the Dockerfile change without a change-control reference file; a `CODEOWNERS` entry requiring the Quality role's approval on those paths;
a "validated configuration" identifier next to the manifest digest set that the run document already records (`artifact_integrity`; EJ-19); a snapshot of the validated configuration compared at engine start (warn or refuse); the PIPE-08-style replay and the CL-3 two-arm comparison kept as reusable tools (done: `b6_pipe08_comparison/`).

## CL-5.7 Options
* **5A Adopt the repository's own trigger list (EJ-17) as the policy**, fill EJ-17 to EJ-19, and adopt the gate of CL-5.6 (or an amended one).
* **5B Adopt a narrower policy** (for example "model weights and ACMG rules only").
* **5C Defer** (not a position the repository's documents support: the platform spec says change control is required, citing unverified ISO clauses).

## CL-5.8 Engineering recommendation (ENGINEERING'S)
**5A**, in the form of CL-5.6 as a starting draft, because the measurements above show the three change types that need different evidence: a model change can move an ACMG criterion (M2), a reference change moves live (M3), and a default-OFF flag moves scores without moving criteria (M4). Fill EJ-17 first, since every other row depends on the cadence.
Until a policy exists, engineering recommends that **no model pin, threshold, rule or default-OFF flag be changed in a clinical environment** (the current state), and that any change in a validation environment be recorded with the side-by-side comparison method of CL-1.

## CL-5.9 Risks
Silent drift (a manifest edit, a loader constant, a configuration default or a live reference source changes what a report says with no recorded assessment); trust-on-first-use digests; a validation certificate that expires silently (EJ-17's own warning); no record linking a report to the manifest digests.

## CL-5.10 Evidence available / MISSING
| Available | MISSING |
|---|---|
| Integrity manifest, verifier, PIPE-12 suite, authenticity assessment, update procedure; study designs and rubric; this register's replay and two-arm tools | Any analytical or clinical validation result (S1, S2, S3 not run); EJ-17, EJ-18, EJ-19; the clinical-expert role; an **independent** re-derivation of the digests (a protocol and script exist, `PIPE12_SECOND_REVIEWER_PROTOCOL.md`; a separate agent reviewer, W4b, re-derived all 62 manifest artefacts, MATCH 62, **on the same VM and network as the author, with no out-of-band comparison**, so by the protocol's own wording it is not an independent re-derivation); publisher signatures (0 weights publisher-authenticated); functional-equivalence tests of the Enformer, Borzoi and ESM-2 conversions; real MMSplice scoring on real data (PIPE-07); a GPU load of Evo 2 (its 13 GB was re-hashed by W4b) |

## CL-5.11 Exact rollback (of a model update)
Revert the manifest/loader/Dockerfile commit and redeploy the previous image; the previous digest set then applies. A report produced under the newer set is not recalled or regenerated; whether to re-issue it is a Clinical decision. Immutable stored artefacts keep their content.

## CL-5.12 Approval block (blank)
| Field | Quality manager | Laboratory director | Founder |
|---|---|---|---|
| Name and role (own hand) | | | |
| Date | | | |
| Decision (5A / 5B / 5C / other) | | | |
| Trigger list and cadence adopted (EJ-17) | | | |
| Configuration certified (EJ-19) | | | |
| Validation report signatory and standing (EJ-18) | | | |
| Change classes M1-M8 adopted / amended | | | |
| Clinical-expert role: person named (role only recorded here) | | | |

---

## Cross-references
`APPROVAL_TRACKER.md` rows C-01, C-02, C-03, C-12, C-13, F-04, F-14, F-17, Q-01 to Q-04, V-05, E-04; `FINAL_RELEASE_READINESS_ASSESSMENT.md` B1, B6, VF-05, VF-13, VF-17; `B5_LEGAL_PRIVACY_DECISION_REGISTER.md` (LP-5 for the identifier and the local unlinked path).
