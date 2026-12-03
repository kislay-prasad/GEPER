# Clinical and Legal/Privacy approvals package

**Status: BLOCKED BY EXTERNAL APPROVAL. No clinical approval, no legal or privacy approval, no licence opinion and no retention schedule exists. This document records decisions that are needed, their documented options, owners and evidence. Every approval field is blank, to be completed by the named role in their own hand. It states no clinical conclusion and no legal conclusion.**
Prepared 2026-12-03 (document only), branch `c3-ps1-assembly-identity`, HEAD `cf36e31105196b5c22142ae2a66e31865fc6aaa7`. Every claim cites a repository file; nothing was run against any hospital system or patient data. Names of people, dates of approval, reviewers and licences are not invented: where the repository has none, the cell says so.

**Audience:** the hospital Clinical owner (laboratory director / clinical lead) for Part A; the hospital Legal/Privacy officer or counsel for Part B. Neither role is named in the repository.
**Existing, fuller documents (this file points to them, it does not replace them):** `docs/review/B6_CLINICAL_DECISION_REGISTER.md` (CL-1 to CL-5), `docs/review/B5_LEGAL_PRIVACY_DECISION_REGISTER.md` (LP-1 to LP-6), `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, `docs/review/MODEL_LICENCE_REVIEW_FOR_LEGAL.md`, `docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md`, `docs/review/APPROVAL_TRACKER.md` (C-, L-, F- rows). In those registers the "engineering recommendation" paragraphs are engineering's, labelled so; this package repeats none of them as an approval.

## 0. Decisions already taken by the founder (recorded, not reopened)

These are founder decisions, not clinical, legal, DBA or assessor approvals. Sources: `docs/review/APPROVAL_TRACKER.md` rows F-37, F-43 to F-49 and `docs/review/FOUNDER_DECISION_BRIEFS_FINAL.md`, as the founder's instructions to this author state them.

| Item | Decision recorded | Where it touches this package | Implementation status |
|---|---|---|---|
| ONB-41 | Option B: database-level credential verifier (migration 0025), existing bcrypt credentials preserved (tracker F-37) | Logging of parameters (B6 below) | built; engineering-verified on scratch PostgreSQL; independent assessment NOT done (`INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md`) |
| ONB-51 | Restricted invitation-audit visibility through the definer function `platform_initial_admin_acceptances` (migration 0025; brief option C) | Data minimisation of audit reads (B1 below) | built; same status |
| ONB-53 | Option C: retention-policy routes with a step-up ticket and a clinical floor above the current default of 1 day (brief text: `FOUNDER_DECISION_BRIEFS_FINAL.md`, ONB-53) | The retention floor value (A1 below) | **founder-approved, implementation status per register.** The register row ONB-53 (`GEPER_BACKEND_MASTER_REGISTER.md`, read 2026-12-03) still says OPEN and "not built"; another agent is implementing it, so this package does not state that it exists |
| ONB-55 | Option A: keep the application-level proposer rule | none | FIXED AND VERIFIED at application level, database residual stated (`FINAL_RELEASE_READINESS_2026-12-03.md`) |
| ONB-64 | Option B: Origin guard (tenant app) | none for these roles | built; engineering-verified |
| ONB-72 | Option 1 (as the founder's instruction records it: the brief's wording is in `FOUNDER_DECISION_BRIEFS_FINAL.md`; tracker F-48 records the directive to keep the 18 exclusions and the 35-test harness and not relax the RPT-10 gate) | Unlinked runs (A2 below) | protected files untouched |
| VF-26 | Option A: leave the stale pin (tracker F-49 lists options a/b/c; the brief recommends a) | none | protected file untouched |
| VF-06 | Independent reviewer REQUIRED; **no reviewer named** (`docs/review/VF06_INDEPENDENT_REVIEW_PACKAGE.md`; `FINAL_RELEASE_READINESS_2026-12-03.md`: "sign-off BLOCKED BY EXTERNAL APPROVAL") | none | package prepared |

---

# Part A. Clinical approvals (owner: hospital Clinical owner / laboratory director; roles only)

## A1. ONB-53: the retention floor value

* **Decision asked:** the minimum number of days a hospital Administrator may set as an organisation's retention policy (the "clinical floor"), to sit above the present default of 1 day under the founder's Option C. **The value is left BLANK here: the repository holds no clinical figure, and the author does not propose one.**
* **Facts (files):**
  * Present lower bound: `RETENTION_POLICY_MIN_DAYS` defaults to 1 and `RETENTION_POLICY_MAX_DAYS` to 36,500, both tunable by environment (`clinical/data_access.py` lines 175 and 176: `CLINICAL_RETENTION_POLICY_MIN_DAYS`, `CLINICAL_RETENTION_POLICY_MAX_DAYS`).
  * Product defaults for the VCF lineage: 1825 days (adult) and 3650 days (minor at collection), "NOT a legal finding" (`clinical/retention.py` lines 153 to 161 as cited in `B5_LEGAL_PRIVACY_DECISION_REGISTER.md` LP-2.1 and LP-2.3). These are reference points only, not a proposal.
  * Why a floor: with routes and no floor, a taken-over Administrator session could shorten a hospital's retention to one day and the purge job (which nothing schedules today) would then destroy clinical data (`FOUNDER_DECISION_BRIEFS_FINAL.md`, ONB-53, Risk; `GEPER_BACKEND_MASTER_REGISTER.md` row ONB-53).
  * A shorter policy set later does not shorten what is already stored; a floor applies to new policy values only (`B5` LP-2.4).
  * The brief's own wording: "Decides: the founder, with Clinical (a retention period is a policy decision about clinical data)".
* **Options for the floor (as the documents frame them):** the brief's three options were A (do not build), B (build with the existing bounded DAO), C (step-up ticket plus a clinical floor). C is decided. The open question is only the number (and whether minors differ; the code resolves 1825/3650 by age at collection, `retention.py`).
* **Evidence pointers:** `FOUNDER_DECISION_BRIEFS_FINAL.md` ONB-53; `GEPER_BACKEND_MASTER_REGISTER.md` ONB-53 and ONB-20 ("Not built: the optional retention-policy routes"); `clinical/tests/test_closure_data10_retention_policy_range.py` (23 tests per `B5` LP-2.8); tracker F-43.
* **Needs from Legal (cross-link B2):** the retention schedule; the floor must not be set below what Legal states.

| Approval field | Entry |
|---|---|
| Floor in days (adult / minor) | to be completed by the Clinical owner |
| Basis for the number | to be completed by the Clinical owner |
| Name, role, signature, date | to be completed by the Clinical owner |

## A2. C-15: the unlinked-run policy (may an identity-less run ever be signed, and as what)

* **Facts:** `approve()` refuses a run with no sample identity (`SignoffError ... sample_identity_missing`; live demonstration W7-C6 in `B6_CLINICAL_DECISION_REGISTER.md` CL-4.2). Linked, server-rendered runs always carry a sample identity (D-02); the case exists only for local, unlinked runs (the C3 harness, a lab running the engine by hand). The C3 harness does not test clinical sign-off and is no evidence for PIPE-08 (CL-4.2).
* **Documented options** (`B6` CL-4.3; the founder's ONB-72 Option 1 as recorded in tracker F-48 keeps the gate unchanged and keeps the replacement 35-test harness):
  * **CU-A** never sign a run without a sample identity (the gate as built).
  * **CU-B** sign only as a labelled non-clinical document (banner, marker bound into a new content-hash version; Clinical owns the wording and the rule that it can never be released to a patient or LIMS).
  * **CU-C** identity-less sign-off only in a declared validation mode unreachable from the clinical service (new bypass of a patient-safety gate; needs the security reviewer).
  * **CU-D** keep the gate; give the harness a synthetic VCF with a sample column.
* The register's engineering recommendation is CU-A for any clinical-use path and against CU-C (`B6` CL-4.4); it is engineering's, not a decision.
* **Evidence pointers:** `B6` CL-4; `docs/review/B1_RPT10_DECISION_PACKAGE.md`; `geper/tests/test_rpt_c_signoff_integrity.py`; `docs/review/C3_REPLACEMENT_HARNESS.md`; tracker C-15 and F-17.
* **Missing (per the register, CL-4.5):** a Clinical statement on whether any identity-less signed document is acceptable and under what label.

| Approval field | Entry |
|---|---|
| Decision (CU-A / CU-B / CU-C / CU-D / other) | to be completed by the Clinical owner |
| Wording and release rule for any non-clinical signed document | to be completed by the Clinical owner |
| Name, role, signature, date | to be completed by the Clinical owner |

## A3. Report release rules, as already documented (for confirmation, not redesign)

The Clinical owner is asked to confirm that the following, already built and documented, matches the clinical process. Nothing here is changed by this package.

| Rule as documented | Source |
|---|---|
| A report with no sample identity cannot be signed (RPT-10 gate) | `B6` CL-4.2; `geper/tests/test_rpt_c_signoff_integrity.py` |
| Finalise and release refuse until the Object Lock mode and the staging retention are set (fail closed) | `B5` LP-1 and LP-3 (tracker F-15, F-16) |
| Legal hold: one hold per report; release of a hold is a two-person act | `B5` LP-6.3 (`place_legal_hold`, `request_legal_hold_release`, `review_legal_hold_release`; migration 0020); tracker L-04 area |
| Final artefacts and database rows: retention clock starts at first release; the application never deletes an object | `B5` LP-2.3 |
| Sign-off design (approver roles, recovery) | `docs/SIGNOFF_API_DESIGN.md`, `docs/SIGNOFF_RECOVERY_DESIGN.md` |
| The Platform Sample ID on the signed report is OFF by default; CL-2 asks Clinical to decide its presentation | `B6` CL-2; flag `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` |
| Reports are labelled research use | `MODEL_LICENCE_REVIEW_FOR_LEGAL.md` "Context of use" |

Not enumerated by this author: the retraction-propagation rule (RPT-13) and the full two-approver rule text are described in other repository documents that were not re-read for this package; the Clinical owner should be given `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md` and `B6` in full.

| Approval field | Entry |
|---|---|
| Release rules above confirmed or amended (list) | to be completed by the Clinical owner |
| Name, role, signature, date | to be completed by the Clinical owner |

## A4. Any clinical text

Every piece of clinical wording in the product (report banners, the non-clinical labels of CU-B if chosen, patient-facing strings, ACMG rule text, the research-use statement) needs Clinical's approval. The repository records none: the clinical-expert role is unfilled and a hard gate (`B6` CL-5.2, citing `EXPERT_PACKAGE/CLINICAL_EXPERT_BRIEF.md` item 1). Also open for Clinical: CL-1 (PIPE-08: enable the GRCh37 dbSNP rule; its +6.25 confidence / up to +0.55 priority side effect; default OFF), CL-2 (Platform Sample ID presentation), CL-3 (full-run GRCh37 comparison, flag OFF versus ON, not previously run), CL-5 (re-validation policy for model and reference updates; Quality manager with the laboratory director; the founder ratifies) (`B6` summary table).

| Approval field | Entry |
|---|---|
| Texts reviewed (list with file references) | to be completed by the Clinical owner |
| CL-1, CL-2, CL-3, CL-5 decisions | to be completed by the Clinical owner |
| Name, role, signature, date | to be completed by the Clinical owner |

---

# Part B. Legal/Privacy approvals (owner: hospital Legal/Privacy officer or counsel; roles only)

## B1. ONB-51: data minimisation of audit reads

* **Decision asked:** whether the Legal/Privacy officer accepts what the operator plane may read of a hospital's audit log.
* **Facts (files):** the operator plane's `audit_log` row policy is unchanged (it shows only PlatformOperator and PlatformBootstrap rows). Migration 0025 adds one definer function, `platform_initial_admin_acceptances(org, before_log_id, limit)`, returning only `(log_id, org_id, timestamp, invitation_id, outcome)` for `invitation_accepted` rows of `initial_administrator` invitations of the same organisation, only inside a transaction bound to an active operator; the accepter's `user_id`, `ip_address` and `details` are not returned and are not reachable through the table (`docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 1 table, part A). The first design (widening the row policy) exposed `user_id` and `ip_address` and was replaced (`FINAL_RELEASE_READINESS_2026-12-03.md`, finding 2). HTTP route: `GET /platform/audit/initial-administrator-acceptances`; tests `clinical/tests/test_onb51_platform_audit_visibility.py` (4 collected).
* **Points for Legal to rule on:** (i) is the five-column result minimal enough; (ii) `log_id` is a sequence number of the hospital's audit log and discloses the position of the row in it; (iii) `invitation_id` and `org_id` identify an invitation, not a person, but the combination with the platform's invitation list identifies the inviting and the invited organisation; (iv) who at the platform operator may hold the operator role (this is not decided in the repository). These are questions the author raises from the documents; the repository does not contain Legal's answers.
* **Documented options (brief, ONB-51):** A accept and rely on the hospital Auditor's own read; B widen `platform_read` to one action; C definer function with minimal columns. **C is the founder's decision**; the hospital's privacy position is separate (compare L-12, F-32: "the founder's confirmation does NOT replace the hospital's / Privacy officer's privacy position").
* **Evidence pointers:** `INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md` (this directory) threat model T51; tracker F-44, E-19; `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` (R3 is partly stale after 0025).

