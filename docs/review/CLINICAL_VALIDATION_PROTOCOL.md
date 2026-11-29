# Clinical validation: dataset requirements, protocol and acceptance criteria (a PROTOCOL, not a result)

**Status: PREPARED BY ENGINEERING. NOT APPROVED. NOTHING IN THIS DOCUMENT HAS BEEN RUN, MEASURED OR SIGNED.** Written by worker W6 from the repository's own validation material
(`VALIDATION_STUDY_DESIGN.md`, `VALIDATION_READINESS_RUBRIC.md`, `geper/GROUND_TRUTH_DATASET_AUDIT.md`, `geper/REPRODUCIBILITY_PROTOCOL.md`, `VALIDATION_BASELINE_2026-08-21.md`,
the ENIGMA/ClinVar test material under `geper/test_data/`, and the PIPE-12 manifest `geper/pipeline/models/checkpoint_manifest.json`). It invents **no** clinical threshold: where the repository has a number it is
quoted with its source; where it has none this document says **TO BE SET BY CLINICAL LEADERSHIP** and offers candidate wording for them to accept, change or reject.

> **RUNNING THIS PROTOCOL, OR ANY PART OF IT, ON A SYNTHETIC, SIMULATED, TEST-FIXTURE OR OTHERWISE NON-CLINICAL DATASET IS NOT CLINICAL VALIDATION.** Such a run can show that the machinery works. It
> says nothing about whether GEPER's classifications are correct, and no report, certificate, dashboard or sentence may call it validation. The synthetic and fixture data in this repository
> (`geper/test_data/`, `geper/tests/fixtures/`, the scratch databases) exist for engineering tests only.
>
> **This is not an independent assessment, not a clinical, legal or regulatory approval, and not a claim that GEPER is accurate.** The baseline tag's own wording stands: reporting integrity is
> established; *analytical and clinical validation is not established, "absent, not partial"* (`VALIDATION_BASELINE_2026-08-21.md`).

## 1. What is being validated, and what is not

* **The claim under test (provisional, ratified wording, pending clinical-expert review; EJ-01 still open for population, specimen, operator and regulatory scope).** "GEPER is a variant prioritisation system that assists
  qualified clinicians and pathologists. It produces a draft classification requiring qualified human review and final sign-off before any clinical use. It does not independently provide final clinical interpretation"
  (`VALIDATION_STUDY_DESIGN.md` section 5.1.2). The validation may support **no wider claim**; widening one requires revalidation against section 5.1.3's entry criteria, never rewording.
* **The narrowest claim the design allows (section 2.1):** "For single-nucleotide and small-indel variants in the genes listed in EJ-11, run at configuration EJ-19 against GEPER commit `470a993` (or the later pinned tag, see 4.1) and ClinVar release
  `<pinned date>`, GEPER's ACMG classification agreed with the ClinVar expert-panel/practice-guideline classification at the rates reported per arm, where Arm A excludes every variant for which PS1 or PM5 contributed." The bounding conditions are repeated wherever the claim appears.
* **Not covered by this protocol, and to be stated as "not validated" in any report:** genes outside EJ-11; structural variants and copy-number; population-specific accuracy for Indian populations (`GROUND_TRUTH_DATASET_AUDIT.md`: every India-specific candidate is access-gated and research-postured; EJ-12 is a go/no-go decision, not a threshold);
  the PDF rendering, sign-off, storage and release chain (engineering-verified separately, `STORAGE_BACKUP_COMPATIBILITY_VERIFICATION.md`); the default-OFF features (RPT-02 platform sample id, PIPE-08 previous-assembly match), which stay OFF during validation.

## 2. Dataset requirements

