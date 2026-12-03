# GEPER internal engineering closure: release-readiness report (2026-12-03)

**Deployment readiness: NOT hospital-ready.** Internal engineering for ONB-41, ONB-51 and ONB-64 is implemented and verified on scratch PostgreSQL only. Nothing was executed on any hospital or production database; nothing was deployed.

## Verification evidence (scratch PostgreSQL, FastAPI 0.141.1)
| Mode | PG 15 | PG 16 | PG 17 |
|---|---|---|---|
| default | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |
| bound roles | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |
| bound roles + MFA | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |
Files: `clinical/tests/test_onb*.py`, `test_verify_data11_migrations_and_rollback.py`, `test_verify_data11_http_surface.py`, `test_privilege_boundary.py`, `test_w126m_*`, `test_w132_structural_guards.py`, `test_idn08_*`, `test_stab_founder_batch3_perimeter_and_privacy.py`. The one skip is pre-existing. Not run locally: the complete clinical, geper and kim_pipeline suites (they run in the single CI run).
Migration 0025 on PG 15, 16, 17: fresh build, upgrade 0024 to 0025 with existing credential rows (hashes `$2b$`, `$2a$`, `$2y$`, `$gs256$`, cost 12, non-ASCII all keep verifying; rows byte-identical), rollback (catalogue equals the state after 0024; credential rows untouched), re-apply reproducible: `clinical/tests/test_onb41_onb51_upgrade_rollback_with_data.py`.

## Security findings and resolutions
1. Plaintext password as a bind parameter can be written to the server log with `log_statement=all`, `log_min_duration_statement>=0`, `log_parameter_max_length_on_error<>0`, and (PG16/17) `auto_explain`; measured on 15/16/17. Resolved in application code (refuses to send a secret into a logged statement; `clinical/parameter_logging_guard.py`) and by documented mandatory DBA settings; the hospital's settings remain unconfirmed (external).
2. ONB-51 first design exposed `user_id` and `ip_address`; redesigned as a five-column definer function (policy unchanged).
3. Rollback of 0025 left per-column ACL entries (found by the new test); fixed.
4. ONB-64: nginx `$host` drops the port and breaks browser writes on non-default ports; documented (`$http_host`).

## Register items
VF-25 (not reproduced, cause unproven; three more clean bound+MFA runs on each of PG15/16/17 add no explanation): OPEN. ONB-53, ONB-72, VF-26: founder decisions, protected files untouched. ONB-55: FIXED AND VERIFIED (application rule; residual stated). ONB-57, ONB-59: NOT VERIFIED (no 0023-level image can be built; Docker scope of ONB-59 not run): unchanged, blockers precisely recorded in their rows. VF-06, ONB-77, ONB-79, ONB-90: FIXED BUT NOT VERIFIED until the CI run of this push is read (status changes only on that evidence). ONB-41, ONB-51, ONB-64: stay OPEN.

## External-only blockers
Independent assessment of 0024 then 0025; hospital DBA review and execution; DBA logging pin; maintenance window and rollout; staging on the hospital PostgreSQL version; the hospital's proxy and SSO; founder decisions (ONB-53, ONB-72, VF-26, reviewer line of `.gitleaksignore`).
