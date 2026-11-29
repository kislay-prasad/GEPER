# B11: the clinical suite run under the bound database roles (coverage, classification, findings)

**Status.** Engineering evidence on scratch PostgreSQL only (PostgreSQL 16.15, 2026-11-29). Nothing here is an independent assessment, a hospital approval or a
statement about any production database. Numbers below are measured, not estimated; what is NOT covered is stated in section 8. B11 is **not** declared closed by
this document: it reports coverage.

## 1. What B11 was, and what was built

Until now `clinical/tests/conftest.py` pinned `CLINICAL_TENANT_MODE=legacy` for about 4,900 tests, which call the data-access layer over the database OWNER's
connection (a superuser: no privilege check, no row-level security). They proved behaviour, not that the behaviour survives the restricted roles the product
connects as. The cutover suites (`test_stab_data11_*`, `test_verify_data11_*`) use the real roles but with their own fixtures.

The harness (opt-in, the default run is unchanged): `CLINICAL_TEST_BOUND_ROLES=1`. Files: `clinical/tests/bound_roles.py` (mechanism),
`clinical/tests/bound_roles_classification.py` (the ONE place a method is routed differently or a test is exempt, each with its reason),
`clinical/tests/bound_roles_report.py` (turns a run into the numbers below), wiring in `clinical/tests/conftest.py` (three small fixtures).

* **DAO level.** `DataAccess.__init__` is wrapped: an object built over a superuser connection in the legacy mode gets a role-routing connection; every method
  (public and private) is wrapped so that, for the duration of the OUTERMOST call, every statement runs under `SET LOCAL ROLE clinical_web | clinical_worker |
  clinical_auth` with the matching `tenant_mode` (a worker's system session routes to `clinical_worker`; `login`, `patient_login`, the MFA enrolment / recovery and
  credential methods route to `clinical_auth`; `provision_organisation` to `clinical_app`; `RetentionPrincipal` to `clinical_retention`). Setup and assertions keep
  using the owner connection and the SAME transaction (uncommitted fixture data is visible). PostgreSQL then applies the role's table, column and function
  privileges and its row-level security exactly as for a login as that role. The tenant is bound from a REAL token: `login` mints one through `mint_session` as
  `clinical_auth`; sessions a test built by hand are adopted (the owner stamps a token hash on the row), and a legacy session id presented to `session_valid` /
  a TestClient cookie is translated to the token minted for it.
* **HTTP level.** In the same run, tests that do not carry `bound_tenancy` get the production default: no `CLINICAL_TENANT_MODE`, and `CLINICAL_WEB_DSN`,
  `CLINICAL_AUTH_DSN`, `CLINICAL_WORKER_DSN` = real logins as the three roles. The app therefore opens its own connections as `clinical_web` / `clinical_auth`.
* **Real login, real second factor.** The mass run keeps the suite's MFA pin (a login by a test is a password login). The production state with a REAL
  enrolled factor and sessions obtained only from `POST /auth/login` is `test_b11_http_real_login_bound_roles.py` (17 tests, section 6).
* **What the DAO-level mechanism does NOT reproduce:** per-role connection settings (`ALTER ROLE ... SET`), `pg_hba.conf`, CONNECT / connection limits, and
  `session_user` (still the owner). `SET LOCAL ROLE` is transaction-local, so a role can never leak into the owner's fixture code, and `current_user` is the role
  for definer functions and policies. Real logins are exercised by the HTTP level and by every cutover / verify test.
* Aids for triage (env, all optional): `CLINICAL_TEST_BOUND_ROLES_STATS` (per-test routed calls), `_SQL` (every distinct statement per role), `_HTTP` (every request
  status), `_DETECT` (a statement a request / worker role ran in a transaction that was NOT bound to a tenant), `_TRACE` (ordered statements).

## 2. Commands and results

```bash
cd /home/user/GEPER
export CLINICAL_TEST_DSN="postgresql://postgres:<pw>@127.0.0.1:<port>/agent_db" CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER
# default run (unchanged)
$PY -m pytest -p no:cacheprovider -q clinical/tests
# the same suite under the bound roles (split in two halves over two scratch clusters to halve the time)
CLINICAL_TEST_BOUND_ROLES=1 CLINICAL_TEST_BOUND_ROLES_STATS=stats.jsonl CLINICAL_TEST_BOUND_ROLES_SQL=sql.json CLINICAL_TEST_BOUND_ROLES_HTTP=http.json \
CLINICAL_TEST_BOUND_ROLES_DETECT=unbound.json $PY -m pytest -p no:cacheprovider -q --junitxml=bound.xml <modules>
# the numbers
$PY -m clinical.tests.bound_roles_report --junit bound_a.xml bound_b.xml --stats stats_a.jsonl stats_b.jsonl --default-junit default_a.xml default_b.xml
```

| run (final tree of 2026-11-29, scratch PostgreSQL 16.15) | tests | passed | failed | skipped |
|---|---:|---:|---:|---:|
| default (owner connection, legacy pin) | 5,242 | 5,232 | 8 | 2 |
| **bound roles** (`CLINICAL_TEST_BOUND_ROLES=1`) | 5,242 | **5,232** | **8** | 2 |

