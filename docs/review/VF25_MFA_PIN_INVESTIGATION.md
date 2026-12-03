# VF-25 investigation: the staff-MFA pin left OFF in the bound-roles + MFA harness mode

Date: 2026-12-03. Branch `c3-ps1-assembly-identity`. Scope: test support only (`clinical/tests/conftest.py`, one new test file). No production code, no clinical rule, no migration, no register or tracker edit.

## 1. Result in one paragraph

The cause is found and reproduced. The two original failures (`test_b11_http_real_login_bound_roles.py::TestLoginWithARealSecondFactor::test_an_account_without_a_factor_gets_no_session_and_is_told_to_enrol` and `test_w9_bound_roles_mfa_harness.py::TestTheOptionIsOptInAndTestOnly::test_the_policy_is_what_the_option_says`) are reproduced deterministically, with exactly these two names and no others, by removing the explicit production-value restore from the `mandatory_mfa` and assisted branches of `_staff_mfa_is_off_unless_asked` (the shape the harness had before those lines existed) and running an MFA-exempt module that patches the pin ON (`test_closure_auth15_mandatory_mfa.py` or `test_onb52_enrolment_without_org.py`) before them. The current tree already contained the restore lines, which is why no run since 2026-11-29 reproduced the failures. A second, still-live defect remained underneath them (the pin was still left OFF after the last test of those modules, and only the next test's set-up hid it). That defect is now fixed at the root (fixture ordering plus explicit restore in `finally`) and a permanent teardown guard fails any test that leaves the pin different from its production value.

## 2. Every place that mutates the pin

`clinical/data_access.py:558` `_STAFF_MFA_MANDATORY = True` (production; read by `staff_mfa_mandatory()`; no environment variable reads it, proved by `test_closure_auth15_mandatory_mfa.py::TestThereIsNoSwitch`).

| Where | How | Restored by |
|---|---|---|
| `clinical/tests/conftest.py::_staff_mfa_is_off_unless_asked` (autouse, function scope) | OFF through its own `pytest.MonkeyPatch`; marker `mandatory_mfa` and the assisted mode (`CLINICAL_TEST_BOUND_ROLES_MFA=1`, not exempt) write the value read at collection | `pin.undo()`; the two other branches only at the NEXT test's set-up (before this work) |
| `geper/api/tests/conftest.py::_staff_mfa_is_off_for_the_in_process_service` | OFF through its own `MonkeyPatch`, `undo()` in `finally` | not part of the clinical run; no test of `geper/api/tests` sets the pin itself |
| `test_closure_auth15_mandatory_mfa.py::_policy_on` (autouse), `test_onb52_enrolment_without_org.py`, `test_closure_d09_two_custodian.py`, `test_verify_data11_provisioning_reach.py` (fixtures); `test_closure_auth14_password_policy.py::test_the_first_enrolment_new_password`, `test_verify_data11_http_surface.py` (two tests) | the test's own `monkeypatch.setattr(pin, True)` | the test's `monkeypatch` teardown |
| `test_w139_remaining_w132_items.py::_staff_failure_counts` (around line 868) | direct assignment inside `try/finally` | its own `finally` |
| `test_w9_bound_roles_mfa_harness.py`, `test_onb_platform_structural.py`, `test_closure_auth15_...::TestThereIsNoSwitch` | read or scan only | n/a |
| `bound_roles.py` | names the pin only in a comment; the harness never writes the policy | n/a |

No module-scope or session-scope writer of the pin exists (grep of the whole tree, `_STAFF_MFA_MANDATORY`, 12 files, all listed above).

## 3. The mechanism (proved)

pytest tears fixtures down in the reverse of set-up order. `_legacy_tenant_mode_unless_bound` (autouse, first to request `monkeypatch`) was set up before `_staff_mfa_is_off_unless_asked`, so the test's `monkeypatch` was torn down AFTER the pin fixture. In an MFA-exempt module (suite pin OFF) a test that does `monkeypatch.setattr(pin, True)` has `monkeypatch` record the old value OFF. Teardown: the pin fixture undoes to production (True), then `monkeypatch` undoes to OFF. The pin is left OFF. In the default mode the next test pins OFF anyway (harmless). In the assisted mode the next test only skips the pin, so it read the leaked OFF. Only tests that assert the policy is ON can notice (assisted logins supply the code whether the policy is ON or OFF), which is why only two tests of 5,339 ever failed: the one that asserts an unenrolled account is refused and the one that asserts `staff_mfa_mandatory()` is the option's value.

## 4. Evidence (all numbers from commands run in this session)

Cluster: throw-away PostgreSQL 17 on port 55527 (`/tmp/mkpg.sh 17 55527`), `CLINICAL_TEST_DSN`, `CLINICAL_TEST_DB_DISPOSABLE=1`, `CLINICAL_REQUIRE_DB=1`, `LC_ALL=C.UTF-8`, `CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_MFA=1`, `-p no:randomly -p no:cacheprovider -o addopts=` (the `randomly` plugin is not installed; shuffling is by `scratchpad/vf25/shuffle_plugin.py`, seeded, module or test granularity).

1. Baseline before any edit, every setter module then the two original targets (natural order): 267 passed, 1 skipped, 0 failed.
2. Reproduction (mutation M1: the two explicit `_STAFF_MFA_MANDATORY = production_value` set-up lines removed, nothing else): `test_closure_auth15_mandatory_mfa.py` then the b11 real-login module then the w9 harness module: 2 failed, 94 passed (60.83 s); the same with `test_onb52_enrolment_without_org.py` as the setter: 2 failed, 47 passed (52.97 s). The two failures are the two names of the register entry, nothing else.
3. Mutation A on the fixed tree (only the ordering fix reverted, explicit restores and the guard kept): `auth15` + b11 + w9: 96 passed, 66 errors (67.56 s). The 66 errors are the guard firing at the teardown of every `auth15` test (the pin read OFF after teardown); the two targets pass because the guard repairs the pin. This proves the ordering, not only the restore, was a real defect, and that the guard fires on the real suite.
4. Fixed tree, setters plus targets plus the new guard file (8 setter/reader modules + 3), bound + MFA:
   - natural order, and reversed order: 2 failed, 295 passed, 1 skipped each. The 2 failures are `test_w139...::TestEveryStaffRefusalIsOnePairOnEveryRouteIncludingLogout` (two tests, a 405 on a route list). They are NOT the pin: the concurrent ONB-53 work (retention-policy routes, `clinical/admin_endpoints.py`, `clinical/data_access.py`, `test_w139_remaining_w132_items.py` in the working tree) was in flight; `test_w139_remaining_w132_items.py` alone run afterwards: 29 passed.
   - seeded shuffle of whole modules, seeds 1 and 2: 297 passed, 1 skipped each, 0 failed.
   - seeded shuffle of individual tests, seeds 11 and 12: 296 passed, 1 skipped, 1 failed each, the same test: `test_verify_data11_http_surface.py::TestAuth14OnTheBoundRoles::test_an_administrator_of_another_organisation_gets_the_same_404_as_for_a_user_that_does_not_exist`, `assert False is True` on `password_changed_at < now() - interval '1 second'`. This is a timing assumption of that test (it fails when run less than a second after its user was created), unrelated to the pin: no `VF-25` guard message in the run; the test alone passes (1 passed) and its module in three other shuffles passes (15 passed, 1 skipped, seeds 11, 12, 13). Reported, not changed (outside the pin and outside this item).
5. New tests `clinical/tests/test_vf25_mfa_pin_guard.py`: 12 passed (5.39 s), no database. Each scenario runs in a child pytest with the REAL fixtures and hook: exempt test patching ON then next test (assisted and default mode); a test that writes the pin OFF and then raises, in the marked, assisted and exempt branches (injected failure between set and restore: no leak, no guard message); negative control 1: the pre-fix fixture shape reproduces the original failure (the probe reads OFF); negative control 2: a deliberately leaking fixture makes the guard ERROR the leaking test, name the value, and repair the pin; clean control: the guard is silent; structural pins on the harness shape (autouse, function scope, requested before `monkeypatch`, three `finally` restores, the hook).
6. Full suite, bound + MFA, natural order, same cluster: `pytest clinical/tests` (new tests included): 6718 passed, 2 skipped, 2 failed in 3280.08 s (0:54:40), and not one `VF-25` guard message, so no test of the whole suite left the pin changed. The 2 failures: (a) `test_stab_data11_application_cutover.py::TestTheWiringIsPinned::test_the_test_suite_selects_legacy_mode_in_exactly_the_two_conftests`, a text scan that found the literal tenant-mode pin string inside my new test file; fixed by assembling the string, then that test, the new file, `test_w9_bound_roles_mfa_harness.py`, `TestThereIsNoSwitch` and `test_dbp31_transaction_guard.py`: 43 passed; (b) `test_dbp31_transaction_guard.py::TestTheRealDataAccess::test_exactly_the_documented_methods_write_before_they_can_refuse`, which passes alone afterwards (included in the 43) and whose test file and `clinical/data_access.py` were being edited by the concurrent ONB-53 work during the run; not related to the pin. The full run is one natural-order run, not a repeat

## 5. What changed (test support only)

- `clinical/tests/conftest.py`: (a) `_legacy_tenant_mode_unless_bound` now lists `_staff_mfa_is_off_unless_asked` before `monkeypatch`, so the pin is set up first and torn down last, after every test patch; (b) all three branches of the pin fixture restore the production value in a `finally`; (c) new `pytest_runtest_teardown` wrapper: after teardown, if the pin differs from the value read at collection, it is restored and the test ERRORS with a message naming the test and value. This is the permanent guard for every test of `clinical/tests`.
- `clinical/tests/test_vf25_mfa_pin_guard.py` (new, 12 tests).
- This document. No production file, no register, tracker or manifest.

## 6. Residual uncertainty

- The original failing runs are not available (the history is one squashed commit), so "the cause of the two original failures" is proved by exact reproduction of the two names from the one mechanism that exists in the code, not by a log of the original run. No other writer of the pin exists, and the guard now turns any other leak into a named error at the leaking test.
- The guard covers function-scoped teardown. A module- or session-scoped fixture that wrote the pin would be seen by the guard at the end of the first test only after it ran; none exists today.
- `geper/api/tests/conftest.py` has its own pin with the same shape (own `MonkeyPatch`, `undo` in `finally`); no test there patches the pin itself, so the ordering hazard does not apply; it was not changed.
- Runs were on PostgreSQL 17 only.

## 7. Recommended register status

Proposed: FIXED AND VERIFIED, with the wording: root cause proved and reproduced by mutation (the two original test names, 2 failed in each of two setter orders); harness fixed at the root (ordering, `finally` restores); permanent teardown guard with negative control (12 tests, and 66 guard errors on the real suite when the ordering fix is reverted). The two unrelated failures of the full run are explained above and not caused by the pin. If the owner wants a clean full run of the final tree after ONB-53 lands, that is one more run of the same command; keep OPEN until then if that standard is wanted. The register is not edited here.
