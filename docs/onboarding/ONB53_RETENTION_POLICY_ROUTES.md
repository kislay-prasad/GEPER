# ONB-53: `GET` and `PUT /admin/organisation/retention-policy` (founder decision: option C)

Status: implemented in the tenant app (`clinical/`), not reviewed by Clinical, a DBA or an independent assessor. **The clinical floor is an engineering default. Clinical's approved range is still PENDING and must replace it before go-live** (section 5).

## 1. What was decided and what was built

`docs/review/FOUNDER_DECISION_BRIEFS_FINAL.md` (ONB-53) offered (A) no routes, (B) routes over the existing `set_retention_policy`, (C) routes with a step-up ticket (a new D5 purpose) and a clinical floor above the DAO's 1-day default minimum. The founder approved **C**. The risk C answers: a taken-over Administrator session could otherwise shorten a hospital's retention to one day and the purge job would destroy clinical data.

No migration, no new definer function. The table `retention_policies` (0002), its grants and `DataAccess.set_retention_policy` / `get_retention_policy` / `get_retention_policy_minor` are unchanged and `set_retention_policy` is still reachable by no route.

| Piece | Where |
|---|---|
| `GET /admin/organisation/retention-policy` | `clinical/admin_endpoints.py::read_retention_policy` over `DataAccess.read_retention_policy` (Administrator only; reads the caller's organisation only) |
| `PUT /admin/organisation/retention-policy` | `clinical/admin_endpoints.py::put_retention_policy` over `DataAccess.set_retention_policy_confirmed` (gate-and-delegate: floor, ticket, then the unchanged `set_retention_policy`) |
| step-up purpose `retention_policy_change` | appended to `STEP_UP_PURPOSES` (append-only tuple) in `clinical/data_access.py` |
| floor configuration | `resolve_retention_floors`, `RETENTION_POLICY_FLOOR_DAYS`, `RETENTION_POLICY_FLOOR_MINOR_DAYS` in `clinical/data_access.py` |

The artefact class is fixed to `vcf` (the only class with a purge path, `RETENTION_ARTEFACT_CLASSES`); the organisation is the session's. Neither is in the request, and the body is `extra="forbid"`.

## 2. The routes

`GET` returns `{artefact_class, retention_days, retention_days_minor, effective_retention_days, effective_retention_days_minor, min_days, max_days, floor_days, floor_minor_days}`. `retention_days*` are the stored overrides (`null` = not set); `effective_*` is the override or else the product default (1825 adult, 3650 minor, `clinical/retention.py`).

`PUT` body: `retention_days` (whole number, required), `retention_days_minor` (whole number, or `null`/omitted), `totp_code` (the caller's own fresh authenticator code; **required for every change**). It **replaces** the stored row: an omitted minor override is cleared (minors then get the product default, which is never below the minor floor). The response is the policy as `GET` shows it.

| Refusal | Status and body |
|---|---|
| no session | 401 generic |
| not an Administrator (with or without a code) | 403 `Not permitted.` (the role gate runs before the step-up; the step-up route code returns the same refusal) |
| no code, wrong code, replayed code, another person's code, ticket bound to other values | 403 `{"detail":"step_up_failed"}` (the existing convention of every step-up act) |
| value below the floor | 422 `below_clinical_floor` |
| value above `RETENTION_POLICY_MAX_DAYS` (36500) | 422 `above_maximum` |
| not a whole number (string, float, boolean, null adult) / unknown field / organisation or class in the body | 422 (pydantic, without echoing the input: `NoEchoRoute`) or `invalid_value` |

Order inside the data layer: role, values (a refused value spends no ticket; the code the route already consumed to issue it is spent, as for every step-up route), ticket, write, `admin_step_up_verified`.

## 3. Step-up purpose

`retention_policy_change`, issued by `issue_admin_step_up` exactly like `privileged_invitation_resend` and `contact_change`: a fresh authenticator code (the replay-guarded, lockout-counted `_require_step_up`), a sealed ticket bound to user, organisation, purpose and **target**, valid 120 seconds, single use (`ticket_replayed`). The target is `vcf:<adult days>:<minor days or "default">` (`DataAccess.retention_policy_target`), so a ticket confirms **exactly the values it was issued for** and cannot be reused for another value. The audit row's target kind is `organisation` (the organisation id), as for `contact_change`.

Audit: `retention_policy_set` (written by `set_retention_policy`, details: class, adult days, minor days; a refused attempt is audited with outcome `denied` by the wrapper's `audit_denials_only`), `admin_step_up_verified` (act `retention_policy_change`, after the write, same transaction) and, for a refusal, `admin_step_up_refused` with a fixed reason word. No code or ticket is ever recorded. `retention_policy_set` was already in `ADMIN_ACTIVITY_ACTIONS`, so an Administrator sees changes in `GET /admin/activity`.

## 4. The clinical floor: configuration, default and rationale

| Variable | Default | Meaning |
|---|---|---|
| `CLINICAL_RETENTION_POLICY_FLOOR_DAYS` | `1825` | the shortest ADULT period the route accepts |
| `CLINICAL_RETENTION_POLICY_FLOOR_MINOR_DAYS` | `3650` | the shortest MINOR period the route accepts |

**Rationale for the default (engineering, not clinical).** The product's own defaults (`DEFAULT_ADULT_VCF_RETENTION_DAYS = 5 * 365 = 1825`, `DEFAULT_MINOR_VCF_RETENTION_DAYS = 10 * 365 = 3650`, "five years minimum, ten for minors", ruling D2 re-ruled 2026-09-09, chosen within NABL 112A 7.8.5(b)(iv); `docs/review/CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`) are the only retention numbers the repository already treats as a floor. Using them as the route floor means an Administrator can lengthen retention but can never make it shorter than an organisation that configured nothing already gets. That is the most conservative value that invents no new number. It is **not** a legal or clinical finding, and it may be wrong in either direction (too long for an organisation whose counsel says a shorter period is lawful; Clinical may also want a different minor rule). A test pins the two literals to the `retention.py` constants (`test_the_engineering_default_equals_the_products_own_default_periods`).

**Fail closed.** `resolve_retention_floors` runs when `clinical.data_access` is imported. Unset or blank gives the default (raised to `RETENTION_POLICY_MIN_DAYS` if a deployment raised that bound above it). A value that is not a whole number, is **below `RETENTION_POLICY_MIN_DAYS`** (the DAO minimum, never lower than the DAO bound), is above `RETENTION_POLICY_MAX_DAYS`, or a minor floor below the adult floor, raises `ConfigurationError`: the service does not start. (The DAO's own bounds keep their older lenient behaviour, an invalid override falls back to the default.) The DAO sanity range `[RETENTION_POLICY_MIN_DAYS, RETENTION_POLICY_MAX_DAYS]` still applies underneath, so the effective accepted range of the route is `[floor, 36500]`.

The floor binds the route and `set_retention_policy_confirmed` only. `DataAccess.set_retention_policy` keeps the DAO range (a value of 1 day still works for a caller that holds a data-layer handle; it is reachable by no route, and the database-level actor risk named in the brief is unchanged).

## 5. What Clinical must still confirm before go-live

1. The approved adult and minor floors (and whether a minor rule is wanted at all) to set as `CLINICAL_RETENTION_POLICY_FLOOR_DAYS` / `_FLOOR_MINOR_DAYS` in place of the engineering default. **PENDING; not supplied.**
2. Whether an upper bound below 36500 days is wanted (`CLINICAL_RETENTION_POLICY_MAX_DAYS`).
3. Whether lengthening should also need a second person (the route needs one Administrator and one fresh code; a two-person rule was not requested and is not built).
4. That the purge job's behaviour for an organisation that sets a longer period than the default is acceptable (records are kept longer; nothing is shortened for already created VCFs: the period is resolved at VCF creation, `clinical/retention.py`, so a PUT changes only artefacts created afterwards).

No ACMG or other clinical interpretation rule is touched by this change.

## 6. Census and generated documents changed

| Item | Before | After |
|---|---|---|
| tenant routes (`test_w132_structural_guards.py::TestTheRouteCensus` EXPECTED and count; `test_w157_laboratory_reachability.py` count) | 107 | 109 |
| `ROLE_AND_PERMISSION_MATRIX.md` (generated block regenerated with `generate_role_permission_matrix.py --update-doc`; section 3 step-up table, one hand-written row) | 107 method+path pairs, Administrator 47 routes | 109, Administrator 49 routes |
| `--check-isolation-coverage` | complete | complete (neither route carries a path parameter) |
| `STAFF_ADMINISTRATION_API.md` | none | section 5.1 |
| `ENVIRONMENT_VARIABLES_AND_SECRETS.md` | none | the two floor variables |

Regenerating the matrix also added one pre-existing platform-app row (`GET /platform/audit/initial-administrator-acceptances`) that the committed matrix had not listed. Hash manifests that name `ROLE_AND_PERMISSION_MATRIX.md` (`ENGINEERING_HANDOFF_PACKAGE_v1.sha256`, `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`) were NOT touched and are now stale for that file; they are out of this change's scope and must be refreshed by their owner.

## 7. Test evidence

`clinical/tests/test_onb53_retention_policy_routes.py` (unit, DAO and bound-role HTTP; markers `password_policy`, `mandatory_mfa`): floor configuration (default, override, malformed or below-DAO-minimum refuses to start, raised DAO minimum); DAO (ticket required, bound to the values, other-act ticket refused, single use, other organisation's ticket refused, below floor refused before a ticket is spent, floor and maximum accepted, above maximum, non-integers, unknown class, every non-Administrator role refused for read and set, PUT replaces and clears the minor override, both audit rows); HTTP (`GET` for the Administrator, refused for the six other human roles and anonymous; `PUT` allowed after step-up, 403 `step_up_failed` for no, wrong, replayed or foreign code, 422 below floor and above maximum, malformed bodies without echo, six other roles refused with and without a code, organisation isolation both directions with a body that tries to name an organisation).

| Run | Result |
|---|---|
| `test_onb53_retention_policy_routes.py`, default mode | 75 passed |
| same, `CLINICAL_TEST_BOUND_ROLES=1` | 75 passed |
| same, `CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_MFA=1` | 75 passed |
| full `clinical/tests` (PostgreSQL 16 scratch cluster, default mode) | 6719 passed, 2 skipped, 1 failed in 2957.79 s: the one failure is `test_stab_data11_application_cutover.py::TestTheWiringIsPinned::test_the_test_suite_selects_legacy_mode_in_exactly_the_two_conftests`, caused by a separate concurrent change (`test_vf25_mfa_pin_guard.py`, VF-25), not by ONB-53 |
| `ruff check .` | 1 finding, in `clinical/tests/test_vf25_mfa_pin_guard.py` (VF-25), none in ONB-53 files |
| `mypy --config-file mypy.ini` / `mypy-wide.ini` | no issues (14 / 187 source files) |

Existing tests whose pins ONB-53 had to extend (found by running them, never loosened): `test_w132_structural_guards.py` (EXPECTED set, count 107 to 109), `test_w157_laboratory_reachability.py` (109), `test_w152_admin_surface.py` (request-model list; one-domain-call-per-handler list and rename map), `test_onb_dao_structural.py` (step-up vocabulary; spender set), `test_onb_stepup_admin_grant_dao.py` (vocabulary), `test_w139_remaining_w132_items.py` (91 staff routes, 728 refusal cases, `_call` learned `PUT`, own-shape rows), `test_verify_data11_http_surface.py` (the PUT's 422 carries `Cache-Control: no-store` from `NoEchoRoute`, declared by name), `test_dbp31_transaction_guard.py` (the new method is in the documented write-then-refuse allow-list with its reason).

Negative controls (the code was changed, the new test file run, and the code restored byte for byte, checked with `cmp`):

| Mutation | Result |
|---|---|
| delete the floor check (`if value < floor: raise ...`) in `set_retention_policy_confirmed` | 7 failed, 68 passed (the `below_the_floor` DAO and HTTP tests and the minor-floor test) |
| delete the step-up (`_require_step_up_ticket` and `_record_step_up_verified`) | 8 failed, 67 passed (no-ticket, wrong-ticket, replay, other-organisation ticket, audit and HTTP step-up tests) |