The 8 failures are **the same 8 in both runs** and are not caused by the roles: three route-count pins (`test_idn08_handlers_run_off_the_event_loop`,
`test_w157_laboratory_reachability`, `test_w139_remaining_w132_items` counted 82/93/632 routes; other workers added routes), four `test_stab_slim_image_renderer`
tests (the renderer now imports `geper/review/manifest_signing.py` and `revocation.py`, which the slim image's file list does not copy) and
`test_stab_data06_release_vs_retraction` (RPT-13 now refuses a release of a retracted report; the test pins the older behaviour). They belong to the workers who
made those changes. The skipped test(s): the two "server logging every statement" tests need the PostgreSQL server binaries as an unprivileged user (see section 7);
they were run separately against a scratch server log, under the default AND the bound option, and passed.

**Coverage numbers (bound run).**

| measure | tests |
|---|---:|
| all tests collected in `clinical/tests` | 5,242 |
| exempt, run exactly as in the default run (reason per test below) | 74 |
| run with the harness ON | 5,168 |
| of those, tests in which at least ONE data-access call ran under a restricted role | **2,517** |
| tests that needed an adaptation (token adoption / id-to-token / cookie translation) | 214 |
| tests in modules whose code opens its own REAL role connections (already restricted, not routed): cutover, verify, callset, privilege boundary, B11 | 746 |
| tests in modules that exercise DDL / migrations / provisioning at owner level (nothing to route) | 590 |
| tests in offline / structural modules (no database call under test) | 677 |
| tests inside routed modules that make no data-access call (structure, pure functions) | 638 |

So **2,517 of 5,242 tests (48%) ran data-access calls through the restricted roles by routing, and a further 746 (14%) are cutover / verification tests that open real
role logins themselves: about 62% of the suite exercises a restricted role.** The rest tests code with no database privilege question (structure, documents,
migration DDL, owner-level provisioning), or is exempt (74, section 4).

Calls routed in the run: `clinical_web` **22,453**, `clinical_auth` **11,145** (10,678 logins), `clinical_worker` **1,807**, `clinical_retention` 37,
`clinical_app` (provisioning) 32. Run as the OWNER on purpose: 16,610 calls, of which `create_user` 12,346 and `create_organisation` 4,196 are FIXTURE BUILDERS with
no served route (production creates organisations and users through the provisioning CLI and the Administrator route `create_staff_user`, both of which ARE
routed and tested), and 68 are internal helpers a test calls directly with no session (nothing can bind a tenant for them; they run inside routed calls
everywhere else). Distinct statements the data-access layer sent per role in the run: web 357, worker 60, auth 57, retention 52, provisioning 8.

## 3. Classification of every module

Classes: **RUN-BOUND-OK** (runs bound, nothing adapted, nothing exempt), **ADAPTED** (at least one test needed the token / cookie adaptation or is exempt for a
reason), **EXEMPT-WITH-REASON** (the whole module is run as in the default run). "tests with >=1 routed call" is the honest column: a RUN-BOUND-OK module with 0
there never calls the data-access layer under a restricted role (the last column says what it does instead, by a grep heuristic).

Summary: 163 modules RUN-BOUND-OK (4,023 tests), 33 ADAPTED (1,198), 3 EXEMPT-WITH-REASON (21).

| module | class | tests | passed | failed | also fail in default run | exempt tests | tests needing an adaptation | tests with >=1 routed call | what the zero-routed modules do |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| test_approval_hash_timezone | RUN-BOUND-OK | 59 | 59 | 0 | 0 | 0 | 0 | 39 |  |
| test_b11_bound_role_regressions | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_b11_catalogue_conformance | RUN-BOUND-OK | 8 | 8 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_b11_dao_cross_tenant_census | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_b11_http_real_login_bound_roles | RUN-BOUND-OK | 17 | 17 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_b11_worker_and_compromised_credentials | RUN-BOUND-OK | 24 | 24 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_bootstrap_empty_database | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_dao | RUN-BOUND-OK | 50 | 50 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_lifecycle_db | RUN-BOUND-OK | 206 | 206 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_callset_m3_policy_c | RUN-BOUND-OK | 43 | 43 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_migration | RUN-BOUND-OK | 17 | 17 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_review_fixes | RUN-BOUND-OK | 46 | 46 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_wave3 | RUN-BOUND-OK | 58 | 58 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_wave4 | RUN-BOUND-OK | 37 | 37 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_callset_wave5 | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_clinical_domain | RUN-BOUND-OK | 117 | 117 | 0 | 0 | 0 | 0 | 117 |  |
| test_closure_auth14_password_policy | ADAPTED | 77 | 77 | 0 | 0 | 0 | 1 | 77 |  |
| test_closure_auth15_mandatory_mfa | ADAPTED | 66 | 66 | 0 | 0 | 1 | 13 | 65 |  |
| test_closure_d09_key_custody | RUN-BOUND-OK | 37 | 37 | 0 | 0 | 0 | 0 | 1 |  |
| test_closure_d09_two_custodian | RUN-BOUND-OK | 27 | 27 | 0 | 0 | 0 | 0 | 27 |  |
| test_closure_data10_retention_policy_range | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 20 |  |
| test_closure_data11_residual_risks | RUN-BOUND-OK | 49 | 48 | 0 | 0 | 0 | 0 | 44 |  |
| test_closure_data13_exception_resolution | RUN-BOUND-OK | 9 | 9 | 0 | 0 | 0 | 0 | 8 |  |
| test_closure_data14_audit_details_bounds | RUN-BOUND-OK | 16 | 16 | 0 | 0 | 0 | 0 | 10 |  |
| test_closure_data15_fastq_duplicate_content | RUN-BOUND-OK | 11 | 11 | 0 | 0 | 0 | 0 | 11 |  |
| test_closure_data16_rpt19_portal_tombstone | RUN-BOUND-OK | 16 | 16 | 0 | 0 | 0 | 0 | 14 |  |
| test_closure_data16_rpt19_withdrawn_reports | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 32 |  |
| test_closure_rpt13_retraction_propagation | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 20 |  |
| test_consent_characterization | RUN-BOUND-OK | 25 | 25 | 0 | 0 | 0 | 0 | 24 |  |
| test_consent_matrix_document | RUN-BOUND-OK | 3 | 3 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_content_immutability_trigger | RUN-BOUND-OK | 12 | 12 | 0 | 0 | 0 | 0 | 12 |  |
| test_db_guard | EXEMPT-WITH-REASON | 3 | 3 | 0 | 0 | 3 | 0 | 0 |  |
| test_dbp11_migration_0012_report_chain_uniqueness | RUN-BOUND-OK | 19 | 19 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_dbp31_transaction_guard | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_dbp32_migration_0013_actor_integrity_and_indexes | RUN-BOUND-OK | 68 | 68 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_e10_retraction_composition | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_exception_endpoints | RUN-BOUND-OK | 10 | 10 | 0 | 0 | 0 | 0 | 10 |  |
| test_exception_endpoints_http | ADAPTED | 13 | 13 | 0 | 0 | 0 | 7 | 13 |  |
| test_exception_models | RUN-BOUND-OK | 21 | 21 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_fastq_scanner | RUN-BOUND-OK | 15 | 15 | 0 | 0 | 0 | 0 | 15 |  |
| test_fastq_sets_schema | RUN-BOUND-OK | 14 | 14 | 0 | 0 | 0 | 0 | 11 |  |
| test_genome_analysis | RUN-BOUND-OK | 114 | 114 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_genome_analysis_endpoints | RUN-BOUND-OK | 73 | 73 | 0 | 0 | 0 | 0 | 55 |  |
| test_genome_frontend_fixture | RUN-BOUND-OK | 2 | 2 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_genome_map_endpoints | RUN-BOUND-OK | 33 | 33 | 0 | 0 | 0 | 0 | 33 |  |
| test_genome_structural | RUN-BOUND-OK | 69 | 69 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_genome_structural_storage | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_identity | ADAPTED | 32 | 32 | 0 | 0 | 2 | 1 | 17 |  |
| test_idn08_handlers_run_off_the_event_loop | RUN-BOUND-OK | 6 | 5 | 1 | 1 | 0 | 0 | 2 |  |
| test_ops_n05_n13_n14_deployment_files | RUN-BOUND-OK | 33 | 33 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_ops_n12_role_password_verifier | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_patient_identity | ADAPTED | 46 | 46 | 0 | 0 | 2 | 5 | 37 |  |
| test_phase_5d_orchestration | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 6 |  |
| test_phase_5d_retry_scheduler | RUN-BOUND-OK | 14 | 14 | 0 | 0 | 0 | 0 | 8 |  |
| test_phase_6_approval_release | RUN-BOUND-OK | 22 | 22 | 0 | 0 | 0 | 0 | 22 |  |
| test_phase_6_review_methods | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 34 |  |
| test_phase_6_submit_for_review | RUN-BOUND-OK | 18 | 18 | 0 | 0 | 0 | 0 | 18 |  |
| test_phase_7_commit1_hash_locking | RUN-BOUND-OK | 15 | 15 | 0 | 0 | 0 | 0 | 15 |  |
| test_phase_7_commit2_amendments | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 33 |  |
| test_phase_7_commit3_reanalysis | RUN-BOUND-OK | 14 | 14 | 0 | 0 | 0 | 0 | 14 |  |
| test_phase_7_commit4_retention | RUN-BOUND-OK | 48 | 48 | 0 | 0 | 0 | 0 | 39 |  |
| test_portal_endpoints_http | ADAPTED | 19 | 19 | 0 | 0 | 0 | 14 | 16 |  |
| test_privilege_boundary | RUN-BOUND-OK | 126 | 126 | 0 | 0 | 0 | 0 | 25 |  |
| test_r10_clinician_identity | RUN-BOUND-OK | 14 | 14 | 0 | 0 | 0 | 0 | 14 |  |
| test_r9_amendment_defects | RUN-BOUND-OK | 9 | 9 | 0 | 0 | 0 | 0 | 9 |  |
| test_record_pipeline_result | RUN-BOUND-OK | 12 | 12 | 0 | 0 | 0 | 0 | 12 |  |
| test_rem_0012_0013_upgrade_and_recovery | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_rem_api_error_handling | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_rem_bootstrap_concurrency | RUN-BOUND-OK | 2 | 2 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_rem_bootstrap_privilege_preflight | RUN-BOUND-OK | 12 | 12 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_rem_data_preflight | RUN-BOUND-OK | 46 | 46 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_rem_dbp11_report_chain_concurrency | RUN-BOUND-OK | 8 | 8 | 0 | 0 | 0 | 0 | 7 |  |
| test_rem_lock_order_and_concurrency | RUN-BOUND-OK | 12 | 12 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_rem_lock_order_contract | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_rem_migration_runner_lock_strategy | RUN-BOUND-OK | 13 | 13 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_rem_runner_ordering_and_retry | RUN-BOUND-OK | 9 | 9 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_report_state_is_a_control | RUN-BOUND-OK | 18 | 18 | 0 | 0 | 0 | 0 | 18 |  |
| test_s2_audit_and_validation | RUN-BOUND-OK | 30 | 30 | 0 | 0 | 0 | 0 | 21 |  |
| test_service_probes | ADAPTED | 9 | 9 | 0 | 0 | 5 | 0 | 0 | database-DDL-or-owner-level |
| test_stab_auth01_exception_role_gate | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 7 |  |
| test_stab_auth03_data07_login_races | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 6 |  |
| test_stab_auth05_audit_actor_role | RUN-BOUND-OK | 3 | 3 | 0 | 0 | 0 | 0 | 3 |  |
| test_stab_auth09_input_bounds | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_stab_auth09_route_census_hostile_inputs | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 7 |  |
| test_stab_auth12_connection_bound_and_readyz | RUN-BOUND-OK | 30 | 30 | 0 | 0 | 0 | 0 | 20 |  |
| test_stab_auth14_credential_lifecycle | ADAPTED | 54 | 54 | 0 | 0 | 1 | 4 | 48 |  |
| test_stab_auth15_second_factor_switch | ADAPTED | 4 | 4 | 0 | 0 | 0 | 3 | 4 |  |
| test_stab_auth_batch2_login_bounds_headers_system_session_dupe_email | RUN-BOUND-OK | 3 | 3 | 0 | 0 | 0 | 0 | 3 |  |
| test_stab_d07_artifact_store | RUN-BOUND-OK | 32 | 32 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_stab_d07_final_artifact_gate | RUN-BOUND-OK | 36 | 36 | 0 | 0 | 0 | 0 | 36 |  |
| test_stab_data02_pipeline_and_receipt_gates | RUN-BOUND-OK | 9 | 9 | 0 | 0 | 0 | 0 | 9 |  |
| test_stab_data05_order_state_races | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 4 |  |
| test_stab_data06_release_vs_retraction | RUN-BOUND-OK | 1 | 0 | 1 | 1 | 0 | 0 | 1 |  |
| test_stab_data08_decorator_order | RUN-BOUND-OK | 2 | 2 | 0 | 0 | 0 | 0 | 1 |  |
| test_stab_data09_data11_as_the_roles | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_stab_data11_application_cutover | ADAPTED | 164 | 164 | 0 | 0 | 1 | 0 | 131 |  |
| test_stab_data11_database_authenticated_isolation | RUN-BOUND-OK | 52 | 52 | 0 | 0 | 0 | 0 | 47 |  |
| test_stab_data11_isolation_review | RUN-BOUND-OK | 20 | 20 | 0 | 0 | 0 | 0 | 19 |  |
| test_stab_data11_tenant_isolation | RUN-BOUND-OK | 58 | 58 | 0 | 0 | 0 | 0 | 54 |  |
| test_stab_data12_consent_supersession_and_withdrawal | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_stab_founder_batch1_report_rules | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 6 |  |
| test_stab_founder_batch2_two_person | RUN-BOUND-OK | 11 | 11 | 0 | 0 | 0 | 0 | 11 |  |
| test_stab_founder_batch3_perimeter_and_privacy | RUN-BOUND-OK | 25 | 25 | 0 | 0 | 0 | 0 | 3 |  |
| test_stab_job04_vcf_preflight_completeness | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_stab_job07_scanner_containment | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_stab_migrations_0014_0017 | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_stab_open_issues_codelevel | RUN-BOUND-OK | 15 | 15 | 0 | 0 | 0 | 0 | 7 |  |
| test_stab_ops_n11_security_tunables | RUN-BOUND-OK | 10 | 10 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_stab_overnight_auth08_revocation | ADAPTED | 4 | 4 | 0 | 0 | 0 | 2 | 2 |  |
| test_stab_overnight_data_gates | RUN-BOUND-OK | 15 | 15 | 0 | 0 | 0 | 0 | 14 |  |
| test_stab_overnight_report_workflow | RUN-BOUND-OK | 17 | 17 | 0 | 0 | 0 | 0 | 15 |  |
| test_stab_overnight_retention_cascade | RUN-BOUND-OK | 2 | 2 | 0 | 0 | 0 | 0 | 2 |  |
| test_stab_overnight_review_routes | RUN-BOUND-OK | 19 | 19 | 0 | 0 | 0 | 0 | 19 |  |
| test_stab_rpt01_final_report | RUN-BOUND-OK | 14 | 14 | 0 | 0 | 0 | 0 | 14 |  |
| test_stab_rpt01_rpt04_routes | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 7 |  |
| test_stab_rpt02_d02_vcf_sample | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 23 |  |
| test_stab_rpt02_platform_sample_id | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 5 |  |
| test_stab_rpt04_post_retraction_review | RUN-BOUND-OK | 10 | 10 | 0 | 0 | 0 | 0 | 10 |  |
| test_stab_rpt07_release_verifies_integrity | RUN-BOUND-OK | 2 | 2 | 0 | 0 | 0 | 0 | 2 |  |
| test_stab_slim_image_renderer | RUN-BOUND-OK | 14 | 10 | 4 | 4 | 0 | 0 | 0 | offline-structural |
| test_stab_tst_n09_tenant_isolation_route_census | RUN-BOUND-OK | 1 | 1 | 0 | 0 | 0 | 0 | 1 |  |
| test_staff_directory_endpoints | RUN-BOUND-OK | 37 | 37 | 0 | 0 | 0 | 0 | 37 |  |
| test_staff_read_endpoints | RUN-BOUND-OK | 38 | 38 | 0 | 0 | 0 | 0 | 38 |  |
| test_stage1b_consents_index | RUN-BOUND-OK | 42 | 42 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_structural_vcf_v1_golden | RUN-BOUND-OK | 16 | 16 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_verify_data11_bound_role_functional | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_http_surface | RUN-BOUND-OK | 16 | 15 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_migrations_and_rollback | RUN-BOUND-OK | 5 | 5 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_verify_data11_pooling_and_transactions | RUN-BOUND-OK | 24 | 24 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_privileges_and_bypass | RUN-BOUND-OK | 44 | 44 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_provisioning_reach | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_sessions_and_authenticator | RUN-BOUND-OK | 36 | 36 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_verify_data11_tenant_matrix | RUN-BOUND-OK | 30 | 30 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_vf07_trusted_proxies | ADAPTED | 71 | 71 | 0 | 0 | 3 | 0 | 0 | offline-structural |
| test_vf08_package_generator | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_vf08_staged_migration | RUN-BOUND-OK | 16 | 16 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_w117_sole_signatory | RUN-BOUND-OK | 27 | 27 | 0 | 0 | 0 | 0 | 27 |  |
| test_w118_report_revision_reader | RUN-BOUND-OK | 34 | 34 | 0 | 0 | 0 | 0 | 34 |  |
| test_w120_audit_resource_id | RUN-BOUND-OK | 16 | 16 | 0 | 0 | 0 | 0 | 14 |  |
| test_w121_audit_optin_identifier | ADAPTED | 23 | 23 | 0 | 0 | 1 | 0 | 10 |  |
| test_w122_retraction | RUN-BOUND-OK | 43 | 43 | 0 | 0 | 0 | 0 | 41 |  |
| test_w126m_migration_concurrency | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_w126m_migration_mechanism | RUN-BOUND-OK | 31 | 31 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_w126m_readiness_reports_schema_state | EXEMPT-WITH-REASON | 6 | 6 | 0 | 0 | 6 | 0 | 0 |  |
| test_w126m_schema_equivalence | RUN-BOUND-OK | 4 | 4 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w129_exception_refusal_parity | ADAPTED | 6 | 6 | 0 | 0 | 0 | 4 | 6 |  |
| test_w129_exception_tenant_isolation | RUN-BOUND-OK | 8 | 8 | 0 | 0 | 0 | 0 | 8 |  |
| test_w129_laboratory_authority | RUN-BOUND-OK | 21 | 21 | 0 | 0 | 0 | 0 | 21 |  |
| test_w129_ordering_authority | RUN-BOUND-OK | 17 | 17 | 0 | 0 | 0 | 0 | 17 |  |
| test_w129_release_authority | RUN-BOUND-OK | 19 | 19 | 0 | 0 | 0 | 0 | 19 |  |
| test_w129c_fastq_session | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 7 |  |
| test_w132_database_state_is_not_disclosed | EXEMPT-WITH-REASON | 12 | 12 | 0 | 0 | 12 | 0 | 0 |  |
| test_w132_docs_surface | RUN-BOUND-OK | 8 | 8 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w132_login_refusal_parity | ADAPTED | 15 | 15 | 0 | 0 | 1 | 3 | 10 |  |
| test_w132_logout | ADAPTED | 39 | 39 | 0 | 0 | 2 | 15 | 33 |  |
| test_w132_staff_login_route | ADAPTED | 24 | 24 | 0 | 0 | 2 | 0 | 1 |  |
| test_w132_structural_guards | RUN-BOUND-OK | 33 | 33 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_w133_revocation | ADAPTED | 25 | 25 | 0 | 0 | 2 | 8 | 23 |  |
| test_w133_staff_revocation | ADAPTED | 14 | 14 | 0 | 0 | 1 | 11 | 13 |  |
| test_w133_structural_guards | RUN-BOUND-OK | 22 | 22 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w133d_writer_guard | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w134_patient_status | RUN-BOUND-OK | 33 | 33 | 0 | 0 | 0 | 0 | 28 |  |
| test_w135_patient_report_access | RUN-BOUND-OK | 36 | 36 | 0 | 0 | 0 | 0 | 31 |  |
| test_w136_trends_retraction | RUN-BOUND-OK | 35 | 35 | 0 | 0 | 0 | 0 | 28 |  |
| test_w137_patient_backend | ADAPTED | 24 | 24 | 0 | 0 | 2 | 0 | 22 |  |
| test_w138_patient_portal_api | ADAPTED | 19 | 19 | 0 | 0 | 9 | 0 | 6 |  |
| test_w139_remaining_w132_items | ADAPTED | 29 | 28 | 1 | 0 | 5 | 0 | 18 |  |
| test_w141_system_role_is_not_assignable | RUN-BOUND-OK | 7 | 7 | 0 | 0 | 0 | 0 | 5 |  |
| test_w143_adoption_proves_the_generation | ADAPTED | 12 | 12 | 0 | 0 | 2 | 0 | 0 | database-DDL-or-owner-level |
| test_w146_generation_survives_a_third_migration | RUN-BOUND-OK | 9 | 9 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_w147_migration_0003_retraction | ADAPTED | 28 | 28 | 0 | 0 | 4 | 0 | 0 | own-real-role |
| test_w149_migration_0004_amendment | ADAPTED | 37 | 37 | 0 | 0 | 3 | 0 | 9 |  |
| test_w151_migration_declaration_guards | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w152_admin_surface | ADAPTED | 48 | 48 | 0 | 0 | 0 | 32 | 34 |  |
| test_w153_first_administrator_bootstrap | ADAPTED | 25 | 25 | 0 | 0 | 0 | 1 | 16 |  |
| test_w154_role_revocation | ADAPTED | 50 | 50 | 0 | 0 | 0 | 37 | 38 |  |
| test_w155_patient_administration | ADAPTED | 50 | 50 | 0 | 0 | 0 | 20 | 24 |  |
| test_w156_retraction_reachability | ADAPTED | 35 | 35 | 0 | 0 | 0 | 11 | 25 |  |
| test_w157_laboratory_reachability | ADAPTED | 48 | 47 | 1 | 1 | 0 | 15 | 19 |  |
| test_w160_post_conditions_are_mandatory | RUN-BOUND-OK | 32 | 32 | 0 | 0 | 0 | 0 | 0 | database-DDL-or-owner-level |
| test_w161_migration_0005_vocabulary | RUN-BOUND-OK | 29 | 29 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w162_registration_and_consent | RUN-BOUND-OK | 67 | 67 | 0 | 0 | 0 | 0 | 32 |  |
| test_w164_mfa | ADAPTED | 72 | 72 | 0 | 0 | 0 | 7 | 38 |  |
| test_w165_provision_cli | RUN-BOUND-OK | 26 | 26 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_w166_catalogue_and_orders | RUN-BOUND-OK | 48 | 48 | 0 | 0 | 0 | 0 | 48 |  |
| test_w167_catalogue_integrity_migrations | RUN-BOUND-OK | 23 | 23 | 0 | 0 | 0 | 0 | 3 |  |
| test_w168_review_workflow | RUN-BOUND-OK | 74 | 74 | 0 | 0 | 0 | 0 | 67 |  |
| test_w169_portal_visibility | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 5 |  |
| test_w170_deployment_files | RUN-BOUND-OK | 45 | 45 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w171_compose_and_secrets | RUN-BOUND-OK | 86 | 86 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_w172_log_redaction_and_proxy | RUN-BOUND-OK | 46 | 46 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w173_session_ids_not_in_audit | ADAPTED | 16 | 16 | 0 | 0 | 4 | 0 | 4 |  |
| test_w174_human_tool_read_api | RUN-BOUND-OK | 33 | 33 | 0 | 0 | 0 | 0 | 32 |  |
| test_w175_concurrent_approval | RUN-BOUND-OK | 10 | 10 | 0 | 0 | 0 | 0 | 10 |  |
| test_w176_signoff_state | RUN-BOUND-OK | 25 | 25 | 0 | 0 | 0 | 0 | 25 |  |
| test_w6_managed_pg_preflight | RUN-BOUND-OK | 25 | 25 | 0 | 0 | 0 | 0 | 0 | own-real-role |
| test_w6_s3_endpoint_selection | RUN-BOUND-OK | 24 | 24 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w6_s3_policy_and_calls | RUN-BOUND-OK | 46 | 46 | 0 | 0 | 0 | 0 | 0 | offline-structural |
| test_w6_staging_smoke_checks | RUN-BOUND-OK | 6 | 6 | 0 | 0 | 0 | 0 | 0 | own-real-role |


## 4. Exemptions (every one has a reason; none is "it failed")

Exempt tests run exactly as in the default run and the option is removed from their environment (a test that spawns a process must not leak it). The same
table is `clinical/tests/bound_roles_classification.py`.

| test (fragment) | reason |
|---|---|
| `test_w132_staff_login_route.py::TestTheCookie::test_the_value_is_a_real_session_id_the_route_minted` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w132_staff_login_route.py::TestTheSessionRecordsWhoConnected::test_the_route_fills_ip_address_and_user_agent_with_what_the_client_presented` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_vf07_trusted_proxies.py::test_through_the_route_an_untrusted_peer_cannot_write_its_own_address_into_the_session_or_the_audit` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_vf07_trusted_proxies.py::test_through_the_route_a_configured_proxy_names_the_client_and_a_spoofed_left_hop_is_ignored` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_vf07_trusted_proxies.py::test_through_the_route_with_nothing_configured_the_header_is_ignored_even_from_a_proxy_address` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w173_session_ids_not_in_audit.py::TestStaffLoginAndLogout::test_neither_row_holds_the_session_id_and_they_correlate` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w173_session_ids_not_in_audit.py::TestStaffLoginAndLogout::test_two_sessions_carry_two_references` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w173_session_ids_not_in_audit.py::TestPatientLoginAndLogout::test_neither_row_holds_the_session_id_and_they_correlate` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w173_session_ids_not_in_audit.py::TestAdministratorEndsASession::test_the_target_is_recorded_as_a_reference_only` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w137_patient_backend.py::TestThePatientLogoutIsAuditedInItsOwnOrganisation::test_the_organisations_own_auditor_finds_the_patient_logout` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w137_patient_backend.py::TestThePatientLogoutIsAuditedInItsOwnOrganisation::test_the_positive_twin_each_organisation_sees_exactly_its_own` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w121_audit_optin_identifier.py::TestTheCreatorsStillRecordTheirIds::test_login_records_the_session_id_not_the_session_repr` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w138_patient_portal_api.py::TestAnExpiredPatientSessionIsRefusedAtEveryPortalRoute` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w138_patient_portal_api.py::TestEveryPortalRefusalIsOnePairOnEveryRoute` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w139_remaining_w132_items.py::TestEveryStaffRefusalIsOnePairOnEveryRouteIncludingLogout` | legacy session-id contract: asserts the login cookie IS the session id (a UUID), or reads / ages / audits the session row by it; under the bound mode the cookie is a 256-bit token and the row id is an internal key that authenticates nothing (the bound behaviour is asserted in test_stab_data11_application_cutover.py TestLogin and test_b11_http_real_login_bound_roles.py) |
| `test_w126m_readiness_reports_schema_state.py::TestReadinessConsultsMigrationState` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w143_adoption_proves_the_generation.py::TestARealPreSecurityDatabaseIsRefused::test_readiness_refuses_the_historical_database_after_a_refused_adoption` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w143_adoption_proves_the_generation.py::TestARealPreSecurityDatabaseIsRefused::test_readiness_refuses_a_historical_database_whose_history_says_current` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w147_migration_0003_retraction.py::TestReadinessCannotReportHealthyForTheWrongGeneration` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w149_migration_0004_amendment.py::TestReadinessCannotReportHealthyForTheWrongGeneration` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_service_probes.py::TestReadinessTouchesTheDatabase` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w132_database_state_is_not_disclosed.py` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w132_login_refusal_parity.py::TestEveryRefusalIsOneAnswer::test_the_three_database_states_are_indistinguishable` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_w139_remaining_w132_items.py::TestTheOrgIdInTheLoginBodyIsLoadBearingAndNotAnOracle::test_the_known_gap_a_malformed_body_still_discriminates_DATABASE_state` | legacy wiring: breaks the database or the configuration by editing CLINICAL_DSN to test /readyz or the anonymous refusal; the bound mode connects with CLINICAL_WEB_DSN / CLINICAL_AUTH_DSN (the bound equivalents are in test_stab_data11_application_cutover.py section F and test_verify_data11_http_surface.py) |
| `test_stab_data11_application_cutover.py::TestTheWiringIsPinned::test_the_default_is_bound_and_only_an_explicit_setting_selects_legacy` | asserts that NO role DSN is configured in the process environment; the harness configures them (that is the point of the option) |
| `test_identity.py::TestSessions::test_idle_timeout_expires_and_activity_refreshes_it` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_identity.py::TestSessions::test_absolute_cap_is_not_extended_by_activity` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_patient_identity.py::TestPatientSessionPolicy::test_the_idle_window_expires_at_exactly_the_timeout` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_patient_identity.py::TestPatientSessionPolicy::test_activity_never_extends_the_absolute_cap` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_w133_revocation.py::TestTheRevokedCredentialsLiveSessionsAreDead::test_r7_revoking_twice_keeps_the_first_instant` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_w133_staff_revocation.py::TestStaffRevocationReachesLiveSessions::test_disabling_twice_keeps_the_first_instant` | injected clock: drives the idle / absolute session timers with a fake clock; a bound session takes its timestamps from the DATABASE clock (DATA11_APPLICATION_CUTOVER.md section 7, stated limit); bound expiry is asserted in test_verify_data11_sessions_and_authenticator.py |
| `test_w132_logout.py::TestAStaffSessionCanEndItself::test_logging_out_twice_does_not_rewrite_the_record` | the bound mode refuses by design what the legacy mode allowed: a token that has been ended can no longer bind, so a second logout with it is the generic refusal, not an idempotent no-op (replay is asserted in test_stab_data11_application_cutover.py) |
| `test_w132_logout.py::TestAPatientSessionCanEndItself::test_logging_out_twice_does_not_rewrite_the_record` | the bound mode refuses by design what the legacy mode allowed: a token that has been ended can no longer bind, so a second logout with it is the generic refusal, not an idempotent no-op |
| `test_stab_auth14_credential_lifecycle.py::TestResetUserPassword::test_an_administrator_hands_over_a_password_and_everything_that_should_follows` | the bound mode refuses by design what the legacy mode allowed: `reset_user_password` runs on the authenticator, which holds no UPDATE on `sessions`; the target's sessions are ended by the route in a SECOND call on the request role (DATA11_APPLICATION_CUTOVER.md section 3; asserted over HTTP in test_verify_data11_http_surface.py AUTH-14) |
| `test_w133_revocation.py::TestAtomicity::test_r12_a_failure_inside_the_body_leaves_no_success_row_and_no_revocation` | injects a failure at the SQL statement `UPDATE patient_sessions`; the bound path ends patient sessions through the definer function `tenant_patient_sessions_terminate_login`, so the seam the test patches does not exist there (atomicity of the bound path: test_stab_data11_application_cutover.py TestLogoutAndRevocation) |
| `test_closure_auth15_mandatory_mfa.py::TestUnenrolledUsersGetNothing::test_the_system_principal_is_not_staff_and_is_exempt` | in the bound mode a system principal is a worker marker bound through `worker_job_bind`, not a `sessions` row, so `session_valid` of its id is refused by design (test_stab_data11_application_cutover.py TestTheWorker) |
| module `test_db_guard` | spawns a nested pytest process to test the disposable-database guard; the nested process inherits the option and has no restricted roles to install |


## 5. Triage of every failure the runs produced

The first bound run had **430 failures and errors** (of 4,886 tests then collected). Each signature was assigned to exactly one cause (the signatures overlap and
one defect produces many differently-worded failures, so no per-cause count is claimed). Final state: 0 attributable to the roles.

| cause | what | outcome |
|---|---|---|
| **real application defect (fixed, regression test)** | F-6: role gates committed mid-call and dropped the tenant binding (a legitimate Approver refused: "requires the Approver role" 33 DAO failures, plus HTTP 403 / 404 on the approval, release and disagreement routes of `test_w168`, `test_w175`, `test_w176`, `test_stab_rpt01_*`) | fixed, `test_b11_bound_role_regressions.py` |
| | F-7: non-audited read methods never bound the tenant (26 public methods; `get_patient`, `get_order`, `get_consent`, `get_sample`, `check_order_data`, legal-hold / review-history / final-record readers) | fixed, same file |
| | F-8: a worker bound to one organisation refused the next (`_create_system_session`; `test_clinical_domain::test_system_principal_one_per_org`, `test_w129c_fastq_session`) | fixed, `test_b11_worker_and_compromised_credentials.py` |
| | F-9: the authenticator's minimised grants removed a read of `audit_log` that `approve_mfa_recovery` needed (found by `test_closure_auth15_mandatory_mfa.py`) | fixed with `auth_recovery_request_details` |
| **harness artefact (harness adapted)** | provisioning tests change the cluster-wide role passwords (189 login 401s in one run; 204 errors in `test_callset_lifecycle_db` when the restore was too broad); private helpers called by tests with no session or no binding decorator; a rollback inside a call dropping `SET LOCAL ROLE`; the option leaking into a nested pytest; a bound session's id vs token; a `Session` result that was not remembered (`complete_second_factor_enrolment`) | harness changed (sections 1, 4) |
| **legitimately owner-only / legacy contract** | the cookie IS the session id, `CLINICAL_DSN` wiring, injected clock vs database clock, logout twice, SQL-seam fault injection, system principal as a sessions row | exempt with reason (section 4) |
| not caused by the roles | route-count pins, slim-image file list, RPT-13 vs the data06 test | fail identically in the default run; belong to the workers who changed them |

The class of the three "FOR UPDATE on append-only tables" 500s found earlier: `test_b11_catalogue_conformance.py` parses every SQL literal of the data-access layer,
the retention library and both workers and checks every locking clause (`FOR UPDATE`, `FOR NO KEY UPDATE`, `FOR SHARE`, `FOR KEY SHARE`, `LOCK TABLE`; advisory locks
need only EXECUTE on a catalogue function) against the UPDATE privilege of the web and worker roles (a row lock needs UPDATE on one column of the locked table). It found
**no other instance** (13 distinct locking statements, on `consents`, `orders`, `exceptions`, `reports`: all updatable by both roles). The same module PREPAREs and EXPLAINs every
SQL literal (more than 250 whole statements) under `SET LOCAL ROLE` web / worker / authenticator; PostgreSQL checks privileges at executor start even for EXPLAIN, and the
refusals are matched against the documented partition of work (credential plane and session minting = authenticator only; worker binders = worker only; retention library =
`clinical_retention`): **no request-role statement is refused for any other reason.** Literals assembled from fragments (about 17) cannot be checked this way; the
dynamic run covers them.

## 6. Routes (the HTTP census of the bound run) and the new tests

12,217 requests were made through the TestClient under the bound environment. **88 of the 93 operations of the app answered 2xx at least once as the restricted
roles.** The five that did not: `POST /review/reports/{id}/legal-holds`, `POST /review/legal-holds/{id}/release-request`, `.../release-review` and
`POST /review/retraction-notifications/{id}/events` have **no HTTP success-path test in the suite at all** (the DAO methods behind them DID run bound, in the D-07 and RPT-04
tests); `GET /review/final-artifacts/reconciliation` answers 503 without a configured object store (D-07 settings undecided). **Every 5xx recorded (63 requests) is
a test that injects the failure** (tampered stored object, renderer problem, unexpected database failure, readiness probe with a broken configuration, connection gate); none
is an unexplained permission or row-policy error. The per-test counters `http5xx:*` in the stats file are the evidence.

New tests (all pass on PostgreSQL 15.20, 16.15 and 17.12; section 9):

| file | tests | what it proves |
|---|---:|---|
| `test_b11_http_real_login_bound_roles.py` | 17 | production state end to end: real `/auth/login` with an enrolled factor, the first-enrolment flow over HTTP, a clinical workflow as `clinical_web`, the other tenant's real token sees none of it, stolen / forged / revoked / disabled tokens, server log check |
| `test_b11_bound_role_regressions.py` | 5 | F-6 and F-7, each with a negative control (a connection wrapper asks `bound_tenant()` before every statement) |
| `test_b11_dao_cross_tenant_census.py` | 4 | 88 id-taking methods called with the OTHER organisation's identifiers by a fully-privileged organisation-A principal, under the real request role: nothing returned, B's rows unchanged on all tables, no raw database error |
| `test_b11_worker_and_compromised_credentials.py` | 24 | the real worker loop serves both organisations; one transaction cannot bind two; one job cannot serve two; every role refused the other roles' binders, minting and session tables; a session object that names A but carries B's token; the retired provisioning role cannot enter an existing organisation |
| `test_b11_catalogue_conformance.py` | 8 | section 5 |

## 7. The two tests that need the server's own log (CI-safe design)

`test_closure_data11_residual_risks.py::TestTheServerLogHoldsNoUsableToken` and the "server logging every statement" test of `test_verify_data11_http_surface.py` read the
PostgreSQL server log back. A CI service container cannot supply that file. Chosen design (small, nothing weakened): `clinical/tests/pg_server_log.py`. With
`CLINICAL_TEST_PG_LOG` set the tests run as before. Without it, the test starts a THROW-AWAY PostgreSQL of its own (`initdb` in a temporary directory, a free local
port, trust auth, a log file it controls), runs the identical test node in a child pytest against it and asserts the child passed. It needs the server binaries
(`initdb`, `pg_ctl`; the GitHub `ubuntu-latest` image ships them under `/usr/lib/postgresql/*/bin`) and an unprivileged user (PostgreSQL refuses to run as root; this
sandbox runs as root, so here they are run against the scratch cluster's log instead). If neither is possible the test skips with a reason that starts `LOCAL-ONLY:`
and `conftest.py` lets exactly that prefix through its fail-not-skip guard; the property is then verified on the assessor's / developer's machine only.
The helper's `initdb` / `pg_ctl` / `CREATE DATABASE` sequence was exercised BY HAND as the `postgres` user and the child-run half (a test run against a server log it is given) passes; the helper itself was NOT run end to end here (this sandbox is root) and NOT on a GitHub runner.

## 8. What is NOT covered (read this before relying on any number above)

* The DAO-level mechanism is one connection under `SET LOCAL ROLE`, not a login per role (section 1 lists what that omits). The HTTP level and the cutover suites use real logins.
* The mass run keeps the suite's MFA pin: the mandatory second factor ON with sessions from the real login is covered by the B11 real-login module and the AUTH-15 suite, not by the other ~5,000 tests.
* 74 tests are exempt (section 4); 2,013 tests are in modules that make no routed call (own real-role connections 746, owner-level DDL 590, offline 677), and 638 more make none.
* The fixture builders `create_organisation` / `create_user` (16,542 calls) and 68 session-less private helper calls run as the owner.
* Four HTTP operations have no success-path test in the suite (section 6); the geper/api tests (`submission_worker`, `exception_retry_worker`, signoff) were not run under the harness (they run with a legacy pin in `geper/api/tests/conftest.py`); the real worker loop is covered only for the retry worker.
* Statements on rows no suite creates remain unproved; literals assembled from fragments are covered by the dynamic run only.
* No real PgBouncer, no TLS, no hospital database, no independent assessment.

## 9. PostgreSQL versions

The DATA-11 verification set (31 files of the package plus the 5 B11 files, 36 files) was run on PostgreSQL **15.20**, **16.15** and **17.12** (PGDG packages
extracted without installation, scratch clusters; the PGDG signature was not verified). Results: `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 6.

## 10. Closure mission addendum (W9, 2026-11-29): what was added, the new counts, what is still not covered

Scratch PostgreSQL 16.15 only; the object store in the new HTTP tests is the in-memory EMULATED store; nothing here is an independent assessment or a hospital approval.

**(a) The five operations with no success path.** `test_w9_http_success_paths_legal_hold_notification_reconciliation.py` (37 tests): real routes, real `/auth/login` sessions, real role gates, audit rows, exact status and body, cross-tenant 404 identical to an id that exists nowhere, wrong role 403 as one answer, no session 401. Legal-hold place (201), release-request (204), release-review (204; the requester is refused 409; a store failure is 503 and the hold stays), retraction-notification events (201 in the order delivered, acknowledged, completed; 400 sentences; Approver and Administrator only) and the reconciliation route (200 with findings for a corrupt, missing, orphaned and hold-mismatched object; the real 503 with no store configured). 37 passed in the default run AND under `CLINICAL_TEST_BOUND_ROLES=1` (the app as `clinical_web` / `clinical_auth`); the bound HTTP census now shows all five answering 2xx; the only 5xx are the three injected store failures. No application defect was found by them. Negative controls (a plugin that breaks one control per run, no source file touched): legal-hold role widened to Administrator 9 failed + 15 errors; notification roles widened to Auditor 2 failed; store mirror removed 8 failed; reconciliation role gate removed 1 failed.

**(b) The mass of HTTP / DAO tests with the mandatory second factor ON.** New opt-in `CLINICAL_TEST_BOUND_ROLES_MFA=1` (with `CLINICAL_TEST_BOUND_ROLES=1`): the per-test MFA pin is skipped (the production default, `staff_mfa_mandatory()` is True), the harness enrols an account with a real encrypted TOTP secret when it is created or first used and supplies the current code for `dao.login` and `POST /auth/login`, and clears the replay mark before each assisted login (documented in `bound_roles.py`; the replay guard is asserted by the AUTH-15 suite). `test_w9_bound_roles_mfa_harness.py` (13 tests, pass in default, bound and bound+MFA modes). Result on 5,339 collected tests (assembled from the two halves on two clusters plus a re-run of the modules a cluster-encoding artefact had broken): about 5,335 passed, 2 skipped (the two server-log tests), 161 tests (142 in three modules, 19 individually) exempt from the assistance because their subject is the factor itself or an UNENROLLED account (each with its reason in `bound_roles_classification.py`: `MFA_EXEMPT_MODULES`, `MFA_EXEMPT_TESTS`), 2 order-dependent failures NOT reproduced in isolation or in their neighbourhood (`test_b11_http_real_login_bound_roles::test_an_account_without_a_factor_gets_no_session_and_is_told_to_enrol`, `test_w9_bound_roles_mfa_harness::test_the_policy_is_what_the_option_says`: in the full order the policy attribute read OFF for a test that should have it ON; an earlier test leaves it pinned; OPEN, harness-side, unexplained). Assisted logins: 10,122 DAO, 2,768 on the tests' own role connections, 2,325 over HTTP. Harness artefacts found and fixed on the way: parallel logins serialised behind the enrolment write (enrolment now at `create_user`, conditional writes), stand-in ciphers and verifiers of a test (the layer's own are used), a stale registry when a test replaces the factor, hand-minted sessions of accounts that never log in (3 tests exempt as `_MINTED`).

**(c) geper/api workers, retry / recovery code and the sign-off client over HTTP under the harness.** The same mechanism is installed from `geper/api/tests/conftest.py` (opt-in): every `DataAccess` those tests build over the owner connection runs under the real roles (system principal as `clinical_worker`, staff as `clinical_web`, login as `clinical_auth`); the HTTP clients reach the app as `clinical_web` / `clinical_auth`. Default run: 1,075 passed, 3 skipped. Bound run: 1,078 collected; 368 tests made a routed call (calls: web 5,915, worker 1,532, auth 1,386; the 975 `create_user` and 406 `create_organisation` calls are fixture builders run as the owner); 5 tests exempt (nested pytest, and four that unset `CLINICAL_DSN`, which the bound worker does not read); 1,069 passed, **6 failed**, all one cause: a DATABASE defect, `worker_job_bind` races on a new job key (two bindings of the same `org:<org>:<date>` key at the same moment: the second gets 23505 on `worker_jobs_pkey`). Reproduced deterministically with two real `clinical_worker` logins; the proposed function (`/tmp/w9/worker_job_bind_fix.sql`, reported to the lead, no migration edited) makes all 6 pass and keeps the refusals for another organisation's key. The harness run also found one real application regression, fixed: `DataAccess.ping()` raised on a lost connection in the bound modes (the F-7 commit), so the retry worker never saw a dead database; fix in the `@auditable` decorator, `test_w9_ping_never_raises_on_a_lost_connection.py` (9 tests, 4 failed before the fix).

**Still not covered.** The 6 worker-binding tests until the migration fix is decided; the 2 order-dependent MFA-mode failures; 161 tests exempt from the MFA assistance (factor-subject tests run with the policy ON by the AUTH-15 suite and the B11 real-login module instead); everything in section 8 that needs hospital infrastructure (real PgBouncer, TLS, the hospital database and roles, an independent assessment) and `pg_hba` / per-role connection settings at the DAO level. B11 is therefore not declared closed by this addendum: the remaining engineering items are the migration decision and the two unexplained order-dependent failures; the rest is infrastructure.


## Addendum, hospital onboarding (migration 0024, work package WP3)

New `DataAccess` methods and how the harness routes them (`clinical/tests/bound_roles_classification.py`):

* **Authenticator (`AUTH_METHODS`)**: `login_resolving`, `inspect_invitation`, `begin_invitation_activation`, `complete_invitation_activation`, `complete_password_reset`, `issue_admin_step_up` (they call the `auth_*` functions or read the second factor; production runs them on the `clinical_auth` connection). `bound_roles.py` gained `_assist_dao_login_resolving` so that the `CLINICAL_TEST_BOUND_ROLES_MFA=1` run supplies the authenticator code for the ONE account an address resolves to, exactly as it does for `login`.
* **Request role (`clinical_web`, the default)**: `invite_staff`, `list_invitations`, `revoke_invitation`, `resend_invitation`, `invite_password_reset`, `read_organisation_profile`, `update_organisation_profile`, `read_administration_activity`, `list_staff_directory`, `assign_role_confirmed`, `revoke_role_confirmed`.
* **MFA exemption** (one test, reason `_UNENROLLED`): `test_onb_dao_profile.py::TestTheDirectory::test_the_states` asserts the derived state `mfa_pending` (an account with no factor), which the option's enrolment would remove.
* The legacy-mode branch that binds the session's principal (`public._tenant_bind`) is never reached under the harness (the harness routes the same calls through the restricted roles); `test_b11_catalogue_conformance.py` explains its refusal for the request roles (internal binder, executable by no application role).
