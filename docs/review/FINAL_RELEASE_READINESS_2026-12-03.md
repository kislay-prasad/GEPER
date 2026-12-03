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

## GitHub Actions (the single authorised run)
Branch `c3-ps1-assembly-identity`, head `8ea7c27`, run number 678, id 47001934361, event push (the only run; no pull request was opened because it would start a second run). Jobs: mypy, ruff, geper/ pytest (6208 passed, 26 skipped, 50 deselected), kim_pipeline/, shared/, deployment files, pip-audit, secret scan (843 commits, no leaks): SUCCESS. **clinical/ pytest (PostgreSQL): FAILURE, 5 failed, 6629 passed, 1 skipped.** Cause (mine): five census pins that 0025 changes were not in my local subset (definer-function list in test_callset_migration; three tests in test_verify_data11_privileges_and_bypass with the count 69 -> 80; the 0014-0017 DBA runbook must name the 0025 files). Fixed afterwards in a LOCAL commit and verified by running the ENTIRE clinical suite locally; NOT pushed, because a push starts a second CI run, which the authorisation excludes. Needs: the founder's authorisation of one more run.

## Security findings and resolutions
1. Plaintext password as a bind parameter can be written to the server log with `log_statement=all`, `log_min_duration_statement>=0`, `log_parameter_max_length_on_error<>0`, and (PG16/17) `auto_explain`; measured on 15/16/17. Resolved in application code (refuses to send a secret into a logged statement; `clinical/parameter_logging_guard.py`) and by documented mandatory DBA settings; the hospital's settings remain unconfirmed (external).
2. ONB-51 first design exposed `user_id` and `ip_address`; redesigned as a five-column definer function (policy unchanged).
3. Rollback of 0025 left per-column ACL entries (found by the new test); fixed.
4. ONB-64: nginx `$host` drops the port and breaks browser writes on non-default ports; documented (`$http_host`).

## Register items
VF-25 (not reproduced, cause unproven; three more clean bound+MFA runs on each of PG15/16/17 add no explanation): OPEN. ONB-53, ONB-72, VF-26: founder decisions, protected files untouched. ONB-55: FIXED AND VERIFIED (application rule; residual stated). ONB-57, ONB-59: NOT VERIFIED (no 0023-level image can be built; Docker scope of ONB-59 not run): unchanged, blockers precisely recorded in their rows. VF-06, ONB-79, ONB-90: FIXED AND VERIFIED on run 678 (gitleaks clean, geper job green). ONB-77: FIXED AND VERIFIED on runs 679 and 680 (each 9 of 9 jobs green, clinical 6634 passed, 1 skipped). VF-06: independent reviewer REQUIRED (founder Option B), package prepared, no reviewer named: FIXED BUT NOT VERIFIED (sign-off BLOCKED BY EXTERNAL APPROVAL). ONB-57: no original 0023-level artifact exists; a derived reconstruction passes (5341 passed) but is not the original: NOT VERIFIED. ONB-59: six models VERIFIED with real weights, Evo2 NOT RUN (no GPU): row stays NOT VERIFIED. ONB-41, ONB-51, ONB-64: stay OPEN.

## External-only blockers
Independent assessment of 0024 then 0025; hospital DBA review and execution; DBA logging pin; maintenance window and rollout; staging on the hospital PostgreSQL version; the hospital's proxy and SSO; founder decisions (ONB-53, ONB-72, VF-26, reviewer line of `.gitleaksignore`).


## GitHub Actions run 679 (2026-12-03)

Run 679, id 47046401487, push of ce2b206 to c3-ps1-assembly-identity, 9 of 9 jobs SUCCESS (clinical/ pytest PostgreSQL `6634 passed, 1 skipped` in 45:53; geper/ `6208 passed, 26 skipped, 50 deselected`; kim_pipeline/ `1450 passed, 4 skipped`; shared/ `39 passed, 4 skipped`; ruff, mypy, gitleaks, pip-audit, deployment files green). Local pre-push evidence: clean PG15/16/17 clusters, 6633 passed 2 skipped each (root-only server-log skips), no fixture errors.
No pull request was opened and no further run was started. This is an engineering CI result, not an approval or a hospital-readiness statement.

## GitHub Actions run 680 and closure items (2026-12-03)