| Requirement | Source in the repository | What the hospital / study must supply |
|---|---|---|
| **S1 truth set (classification concordance):** ClinVar `reviewed_by_expert_panel` (3 stars) + `practice_guideline` (4 stars) | `GROUND_TRUTH_DATASET_AUDIT.md`; `VALIDATION_STUDY_DESIGN.md` 2.2: 22,402 + 663 = **23,065 records** as counted at page date 2026-08-16 (a count, not a sample size) | the **dated ClinVar release** (one release supplies BOTH the truth labels AND the evidence GEPER consumes: pin 2, section 2.2), downloaded and hashed; whether a frozen snapshot can replace the live E-utilities path **without changing the code path under test** is an open infrastructure question (design 2.2, 6.3) |
| **Strata** | design 2.3 arms: **A** (neither PS1 nor PM5 fired; the only arm eligible for a headline number, subject to EJ-10), **B** (PS1 or PM5 fired), **C** (B re-run with PS1/PM5 forced off); Arm A reported twice (with and without `bp6_fired`); per-gene results always alongside per-variant; curator-provenance sub-strata inside B (2.5) | a feasibility **pre-count** (assign each record to an arm; compute no concordance) BEFORE any size is committed (2.6); the minimum number of **distinct genes** (EJ-08) |
| **Size / precision** | EJ-08 (open): CI half-width on the primary Arm A rate computed with **gene as the clustering unit**, and a minimum gene count. No number exists | **TO BE SET BY CLINICAL LEADERSHIP, jointly with a statistician.** Candidate wording: "The Arm A concordance rate shall be estimated with a 95% confidence interval, clustered by gene, whose half-width does not exceed `<x>` percentage points, over at least `<g>` genes, with no gene contributing more than `<p>` percent of the variants." (`<x>`, `<g>`, `<p>` blank) |
| **Truth sources** | ClinVar expert-panel subset (ENIGMA for BRCA1/BRCA2 and InSiGHT for Lynch genes are among the panels; `geper/test_data/README.md` records two ENIGMA-curated worked cases); GIAB for **variant calling** (study S2, a distinct question) | for S2: which GIAB genomes and confident-region strata (EJ-14); for any hospital-held truth, a second independent curator |
| **Calling accuracy (S2)** | design section 3: GIAB truth sets; the **ancestry limitation** is stated up front (3.4) | thresholds per variant class are EJ-13: **TO BE SET** |
| **External QA (S3)** | design section 4: proficiency-testing or shadow assessment (EJ-15, EJ-16) | an enrolled scheme or an approved shadow arrangement; pass criterion TO BE SET |
| **Real patient or hospital data** | none is used by S1 (public ClinVar). If a hospital cohort is added | **ethics approval and a data-use agreement before any extraction**; consent basis (research vs service evaluation) per the hospital's governance; **de-identification** at the hospital (no names, dates of birth, national identifiers, MRN; sample identifiers re-keyed; free text removed; small-cell suppression in any table); a data protection impact assessment; storage inside the hospital boundary; GEPER engineering never receives identifiable data. None of this has been requested or obtained |
| **Licences** | `GROUND_TRUTH_DATASET_AUDIT.md`: HGMD and PharmVar rejected on licensing; PharmGKB and Platinum Genomes conditional; DECIPHER rejected | Legal confirms the use of each dataset for validation before it is added |

## 3. Roles and sign-offs (all blank: nothing here has been signed)

| Role | Responsibility | Name | Date | Signature |
|---|---|---|---|---|
| Laboratory director / clinical-genetics lead | owns the intended use, the scope (EJ-01, EJ-11), the thresholds and the verdict | | | |
| Statistician | sample size, clustering, interval method, pre-registration (EJ-08) | | | |
| Clinical curator 1 and independent curator 2 (any hospital-held truth) | truth labels; disagreements adjudicated and recorded | | | |
| Data protection / privacy officer | ethics, consent basis, de-identification, DPIA | | | |
| GEPER engineering lead | build pinning, run execution, evidence archive, deviation log | | | |
| Quality manager | protocol approval, deviation handling, report release | | | |
| Report signatory (EJ-18) | who signs the validation report and with what accreditation standing | | | |

## 4. Protocol

### 4.1 Pinning (before the first run; recorded in the run record)

