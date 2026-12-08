# 03 · Patient & Hospital Management

**Method:** `qa/clinical_api/test_qa_api_probe.py` over real app + DB; existing onboarding / tenancy / consent suites.
**Verdict:** PASS on isolation and onboarding; **2 defects** in patient data quality (QA-BUG-001, QA-BUG-002).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| PAT-01 | Orderer registers a patient | 201 + `patient_id` | **PASS** |
| PAT-02 | Retrieve one patient / list patients (paged) | 200, only own hospital | **PASS** |
| PAT-03 | Update patient | *no update route exists* (patients are create/read only; `disabled` flag only) | **N/A — recorded** |
| PAT-04 | Bad sex code, bad / impossible date (`1990-02-30`), empty name, NUL byte, 100k name, `org_id` smuggled in body | 400/422 | **PASS** |
| PAT-05 | Date of birth in the future | 422 | **FAIL — QA-BUG-001** |
| PAT-06 | Duplicate record: same name + dob + sex registered twice | 409 / warning | **FAIL — QA-BUG-002** (two rows, both 201; no unique constraint or fuzzy match) |
| ISO-01 | Hospital B reads hospital A's patient by id | 403/404, no data | **PASS** |
| ISO-02 | B reads A's consents / genome map / chromosomes | 403/404 | **PASS** |
| ISO-03 | B records a consent on A's patient | 403/404 | **PASS** |
| ISO-04 | B lists patients | only B's (A's absent) | **PASS** |
| ISO-05 | B places an order naming A's patient + consent | refused | **PASS** |
| ISO-06 | Tenant switching via `org_id` in body / query / `X-Org-Id` header | ignored / refused | **PASS** |
| ISO-07 | Administrator reads clinical data | 403 (administering staff ≠ clinical access) | **PASS** |
| ONB-01 | Organisation onboarding, invitations, activation, suspension, step-up | per design | **PASS** via existing suites `test_onb_http_*`, `test_onb_db_*` (WP1–WP9) |
| REL-01 | Patient ↔ consent ↔ order ↔ sample relationships | FK-enforced, same-org | **PASS** via existing `test_clinical_domain`, `test_consent_*`, migration `0007_order_test_same_org` tests; FK/CHECK/NOT NULL violations reproduced in DB-01 |

## Findings
* **QA-BUG-001** future DOB accepted. *Fix:* reject `dob > today` in `create_patient` (`clinical/data_access.py`).
* **QA-BUG-002** no duplicate detection. *Fix:* decide a policy (hard 409 on exact match within org, or soft warning + override with audit); add a supporting index.

## Not covered
Patient *update/merge* flows (no API), MRN/identifier uniqueness (no such field), consent withdrawal side-effects at scale.
