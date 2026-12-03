# Independent assessment package: ONB-41, ONB-51 and ONB-64

**Status: BLOCKED BY EXTERNAL APPROVAL. This is an evidence package, not an assessment, not an approval, and not a statement that anything is secure.**
Prepared 2026-12-03 (document only) on branch `c3-ps1-assembly-identity`, repository HEAD `cf36e31105196b5c22142ae2a66e31865fc6aaa7`. Nothing was run against any hospital or production database for this package; no command in this file was executed by its author except `sha256sum`, `grep`, `wc` and `pytest --collect-only`, where stated. Every figure below is quoted from a repository file named next to it, or from a command whose output is shown.

**Audience:** an independent security assessor, commissioned by the founder (tracker F-19 in `docs/review/APPROVAL_TRACKER.md`), who did not write migration 0025, `clinical/origin_guard.py` or `clinical/parameter_logging_guard.py`, and who re-derives rather than trusts.
**Companion package:** `INDEPENDENT_ASSESSMENT_MIGRATIONS_0024_0025.md` (the database objects, hashes, grants, rollback). Read both. The founder's standing condition (`docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md`, header): **0024 must be independently assessed before 0025 is executed against any hospital or production database.**

## 0. What the engineering evidence in this package is, and is not

Everything cited as evidence below (local PostgreSQL 15, 16 and 17 runs, GitHub Actions runs 678 to 681, the repository's own tests) was produced by the engineering side, the same party that wrote the code. It is **engineering evidence, not independent evidence**. It shows that the authors' tests passed in the authors' environments. It does not show that the tests are the right tests. The assessor's job is to decide that.

No approval, assessment, reviewer name, licence or date of approval appears in this package. Every signature field is blank and marked "to be completed by".

## 1. Scope and founder decisions (recorded as given; not reopened)

| Register row | Founder decision as recorded for this package | Where the options are documented | State in `GEPER_BACKEND_MASTER_REGISTER.md` (row read 2026-12-03) |
|---|---|---|---|
| ONB-41 operator credential tables readable without a binding | **Option B** (move the credential check into the database; existing bcrypt hashes preserved) | `docs/review/FOUNDER_DECISION_BRIEFS_FINAL.md` (ONB-41); tracker F-37 | OPEN (implemented locally as migration 0025 part B; not independently assessed) |
| ONB-51 platform audit cannot show the hospital-side `invitation_accepted` row | **Restricted invitation audit visibility: a definer function `platform_initial_admin_acceptances`, migration 0025, Option C of the brief** | brief ONB-51 options A, B, C; tracker F-44 | OPEN (implemented locally as migration 0025 part A; not independently assessed) |
| ONB-64 tenant app has no Origin or CSRF-token check | **Option B** (Origin / `Sec-Fetch-Site` guard with `CLINICAL_ALLOWED_ORIGINS`, plus the documented proxy requirements) | brief ONB-64; tracker F-47 | OPEN (implemented, committed locally as `fbf9cd6`; the hospital's own proxy is external) |

Note on wording, so the assessor is not misled: tracker F-44 words the 2026-12-02 directive as "the narrow Option B (the one action `invitation_accepted` for initial-administrator invitations)". The shipped design is a data-minimised definer function; in the numbering of `FOUNDER_DECISION_BRIEFS_FINAL.md` that is Option C (a definer function returning only a few fields). Register row ONB-51 (update 2026-12-03, "DESIGN CHANGED, data minimisation") records the change from the first local version (a widened row policy) to the function. The assessor should read the register row and the migration, not the label.

**In scope:** the three controls above, as built.
**Out of scope for this file** (covered in the companion package or elsewhere): the other 38 definer functions of 0024; the tenant isolation architecture of 0022 and 0023 (`docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`); the model stack; clinical content.

## 2. What was built

### 2.1 ONB-41 (migration 0025, part B, plus application code)

Files:
* `clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql` (303 lines), rollback `clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql` (33 lines). Mirrored in `clinical/schema.sql` (stamp 25).
* `clinical/platform_access.py` (the 0025-era platform service: calls the functions below), `clinical/parameter_logging_guard.py` (refuses to send a secret into a logged statement).

What the migration does (read from the file, section "PART B"):
* Adds one generated column `platform_operators.activation_code_set` (`activation_code_hash IS NOT NULL`, stored) so the service can learn whether a code is set without reading the hash.
* Adds two internal helpers granted to nobody, `_platform_bcrypt_matches(text,text)` (bcrypt comparison with `pgcrypto crypt`, handling `$2a$`, `$2b$`, `$2y$` and the `$gs256$` long-password form; never raises; a candidate over 72 bytes against a plain bcrypt hash never matches) and `_platform_equalise(text)` (spends one bcrypt operation at the cost of the most recently set operator password, so unknown-address and locked paths take comparable time).
* Adds eight functions granted to `clinical_platform` only: `platform_cred_password_check`, `platform_cred_activation_check`, `platform_cred_current_password_ok`, `platform_cred_step_up_secret`, `platform_cred_bump_failure`, `platform_cred_spend_totp_step`, `platform_cred_consume_backup_code`, `platform_cred_mark_verified`.
* LAST (after every replacement exists): `REVOKE SELECT ON platform_operators FROM clinical_platform`, then a column-list `GRANT SELECT` that omits `password_hash`, `totp_secret`, `activation_code_hash`; revokes `UPDATE` of `failed_login_attempts`, `locked_until`, `auth_verified_at`, `totp_last_used_step`, `updated_at`; revokes all SELECT and UPDATE on `platform_operator_backup_codes`.
* `MIGRATION-ASSERT` lines at the top fail (and roll back) the migration if a replacement function is missing or a revoked privilege survived.

What it deliberately does not do, in the migration's own header and `docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 3: the authenticator (TOTP) secret is encrypted with a key the **application** holds, so the database cannot verify TOTP codes; `platform_cred_password_check` releases the **encrypted** secret only after the password verified, the operator is active and not locked. A stolen `clinical_platform` connection can no longer dump hashes or encrypted secrets, but can still submit guesses (counted toward lockout). The notes call this "a reduction of exposure, not its elimination".

Application-side guard (`clinical/parameter_logging_guard.py`, module docstring): reads `current_setting` values for the platform connection and refuses (503, a CRITICAL log naming settings only) every call that would send a secret (`login`, `activation_begin`, `activation_complete`, `change_password`) when `log_parameter_max_length_on_error <> 0`; or `log_parameter_max_length <> 0` and (`log_statement = 'all'` or `log_min_duration_statement >= 0`); or `auto_explain.log_min_duration >= 0` with a non-zero `auto_explain.log_parameter_max_length` (PostgreSQL 16 and later). The verdict is cached 5 minutes. `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING=1` disables the refusal (documented as development only).

### 2.2 ONB-51 (migration 0025, part A, plus a route)

* One `SECURITY DEFINER` function `platform_initial_admin_acceptances(p_org_id uuid default null, p_before_log_id bigint default null, p_limit integer default 100)` returning exactly five columns `(log_id, org_id, "timestamp", invitation_id, outcome)`.
* Qualifying rows: `action = 'invitation_accepted'`, `resource_type = 'staff_invitation'`, `actor_role IS NULL`, and `resource_id` names a `staff_invitations` row of the **same** organisation whose `purpose = 'initial_administrator'`. Rows are returned only when `platform_operator_is_bound()` is true (otherwise zero rows). Page size clamped to 1..500. `EXECUTE` granted to `clinical_platform` only; revoked from PUBLIC.
* The `platform_read` row policy on `audit_log` is **unchanged from 0024** (still `actor_role IN ('PlatformOperator','PlatformBootstrap')` and bound). The accepter's `user_id`, `ip_address` and `details` are not returned and are not reachable through the table either.
* HTTP: `GET /platform/audit/initial-administrator-acceptances` (`clinical/platform_endpoints.py`, `clinical/platform_access.py`).
* Why a function and not a wider policy (register ONB-51, update 2026-12-03): a column grant cannot depend on a row, so widening the row policy would have exposed `user_id` and `ip_address` of the admitted rows.

### 2.3 ONB-64 (application only; no migration)

* `clinical/origin_guard.py`, an application-level dependency wired in `clinical/app.py` (`require_same_origin`), **not** middleware (AUTH-11 is recorded as the ruling that the tenant app adds no middleware; module docstring).
* Rule for `POST`, `PUT`, `PATCH`, `DELETE` (`GET`, `HEAD`, `OPTIONS` are never refused by it), exactly as coded: (1) `Origin` present and equal (case-insensitive, trailing slash ignored) to an entry of `CLINICAL_ALLOWED_ORIGINS` is allowed; (2) `Sec-Fetch-Site` present and not `same-origin` or `none` is refused (403 `forbidden_origin`); (3) `Origin` present: scheme must be http or https and its host with port must equal the request `Host` header, else refused (`Origin: null` refused); (4) neither header present (a non-browser client) is allowed.
* `X-Forwarded-Host` and `Forwarded` are never trusted. The allow-list can only add an origin. The platform application has its own, stricter check (`clinical/platform_endpoints.py::_require_same_origin`, which refuses `Sec-Fetch-Site` before it looks at an allow-list).
* Proxy requirements (documented in `docs/onboarding/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md`): the proxy must preserve `Host` with its port (nginx `proxy_set_header Host $http_host;`, Apache `ProxyPreserveHost On`, HAProxy default) or the public origin must be listed in `CLINICAL_ALLOWED_ORIGINS`; nginx `$host` drops the port and causes 403 on a non-default port.

## 3. Files, hashes and tests

### 3.1 Hashes (computed with `sha256sum` on 2026-12-03T10:42:17Z at HEAD `cf36e31`; the working tree held other uncommitted edits to `clinical/admin_endpoints.py`, `clinical/data_access.py` and two tests, none of them in this table)

| File | sha256 |
|---|---|
| `clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql` | `162fb77c4de5474e92bf0e82751fe718756ea52f409c8e47a882b996b280c629` |
| `clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql` | `d8cf98709902fe80c055d3c91a43fc2cc6fedba29189e6d47f5ef6014933f878` |
| `clinical/schema.sql` | `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88` |
| `clinical/origin_guard.py` | `58e1c279bb4f81ae5ee7f2388ba0a8617d7e7795cea90ca5ebba3eaafe5b64f4` |
| `clinical/parameter_logging_guard.py` | `24d96c7fb30d438ec9ebda3d07b89a4e18503c13e09517b78df9d1f31acb7fa3` |
| `clinical/platform_access.py` | `16d61368e5119bf249dbac5d2e39a7527f717ddbeeb002d801bccca7aa9cb610` |
| `clinical/platform_endpoints.py` | `a17ba7e0e9d43093222ab8a762e32ffd9ae5203260ccd476c6c400cafb21d8b1` |
| `clinical/app.py` | `2da9a483ebdffe1940167430f303b81d609c80f1f4066af64f66fe057b5d5dcb` |
| `clinical/tests/test_onb41_onb51_migration_0025.py` | `3826270df5702cfe6a22528d03e5b27348c80013a9e094e59175640174fa0f42` |
| `clinical/tests/test_onb41_parameter_logging_guard.py` | `9fb1783e8c252f8d3cd11cf911cb1c748e599371217fddee53ff22538901457d` |
| `clinical/tests/test_onb41_onb51_upgrade_rollback_with_data.py` | `bc5a6a7b5aa9395d6430c1a5f4a7ac2b92c3c8367d941a80fb80d59afabe80dc` |
| `clinical/tests/test_onb51_platform_audit_visibility.py` | `72adc0015d3acadbf79433d1604cd56511ec58d9b3cf1581fd4d044b99bf74b2` |
| `clinical/tests/test_onb64_tenant_origin_guard.py` | `88d618113c6f1626b27ac358672327af31e1f56bf08f0b65af48387aae0cbc28` |
| `clinical/tests/test_onb64_reverse_proxy_real.py` | `68dd7013cfd76a2817be7b583ce256b75f7b8b05d2c9191eb536b8e93532fe7e` |

The migration and rollback hashes equal the lines in `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` (lines 70 and 82), and the migration hash equals the stamp row `(25, 'platform_credential_verifier_and_onboarding_audit', '162fb77c...')` in `clinical/schema.sql` (line 6503). The assessor must recompute; the package given to the assessor is authoritative over this table.

### 3.2 Test files and test names

Counts of collected tests were obtained on 2026-12-03 with `python3 -m pytest --collect-only -q <file>` in this environment (no database needed to collect). `test_onb64_tenant_origin_guard.py` could not be collected here (`ModuleNotFoundError: No module named 'fastapi'`); its count of 43 is the register's (row ONB-64), and `grep` finds 19 test functions in it (parametrisation accounts for the difference; not verified here).

| File (`clinical/tests/`) | Collected | Test classes / functions (names as in the file) |
|---|---|---|
| `test_onb41_onb51_migration_0025.py` | 55 | `TestOnb51TheOneHospitalEventTheOperatorMaySee` (returned to a bound operator only; five columns only; the table still hides the row and the policy equals 0024; every neighbour of that row not returned; organisation isolation; paging bounded; disabled operator cannot bind and other roles cannot execute; operator-origin rows stay visible exactly as before); `TestOnb41TheCredentialsAreUnreachableForThePlatformRole` (direct access 42501; bound operator no more reach than unbound; non-secret columns readable and `activation_code_set` is a fact not a hash; the generated column follows the hash); `TestOnb41ExistingBcryptHashesKeepVerifying` (Python bcrypt hash; prefix variants; non-ASCII and over-72-byte passwords; `$gs256$` long form; over-long candidate never matches by truncation; garbage in the hash column is no match and never an error; cost 12); `TestOnb41TheEncryptedSecretIsReleasedOnlyAfterAVerifiedPassword`; `TestOnb41SingleUseAndCounters`; `TestOnb41ActivationCheck`; `TestOnb41TheBoundFunctions` |
| `test_onb41_parameter_logging_guard.py` | 19 | `test_exposure_matrix`, `test_a_server_without_log_parameter_max_length_is_treated_as_unbounded`, `test_the_operator_opt_out_is_explicit`, `test_the_verdict_is_cached_briefly_then_rechecked`, `test_real_server_defaults_are_safe_and_the_dangerous_settings_are_detected`, `test_platform_access_refuses_to_send_a_password_when_parameters_would_be_logged` |
| `test_onb41_onb51_upgrade_rollback_with_data.py` | 1 | `test_upgrade_with_existing_credentials_preserves_them_and_the_rollback_restores_the_catalogue` |
| `test_onb51_platform_audit_visibility.py` | 4 | `TestWhatThePlatformAuditRouteShows` (break-glass row readable once an operator exists; a hospital-side row with no operator actor is invisible to the platform route), `TestTheDataMinimisedAcceptanceRoute` (five fields only, the general route still hides the row; needs an authenticated operator) |
| `test_onb64_tenant_origin_guard.py` | 43 (register) | `TestInstallation` (one application dependency, still no middleware; route census finds the state-changing routes), `TestEveryStateChangingRoute` (every route refuses a cross-site request before authentication; refusal identical whatever the path parameter or session; without the headers the guard does not answer), `TestTheRuleMatrix`, `TestTheAllowList` (allow-listed origin passes even if the browser says cross-site; case and slash tolerant; only adds; empty list changes nothing; prefix or substring does not match), `TestBehindAReverseProxy`, `TestNonBrowserCompatibility` |
| `test_onb64_reverse_proxy_real.py` | 9 | uvicorn behind nginx 1.24 over real sockets: Host preserved with port; TLS-terminating proxy; Host rewritten refuses until the origin is listed; nginx `$host` drops the port; client `X-Forwarded-Host` never trusted; cross-site label refused through the proxy even with matching Origin; stripped browser headers; safe methods and non-browser clients; `Origin: null` and mismatched port refused |

Related files named by the readiness report (`docs/review/FINAL_RELEASE_READINESS_2026-12-03.md`, "Files"): `clinical/tests/test_onb*.py`, `test_verify_data11_migrations_and_rollback.py`, `test_verify_data11_http_surface.py`, `test_privilege_boundary.py`, `test_w126m_*`, `test_w132_structural_guards.py`, `test_idn08_*`, `test_stab_founder_batch3_perimeter_and_privacy.py`; and for ONB-55, `test_onb55_proposer_cannot_issue_activation.py` (6 collected by grep).

## 4. Evidence (engineering evidence; none of it is independent)

### 4.1 Local PostgreSQL 15, 16 and 17 (scratch clusters, FastAPI 0.141.1), as recorded in `docs/review/FINAL_RELEASE_READINESS_2026-12-03.md`

| Mode | PG 15 | PG 16 | PG 17 |
|---|---|---|---|
| default | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |
| bound roles | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |
| bound roles + MFA | 1523 passed, 1 skipped | 1523 passed, 1 skipped | 1523 passed, 1 skipped |

The skip is described there as pre-existing. These runs cover the file set named in 3.2, **not** the complete clinical, geper and kim_pipeline suites ("Not run locally ... they run in the single CI run"). Not re-run for this package.

Migration 0025 on PG 15, 16, 17 (same file): fresh build; upgrade 0024 to 0025 with existing credential rows (`$2b$`, `$2a$`, `$2y$`, `$gs256$`, cost 12, non-ASCII all keep verifying; rows byte-identical); rollback (catalogue equals the state after 0024; credential rows untouched); re-apply reproducible. Test: `test_onb41_onb51_upgrade_rollback_with_data.py`.

Parameter-logging leak matrix, measured on PG 15.x, 16.x, 17.x (Ubuntu / PGDG packages) on 2026-12-02 by engineering: `docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md`. Summary of that file's table: no leak at PostgreSQL defaults; leak with `log_statement='all'`, with `log_min_duration_statement = 0` and `= 10` (slow call), with `log_parameter_max_length_on_error = -1` on a failing call, and with `auto_explain.log_min_duration = 0` plus `log_nested_statements` on PG 16 and 17 (PG 15 does not log parameters there); no leak when `log_parameter_max_length = 0` is added; `pg_stat_statements` and `pg_stat_activity` never held a value.

Reverse-proxy scenarios (uvicorn behind nginx 1.24; **not** the hospital's proxy): `docs/onboarding/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md`.

### 4.2 GitHub Actions (engineering CI, not independent)

All four runs are on branch `c3-ps1-assembly-identity`, event push, as recorded in the cited files:

| Run | id | Head commit | Result as recorded | Source file |
|---|---|---|---|---|
| 678 | 47001934361 | `8ea7c27` | 8 of 9 jobs success; `clinical/ pytest (PostgreSQL)` FAILURE: 5 failed, 6629 passed, 1 skipped (five census pins that 0025 changes: definer-function list in `test_callset_migration`, three tests in `test_verify_data11_privileges_and_bypass` with count 69 to 80, the DBA runbook file-name pin); geper 6208 passed, 26 skipped, 50 deselected; gitleaks 843 commits, no leaks | `FINAL_RELEASE_READINESS_2026-12-03.md` |
| 679 | 47046401487 | `ce2b206` | 9 of 9 jobs success; clinical 6634 passed, 1 skipped (45:53); geper 6208 passed, 26 skipped, 50 deselected; kim_pipeline 1450 passed, 4 skipped; shared 39 passed, 4 skipped | same |
| 680 | 47058835771 | `22e66fd` | 9 of 9 jobs success; same counts as 679 | same |
| 681 | 47072439977 | `cf36e31` | the `secret scan (gitleaks)` job FAILED on 2 false-positive findings in `docs/review/evidence/onb59/publisher_metadata/facebook_esm2.json` (public Hugging Face Space names); fixed at HEAD by removing the list and adding an allow-list entry. **The outcome of the other jobs of run 681 is not recorded in any repository file I read, so it is not stated here.** | `docs/review/VF06_INDEPENDENT_REVIEW_PACKAGE.md` |

Runs 679 and 680 are the evidence that the full clinical suite passed on CI for the code of 0025, 0025's tests, and the origin guard. Run 678 is cited because it found five real pin failures (the authors' own gap) and so shows what the authors' local subset missed. The readiness report states these are engineering CI results, "not an approval or a hospital-readiness statement".

## 5. Threat model and residual risks

The repository's own threat statements are in `docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md`, `docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md`, `docs/onboarding/ONB64_ORIGIN_GUARD_PROXY_VERIFICATION.md`, `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` (R1 to R18) and `docs/onboarding/TENANT_PLANE_KNOWN_LIMITATIONS.md` (limitation 5). Rows below marked **[author's reading]** are inferences by the author of this package from reading the code and are not statements of any repository document; the assessor should confirm or refute them.

### 5.1 ONB-41 (operator credentials)

| # | Threat / question | What the repository says or shows | Residual |
|---|---|---|---|
| T41-1 | A compromised platform process dumps operator hashes, encrypted TOTP secrets, backup-code hashes (the ONB-41 finding itself) | After 0025 `clinical_platform` has no SELECT on `password_hash`, `totp_secret`, `activation_code_hash` or the backup-code table; direct access is refused with SQLSTATE 42501 (`TestOnb41TheCredentialsAreUnreachableForThePlatformRole`; migration `MIGRATION-ASSERT` lines) | The role can still call the eight `platform_cred_*` functions: it can submit guesses and the guesses are counted. `platform_cred_password_check` releases the encrypted TOTP secret after a correct password; the decryption key is held by the application (notes section 3), so an attacker holding both the process and its key still obtains it. |
| T41-2 | Lock any operator by wrong passwords (availability) | Unchanged by 0025: five wrong passwords lock an operator (limitation R1, R8). The throttle is 10 per minute per source per process (R8) | Residual, accepted in the register until the assessor says otherwise. |
| T41-3 | Timing differences reveal whether an address exists or is locked | `_platform_equalise` spends one bcrypt at the cost of the latest stored hash on the unknown-address, locked, password-less and no-backup-code paths; the notes say "exactly one bcrypt operation runs on every path" | **[author's reading]** `platform_cred_consume_backup_code` compares every unused code of the operator (a loop), so its run time grows with the number of unused codes, and the equaliser only covers the zero-code case. Whether this leaks anything useful is for the assessor. The 0025 notes' claim of "exactly one" refers to the login password path. |
| T41-4 | Plaintext password written to the PostgreSQL log (the new risk 0025 creates: the password is now a bind parameter of a statement the database executes) | Measured leak matrix (ONB41 verification file); application guard refuses to send when the connection's own settings would log; mandatory DBA settings `ALTER ROLE clinical_platform SET log_parameter_max_length = 0` etc. | The guard sees only settings visible to its connection; it cannot see the log destination, a log shipper, a network tap, or an `auto_explain` not loaded in that session; the verdict is cached 5 minutes (the verification file states these limits). The hospital's actual settings are unconfirmed (external, see `HOSPITAL_DBA_STAGING_PACKAGE.md`). Tested on PG 15, 16, 17 only. |
| T41-5 | Server error text echoes a candidate value | The verification file notes PostgreSQL echoes the offending value when a cast fails; the platform functions never cast a candidate secret and the service maps values PostgreSQL cannot carry (NUL, non-string) to a non-credential string | Residual: any future function that casts a candidate would reopen it. Assessor to read the eleven new function bodies. |
| T41-6 | Hash-format compatibility errors lock operators out or accept wrong passwords | Tests for `$2a/$2b/$2y/$gs256$`, cost 4 and 12, non-ASCII, 72-byte and over-72-byte (never matched by truncation); rows byte-identical after upgrade | `_platform_bcrypt_matches` ends with `EXCEPTION WHEN OTHERS THEN RETURN FALSE`, so an unexpected internal failure presents as a wrong password rather than an error (by design: "a malformed stored value is no match"). **[author's reading]** a systemic failure (for example pgcrypto unavailable at runtime) would lock out every operator with no distinct error; the break-glass CLI covers only never-activated bootstrap operators (brief ONB-41 risk text). |
| T41-7 | bcrypt cost now runs on the database server | Notes: bcrypt runs in the database (`crypt`) | **[author's reading]** CPU for operator logins moves from the platform service (0.5 CPU default, R8) to the database; a login burst could load the database server. No measurement exists (R8: capacity unmeasured). |
| T41-8 | Definer function hardening | Each new function is `SECURITY DEFINER` with `SET search_path = pg_catalog, public, pg_temp`; PUBLIC `EXECUTE` revoked; granted to `clinical_platform` only; census `test_verify_data11_privileges_and_bypass.py` pins the EXECUTE matrix (80 functions) | The census "cannot prove a body correct" (`DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` 17.3). Assessor reads the bodies. |
| T41-9 | Rollback reintroduces the residual | Rollback restores the 0024 grants; the notes state "Rolling back 0025 reinstates the 0024 residual" | Operational; the DBA decides. |

### 5.2 ONB-51 (initial-administrator acceptance visibility)

| # | Threat / question | Repository evidence | Residual |
|---|---|---|---|
| T51-1 | The operator learns more about hospital users than needed | Five columns only; no `user_id`, `ip_address`, `details`; row policy unchanged; tests `test_data_minimisation_only_five_columns_and_no_user_or_address`, `test_the_table_itself_still_shows_the_operator_no_hospital_row_and_the_policy_is_unchanged_from_0024` | **[author's reading]** `log_id` is an `audit_log` sequence value shared across all organisations; the gaps between two returned `log_id` values disclose how many audit rows other hospitals wrote between them. The register says `log_id` is returned so "the hospital's auditor can find the full row". Assessor: is that disclosure acceptable? |
| T51-2 | Cross-organisation leak | The join requires `i.org_id = a.org_id` and `i.purpose = 'initial_administrator'`; test of organisation isolation | `p_org_id` NULL returns all organisations, by design for the platform; the assessor should confirm that a bound operator is the intended audience. |
| T51-3 | Unbound or disabled caller | Returns zero rows unless `platform_operator_is_bound()`; tests cover unbound, disabled operator, other roles, PUBLIC | None found by the author. |
| T51-4 | Does the function achieve the detection the design wanted? | Design 2d named the detection control for "the operator holds the invitation token" as the hospital-side `invitation_accepted` row **with address and user agent** (register ONB-51 original wording). The function deliberately does **not** return address or user agent | **[author's reading]** The operator can now see that and when the first administrator accepted, but not from where. Detection of an operator who activated the account themselves still rests on the hospital's Auditor reading the full row and on the out-of-band confirmation control (limitations R3). The assessor should decide whether that is adequate. |
| T51-5 | Only the initial-administrator invitation is covered | By construction | Acceptances of ordinary staff invitations remain invisible to the operator plane, as designed (zero reach into hospital audit rows beyond this one action). |

### 5.3 ONB-64 (tenant Origin guard)

| # | Threat / question | Repository evidence | Residual |
|---|---|---|---|
| T64-1 | Cross-site or cross-origin state-changing request riding the cookie | Cookie is `SameSite=Strict`, `__Host-` prefixed (module docstring); guard adds Origin / `Sec-Fetch-Site`; every state-changing route is refused before authentication in `TestEveryStateChangingRoute` | Defence in depth per the brief ("not an open hole"). |
| T64-2 | Same-site sibling subdomain | `Sec-Fetch-Site: same-site` is refused unless the Origin is allow-listed | An allow-listed origin is accepted even if the browser labels the request `same-site` or `cross-site` (by design: that is what a distinct trusted front-end host looks like). **[author's reading]** each entry therefore trusts that whole origin, including any content injection or subdomain takeover on it. |
| T64-3 | Non-browser requests with neither header pass | Rule 4; documented | A non-browser client holds a cookie only if it logged in itself (docstring). A proxy that strips both headers turns browsers into "non-browser" requests; then only `SameSite=Strict` remains (proxy scenario table). |
| T64-4 | Proxy misconfiguration | Documented: Host rewrite makes every browser write 403 until the origin is listed; `$host` drops the port | Availability on day one if the hospital's proxy differs (brief ONB-64 risk). Not verified on the hospital's proxy. |
| T64-5 | Safe methods are never refused | Code and test `test_safe_methods_are_never_refused_by_the_guard` | The guard is only as good as the assumption that no GET, HEAD or OPTIONS route changes state; the route census test exists. The assessor should check the census against the code, not trust it. |
| T64-6 | Header spoofing by a client | Forwarded host headers are not trusted; a browser cannot forge `Origin` or `Sec-Fetch-Site` | A non-browser attacker controls all headers but also does not ride a victim's cookie. |
| T64-7 | Allow-list value hygiene | Env var read per request; entries lower-cased, trailing slash trimmed; never `*` per the environment-variable document | Configuration error (a wildcard-like or overly broad entry) is not detected by code beyond exact matching (test: a substring or prefix does not match). |

### 5.4 Cross-cutting residuals the repository records and this package does not change

* No independent assessment of 0024 or the platform plane exists (limitations section header); 0025 is additive on 0024.
* Operator-plane documents written before 0025 still describe the pre-0025 state in places: `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` R1 ("readable ... without a binding") and R3 ("not to the platform audit route") predate 0025, and its text says nothing was run on CI (superseded by runs 678 to 681). The register row and the 0025 notes are the current statements. The assessor should treat the register row and the migration as authoritative.
* `docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` section 6 item 4 says "tested here on 16 only" while the readiness report and the logging verification file record PG 15, 16 and 17: an internal inconsistency in the repository's documents; the readiness report is the more recent record.
* The ONB-55 proposer rule is application-only (register ONB-55): founder decision Option A (keep), recorded; listed here because the assessor will meet it in the same functions (`platform_operator_issue_activation` is frozen and still accepts the proposer; refusal is not audited).

## 6. Reproduction commands

All commands are for a **disposable scratch PostgreSQL** (the tests `DROP SCHEMA public CASCADE` in the named database). They are quoted from `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 6 and `docs/review/B11_BOUND_ROLE_SUITE_COVERAGE.md`; they were not run by the author of this package, except the hash and collect-only commands whose output is shown above.

```bash
cd <repository root>
# 1. Integrity of the files under assessment (compare with section 3.1 and with the package you were given)
sha256sum clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql \
          clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql \
          clinical/schema.sql clinical/origin_guard.py clinical/parameter_logging_guard.py clinical/platform_access.py

# 2. Environment (scratch cluster; a superuser the tests may use)
export PY=/path/to/venv/bin/python
export CLINICAL_TEST_DSN="postgresql://postgres:<pw>@127.0.0.1:<port>/agent_db" CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 \
       PYTHONPATH=$PWD PYTHONDONTWRITEBYTECODE=1
export CLINICAL_TEST_PG_LOG=/path/to/the/scratch/server/log.txt     # only for the server-log tests

# 3. Default mode, one file at a time (each rebuilds schema public)
for f in test_onb41_onb51_migration_0025 test_onb41_parameter_logging_guard test_onb41_onb51_upgrade_rollback_with_data \
         test_onb51_platform_audit_visibility test_onb64_tenant_origin_guard test_onb64_reverse_proxy_real \
         test_verify_data11_migrations_and_rollback test_verify_data11_privileges_and_bypass test_verify_data11_http_surface; do
  $PY -m pytest -p no:cacheprovider -q --no-header -W ignore --tb=short clinical/tests/$f.py
done

# 4. Bound-role mode, then bound roles + mandatory second factor (the same files)
CLINICAL_TEST_BOUND_ROLES=1 $PY -m pytest -p no:cacheprovider -q clinical/tests/<file>.py
CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_MFA=1 $PY -m pytest -p no:cacheprovider -q clinical/tests/<file>.py

# 5. The catalogue as the database sees it (after applying 0001..0025 to a scratch database with `python -m clinical.migrate --migrate`)
psql "$SCRATCH" -Atc "select count(*) from pg_proc where pronamespace='public'::regnamespace and prosecdef"        # the repository expects 80
psql "$SCRATCH" -Atc "select has_column_privilege('clinical_platform','platform_operators','password_hash','SELECT')"  # expect f
python -m clinical.migrate --verify
```

To reproduce the logging matrix independently, follow the probe procedure in `docs/onboarding/ONB41_PARAMETER_LOGGING_VERIFICATION.md` ("Measurement") on your own PostgreSQL 15, 16 and 17 clusters. To reproduce the proxy scenarios, read `clinical/tests/test_onb64_reverse_proxy_real.py` (it needs an nginx binary and uvicorn).

## 7. What the assessor must decide

1. **ONB-41:** is the residual that remains after 0025 (guess submission and counted lockout through `platform_cred_*`; release of the encrypted TOTP secret after a correct password; application-held TOTP key) acceptable for a first hospital deployment, or must something further move into the database?
2. **ONB-41:** is the plaintext-password-as-bind-parameter design acceptable given the measured logging leaks, the application guard and the mandatory DBA settings? Is the guard's coverage (and its listed limits) sufficient, or must the design avoid sending the plaintext to the database (for example a client-side pre-hash)?
3. **ONB-51:** is the five-column function the right minimisation, and does it still give the hospital and GEPER a workable detection control for the operator-holds-the-token residual (R3)?
4. **ONB-64:** is the Origin / `Sec-Fetch-Site` rule (including the allow-list's precedence and the pass for requests with neither header) adequate for the tenant plane, given the platform plane uses a stricter variant?
5. Confirm or reject the **accepted residuals**: R1 (as narrowed), R3, R8, the ONB-55 application-only rule, and limitation 5 of `TENANT_PLANE_KNOWN_LIMITATIONS.md`.
6. Whether 0025 may be executed on a hospital database **given that 0024 has not been assessed** (the founder's condition says it may not be executed before 0024 is assessed; the assessor ranks the order, not the condition).

## 8. Questions for the assessor

1. Reading all eleven new function bodies in full: can any caller other than a bound active operator, or any role other than `clinical_platform`, reach a credential value, a hash, or an encrypted secret? Can `platform_cred_password_check`, `platform_cred_activation_check` or `platform_cred_step_up_secret` be used to learn anything about an operator that the service itself does not need?
2. Is `EXCEPTION WHEN OTHERS THEN RETURN FALSE` in `_platform_bcrypt_matches` acceptable, or does it hide failures that must be visible to an operator or to monitoring?
3. Does the timing-equalisation design (`_platform_equalise`; per-code loop in `platform_cred_consume_backup_code`) leak account existence, lock state, or the number of unused backup codes in a way that matters?
4. Do the `$2b$` / `$2y$` to `$2a$` prefix normalisation and the 72-byte rule behave identically to the Python bcrypt library for every hash form the application has ever written? Which hash forms must the assessor test beyond those listed (`$2a$`, `$2b$`, `$2y$`, `$gs256$`, costs 4 and 12)?
5. Is pgcrypto's `crypt` an acceptable implementation to run on the database host, in terms of CPU load under many parallel logins (no measurement exists)?
6. Is the application guard (`parameter_logging_guard.py`) correct and complete against PostgreSQL 15, 16 and 17 behaviour, including `log_min_duration_sample`, pgaudit (`pgaudit.log_parameter`), and statement-level logging set per database rather than per role? The verification document tests none of pgaudit.
7. Is a 5-minute cache of the guard verdict acceptable when a DBA can change logging settings at any time?
8. Should the `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING` opt-out exist at all in a production image?
9. For `platform_initial_admin_acceptances`: is returning `log_id` acceptable (cross-organisation sequence disclosure)? Is returning `outcome` needed? Is `p_org_id = NULL` (all organisations) acceptable for the platform role?
10. Does removing `ip_address` and user agent from the operator-visible record weaken the design-2d detection control enough to require another control?
11. For the origin guard: are there state-changing routes reachable by `GET`, `HEAD` or `OPTIONS` (the census pins `107 tenant routes` in the register; verify independently)? Are there method-override mechanisms?
12. Is it acceptable that an allow-listed origin bypasses the `Sec-Fetch-Site` check? What criteria must the hospital meet before listing an origin?
13. Is passing requests that carry neither `Origin` nor `Sec-Fetch-Site` acceptable for the tenant plane (non-browser clients), given proxies can strip headers?
14. Does the guard run before every route's own dependencies and before session lookup on every route, including the two login routes (login CSRF)? The module docstring says an application-level dependency runs first; the assessor should confirm for the installed FastAPI version (0.141.1 in the readiness report).
15. Is the evidence that was run only on engineering-controlled scratch PostgreSQL 15, 16 and 17 and one nginx 1.24 sufficient, or must the assessor run any of it on the hospital's PostgreSQL version and proxy?

## 9. Acceptance criteria (proposed by engineering for the assessor to amend or replace; nothing here is an acceptance)

The register rows ONB-41, ONB-51 and ONB-64 stay OPEN (status changes are the coordinator's, not this package's) until all of the following exist:
1. A written assessment report from the named assessor (blank below) covering sections 7 and 8, with each finding and its disposition.
2. The assessor reproduced the hashes in 3.1 on the frozen copy they were given and recorded any difference.
3. The assessor ran, or explicitly declined to run, the reproduction commands of section 6, and recorded the pass counts they observed on each PostgreSQL major version they used.
4. For every residual in section 5 the founder's recorded acceptance or rejection (tracker F-07 is the existing mechanism).
5. If the assessor requires changes, a new frozen copy with new hashes and a re-assessment of the changed parts.
6. Independent assessment of 0024 completed before 0025 is executed on any hospital or production database (the founder's condition).

## 10. Sign-off (all fields blank; to be completed by the named role in their own hand)

| Field | Independent assessor | Founder |
|---|---|---|
| Name and role | to be completed by the independent assessor | to be completed by the founder |
| Organisation and independence statement (did not write the code under assessment) | to be completed by the independent assessor | n/a |
| Frozen copy hashes received (list or reference) | to be completed by the independent assessor | n/a |
| Findings and dispositions (reference to the signed report) | to be completed by the independent assessor | to be completed by the founder (acceptance or rejection per residual) |
| Decision on ONB-41 / ONB-51 / ONB-64 | to be completed by the independent assessor | to be completed by the founder |
| Signature | to be completed by the independent assessor | to be completed by the founder |
| Date | to be completed by the independent assessor | to be completed by the founder |
