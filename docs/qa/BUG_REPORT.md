# GEPER QA — Bug Report

Severity scale: **High** = patient-safety / data-breach risk · **Medium** = data-quality or integrity gap, workaround exists · **Low** = hardening / observation.
All items were reproduced in this cycle on commit `29eac0c` (branch base) in a disposable environment (Python 3.12/3.13, PostgreSQL 16, CPU only). **No High-severity defect was found.**

| ID | Severity | Area | Title | Status |
|---|---|---|---|---|
| QA-BUG-001 | Medium | 03 Patient | Date of birth in the future is accepted | **Fixed** — `create_patient` refuses a date after today (UTC clock, no tolerance) or more than 150 years back (HTTP 400); regression `clinical/tests/test_qa_bug_001_date_of_birth_bounds.py`, QA probe now a normal test |
| QA-BUG-002 | Medium | 03 Patient / 09 DB | No duplicate-patient detection | Open — pinned by `xfail(strict)` test |
| QA-FINDING-003 (tracked as QA-BUG-003) | Medium–Low | 02 Security / 11 Audit | `audit_log` is not tamper-proof against the table owner | **PARTIALLY FIXED** — migration 0028 triggers + signed external anchoring built and tested; **not closed**: no real immutable store, signing key, or DBA/security review yet (`docs/AUDIT_LOG_INTEGRITY.md` §7) |
| QA-BUG-010 | Medium | 05 QC / 08 Review | A failed-QC sample can be flipped back to passed with one plain call | Open |
| QA-BUG-005 | Medium | 04 Pipeline | Protected C3 full-engine tests error (17) — fixture feeds sites-only VCF, sign-off refuses | Open — carried from repo's own report, reproduced |
| QA-OBS-004 | Low | 11 Audit | Data-change audit rows have no source IP | Open (decision needed) |
| QA-OBS-006 | Low | 10 Performance | Login p50 ≈ 1.6 s with 10 simultaneous logins on 4 vCPU | Open (capacity planning) |
| QA-OBS-007 | Low–Medium | 10 Performance | `VCFParser.parse()` holds all records in RAM (≈ 0.54 KB/record) | Open |
| QA-OBS-009 | Low | 06 Interpretation | Unrecognised ACMG class string is treated as *non*-reportable | **Fixed** — only exact `Benign` / `Likely Benign` are left out of the reportable count; regression `geper/tests/test_qa_obs_009_unknown_acmg_class_is_reportable.py` |
| QA-ENV-008 | Info | Setup | Fresh checkout needs `pip install -e .` or two Kim subprocess tests fail with `No module named 'shared'` | Doc fix |

---

## QA-BUG-001 · Future date of birth accepted  *(Medium)*
**Where:** `POST /clinic/patients` → `DataAccess.create_patient` (`clinical/data_access.py`, ~line 7105: only `date.fromisoformat` is checked).
**Steps to reproduce**
1. Log in as an account holding role `Orderer` (cookie `clinical_session`).
2. `POST /clinic/patients` with `{"name":"Future","dob":"2999-01-01","sex":"F"}`.
**Expected:** `422` (DOB cannot be after today; ideally also an upper age sanity bound).
**Actual:** `201 {"patient_id": "…"}`; the row is stored.
**Impact:** wrong age-dependent logic, impossible patient on a clinical report.
**Status: FIXED.** `DataAccess.create_patient` now refuses a date of birth later than today (UTC, the injected clock; no tolerance) or more than `PATIENT_MAX_AGE_YEARS` (150) years back (exact to the day; the longest verified human lifespan is 122 years), as a `ValueError` the endpoint returns as 400. **Test:** `qa/clinical_api/test_qa_api_probe.py::test_future_date_of_birth_is_rejected` (the `xfail` marker is removed) and `clinical/tests/test_qa_bug_001_date_of_birth_bounds.py`. **Known boundary, UNRESOLVED PRODUCT ISSUE (see `docs/review/OPEN_PRODUCT_ISSUE_DOB_TIMEZONE_INDIA.md`), a decision for the product owner and NOT changed here:** the service has no organisation timezone, so a baby born in the first 5.5 hours of a local day in India is refused until UTC reaches that date (pinned by `test_KNOWN_BOUNDARY_…`).

## QA-BUG-002 · Duplicate patient records  *(Medium)*
**Steps:** as an Orderer, `POST /clinic/patients` twice with `{"name":"Asha Rao","dob":"1990-05-04","sex":"F"}`.
**Expected:** `409` (or a warning that requires an explicit, audited "register anyway").
**Actual:** two `201` responses, two distinct `patient_id`s; the DB has no unique/partial index to prevent it.
**Impact:** split clinical history, results attached to the wrong twin record, consent bound to one of two records.
**Test:** `test_duplicate_patient_is_detected` (`xfail strict`). Needs a product decision on the matching rule (exact vs. fuzzy; no MRN field exists).