| Approval field | Entry |
|---|---|
| Accept the five-column output (yes / no / with conditions) | to be completed by the Legal/Privacy officer |
| Conditions or additional minimisation | to be completed by the Legal/Privacy officer |
| Name, role, signature, date | to be completed by the Legal/Privacy officer |

## B2. Retention (LP-2, with LP-3, LP-4 and L-12)

* **Decision asked:** a retention period and end-of-life action per record class. Today (`B5` LP-2.3): final signed artefacts locked to first release plus `retention_days` (1825/3650 product floor, "NOT a legal finding"), nothing in the application removes an object; VCF, interpretations, reports and call sets inherit the VCF period, tombstone only, content redaction not implemented; **audit log: no period, no purge (ruling D7); patient records: no period, no purge path; backups, WAL, dumps, logs: none**. The purge is run by a library nothing schedules.
* **Documented options** (`B5` LP-2.6): 2A keep the mechanism and the product floor as an interim value recorded as "floor, not a legal finding"; 2B counsel states a schedule per class (table LP-2.9); 2C a shorter or longer period within 1 to 36,500 days; 2D retain-everything stance for the audit log and patient identity rows with written rationale.
* Related decisions: LP-3 staging retention (no report can be finalised or released until it is set; tracker F-15, L-05); LP-4 erasure versus immutability (no erasure or anonymisation function exists; VF-18); L-12 / F-32 (D9: invitation e-mail addresses of people who never joined: design default 90 days then purge by an operator job; **no purge job exists**).
* **Evidence pointers:** `B5` LP-2, LP-3, LP-4 and "Consolidated list of what only Legal/Privacy can supply" (eight items); `RPT01_D07_STAGING_RETENTION_PROPOSAL.md`; `clinical/retention.py`; tracker L-04, L-05, L-12; read-only sizing tool `clinical/audit_payload_exposure_report.py` (to be run by the hospital DBA, tracker DB-17; **not run**).
* Interaction with Part A1: the floor in A1 must be consistent with the schedule here.

