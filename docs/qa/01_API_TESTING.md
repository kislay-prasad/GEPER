# 01 · API Testing

**Scope:** every backend HTTP endpoint of the clinical service (`clinical.app`, 108 operations in the generated OpenAPI) plus the Kim/GEPER processing API suites.
**Method:** black-box over the *real* FastAPI app and a *real* PostgreSQL 16 (disposable cluster), driven by `qa/clinical_api/test_qa_api_probe.py`; plus the repository's own suites (see §4).
**Verdict:** PASS with 2 findings (QA-BUG-001, QA-BUG-002). Not clinical validation.

## 1. Test cases and results

| ID | Scenario | Expected | Result |
|---|---|---|---|
| API-01 | Every protected route (96 of 108 operations) called with no session, empty body | 401 or 403, never 200/500 | **PASS** (96/96) |
| API-02 | Correct status codes: login 204, logout 2xx then session dead (401), registration 201, forbidden role 403, unknown id 404/422 | as stated | **PASS** |
| API-03 | Missing fields, wrong types, `extra` fields, empty strings on patient / sample / QC / login bodies | 400/422, never 500, never silent accept | **PASS** (one exception, QA-BUG-001) |
| API-04 | Malformed JSON, non-JSON content-type, 100 000-char fields, NUL byte | 4xx, no 500 | **PASS** (login answers a generic 401 for a non-JSON body instead of 415/422: acceptable, no information leak) |
| API-05 | Pagination bounds (`limit` −1 / 0 / 10⁹ / "abc", negative `offset`) | 200 clamped or 4xx | **PASS** (limit clamped ≤ 1000) |
| API-06 | Unknown / malformed ids on review, lab, order routes (`/review/reports/{uuid}/*`, `/lab/samples/{uuid}/qc`) | 404/403/422, never 500 | **PASS** |
| API-07 | Error body shape: generic `{"detail": ...}`, no stack trace, no SQL text | yes | **PASS** |
| API-08 | Authorisation per route (anonymous / wrong role / wrong tenant) | refused | **PASS** — see 02 and 08 |

## 2. Findings from this area
* **QA-BUG-001 (Medium)** a date of birth in the future (`2999-01-01`) is accepted with `201`. Pinned by an `xfail(strict)` test (`test_future_date_of_birth_is_rejected`), which will turn red when fixed.
* **QA-BUG-002 (Medium)** registering the same name + date of birth + sex twice yields two patient rows (both `201`). See 03.

## 3. Not covered
Routes of the *platform operator* app (`clinical.platform_app`) were exercised only through the existing suite (§4), not by new probes. No external DAST scanner was run.

## 4. Existing automated coverage re-run in this cycle
`clinical/tests` (261 files; HTTP files `test_*_http*.py`, `test_*_endpoints*.py`, `test_portal_endpoints_http.py`, `test_exception_endpoints_http.py`), `geper/api/tests`, `kim_pipeline/tests` (API tests). Totals are in `TEST_EXECUTION_REPORT.md`.

**Re-run:** `CLINICAL_TEST_DSN=… CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 python -m pytest qa/clinical_api -rA`
