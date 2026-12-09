# GEPER: India compliance engineering, acceptance record

Status of this document: an engineering record of what was built and what was run, for review. **It is not a legal opinion and does not state that GEPER complies with the DPDP Act 2023, the DPDP Rules 2025, the CERT-In Directions or any other law.** Applicability, adequacy and the wording of notices are for Indian counsel and the organisation's Legal/Privacy function. No production system was touched and nothing was deployed or merged.

Pull requests (all drafts): #68 (audit coverage and breach impact), #70 (guardian consent, deadlines, breach ledger, security tests; stacked on #68), and the PR that carries this file (stacked on #70). PR #67 (compliance pack) was already merged.

## 1. Completed engineering tasks

| # | Task | Result |
|---|---|---|
| 1 | Audit coverage | Every one of the 53 GET routes writes an audit row or is on an 8-entry exempt list, each with a reason. A census test fails on any silent route. 11 reads that were deliberately unaudited are now audited. |
| 2 | Breach-impact identification | `python -m scripts.compliance.breach_impact` identifies patients (confirmed and possible) and staff from audit rows, lists refused attempts, and **fails loudly** on any row it cannot map. |
| 3 | Guardian consent | Migration 0028, DAO, 8 routes, gates on consent, portal requests and portal enrolment. |
| 4 | Request deadlines | Migration 0029; per-kind periods; 90 days binds grievances only; timelines published to the patient. |
| 5 | Operational breach reporting | Migration 0030; 11 routes; prepare, separate approver, record submission and acknowledgement, affected-person notice delivery. Nothing is transmitted. |
| 6 | Production security readiness | Verified locally: anonymous-caller census over every route, cookie flags, access control and ledger privileges, encrypted backup and restore round trip. Not verifiable here: see section 8 and `docs/india_readiness/28_SECURITY_READINESS.md`. |
| 7 | Testing | Section 9. |

## 2. Files and migrations changed

Migrations (each with a rollback file, embedded in `clinical/schema.sql` with its checksum):

* `0028_guardian_consent.sql`: 4 tables, `consents.authorised_by`.
* `0029_data_principal_request_periods.sql`: 1 table; the single 90-day CHECK is replaced by a window (grievance at most 90 days, other kinds at most 365).
* `0030_breach_reporting_workflow.sql`: 6 tables.

Code: `clinical/data_access.py`, `clinic_endpoints.py`, `portal_endpoints.py`, `review_endpoints.py`, `endpoints.py`; `scripts/compliance/breach_impact.py`.
Tests: 7 new files (`test_india_audit_coverage`, `_breach_impact`, `_guardian_consent`, `_request_deadlines`, `_breach_workflow`, `_api_security`, `_backup_restore`) and updated pins in 14 existing test files plus the data11 seeder (section 9).
Docs: `docs/india_readiness/28_SECURITY_READINESS.md`, `29_ENGINEERING_IMPLEMENTATION.md`, cross-reference notes in docs 20, 22, 26 and README, the DBA runbook rows for 0028-0030.

## 3. API endpoints covered

22 new routes (route census 118 to 140):

* Guardian consent (staff): `GET`/`PUT /clinic/guardian-consent-policy`; `POST /clinic/patients/{patient_id}/guardians`; `POST`/`GET /clinic/patients/{patient_id}/guardian-authorisations`; `POST /clinic/guardian-authorisations/{id}/verification`; `POST /clinic/guardian-authorisations/{id}/withdrawal`; `GET /clinic/guardian-reconsent-due`.
* Deadlines: `GET /portal/me/request-timelines` (patient); `GET`/`PUT /review/data-principal-request-periods` (staff).
* Breach ledger (staff, `/review`): `GET`/`POST /breach-incidents`; `GET /breach-incidents/{id}`; `POST .../evidence`, `.../affected`, `.../reports`, `.../notice-deliveries`; `GET .../notice-worklist`; `POST /breach-reports/{id}/decision`, `.../submission`, `.../acknowledgement`.

