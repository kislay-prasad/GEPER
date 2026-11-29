# GEPER final closure sprint (2026-11-29): results

**Status of this document:** engineering evidence from a scratch PostgreSQL 16 environment and local tooling only. **Nothing here is an independent security assessment, hospital DBA approval, a CI result on GitHub, a Docker build, or production validation, and none may be cited as one.** Nothing was committed, staged, pushed, merged or deployed; no production or hospital database was touched; the eight protected C3 files were not edited; no ACMG/AMP or clinical-policy logic changed; no unrelated default-OFF feature was switched on (`CLINICAL_REPORT_PLATFORM_SAMPLE_ID`, `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` stay OFF). **Update 2026-11-28: the founder then decided AUTH-15, DATA-16 and RPT-19; they are implemented as the default behaviour (no switch) and the two sprint-built switches `CLINICAL_REQUIRE_MFA_ROLES` and `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS` no longer exist. Appendices G and H and section 8 describe that work; wherever appendix A or B (written earlier) speaks of those switches or of a pending decision, it is superseded.**

Migrations 0022 and 0023 were edited in place (they have not been applied anywhere; checksums changed; the DBA runbook `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` is updated, now 28 definer functions). No migration 0024 was needed.

## 1. How the work was done

Four residual security risks were handled by the lead; the 32 open register issues were split into six disjoint groups worked in parallel (A authentication, B patient data/audit/retention, C report integrity/sign-off, D pipeline/worker, E CI/containers/deployment, F test/CI reliability). Each issue: reproduce, fix, add tests, prove them with a negative control (break, see failure, restore), record evidence. Where an existing test pinned the defect it was updated and the reason is in the issue's appendix; no test was deleted, skipped or loosened to get green.

## 2. The four residual DATA-11 risks (lead)

Full text: `docs/review/DATA11_APPLICATION_CUTOVER.md` §8. Tests: `clinical/tests/test_closure_data11_residual_risks.py` (49 tests, scratch PostgreSQL with real logins for every role), seven mutations each caught by the tests.

1. **`clinical_auth` session minting.** `mint_session` / `mint_patient_session` refuse unless the user exists in that organisation, is active, is not a system account, is not locked, and carries a fresh (60 s), single-use authentication mark for exactly that user written by the authenticator after the credential check; per-user live-session caps (50 staff / 20 patient) and a global 600/minute limit apply; the database itself writes the `session_minted` audit row. Negative controls cover: no mark, stale/future mark, mark for another user, reused mark, inactive/system/locked user, caps, failed login leaves no mark. **Residual (documented, not removable here):** a *compromised* authenticator can still mark and mint for any active, unlocked, non-system user, one at a time and audited; removing that needs the database to verify the credential itself (extension/SCRAM proof): founder/DBA decision.
2. **`clinical_worker` tenant binding.** The worker can no longer call `bind_system_tenant`; it uses `worker_job_bind(job_key, org)`, an immutable job→organisation registry (second organisation for the same job refused; ended job refused; disabled organisation refused; first bind audited). Cross-tenant tests included; every submission-worker call site names its job after its submission. **Residual:** a fully compromised worker can start a *new* job for any organisation; closing it needs a different credential to register jobs: open architecture decision.
3. **Parameter logging.** The application sends `sha256(token)` (`*_by_hash` functions) so the raw session token never reaches SQL. Verified by recording every statement/parameter, by a real server run with `log_statement='all'` and unlimited parameter logging (reads the server log back; needs `CLINICAL_TEST_PG_LOG`), by searching application logs, exception chains and HTTP responses, and by a source scan. **Residual:** the hash in a log is usable only by someone who already has database access as the web role; keep database logs access-controlled.
4. **`purge_tenant_binding()` lifecycle.** Owner: the database administrator. The binder removes its own backend's finished rows in-band; the purge removes rows of dead backends (or older than a day). Command `python -m clinical.maintenance purge-bindings` daily; `python -m clinical.maintenance status` for monitoring (exit 1 over 5000 rows / 48 h). A missed run is housekeeping debt, not a security hole.


## 3. The 32 issues: classification and evidence summary

Every row's evidence is in the appendix named in the last column (the worker's own results file: commands, test names, negative controls, residuals). Classification vocabulary: FIXED AND VERIFIED = fixed, tests passing on scratch PostgreSQL / local tooling, negative control done, needs nothing external; FIXED BUT NOT VERIFIED = implemented and tested as far as this environment allows, verification needs something external (stated); REQUIRES MY DECISION = a founder decision decides the outcome.

