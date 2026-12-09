# 31. Prioritised execution breakdown of the hospital readiness plan

Draft of 2026-12-10, companion to `30_HOSPITAL_READINESS_PLAN.md`. **Nothing here is legal advice, and nothing here claims that GEPER is legally compliant, licensed or clinically validated.** An acceptance criterion below says what evidence closes a task; it never says "compliant". Where a criterion names an outside party's decision (counsel, CDSCO, an ethics committee, an accredited laboratory), only that party's written output counts.

Owner key: **FOUNDER** (you) · **ENG** (engineering, this project) · **PRIV** Indian privacy counsel · **REG** regulatory (medical-device) counsel · **LAB** accredited laboratory partner · **CLIN** independent clinical geneticist · **ETHICS** an ethics committee · **HOSP-IT** hospital IT and DBA · **HOSP-DPO** hospital data-protection or privacy lead · **HOSP-CLIN** hospital clinicians.

## Rules that keep engineering moving

1. **Build the mechanism now, switch it on when the decision arrives.** Anything that a legal answer will only configure (a retention period, an accepted guardian-verification method, notice wording, a form's field list) is built as configuration that fails closed, with no value baked into code. The legal answer then becomes a configuration change plus a recorded approval, not a new build.
2. **Engineering tasks in section 3 have no external prerequisite.** Only section 3 items marked "activation" wait for someone else, and only for the switch, not the build.
3. **No task changes clinical interpretation logic.** Any task that would is stopped and brought to you with the clinician who must review it.
4. **No merge, no deployment, no real patient data** in any task without your explicit approval.

## 1. Founder decisions requiring your approval

| ID | Decision | Owner | Prerequisite | Deliverable | Acceptance criteria (evidence) | Unblocks |
|---|---|---|---|---|---|---|
| F1 | Intended-use statement, legal manufacturer, and the product claims you will and will not make | FOUNDER, with REG input | None to decide; REG's opinion (L8) informs it | One signed intended-use document | Signed and dated by you; stored in the repository docs; every later regulatory and validation task cites it | L8, P2, P3, E8, all regulatory work |
| F2 | Engage privacy counsel and regulatory counsel; set their scope and budget | FOUNDER | None | Two signed engagement letters | Letters signed; each names the questions in section 2 that it covers | All of section 2 |
| F3 | Choose the pilot laboratory partner and pilot hospital from `15_LAB_PARTNER_SHORTLIST.md` | FOUNDER | F1 (scope), F2 helps | Signed pilot and data-sharing agreements | Both signed; roles in F4 written into them | All of section 4, H-tasks |
| F4 | Fiduciary or processor roles of GEPER, the hospital and the lab (doc 23) | FOUNDER with PRIV | L7 | A role statement attached to the contracts | PRIV's written confirmation that the contracts match the role statement | P1, H-tasks |
| F5 | Hosting provider, region (India) and who holds the encryption keys | FOUNDER with HOSP-IT | F3 | Written hosting decision | Decision recorded; provider contract signed; region stated in the contract | H1 to H4 |
| F6 | Named grievance contact and response targets (grievance cap in the Rules is 90 days; other kinds are your SLA, subject to PRIV) | FOUNDER | L6 | Published contact and SLA sheet | Contact reachable by a test message; SLA text approved by PRIV | E4 text, H8 |
| F7 | Consent-withdrawal recording policy (refuse, or record as a blocked draft) | FOUNDER with PRIV | L5 | Recorded decision | `CLINICAL_WITHDRAWAL_RECORDING_POLICY` set in the pilot environment config; decision stored in the docs | E6 activation |
| F8 | Is a second factor mandatory for every staff role? | FOUNDER with HOSP-IT | None | Recorded decision | Decision stored; enforced by the existing second-factor policy setting | H9 |
| F9 | QMS owner and scope (needed if a device licence is required) | FOUNDER | L8 | Named QMS owner | Appointment letter on file | P8 |
| F10 | Workflow items in this repository: the clinical CI timeout is superseded by the new sharded jobs; approve merging or closing PRs #73, #75 and the redundant branch deletion | FOUNDER | CI green on each head | Your decision on each | Your own merge or close action; this project merges nothing | housekeeping |

## 2. Legal questions requiring Indian counsel

Each is a written question; the deliverable is counsel's written answer, which then drives a configuration or text. Engineering does not interpret the answers.

| ID | Question | Owner | Prerequisite | Deliverable | Acceptance criteria | Feeds |
|---|---|---|---|---|---|---|
| L1 | Does the Fourth Schedule exemption for clinical establishments apply to GEPER's processing, for adults and for minors, and how far? | PRIV | F2 | Written opinion | Opinion names the provisions relied on and the processing it covers | L3, E4, E5 |
| L2 | What is the lawful age of majority and the guardian rule for each kind of act (consent, requests, portal login)? | PRIV | F2 | Written opinion | Opinion gives the age and the evidence a guardian must show | E-guardian config (E11) |
| L3 | Which guardian-verification methods are legally sufficient (the software ships with none accepted)? | PRIV | L1, L2 | A short list of method codes with a description | List approved in writing; entered as organisation policy with the approval reference | E11 activation, H8 |
| L4 | Erasure against retention: does NABL or other law oblige retention of genomic files and reports, and for how long, per record type? | PRIV | F2 | Retention schedule | Schedule with the legal basis per row | E5 activation |
| L5 | Withdrawal and erasure semantics: what must happen to work in flight, to derived reports and to backups | PRIV | L4 | Written rules | Rules approved; each maps to a test case | E6 activation, F7 |
| L6 | Request periods by kind (access, correction, erasure, withdrawal, nomination, grievance) | PRIV | F2 | Period per kind with its basis | Approved table; entered as a new period version with the basis recorded | F6, E-period config |
| L7 | Roles in the data flow; data-processing agreements; cross-border and sub-processor position | PRIV | F3 | Agreement templates | Templates reviewed; signed copies filed | F4 |
| L8 | Is GEPER's software a medical device, in which class, who must hold any licence, and is a test licence or performance-evaluation permission needed for the pilot? | REG | F1 | Written opinion and route | Opinion names the rule, form and authority for each step; recorded in doc 27 as "counsel opinion" with its date | P2, P3, F9 |
| L9 | Consent and privacy notice text, itemised, in English and the pilot site's regional languages | PRIV | L1, F3 | Approved text per language, with version ids | Each version approved in writing; loaded as a new notice version | E4, H8 |
| L10 | Breach: who decides reportability, who files with CERT-In and the Board, the patient-notice text and the official CERT-In form's field list | PRIV with HOSP-DPO | F3 | Roles, template texts, field list | Roles named; field list matches the official form; drill (H10) uses them | E7, H10 |
| L11 | Other laws to confirm or rule out (state clinical-establishment rules, IT Act transition, clinician conduct rules, any prenatal-testing restriction, telemedicine, ABDM) | PRIV, REG | F2 | A checked list: applies / does not apply / conditions | Each item marked with counsel's answer | scope of everything |

## 3. Engineering tasks that can start immediately

All owned by ENG. Dependencies are only the ones named. Each lands as a small pull request with tests, kept as a draft until you approve.

| ID | Task | Prerequisite | Deliverable | Acceptance criteria | Activation waits for |
|---|---|---|---|---|---|
| E1 | Bound-role end-to-end test of the patient-portal request timelines (`/portal/me/request-timelines`) as `clinical_web` with a real patient session | None | New test module | Passes in CI on the production role; a patient sees only their own requests; a second organisation and a second patient see none; no 5xx | Nothing |
| E2 | Retention flake: capture evidence when it recurs (test log retained on failure, seed and order recorded) without changing the test | None | CI artefact of the failing output; cause stated | Either the cause is identified and fixed with a test that fails first, or the report says "not reproduced" with the number of clean runs | Nothing |
| E3 | Verify the new sharded clinical CI on master: every test is in exactly one shard, per-shard time has margin | PR #74 merged (done) | Recorded run times for 3 consecutive runs | The shard-plan check is green; the slowest shard finishes in under 75% of its timeout | Nothing |
| E4 | Staff and patient screens for guardian consent, request timelines and the breach ledger | None for the build; wording from L9 | Front-end routes and tests; text read from versioned notice and configuration, not hard-coded | Every action reachable over the existing API; accessibility check run; no personal data in URLs or logs; text is replaceable without a code change | L9 text |
| E5 | Operable retention purge: scheduled, authorised, audited, default OFF | None for the build | Job, policy table use, dry-run mode, audit entries | Dry run lists what would be removed and removes nothing; a real run needs a recorded authorisation; legal-hold records are skipped; a test proves a run cannot touch another organisation | L4 schedule |
| E6 | Patient-performed consent withdrawal supporting both policy options (F7) as configuration | None for the build | Portal route, DAO method, tests for both options | Withdrawal recorded and audited; both options tested; default is the stricter one | F7, L5 |
| E7 | CERT-In and Board report content as a mapping layer loaded from configuration | None for the build | Mapping loader, validation, tests | Missing mandatory field blocks "approved"; the field list is data, not code | L10 field list |
| E8 | Technical dossier skeleton: requirements-to-test traceability, hazard log in the repository's format, software description, change history | F1 for intended-use wording; can start with placeholders | Traceability table generated from tests; hazard log draft | Every requirement row links to at least one test id; the hazard log is labelled "draft for regulatory review"; no clinical claim | REG review |
| E9 | Deployment templates for the hospital: reverse-proxy configuration, security headers, cookie settings, a probe command, restore-drill script | None | Templates plus documentation; proxy tests run in CI where nginx exists | The probe reports pass on the template in a local stand-in; the local nginx-dependent tests run in CI | H1 uses them |
| E10 | DBA runbook for migrations 0029 to 0031 with a rollback rehearsal record on a scratch database | None | Runbook; rehearsal log | Forward migration and rollback each run on a scratch database; row counts and checksums reported before and after | H7 |
| E11 | Guardian-verification methods and request periods: confirm the configuration path takes a recorded approval reference and writes it to the audit | None | Small change if missing, plus tests | A policy change without an approval reference is refused; the audit holds the reference | L3, L6 values |
| E12 | Notice versions per language: confirm the model stores language and version per consent and per notice; add if missing | None | Test or small change | A consent records the exact notice version and language shown; an older version stays readable | L9 text |
| E13 | Housekeeping from this work: keep the branch list tidy; list the stale tasks | None | Short list for you | Nothing deleted without your approval | F10 |

## 4. Tasks requiring a hospital or laboratory partner

| ID | Task | Owner | Prerequisite | Deliverable | Acceptance criteria |
|---|---|---|---|---|---|
| P1 | Pilot protocol: scope, sample types, who signs reports, escalation | LAB, HOSP-CLIN, CLIN with FOUNDER | F3, F1 | Signed protocol | Every report in the pilot is signed by a named clinician; scope matches F1 |
| P2 | Validation acceptance criteria written before any run (the framework ships with none) | CLIN, LAB | F1, L8 | Criteria file committed and dated | Committed before the first run (the commit date proves it); signed by CLIN |
| P3 | Validation runs: accuracy against reference material, precision, negatives, installation check | LAB with ENG support | P2 | Result records from the framework | Every criterion met, or the miss recorded and escalated; raw outputs archived |
| P4 | Blinded concordance review of results | CLIN (independent) | P3 | Signed review | Reviewer was not involved in building the rules; discordances listed with a decision each |
| P5 | Review of the ACMG rule audit and case-evidence rules | CLIN | None | Signed review | Each finding closed with a fix or a recorded rationale |
| P6 | Ethics approval for any use of patient samples or data in validation | ETHICS | P1 | Approval letter | Letter on file before any real data is used |
| P7 | Laboratory quality procedures and incidental-findings policy | LAB | F3 | SOP set | SOPs approved by the lab's quality owner; ISO 15189 clause citations checked against a licensed copy |
| P8 | Quality-management system and risk file, if REG says a licence is needed | FOUNDER (F9), REG | L8 | QMS records | Accepted by the licensing route REG named |
| P9 | Clinician acceptance test of reports and the sign-off flow with synthetic cases | HOSP-CLIN | P1 | Signed test record | Defects found are fixed or accepted in writing |

## 5. Production tasks requiring hospital IT

None is done. None is claimed.

| ID | Task | Owner | Prerequisite | Deliverable | Acceptance criteria |
|---|---|---|---|---|---|
| H1 | HTTPS and HSTS at the reverse proxy | HOSP-IT with ENG templates (E9) | F5, E9 | Live endpoint | The probe passes against the real endpoint; certificate chain and renewal recorded |
| H2 | Encryption at rest for database and backups | HOSP-IT | F5 | Configuration record | Evidence from the platform that volumes and backups are encrypted |
| H3 | Automated encrypted backups and a restore drill | HOSP-IT with ENG script | H2 | Drill report | A restore into a clean database reproduces row counts and digests; time to restore recorded |
| H4 | Key custody and rotation | HOSP-IT | F5 | Key register | Named custodians; rotation tested once |
| H5 | Monitoring, alerting and log retention to the legal period | HOSP-IT | F5, L10 | Dashboards and alert rules | A test alert reaches a named person; logs retained for the period PRIV states |
| H6 | Host and image vulnerability scanning, then an external penetration test | HOSP-IT, external tester | H1 | Scan and test reports | No unresolved critical or high finding, or each has a signed acceptance |
| H7 | DBA review and run of migrations 0029 to 0031 | HOSP-IT DBA | E10 | Signed run record | The rehearsed steps run in order; checksums match; rollback ready |
| H8 | Organisation setup: policies, notice versions, guardian methods, request periods, grievance contact | HOSP-DPO with ENG | L3, L6, L9, F6 | Configuration record with approval references | Each value traces to counsel's written answer; audit shows who set it |
| H9 | Staff accounts, roles and second-factor enrolment | HOSP-IT | F8 | Role register | Every user has the least role needed; second factor enrolled where F8 says |
| H10 | Incident-response roles and a breach drill using the runbook | HOSP-DPO, HOSP-IT, ENG | L10, H5 | Drill record | Timeline against the CERT-In 6-hour clock recorded; gaps become tasks |

## Dependencies and the critical path

```
F2 ──► L1,L2,L4,L6,L7,L11 ──► L3,L5,L9 ──► (E4,E5,E6,E11 activation) ──► H8
F1 ──► L8 ──► P2 ──► P3 ──► P4          F3 ──► F4, F5 ──► H1..H5 ──► H6
E9 ──► H1      E10 ──► H7      L10 ──► E7, H10      F7 ──► E6 activation
```

**Critical path:** F1 and F2, then counsel's answers (L-series), then P2 to P4, and in parallel F3 to F5 to the H-series. Engineering (section 3) is **off** the critical path except for activation of E4 to E7 and E11, so it should run now.

**Suggested order for the next four weeks:**
1. You: F1, F2 (decide this week).
2. ENG: E1, E3, E10, E9, E11, E12 (no dependencies), then E5, E6, E7 mechanisms, then E4.
3. ENG: E8 skeleton once F1 exists.
4. You: F3 to F5 as the pilot site is chosen; counsel works on L1 to L10 in the order L1, L2, L4, L6 first because they gate configuration.

## What this breakdown does not do

It does not decide any legal question, choose any guardian-verification method or retention period, send any notice, treat green CI as clinical or regulatory approval, or merge or deploy anything. Dates and costs are not estimated because none has been checked with counsel, a regulator, a laboratory or a hospital.
