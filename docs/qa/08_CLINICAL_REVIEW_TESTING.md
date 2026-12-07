# 08 · Clinical Review Testing

**Method:** HTTP probes in `qa/clinical_api/test_qa_api_probe.py` (permissions) and `qa/pipeline/test_qa_report.py` (sign-off guard); workflow behaviour from the existing suites `test_phase_6_*`, `test_w168_review_workflow`, `test_w175_concurrent_approval`, `test_w176_signoff_state`, `test_stab_data06_release_vs_retraction`, `test_stab_rpt04_post_retraction_review`, `test_w122_retraction`, `test_approval_hash_timezone`, `second_approver` support.
**Verdict:** PASS on permissions; workflow transitions PASS at data-access level (see limits).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| REV-01 | Report approval | Approver only; records approver, document hash, time | **PASS** (existing) |
| REV-02 | Rejection / return | Approver; requires reason **and** required corrections (`ReturnRequest`) | **PASS** (existing) + body validation |
| REV-03 | Correction request → resubmission | return puts report back to preparer; revision chain preserved | **PASS** (existing `test_phase_6_review_methods`) |
| REV-04 | **Reviewer permissions** — 6 non-approver roles (Orderer, Lab technician, Interpreter, Administrator, Auditor, Legal & Privacy) × `approval`, `return`, `release`, `final-report`, `concurrence` | never 200 (403/404/422) | **PASS** (30/30) |
| REV-05 | Unauthorised users cannot approve | anonymous → 401/403; wrong tenant → refused | **PASS** |
| REV-06 | Separation of duties: preparer (or any claim author) cannot approve own report; Administrator cannot grant themselves `Approver`; granting Approver needs basis + fresh MFA code | enforced | **PASS** via existing suites and the role matrix; **no database-level backstop for "preparer ≠ approver"** (documented in `TENANT_PLANE_KNOWN_LIMITATIONS.md`) |
| REV-07 | **Approved report cannot be silently modified** | content hash mismatch detected; content-immutability trigger; retraction is a new, audited, reviewable act | **PASS** — `test_content_immutability_trigger`, REP-07/08 |
| REV-08 | Concurrent approvals of one report | exactly one wins | **PASS** (existing `test_w175_concurrent_approval`) |
| REV-09 | Unknown report ids | 404/403/422, never 500 (as Approver) | **PASS** |
| REV-10 | Sign-off of a run with no sample identity or incomplete result | refused (`SignoffError`) | **PASS** (`structural_completeness_problems`) |
| REV-11 | Retraction: propagation to portal, legal hold, two-person release of a hold | per design | **PASS** via existing suites; the `Legal and Privacy` two-person path is "not exercised over HTTP" per the project's own limitations |

## Limits
* A full black-box HTTP journey *submit → approve → release → portal visibility* needs a report row, which no public route creates; it was verified at the DAO / SQL level only.
* The clinical validity of review decisions is outside QA scope.
