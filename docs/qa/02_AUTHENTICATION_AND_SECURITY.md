# 02 · Authentication & Security

**Method:** `qa/clinical_api/test_qa_api_probe.py` (real app + real DB, MFA and password policy switched **on** via the clinical suite's own markers) plus the repository's auth / tenancy suites.
**Verdict:** PASS. No authentication or isolation defect found. One observation (QA-FINDING-003, audit table owner can rewrite).

| ID | Scenario | Expected | Result |
|---|---|---|---|
| SEC-01 | Login + logout; session invalid after logout | 204, then `/auth/me` = 401 | **PASS** |
| SEC-02 | Wrong password vs unknown user | **identical** 401 body (no user enumeration) | **PASS** (byte-identical) |
| SEC-03 | Missing / wrong TOTP second factor | 401 | **PASS** |
| SEC-04 | 12 consecutive wrong passwords, then the right one | account locked / throttled (right password refused) | **PASS** |
| SEC-05 | Expired session (expiry moved into the past in DB) | 401 | **PASS** |
| SEC-06 | Forged / empty / oversized / SQL-ish session cookie | 401 | **PASS** (6 variants) |
| SEC-07 | Malformed login bodies (type confusion, 100k email, bad org id) | 400/401/422, no 500 | **PASS** |
| SEC-08 | Anonymous access to all 96 protected routes | 401/403 | **PASS** |
| SEC-09 | Role gating: patient registration by each of 7 roles | only Orderer → 201; the other 6 → 403 | **PASS** |
| SEC-10 | Cross-hospital: user of hospital A logs in naming hospital B | 401 | **PASS** |
| SEC-11 | Hospital-to-hospital isolation (see 03 §ISO) | no leakage | **PASS** |
| SEC-12 | SQL injection / XSS / traversal strings (`' OR '1'='1`, `'; DROP TABLE patients;--`, `pg_sleep`, `<script>`, `../../etc/passwd`, 1 500-char) in body, query and path | stored verbatim or rejected, tables intact, no 500, no delay | **PASS** (8 payloads × 3 vectors) |
| SEC-13 | Patient name / DOB / password / TOTP secret in server logs (DEBUG) | absent | **PASS** (server loggers; HTTP-client logger excluded) |
| SEC-14 | Passwords / TOTP secret in audit table | absent | **PASS** |
| SEC-15 | App DB roles cannot UPDATE / DELETE / TRUNCATE `audit_log` | no privilege | **PASS** (5 roles) |
| SEC-16 | Table owner / superuser cannot rewrite `audit_log` | refused | **FINDING** QA-FINDING-003 (no trigger; owner can) |

## Findings
* **QA-FINDING-003 (Medium–Low, hardening):** `audit_log` is protected by grants only. A DBA / owner connection can `UPDATE` or `DELETE` audit rows (no immutability trigger, no hash chain). Mitigation: trigger raising on UPDATE/DELETE/TRUNCATE for all roles except a documented break-glass, and/or periodic hash-chained export to WORM storage. Pinned as `xfail(strict)`.

## Existing suites re-run (selection)
`test_closure_auth14_password_policy`, `test_closure_auth15_mandatory_mfa`, `test_b11_*` (bound-role / cross-tenant), `test_stab_data11_isolation_review`, `test_onb_http_*`, `test_onb41_parameter_logging_guard`, origin-guard and session-token tests.

## Not covered
TLS / reverse-proxy header behaviour (needs the deployed stack: `docs/DEPLOYMENT_SECURITY_HEADERS.md`), SSO, brute-force from many IPs, timing side-channels, third-party penetration test.