Modified behaviour: `POST /clinic/patients/{id}/consents` (409 for a minor without authorisation), `POST /portal/me/requests` (403 for a minor's account), patient enrolment.

## 4. Audit coverage results

* 53 GET routes: 45 audited, 8 exempt with reasons (service banner, probes, caller's own identity, public catalogue, retention policy, renderer status).
* Success path exercised with real synthetic data, with resource ids, for staff and portal routes; cross-organisation refusals are written in the **caller's** organisation; an Auditor-only account reading a patient gets 403 and a `denied` row.
* Audit integrity: no application role (`clinical_app/web/worker/auth/retention`) holds UPDATE, DELETE or TRUNCATE on `audit_log`, `breach_*` ledger tables or the guardian event tables (tested).
* Local result: 5 tests (audit coverage) pass.

## 5. Guardian-consent implementation

Policy as data, per organisation, versioned: age of majority (default 18), mode `enforce`/`record_only`/`off`, verification required, accepted methods, separate verifier, validity days, legal basis note. Fail closed by default (no accepted method is built in, an unknown date of birth is refused under `enforce`). Guardian records hold a relationship and a **reference** to evidence, never an identity number. Authorisations are pending until verified by a different person, can be rejected or withdrawn (withdrawal cascades to the consents they backed), and every step is an append-only event. **No verification method is chosen, endorsed or claimed sufficient.** Local result: 16 tests pass.

## 6. Request-deadline verification

Grievance default and ceiling 90 days (DAO and database); other kinds default 30 days (an engineering default, not statutory), organisation-configurable 1 to 365 days with a recorded basis, as new versions; the due date is fixed when a request is recorded; published to the patient without the internal basis note. Boundary tests: due exactly now is not overdue, one second later is; a 30-day kind is overdue while a grievance of the same age is not; a closed request is never overdue; grievance 90 accepted and 91 refused in the database, 365/366 for other kinds. Local result: 38 deadline tests plus the 33 existing request tests pass. Two existing assertions that encoded the indiscriminate 90 days were changed to the new behaviour and say so.

## 7. Breach workflow test results

43 tests pass locally: clocks pinned to `scripts/compliance/breach_clock.py` and field sets to `breach_notices.py`; Rule 7 flagged not in force before 13 May 2027 and in force after; a report cannot be approved by its preparer; only an approved report can be recorded as submitted; an acknowledgement needs a reference and a prior submission; overdue and late derived from recorded times with exact-boundary tests; evidence by hash only; a foreign-organisation patient refuses the whole batch; the notice must be approved before deliveries can be recorded; audit rows never carry the free text; no UPDATE/DELETE on any ledger table; full HTTP flow with two people. **No route or job transmits anything**, and a test pins that no breach route is named send, transmit or dispatch.

## 8. Security test results

Passing locally (synthetic data, disposable PostgreSQL): all non-public routes refuse an anonymous caller with 401/403 (7 tests in `test_india_api_security.py`, including cross-cookie and cookie flags `Secure; HttpOnly; SameSite=Strict`); encrypted backup and restore reproduces every table's count and digest, RLS flags, policies and privileges (`test_india_backup_restore.py`). One real defect was found by the existing bound-role census and fixed: a locking read on an append-only table the request role cannot UPDATE.

**Not verified, because it needs the real environment** (listed in doc 28): TLS and HSTS on the deployed endpoint (the probe exists and is tested against a local stand-in), encryption at rest, the production backup schedule and a production restore drill, monitoring and alerting, host and image vulnerability scanning, and an external penetration test. The DAO tests for the new features run as the test superuser; privilege sufficiency for the request role is covered by the existing bound-role suites and by CI, not by a dedicated bound-role end-to-end test of the new flows (a gap).

## 9. Full CI status

Local targeted runs, all on a disposable PostgreSQL, with the structural, migration, data11 and isolation suites re-run after the pin updates. Pins updated, none weakened or skipped: handler census 104 to 126, route census 118 to 140, staff-route probe list 97 to 118 (944 refusal probes), table census 44 to 55, migration ledger 27 to 30, composite-key exemptions for four event tables, DBA runbook rows. Known environment-only failure locally: `test_stab_data11_application_cutover::...::test_two_tenants_through_one_application_never_see_each_other` (also fails on a tree without these changes). The full clinical suite takes hours and is run by CI.

CI on the pull requests, read from the GitHub check runs on the current heads (not from local runs):

| PR | Head | clinical PostgreSQL | geper | kim_pipeline | shared | ruff | mypy | pip-audit | deployment files | gitleaks |
|---|---|---|---|---|---|---|---|---|---|---|
| #68 audit and breach-impact | cdc7d79 | pass: 6986 passed, 1 skipped (two runs) | pass | pass | pass | pass | pass | pass | pass | **fail** |
| #70 guardian, periods, breach workflow | 0577200 | pass: 7093 passed, 1 skipped (a second, duplicate run was cancelled) | pass | pass | pass | pass | pass | pass | pass | **fail** |
| #71 this record | 6941a28 | pass: 7093 passed, 1 skipped (two runs) | pass | pass | pass | pass | pass | pass | pass | **fail** |

The one skipped test is `test_w171_compose_and_secrets.py:755`, a documented local-only test that needs files owned by uid 0 and cannot run on the unprivileged CI runner. It is skipped by the repository's own rule, not by this work.

How the clinical job got to green, so the history is not hidden: the first full run of #68 failed two tests (`test_get_exceptions_cross_org_read_blocked`, `test_a_denials_only_wrapper_cannot_be_given_a_success_declaration`), fixed at the cause in cdc7d79. The first full run of #70/#71 failed 18 tests and errored 244 setups, all caused by this work: the pre-cutover `clinical_app` role used by older test modules held no grants on the new tables, migration 0028's post-condition read a privilege-filtered catalogue view, an over-long or NUL reason on a guardian route returned 500, and several pinned censuses had not been updated. These were fixed at the cause in 0577200 (merged into #71 as 6941a28); no test was skipped, weakened or deleted. The passing counts above are the re-runs after those fixes.

**Gitleaks fails on all three PRs and is not resolved.** Two findings, both in commit 6a1d812 on `claude/qa-bug-003-audit-log-anchoring` (PR #69), which none of these three branches contains. The CI job scans every ref (`gitleaks detect` defaults to all branches), so it finds that commit from any PR. Findings (fingerprints, no value printed):

* `6a1d81217279754fdd1deb22621cc1e2a41d4ab3:clinical/tests/test_audit_anchor_config.py:private-key:160`
* `6a1d81217279754fdd1deb22621cc1e2a41d4ab3:clinical/tests/test_audit_anchor_publish_verify.py:generic-api-key:380`

Classified by structure: line 160 is a test that searches the repository for the PEM header text (the finding is the search string, not a key); line 380 is `key_id, algorithm = "key-1", ...`, a key identifier. The branch generates its test keys at run time and holds no PEM body in any added line. Both are synthetic. The branch tip (2600d04, later) already rewrites both lines, and gitleaks v8.30.1 run locally on that tip finds nothing; only the history of 6a1d812 is flagged. No allow-list entry was added and Gitleaks was not disabled. Resolving it needs an owner decision on #69 (rewrite that branch's history, or approve two exact allow-list entries); see the covering report.

**A green result is not clinical or regulatory approval.**

## 10. Remaining code-level blockers

* Gitleaks is red on #68, #70 and #71 because of two synthetic-fixture findings in the history of another branch (#69); it needs the owner decision described in section 9 before any of the three can be called fully green.
* A bound-role (`clinical_web`) end-to-end test of the guardian and breach flows.
* A UI for the new staff and patient surfaces (the timelines are served by API; no front end was in scope).
* A concurrent double-verify of one authorisation surfaces as a database unique violation rather than a friendly 409.
* The CERT-In report content set is a minimal engineering set; the official form's fields must be mapped once counsel confirms them.

## Separation: what is NOT engineering

External legal decisions (counsel): whether the Fourth Schedule exemption covers a hospital's minor patients and how far; what counts as verifiable guardian consent; the response period for access, correction, erasure, withdrawal and nomination requests; whether a given event is a reportable CERT-In incident or a personal-data breach; the wording of notices.

Production deployment (operator, with approval): TLS and HSTS at the terminator, encryption at rest, backup schedule and restore drills, monitoring and log retention (CERT-In 180 days in India), scanning, penetration testing, key custody, running the migrations after DBA review. None of this was done or is claimed.