1. **Code:** the tag `validation-baseline-2026-08-21` (`470a993`) or a later tag the clinical lead names; never a moving branch. Record `git rev-parse HEAD`, the image digest if run in the container, and the SHA-256 of `clinical/schema.sql` and `geper/requirements*.lock`.
2. **Genome build:** GRCh37 or GRCh38 per run, named in the run record; GEPER's assembly identity gates apply (the eight protected C3 files and the PS1/PM5 assembly identity are not touched by the study). A truth set and a run in different builds is a protocol deviation.
3. **Model revisions:** the PIPE-12 manifest `geper/pipeline/models/checkpoint_manifest.json` (schema 1) is the pin. Record its SHA-256 and verify before the run with `scripts/verify_offline_models.py` (offline) so every checkpoint is the pinned revision. `PIPE12_AUTHENTICITY_ASSESSMENT.md`: a locally computed hash proves identity with the pin, not publisher authentication.
4. **ClinVar:** one dated release for truth AND evidence; the file hash and release date in the record (pin 2). **Other data sources** (gnomAD, dbSNP, ...) with their versions as `pipeline/provenance.py` records them.
5. **Configuration:** the GEPER configuration under test (EJ-19, "the star-rating floor especially"); all default-OFF features stay OFF; the run environment captured per `geper/REPRODUCIBILITY_PROTOCOL.md` section 3 (interpreter, resolved packages, thread count, hardware).
6. **Pre-registration (design 5.6):** thresholds, arms, strata, exclusion rules and the analysis plan are fixed, signed and archived **before the first run**; a threshold changed after seeing a result invalidates that result for acceptance purposes.

### 4.2 Run procedure

1. Build the evaluation set from the pinned truth release; run the **feasibility pre-count**; the clinical lead and statistician fix the arm sizes.
2. Run GEPER on every variant under the pinned configuration, on an isolated machine, offline model mode, recording the full output per variant (classification, evidence criteria, transcript, caveats) and the run manifest.
3. **Arm assignment is made from GEPER's own output** (whether PS1/PM5 fired), never in advance; Arm C re-runs Arm B with the documented ablation lever (design 2.4).
4. Binarise per EJ-02 (how VUS is treated) before computing sensitivity/specificity; compute E1..E6 per the taxonomy (5.5); report **per arm, never pooled**, with the denominator rule (5.3): every excluded, no-call or failed variant is counted and named, none silently dropped.
5. Reproducibility (rubric 1b): repeat runs per `geper/REPRODUCIBILITY_PROTOCOL.md` section 4; any classification flip is reported as a flip regardless of how small the score change.
6. Both classification engines (`geper/` and `kim_pipeline`) are in scope for the evidence bar the rubric sets (dual-engine, v1.10.0); a result for one engine is not a result for the other.

### 4.3 What is compared with what

| Comparison | Left side | Right side | Where defined |
|---|---|---|---|
| S1 concordance | GEPER `combine_result.classification` (and the ranked output for 1e) | ClinVar expert-panel / practice-guideline classification, one pinned release | design 2.x, 5.x |
| S2 calling | GEPER's variant calls from a GIAB sample | the GIAB truth VCF inside its confident regions, stratified | design 3.x |
| S3 external | GEPER's classifications of the scheme's samples | the scheme's consensus | design 4.x |
| 1b reproducibility | run N vs run M under identical pins | each other (categorical identity; numeric tolerance TO BE SET) | `REPRODUCIBILITY_PROTOCOL.md` 1b, 1d |

## 5. Acceptance criteria

Every criterion takes the six-slot form of design 5.2 (what, population, denominator, threshold, evidence, owner). **Numbers that already exist in the repository:**

| Criterion | Value | Source |
|---|---|---|
| E1, a **clinically opposed** discordance (truth P/LP vs GEPER B/LB, or the reverse) | **zero tolerance: any single one is an automatic fail** | rubric 1a falsifier, applied by design 5.5 ("E1 carries no token, deliberately") |
| 1e, ranked output: a P/LP<->B/LB boundary violation | **zero tolerance**, "the same ratified boundary at the same zero tolerance" | rubric v1.7.0 (sub-criterion 1e) |
| Reproducibility: a classification flip between identical-pin runs | always reported as a flip, **never averaged** | `REPRODUCIBILITY_PROTOCOL.md` 1d, 4 |
| The truth-set size | 23,065 records at 2026-08-16: a count of what exists, **not** a sample-size target | design 2.2 |

**Everything else is blank by design. TO BE SET BY CLINICAL LEADERSHIP**, with candidate wording they may accept or replace (no value is proposed):

