# 14. India deployment readiness dashboard, and what stops a pilot and a launch

**Verdict (2026-12-08): GEPER is NOT ready for a supervised clinical pilot, and NOT ready for commercial launch in India.** The
engineering that can be done without outside parties is largely in place or in review. What remains is held by a laboratory
partner, a clinical geneticist, counsel, the regulator and data owners, as listed below.

Nothing here claims NABL accreditation, ISO 15189 conformity, CDSCO classification or licence, clinical validation, complete
ACMG/AMP support, DPDP compliance, or GenomeIndia data-use permission.

## 1. Dashboard by phase

| Phase | Engineering status | Overall status | Blocking item | Detail |
|---|---|---|---|---|
| 1 ACMG/AMP | 26 of 28 criteria evaluable (17 from data, 9 from lab-asserted reviewed evidence); 2 unavailable (PP2, PP5); none claimed complete | **PARTIAL** | CLIN review (C-1, C-4) | doc 02, PR #61 |
| 2 Indian genomics | GI-DB gate, dataset validator, manifest, source register; gnomAD SAS and 1000 Genomes SAS in use | **BLOCKED** for GenomeIndia | DBT permission (D-1) | doc 01, PR #62 |
| 3 Clinical validation | Framework, statistics, empty criteria file, post-installation checklist | **BLOCKED** | Laboratory partner (F-2, B-1–B-6) | docs 03, 09, PR #63 |
| 4 DPDP | s.11 summary; tracked requests with 90-day clock; opt-in refusal after withdrawal; breach runbook | **PARTIAL** | Legal L-1–L-8; founder F-3, F-4 | docs 06, 10 |
| 5 NABL / ISO 15189 | Map, citation register, audit, retention locks, legal holds, two-person approval | **PARTIAL** | Lab SOPs and licensed-standard check (B-7, B-9) | doc 05 |
| 6 CDSCO | Preliminary assessment and questions for counsel | **BLOCKED** | Intended use (F-1); counsel (R-1–R-3) | doc 04 |
| 7 Clinical integration | Order → sample → run → interpretation → two-person review → release → portal works end to end; render gate added | **PARTIAL** | Unified module decision (F-6) | doc 07 |
| 8 Deployment | Auth, MFA, tenant isolation, audit, readiness probe | **PARTIAL** | TLS, backups, scanning, monitoring (doc 13) | doc 13 |

## 2. Counts (computed from the status column of docs 12 and 13)

| | IMPLEMENTED | PARTIAL | BLOCKED | NOT STARTED |
|---|---|---|---|---|
| Deployment checklist (doc 13, 41 items) | 5 | 19 | 3 | 14 |
| External dependencies (doc 12, 40 items) | 0 | 0 | 33 | 7 |

## 3. What prevents a supervised pilot

In order. Each must be closed before a single patient sample is reported through GEPER, even under supervision.

1. **No laboratory partner.** Without one there is no wet lab, no validation data, no NABL scope, no SOPs, and no qualified people to
   approve reports (F-2).
2. **No validation evidence.** V-1 (accuracy against GIAB), V-2 (precision), V-6 (negatives) and V-7 (installation verification) have
   not been run; acceptance criteria have not been set by a laboratory director. The tooling exists (PR #63); the evidence does not.
3. **Regulatory position unknown.** Whether the pilot itself needs a CDSCO test licence or performance-evaluation permission depends on
   an intended use that has not been fixed and an opinion that has not been obtained (F-1, R-1, R-2).
4. **No independent clinical review** of the classification logic (C-1) or concordance study (C-2).
5. **Deployment basics missing:** TLS, scheduled encrypted backups with a tested restore, an image scan, monitoring and alerting
   (doc 13 S-5, B-1, B-2, S-7, M-2).
6. **DPDP decisions outstanding** that the pilot cannot run without: the consent notice and its version on each consent (L-3, G-6),
   the withdrawal recording policy (F-3), a named grievance contact (F-4), the hospital's processor list (H-2).
7. **Retention cannot be operated** until Legal rules on minors and on erasure versus retention (L-1, L-2).

## 4. What additionally prevents a commercial launch

1. CDSCO licence on the route counsel advises (MD-7/MD-9 or other), with a QMS (ISO 13485 / Fifth Schedule), an IEC 62304 software
   lifecycle file and an ISO 14971 risk file (R-3, F-7).
2. NABL accreditation of the partner laboratory with GEPER in scope, and half-yearly LIS verification in operation (B-6).
3. V-4 (Indian cohort) and V-5 (EQA) evidence.
4. A penetration test and a capacity measurement at commercial volume (S-8, I-4).
5. Processor contracts and the breach-notification chain (L-4, L-5).
6. Optional but expected for Indian interpretation: written DBT permission for GenomeIndia frequencies (D-1).

## 5. Pre-existing test failures (not regressions)

Measured in this container on the base branch and on each PR branch, with identical results:

* `geper/tests/test_c3_grch37_full_engine.py` and `geper/tests/test_negative_result_subprocess.py`: the engine-driver subprocess
  cannot start in this container.
* `clinical/tests/test_verify_data11_privileges_and_bypass.py` (and related privilege tests that log in as `clinical_app`): the
  private PostgreSQL used here has no login password for the retired `clinical_app` role. These run in CI.