## QA-FINDING-003 · Audit log can be rewritten by the table owner  *(Medium–Low)*
**Steps:** connect as the schema owner / superuser; `UPDATE audit_log SET action='tampered' WHERE org_id=…;` then `DELETE FROM audit_log WHERE org_id=…;`.
**Expected:** both refused (immutability trigger / hash chain).
**Actual:** both succeed. The five application roles (`clinical_web`, `_worker`, `_auth`, `_app`, `_retention`) are correctly denied UPDATE/DELETE/TRUNCATE — protection is grants-only (`TRIGGERS: []` on `audit_log`).
**Impact:** a DBA or a compromised owner credential can erase evidence of access to genetic data.
**Suggested fix:** `BEFORE UPDATE OR DELETE OR TRUNCATE` trigger that raises for everyone; optional per-row hash chain; ship rows to WORM storage.
**Test:** `test_audit_log_is_tamper_proof_even_for_the_owner` (now a normal test: the trigger refuses the owner's ordinary UPDATE/DELETE). **Status: PARTIALLY FIXED.** A superuser can still disable the trigger; that is *detected* by `clinical/audit_anchor*.py` against external signed anchors, which exist only as tested code (`docs/AUDIT_LOG_INTEGRITY.md`).

## QA-BUG-005 · Protected C3 full-engine tests fail  *(Medium; carried)*
**Steps:** py3.12 venv with CPU torch; `cd geper && pytest -c pytest.ini tests/test_c3_grch37_full_engine.py`.
**Actual:** 17 errors at fixture setup. The real engine finishes (`Successful predictions: 4`, `Failed: 0`) then `signoff.approve()` raises `SignoffError … (sample_identity_missing)` because `geper/tests/c3_grch37_full_engine_driver.py:135` supplies a VCF with no sample column.
**Why it matters:** this is the repo's only real-engine, end-to-end, sign-off-included gate; it is red, so CI cannot be green and the happy path is unproven in CI. The sign-off guard itself is correct.
**Fix options (owner decision, files are protected):** add a sample column to the driver's VCF, or define the rule for sites-only inputs. Already recorded in `docs/review/INFRASTRUCTURE_VERIFICATION_REPORT.md` §6.1.

## QA-OBS-004 · No source IP on data-change audit rows  *(Low)*
`patient_created` has `ip_address = NULL`; `login_succeeded` has the IP. Decide whether traceability requirements need the IP (and user agent) on every row.

## QA-OBS-006 · Login latency under concurrency  *(Low)*
10 simultaneous logins on 4 vCPU: p50 1.2–1.6 s, max ≤ 1.7 s (bcrypt + TOTP). Size workers accordingly or move hashing off the event loop's critical path (the repo already runs handlers off-loop — `test_idn08_handlers_run_off_the_event_loop`).

## QA-OBS-007 · VCF parser memory  *(Low–Medium)*
1 M records → 540 MB peak; 5 M-record genome VCF ≈ 2.7 GB. Use the streaming `iter_variants()` in the orchestrator or document the RAM requirement.

## QA-OBS-009 · Unknown ACMG class is non-reportable  *(Low)*
`reportable_variant_count` was fail-safe for `None` but counted an unexpected string such as `"garbage"` (or `"pathogenic"`, `"VUS"`) as *not* reportable. **FIXED:** only an exact `Benign` / `Likely Benign` is left out; anything else is reportable. Regression: `geper/tests/test_qa_obs_009_unknown_acmg_class_is_reportable.py`.

## QA-ENV-008 · `pip install -e .` missing from the quick-start  *(Info)*
`kim_pipeline/tests/test_offline_mode_and_vep_wiring.py` and `test_vcf_full_pipeline_wiring.py` spawn `main.py`, which imports `shared`. They pass after `pip install -e .` (verified: 25 passed).

## QA-BUG-010 · Failed QC can be silently reversed  *(Medium)*
**Found by:** the end-to-end clinical workflow test `qa/clinical_api/test_qa_e2e_workflow.py` (catalogue → patient → consent → order → place → sample → QC, over HTTP on the real app and a real PostgreSQL).
**Steps:** as a Lab technician, `POST /lab/samples/{id}/qc` with `{"qc_status":"passed"}`; then `{"qc_status":"failed","qc_reason":"re-check"}`; then `{"qc_status":"passed"}` again.
**Expected:** a recorded *failed* verdict is final, or can only be changed by a different person / with a reason and a second approval.
**Actual:** all three calls return `204`; the sample ends as `passed`. `record_qc` (`clinical/data_access.py` ~line 7735) is a plain `UPDATE samples SET qc_status = …`. Each change is audited (3 audit rows), but nothing prevents or flags the reversal and no reason is required to go failed → passed.
**Impact:** "failed QC cannot proceed" is only as strong as the one technician who recorded it.
**Suggested fix:** make a failed verdict terminal (new sample / documented override by a second role), or require `qc_reason` plus a second person for failed → passed.