| Record class | Period | End-of-life action | Basis (to be completed by the Legal/Privacy officer) |
|---|---|---|---|
| Final signed artefacts | to be completed | to be completed | to be completed |
| VCF, interpretations, reports, call sets (database rows) | to be completed | to be completed | to be completed |
| Audit log | to be completed | to be completed | to be completed |
| Patient records | to be completed | to be completed | to be completed |
| Backups, WAL, dumps | to be completed | to be completed | to be completed |
| Logs | to be completed | to be completed | to be completed |
| Unaccepted / expired invitation e-mail addresses (D9) | to be completed | to be completed | to be completed |
| Staging retention ceiling (LP-3) | to be completed | n/a | to be completed |
| Name, role, signature, date | to be completed by the Legal/Privacy officer | | |

## B3. Model licences

* **Decision asked:** counsel's answer to the question the repository poses for each flagged item; **the repository states no legal conclusion and the author adds none.**
* **Facts:** `MODEL_LICENCE_REVIEW_FOR_LEGAL.md` (retrieved 2026-11-29; summary table section 1) flags: **CONFLICT A** SpliceFormer (MIT file added 2024-12-18, after the pinned commit `2c225dc`; Zenodo record tagged CC-BY-4.0; GEPER notices said MIT); **CONFLICT C** RNA-FM / mRNA-FM (code MIT; Hugging Face card Apache-2.0); **PORT D** Enformer and Borzoi ports (port-card CC-BY-4.0; Calico states no weights licence); **GAP E** SPiP (code MIT, no data licence stated for the RefSeq/genome-derived files); R packages under GPL beside GPL R; SpliceBERT (CC-BY-4.0 weights; disabled by default); HyenaDNA (code Apache-2.0, weights BSD-3-Clause); Evo 2 (Apache-2.0 per card; training-data licence not addressed); AlphaMissense (CC BY 4.0 predictions); 122 Python packages of the hashed lock (3 LGPL-3.0, 2 MPL-2.0, 2 without licence metadata).
  * Later engineering record (retrieved 2026-12-03; `docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md`): RNA-FM code MIT confirmed, weights conflict (Apache-2.0 on the HF card versus "MIT" in an upstream README table); SpliceFormer MIT confirmed only for upstream `main`, UNCONFIRMED at the pinned commit, and SpliceFormer is **enabled by default** with metadata `commercial_use_allowed=True` and `license_name="MIT"`; Evo2 7B Apache-2.0 per card metadata (never run for real: no GPU). That file records three options for SpliceFormer (write to the author; set the default to false for clinical deployments; accept the risk with counsel's sign-off); it applied none of them. That file's working-tree status at the time of writing is untracked (`git status`: `??`): it is not yet committed.
  * Deployment fact for Legal: models are downloaded at first use, not redistributed in the image, except the `Dockerfile.bridge-ready` variant, which bakes a model cache including ESM-2 into an image layer (`MODEL_LICENCE_REVIEW_FOR_LEGAL.md` context of use). Whether that is use, hosting, redistribution or commercial use is Legal's question.
* **Documented options:** per item the review lists "questions for Legal" (for A: which licence governs, what attribution a report must carry, ...); for SpliceFormer the three options above.
* **Evidence pointers:** `MODEL_LICENCE_REVIEW_FOR_LEGAL.md` (section 6 sign-off block, blank); `docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md`; `THIRD_PARTY_NOTICES.md`; `geper/LICENSE_AUDIT.md`; `docs/review/PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md`.

| Approval field | Entry |
|---|---|
| Answers to the questions of each flagged item (A, C, D, E, others) | to be completed by the Legal/Privacy officer |
| SpliceFormer: choose (write to author / default off for clinical / accept risk) | to be completed by the Legal/Privacy officer |
| Attribution text approved for notices | to be completed by the Legal/Privacy officer |
| Name, role, signature, date | to be completed by the Legal/Privacy officer |

## B4. Patient data flows

* **Decision asked:** Legal/Privacy's position on what patient-related data the platform holds, prints and sends, so the hospital's records of processing can be completed.
* **Facts (files):**
  * What the report prints and where identifiers appear: `B5` LP-5.3 (rendered by the real renderer): nothing printed on the linked report; the local unlinked path can print name, DOB and gender; LP-5 is a joint decision with Clinical (identifier format; options in `CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md` 3.4; tracker C-/L- rows). Platform Sample ID flag OFF (`B6` CL-2).
  * Stored personal data and classes: `B5` LP-2.3 (patients, external identifiers, consents, orders, samples, patient logins and sessions; audit rows may hold names, DOB, portal e-mails: sizing tool not run).
  * Consent enforcement: `docs/CONSENT_ENFORCEMENT_MATRIX.md`, `docs/CONSENT_DECISION_BRIEF.md` (not re-read for this package; cited as the repository's own documents on consent).
  * Erasure: no function exists; immutability versus deletion requests: `B5` LP-4.
  * Legal holds: `B5` LP-6 (workflow built; one hold per report; **no role holder designated**; at least two `Legal and Privacy` role holders must be designated by the hospital).
  * Third-party flows: the engine's reference-data lookups (ClinVar, Ensembl, dbSNP and others) and model downloads; which patient-derived values, if any, leave the hospital network at run time is described in `geper/DATA_SOURCE_LICENSE_AUDIT.md` and the processing deployment documents; **the author did not verify a data-flow diagram, and the repository does not hold a completed record of processing**.
* **Documented options:** LP-5.6 identifier options; LP-6.6 hold options; LP-4.4 erasure options (none implemented).
* **Evidence pointers:** `B5` (whole), tracker L-01 to L-12, DB-14, DB-15, DB-17, I-01, I-05.

| Approval field | Entry |
|---|---|
| Position on patient data flows (including identifier format, jointly with Clinical) | to be completed by the Legal/Privacy officer, with the Clinical owner |
| Two `Legal and Privacy` role holders designated (names) | to be completed by the hospital |
| Name, role, signature, date | to be completed by the Legal/Privacy officer |

## B5. Logging of parameters (ONB-41) and logs generally (L-08)

* **Decision asked:** (a) Legal/Privacy's acceptance that the hospital DBA must enforce the PostgreSQL logging settings that keep operator passwords out of server logs (technical settings in `HOSPITAL_DBA_STAGING_PACKAGE.md` section 6); (b) the policy on logs: who may read container and proxy logs, where they go, how long they are kept, whether record UUIDs in URL paths and client addresses are personal data, and the `--no-access-log` or UUID masking decision (tracker L-08; `docs/CLINICAL_DEPLOYMENT.md` "Logs and privacy").
* **Facts (files):** with the founder's Option B the plaintext operator password is a bind parameter of the database call, and the server log can hold it under `log_statement='all'`, `log_min_duration_statement>=0`, `log_parameter_max_length_on_error<>0`, and (PG 16/17) `auto_explain`; measured on PostgreSQL 15, 16 and 17 on scratch only (`docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md`). Mitigations: `ALTER ROLE clinical_platform SET log_parameter_max_length = 0` and the application guard `clinical/parameter_logging_guard.py` (503 when the connection's settings would log; cannot see a log shipper or a network tap). The hospital's real settings are unconfirmed (external): `FINAL_RELEASE_READINESS_2026-12-03.md` finding 1. Candidate passwords are those of GEPER platform operators, not of patients; tenant (hospital) user passwords are not part of this control.
* **Documented options:** the DBA settings are mandatory per the verification file; the guard's opt-out `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING=1` is for development only.
* **Evidence pointers:** `ONB41_PARAMETER_LOGGING_VERIFICATION.md`; `HOSPITAL_DBA_STAGING_PACKAGE.md` sections 6 and 8 (S13 to S15); tracker L-08, DB-05.

| Approval field | Entry |
|---|---|
| Logging pin accepted as a privacy control (yes / no / conditions) | to be completed by the Legal/Privacy officer |
| Log access, location and retention policy (L-08) | to be completed by the Legal/Privacy officer, with the hospital DBA |
| Name, role, signature, date | to be completed by the Legal/Privacy officer |

## B6. What Legal/Privacy supplies in total (the register's own checklist)

`B5_LEGAL_PRIVACY_DECISION_REGISTER.md`, "Consolidated list of what only Legal/Privacy can supply": (1) written answers to the four questions of `RPT01_D07_LOCK_MODE_COMPARISON.md` section 3; (2) a retention schedule per class; (3) a ceiling on holding never-released patient-derived content; (4) a written position on deletion requests; (5) a ruling on audit rows that hold names, DOB or e-mails (after the DBA sizing run); (6) approval with Clinical of the identifier format and the unlinked path's name/DOB/gender block; (7) designation of two role holders; (8) a position on logs. This package adds items B1 (ONB-51 minimisation) and B3 (the licence questions) to that list.

---

## Not substantiated by this package

* The register row ONB-53 is read as OPEN/"not built"; the founder's Option C is recorded from the instruction given to this author and from the brief's option text, not from a dated founder-decision record located in the repository for ONB-53 (the repository's dated founder records found are F-37 for ONB-41 and F-44/F-47 directives for ONB-51 and ONB-64).
* The founder records for ONB-72 Option 1 and VF-26 Option A are likewise taken from the instruction; tracker F-48 and F-49 describe the option sets.
* No Clinical or Legal person, committee or date exists in the repository; none is supplied here.
* Several linked documents (consent matrix, approval packages, data-source licence audit, retraction rules) were cited by name and not re-read for this package.

## Sign-off summary (all blank)

| Field | Clinical owner | Legal/Privacy officer |
|---|---|---|
| Name and role | to be completed by the Clinical owner | to be completed by the Legal/Privacy officer |
| Items approved (list A1 to A4 / B1 to B5) | to be completed by the Clinical owner | to be completed by the Legal/Privacy officer |
| Conditions | to be completed by the Clinical owner | to be completed by the Legal/Privacy officer |
| Signature | to be completed by the Clinical owner | to be completed by the Legal/Privacy officer |
| Date | to be completed by the Clinical owner | to be completed by the Legal/Privacy officer |