| ID | Status | Summary (first sentences of the register note) | Appendix |
|---|---|---|---|
| AUTH-12 | FIXED AND VERIFIED | A per-role, per-process connection gate in front of `psycopg.connect` (CLINICAL_MAX_WEB_CONNECTIONS default 32, CLINICAL_MAX_AUTH_CONNECTIONS 16, wait 2 s; saturated = 503 + Retry-After, never the generic 401) and a per-process, single-flight /readyz result cache (CLINICAL_READYZ_CACHE_SECONDS, default 5). | A |
| AUTH-14 | FIXED BUT NOT VERIFIED | The decision-independent parts are implemented and tested; the policy parts are founder decisions. IMPLEMENTED: change own password (staff and patient), Administrator reset (staff and patient, ends the target's sessions, sets password_reset_required), unlock (staff and patient), Administrator creation of staff users, ending a user's sessions; 8 DataAccess methods, 7 routes (clinical/credential_endpoints.py). ... | A |
| DATA-14 | FIXED AND VERIFIED | `patient_login_enrolled` no longer writes the portal e-mail; a malformed login e-mail is audited as length plus a short digest only; both audit writers go through `audit_details_for_write`, which withholds patient-identity keys (dob, patient_name, ...) at any depth and caps details at 64 entries per level, 6 levels and 16,000 characters. | B |
| DATA-13 | FIXED AND VERIFIED | The role gate and action vocabulary already existed (AUTH-01); added the state-transition table: open and escalated can be resolved, resolved stays an idempotent no-op, anything else raises, and the UPDATE is guarded by status (before, nobody could resolve an escalated item and the PATCH answered 200 with the status unchanged). | B |
| DATA-15 | FIXED AND VERIFIED | The same bytes offered under a DIFFERENT sample of the same organisation are now rejected as `duplicate_content_other_sample` naming both samples, nothing is recorded for the new sample, and one operator exception per order (new reason code `fastq_duplicate_content_other_sample`) is raised without pile-up on rescans; the same sample offering the same bytes is still already_recorded; record_fastq_set is serialised ... | B |
| DATA-10 | FIXED AND VERIFIED | 2026-11-29 closure sprint (technical defect). `set_retention_policy` refuses non-integers and values outside the configurable RETENTION_POLICY_MIN_DAYS..MAX_DAYS (defaults 1 to 36,500; environment overrides), both below the purge overflow guard of 3,650,000, so purge_expired cannot fail on an accepted value. | B |
| RPT-14 | FIXED AND VERIFIED | The worker now writes `clinical_link_marker.json` beside the link (set aside with it on a new attempt); `read_clinical_link` raises ClinicalLinkMissingError when the link file is gone but the marker, the manifest's `clinical` block or an audit-log entry naming a clinical record shows the run was linked. approve, prepare, finalise, record-artifacts, override, withdraw, refresh-revision and the LIMS export (JSON ... | C |
| RPT-10 | FIXED AND VERIFIED | approve() refuses, before any write, any run that is not a complete engine result: run_complete true, assembly present, vcf_samples non-empty, variant list consistent with variant_count; no bypass; clinical content untouched. | C |
| RPT-13 | FIXED BUT NOT VERIFIED | `list-pending --clinical-email` shows a per-run `retraction` field (not_applicable / retracted / not_retracted / unknown, never 'not retracted' without a check) and a known retraction changes REVIEWED to RETRACTED; `require_reviewed` and the LIMS export also refuse when the run's report_revision_status.json records a retraction (status and the linked export already refused, RPT-12). | C |
| RPT-22 | FIXED BUT NOT VERIFIED | HASH GATE DONE: a document beside a manifest must carry content_hash and so must the manifest (document_lacks_content_hash, manifest_lacks_content_hash) at the export gate, require_reviewed with a directory and list_pending; document-only callers keep the legacy path. | C |
| PIPE-13 | FIXED AND VERIFIED | main() exits 3 when a run finishes degraded, the results JSON carries `run_status`, and the worker fails the submission and publishes nothing. | D |
| JOB-08 | FIXED AND VERIFIED | 2026-11-29 closure sprint (capture). Engine stderr is kept as head + omission marker + tail, bounded in memory and on disk. | D |
| PIPE-11 | FIXED AND VERIFIED | Runtime pip installs are off outside Colab unless GEPER_AUTO_INSTALL=1; installs have a timeout; `--break-system-packages` is gone from both paths; the PIPE-12 hash pinning of MMSplice is kept. | D |
| JOB-11 | FIXED AND VERIFIED | 2026-11-29 closure sprint (visibility). /readyz adds codes worker_not_beating, queue_stalled, disk_low:store, disk_low:vcf_root (codes only, no data); workers record a heartbeat in the shared store; `python -m api.service_health queue-status` prints the numbers. | D |
| JOB-14 | FIXED AND VERIFIED | Per-key upload quota enforced during the write (413 upload_quota_exceeded) and a TTL retention sweep that never touches files a live run names. | D |
| PIPE-16 | FIXED BUT NOT VERIFIED | Cache default is now 30 days and expired rows are deleted; the local-BLAST cache key includes a fingerprint of the database files; remote qblast has one wall-clock budget across all retries. | D |
| PIPE-07 | FIXED BUT NOT VERIFIED | SUSPECTED defect NOT CONFIRMED: the recorded C3 capture and the earlier live tests show the build parameter is honoured. A guard now refuses an Ensembl answer that names a different build (the request is unchanged). | D |
| OPS-N01 | FIXED BUT NOT VERIFIED | The engine subprocess now runs with a scrubbed environment: no database DSN or password variable reaches it; the worker's DSN is a Compose file secret (CLINICAL_WORKER_DSN_FILE). | E |
| OPS-N12 | FIXED AND VERIFIED | Measured on PostgreSQL 16 with log_statement=ddl: the old statement put the cleartext password in the server log (1 hit); the new one sends a SCRAM-SHA-256 verifier and logs only `SCRAM-SHA-256$...` (0 hits). | E |
| OPS-N05 | FIXED BUT NOT VERIFIED | Every service in all three Compose files has mem_limit, memswap_limit, cpus and pids_limit (parse tests plus a CI check on the rendered config; `docker compose config` run for real). The numbers are UNMEASURED starting points; no container was run. | E |
| OPS-N04 | FIXED BUT NOT VERIFIED | The processing base image is pinned by digest (confirmed to exist in the registry), pip is pinned, and geper/requirements.constraints.txt is installed with -c in the Dockerfile and in CI (a pip dry-run resolved the full requirement set under it). NOT DONE: a full hashed lock (needs a real build and a decision on the baseline day). Also: certifi raised to 2026.10.18 in both clinical lock files and the constraints ... | E |
| OPS-N07 | FIXED BUT NOT VERIFIED | Three new CI jobs, actions pinned by SHA, containers by digest, and a static test that every tests directory is run by a workflow command. | E |
| OPS-N13 | FIXED BUT NOT VERIFIED | A one-shot `clinical-test-guard` job refuses to let the test runner start if a secret-named file is anywhere under the mounted checkout and prints only the path (the guard's Python is executed in tests). Compose ordering has not been run; the mount itself is deliberately not narrowed. | E |
| OPS-N14 | FIXED BUT NOT VERIFIED | The legacy clinical/Dockerfile refuses to build unless --build-arg I_UNDERSTAND_THIS_IS_SUPERSEDED=1 (the RUN command is executed under sh in tests; a CI step checks a real build is refused). No real docker build has run. Retiring the file is the owner's decision. | E |
| TST-N14 | FIXED AND VERIFIED | A per-test ceiling (shared/pytest_per_test_timeout.py) is wired into all five suites; remaining fixed sleeps replaced by condition polling. | F |
| TST-N06 | FIXED BUT NOT VERIFIED | The three hygiene switches are ON in the geper CI job. Run locally with all three ON on real torch/transformers: 0 network attempts; the only skip-guard hits were four tests for packages the CI job now installs. Also fixed a TST-N07 regression (the CI command deselected nothing). NOT VERIFIED: the first CI run is the verification. | F |
| TST-N11 | FIXED BUT NOT VERIFIED | ruff: tree clean under 0.16.1 with a wider zero-finding rule set, plus a ruff CI job; mypy: a second non-strict scope (mypy-wide.ini) covering 181 modules (was 14), clean in 3 environments; 3 trivial kim findings fixed. NOT VERIFIED: the CI wiring has not run. | F |
| TST-N10 | FIXED AND VERIFIED | The stand-in engine's `real_writer` mode writes the document with the REAL JSONResultBuilder, which goes through the worker and real PostgreSQL and makes the same assertions as the opt-in real-engine test, so CI can run it. Negative controls fail 2 and 2. | F |
| TST-N05 | FIXED BUT NOT VERIFIED | CI installs bwa (pin read from the Dockerfile), freebayes and minimap2; KIM_REQUIRE_TOOLS makes a missing tool a failure. The same packages unpacked from the Debian archive and the whole kim suite run locally: 1387 passed, 3 skipped (was 1363 / 27). NOT VERIFIED: no GitHub Actions run possible. | F |
| DATA-16 | FIXED AND VERIFIED | 2026-11-28 FOUNDER DECISION IMPLEMENTED: a retracted report is removed from patient portal access at once (the same session, the next request), the patient is shown a fixed withdrawal notice instead, and internal history is preserved and never altered. A report is withdrawn when it has a report_retractions row (even one retention has itself tombstoned), or the report, its interpretation or its VCF is tombstoned, ... | G |
| RPT-19 | FIXED AND VERIFIED | 2026-11-28 FOUNDER DECISION IMPLEMENTED (separate from DATA-16): what the patient sees instead of a withdrawn report is ONE fixed notice (PORTAL_REPORT_WITHDRAWN_NOTICE in clinical/portal_endpoints.py: the report has been withdrawn by the laboratory and is no longer valid; do not rely on it; contact the laboratory or clinician) with only the report id, the first release date and the withdrawal date: no gene, ... | G |
| AUTH-15 | FIXED AND VERIFIED | 2026-11-28 FOUNDER DECISION IMPLEMENTED: a second factor is MANDATORY for every staff member, with no grace period and no switch. An account without an enrolled factor cannot open a session (login answers 403 second_factor_enrolment_required after the password is right; no cookie), a session that already exists for such an account is refused on its next request, and every gated action refuses it (system accounts ... | H |

Totals for these 32: FIXED AND VERIFIED 18, FIXED BUT NOT VERIFIED 14.


## 4. Decisions required from the founder (nothing below was decided by the sprint)

| # | Decision | Issues | What is already built / safe |
|---|---|---|---|
| 1 | ~~Second factor: whether, for which roles, from when~~ **DECIDED 2026-11-28: mandatory for all staff, no grace period; implemented (section 8)** | AUTH-15 | done; open: confirm the two-custodian reading of D-09 |
| 2 | ~~What a retracted report means to a patient~~ **DECIDED 2026-11-28: withdrawn at once, fixed notice, history preserved; implemented (section 8)** | DATA-16, RPT-19 | done; open: Clinical/Legal review of the notice wording |
| 3 | Password policy beyond non-empty / 72 bytes (D-08), user-initiated reset channel, whether `password_reset_required` refuses a session | AUTH-14 | Change/reset/unlock/create-staff routes, bound-role design; two gaps need a migration (reset + session-end in one transaction; patient password UPDATE grant) |
| 4 | Is identical FASTQ content for two samples ever legitimate (database uniqueness rule + migration) | DATA-15 | Application-level rejection + one operator exception |
| 5 | Retention floor/ceiling values (counsel) | DATA-10 | Technical range check with configurable settings |
| 6 | Actor binding inside the DAO; D-10 exception ownership | DATA-13 | Transition table and role gate |
| 7 | Zero-variant runs: sign or refuse; runs from before `run_complete` | RPT-10 | Structural completeness gate (negative results still signed) |
| 8 | How a retraction reaches already-published files | RPT-13 | status/list-pending/LIMS gates |
| 9 | Authenticating the local manifest (HMAC/sign, require linked runs, or accept) | RPT-22 | content_hash gate; note `docs/SIGNOFF_RECOVERY_DESIGN.md` Decision 3 row "Is a missing local content hash refused?" is out of date (now refused) |
| 10 | Which sources are REQUIRED for a run to count as complete | PIPE-13 | exit code 3 / `run_status` mechanism takes the list |
| 11 | VCF size/record caps; container memory/pids values (measure first) | JOB-08, OPS-N05 | Bounded capture; unmeasured starting limits in Compose |
| 12 | Non-root processing containers; hashed lock baseline day; retire the legacy clinical Dockerfile | OPS-N01, OPS-N04, OPS-N14 | env scrub, secret file, digest pin, constraints, build refusal |
| 13 | Authenticator compromise (database-verified credentials via extension) and worker-job registration by a separate credential | DATA-11 residuals | documented in DATA11 §8 |

## 5. External blockers (never claimed as done)

* Independent security assessment of the bound-tenancy architecture and hospital DBA approval/execution of migrations 0014–0023 (runbook updated, not executed).
* GitHub Actions runs for every CI change (OPS-N07, OPS-N13, OPS-N14, TST-N05, TST-N06, TST-N11): YAML parses and the scripts were exercised locally; none has run on GitHub. The gitleaks step has not run.
* Docker: no daemon here; `docker compose config` was run, no image built, no container started (OPS-N01, N04, N05, N13, N14).
* Real NCBI qblast under the deadline (PIPE-16), real MMSplice scoring on real data and the protected C3 engine test (needs torch; the 18 baseline failures in `geper/tests/test_c3_grch37_full_engine.py` are the protected baseline) (PIPE-07).
* Hospital/clinical owners: required-source list (PIPE-13), clinical meaning of tombstones, retention counsel.

## 6. Full regression at the end of the sprint (scratch PostgreSQL 16, lead run, after all workers had stopped)

| Suite | Result |
|---|---|
| `clinical/tests` (second full run, after the six fixes below) | 4,562 passed incl. the server-log test (run with `CLINICAL_TEST_PG_LOG`; without it that one test is an error by design under `CLINICAL_REQUIRE_DB`, because a skip would be a coverage hole) |
| `geper/api/tests` | 1,052 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4,774 passed, 82 skipped; the only failures are the 18 protected-baseline tests in `test_c3_grch37_full_engine.py` (need torch) |
| `kim_pipeline/tests` | 1,363 passed, 27 skipped (tools absent here; with bwa/freebayes/minimap2 unpacked locally agent F measured 1,387 / 3) |
| `bridge/tests` | 30 passed |
| `ruff check` (whole tree), `mypy --config-file=mypy.ini` (14 files), `mypy --config-file=mypy-wide.ini` (181 files) | clean |

The first full clinical run found six failures. All were structural pins that the sprint's legitimate changes tripped; each was fixed in the test, none by weakening what it protects, and each re-run green:

1. `test_dbp31_transaction_guard`: `change_own_password` / `change_own_patient_password` write the lockout counter and denied audit row before refusing a wrong current password, exactly as `login` does (the commit on refusal is the point); added to the documented allow-list with the reason.
2. `test_patient_identity` (portal statements bound to the session's patient): the shared portal SQL is now wrapped in `_PortalReleasedReportsSql` (DATA-16 switch); the guard now reads the wrapped text, so it still checks every statement.
3. `test_w136_trends_retraction`: two Administrator-only credential routes name a patient *login* in the path; exempted by name with the reason.
4. `test_w157_laboratory_reachability`: route census 81 → 88 (seven AUTH-14 credential routes); the "no route reaches the private release" assertion beside it still covers every route module.
5. and 6. `test_stab_migrations_0014_0017` (upgrade and rollback): the row digest of `users` now ignores the one nullable column (`auth_verified_at`) that 0022 adds in the same upgrade; it still detects any changed value.

Earlier in the sprint the API suite had been run while another run shared its database and showed schema-state errors; it was re-run on its own database and is clean (above).

## 7. Integrity of the working tree

* HEAD `903cade`, branch `c3-ps1-assembly-identity`, nothing staged, no commit, push, merge, stash or checkout was made.
* The eight protected C3 files verified byte-identical (`sha256sum -c`, 8 OK).
* No production or hospital database was contacted; every database used was a scratch cluster on localhost.
* Default-OFF features remain OFF; no ACMG/AMP or clinical-policy code changed.
* Migrations 0022 and 0023 and their rollbacks are edited and unapplied anywhere; `clinical/schema.sql` blocks regenerated and pinned equal to the migrations by the existing equivalence tests (passing).
* Not claimed: independent security assessment, hospital DBA approval, CI success on GitHub, Docker build/run, production validation.

## 8. Founder decisions of 2026-11-28 (AUTH-15, DATA-16, RPT-19): implemented

The three outstanding decisions were approved and implemented as the default behaviour (no switch). Details and evidence: appendix H (AUTH-15) and appendix G (DATA-16 and RPT-19); the register entries carry the summaries.

* **AUTH-15, mandatory second factor.** No staff account without an enrolled factor can obtain or keep a session or pass a gate (no grace period, no setting); first enrolment is password + Administrator-issued one-time code + confirmation with the first authenticator code, before any access; recovery needs two different Administrators; an Administrator can no longer enrol or see anyone else's secret. 66 tests; 15 negative controls (14 caught plus one redundant defence, see H).
* **DATA-16, retracted reports.** Removed from portal access at once, history untouched, withdrawal computed at read time, access to a withdrawn report audited. 34 + 16 tests; 17 negative controls.
* **RPT-19, presentation.** One fixed notice with the report id and two dates only; no findings. Same tests. The wording awaits Clinical/Legal review.
* **Security limitations that remain (not hidden):** the database cannot verify a TOTP code (compromised authenticator can mint for an enrolled user); an Administrator who issues a new account's enrolment code could enrol first (mitigated by the mandatory password replacement and audit); recovery needs two Administrators; patient MFA is not covered; the policy is pinned OFF for the older ~4,000 tests in one conftest fixture; no independent assessment has reviewed any of this.
* **Assumption flagged for the founder:** no written D-09 recovery/two-custodian text exists in the repository; "two-custodian" was implemented as two different Administrators for factor recovery and as an operating procedure for the TOTP key (two named custodians), documented in `docs/CLINICAL_DEPLOYMENT.md`.

## 9. Regression after the founder decisions (2026-11-28; scratch PostgreSQL 16, lead run, all workers stopped)

| Suite | Result |
|---|---|
| `clinical/tests` | 4,651 passed, 0 failed (including the 66 AUTH-15 tests, the 50 DATA-16/RPT-19 tests and the server-log test) |
| `geper/api/tests` | 1,052 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4,774 passed; only the 18 protected-baseline C3 failures (need torch) |
| `kim_pipeline/tests` | 1,363 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (tree), `mypy` (14 and 181 modules) | clean |

The first full run after the decisions found 7 failures in the clinical suite and 363 failures/errors in the API suite, all consequences of the policy being ON underneath older tests: ten tests call `monkeypatch.undo()`, which also dropped the suite pin (the pin now uses its own `MonkeyPatch`), the in-process API tests had no pin (added to `geper/api/tests/conftest.py`), one transaction-guard allow-list entry (`complete_second_factor_enrolment`, as for `login`), and the consent matrix document named a test that was renamed with the DATA-16 decision (document updated). All were re-run green.

Working tree: HEAD `903cade`, branch `c3-ps1-assembly-identity`, nothing staged; the eight protected C3 files verified byte-identical (8 OK).


## Appendices: the six workers' own results (verbatim)

Paths in these appendices that start `/tmp/claude-0/...scratchpad` are session scratch files (helper scripts, logs); the repository-relative paths (tests, source) are the durable evidence. Named test files are in the working tree.


---

# Appendix A: Authentication and sessions

# Closure sprint, group A: AUTH-12, AUTH-14, AUTH-15

Scratch PostgreSQL 16 on port 54361 only. No git staging/commit, no migration added, protected C3 files untouched.

| ID | Classification | One-line evidence |
|---|---|---|
| AUTH-12 | FIXED AND VERIFIED (bound + probe cache); `/readyz` body disclosure is OPT-IN only (default unchanged) | 30 tests; peak `clinical_web` backends measured from `pg_stat_activity` <= bound; 7 fail with the controls removed |
| AUTH-14 | BLOCKED - FOUNDER DECISION for the policy parts; the decision-independent parts are implemented and verified (7 routes, 8 DAO methods); 2 gaps need a MIGRATION | 54 tests (DAO, legacy HTTP, bound-tenancy HTTP with real roles), negative controls done |
| AUTH-15 | BLOCKED - FOUNDER DECISION (whether/which roles/from when); default-OFF switch + session-ending on re-enrolment implemented and verified | 23 tests, negative controls done; switch is OFF everywhere |

#### AUTH-12 (anonymous requests each open a PG connection; /readyz per-call work)

**Confirmed.** A well-formed but unknown session token opens one real connection per request (13 ms, per the register); nothing bounded how many at once; `/readyz` opened up to two connections and read migration files/catalogue on every call. A no-credential request already opened none (pinned).

**What changed**
- `clinical/endpoints.py`: a counting gate in front of `psycopg.connect` in `_request_scoped_data_access`, one gate per role per process: `CLINICAL_MAX_WEB_CONNECTIONS` (default 32), `CLINICAL_MAX_AUTH_CONNECTIONS` (default 16), `CLINICAL_CONNECTION_WAIT_SECONDS` (default 2). A request that cannot get a slot gets **503 + Retry-After** (not the generic 401: a saturated process says nothing about the caller). Slot is released in a `finally` after `connection.close()` and on connect failure. Invalid settings (0, negative, non-integer) raise naming the variable. One connection + one DataAccess per request is preserved (the `transactional` per-instance state is untouched).
  - NOT a `psycopg_pool`: not installed and no new dependency allowed; a pool would also share connections between requests, which the per-instance transaction flag and per-transaction tenant binding were written never to see. The gate gives the register's acceptance property ("N anonymous requests keep PG connections <= bound"); it does not give connection reuse (connect cost per request remains).
- `clinical/app.py`: `/readyz` result cached per process for `CLINICAL_READYZ_CACHE_SECONDS` (default 5; 0 = off), success AND failure, single-flight (lock held during the probe), keyed by the (web DSN, auth DSN) pair; missing-DSN answers are never cached. New opt-in `CLINICAL_READYZ_MINIMAL=1`: 503 body is `{"status":"not_ready"}` and reason/detail go to the `clinical.readyz` log.
- `clinical/tests/conftest.py`: autouse fixture pins `CLINICAL_READYZ_CACHE_SECONDS=0` for the suite (the probe tests change the database between calls) and rebuilds the gates per test. The cache itself is proved with explicit TTLs in the new file.
- `docs/CLINICAL_DEPLOYMENT.md`: the "no pool" sentence replaced with the bound, the 503, sizing guidance, and the probe cache/minimal switch.

**Tests** (`clinical/tests/test_stab_auth12_connection_bound_and_readyz.py`, 30): burst of 24 concurrent anonymous well-formed-token requests with limit 3, peak `clinical_web` backends in `pg_stat_activity` between 1 and 3, all 24 served, all connections closed afterwards; same burst with the bound at 1000 peaks above 3 (so the measurement can see the defect); saturated gate -> 503 + `Retry-After: 1` + fixed body, no-credential request still 401, slot returns; no slot leaks over refusal, success, connect failure and handler exception (bound of ONE, 25 requests); login routes have their own gate and cannot starve/be starved by the request role; invalid settings refuse naming the variable; defaults < 40 threads; probe: 12 calls in a window = 1 `inspect_state`; window ends; failure remembered then recovery; TTL 0 = every call; 16 concurrent probes = 1; changed DSN not served from the cached result; missing DSN not cached; minimal body + log; default body unchanged.

**Negative controls** (run-time plugin, no file touched): removing the gate and the cache fails 7 tests (`neg_auth12.py`); making `release` a no-op fails `test_no_slot_leaks_on_any_path`. Plugins: `.../closure/A_tools/neg_auth12*.py`.

**Remains / decision for the lead**
- `/readyz` still names reason/detail to any caller by default (documented design; ~20 existing tests assert it). Flipping the default means one conftest pin plus those tests; I did not, per the "do not change tests when in doubt" rule. The alternative named in the register (keep the route off the public proxy listener) is a deployment setting.
- No per-source throttle on anonymous session validation: behind a hospital NAT it would lock clinicians out with the scanner. Cost is bounded, not eliminated.
- Multiplying by workers: limits are per process; `max_connections` must cover workers x (web+auth).

#### AUTH-14 (change / reset / force-reset / unlock / staff creation)

**Confirmed:** `UPDATE ... password_hash` appeared nowhere except INSERTs; no unlock; no staff-creation route; Administrator-set patient passwords could never be changed.

**Design under the bound architecture (no migration).** `clinical_web` has no SELECT on `users.password_hash` and no UPDATE on it (verified from the catalogue), so the staff paths that read/write a hash run on the **authenticator** connection (`clinical_auth`: SELECT/UPDATE users, SELECT role_assignments, INSERT audit_log), while session termination and non-secret columns stay on the request connection through the existing 0023 Administrator functions. Routes depend on `_get_session` (web, live token validated by the DB) first, then pass the validated `Session` to the authenticator-side method, which re-reads the roles for the gated call.

**New DataAccess methods** (`clinical/data_access.py`, block "credential lifecycle (AUTH-14)" before the provisioning helpers; all `@auditable`, no password in any audit row, text or exception):
- authenticator/legacy only (`_require_authenticator`, `ConfigurationError` elsewhere): `change_own_password`, `reset_user_password`, `change_own_patient_password`.
- request/legacy: `end_user_sessions`, `unlock_user`, `unlock_patient_login`, `reset_patient_password` (one transaction incl. patient session termination), `create_staff_user`.
- New errors: `UserEmailInUseError`, `SelfPasswordResetError` (an `AuthorizationError`), `PasswordUnchangedError`.
- login discipline reproduced: current password verified with the same lockout counter, dummy-hash work on cheap paths, one `AuthenticationError`/`GENERIC_AUTH_ERROR` for wrong/locked/disabled/system/no-row; the failed-attempt counter and a `password_change_failed` row are COMMITTED before the refusal (an atomic `@auditable` would otherwise roll the counter back).
- Order of refusals: role gate, self-target, existence in own org (cross-org = invented id), password validity.
- `password_reset_required` (existing, previously dead column) is SET by an administrative reset and by `create_staff_user`, cleared by a self change.

**Routes** (`clinical/credential_endpoints.py`, mounted in `clinical/app.py`; request models `extra="forbid"`, no org/actor field): `POST /auth/password`, `POST /portal/password`, `POST /admin/users`, `POST /admin/users/{id}/password`, `POST /admin/users/{id}/unlock`, `POST /admin/patient-logins/{id}/password`, `POST /admin/patient-logins/{id}/unlock`. The two self-service routes are throttled per ACCOUNT (separate in-process window, 10/60 s, opened only after the session validated so anonymous callers spend nothing) and 429 like login; wrong current password is the generic 401; new-password problems are 400 with fixed text decided before the old password is consulted. Self change ends the calling session and clears the cookie.

**Tests** (`clinical/tests/test_stab_auth14_credential_lifecycle.py`, 54): A. DAO on the legacy owner connection (change success/lockout/commit-survives-refusal/ordering of checks/disabled+system+cross-org/ mode guard / patient-session refusal; reset incl. unlock+flag+sessions+audit actor+no password in audit; only-Administrator for two other roles; cross-org = invented; self-reset refused; system account; invalid passwords; unlock; end sessions; create staff incl. duplicate/cross-org/invalid; patient change/reset/unlock/gates). B. Legacy HTTP (cookie cleared, session ended, one 401 set of size one, 400s, anonymous spends no throttle, 429 + lockout, extra fields 422, admin flow end to end, one 403 and one 404 vocabulary across targets, self-reset message, patient routes). C. Bound tenancy with real `clinical_web`/`clinical_auth` logins: grant boundary (web cannot read/write the hash and its DAO refuses the authenticator methods), whole staff lifecycle through two connections (create -> role -> reset ends sessions via the bound function -> self change -> lock -> unlock), cross-tenant 404 with the other org's hash unchanged, non-admin 403 on every admin route, patient lifecycle, audit rows and no password in the log. D. AST structure (which methods may write a hash, gate-first ordering, no organisation/actor field, only three routes use the authenticator dependency, login pin unchanged).

**Negative controls** (`neg_auth14.py`, NC=...; source-level on a copy for the session-ending ones): no commit -> 3 fail; no role gate -> 9 fail; reset does not end sessions -> 2 fail (the bound test is the one that sees it); no throttle -> 1 fail; no current-password check -> 14 fail; patient reset/own-change not ending sessions (copy) -> 3 fail.

**Existing tests updated (new correct expectation, not loosened)** - these are census/pin tests that enumerate the served surface; each lists what a new route must be:
- `test_w132_structural_guards.py`: EXPECTED route set +7, count 81 -> 88 (if other groups add routes the count must be reconciled by the lead).
- `test_w138_patient_portal_api.py`: the two `/admin/patient-logins/{patient_login_id}/{password,unlock}` added to the staff-route exemption (the loop below it still PROVES each carries `_get_session`); `/portal/password` added to the exact patient-route set.
- `test_w155_patient_administration.py`: portal POST set now `login, logout, password` (password needs a live patient session AND that credential's current password; it is not registration).
- `test_w139_remaining_w132_items.py`: six staff routes added to `AUTHENTICATED_STAFF_ROUTES` (70 -> 76; 560 -> 608 observations); `POST /admin/users` held to its own shape in the positive twin (422 for a live Administrator with no body, like `POST /admin/tests`).

**BLOCKED - FOUNDER DECISION (not implemented):** password policy beyond the existing non-empty / <= 72 bytes (minimum length, classes, breached-password check, expiry: D-08); a user-initiated e-mail reset (needs an outbound channel and an address of record); whether a pending `password_reset_required` must refuse a session. `validate_password` is unchanged.

**Needs a MIGRATION (group B owns 0024; described, not added):**
1. Ending the user's OTHER sessions after a self-service change. `clinical_auth` has no UPDATE on `sessions`/`patient_sessions`, so under the bound roles a self change ends only the calling session; the others live until their windows close (pinned by `test_the_other_sessions_of_a_self_changing_user_are_NOT_ended_under_the_bound_roles_the_known_gap` - update it when closed). Suggested: `SECURITY DEFINER` functions `public.auth_sessions_end_user(p_user uuid, p_org uuid, p_keep uuid)` and `public.auth_patient_sessions_end_login(p_login uuid, p_org uuid, p_keep uuid)`, `EXECUTE` to `clinical_auth` only, `search_path = pg_catalog, public, pg_temp`, `REVOKE ALL FROM PUBLIC`, matching 0022's pattern; then call them from `change_own_password` / `change_own_patient_password` in the non-legacy branch.
2. Optional: make the staff reset one transaction with its session termination (today: password+audit in one transaction on the authenticator, then `end_user_sessions` on the request connection; the order is chosen so a failure between them leaves old sessions + new password, and a repeat is idempotent). Would need a `tenant_user_password_set(p_user, p_hash)` definer function bound by `_tenant_admin()`.
3. If group B tightens the web role's UPDATE on `patient_logins.password_hash` (the grant exists today and `enrol_patient_login` INSERTs it), `reset_patient_password` must move to the authenticator + a definer function.

**Remains (code, not a decision):** enforcing the forced change (`password_reset_required` is recorded and audited but NOTHING refuses a session while it is set). Proposed design: a post-validation check in `_get_session`/`session_valid` allowing only `/auth/password`, `/auth/logout`, `/auth/me` while set; it adds a users PK read to every request and touches the hot dependency the lead is editing, so I did not.

#### AUTH-15 (MFA opt-in, never enforced for privileged roles)

**Confirmed** by code (register): `login` demands a code only when `totp_secret` is set; `enrol_totp` activates at once and did not end the target's sessions.

**Implemented (decision-independent or default-OFF)**
- `CLINICAL_REQUIRE_MFA_ROLES` (comma list from `{Administrator, Approver}`; unset/empty = OFF). Enforced inside `_require_role` / `_require_any_role` (`_enforce_second_factor`): when ON, a gated action whose ONLY satisfying roles are listed is refused with `SecondFactorRequiredError` (an `AuthorizationError`, so audited as a denial, 403 over HTTP) unless the account has `totp_enrolled_at` (the request role can read that column; a session of an enrolled account necessarily proved the factor at login). A gate that also accepts an unlisted role the caller holds is unaffected. An unknown name in the setting raises `ConfigurationError` naming the variable (fails closed, never ignored). Enrolling one's OWN first factor is exempt (otherwise the switch deadlocks every unenrolled administrator); enrolling someone else's needs the caller's own factor.
- `enrol_totp` now ends the TARGET's live sessions in the same transaction when the target is someone else (bound: `tenant_sessions_terminate_user`; legacy: UPDATE). Not for one's own enrolment (the acting session must survive to receive the secret; the other own sessions cannot be told apart).
- Nothing in compose, the env example, the Dockerfile or the entrypoint sets the variable (pinned by a test).

**Tests** (`clinical/tests/test_stab_auth15_second_factor_switch.py`, 23): off by default and acts as before; strict parsing; bad setting fails the gated call closed; ON: unenrolled administrator refused as a denial, act not performed, audit row `denied`; own-factor enrolment exempt then login needs the code then the privileged call works; exemption not extended to other users / assign_role / disable / reset / create; Approver gate; unlisted roles untouched; any-role gate semantics; enrolled passes; negative control inside (same call succeeds with the switch off); enrolment ends the target's sessions (replacement too), not the bystander's, not the actor's; a failed enrolment ends nothing; HTTP: unenrolled admin gets the ordinary 403 until they enrol, then login needs `totp_code`; bound tenancy with real `clinical_web`.
**Negative controls:** `_enforce_second_factor` removed -> 8 fail; session-ending removed from `enrol_totp` (copy) -> 1 fail.

**BLOCKED - FOUNDER DECISION:** (a) whether to require a second factor of Administrator/Approver at all, for which roles, and from when (enforcing before every such account is enrolled locks them out; there is no confirm-first-code state); (b) login-time refusal (register's wording) versus the action-time refusal implemented here (a password-only administrator can still sign in and enrol themselves, but can do nothing else privileged) - the lead may prefer login-time, which belongs in `DataAccess.login` that I was told not to touch; (c) patient MFA (needs columns: MIGRATION); (d) confirm-then-activate enrolment (needs a pending-secret state: MIGRATION); (e) step-up for re-enrolling another administrator's factor beyond "needs your own factor".
Known limits: enforcement covers every `_require_role`/`_require_any_role` gate; a handful of direct `get_user_roles` role checks (e.g. a few report/claim paths) do not go through it. The deployment needs `CLINICAL_TOTP_SECRET_KEYS` (compose provides the file) before anyone can enrol.

#### Commands

```
cd /home/user/GEPER; PY=.../fixmgr/venv_s4/bin/python
export CLINICAL_TEST_DSN="postgresql://postgres:stabpw16@127.0.0.1:54361/agent_db" CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1
$PY -m pytest -p no:cacheprovider -q --no-header clinical/tests/test_stab_auth12_connection_bound_and_readyz.py clinical/tests/test_stab_auth14_credential_lifecycle.py clinical/tests/test_stab_auth15_second_factor_switch.py     -> 30 + 54 + 23 passed
```
Regression (targeted, sequential on port 54361): run 1 (32 files incl. identity, w120/w121, w132 family, w133 family, w152, w155, w162, w164, stab_auth*, portal, probes, cutover): 905 passed, 5 failed = 1 transient (`test_layer_never_reads_the_wall_clock`, passes on re-run; another agent's edit in flight) + 4 route-census pins that I then updated (above). Run 2 after the updates (21 files incl. idn08 event-loop, w172, w170/ops deployment files, the whole DATA-11 family, staff read endpoints, w138, w139, w155, my three): **855 passed, 0 failed** (310 s). `ruff check` clean on every file touched; `ruff format --check` clean on the four files I created; `mypy --config-file=mypy.ini` clean (the config does not cover `clinical/`). The lead's full clinical regression has not been run by me.

#### Files
- changed: `clinical/endpoints.py`, `clinical/app.py`, `clinical/data_access.py` (new block + `_require_role`/`_require_any_role`/`enrol_totp` + exceptions/MFA setting), `clinical/tests/conftest.py`, `docs/CLINICAL_DEPLOYMENT.md`, tests `test_w132_structural_guards.py`, `test_w138_patient_portal_api.py`, `test_w155_patient_administration.py`, `test_w139_remaining_w132_items.py`.
- new: `clinical/credential_endpoints.py`, `clinical/tests/test_stab_auth12_connection_bound_and_readyz.py`, `clinical/tests/test_stab_auth14_credential_lifecycle.py`, `clinical/tests/test_stab_auth15_second_factor_switch.py`; scratch tools in `.../closure/A_tools/` (negative-control plugins, not part of the tree).
- Not touched: `DataAccess.login`, `_mint_token_session`, `mint_session`, migrations, worker binding code, the register, the C3 protected files.


---

# Appendix B: Patient data, audit and retention

# Worker B results: DATA-14, DATA-13, DATA-15, DATA-10, DATA-16, RPT-19

No migration was added (0024 not needed: every fix is application level). No git operations, no register edit. Scratch cluster 54362 only.
Run helper: `/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/closure/runB.sh <pytest args>` (sets the scratch DSN and the
brief's environment). Negative controls were done by `negctl.py apply/revert <spec.json>` (exact reverse replacement; the files were restored by the same
replacement and the new tests re-run green afterwards; because other agents edit the same files, a whole-file `cmp` is not meaningful).

#### Summary

| ID | Classification | One-line evidence |
|---|---|---|
| DATA-14 | FIXED AND VERIFIED | `patient_login_enrolled` no longer writes the portal e-mail; a malformed login e-mail is audited as length + digest only; every audit writer now bounds details (patient-identity keys withheld, 64 entries/level, 6 levels, 16,000 characters). 16 tests; negative control fails 8. |
| DATA-13 | FIXED AND VERIFIED (technical part); policy D-10 and DAO actor string remain, see below | role gate and action vocabulary already existed (AUTH-01); added the transition table (open and escalated resolvable, resolved idempotent no-op, UPDATE status-guarded) and denied-audit-row/escalated tests. 9 tests; negative control fails 4. |
| DATA-15 | FIXED AND VERIFIED (uniqueness ruling remains BLOCKED — FOUNDER DECISION) | same bytes under another sample id is now `rejected / duplicate_content_other_sample` naming both samples plus ONE operator exception on the new sample's order; same-sample replay still `already_recorded`; `record_fastq_set` serialised per checksum pair. 11 tests; negative control fails 6. Symlink escape: already refused (JOB-07), re-pinned against the real DB. |
| DATA-10 | FIXED AND VERIFIED for the technical range; the policy floor/ceiling is BLOCKED — FOUNDER DECISION | `set_retention_policy` refuses non-integers and values outside configurable `RETENTION_POLICY_MIN_DAYS`..`MAX_DAYS` (defaults 1..36,500, always below the purge overflow guard 3,650,000). 23 tests; negative control fails 7. |
| DATA-16 | BLOCKED — FOUNDER DECISION (tombstone default); whole-document read FIXED AND VERIFIED earlier; exclusion capability built, default OFF | env switch `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS` (default off = patients see exactly what they saw before). With it on, list/detail/trend/genome skip tombstoned reports. 8 tests incl. cross-tenant; negative control fails 5. |
| RPT-19 | same as DATA-16 (same statement, same change) | same tests |

#### DATA-14 (PHI and unbounded text in the audit log)

State found: `patient_created` already wrote only `sex` (AUTH-07) and the login e-mail was truncated to 320 (AUTH-06), so the register's line numbers are stale.
Still open: `patient_login_enrolled` wrote the patient's portal e-mail; a failed login stored whatever string was typed in the e-mail field (a typed password
fits in 320 characters); other builders (`interpretations_query`, `query_affected_reports`) copy caller `criteria` dicts whole (per-string 4,000 cap only, no
size/count/depth cap).

Changes (`clinical/data_access.py`):
* `enrol_patient_login` details builder: `patient_id` only (no e-mail), also on the denied and error rows.
* `log_failed_login` details: new `audit_email_detail()`: a well-formed address of at most 320 characters is kept ("which account was attacked" is the
  point of the row; the existing tests that read it still pass); anything else becomes `[not an e-mail address: N characters, sha256:<12 hex>]`.
* New `audit_details_for_write()` used by BOTH audit writers (`_write_audit_entry`, `_audit`): `scrub_audit_details` + withholds the keys `dob`,
  `date_of_birth`, `birth_date`, `patient_name`, `patient_dob`, `patient_date_of_birth`, `full_name`, `patient_email` (any case, any depth) as
  `[withheld: patient identifier]`; at most 64 entries per container and 6 levels; whole details at most 16,000 characters, otherwise only a marker with the
  original size and the first 20 key names. It never raises (the audit row of an attempt must not be what fails). `scrub_audit_details` (also used on read) is
  unchanged, so existing rows read back exactly as before. Constants `AUDIT_DETAILS_MAX_CHARS/_ITEMS/_DEPTH`.
* Existing rows are untouched (append-only). Not done, as the register says: an ASGI body-size cap is deployment (AUTH-06 residual).

Tests: `clinical/tests/test_closure_data14_audit_details_bounds.py` (16): enrolment row has the patient id and no e-mail (success and denied row);
`patient_created` still has no name/date; well-formed failed-login address kept; 5 malformed e-mail fields (typed password, sentence, 100,000 characters,
5,000-character domain, space) written as length+digest and the row stays under 500 characters; identity keys withheld (flat and nested); oversize details
become a marker; item/depth bounds; normal details unchanged; end-to-end `interpretations_query` with 100 x 3,000-character entries and a `dob` reaches the table as
a marker and the date never appears.
Negative control: both writers reverted to `scrub_audit_details`, e-mail builders reverted: 8 failed, 8 passed; restored: 16 passed.
Commands: `runB.sh clinical/tests/test_closure_data14_audit_details_bounds.py`; plus `runB.sh clinical/tests/test_w155_patient_administration.py
clinical/tests/test_identity.py clinical/tests/test_stab_auth_batch2_login_bounds_headers_system_session_dupe_email.py
clinical/tests/test_stab_founder_batch3_perimeter_and_privacy.py clinical/tests/test_w164_mfa.py clinical/tests/test_s2_audit_and_validation.py` -> 212 passed.
Needs a founder/legal decision? AUTH-07 already ruled "identifiers only"; no new decision taken. Auditors lose the portal e-mail in NEW enrolment rows only.

#### DATA-13 (exception resolution)

State found: AUTH-01 already added the role gate (`EXCEPTION_RESOLVE_ROLES`), the action vocabulary and the row lock; a resolve of anything not `open` was a silent
no-op, which made an ESCALATED item (retries exhausted, "an operator must act") impossible to resolve for anyone while the PATCH answered 200 with status
`escalated`.
Change (`clinical/data_access.py`): `EXCEPTION_RESOLVABLE_STATUSES = ("open", "escalated")`. `resolve_exception`: `resolved` stays an idempotent no-op (pinned by
`test_exception_recovery` and `test_stab_auth01`, first decision and single event preserved); `open` and `escalated` are resolved; any other status raises
ValueError; the UPDATE carries `AND status = ANY(...)`. No policy of who owns which category (D-10) was touched.
Tests: `clinical/tests/test_closure_data13_exception_resolution.py` (9): roleless session refused with a `denied` audit row attributed to the caller and nothing
changed; invented action refused; escalated resolved by an operator with actor = session user id and one event; second resolve on an escalated item keeps the first
decision; the UPDATE source is status-guarded; foreign and invented ids are the same refusal; over HTTP an Orderer resolves an escalated item (200, `resolved`),
an Auditor gets 403 and the row stays `escalated`.
Negative control (old `!= "open"` branch and a neutralised status guard): 4 failed, 5 passed; restored 9 passed.
Existing suites: 63 passed (`test_closure_data13...`, `test_stab_auth01_exception_role_gate`, `test_exception_endpoints`, `test_exception_endpoints_http`,
`test_w129_exception_tenant_isolation`, `test_phase_5d_retry_scheduler`, `test_stab_data08_decorator_order`).
NOT DONE and why: (1) "bind `actor` to the session in the DAO instead of accepting a string": the only HTTP route already derives it (`str(session.user_id)`);
the DAO signature is called with arbitrary actor strings (`orderer-1`, `lab_operator`, `tester`) by about 8 existing tests that assert the stored value
(`test_exception_endpoints.py` lines 353/362/405, `test_phase_5d_retry_scheduler`, `test_stab_data11_tenant_isolation`); binding would require rewriting those pins, so
it is reported instead (small follow-up: ignore the argument and store `str(session.user_id)`, update those tests). (2) D-10 (which role owns which exception
category) is still a decision. (3) Resolving an escalated item with `retry_check` now lets `requeue_resolved_exceptions` act on it exactly like an open one;
if the founder wants escalated items to be resolvable only with `accept_failure`, that is a one-line vocabulary rule (not decided here).

#### DATA-15 (FASTQ byte-identical files under a different sample id)

Reproduced by test before the fix logic (the old probe could not distinguish the samples). Changes:
* `clinical/ingestion.py` `_consider`: after the existing probe finds a row, a new read `list_fastq_sets_by_checksums` lists WHOSE rows hold the pair. Same sample ->
  `skipped / already_recorded` (as before, now with that sample's own set id). A different sample of the same organisation -> `rejected /
  duplicate_content_other_sample`, `detail` names the new file, the other sample id(s) and set id(s), nothing is recorded for the new sample, and an exception is
  recorded on the new sample's order. If the new sample is not in the organisation the outcome is the same with "no exception recorded (sample not found)" (no
  cross-tenant oracle: the other samples named are this organisation's own).
* `clinical/data_access.py`: `list_fastq_sets_by_checksums` (org-scoped read, unaudited like the probe); `flag_fastq_duplicate_content` (System role, audited,
  `NotFoundError` for an unknown or foreign sample, ONE open exception per order and reason however often the file is rescanned, ids only in the message);
  `record_fastq_set` takes a transaction advisory lock on (organisation, checksum pair) and returns the first row when the same sample/pair is already
  recorded, so two racing scanners insert one row.
* `clinical/models/exception.py`: `FASTQ_DUPLICATE_CONTENT_OTHER_SAMPLE = "fastq_duplicate_content_other_sample"`, owner `lab_operator`, category
  `validation_failure` (reason code is TEXT in the schema: no migration).
* Symlinks: the scanner already refuses links by name (JOB-07); the real-database case is re-pinned.
Tests: `clinical/tests/test_closure_data15_fastq_duplicate_content.py` (11): rejected outcome naming both samples and no row for S2; exception visible through
`get_exceptions_for_order` and the worklist; 4 further rescans keep one exception and one event; same sample same bytes still `already_recorded` and no exception;
copy for a non-existent sample rejected without exception; another organisation's identical bytes ingest normally; `flag_fastq_duplicate_content` refused for a
human session and for foreign/invented samples; list-by-checksums tenant scoped; recording the same observation twice returns one row; two threads on two
connections racing insert one row; symlink escape refused.
Negative control (scanner treats any holder as the same sample, and the dedupe in `record_fastq_set` disabled): 6 failed, 5 passed; restored 11 passed.
Existing: `test_fastq_scanner`, `test_w129c_fastq_session`, `test_stab_job07_scanner_containment`, `test_exception_models`, `test_fastq_sets_schema`,
`test_w141_system_role_is_not_assignable`, `geper/api/tests/test_wrk07_recovery.py`: 97 passed together with the new file.
The advisory lock alone was not separately negative-controlled from the in-transaction re-check (both were disabled together).
BLOCKED — FOUNDER DECISION (the remainder): whether identical FASTQ content for two samples is EVER legitimate (re-sequencing), and so whether
`fastq_sets_org_checksums` becomes UNIQUE (needs a migration, and a data-cleaning preflight for existing duplicates). Not implemented: it would decide the ruling.
Nothing is wired to run the scanner on a schedule in this repository (library only), so operator visibility is the exception on the order.

#### DATA-10 (retention policy bounds)

`clinical/data_access.py`: constants `RETENTION_POLICY_MIN_DAYS` (default 1), `RETENTION_POLICY_MAX_DAYS` (default 36,500 = 100 years),
`RETENTION_PURGE_OVERFLOW_GUARD_DAYS = 3,650,000` (the number every purge statement already caps at). Overridable by `CLINICAL_RETENTION_POLICY_MIN_DAYS` /
`CLINICAL_RETENTION_POLICY_MAX_DAYS` (an override outside 1..3,650,000 or not a number is ignored). `set_retention_policy` (after the Administrator gate) refuses a
non-integer (bool, float, str, list) as `ValueError`, keeps the old "must be positive" refusal for <= 0, and refuses outside the range for both
`retention_days` and `retention_days_minor`; the message names the range. Every accepted value is far below the guard, so `purge_expired` cannot fail on it.
Tests: `clinical/tests/test_closure_data10_retention_policy_range.py` (23): 2,147,483,647 / 36,501 / 3,650,000 / 10^12 refused for both columns and nothing stored; non-numbers are
`ValueError`; non-positive keep their message; 1, 30/60, 1825/3650, 36,500 accepted and stored exactly; defaults sit below the guard and the purge SQL still uses the same
number; env override parsing; a configured floor is enforced; the role gate answers first.
Existing test changed (justified): `test_stab_open_issues_codelevel.py::TestAHugeRetentionValueDoesNotBreakThePurge` set its huge value through
`set_retention_policy`, which the old code accepted (that was the defect). It now stores the huge pre-existing row directly (`_store_huge_policy_directly`); the
purge guard it tests is unchanged and the 4 cases pass.
Negative control (range check disabled): 7 failed, 16 passed; restored 23 passed. Existing: `test_phase_7_commit4_retention`, `test_w120_audit_resource_id`,
`test_stab_open_issues_codelevel`: pass.
BLOCKED — FOUNDER DECISION (the policy numbers): the retention floor (for example at the product defaults 1825 adult / 3650 minor, which `clinical/retention.py` marks
counsel-pending) and the ceiling in years. Set `CLINICAL_RETENTION_POLICY_MIN_DAYS` / `_MAX_DAYS` (or change the two constants) once decided; no code change.
Existing stored values are not re-validated (no migration; a stored out-of-range value is already harmless to the purge).

#### DATA-16 / RPT-19 (portal readers and tombstones)

Earlier work (verified here again) already removed the whole-document read: the shared statement selects `NULL::jsonb AS run_document`, only
`list_my_genome_analyses` fetches documents in a second statement bound to the session's patient and organisation.
The tombstone predicate is an OPEN RULING (register D-13 / E7 / IDN-20, w135 card W135-C4, and two existing guards pin "a tombstoned report still appears": the w135 test
says in terms that it is "recorded behaviour, not an endorsement" and that the ruling is open). Changing the default would have decided it, so:
* `clinical/data_access.py`: the shared statement is now wrapped in a small descriptor (`_PortalReleasedReportsSql`) that returns the identical plain text through the
  class (every structural guard, including the "5 occurrences" count, sees the unchanged string) and, through an instance with
  `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS` set to 1/true/yes/on, appends ` AND rep.tombstoned_at IS NULL AND i.tombstoned_at IS NULL AND v.tombstoned_at IS NULL AND EXISTS
  (live patient_portal release event)`. All four readers (list, single, trend, genome list) share it. Default OFF: patients see exactly what they saw before.
* Tests: `clinical/tests/test_closure_data16_rpt19_portal_tombstone.py` (8): switch off = tombstoned report still listed in list/trend/detail; class attribute is the plain
  text; switch on = tombstoned report absent from list, detail (NotFound), trend and genome list while the live one stays; interpretation-only and release-event-only
  tombstones also hide; identical results for a patient with no tombstoned rows; the other patient of the organisation is untouched; cross-tenant: same patient e-mail
  in two organisations, a tombstone in A leaves B's view unchanged and vice versa, and B cannot read A's report by id; the statement with the predicate still reads no
  document and stays bound to `p.patient_id = %s AND p.org_id = %s`.
* Negative control (predicate not appended): 5 failed, 3 passed; restored 8 passed. Structural and portal suites: `test_w135_patient_report_access`, `test_w136_trends_retraction`,
  `test_w169_portal_visibility`, `test_w157_laboratory_reachability`, `test_stab_open_issues_codelevel`, `test_w138_patient_portal_api`, with the new file: 167 passed.
* BLOCKED — FOUNDER DECISION: D-13 / E7 / IDN-20, what a tombstoned report means to the patient. Options: (a) keep listing it (today's default; the patient learns a report was issued
  but its content is purged), (b) hide it (set the switch; then the w135 `test_a_tombstoned_report_still_appears...` and the w136 "no tombstone predicate" guard must be re-authored to the new
  ruling), (c) list it flagged as purged (needs a projection change). Only the default of the switch decides it.

#### Files changed
`clinical/data_access.py` (audit bounds, e-mail detail, enrolment builder, status table, FASTQ methods, retention bounds, portal descriptor), `clinical/ingestion.py`,
`clinical/models/exception.py`, `clinical/tests/test_stab_open_issues_codelevel.py` (one justified setup change), new tests
`clinical/tests/test_closure_data10_retention_policy_range.py`, `test_closure_data13_exception_resolution.py`, `test_closure_data14_audit_details_bounds.py`,
`test_closure_data15_fastq_duplicate_content.py`, `test_closure_data16_rpt19_portal_tombstone.py`. `ruff check` clean on all of them (the five new test files carry
`# ruff: noqa: F811` for imported fixtures, like the existing files); `mypy --config-file=mypy.ini`: success; ruff format applied only to my new files.

#### Observed, not mine
`clinical/tests/test_closure_data11_residual_risks.py` (another agent's new file) had one failure in my sweep
(`...test_the_login_path_writes_the_mark_only_after_the_credentials_check_and_the_mint_consumes_it`: `sessions` count 2 != 0); it was mid-edit by its owner and does not touch
the code I changed.

#### Regression sweep (targeted, scratch cluster 54362)
Command: `runB.sh <clinical test files matching closure_data10/13/14/15/16, exception, fastq, retention, genome, test_identity, audit, decorator, portal, w135-w139, w129, stab_data*, stab_auth*, w120, w169> geper/api/tests/test_exception_recovery.py test_processing_services.py test_wrk07_recovery.py`
-> **1374 passed, 5 failed** (8 min). The 5 failures are not caused by this work (checked one by one):
* `test_identity.py::TestStructuralIsolation::test_layer_never_reads_the_wall_clock`: `DataAccess: datetime.now()` at `data_access.py` `_create_system_session` (the `worker_job_bind` default `job_key`, DATA-11 cutover code, not mine).
* `test_w136_trends_retraction.py::...test_no_served_path_names_a_patient`, `test_w138_patient_portal_api.py` (2 cases), `test_w139_remaining_w132_items.py::...test_eight_cases_on_every_authenticated_staff_route_are_one_pair`: new routes `/admin/patient-logins/{id}/password|unlock`, `/admin/users/*/password|unlock`, `/auth/password`, `/portal/password` added by another worker; the route-census pins need that worker's re-authoring.
* An earlier, overlapping sweep that also contained `test_stab_data11_database_authenticated_isolation.py` showed role-based errors; those five data11 files run alone pass (299 passed, `B_sweep_data11.txt`), so that was interference with concurrent role-creating tests, not a defect of this work.
Not run (outside my scope or too long): the full clinical suite, geper/api/tests, geper/tests, kim_pipeline, bridge.


---

# Appendix C: Report integrity and sign-off

# Group C results: RPT-14, RPT-10, RPT-13, RPT-22

Scratch DB: port 54363 (no test here needed it beyond the shared fixtures). No migrations added or needed. No git state touched. The eight protected C3 files were not edited.

#### Summary

| ID | Classification | Evidence |
|---|---|---|
| RPT-14 | FIXED AND VERIFIED (for runs linked by the new worker, and for any run whose manifest or audit log names a clinical record); legacy limit below | 24 new tests; negative controls |
| RPT-10 | FIXED AND VERIFIED (two decisions flagged, see below) | 19 new tests; negative control |
| RPT-13 | FIXED AND VERIFIED for the requested scope (list shows, export gate refuses, status already shows); the push-to-published-files part is BLOCKED - FOUNDER DECISION | 12 new tests; negative controls |
| RPT-22 | content_hash requirement: FIXED AND VERIFIED. Unauthenticated manifest: BLOCKED - FOUNDER DECISION | 4 new tests; negative control |

#### What changed

Files changed: `geper/review/signoff.py`, `geper/review/signoff_status.py`, `geper/review/cli.py`, `geper/report/export_lims.py`, `geper/api/submission_worker.py`. New test file: `geper/tests/test_rpt_c_signoff_integrity.py` (49 tests).

### RPT-14 (link file deletion)
- `submission_worker._write_clinical_link` now also writes `clinical_link_marker.json` (atomic, after the link). The marker is added to `_STALE_OUTPUT_NAMES`, so a new attempt sets it aside with the old link.
- `signoff.read_clinical_link`: when `clinical_link.json` is absent it looks for evidence the run WAS linked (the marker; a manifest `clinical` block; an audit-log entry with `clinical` or `report_id`). Any evidence raises the new `ClinicalLinkMissingError(SignoffError)`. A never-linked run still reads as `None` (unlinked behaviour unchanged). An unreadable audit log is not evidence.
- Because every tool (approve, prepare, finalise, record-artifacts, override, withdraw, refresh-revision) and the LIMS export (`_require_status_for_linked_run`, `_status_for_cli_export`) go through `read_clinical_link`, all refuse, with nothing changed.
- `signoff_status.run_status`: a missing link with evidence is INVESTIGATE; the existing code `UNLINKED_BUT_MANIFEST_NAMES_A_CLINICAL_RECORD` is kept for the manifest case, the new code `LINK_FILE_MISSING_BUT_RUN_WAS_LINKED` covers marker/audit evidence.
- Limits (honest): this is corroboration, not authentication. Someone who deletes the link, the marker, the manifest AND rewrites the audit log leaves nothing to find. A run linked BEFORE this change has no marker, so deleting its link is detectable only if it was later signed/prepared (manifest or audit entry). A server-side check (ask the clinical service whether a submission key exists for this run) was not added: `approve` on an unlinked run deliberately needs no credentials or network, so that is a policy decision (DBP-05).

### RPT-10 (completeness gate)
- `signoff.structural_completeness_problems` / `_require_structurally_complete`, called in `approve()` right after the model-hash check and before any write (local or clinical). Codes: `run_incomplete` (`run_complete` not exactly true), `assembly_missing`, `sample_identity_missing` (`vcf_samples` not a non-empty list of non-empty strings), `variants_not_a_list`, `variant_entry_malformed`, `variant_count_inconsistent`. No bypass. Clinical content/ACMG rules untouched.
- DECISIONS to confirm (OTHER: which fields are mandatory):
  1. A complete run with ZERO variants (`variants: []`, `variant_count: 0`) is a negative result and is still signed (pinned by a test). The register title lists "zero variants"; I refused only the structurally incomplete cases. If the founder wants zero-variant runs refused, it is one added code.
  2. Older runs with no `run_complete` key are now refused (no bypass); they must be re-run. They were previously signed with "This run did not complete" printed in the PDF.
- `prepare()` (the interpreter's step) does not read the results file and was not given the check; `approve()` is the signature point and refuses before any write.
- Fixture changes (the old fixtures pinned the defect: documents with no `run_complete`/inconsistent counts were signed): `geper/tests/test_signoff.py::_make_document` gained `"run_complete": True` (it says it mirrors a real run; assembly and vcf_samples were already there; this shared fixture serves ~20 files); `test_content_verification.py::_make_test_document` gained `run_complete`; `test_qc_metrics_durability.py::test_real_run_with_qc_survives_approve_intact` sets run_complete/assembly/vcf_samples on its builder-made document; `test_signoff_rpt01_binding.py::test_a_removed_variant_is_refused_too` and `test_export_lims_publication_gate.py::test_a_document_that_does_not_belong_to_the_given_directory_is_refused` now keep `variant_count` consistent when they remove a variant (their intent, a document that differs from the server/directory, is unchanged and still asserts the same message). No assertion was weakened or removed.

### RPT-13 (retraction not visible on disk)
- Existing: `status` already reports RETRACTED (INVESTIGATE) for a linked run when credentials are supplied; the LIMS export already refuses a retracted linked report (RPT-12).
- `list_pending` (and `list-pending` CLI, which now accepts `--clinical-email` / `--clinical-password-env` / `--clinical-url`) adds per-row `linked`, `retraction` (`not_applicable` | `retracted` | `not_retracted` | `unknown`), `retraction_source`, `retraction_checked_at`, `retraction_note`. Linked and no credentials: `unknown` (never `not_retracted`), unless the run's own last `report_revision_status.json` says retracted (then `retracted`; a "not retracted" refresh record is NOT accepted as proof). With credentials the service is read now; a failed lookup is `unknown`. A known retraction changes `status` from REVIEWED to `RETRACTED` (shown with `--all`; the default listing stays DRAFT-only). The CLI table has a `retraction` column and a note explaining `unknown`.
- Export gate: `require_reviewed(..., output_dir)` and `export_lims` (`run_dir`) refuse when `report_revision_status.json` records a retraction (`recorded_retraction`, `require_not_recorded_retracted`). This is a one-way tripwire for callers that have no live status; a missing record is not evidence of absence.
- BLOCKED - FOUNDER DECISION (the remaining part of the register item): how a retraction reaches ALREADY-PUBLISHED files and other machines. The signed PDF/JSON cannot be stamped (the manifest hashes them). Options: (a) documented rule that `status`/`list-pending --clinical-email` is the gate, plus a "check status before use" line in the PDF footer (changes signed bytes of future reports, needs a clinical wording ruling); (b) a scheduled `refresh-revision` job on the machine that holds the run directories (operational ownership); (c) a server-pushed status file (new infrastructure). Nothing here decides it.

### RPT-22 (reviewed without hash; unauthenticated manifest)
- `_publication_problems` (used by `require_complete_publication`, `require_reviewed(output_dir)`, the LIMS export with `run_dir`, and `list_pending`): a document beside a manifest must carry `content_hash` (`document_lacks_content_hash`), and the manifest must carry one too (`manifest_lacks_content_hash`). Rationale: a manifest exists only after the current `approve`, which always writes the hash into both, so "no hash = predates Phase 6" cannot apply when a manifest is present. The existing legacy test (`test_require_reviewed_without_hash_creates_not_verified_audit_entry`, which stubs the publication gate) is unchanged and still passes: the document-only / no-directory legacy path is deliberately untouched.
- BLOCKED - FOUNDER DECISION (unauthenticated manifest): the manifest is plain SHA-256 values; anyone with write access to the run directory can regenerate it. For a LINKED run the export already compares against the server's recorded final-report hashes (D-07), so that case is anchored. For an UNLINKED run nothing outside the directory can authenticate it. No decision-independent mitigation exists. Options: (a) sign or HMAC the manifest with a key held outside the run directory (key custody and rotation are the decision); (b) require every clinical-use run to be linked and refuse export of unlinked runs (or label them research-only); (c) accept and document as a design limit. Also open: whether document-only library callers (no `run_dir`) keep the legacy no-hash path (current: yes).

#### Tests added
`geper/tests/test_rpt_c_signoff_integrity.py` (49 tests): RPT-10: `test_the_shared_fixture_is_a_complete_run`, `test_approve_refuses_an_incomplete_run_and_changes_nothing[14 cases]`, `test_the_registers_probe_run_is_refused_with_every_code`, `test_a_complete_run_is_still_signed`, `test_a_complete_run_with_zero_variants_is_a_negative_result_and_is_signed`. RPT-14: marker name agreement, worker writes marker, stale set-aside moves marker, never-linked run unchanged, `test_deleting_the_link_of_a_linked_run_makes_approve_refuse_and_change_nothing`, `test_every_tool_refuses_a_linked_run_whose_link_is_gone[6 tools]`, manifest evidence, audit evidence, unreadable audit log not evidence, `test_the_lims_export_refuses_a_linked_run_whose_link_is_gone` (JSON and CSV), `test_status_never_calls_a_linked_run_with_a_missing_link_unlinked`. RPT-22: signed run exports, `test_a_reviewed_document_with_its_hash_dropped_and_a_regenerated_manifest_is_refused` (JSON, CSV, require_reviewed), manifest-without-hash, document-only legacy unchanged. RPT-13: unlinked run, linked run unknown, refresh-file retraction replaces REVIEWED, not-retracted refresh record stays unknown, credentialed read (retracted / not retracted), failed lookup unknown, CLI column and note, CLI accepts credentials, `test_a_retraction_recorded_on_disk_makes_the_export_gate_refuse`, missing/unreadable record is not a retraction.

#### Negative controls (each break applied, targeted file run, restored byte-identical, hash compared)
Script: `.../scratchpad/closure/c_negctl.py`.
- RPT-10 gate removed: 15 failed, 34 passed
- RPT-14 evidence check disabled: 11 failed; worker marker not written: 10 failed
- RPT-22 hash not required: 1 failed (the dropped-hash export refusal)
- RPT-13 list does not show retraction: 2 failed; export gate ignoring recorded retraction: 1 failed
All six "restored byte-identical: True".

#### Commands and results
Env as in BRIEF (`c_env.sh` in this folder), from /home/user/GEPER:
- `pytest geper/tests/test_rpt_c_signoff_integrity.py` -> 49 passed.
- `pytest geper/tests/test_rpt_c_signoff_integrity.py geper/tests/test_signoff.py geper/tests/test_signoff_status.py geper/tests/test_export_lims_publication_gate.py geper/tests/test_content_verification.py geper/tests/test_signoff_publication_crash.py geper/tests/test_export_lims.py geper/api/tests/test_signoff_rpt01_binding.py` -> 484 passed (final run, after formatting edits).
- Wider run (the 21 approve-using files listed in `c_files.txt` + my file + `api/tests/test_worker_clinical_link.py`, `test_submission_worker.py`, `test_processing_handoff.py`): 992 passed, 12 failed. All 12 are in `geper/api/tests/test_submission_worker.py` (9 in `TestInterpretationWorker`, 3 in `TestWorkerClinicalLinkUnit`) and fail with `TypeError: FakeClinical._create_system_session() got an unexpected keyword argument 'job_key'`. That is NOT from my change: `job_key=` calls in `geper/api/submission_worker.py` (lines 487, 499, 689, 968) are another agent's uncommitted edit (HEAD has none), and the test's `FakeClinical` stub has not been updated. The owner of that change must update the stub; it also means `test_clinical_link_file_names_the_records` could not exercise my marker write, which my own tests cover directly.
- `ruff check` on all touched files: clean. `mypy --config-file=mypy.ini`: "no issues found in 14 source files". `ruff format --check` flags pre-existing long lines in the shared files (not mine); my own new lines are format-clean; the new test file was formatted with `ruff format`.

#### Remaining / notes for the lead
- `docs/SIGNOFF_RECOVERY_DESIGN.md` (Decision 3 table, row "Is a missing local content hash refused?") describes the old behaviour; it should say "refused when a run directory is given (RPT-22); allowed for a document-only caller". Not edited (outside my files).
- Runs signed and linked before this change keep working; legacy linked runs have no marker (see RPT-14 limit).
- `geper/tests/c3_grch37_full_engine_driver.py` (protected) calls `approve()` on real engine output; it is untouched. If its documents ever lack `run_complete`/assembly/sample it would now be refused, but real engine output carries them.


---

# Appendix D: Pipeline, worker and job robustness

# Group D results (PIPE-13, JOB-08, PIPE-11, JOB-11, JOB-14, PIPE-16, PIPE-07)

Worker agent D. No migrations. No git staging/commits. Protected C3 files not touched (I only READ the capture to check
consistency). Scratch DB port 54364. Test python: `$S4/bin/python` (no torch: the 18 baseline C3 failures stay).

Common command prefix used below (from /home/user/GEPER):
`CLINICAL_TEST_DSN=postgresql://postgres:stabpw16@127.0.0.1:54364/agent_db CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1 $PY -m pytest -p no:cacheprovider -q --no-header --tb=short <files>`

#### Summary

| ID | Classification | One-line evidence |
|----|----------------|-------------------|
| PIPE-13 | FIXED AND VERIFIED (mechanism); one residual named below | engine exits 3 when degraded, `run_status` in JSON, worker refuses + does not publish; 35 new/updated tests, negative controls fail |
| JOB-08 | FIXED AND VERIFIED (capture bounds); VCF caps remain BLOCKED - FOUNDER DECISION | stderr now head+marker+tail, disk file and memory both bounded; 7 new tests; negative controls fail |
| PIPE-11 | FIXED AND VERIFIED | `GEPER_AUTO_INSTALL` (off outside Colab), timeouts, no `--break-system-packages`; 19 new tests incl. a real non-pytest process; PIPE-12 hash pinning kept |
| JOB-11 | FIXED AND VERIFIED (visibility); restarter/statement_timeout remain deployment/policy | `/readyz` codes worker_not_beating / queue_stalled / disk_low:*, store heartbeat, operator `queue-status`; 15 new tests |
| JOB-14 | FIXED AND VERIFIED | per-key quota + TTL retention sweep; 11 new tests; negative controls fail |
| PIPE-16 | FIXED AND VERIFIED (local DB identity); remote `nt` version FIXED BUT NOT VERIFIED against real NCBI | default 30 d + purge, local DB fingerprint in key, overall qblast deadline; 15 new tests |
| PIPE-07 | NOT A DEFECT (suspicion not reproduced; recorded + live evidence) with a code guard added: FIXED BUT NOT VERIFIED end-to-end | guard refuses an answer naming another build; 21 tests with fake Ensembl responses; real end-to-end MMSplice scoring on real data still external |

#### PIPE-13  (exit code for degraded / failed runs)

**Scheme** (documented in `geper/pipeline/run_status.py`):
0 OK; 1 PipelineError (unchanged); 2 argparse (unchanged); **3 DEGRADED** (run finished and wrote outputs, but they are incomplete
or unreliable: kept as an audit trail, must NOT be published); 130 interrupted (unchanged).
A run is degraded iff: `variants_failed` (a variant with no usable interpretation), `no_variant_interpreted`,
`required_service_offline:<name>` (a required source is confirmed offline at run end), `report_pdf_failed`,
`report_short_pdf_failed`. A source that failed and recovered (`Intermittent`) does NOT degrade a run (already disclosed in
`service_health`). Required sources default to `Ensembl,ClinVar`, override `GEPER_REQUIRED_SERVICES` (empty = none).
The document now carries `run_status: {status, reasons[], exit_code}` (`null` on a checkpoint / old document = "not stated").

**Files:** new `geper/pipeline/run_status.py`; `geper/main.py` (returns the document's exit code); `geper/pipeline/orchestrator.py`
(assess before final build, amend the on-disk JSON atomically when a PDF fails); `geper/report/json_builder.py` (`run_status` key);
`geper/api/submission_worker.py` (exit 3 -> `_fail_engine(bij_ai_error_other)`, nothing recorded, reasons in the message;
`validate_engine_output` gets `run_degraded` so exit 0 + a degraded document is also refused); `geper/api/tests/standin_engine.py`
(modes `degraded`, `degraded_exit0`); `.env.processing.example`.
**Existing tests:** none pinned exit 0 for a degraded run. Existing test `test_round19..::test_checkpoint_write_and_final_write_share_the_same_json_path`
counts the literal `result_builder.write(json_path)` calls (2); I kept that true by amending the JSON with a separate atomic helper
instead of a third `write` call (test unchanged).
**Tests added:** `geper/tests/test_pipe13_run_status_exit_code.py` (18: assessment rules, env override, document key, atomic amend,
`main()` returns 0/3/3/1/130 with a stand-in pipeline, orchestrator wiring as source text because the orchestrator needs torch);
`geper/api/tests/test_processing_handoff.py` new param `degraded_exit_3` + `test_a_document_that_says_degraded_is_refused_even_when_the_engine_exited_zero`;
`geper/api/tests/test_processing_handoff_contract.py` stand-in mode `degraded` -> 3.
**Negative control:** `main()` forced to `exit_code = 0` -> 2 failed (exit-3 tests); worker exit-3 branch and `run_degraded` check disabled -> 2 failed. Restored.
**Commands/results:** `pytest geper/tests/test_pipe13_run_status_exit_code.py geper/tests/test_round17_run_complete_marker.py geper/tests/test_service_health_reaches_outputs.py geper/tests/test_round19_output_dir_validation.py` -> 51 passed;
`pytest geper/api/tests/test_processing_handoff.py geper/api/tests/test_processing_handoff_contract.py -k "degraded or standin_modes or engine_failure"` -> 14 passed.
**Residual / decision:** the DEFAULT list of required sources (`Ensembl`, `ClinVar`) and whether skipped-only variants should degrade are
clinical-owner choices; both are one-line settings (`GEPER_REQUIRED_SERVICES`; `assess_run_status`). A DEGRADED run is never published
by the worker; whether a degraded run should instead be released with a banner is a policy decision I did not take. The bridge already
treats any non-zero exit as failure (`bridge/combined_pipeline.py:498`), so exit 3 stops it with no change. The orchestrator itself
cannot be executed here (no torch): its wiring is pinned as source text, `main()` and the worker are exercised for real.

#### JOB-08  (bounded capture)

Before: stderr already went to a file (earlier sprint), but the FILE was unbounded (a runaway engine fills the output volume) and
the existing test required all 96 MiB to stay on disk.
**Fix:** new `geper/api/bounded_capture.py` (`BoundedStreamCapture`: an `os.pipe()` whose write end is the child's stderr, a daemon
reader thread keeps the first `GEPER_ENGINE_STDERR_MAX_BYTES` (default 4 MiB) on disk, counts and discards the middle, keeps a
rolling 64 KiB tail in memory, and on `finish()` appends `[... N bytes omitted by GEPER ...]` + the tail). Works with `Popen.stderr is None`
so `communicate()`/mocks are unchanged; drains even if the file cannot be written; a grandchild holding the pipe cannot hang the
worker (join timeout). `geper/api/submission_worker.py` uses it. Portable (blocking read, no `select` on pipes: Windows).
**Existing test changed (explained):** `test_worker_clinical_link.py::test_a_chatty_engine_does_not_grow_the_workers_memory...` asserted
`log.stat().st_size > 90 MiB  # the whole of it is kept`; that pinned the unbounded-disk defect. Now asserts `< 5 MiB`, the head, the
omission marker and the traceback tail; the memory (< 40 MiB growth) and message assertions are unchanged.
**Tests added:** `geper/api/tests/test_job08_bounded_capture.py` (6). **Negative controls:** `GEPER_ENGINE_STDERR_MAX_BYTES=1000000000`
-> the worker test fails; removing the head cap in the capture -> the huge-stream test fails.
**Result:** `pytest geper/api/tests/test_job08_bounded_capture.py geper/api/tests/test_worker_clinical_link.py` -> 20 passed.
**NOT done (BLOCKED - FOUNDER DECISION):** VCF size/record caps at preflight and compose `mem_limit`/pids limits: the values are
operational/clinical-capacity choices. Mechanism suggestion: refuse at `process_queued_submission` preflight with a named code
(`vcf_too_large`), cap taken from an env var; I did not choose numbers.

#### PIPE-11  (no unmanaged runtime installs)

**Fix:** `geper/utils/auto_install.py`: `auto_install_enabled()` (`GEPER_AUTO_INSTALL` 1/true/yes/on or 0/false/no/off; UNSET = on only
in Colab, off elsewhere); every install (pip, apt-get) is bounded by `GEPER_AUTO_INSTALL_TIMEOUT_SECONDS` (default 600), a timeout is
ABSENT; `--break-system-packages` is never used (the refusal is reported). With the switch off nothing is spawned and the status is
ABSENT (not memoised: the cache records real attempts only). The pytest guard (`NOT_CHECKED`) still comes first.
`geper/pipeline/models/mmsplice/loader.py`: same gate/timeout/no-override; the PIPE-12 `--require-hashes --no-deps` pinned install is unchanged.
(Under pytest the UNSET default is "on" so that the existing tests that deliberately force the real path past the pytest guard keep
exercising the real mechanics.) `.env.processing.example` documents the switches.
**Existing test changed (explained):** `test_pipe12_pinned_references_mmsplice.py::test_the_externally_managed_retry_keeps_the_hash_requirement`
required the `--break-system-packages` second attempt; that retry was the PIPE-11 defect. Replaced by
`test_an_externally_managed_interpreter_is_not_overridden_and_the_one_install_keeps_the_hash_requirement` (one call, no override flag,
ABSENT, `--require-hashes`/`--no-deps` still present, timeout set), so the PIPE-12 pinning assertion is preserved.
**Tests added:** `geper/tests/test_pipe11_runtime_install_is_opt_in.py` (19), including a fresh non-pytest interpreter with the switch
unset where `subprocess.run` is a recorder: 0 calls, status `absent`.
**Negative control:** `auto_install_enabled()` forced True -> 9 failed. Restored (byte-compared).
**Result:** `pytest geper/tests/test_pipe11_runtime_install_is_opt_in.py geper/tests/test_auto_install.py geper/tests/test_mmsplice_no_deps_seam_pytest_guard.py geper/tests/test_pipe12_pinned_references_mmsplice.py` -> 54 passed.
**Not covered (named):** SPiP's R `install.packages` and HyenaDNA/RNA-FM git/pip flows (Colab flows; PIPE-12 pinned the former) were not
re-gated here. Note for the lead: Docker images without `COLAB_*` therefore default OFF, which is the intent.

#### JOB-11  (queue / worker visibility)

**Fix:** `geper/api/service_health.py`: workers' `make_heartbeat` also writes `worker_heartbeats` in the shared submission SQLite store
(throttled to 15 s, never raises); `queue_status()` (depth, oldest queued age, heartbeat age; read-only); `runtime_problems()` codes:
`worker_not_beating` (jobs queued longer than `GEPER_QUEUE_WORKER_GRACE_SECONDS` 120 s and no beat for longer than the engine
timeout + 300 s, or never), `queue_stalled` (oldest queued > `GEPER_QUEUE_MAX_AGE_SECONDS`, default 4 h, 0=off), `disk_low:store` /
`disk_low:vcf_root` (< `GEPER_MIN_FREE_BYTES`, default 256 MiB, 0=off). `geper/api/main.py::/readyz` appends them (503, codes only: no id,
path, org or count on the unauthenticated route). Operator numbers via `python -m api.service_health queue-status` (JSON). Docs:
`docs/PROCESSING_DEPLOYMENT.md`.
**Tests added:** `geper/api/tests/test_job11_queue_and_worker_visibility.py` (15, real SQLite store + real FastAPI app, no DB needed);
existing `/readyz` tests (`test_processing_services.py`) still pass for the readiness part.
**Negative control:** `/readyz` ignoring `runtime_problems()` -> 5 failed. Restored.
**Not done / needs a decision:** unhealthy-container restarter (deployment supervisor choice; docs say what to do), server-side
`statement_timeout` (value depends on the slowest legitimate query), free-space probe of the WORKER's output volume (the API
container does not mount it; the worker could report it through the same store table: small follow-up). Default thresholds (4 h, 120 s,
256 MiB) are operational values, env-overridable.

#### JOB-14  (Kim upload lifecycle)

**Fix:** `kim_pipeline/api/upload_lifecycle.py` (new) + `kim_pipeline/api/main.py`: stored name is `<owner>-<uuid>_<name>` where owner =
first 12 hex of SHA-256 of the API key (no key on disk; dev mode shares one "anonymous0" allowance); per-key quota
`GEPER_UPLOAD_QUOTA_MB` (default 8192, 0=off) enforced DURING the write (existing + written > quota -> 413 `upload_quota_exceeded`, partial
file removed by the earlier JOB-14 handler); retention sweep `GEPER_UPLOAD_TTL_HOURS` (default 168, 0=off) at start-up and rate-limited
(10 min) on uploads, never touching a file a pending/running run names, never touching files without the stored-name shape.
Flat layout kept (existing tests iterate the directory).
**Tests added:** `kim_pipeline/tests/test_job14_upload_lifecycle.py` (11). **Negative controls:** quota check disabled -> 2 failed; sweep
disabled -> 4 failed. Restored.
**Result:** `cd kim_pipeline && pytest .` -> 1363 passed, 27 skipped (before formatting of my new files; re-run at the end below).
**Not done (decision):** delete-on-run-delete (a user may re-use an uploaded FASTQ/reference after deleting a run; TTL covers disk growth),
and the Starlette multipart spooling before the handler (needs a proxy body limit, deployment).

#### PIPE-16  (BLAST cache expiry, identity, remote deadline)

**Fix:** `geper/config.py`: `BLAST_DISK_CACHE_MAX_AGE_DAYS` default **30** (explicit 0 still = never), new `BLAST_REMOTE_TIMEOUT_SECS`
(`GEPER_BLAST_REMOTE_TIMEOUT_SECS`, default 900, 0 = none). `geper/database/blast_client.py`: expired rows are DELETED when the cache opens
(not just ignored); local identity includes `_local_db_fingerprint` (name/size/mtime of the database volumes) so a rebuilt database is a new key;
remote identity unchanged (no readable remote `nt` version: bounded by the 30-day TTL, said in the code); remote search runs under one
wall-clock budget across all retries in an abandonable daemon thread (`_call_with_deadline`), raising `ExternalAPIError`.
**Existing test changed (explained):** `test_evd26_small_defects.py::...test_the_default_configuration_does_not_age_rows_out` asserted default 0
(the defect); now asserts 30 (the explicit-0 test next to it is unchanged).
**Tests added:** `geper/tests/test_pipe16_blast_cache_identity_expiry_and_deadline.py` (15). **Negative controls:** fingerprint removed -> 1 failed;
default 0 -> 2 failed; purge removed -> 1 failed; deadline removed -> the stuck-qblast test never returns (hangs, killed; this IS the defect).
All restored.
**Result:** `pytest geper/tests/test_pipe16_* geper/tests/test_evd26_small_defects.py geper/tests/test_blast_client_*.py geper/tests/test_provenance_cache_replay.py` -> pass.
**FIXED BUT NOT VERIFIED part:** a real NCBI qblast under the deadline was not run (no network).

#### PIPE-07  (Ensembl build selection)

Register: SUSPECTED High/P0. Evidence read: the recorded C3 capture (read-only) and the live test file from the earlier sprint show the
`coord_system_version` parameter IS honoured on both `/sequence/region` and `/overlap/region` on the main host. I re-checked the whole
recorded capture now: every `/sequence/region` response's `id` names the same build as the request (main/GRCh37, main/GRCh38, main/no param
= GRCh38, GRCh37 host = GRCh37). So the suspicion is NOT reproduced -> **NOT A DEFECT** in routing.
The code was still taking the answer on trust, so I added a guard that makes the claim self-checking and refuses rather than silently uses the
wrong build: new `geper/pipeline/ensembl_build.py` (`require_sequence_build` reads `"id": "chromosome:<assembly>:..."`;
`require_feature_build` reads each feature's `assembly_name`; mismatch -> `EnsemblBuildMismatchError`, both a `SequenceGenerationError` and an
`ExternalAPIError`, so existing handling skips the variant / MMSplice). Called from `sequence_context._fetch_region` (also discards a batch-prefetch
entry that names another build) and `mmsplice/service._fetch_overlapping_exons`. When an answer names no build nothing is checked and it is accepted as
before; with no requested build nothing is checked. Requests are unchanged (same URL, same parameter).
**Tests:** `geper/tests/test_pipe07_ensembl_build_guard.py` (21, fake Ensembl responses: right build used, wrong build refused and not cached/retried,
no-build accepted, canonical-name comparison, batch entry discarded, one bad feature refuses the answer, request shape unchanged).
**Negative control:** both calls removed -> 5 failed. Restored.
**Classification:** the routing claim is NOT A DEFECT; the guard is FIXED BUT NOT VERIFIED: it was exercised only on fake responses and the recorded capture
statically (the C3 engine test needs real torch and cannot run here, so I did not execute it; the capture check above is the substitute). The end-to-end
MMSplice score on real data stays an external gate, as the register already says. The register's proposal of one shared `ensembl_base_for(assembly)`
is not needed given the evidence; PVS1/ClinGen dedicated-host callers are untouched.

#### Regression runs (this tree, concurrent with other agents' edits)

* `kim_pipeline`: `cd kim_pipeline && pytest .` -> 1363 passed, 27 skipped (after my changes and formatting).
* `geper/api/tests` files that exercise my changes (handoff, handoff contract, processing services incl. compose, worker clinical link,
  bounded capture, queue visibility, submission worker): 189 passed. (A full `geper/api/tests` run earlier showed 982 passed and ~70
  failures/errors in sign-off / report-revision / retry / recovery files; the failing ones re-run green afterwards (36 passed) and the
  rest are `users_org_id_fkey` / schema-state errors from other agents' concurrent clinical-schema work on the shared checkout, not from
  this group. I did not chase them.)
* `geper/tests` (whole directory): 4761 passed, 82 skipped; 12 failed + 17 errors = the protected C3 file (expected baseline: no torch) plus 11
  failures in `test_report_revision_status.py`, whose fixtures now hit `document_lacks_content_hash` from the sign-off code another agent
  changed (RPT-22 in `geper/review/signoff.py`); unrelated to `run_status` (that key is not read there).
* `ruff check` on every file I touched: clean. `mypy --config-file=mypy.ini`: no issues (14 files). My new files were formatted with
  `ruff format` (only files I created).
* Protected C3 files: not edited; I read `capture_minimized.jsonl.gz` once to confirm the recorded `/sequence/region` responses name the same
  build as each request (5 of 5 consistent).

#### Caveat on the environment

Background processes in this sandbox only progress while a tool call is running, so full-suite runs were done in the foreground in chunks.
The lead's full regression should be the authority.

#### Other notes for the lead

* When this report was started `geper/api/tests/test_submission_worker.py` failed (12) on `FakeClinical._create_system_session(job_key=...)`
  from another agent's worker change; by the final re-run it passed (189 passed in the set above).
* No migrations were needed. No ACMG/clinical logic touched.
* Operator-facing new settings (all optional, defaults in the code): `GEPER_REQUIRED_SERVICES`, `GEPER_AUTO_INSTALL`,
  `GEPER_AUTO_INSTALL_TIMEOUT_SECONDS`, `GEPER_ENGINE_STDERR_MAX_BYTES`, `GEPER_QUEUE_MAX_AGE_SECONDS`, `GEPER_QUEUE_WORKER_GRACE_SECONDS`,
  `GEPER_MIN_FREE_BYTES`, `GEPER_UPLOAD_QUOTA_MB`, `GEPER_UPLOAD_TTL_HOURS`, `GEPER_BLAST_DISK_CACHE_MAX_AGE_DAYS` (default now 30),
  `GEPER_BLAST_REMOTE_TIMEOUT_SECS`. New files: `geper/pipeline/run_status.py`, `geper/pipeline/ensembl_build.py`, `geper/api/bounded_capture.py`,
  `kim_pipeline/api/upload_lifecycle.py` and the 8 test files named above.


---

# Appendix E: CI, containers and deployment

# Group E results: OPS-N01, OPS-N12, OPS-N05, OPS-N04, OPS-N07, OPS-N13, OPS-N14

Environment facts. `docker` CLI and `docker compose` v5.7.1 exist, but there is NO Docker daemon (`docker ps`: cannot connect to
/var/run/docker.sock). `docker compose ... config` needs no daemon and WAS run for real on all three Compose files. No image was built,
no container started, no GitHub Actions run. Scratch PostgreSQL 16.15 on port 54365 only.

Common test command (from /home/user/GEPER):
```
PY=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/fixmgr/venv_s4/bin/python
export CLINICAL_TEST_DSN="postgresql://postgres:stabpw16@127.0.0.1:54365/agent_db" CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER PYTHONDONTWRITEBYTECODE=1
$PY -m pytest -p no:cacheprovider -q --no-header --tb=short <files>
```

#### Summary

| ID | Classification | One-line evidence |
|---|---|---|
| OPS-N01 | FIXED BUT NOT VERIFIED (engine-env half is verified; non-root half NOT done, decision) | real child process through the real worker receives no credential (11 tests, negative control fails); DSN now a Compose file secret, rendered by `docker compose config`, never run in a container |
| OPS-N12 | FIXED AND VERIFIED | measured on PG16 with `log_statement=ddl`: old statement put the cleartext password in the server log (1 hit), new one 0 hits, only `SCRAM-SHA-256$...`; 5 tests + negative control |
| OPS-N05 | FIXED BUT NOT VERIFIED | all 3 Compose files: every service has mem_limit/memswap_limit/cpus/pids_limit (parse tests + real `docker compose config --format json` check); numbers are UNMEASURED starting points |
| OPS-N04 | FIXED BUT NOT VERIFIED | base image digest-pinned (digest confirmed to exist in Docker Hub registry), pip pinned, constraints file installed with `-c` in image + CI (pip dry-run resolution succeeded); full lock NOT produced (needs a build + baseline-date decision) |
| OPS-N07 | FIXED BUT NOT VERIFIED | 3 new CI jobs + SHA-pinned actions + digest-pinned containers + constraints in CI; YAML parses, the Compose step's script was executed locally rc=0, `bin/guard-tests.sh` and the node test pass locally; never run on GitHub |
| OPS-N13 | FIXED BUT NOT VERIFIED | `clinical-test-guard` one-shot job refuses to start the runner when a secret-named file is in the mounted checkout; guard's Python executed in tests; Compose ordering not run; mount deliberately not narrowed |
| OPS-N14 | FIXED BUT NOT VERIFIED | legacy `clinical/Dockerfile` refuses to build unless `--build-arg I_UNDERSTAND_THIS_IS_SUPERSEDED=1`; the RUN command executed under `sh` in tests (+ CI step added); no real `docker build`; owner still decides retirement |

#### OPS-N01

Defect confirmed by reading: `spawn_tracked(cmd, stdout=..., stderr=...)` had no `env=` (inherits the worker environment, including the
`clinical_worker` DSN), and the compose file passed `CLINICAL_WORKER_DSN: ${CLINICAL_WORKER_DSN:?...}` by value to both workers.

Changed:
* `geper/api/submission_worker.py` (two small unique Edits, nothing in the lead's tenant-binding region): new `engine_environment()` +
  deny constants after `_STDERR_TAIL_BYTES`; the engine spawn passes `env=engine_environment()`. Deny list (on purpose, not an allow list:
  the engine reads several hundred `GEPER_*` tunables and an allow list that dropped one would silently change a clinical threshold):
  prefixes `CLINICAL_`, `GEPER_CLINICAL_`, `PG`; names `GEPER_API_KEYS`, `DATABASE_URL`; any name containing `DSN`, `PASSWORD`, `PASSWD`,
  `PGPASS`, `SECRET`. Kept explicitly: `GEPER_NCBI_API_KEY`, `HF_TOKEN`, `HUGGING_FACE_HUB_TOKEN` (engine's own downloads).
* `geper/api/service_health.py`: `load_secret_files()` (same contract as `clinical/docker-entrypoint.sh`: only `CLINICAL_WORKER_DSN` and
  `CLINICAL_DSN` followed, both set refused, unreadable/empty refused, value never in a message), called from `validate()` for the two
  worker roles before the DSN check, so both workers get `*_FILE` support without touching their `main()`.
* `docker-compose.processing.yml`: both workers use `CLINICAL_WORKER_DSN_FILE: /run/secrets/clinical_worker_dsn` + `secrets:`; top-level
  `secrets: clinical_worker_dsn: file: ${CLINICAL_SECRETS_DIR:-./secrets}/clinical_worker_dsn` (the file `scripts/clinical-secrets.sh`
  already writes). The API gets no secret. No by-value DSN key remains.
* `.env.processing.example`, `docs/PROCESSING_DEPLOYMENT.md` (new section "The clinical credential, and what the engine can see", table
  row, smoke-test paragraph that told the operator to copy the DSN into `.env.processing`).
* `geper/api/tests/standin_engine.py`: the per-invocation log line now also records `environ` (test-only).

Tests added: `geper/api/tests/test_ops_n01_engine_environment.py` (11): `test_every_credential_is_removed_and_everything_the_engine_may_use_is_kept`,
`test_it_works_on_a_copy_and_leaves_the_workers_own_environment_alone`, `test_the_marker_match_is_case_insensitive_and_covers_the_tenant_switch`,
`test_the_engine_subprocess_really_receives_no_credential` (END TO END: real worker, real `spawn_tracked`, stand-in engine reports the
environment it received; also asserts the needed vars DID arrive), `test_the_spawn_call_passes_the_scrubbed_environment`, 4 file-secret
tests, 2 Compose tests (`test_no_processing_service_carries_a_database_dsn_by_value`, `test_the_two_workers_receive_the_dsn_as_a_mounted_file_secret_and_the_api_does_not`).

Negative control: removed `env=engine_environment()` from the spawn (restored byte-identical, md5 compared): `test_the_engine_subprocess_really_receives_no_credential`
FAILED listing 13 leaked variables (`CLINICAL_WORKER_DSN`, `CLINICAL_DSN`, `GEPER_API_KEYS`, `PGPASSWORD`, ...) and the structural test FAILED.
Compose control: re-introducing `CLINICAL_WORKER_DSN: ${...}` makes both Compose tests fail (`/E_work/neg/negctl.py n01compose`).

Pins updated (the pinned value WAS the defect): `geper/api/tests/test_processing_services.py`
`test_the_compose_file_holds_no_secret_and_requires_the_ones_it_needs` (no longer requires `${CLINICAL_WORKER_DSN:?`) and
`test_only_the_two_workers_receive_the_clinical_database_credential` (was: by-value `CLINICAL_WORKER_DSN` key x2; now: `CLINICAL_WORKER_DSN_FILE`
x2, `secrets:` mount, no by-value key). Both still assert the API gets nothing.

What remains (not done): `user:` non-root / `read_only` for the processing containers. The root image has no unprivileged user, the engine
writes under `/app` and `/root` (model + HF caches) and the named volumes would need chowning: an image change plus an engine run, neither
possible here, and the register marks it `needs_decision`. DECISION NEEDED: does the processing stack get a non-root user (and the image gain
one + chowned cache volumes)? Documented honestly: a root process in the container, including a compromised engine, can still read
`/run/secrets/clinical_worker_dsn`; the scrub removes the inherited-variable and `docker inspect` exposure, it does not make the engine a sandbox.
Not verified: the file secret actually mounting and being read in a running container.

#### OPS-N12

Evaluation: PostgreSQL has no bind parameter for role passwords; `psycopg.sql.Literal` (what existed) is injection-safe but sends the
cleartext in the statement text. Chosen: client-side SCRAM-SHA-256 verifier via libpq `PQencryptPasswordConn` (`conn.pgconn.encrypt_password`,
available in the installed psycopg 3.3.5 binary), not hand-rolled pbkdf2. `set_config`/DO-block with bound parameters would still produce
the cleartext in the executed (logged) inner statement, so it was rejected. SET LOCAL log_statement needs superuser, which bootstrap does not.

Changed: `clinical/bootstrap.py` (two small Edits): new `_password_verifier()`; `ensure_roles` sends the verifier as the PASSWORD literal for
CREATE and ALTER. It raises (never falls back to cleartext) if no verifier can be computed or the format is unexpected. `docs/CLINICAL_DEPLOYMENT.md`
(paragraph under "Database initialisation and migrations": residual risk stated: the verifier is a hash an attacker can guess offline, same as
`pg_authid`; fresh salt per run; md5 pg_hba accepts a SCRAM verifier; managed services that reject pre-hashed use `--roles-managed-externally`).

Real evidence (scratch cluster 54365, `ALTER SYSTEM SET log_statement='ddl'`, then reset): server log lines
`statement: CREATE ROLE n12_probe_old LOGIN PASSWORD 'CLEARTEXT-OLD-PROBE-PW'` (grep count 1) versus
`statement: CREATE ROLE n12_probe_new LOGIN PASSWORD 'SCRAM-SHA-256$4096:ixq1...'` (cleartext grep count 0).

Tests added: `clinical/tests/test_ops_n12_role_password_verifier.py` (5): no statement (CREATE path and the every-`up` ALTER path) contains any of the
five cleartext passwords; stored `rolpassword` starts `SCRAM-SHA-256$4096:` for all five roles and login with the original password works for each
(the cluster uses scram, a wrong password is rejected, the test asserts it); fresh salt per run; refusal rather than cleartext fallback (stub pgconn
raising / returning md5 / no pgconn; the password never in the message); detector negative control
(`test_the_cleartext_detector_would_catch_the_old_behaviour`). Whole-file negative control: patching `_password_verifier` to the identity makes
`test_no_statement_sent_to_the_server_contains_a_cleartext_password` FAIL (`PASSWORD 'n12-app-password-cleartext'`).
Existing bootstrap family run and green: `test_bootstrap_empty_database`, `test_rem_bootstrap_privilege_preflight`, `test_rem_bootstrap_concurrency`,
`test_w165_provision_cli`, `test_w153_first_administrator_bootstrap`.

#### OPS-N05

Changed: `docker-compose.yml` (geper: 24g, 2 cpus, 2048 pids), `docker-compose.clinical.yml` (db 2g/1/256 + `shm_size: 256m`; init 512m/1/128; api 1g/1/256;
provision 512m/1/128; test-db 1g/1/256 + shm; test 2g/1/512; guard 64m/0.25/32), `docker-compose.processing.yml` (worker 24g/2/2048, api 2g/1/512,
retry worker 1g/0.5/256). `memswap_limit` equals `mem_limit` everywhere (over-limit = killed, no swap). Key sizes env-overridable
(`GEPER_WORKER_MEM_LIMIT`, `CLINICAL_API_MEM_LIMIT`, ...), listed in `.env.processing.example` / `.env.clinical.example`; documented in
`docs/CLINICAL_DEPLOYMENT.md` and `docs/PROCESSING_DEPLOYMENT.md` ("Resource limits"). CPUs deliberately modest: Docker REFUSES a cpus value above
the host's CPU count, so a high default would have broken startup on a small host.

HONEST: all numbers are UNMEASURED starting points (the repository has no measured engine peak). `needs_decision: OTHER(capacity numbers from a
measured engine run)` stays open: run a real engine job under `docker stats` and set `GEPER_WORKER_MEM_LIMIT` to peak + headroom.

Tests: `clinical/tests/test_ops_n05_n13_n14_deployment_files.py` (parse of all 3 files; every service has all 4 keys; sane magnitudes; swap == memory;
worker > api > retry worker; shm_size on both bundled databases; each file says UNMEASURED). CI additionally checks the RENDERED config
(`docker compose config --format json`) for the 4 keys. Negative control: deleting `pids_limit` from processing-api in a temp copy fails
`test_every_service_sets_memory_swap_cpu_and_process_limits` and `test_the_limits_are_sane_numbers...`. Real command run: `docker compose -f <each file> --profile with-db --profile ops --profile test config -q` rc=0 (and the extracted CI step script, rc=0).
NOT verified: that a container honours the limits, and that the numbers suit a real host.

#### OPS-N04

Changed: `Dockerfile` (small unique Edits; the other agents' PIPE-12/OPS-N03 edits untouched): global `ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:782412e8...`
used by both `FROM ${PYTHON_IMAGE} AS builder|runtime`; `pip install "pip==26.3"` instead of `--upgrade pip`; `COPY geper/requirements.constraints.txt`
and `-c /tmp/geper-constraints.txt` on both requirement installs. NEW `geper/requirements.constraints.txt`: exact versions for the web/report libraries the
requirements files leave open (fastapi, starlette, uvicorn, pydantic, pydantic_core, requests, certifi, charset-normalizer, idna, urllib3, Pillow,
reportlab, PyYAML, psycopg, psycopg-binary), taken from `clinical/requirements.lock` (same base digest, validated by the clinical suite), NOT from today's
PyPI. The ML stack is not re-pinned (already exact). CI installs with the same file (`geper-tests`: `-c requirements.constraints.txt`; `kim_pipeline-tests`:
`-c ../geper/requirements.constraints.txt`).

Verification of values: the digest is the one already in `clinical/Dockerfile.slim`; confirmed to exist in the Docker Hub registry on 2026-11-28
(HTTP 200, `application/vnd.oci.image.index.v1+json`, `docker-content-digest` equals it). `pip install --dry-run --report` of geper + kim requirements
under the constraints (CPython 3.12.3, linux x86_64) resolved successfully (exit 0, 119 packages): the constraints do not conflict. The same resolution
shows what still floats: numpy 2.5.5, pandas 3.1.1, tensorflow 2.21.0, biopython 1.88, safetensors 0.8.0, accelerate 1.16.0, httpx 0.29.0, pytest 9.2.0,
pypdf 7.2.0, psutil, tqdm, python-multipart (the constraints file says so in its header).

Side finding fixed: `pip-audit` on `clinical/requirements.lock` and `-dev.lock` reported certifi 2026.7.22 vulnerable (PYSEC-2026-4320, compromised
intermediate CA entries in the bundle, fixed in 2026.10.18). Bumped to 2026.10.18 in both locks (header comment updated) and the constraints file;
pip-audit then reports "No known vulnerabilities" for all three. certifi has no dependencies; nothing else moved. Worth a look by the lead.

Tests: `geper/tests/test_ops_n07_ci_and_image_pins.py` (digest equals slim's digest; both FROMs use the arg and the arg precedes the first FROM; pip pinned,
`-c` on both installs; constraints are exact extras-free pins equal to the clinical lock; cover the open libraries; do not re-pin the ML stack;
CI uses the same file). Negative controls (temp copies, `/E_work/neg/negctl.py n04df`, `n04c`): the HEAD Dockerfile (floating tag, `--upgrade pip`) fails 3 tests;
a constraints file with reportlab 5.0.0 fails the equality test.

NOT done / NOT verified: a complete hashed lock of the processing image. It needs a real build on the pinned base (cp312 linux/amd64, CPU torch index)
and DECISION: which day's resolution becomes the validated baseline (register `needs_decision`). No image build was run; `pytest`/`httpx` still ship in the
runtime image (moving them to a dev file would change what the image contains). The apt packages are still unpinned by digest.

#### OPS-N07

Changed `.github/workflows/pytest.yml` (atomic read-modify-write, re-read before each edit; another agent concurrently added the `ruff` job, which I did
not duplicate, and the bridge/tests step is theirs/TST-N07):
* all `actions/checkout` / `actions/setup-python` by commit SHA with a version comment (v4.2.2 = 11bd7190..., v5.6.0 = a26af69b...; both read with
  `git ls-remote https://github.com/actions/...` on 2026-11-28);
* job containers pinned by the same python digest; both `postgres:16` services pinned by the digest `docker-compose.clinical.yml` uses; stale comment
  ("not digest-pinned") rewritten;
* new job `deployment-files`: `docker compose config` of all 3 files with all profiles (placeholders only), no by-value DSN, resource limits present in
  the rendered JSON, `bash bin/guard-tests.sh`, build of `clinical/Dockerfile.slim --target runtime`, run as uid 10001 + import smoke, legacy Dockerfile must refuse,
  Chromosome Explorer `node --test`;
* new job `dependency-audit`: `pip-audit==2.10.1 --no-deps --disable-pip` on both clinical locks and the constraints file;
* new job `secret-scan`: gitleaks v8.30.1 (same version as pre-commit) over full history (`fetch-depth: 0`) via the official container.
The static test `geper/tests/test_ops_n07_ci_and_image_pins.py` also asserts every `tests` directory in the repo (7: shared, clinical, geper, geper/api, kim_pipeline,
bridge, frontend explorer) is run by a workflow command, and every repo path named in a `run:` script exists. Negative controls: the pre-change workflow
(`pytest.yml.before` copy) fails the pin/new-job/coverage tests; removing `../bridge/tests` or the node step makes the coverage detector name the missing directory.

Run locally: `bash bin/guard-tests.sh` -> `GUARD TESTS: OK` (46 passed); `node --test frontend/chromosome-explorer/tests/explorer.test.mjs` -> 29 pass; the extracted
Compose-validation step script under `bash -e` -> rc=0; `pip-audit` on the three files -> clean; YAML safe_load OK; `geper/tests/test_ops10_workflow_hardening.py` (token read-only, every job
has a timeout, no job permissions) and `shared/tests/test_static_analysis_config.py` still pass.
NOT VERIFIED: no GitHub Actions run, so none of the three new jobs has executed. The gitleaks step is unrun and may report old findings or synthetic test credentials on its
first run (a classifier blocked me from running a downloaded gitleaks binary against the repository; I did not work around that). The slim-image build, `docker run` smoke and the
legacy-refusal build step have never run (no daemon). Not done: the `pip install bcrypt` step in geper-tests was left (the register calls it stale, but
`geper/api/tests/test_signoff_clinical_link.py:61` still talks about a real bcrypt hash; not proven removable); `clinical-tests` still runs `pip install --upgrade pip`; the
opt-in scripts (`scripts/migration_rehearsal`, `managed_pg_compat`, `pooler_checks`, `compose_validation`) are not in CI; the root image is not built in CI (multi-GB).

#### OPS-N13

Chosen approach and why: narrowing the bind or a nested tmpfs were rejected (a read-only bind parent makes a missing `/repo/secrets` mount point fail; a narrower mount could
break the many tests that read files across the checkout; neither verifiable without a daemon). Instead `docker-compose.clinical.yml` gets a one-shot `clinical-test-guard`
(profile `test`, same image, same read-only bind, `network_mode: none`, 64m/32 pids, hardening anchor) that runs a short Python walk (depth 3, skipping `.git`) and exits 1 naming
the PATH (never content) of any file called `postgres_password`, `clinical_totp_secret_keys`, `clinical_*_password` or `clinical_*dsn`; `clinical-test` `depends_on` it with
`service_completed_successfully`. Operator fix (documented in `docs/CLINICAL_DEPLOYMENT.md` "Running the tests"): `CLINICAL_SECRETS_DIR` outside the repository.
Tests (in `clinical/tests/test_ops_n05_n13_n14_deployment_files.py`): wiring (same volumes, profile, ordering, network none), the guard's Python EXECUTED against temp trees:
passes a clean tree, refuses 6 secret placements (prints path only, secret content absent from output), ignores `.git`, stops at depth 3. Negative control: a guard with an
empty name list fails 6+ of those tests. NOT verified: that Compose starts the guard and orders the runner after it (no daemon); a very deep custom secrets path (>3 levels) is not seen.
Remaining decision: none required; the whole-checkout mount itself is unchanged by design.

#### OPS-N14

Changed: `clinical/Dockerfile`: header says SUPERSEDED / DO NOT DEPLOY (original header kept below), and the first instruction after `FROM ${BASE_IMAGE}` is
`ARG I_UNDERSTAND_THIS_IS_SUPERSEDED=0` + a `RUN` that exits 1 with a message pointing at `Dockerfile.slim` unless the value is exactly `1`. Strings the older pins read
(`FROM ${BASE_IMAGE}`, `clinical.app:app`, uvicorn, no TLS args) are intact, so `test_w139` and `test_w170` pass UNCHANGED (no pin edited). `DOCKER.md` and
`docs/CLINICAL_DEPLOYMENT.md` updated ("unchanged and still builds" was wrong now). No Compose file builds it (tested). Tests: legacy declares itself superseded; guard is the
first work after FROM (nothing COPY/ADD before it); the actual RUN command is executed under `sh` for values `0`, empty, `yes`, `true` (refuse, message names SUPERSEDED and
Dockerfile.slim) and `1` (passes). Negative control: legacy file with the guard replaced by `RUN true` fails those tests. CI has a step proving a real `docker build` is refused (empty context).
NOT verified under a real `docker build`. Still the OWNER's decision: retiring/deleting the file (`docs/CLINICAL_DEPLOYMENT.md`).

#### Files touched (mine)

New: `geper/api/tests/test_ops_n01_engine_environment.py`, `clinical/tests/test_ops_n12_role_password_verifier.py`, `clinical/tests/test_ops_n05_n13_n14_deployment_files.py`,
`geper/tests/test_ops_n07_ci_and_image_pins.py`, `geper/requirements.constraints.txt`.
Edited (small unique edits in shared files): `geper/api/submission_worker.py`, `geper/api/service_health.py`, `geper/api/tests/standin_engine.py`, `geper/api/tests/test_processing_services.py`
(2 pins, reasons above), `clinical/bootstrap.py`, `docker-compose.yml`, `docker-compose.clinical.yml`, `docker-compose.processing.yml`, `Dockerfile`, `clinical/Dockerfile`,
`clinical/requirements.lock`, `clinical/requirements-dev.lock` (certifi only), `.github/workflows/pytest.yml`, `.env.processing.example`, `.env.clinical.example`, `docs/PROCESSING_DEPLOYMENT.md`,
`docs/CLINICAL_DEPLOYMENT.md`, `DOCKER.md`. Protected C3 files, the register and top-level reports: untouched. No migrations. No git staging/commits.

#### Test runs (all from /home/user/GEPER, scratch DB 54365)

* `geper/api/tests` whole directory: first run `1 failed, 936 passed` with `-x` (`test_submission_worker.py::...::test_process_queued_submission_success`, which passed in isolation
  and in a whole-file rerun; the lead was concurrently editing `submission_worker.py`/that test file, so treated as a transient), the rest of the directory (116 passed, 3 skipped), and a
  later FULL rerun of the directory: 1052 passed, 3 skipped, 1 deselected, 0 failed (334 s).
* `clinical/tests/test_w170_deployment_files.py test_w171_compose_and_secrets.py test_ops_n05_n13_n14_deployment_files.py test_stab_slim_image_renderer.py test_ops_n12_role_password_verifier.py
  test_bootstrap_empty_database.py test_rem_bootstrap_privilege_preflight.py test_rem_bootstrap_concurrency.py test_w139_remaining_w132_items.py`: 223 passed, 1 failed:
  `test_w139...::TestEveryStaffRefusalIsOnePairOnEveryRouteIncludingLogout::test_eight_cases_on_every_authenticated_staff_route_are_one_pair` lists new routes
  (`/auth/password`, `/admin/users/*/password`, `/admin/*/unlock`): another group's endpoint work, not mine, unrelated to Compose/bootstrap.
* `clinical/tests/test_w165_provision_cli.py test_w153_first_administrator_bootstrap.py geper/tests/test_ops10_workflow_hardening.py test_ops_n07_ci_and_image_pins.py test_ops_n03_dockerfile_pins_hyenadna.py
  test_pipe12_pinned_references_static.py test_pipe12_pinned_references_mmsplice.py test_transformers_pin_matches_image.py test_verify_environment_is_run.py shared/tests/test_static_analysis_config.py`: 140 passed.
* `clinical/tests/test_w164_mfa.py test_w172_log_redaction_and_proxy.py test_w126m_readiness_reports_schema_state.py test_stage1b_consents_index.py geper/tests/test_api_imports_are_declared.py
  test_tool_version_provenance.py`: pass (192 passed; the 4 errors are kim_pipeline tests collected from the repo root, they pass from `kim_pipeline/`: 4 passed).
* `ruff check` on every Python file I touched: clean. `mypy --config-file=mypy.ini`: `Success: no issues found in 14 source files`.


---

# Appendix F: Test and CI reliability

# Worker F: TST-N14, TST-N06, TST-N11, TST-N10, TST-N05

Scratch cluster 127.0.0.1:54366 (`agent_db` for the geper/api suites, `agent_db2` for clinical checks; see "Honest notes" for why two
databases). `$PY` = `.../fixmgr/venv_s4/bin/python` (3.12.3). A CI-faithful scratch venv, `closure/F_ci_venv` (python 3.12, `mypy==2.3.0`,
`pydantic`, `ruff==0.16.1`, nothing else), was used for every lint and type-check claim. No git staging/commit/stash. No migration. Protected C3
files untouched. No existing test removed or weakened (every edit to an existing test is listed under its issue).

#### Summary

| ID | Classification | One-line evidence |
|---|---|---|
| TST-N14 | FIXED AND VERIFIED | per-test ceiling `shared/pytest_per_test_timeout.py` (no new package) wired into all 5 suites; 16 tests incl. a real pytest sub-run where a hung test FAILS with every thread's stack; the fixed sleeps that could cause a false fail/pass replaced by polling, event waits or a moved clock; negative controls done |
| TST-N06 | FIXED BUT NOT VERIFIED | `GEPER_REQUIRE_REAL_HEAVY_DEPS`, `GEPER_REQUIRE_DEPS`, `GEPER_BLOCK_NETWORK` set to "1" in the geper CI job; full geper+api+bridge suite run locally with all three ON on real torch 2.7.1 / transformers 4.56.2: identical result to OFF (5914 passed, 26 skipped, 17 errors = the protected C3 file), 0 network attempts, the only skip-guard hits were 4 tests for 2 packages the CI job now installs. Also found and fixed a TST-N07 regression (the CI command deselected nothing). NOT verified: a GitHub Actions run |
| TST-N11 | FIXED AND VERIFIED (config, tests, local runs); the CI jobs are FIXED BUT NOT VERIFIED | ruff: whole tree clean under the CI-pinned 0.16.1 with a wider rule set that already had zero findings, ruff CI job added; mypy: second non-strict scope `mypy-wide.ini` = 181 modules (was 14), clean in three environments; kim findings fixed |
| TST-N10 | FIXED AND VERIFIED (the CI-runnable contract); the whole real engine stays opt-in/external | stand-in `real_writer` mode writes the document with the REAL `JSONResultBuilder`; goes through the worker + real PostgreSQL and makes the same assertions as the opt-in real-engine test; negative controls fail the tests |
| TST-N05 | FIXED BUT NOT VERIFIED | CI installs bwa (version read from the Dockerfile pin), freebayes and minimap2; `KIM_REQUIRE_TOOLS` turns a missing tool into a failure; the same Debian bookworm packages were unpacked locally and the whole kim suite run: 1387 passed, 3 skipped (was 1363 passed, 27 skipped). A GitHub Actions run is impossible here |

New tests: 43 (shared 16 + 10, kim_pipeline 10, geper 3 + 4).

---------------------------------------------------------------------------------------------------------------------------------------------

#### TST-N14: fixed sleeps and no per-test timeout

**Reproduced / confirmed (static, as the register said):** no `pytest-timeout` in any requirements; CI had only job-level ceilings (60-90 min). Of
the three sleep sites the register named, two were already polled (earlier pass); I re-audited every `time.sleep` in `clinical/tests`,
`geper/api/tests`, `geper/tests`, `kim_pipeline/tests`, `shared/tests`, `bridge/tests` (about 45 sites) and classified them.

**Per-test timeout (new, no dependency):** `shared/pytest_per_test_timeout.py`. A hookwrapper on `pytest_runtest_protocol`: 300 s default ceiling for setup+call+teardown,
`GEPER_TEST_TIMEOUT_SECONDS` overrides (0 disables; a non-number keeps the default and says so, so a typo cannot disarm it),
`@pytest.mark.per_test_timeout(n)` per test. At the ceiling it writes the stacks of all threads and raises `PerTestTimeout` (a `BaseException`, so a double
that swallows `Exception` cannot turn a hang into a pass) in the main thread via `SIGALRM`/`setitimer` (interrupts `Thread.join`, `Lock.acquire`, sleep,
socket/subprocess waits), plus a `faulthandler.dump_traceback_later(limit+30, exit=True)` backstop for a C call that never returns (and the only mechanism
where SIGALRM does not exist). Timer and handler restored per test. It only ever adds a failure. The slowest test in any suite is about 13 s.
Wired into: `geper/conftest.py` (covers geper/tests and geper/api/tests), `clinical/tests/conftest.py`, `kim_pipeline/tests/conftest.py`,
`shared/tests/conftest.py`, and a new `bridge/tests/conftest.py` (the bridge tests run as `../bridge/tests` from geper/, outside geper/conftest.py's subtree).

**Sleeps replaced (existing tests edited, same assertions):**
- `geper/tests/test_gnomad_cache.py::test_ttl_expiry`, `geper/tests/test_clingen_cache.py::test_ttl_expiry`: a 50 ms TTL then `sleep(0.1)` could FAIL on a slow runner (entry expired before
  the first get). Now a 60 s TTL read on a clock moved past it (`mock.patch("time.monotonic", ...)`). Negative control: product expiry check disabled -> both fail.
- `geper/api/tests/test_processing_services.py` (restarted worker): `sleep(1.0)` then stop -> waits for 3 passes of the loop via the worker's own heartbeat hook (`wait_for`).
- `geper/api/tests/test_processing_handoff.py::test_an_engine_that_hangs_is_killed...`: `sleep(1.0)` and compare a heartbeat file -> the stand-in now records its pid
  (`standin_engine.py`, `<heartbeat>.pid`) and the test polls `os.kill(pid, 0)` until the OS says the process is gone (30 s deadline). The trailing "heartbeat unchanged"
  assertion became the pid-gone proof (a process that does not exist cannot rewrite the file). Negative control: pid file forced to `1` -> fails "still running".
- `clinical/tests/test_w175_concurrent_approval.py::test_a_claim_in_flight_while_the_report_is_being_sealed...`: the "hash taken, not yet committed" window was `sleep(2.0)`;
  a slow runner starting the claim thread late would silently stop exercising the race (false pass). Now the window stays open until `pg_stat_activity` shows a
  backend waiting on a Lock (30 s deadline), after the claim thread signals it has handed the claim to the database. Measured: the poll returns True (the race is real);
  test time 2.4 s -> 1.8 s.

**Sleeps left, with reason:** clock-resolution separators for `created_at`/mtime ordering (`test_processing_handoff.py:151`, `test_job02_*`, kim `test_gap_fixes.py:439`,
`test_reference_cache.py:111,153,289`); simulated latency inside a test double (kim `test_gnomad_cache.py:295`, `test_w139` slow hasher, `test_job10` lock holder, `standin_engine`);
every `while` poll loop with a deadline (shared, clinical lock/lock-order tests, test_w172, test_processing_services); `idn08_load_harness.py` is a harness, not a test.

**Tests added (16, `shared/tests/test_per_test_timeout.py`):** parsing of the env var; a blocked main thread is interrupted by a non-swallowable exception; a `Thread.join` and a child-process `wait` are
interrupted; a finishing body leaves handler/timer restored; 0 = no limit; marker override; the hook is registered in this session exactly once; and 3 end-to-end tests that run a real
`python -m pytest` on a temp suite with `GEPER_TEST_TIMEOUT_SECONDS=1`: a hanging test and an `except Exception: pass` test both FAIL ("2 failed, 2 passed", stacks in output, run ends
in seconds), the marker gives one test a longer ceiling, `0` disables; plus a parametrised check that each of the 5 suites' conftests installs the hook.
**Negative control:** the handler's `raise PerTestTimeout` replaced by `return None` -> `test_a_blocked_main_thread...` fails ("DID NOT RAISE"); restored, `cmp` identical.
**Commands:** `cd /home/user/GEPER && $PY -m pytest -p no:cacheprovider -q shared/tests` -> 36 passed (includes the static-analysis tests below); geper + kim + clinical samples
(`geper/tests/test_gnomad_cache.py`, `api/tests/test_job10_...`, `../bridge/tests`: 42 passed; kim `test_gnomad_cache.py` 35; `clinical/tests/test_w172_...` 46; clinical
`test_w168_review_workflow`, `test_stab_data05`, `test_rem_lock_order_and_concurrency`, `test_w175`: 100 passed) with the hook active.
**Remains:** nothing for the register item. Choice made without asking: 300 s default (register said "a limit that needs a choice"); any test that legitimately needs longer uses the marker.

#### TST-N06: hygiene guards off in CI

**Confirmed:** `grep GEPER_REQUIRE_REAL_HEAVY_DEPS|GEPER_REQUIRE_DEPS|GEPER_BLOCK_NETWORK .github/workflows/pytest.yml` was empty; each guard is a no-op unless its variable is exactly "1".
**Change (`.github/workflows/pytest.yml`, geper-tests job):** `env:` gains `GEPER_REQUIRE_REAL_HEAVY_DEPS: "1"`, `GEPER_REQUIRE_DEPS: "1"`, `GEPER_ALLOWED_SKIP_PATTERNS: "Windows path feature,POSIX permission"`
(two platform facts; the built-in patterns already cover the optional config-gated Enformer/Borzoi integrations and the SpliceBERT checkpoint that is deliberately not downloaded),
`GEPER_BLOCK_NETWORK: "1"`. New step "Install test-only packages" (`mypy==2.3.0`, `markdown-it-py==3.0.0`): without them `test_mypy_canary.py` (4 tests; the mypy-disarm canary never ran in CI) and
`test_disclaimer_consistency.py` (2) skip, which the guard now correctly turns into failures. psycopg reaches the `postgres` service through libpq, not Python's `socket`, so BLOCK_NETWORK does not see it
(verified: the DB-backed api tests pass with the guard on locally, but only against 127.0.0.1; see "not verified").
**Found and fixed on the way (TST-N07 regression):** the CI command `pytest tests/ api/tests/ ../bridge/tests` makes the repository root the common ancestor, so pytest never reads `geper/pytest.ini`;
its `addopts = -m "not real_pip and not live_network"` was lost. Measured: 5,948 collected, nothing deselected (the live-network real-engine test and the real `pip install` tests would have run in CI); with
`-c pytest.ini` 5,916 collected, 32 deselected. CI command is now `python -m pytest -c pytest.ini tests/ api/tests/ ../bridge/tests -v -rs`.
**Local runs with the switches ON (closest to CI I can build):** real CPU `torch==2.7.1`, `transformers==4.56.2`, `einops==0.8.1` installed with `pip --target` into
`closure/F_realdeps` (not system-wide; only the packages venv_s4 lacks are put on `PYTHONPATH`), plus `mypy==2.3.0` and `markdown-it-py==3.0.0` via `closure/F_extra_sel`:
```
cd /home/user/GEPER/geper
CLINICAL_TEST_DSN=postgresql://postgres:stabpw16@127.0.0.1:54366/agent_db CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 \
PYTHONPATH=/home/user/GEPER:$S/F_realdeps_sel:$S/F_extra_sel GEPER_REQUIRE_REAL_HEAVY_DEPS=1 GEPER_BLOCK_NETWORK=1 GEPER_REQUIRE_DEPS=1 \
GEPER_ALLOWED_SKIP_PATTERNS="Windows path feature,POSIX permission" $PY -m pytest -c pytest.ini -p no:cacheprovider -q --tb=short -rfEs tests/ api/tests/ ../bridge/tests
```
ON (twice): `5914 passed, 26 skipped, 32 deselected, 17 errors, 2902 subtests passed` (logs `closure/F_full_on2.log`); same command without the three switches: `5914 passed, 26 skipped, 32 deselected, 17 errors`
(`F_full_off.log`). The 17 errors are all `tests/test_c3_grch37_full_engine.py` (protected baseline). 0 "non-loopback network attempt" failures: the suite contains no unmocked network call.
All 26 skips are on the allow-list: 22 Enformer/Borzoi optional integrations, 1 SpliceBERT checkpoint, 3 Windows-path features (the 55 stub-only skips of TST-N12 ran for real on torch and passed).
An earlier ON run with the stub torch and no mypy/markdown-it showed exactly the expected guard hits: 55 stub skips (the REAL_HEAVY guard refuses to even start on stubs; with it off the allow-list `needs real torch`
was needed locally), `markdown_it not installed` x2 and `mypy is not installed` x4: those are what the new install step removes. A first ON full run also showed 11 failures in
`tests/test_report_revision_status.py` that were not reproducible 8 minutes later nor in isolation (48 passed ON and OFF): another worker was editing the sign-off code in the same tree.
**Tests added (`geper/tests/test_ci_command_keeps_optin_tests_out.py`, 4):** the CI command contains `-c pytest.ini`; collecting with the workflow's own arguments deselects the opt-in tests and never lists
`test_processing_real_engine`; the geper job sets all three switches to exactly "1"; the switch check notices a removed or misspelt ("true") switch. **Negative control:** removing `-c pytest.ini` from a copy of the
workflow made both command tests fail (restored, `cmp` identical). The mechanism tests (`test_tst07_tst12_hygiene.py`, `test_verify_environment_is_run.py`) already existed and pass.
**NOT verified:** a GitHub Actions run. Skip reasons that exist only on the runner (a different real-torch/transformers combination, missing system tool) would fail the first run, which is what the guard is for.
`GEPER_REQUIRE_REAL_HEAVY_DEPS` cannot be turned on with the stubs (it exits 3 by design), so the local ON run had to use the real packages installed as above.

#### TST-N11: static analysis coverage

**Measured (before):** `ruff check clinical geper kim_pipeline shared bridge` -> 3 findings in files that existed at the start (kim `test_ancestry_stage.py` F401 + F841, geper `test_job08_bounded_capture.py` F401);
no ruff or wider mypy job in CI. (ruff already covers the whole tree through `ruff.toml` plus kim_pipeline's own `[tool.ruff.lint]`; what was missing was enforcement and a rule set beyond E4/E7/E9/F.)
**ruff:** `ruff.toml` and `kim_pipeline/pyproject.toml` (the nearest config wins, they must stay equal) now select the default set plus a second tier of correctness/security rules that all had ZERO findings
across the tree: bugbear real-bug patterns (B006, B010, B012, B014, B015, B019, B020, B024-B035), PLE, PLW0602, PLR1704, S301/S302/S307, S501/S506, S602/S604/S605, S701, RUF006, SIM101, T10, W605, A001, PGH004.
Not adopted, measured: B904 (189), B008 (177), B017 (18, would touch test assertions), B023 (42), S608 (106), C4 (220), E501, INP001 (126). One per-file ignore added with its reason:
`scripts/migration_rehearsal/rehearsal.py` S602 (a deliberate operator-supplied `--restart-cmd` shell line, another worker's new file). Fixed trivially: kim `test_ancestry_stage.py` (unused `import math`,
unused `eur_prob` assignment; 27 tests pass). `ruff format` was NOT run on any file I did not create (I formatted only my 7 new files). CI: new `ruff` job (ruff pinned `0.16.1`, the pre-commit version;
`ruff check --no-cache --output-format=github .`) plus a canary step proving a mutable-default finding is still reported. Final state: `F_ci_venv/bin/ruff check --no-cache .` -> All checks passed.
**mypy:** `mypy.ini` (strict, 14 files) untouched. New `mypy-wide.ini`: non-strict (`check_untyped_defs`, `no_implicit_optional`, pydantic plugin) over 181 modules that report zero findings
(clinical incl. all `*_endpoints.py`, `migrate.py`, `tenancy.py`; geper/api incl. `submission_store.py`; `geper/review/signoff.py`; the geper/pipeline providers). 70 modules with findings are NOT listed and are named in the
file header (backlog, not exemption), the largest being `clinical/data_access.py` (28 findings; a shared hot file, I did not touch it), `geper/pipeline/orchestrator.py`, the report/ modules, `geper/api/submission_worker.py` (1).
`no_site_packages = True` makes the result independent of which third-party packages are installed (with fastapi/psycopg on the path 42 extra errors appear; without it a developer machine and CI disagree).
Verified clean three ways: CI-pinned mypy 2.3.0 in the CI-faithful venv, system mypy 2.3.1 on 3.13, and 2.3.0 pointed at a rich environment via `--python-executable`. One real typing fix to make this hold:
`geper/pipeline/provenance.py::write_dataset_provenance_sidecar` took `Optional[Dict[str, str]]` for `response_headers` and was called with `requests`' `CaseInsensitiveDict`; the function only reads it, so it is now
`Optional[Mapping[str, str]]` (strict `mypy.ini` still clean; `tests/test_provenance.py`, `test_mypy_canary.py` pass). CI: two steps added to the existing mypy job (wide run + a canary step proving the wide config still reports a deliberate type error).
kim_pipeline cannot be added to the same mypy run (its top-level `pipeline` package collides with `geper/pipeline`, see CONTRIBUTING.md); it needs its own invocation: not done.
**Tests added (`shared/tests/test_static_analysis_config.py`, 10):** both ruff configs select the same rules; the second tier is present; ruff reports B006 under the repo config; the whole repo is clean under its own ruff
config; every file in `mypy-wide.ini` exists and the scope is wide (>= 150, includes endpoints/migrate/signoff/submission_store); the strict scope is unchanged (strict, 14 files); the wide config reports a deliberate error;
the wide scope is clean; the workflow contains the ruff job and the wide-mypy step. The tool-dependent ones skip with a stated reason where the tool is not installed (the shared CI job does not install them; the ruff/mypy jobs run the same commands).
**Negative controls:** (a) the ruff and mypy canary shell steps were run exactly as written in the workflow: both report the deliberate violation (exit non-zero); (b) in the test file the "wide config reports a deliberate error" test goes through the same command.
**Not done:** coverage measurement (register mentions it; no tool added); gitleaks CI (another worker added a `secret-scan` job meanwhile); mypy over `data_access.py`/kim_pipeline; a pre-commit hook for the wide scope.
**Lead, at the end:** the lists are measured at one moment in a tree other workers are editing. Re-run `ruff check --no-cache .` and `mypy --config-file=mypy.ini` and `mypy --config-file=mypy-wide.ini` (all three must say clean); if a listed module now reports a finding, fix it or drop it from the list.
(At my last check all three were clean. During the session four new closure test files from another worker failed F811/F541, and `test_job08_bounded_capture.py` had an unused import; all were fixed by their owners before my last check.)

#### TST-N10: worker-to-engine document contract in CI

**Confirmed:** the offline half (`test_stab_engine_document_contract.py`, 8 tests) already existed and checks the real writer against the validator and the stand-in's shape; what no CI-run test did was push a REAL-writer document through the worker's
subprocess path, real validation and the real PostgreSQL link and assert what the opt-in `test_processing_real_engine.py` asserts.
**Change:** `geper/api/tests/standin_engine.py` gains modes `real_writer` and `real_writer_checkpoint`: the stand-in imports `report/json_builder.py::JSONResultBuilder` (the writer the orchestrator uses for `geper_results.json`)
and writes the document with `builder.write(...)` instead of its own dict (checkpoint mode leaves `run_complete` unset, i.e. a run that died part-way). New `geper/api/tests/test_stab_engine_real_writer_handoff.py` (3 tests):
(1) a real-writer document becomes a draft report linked to the right sample and order: `done.status == "complete"`, stored `run_document` passes `validate_engine_output == []`, `run_complete is True`, `variant_count == len(variants) >= 1`,
draft/unreviewed, `code_version` recorded, one row in each of the four clinical tables, `attempt.json` written, and the document carries no stand-in-only key; (2) the real writer's mid-run checkpoint is refused (`failed`, nothing recorded);
(3) every key the stand-in's `success` mode writes is also written by the real writer (the two test documents cannot drift). These are the same assertions as the opt-in test, minus the science.
**Run:** `cd geper && $PY -m pytest -c pytest.ini -p no:cacheprovider -q api/tests/test_stab_engine_real_writer_handoff.py` -> 3 passed (needs PostgreSQL; the geper CI job has it).
**Negative controls:** (A) `real_writer` mode no longer sets `run_complete` -> test 1 fails ("output failed validation (run_incomplete)"); (B) `real_writer` mode secretly using the stand-in's own dict -> tests fail (`KeyError: 'code_version'` / the checkpoint is no longer refused). Both restored, `cmp` identical.
**Remains (external, unchanged):** running the REAL `geper/main.py` end to end (network, Python 3.11-3.12, minutes) is still only the opt-in test; this closes the CI-visible document contract, not the whole engine.

#### TST-N05: FASTQ to VCF tests skipped on every CI run

**Confirmed locally:** with no aligner/caller on PATH the five gated modules skip 26 tests (`test_pipeline_alignment` 10, of which 3 need minimap2; `test_pipeline_variant_calling` 5; `test_reference_cache` 8; `test_blast_stage` 2; `test_pipeline_orchestration` 1).
**What ships (read from the Dockerfile):** bwa `0.7.17-7+b2` pinned in the runtime apt line; freebayes compiled from source `v1.3.10` in a builder stage (Debian's packaging is called unreliable there); minimap2 and ncbi-blast+ were REMOVED from the image on 2026-09-11 on the human's ruling.
**Change (`.github/workflows/pytest.yml`, kim_pipeline-tests job):** new step "Install the aligner and caller..." installs `bwa` at the version read from the Dockerfile's pinned line (one declaration, as for htslib), plus Debian bookworm `freebayes` (1.3.6-2) and `minimap2` (2.24), checks the bwa version and that the shipped htslib pins did not move, prints versions;
the pytest step gets `KIM_REQUIRE_TOOLS: bwa,minimap2,freebayes,samtools,bcftools,tabix`. Comments in the step say plainly: freebayes here is NOT the shipped 1.3.10 build; minimap2 is not shipped (installed to exercise `minimap2_runner.py`, which still ships); ncbi-blast+ is deliberately not installed.
**Skip conditions checked and corrected:** `test_pipeline_variant_calling.py` and `test_pipeline_orchestration.py` gated on `shutil.which("bwa")` while `test_pipeline_alignment.py` / `test_reference_cache.py` use `bwa_runner.is_available()` (bwa OR bwa-mem2): a bwa-mem2-only machine skipped two of them for no reason.
Both now use the runner's own probe (two import lines + two gate lines edited; no assertion touched). New `kim_pipeline/tests/test_toolchain_skip_conditions.py` (10 tests): every `is_available()` gate follows PATH in both directions (throw-away executables), bwa-mem2 alone satisfies the bwa gate,
the four gated modules use the runners' probes, a tool named in `KIM_REQUIRE_TOOLS` that is not on PATH FAILS, and the workflow itself sets `KIM_REQUIRE_TOOLS` including bwa/freebayes/samtools/bcftools.
**Local verification with the real binaries (not installed system-wide):** the exact Debian bookworm packages (`bwa_0.7.17-7+b2`, `freebayes_1.3.6-2`, `minimap2_2.24+dfsg-3+b1` and their libraries) downloaded from deb.debian.org and unpacked under `closure/../aptdl/root`, put on PATH through wrapper scripts:
`cd kim_pipeline && PATH=$A/wrap:$PATH KIM_REQUIRE_TOOLS=bwa,minimap2,freebayes,samtools,bcftools,tabix $PY -m pytest -p no:cacheprovider -q -rs tests/` -> **1387 passed, 3 skipped** (2 blastn, 1 `build` package not installed); without the tools: 1363 passed, 27 skipped (same 1390 tests).
Without the tools and with `KIM_REQUIRE_TOOLS` set, `test_every_tool_ci_requires_is_on_path` fails naming `['bwa', 'minimap2', 'freebayes']` (the guard works). The local samtools/bcftools are 1.19, not the shipped 1.16.
**NOT verified:** a GitHub Actions run of the install step (package names/versions are confirmed against the bookworm `Packages` index and installed by hand, not by apt in that image; freebayes pulls `python3` from Debian, which does not change `python` on PATH).
**Accepted skips that remain, to be counted in the CI log (`-rs`):** `test_blast_stage.py` x2 (needs `blastn`; ncbi-blast+ is out of the image, licence exposure with counsel), `test_offline_mode_and_vep_wiring.py:393` (`build` package absent).
**Decision for the lead (not taken):** whether CI should compile freebayes v1.3.10 (what ships) instead of using Debian's 1.3.6; whether minimap2 belongs in CI at all given the ruling.

---------------------------------------------------------------------------------------------------------------------------------------------

#### Files changed or added (mine)

New: `shared/pytest_per_test_timeout.py`, `shared/tests/test_per_test_timeout.py`, `shared/tests/test_static_analysis_config.py`, `bridge/tests/conftest.py`, `mypy-wide.ini`,
`kim_pipeline/tests/test_toolchain_skip_conditions.py`, `geper/api/tests/test_stab_engine_real_writer_handoff.py`, `geper/tests/test_ci_command_keeps_optin_tests_out.py`.
Edited (small, unique replacements): `.github/workflows/pytest.yml` (mypy job: 2 steps; new `ruff` job placed before the geper job; geper job: env switches, test-only install step, `-c pytest.ini`; kim job: install step + `KIM_REQUIRE_TOOLS`),
`ruff.toml`, `kim_pipeline/pyproject.toml`, `CONTRIBUTING.md` (appended section), `geper/conftest.py`, `clinical/tests/conftest.py`, `kim_pipeline/tests/conftest.py`, `shared/tests/conftest.py`,
`geper/api/tests/standin_engine.py` (2 modes + pid file), `geper/api/tests/test_processing_handoff.py`, `geper/api/tests/test_processing_services.py`, `geper/tests/test_gnomad_cache.py`, `geper/tests/test_clingen_cache.py`,
`clinical/tests/test_w175_concurrent_approval.py`, `kim_pipeline/tests/test_ancestry_stage.py`, `kim_pipeline/tests/test_pipeline_variant_calling.py`, `kim_pipeline/tests/test_pipeline_orchestration.py`, `geper/pipeline/provenance.py` (one annotation).

#### Honest notes

* I ran a clinical test run and a geper/api run against the same database at the same moment; they drop each other's schema. That geper run (60 failed / 39 errors) was discarded; every number above comes from runs on a database nothing else was using
  (`agent_db` for geper/api, `agent_db2` for clinical). The same files then passed.
* While I ran full-suite comparisons other workers were editing sign-off and worker code in the same tree; every failure outside my files that I saw (`test_submission_worker` FakeClinical `job_key`, `test_report_revision_status`, the signoff files) was either gone on re-run or identical with the switches OFF.
  The only constant failures are the 17 protected-baseline errors in `tests/test_c3_grch37_full_engine.py`.
* Workflow edits were made with whole-file read-modify-write in a single short Python call right after re-reading the file (no other editor's changes were lost; E's new jobs `deployment-files`, `dependency-audit`, `secret-scan` were present after my edits). One negative control temporarily modified the workflow for about 4 seconds and restored it from a byte copy; I did not repeat that.
* The clinical suite was not run in full (27 minutes; the lead's final regression). My changes touching clinical are the conftest hook and the w175 test; sampled clinical runs are above.


---

# Appendix G: Patient portal: withdrawn reports (DATA-16, RPT-19; founder decision 2026-11-28)

# Worker G: DATA-16 and RPT-19 (patient portal and withdrawn/retracted reports)

Founder decisions implemented as the DEFAULT (final, not re-litigated): a retracted report is removed from patient access at once, the patient is shown
a clear withdrawal notice instead, internal history is preserved and never altered. Scratch cluster 54362 only. No staging, commit, push, branch change,
no migration. The eight protected C3 files were not touched.

| ID | Classification |
|---|---|
| DATA-16 | FIXED AND VERIFIED |
| RPT-19 | FIXED AND VERIFIED (the notice WORDING is mine; it has not been reviewed by Clinical/Legal, see "What remains") |

#### 1. What "retracted" means in this schema (measured before anything was changed)

* The retraction machinery is `DataAccess.retract_report` (Approver gate, ruling E1: only an `approved` or `released` report). It INSERTs exactly one row in
  `report_retractions` (unique per report, ruling E5, migration 0012; append-only, `clinical_app` has no UPDATE/DELETE), plus `retraction_notifications`
  debts (one per consumer that already received the report) and a `retraction_review_events` row. It does NOT touch the `reports` row: state, approver,
  `content_hash` stay as signed, so `verify_report_integrity` still passes. There is no "retracted" column or state on `reports`.
* `reports.tombstoned_at` is a different thing: retention (`clinical/retention.py`, ruling D4) stamps it, and cascade-tombstones the report's
  `release_events`, `report_retractions` etc. with it. A tombstone is NOT a retraction, but a tombstoned report/interpretation/VCF/portal release is not something a patient may be given either.
* Signals the portal now treats as "withdrawn" (any one is enough; computed at READ time; nothing is written):
  1. a `report_retractions` row for the report (counted even if that row has itself been tombstoned by retention: a purged retraction is still a retraction);
  2. `reports.tombstoned_at`;  3. its interpretation's `tombstoned_at`;  4. its VCF's `tombstoned_at`;
  5. no LIVE `patient_portal` release event left (every portal `release_events` row tombstoned).
* Withdrawal date: the retraction's `retracted_at`, else the earliest tombstone timestamp among the signals, else the first portal release (so a withdrawn report always has a date).
* Surface census (grep + AST test): the only modules serving a patient session are `portal_endpoints.py` and `genome_endpoints.py` (plus `credential_endpoints.py` `/portal/password`, a credential route that returns no report).
  Routes that can emit report-derived data: `GET /portal/me/reports`, `GET /portal/me/reports/{id}`, `GET /portal/me/trends`, `GET /portal/me/tests` (order `report` stage), `GET /portal/me/genome/chromosomes[/{name}]` (flag-mounted).
  There is NO patient route that serves a PDF/JSON/final artefact: the artefact routes (`/review/reports/{id}/final-report/{kind}`, `.../final-report-record`) are staff routes and the tests show a patient cookie is refused on them before and after withdrawal.
  So "download" and "previously issued artefact link" reduce to: the bookmarked `/portal/me/reports/{id}` URL (covered) and the staff artefact routes (refused for a patient).

#### 2. Design (and which switch was removed)

* The OFF-by-default switch `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS`, `portal_hides_tombstoned_reports()`, `_PortalReleasedReportsSql`, `_PORTAL_TOMBSTONE_PREDICATE` are REMOVED (not made unconditional). Setting the env var does nothing now (tested for values unset/""/0/off/no/1/true/on).
* `clinical/data_access.py`
  * new `_PORTAL_REPORT_WITHDRAWN_SQL` (the boolean) and `_PORTAL_REPORT_WITHDRAWN_AT_SQL` (the date projection), one text, one place;
  * the shared statement `_MY_RELEASED_REPORTS_SQL` is a plain string again with ONE new column `withdrawn_at` (r[8], NULL for a report that stands). It is a PROJECTION: which rows come back is still decided by release alone (same single statement, same patient/org anchor, same 5 occurrences of the name, same caller count, no extra statement);
  * `list_my_released_reports`: a withdrawn report becomes a bare notice item `{status:"withdrawn", report_id, released_at, withdrawn_at}` (no `order_id`); everything else unchanged;
  * `get_my_released_report`: a withdrawn own report returns the same bare item; every other miss is still the one `NotFoundError`;
  * `list_my_report_trend`: a withdrawn report is not a point; the edge to a withdrawn original is dropped (`amends_report_id` -> None), `superseded_by_report_id` can never name it;
  * `list_my_genome_analyses`: filters on `withdrawn_at` (was `is_retracted` only, so tombstones were not covered);
  * `list_my_test_orders`: the order `report` stage no longer counts a withdrawn report as released (otherwise the patient is told "report completed" for a withdrawn report);
  * `_audit_portal_withdrawn_reads` (private helper): one `audit_log` row per withdrawn report presented: action `portal_withdrawn_report_read`, resource_type `report`, resource_id = report id, outcome `denied` (content was not served), org_id = the patient's org, user_id NULL, `details = {surface: list|detail, patient_id}` ONLY;
  * module-level `PORTAL_REPORT_WITHDRAWN = "withdrawn"` and `portal_report_is_withdrawn(item)` (module level, not a DataAccess method, because `test_identity` requires every public DataAccess method to carry `@auditable`).
* `clinical/portal_endpoints.py`
  * `PORTAL_REPORT_WITHDRAWN_NOTICE` (ONE fixed text, not built from anything in the report): "This report has been withdrawn by the laboratory and is no longer valid. Please do not rely on it. Contact the laboratory or your clinician for more information.";
  * `PortalWithdrawnReportItem` model: exactly `status`, `report_id`, `released_at`, `withdrawn_at`, `notice` (no order id, no `is_retracted`, no hash/approver/reason/replacement);
  * API shape (follows the repo's existing conventions: the portal already answers its own report with a body and everything else with the one anonymous refusal): list returns the item in place of the report (`List[Union[PortalReportItem, PortalWithdrawnReportItem]]`); the single read returns **410 Gone with the same item**; the cached/bookmarked URL, a typed id and an upper-case id all answer the same 410. Reports that stand: byte-identical shape to before (`report_id, order_id, released_at, is_retracted:false`; no status field added).
  * OpenAPI: 410 documented with the item schema (checked by generating the spec).
* Trend and genome list OMIT a withdrawn report (they are derived series with no notice slot; the notice lives on list/detail). Judgement call, stated so it can be overruled.
* A retention-tombstoned (purged) report shows the same withdrawal notice. The brief asked for every signal; the only non-content statement the schema supports is "withdrawn". If Legal wants different wording for "purged by retention" that is a text change only.

#### 3. DATA-16 (access removal, preservation, isolation): FIXED AND VERIFIED

Tests (new file `clinical/tests/test_closure_data16_rpt19_withdrawn_reports.py`, 34 tests incl. parametrisations, classes prefixed `TestData16...`):
* `TestData16TheTimelineReleasedThenRetractedThenGone`: released and visible on list/detail/trend/order stage/genome -> retract through the real verb -> SAME cookie, NEXT request: list item withdrawn, bookmarked link 410, trend without it, stage not_started, genome without it, `/portal/me` still 200, the other report unchanged; typed/upper-case id; DAO level.
* `TestData16EveryRecordedSignalWithdraws` (5 params: retraction, report/interpretation/VCF tombstone, portal-release tombstone): each withdraws on list/detail/trend/stage, withdrawal date asserted, neighbour untouched.
* `TestData16NoPortalRouteCanEmitAWithdrawnReportOrAnArtefact`: AST census of patient-session routes; staff artefact routes refuse a patient cookie (3 kinds x patient/staff cookie slot, standing and withdrawn); genome HTTP routes (the router is mounted into a throwaway app because the flag is import-time) exclude the withdrawn report and refuse an unauthenticated caller.
* `TestData16IsolationAndUnauthorisedAccessBeforeAndAfter` (before AND after withdrawal): no cookie, staff cookie in either slot, another patient of the same org, another organisation's patient with the SAME e-mail all receive exactly what an invented id receives (byte-identical (status, body)); a withdrawal in org A leaves org B's answers byte-identical; DAO refuses a staff session on all 5 portal readers before/after.
* `TestData16HistoryIsPreservedAndNeverAltered`: row-by-row text snapshot of reports, interpretations, vcfs, release_events, report_retractions, retraction_notifications, amendments, reviewer_claims identical before/after every patient access (incl. refused ones); audit_log only grows (old rows byte-identical); content_hash unchanged; `verify_report_integrity` True after retraction and after patient access; staff `get_report` unchanged except `is_retracted`; staff still read the run document with the findings; spy proves the patient read path issues no UPDATE/DELETE and only `INSERT INTO audit_log`; AST proves the portal methods contain no UPDATE/DELETE text; retraction row and notification debts untouched.
* `TestData16WithdrawnAccessIsAudited`: no row for a standing report; exact row content for detail x2 + list; no clinical content/reason/hash in rows; probes by other patient/tenant/anonymous write NO withdrawal row; rows filed under the patient's own org; staff Auditor reads them via `read_audit`.
* `TestData16AValidReplacementStaysVisible`: the amended replacement (not retracted) stays fully visible (list item, detail 200, trend point with no edge to the withdrawn original, genome, order stage "completed"); the notice does not name it; a retracted amendment leaves the original standing and unlinked.
* `TestBoundTenancyHttpOnTheProductionDefault` (`@pytest.mark.bound_tenancy`, real `clinical_web`/`clinical_auth` roles, 256-bit token cookie, app on the default mode, no shared DSN): same-session withdrawal, 410, audit rows written by `clinical_web` under the bound tenant, same-address patient in the other org gets the invented-id refusal, anonymous and garbage token refused; history snapshots identical, integrity verified.
* `clinical/tests/test_closure_data16_rpt19_portal_tombstone.py` (rewritten, 16 tests): the tombstone signals at the data layer, no switch (8 values of the retired env var change nothing, symbols gone), shared statement is one plain text deciding no row by withdrawal, interpretation/VCF/portal-release signals on their own, a live re-release after a tombstoned one keeps the report standing, other patient untouched, cross-tenant same e-mail both directions, no document read and patient/org bound.

#### 4. RPT-19 (what the patient is shown): FIXED AND VERIFIED

Tests (same file, classes `TestRpt19...`):
* the notice text says withdrawn / no longer valid / laboratory / clinician and equals the constant; `released_at` equals the first portal release, `withdrawn_at` equals `report_retractions.retracted_at`;
* full-serialised-response scan (list, detail, trend, order list, patient record, DAO item) for distinctive fixture values (gene, HGVS, ACMG classification, interpretation text, model version, retraction reason) AND the report's interpretation id, vcf id, content hash, approver id and e-mail, creator, sample id, replacement id, plus the words retracted_by/retracted_at/retracted_from_state/replacement/reason/approver/content_hash: none present; positive control that the values exist in the staff-visible internal record; withdrawn item key set is exactly the five;
* notice identical for two reports retracted for different reasons; a report that stands keeps exactly its old four-key shape; a patient never sees another patient's withdrawal notice.

#### 5. Existing tests changed (each pinned the state BEFORE the founder decided; none weakened, each re-authored with a comment in the file)

| File / test | Was | Now / why |
|---|---|---|
| `test_w135_patient_report_access.py::TestTheRetractionQuestionAsItStandsAtThisSHA::test_the_only_thing_that_hides_a_report_from_its_owner_is_release_state` | `"tombston" not in shared` on the whole statement | same property asserted where it still matters: neither word in FROM/JOIN/WHERE (rows chosen by release alone); positive `AS withdrawn_at` in the projection |
| same file `test_a_tombstoned_report_still_appears_and_that_is_an_open_ruling` (W135-C4) | tombstoned report still listed as a report (recorded the open ruling) | renamed `test_a_tombstoned_report_is_shown_as_withdrawn_and_no_longer_as_a_report` |
| same file `TestTheRetractedReportIsShownAndFlagged` rows B, C, D, F | retracted report listed with `is_retracted: true`, single read 200 (w148 decision 1) | withdrawn notice item, 410, no `order_id`, leak scan positive half is the withdrawal status. Rows A (flag false for a standing report) and E (unreleased unreachable) untouched. Class docstring explains. |
| `test_w136_trends_retraction.py::TestTheRetractionVerdict::test_the_only_thing_that_keeps_a_report_out_of_the_series_is_release` | no removing construct in the trend method may exist, no "tombston" in statement | SQL half as in w135; Python half now REQUIRES exactly the one removal `r[8] is None` and still bans any other removing construct that names retraction |
| same file `test_a_tombstoned_report_still_appears_in_the_series_and_that_is_an_open_ruling` (W136-C4) | tombstoned point stays | renamed `test_a_tombstoned_report_is_no_longer_a_point_of_the_series` |
| same file `TestTheRetractedTrendPointIsShownAndFlagged` rows B-F | retracted point remains, flagged | point absent, neighbour stays, amendment edge to the withdrawn original dropped; positive twins moved to the report list; ordering row now first/third. Row A untouched. |
| `test_w156_retraction_reachability.py::TestThePatientSurfacesHoldAfterTheVerbExists` (4 rows) | four keys + `is_retracted:true`, single 200 | notice keys, 410 = same item, needles unchanged and still absent from every body; other-org row compares status; "still findable by id" row expects 410 |
| `test_consent_characterization.py::...test_after_retraction_the_portal_still_shows_the_report_flagged` | `is_retracted is True` | renamed `..._shows_the_withdrawal_notice_not_the_report` |
| `test_closure_data16_rpt19_portal_tombstone.py` (8 tests, last sprint's OFF-by-default capability) | switch off = unchanged, switch on = hidden | rewritten to the decided default, no switch (16 tests) |
| `test_patient_identity.py` | comment only | the guard text about the removed wrapper updated; the guard itself unchanged |

#### 6. Negative controls (break, see failures, restore; every restore verified)

Runner `scratchpad/closure/g_mut.py` applies ONE targeted string mutation, runs the two new files (50 tests), restores the exact text. Output `G_mutations.txt`. Before/after SHA compared; `data_access.py` and `portal_endpoints.py` were `cmp`-identical to the pre-mutation copies afterwards (M12/M13/M17 printed "also changed by someone else": see the note at the end; the diff contained only another worker's own mutation, none of mine).

| Mutation | Failed tests (of 50) |
|---|---|
| M01 retraction signal removed | 15 |
| M02 report tombstone signal removed | 1 |
| M03 interpretation tombstone signal removed | 2 |
| M04 VCF tombstone signal removed | 2 |
| M05 portal-release-tombstone signal removed | 3 |
| M06 retraction check not bound to the report (patient axis: any retraction in the org withdraws all) | 8 |
| M07 list reader returns the full report for a withdrawn one | 25 |
| M08 detail reader returns the report | 22 |
| M09 trend keeps withdrawn points | 19 |
| M10 genome list keeps withdrawn reports | 13 |
| M11 order stage counts a withdrawn report as released | 7 |
| M12 withdrawn access not audited | 4 |
| M13 amendment edge names the withdrawn original | 1 |
| M14 notice no longer says "no longer valid" | 1 |
| M15 withdrawn item gains an extra field (leak control) | 3 |
| M16 detail route answers 200 instead of 410 | 10 |
| M17 patient access UPDATEs the signed report (history altered) | 37 |

Also, earlier in the work (before the rewrite), the pre-existing pin rows failed against the new code exactly where expected (25 failures in the first run), which is how the list in section 5 was found.
Not covered by a mutation, honestly: dropping `rw.org_id = rep.org_id` from the retraction check cannot be shown to fail, because two organisations cannot hold the same report id in practice (the same limit w135 states for its own org-bound derivation); the cross-tenant rows are behavioural and the clause is belt and braces.

#### 7. Commands and results

Environment: `runG.sh` = the brief's command with port 54362 (`scratchpad/closure/runG.sh`).
* New and rewritten files: `clinical/tests/test_closure_data16_rpt19_withdrawn_reports.py` + `test_closure_data16_rpt19_portal_tombstone.py` + `test_identity.py`: 82 passed.
* Final portal/retraction/identity sweep, 50 files (`ls clinical/tests/test_*.py | grep -E "tombstone|portal|patient|w13[2-9]|w122|w12[0-1]|w15[67]|w16[89]|w174|w176|genome|consent_char|stab_open|stab_data11_app|stab_data16|closure_data16|test_identity|e10_retraction|retention|decorator|audit|w147"`, minus bootstrap and w165): **1581 passed, 0 failed** (9m41s), file `G_sweep2.txt`. (An earlier run of the same set, before I moved `portal_report_is_withdrawn` out of the DataAccess class, had 14 failures: 1 was mine, `test_identity::test_every_public_method_has_auditable_decorator`, fixed; the other 13 were route-census/MFA tests broken by another worker's in-flight auth changes, and they pass in the final run.)
* Baseline before any change: the 11 portal files, 353 passed.
* `ruff check clinical/` clean; `ruff format --check` clean on my two new test files and `portal_endpoints.py` (`data_access.py` is not ruff-formatted repo-wide because of other workers' edits; I formatted nothing in it). `mypy --config-file=mypy.ini`: Success, no issues found in 14 source files. OpenAPI generation checked (410 and the union schema present).

#### 8. What remains / caveats

* The notice wording is a draft by me, in one constant (`PORTAL_REPORT_WITHDRAWN_NOTICE`). It has not been reviewed by Clinical/Legal; changing the text is a one-line change and the tests assert only the key phrases (withdrawn, no longer valid, laboratory, clinician). Not a blocker to the decision being implemented; the claim "approved wording" is NOT made.
* A retention-purged report shows the same "withdrawn" notice (see section 2).
* Trend and genome omit rather than mark a withdrawn report (see section 2). The register/decision documents still describe the old OFF-by-default switch and the w148 "shown and flagged" ruling (register DATA-16, RPT-19; `GEPER_DECISION_RECONCILIATION.md` row 235; `docs/review/CLOSURE_SPRINT_2026-11-29.md` appendix B). I did not edit them, per the brief: the lead should mark both FIXED AND VERIFIED and note that the w148 patient flag ruling is superseded for withdrawn reports. The `is_retracted` field remains on reports that stand (always false there) for response-shape stability; the staff `is_retracted` on `get_report` is unchanged.
* `release_report` has no automatic notification to the patient that a report was withdrawn (no transport exists in the platform, ruling E6): the patient learns it on their next portal visit. Out of scope here.
* No external verification is needed for the behaviour claimed. Not run here: a CI run, a Docker build, a real browser, the full 27-minute clinical suite (the lead runs it).
* Observation for the lead, not mine: while my negative controls were running I saw another worker's temporary mutation in `clinical/data_access.py` (`if False:` in place of `if totp_secret is not None:` near the staff-enrolment code, ~line 4388). It was gone by the time of my final sweep (no `^        if False:` in the file).

#### 9. Files touched by me

Code: `clinical/data_access.py` (small unique replacements: constants, projection, 4 readers, order-stage count, audit helper, prose), `clinical/portal_endpoints.py`.
Tests: new `clinical/tests/test_closure_data16_rpt19_withdrawn_reports.py`; rewritten `clinical/tests/test_closure_data16_rpt19_portal_tombstone.py`; edited `test_w135_patient_report_access.py`, `test_w136_trends_retraction.py`, `test_w156_retraction_reachability.py`, `test_consent_characterization.py`, `test_patient_identity.py` (comment). No migration, no schema change, no change to retraction rules or ACMG/AMP logic.


---

# Appendix H: Mandatory second factor (AUTH-15; founder decision 2026-11-28)

# Lead results: AUTH-15 mandatory second factor (founder decision of 2026-11-28)

Scratch PostgreSQL only; nothing staged or committed; no clinical policy change. Design, the exact behaviour, and the limits are in the AUTH-15 register entry and in `docs/CLINICAL_DEPLOYMENT.md` ("Mandatory second factor").

#### Inspection before changing anything
* Existing: an OFF-by-default role switch `CLINICAL_REQUIRE_MFA_ROLES` (Administrator/Approver, enforced at the gated action only), an Administrator-initiated `enrol_totp` that returned the secret to the Administrator and activated at once, TOTP verified at login only when a secret existed (so an account without one logged in with a password alone), backup codes, replay guard.
* No written D-09 recovery or two-custodian requirement exists in the repository (the register only names D-09 "MFA policy and key custody"). The recovery design (two different Administrators; key held by two custodians as an operating procedure) is therefore this sprint's reading of the instruction and is flagged for the founder to confirm.

#### What changed (files)
* `clinical/data_access.py`: the policy constant `_STAFF_MFA_MANDATORY = True` and `staff_mfa_mandatory()` (no environment variable; the old switch and `mfa_required_roles()` removed); `login` refuses an unenrolled account after the password check with `SecondFactorEnrolmentRequiredError` (an `AuthenticationError`, audited as `login_failed` reason `second_factor_enrolment_required`); `session_valid` (legacy and bound) refuses a session whose staff account has no factor (`_require_enrolled_staff`, no grace period); `_enforce_second_factor` now applies to every role and exempts system accounts; `enrol_totp` refuses enrolling another person's factor; new `begin_second_factor_enrolment`, `complete_second_factor_enrolment`, `issue_mfa_enrolment_code`, `request_mfa_recovery`, `approve_mfa_recovery`; `provision_organisation(enrolment_code=...)`.
* `clinical/auth_endpoints.py`: `POST /auth/enrol-second-factor/begin` and `/complete`; login answers 403 `second_factor_enrolment_required` (no cookie).
* `clinical/credential_endpoints.py`: `POST /admin/users/{id}/mfa-enrolment-code`, `/mfa-recovery/request`, `/mfa-recovery/approve`.
* `clinical/provision.py`: generates and prints (stderr, once) the first Administrator's enrolment code.
* `clinical/migrations/0022_...sql`, its rollback and `clinical/schema.sql` block: four authenticator-only columns on `users` (enrolment code hash and expiry, recovery requester and time), invisible to web and worker (MIGRATION-ASSERTs added). Migration 0022 is still unapplied anywhere (checksum changed again).
* `clinical/tests/conftest.py`: `_staff_mfa_is_off_unless_asked`, the single place the older suite pins the policy off (as the D-07 gate); marker `mandatory_mfa`.
* Docs: `docs/CLINICAL_DEPLOYMENT.md` (first administrator, key custody, mandatory second factor).

#### Tests
* New `clinical/tests/test_closure_auth15_mandatory_mfa.py`, 66 tests: no switch (default True, no environment read, the pin lives only in conftest, deployment files carry no switch); every human staff role (7) refused at login, with an existing session, and at the gate; the system principal exempt; no oracle for anyone without the password; secure enrolment end to end; code single use and expiring and stored only hashed; wrong, missing, oversize codes and lockout; wrong authenticator code leaves the account unenrolled; forged, tampered, expired, replayed and cross-account tickets; ticket dies when a newer code is issued; an enrolled account cannot be re-enrolled; hand-over password must be replaced; Administrator cannot enrol another's factor; first Administrator via provisioning code; two-custodian recovery (what it voids, one person cannot do both halves, not for self, expiry, one request one approval, cross-organisation, restart of the clock); backup codes single use; HTTP routes and cookies; bound tenancy with real `clinical_auth` / `clinical_web` roles (database mint, privilege denial of the new columns, session ending through the authenticator's function).
* Negative controls (`$S/mutations_auth15.py`, file restored after each): 15 mutations, 15 caught after one test was strengthened (session ending was previously hidden by the unenrolled-session refusal); one mutation (dropping the account field of the ticket) is not caught because the ticket is also bound to the account's own code hash: redundant defence, kept.
* Existing tests re-authored because they pinned the undecided state or a census: `test_stab_auth15_second_factor_switch.py` (the switch classes removed WITH the switch; session-ending half kept), route censuses (w132 declared list +5, w157 93 routes, w155 two more unauthenticated routes, idn08 handler count 82, w139 route and failure-reason census 9/79, auth14 structure pins, cutover wiring pins, w153 parameter list, secret-column list, 0014-0017 row digest ignoring the added columns), `test_dbp31_transaction_guard` (earlier).

## 10. Superseded by the verification sprint

The final release verification sprint (`docs/review/FINAL_VERIFICATION_REPORT.md`) re-examined the 21 FIXED BUT NOT VERIFIED entries above. Where this document says FIXED BUT NOT VERIFIED for one of them, the register entry and the verification report carry the newer classification and evidence.

## 11. Superseded by the B1-B12 closure mission

See `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` for the current classification of every item mentioned above.