Run 680 (id 47058835771, push of 22e66fd to c3-ps1-assembly-identity; the second authorised run): 9 of 9 jobs success; clinical 6634 passed, 1 skipped; geper 6208 passed, 26 skipped, 50 deselected; kim_pipeline 1450 passed, 4 skipped; shared 39 passed, 4 skipped. No PR opened.

- ONB-57: docs/review/ONB57_0023_LEVEL_RECONSTRUCTION.md (derived tree, not original; NOT VERIFIED).
- ONB-59: docs/onboarding/ONB59_REAL_MODEL_VALIDATION.md (six models with real weights; Evo2 not run).
- VF-06: docs/review/VF06_INDEPENDENT_REVIEW_PACKAGE.md (independent reviewer required; none named).
- Still open on founder decisions: ONB-53, ONB-72, VF-26 (protected files untouched). VF-25 OPEN (cause unproven). ONB-55 FIXED AND VERIFIED.
- NOT hospital-ready. Commits after 22e66fd are local only and not covered by a CI run.

## Backlog closure (2026-12-03, local until the final push)

Run 681 (push of cf36e31) failed only in the gitleaks job: two generic-api-key findings in `docs/review/evidence/onb59/publisher_metadata/facebook_esm2.json` line 1 (public Hugging Face Space names, a false positive). Fixed by removing the Space list (model sha, modelId, siblings and LFS digests preserved) and adding a `path:rule:line` entry to `.gitleaksignore` (the scan covers the full history, so a new commit alone cannot clear it).

Classification:
- DONE AND VERIFIED: VF-25 (root cause proved by mutation, fixed in test support, 12-test permanent guard); ONB-55, ONB-77, ONB-79, ONB-90; scipy dependency added (scipy==1.18.1, compatibility tested); Gitleaks false positive fixed (local full-history scan clean; CI confirmation is the final run).
- FIXED BUT NOT VERIFIED: ONB-53 Option C (routes, step-up, floor; Clinical-approved floor pending); VF-06 (independent reviewer required, none named).
- NOT VERIFIED: ONB-57 (derived reconstruction only, never the original; 20 of 42 hashes reclassified, 22 unverifiable); ONB-59 (six models verified with real weights; Evo2 not run: no GPU; synthetic-input validation is not clinical accuracy).
- OPEN, awaiting independent assessment: ONB-41 (Option B), ONB-51 (restricted visibility), ONB-64 (Option B). Founder-decision rows ONB-72 (Option 1) and VF-26 (Option A) stay OPEN with decisions recorded.
- Licences (docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md): SpliceFormer UNCONFIRMED, RNA-FM weights licence CONFLICT; neither resolved by upstream evidence. 13 transformers advisories noted, not assessed.
- BLOCKED BY EXTERNAL APPROVAL: evidence packages in `docs/review/external_packages/` (assessments of 0024/0025 and ONB-41/51/64, VF-06 reviewer, hospital DBA and staging, Clinical and Legal/Privacy). No approval, reviewer identity or original artifact is claimed.
- NOT hospital-ready.

### Local verification of the backlog-closure tree (scratch PostgreSQL, fresh clusters, FastAPI 0.141.1)
- clinical/ full suite: PG 15 6720 passed, 2 skipped; PG 16 6720 passed, 2 skipped; PG 17 6720 passed, 2 skipped; 0 failed (the 2 skips need an unprivileged PostgreSQL server log; local-only). Includes the migration upgrade and rollback tests, ONB-53 (75 tests) and the VF-25 guard (12 tests).
- geper/ (CI selection, 18 protected ids deselected): 5810 passed, 424 skipped (locally missing optional stack; CI skips fewer), 0 failed. kim_pipeline/: 1426 passed, 28 skipped. shared/: 43 passed. A first local clinical run showed 8 failures caused by my own environment error (an unrelated package install into the test venv); reverted and rerun clean, not a code defect.
- ruff clean; mypy.ini 14 files and mypy-wide.ini 187 files clean; protected-file and allow-list guard tests 17 passed; gitleaks 8.30.1 full history: the previous allow-list reports 2 findings, the new one none; pip-audit on clinical/requirements.lock, clinical/requirements-dev.lock, geper/requirements.constraints.txt: no known vulnerabilities.
- Not run locally: Docker-based and hospital-version PostgreSQL compatibility, GPU model runs. CI result for this tree is recorded only once the final run completes.
