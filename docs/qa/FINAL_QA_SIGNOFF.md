# GEPER — Final QA Sign-off

**Scope:** backend (clinical platform API + DB, GEPER interpretation engine, Kim pipeline, bridge). Commit `29eac0c` + QA pack. Date 2026-12-07.

> **QA passing does not mean GEPER is clinically validated.** Clinical accuracy and clinical workflow approval require qualified clinical reviewers. This sign-off is software-verification evidence only.

## Overall QA position
**CONDITIONAL — ready for a controlled pilot / staging deployment, not ready for unrestricted clinical use.**
~15 150 automated tests were run; **no High-severity defect was found**, authentication, role gating, hospital-to-hospital isolation, injection resistance, QC gating, "VUS is never negative" and report integrity held under test. Open items below must be closed or consciously accepted first.

## READY (verified in this cycle)
* Authentication: MFA login/logout, lock-out, session expiry, forged cookies, no user enumeration.
* Authorisation: all 96 protected routes refuse anonymous callers; role gates for patient, lab, review routes; only Approver can approve/return/release; preparer ≠ approver and no self-grant of Approver (existing suites).
* **Hospital data isolation** over HTTP and at DB level (no cross-tenant read/write found).
* Input handling: bad/malformed/hostile input never causes a 500, SQL injection payloads inert.
* FASTQ validation (single/paired, corrupt, truncated, mismatched mates) and VCF parsing (malformed, symbolic, truncated).
* QC gate and outcome logic: failed/missing/contradicted QC and unattested caller never yield a negative; **VUS-only is never reported negative**; negative reports carry scope + not-a-clearance wording.
* Report integrity hash detects any clinical-content change; reviewed reports are not overwritten on resume; changed inputs invalidate checkpoints.
* Database: constraints, rollback, application roles cannot edit audit log, backup→restore round-trip identical.
* Logs: no patient name/DOB/password/TOTP secret in server logs or audit rows.

## NOT READY / MUST FIX OR ACCEPT BEFORE CLINICAL USE
| # | Item | Why |
|---|---|---|
| 1 | QA-BUG-001 future date of birth accepted | data quality; trivial fix |
| 2 | QA-BUG-002 duplicate patients not detected | wrong-record risk; needs a matching policy |
| 3 | QA-BUG-005 C3 real-engine end-to-end gate is red (17 errors) | the only full real-engine + sign-off test cannot go green; fixture/rule decision needed (protected files) |
| 3b | QA-BUG-010 failed QC can be reversed to passed with one call | require a reason and a second role, or block the reversal |
| 4 | QA-FINDING-003 audit log rewritable by table owner | add immutability trigger / WORM export for evidentiary logging |
| 5 | **Not exercised here:** real alignment + variant calling, real model inference, live evidence databases, GPU/RAM of models, long-running and high-load behaviour, live crash/resume | must be run on a staging stack with real tools, weights, network and GPU |
| 6 | Human review of final PDF layout and wording | not done by QA |
| 7 | QC thresholds (30× / 90 % at 20× / Q30 85 %) are unapproved placeholders; Kim never produces `bases_at_20x`, so a Kim-only run can never reach a clean negative | laboratory-owner decision |

## Lower-priority (track, not blocking)
QA-OBS-004 (no IP on data-change audit rows) · QA-OBS-006 (login p50 1.2–1.6 s under 10 simultaneous logins) · QA-OBS-007 (VCF parser RAM ≈ 0.54 KB/record) · QA-OBS-009 (unknown ACMG class treated non-reportable) · QA-ENV-008 (document `pip install -e .`).

## Recommended next steps
1. Fix 1, 2, 4 (small, local); decide 3 and 7.
2. Run the staging drill: freebayes + weights + network; kill/resume chaos; load test with `idn08_load_harness`; GPU/RAM profile.
3. Hand the generated reports and the `docs/review/CLINICAL_VALIDATION_PROTOCOL.md` to qualified clinical reviewers for concordance and workflow approval.

| Role | Name | Signature | Date |
|---|---|---|---|
| QA | | | |
| Clinical reviewer | | | |
| Product owner | | | |
