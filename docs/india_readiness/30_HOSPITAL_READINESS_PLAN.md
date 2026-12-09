# GEPER: plan to get ready for an Indian hospital (draft, 2026-12-09)

**Read this first.** No software, test run or document can make GEPER "follow all law". Compliance is a legal conclusion that counsel, the hospital and the regulators reach, and parts of it are decided by bodies outside this project (CDSCO, NABL, the Data Protection Board). This plan is the shortest honest route to a **supervised pilot in one hospital laboratory**, then a commercial launch, with each step marked as engineering work or as a decision someone else must make. It builds on `docs/india_readiness/11_EXECUTION_PLAN.md`, `12_EXTERNAL_DEPENDENCY_TRACKER.md`, `13_DEPLOYMENT_READINESS_CHECKLIST.md` and `18_REGULATORY_APPLICABILITY_MATRIX.md`, and on the verified state in `GEPER_INDIA_ENGINEERING_ACCEPTANCE.md`. Nothing below is legal advice, and no date or fee here has been checked with a lawyer or a regulator.

## 1. Where things stand (verified)

Engineering done and tested on master `e5afaf4`, with CI green: audit coverage, breach-impact identification, guardian consent for minors, per-kind request deadlines, a breach-reporting ledger (records what people did; never sends anything), role-bound end-to-end tests of the guardian and breach flows (PR #73, in review).

Not done, and not doable by engineering alone: everything in sections 3 to 6.

## 2. The laws and standards to put in front of counsel (confirm each; do not rely on this list)

| Area | What the repository's own matrix (doc 18) says | Who decides |
|---|---|---|
| Personal data: DPDP Act 2023 and DPDP Rules 2025 | Rules 3, 5 to 16, 22, 23 commence **13 May 2027**; Rule 4 (consent managers) is already in force; Rule 14(3) caps a grievance response at 90 days; Fourth Schedule may exempt clinical establishments (counsel must confirm how far) | Indian privacy counsel |
| Security incidents: CERT-In Directions (28 Apr 2022) | 6-hour reporting applies now; 180-day log retention in India | Counsel + hospital CISO |
| Medical-device regulation: Medical Devices Rules 2017, CDSCO software guidance (2026) | Genetic-testing IVD software is likely a regulated device; class, legal manufacturer and whether a test licence or performance-evaluation permission is needed all depend on the **intended-use statement** | Regulatory counsel, then CDSCO |
| Laboratory quality: NABL / ISO 15189 | Needed for the partner lab, not for GEPER itself | NABL-accredited lab partner |
| Research and genetic data ethics: ICMR National Ethical Guidelines 2017 | Applies to any validation using patient samples | Ethics committee |
| To raise with counsel because this plan cannot verify them | IT Act and the older SPDI Rules during the transition; state clinical-establishment rules; professional-conduct rules for clinicians; any prenatal-testing restrictions if the product could be used that way; telemedicine rules if reports are delivered remotely; ABDM (voluntary) | Counsel |

## 3. Decisions that block everything else (owner: founder; this is the critical path)

1. **Intended-use statement, legal manufacturer and claims.** Decides the CDSCO route and the validation scope. Until it is signed, nothing in section 5 can start.
2. **Laboratory partner and pilot hospital** (signed agreements). Needed for all validation and for the data-processing roles in 3.
3. **Fiduciary versus processor roles** between GEPER, the hospital and the lab (doc 23), written into contracts.
4. **Hosting region and provider in India** (doc 16), plus who holds the encryption keys.
5. **Named grievance and data-protection contact** and response targets.
6. **Consent-withdrawal policy and mandatory second factor for staff** (open decisions F-3 and F-8 in doc 12).

## 4. Legal and privacy counsel work (starts now; the 13 May 2027 date is about five months away)

1. The consent and privacy notice, itemised, in English and the regional languages of the pilot site (engineering already stores the notice version on each consent).
2. Whether the Fourth Schedule exemption covers the hospital's minor and adult patients, and how far.
3. What counts as verifiable guardian consent for a minor, so the organisation can fill in the accepted-methods list (the software ships with none, on purpose).
4. Erasure versus retention for genomic files and reports (NABL retention against DPDP erasure), and the retention periods to configure.
5. Breach: who decides that an event is reportable, who files with CERT-In and the Board, the patient notice text and the official CERT-In form fields (the software has a minimal set only).
6. Data-processing agreements and the cross-border position (data stays in India unless counsel says otherwise).

## 5. Regulatory and clinical validation (owners: regulatory counsel, lab partner, independent clinical geneticist; external clinical validation is outside engineering)

1. Regulatory opinion on class and licence route; decide whether a test licence (Form MD-12) is needed for the pilot.
2. Set acceptance criteria **before** testing (the framework deliberately ships with them empty), then run the validation set with the lab partner: accuracy against reference material, precision, negatives, installation verification, and a blinded concordance review by an independent geneticist.
3. Independent clinical review of the ACMG rule audit and the case-evidence rules.
4. Ethics-committee approval for any use of patient samples.
5. A quality-management owner and a risk file if a licence is needed.

## 6. Production readiness (owner: hospital IT with engineering; none of this is done or claimed)

HTTPS and HSTS at the reverse proxy; encryption at rest; automated encrypted backups with a restore drill (tested locally, not in production); monitoring and alerting; log retention to the legal period; image and host vulnerability scanning; an external penetration test; key custody; a database administrator's review of migrations 0029 to 0031 before they run; named incident-response roles and a drill using the breach runbook. Use `docs/india_readiness/13_DEPLOYMENT_READINESS_CHECKLIST.md` and `28_SECURITY_READINESS.md`.

## 7. Engineering work I can do now, without waiting for the decisions above

1. Close the remaining test gaps: a role-bound end-to-end test of the patient-portal request timelines; investigate the flaky retention test further.
2. Raise the clinical CI job's 60-minute ceiling (it is within 5 to 8 minutes of timing out) after your approval.
3. Make the retention purge operable (scheduled, audited, authorised) once counsel fixes the periods; patient-performed consent withdrawal once the policy is chosen.
4. Staff and patient front-end screens for the guardian, request-timeline and breach features (the API exists; no UI does).
5. Map the CERT-In report content to the official form once counsel confirms the fields.
6. Wire the GenomeIndia frequencies once DBT grants permission.
7. Prepare the technical dossier from the repository (design, risk and traceability records) that the regulatory route will ask for.

## 8. Sequence and gates

| Gate | Condition to pass | What it unlocks |
|---|---|---|
| G0 | Section 3 items 1 to 3 signed | Sections 4 and 5 can be scoped; contracts can be drafted |
| G1 | Counsel's answers in section 4 recorded; hosting chosen; notice published | Engineering configures retention, notice and guardian methods; staging deployment |
| G2 | Production checklist (section 6) passed on staging, including a restore drill and a breach drill | Dry-run with synthetic data in the hospital's environment |
| G3 | Regulatory route confirmed and any required permission granted; ethics approval; validation acceptance criteria signed | Supervised pilot with real patients, clinician sign-off on every report |
| G4 | Validation results reviewed by the independent geneticist and the lab's quality owner; pilot review | Decide on wider launch and any licence application |

DPDP Rule obligations start on **13 May 2027**: the notice, consent, breach and grievance processes should be live and rehearsed before then. CERT-In obligations apply today.

## 9. What I will not do

Claim that GEPER is compliant, certified, licensed or clinically validated; pick a consent-verification method or retention period for you; send any breach notice; deploy; or merge without your approval.