| Token | Criterion | Candidate wording (blanks are theirs) |
|---|---|---|
| EJ-02 | binarisation | "VUS is counted as `<positive / negative / excluded>` when computing sensitivity and specificity; the rule is applied before any result is seen." |
| EJ-03a / 03b | E2 (truth P/LP -> GEPER VUS) definition, then rate | "E2 counts `<mis-drafted | not surfaced | union | end to end>`; its rate in Arm A shall not exceed `<x>`%." (03b blocked on 03a) |
| EJ-04 | E3 over-call rate, Arm A | "no more than `<x>`% of Arm A truth-B/LB/VUS variants are classified P/LP." |
| EJ-05 | E4 VUS inflation | "no more than `<x>`% of truth-B/LB variants are classified VUS." |
| EJ-06 | E5 within-tier drift | "within-tier disagreement (P<->LP, B<->LB) up to `<x>`% is reported and not a failure / is a failure above `<x>`%." |
| EJ-07 | E6 no-call ceiling | "no more than `<x>`% of evaluated variants may receive no classification." |
| EJ-08 | precision and gene count | see section 2 |
| EJ-09, EJ-10 | Arm B - Arm C delta; whether Arm B may be a headline | "ClinVar dependence of `<x>` percentage points is `<acceptable / a finding to be disclosed>`; Arm B `<may / may not>` be reported as a headline." |
| EJ-13 | GIAB precision, recall, F1 per variant class | "`<SNV | indel>` precision >= `<x>`, recall >= `<y>` inside the named confident regions." |
| EJ-16 | external QA passing criterion and consequence of a fail | "the scheme's own criterion, `<x>`; a fail obliges `<z>`." |
| EJ-20 / 21 / 22 | the pattern that makes S1 as a whole FAIL; what a FAIL obligates; what makes S1 INVALID rather than FAILED | "S1 fails if `<criteria pattern>`; a fail obliges `<narrowing / restriction / release block>`; S1 is invalid if `<trigger values>`." |
| EJ-24 / 25 | ranked output: tie across the boundary; recall at queue depth K | "a tie across the boundary `<is / is not>` an inversion; at depth `<K>` at least `<f>`% of truth P/LP are present." (EJ-25 blocked on review capacity) |
| EJ-12 | Indian-population validation as a release gate | "`<go / no-go>`" (a decision, not a threshold) |

The full list of the 25 expert-judgement decisions, with their owners and guidance, is `VALIDATION_STUDY_DESIGN.md` section 0.1; this document adds none and fills none.

## 6. Deviations

A deviation is anything that differs from the signed protocol: a changed pin, an excluded variant, a rerun, an altered threshold, a tooling failure, a variant the curators dispute. Each is logged **before** it is acted on (what, why, who proposed, the effect on the denominator and on every criterion), approved by the quality manager and the clinical lead, and **disclosed in the report next to the result it affects**. A deviation that touches a threshold, an arm membership rule or a pin after the first run makes the affected result **non-accepting** (it can be reported, not used to pass). Evidence archive: the run records, manifests, hashes, logs, the deviation log, and the signed pre-registration, retained to the hospital's validation-record retention period.

## 7. Output and release of the result

A validation report states: the intended use and scope (EJ-01, EJ-11), the pins (4.1), every criterion with its threshold, its denominator and its result, the E1..E6 counts per arm and per gene, the gene count, every deviation, what was **not** validated, and the verdict by the signatory (EJ-18). A pass supports only the claim in section 1; it does not extend to other genes, builds, populations, configurations or software versions (EJ-17: re-validation trigger and cadence, TO BE SET).

## 8. State of every item

| Item | State |
|---|---|
| This protocol | PREPARED, **not approved**; needs the clinical lead, statistician, quality manager |
| Pinning tools (`scripts/verify_offline_models.py`, the manifest, provenance records) | exist; the pin of a validation run has not been taken |
| Truth release download and hash | **NEEDS HOSPITAL / the study team** (public data, no credential, but a dated release must be fixed) |
| Feasibility pre-count | not run |
| All numeric thresholds except E1 and 1e (zero tolerance) | **TO BE SET BY CLINICAL LEADERSHIP** |
| Ethics, consent, de-identification, DPIA (if any hospital data) | **NEEDS HOSPITAL**; not requested |
| Any validation result | **none exists**; a run on synthetic or test data would not be one |
