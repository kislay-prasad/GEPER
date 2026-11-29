# GEPER: final migration readiness sprint, consolidated report (migrations 0012 and 0013)

Repository `/home/user/GEPER`, branch `c3-ps1-assembly-identity`, HEAD `903cade77dd67eace49a7312b5221d84c4715025`. **Nothing is staged, committed, pushed or merged**; no CI was triggered; no production or hospital database was touched; all data is synthetic; no invalid record was repaired. Status labels: IMPLEMENTED AND VERIFIED / IMPLEMENTED BUT NOT FULLY VERIFIED / NOT IMPLEMENTED / BLOCKED BY ENVIRONMENT / AWAITING INDEPENDENT REVIEW / AWAITING HOSPITAL APPROVAL.

**Bottom line (section J): NO-GO today for sending the hospital authorisation request; the author's engineering gaps that could be closed here are closed, and what is left is mostly other people's sign-offs and three environments that were not available. It turns to GO the moment an independent reviewer records APPROVE and the operations owner ratifies the acceptance criteria and window.**

A correction to an earlier statement: previous reports said "no Docker daemon was available". The daemon binary was installed but not running; started with a scratch data root it worked, and Compose was validated for real (section E).

---

## A. Issues resolved in this sprint

| # | Finding | Evidence | Status |
|---|---|---|---|
| A1 | **Authenticated requests queued behind the migration's waiting lock request on `sessions`.** Measured with a transaction holding one session row: the slowest authenticated request in flight during the migration took **5.05 s** (the whole 5 s wait). Fix: 0013 requests the `sessions` lock `NOWAIT` and polls every 20 ms for up to the runner's lock timeout, so nothing queues. After the fix: **0.18 s**. | rehearsal scenario `held-sessions`, before/after (`run1_oldlock` vs final); deterministic tests `test_sessions_is_the_last_table...` and `test_a_session_write_that_never_ends...`; negative control: with the old SQL both fail (the new session write waited the full 30 s) | IMPLEMENTED AND VERIFIED (scratch PG 16.15; synthetic) |
| A2 | The first NOWAIT draft counted tries, not time, and gave up after about 10 s instead of 5 s (found by measuring a failed attempt at 9.8 s). Now wall-clock based and bound to the runner's `lock_timeout`, so `--ddl-lock-timeout` is honoured; the exhaustion message no longer states a wrong duration. | rehearsal attempt timings; `ddl_lock_timeout="2s"` test | IMPLEMENTED AND VERIFIED |
| A3 | **Concurrent `bootstrap` runs failed with SQLSTATE XX000 "tuple concurrently updated"** (exit 4; 3 of 24 runs with 8 in parallel). A transaction-scoped advisory lock now serialises role DDL; distinct key from the migration runner's. | `test_rem_bootstrap_concurrency.py` (2 tests); negative control without the lock fails with `UniqueViolation` | IMPLEMENTED AND VERIFIED (PG 17.12; the full suite also ran on 15 and 16) |
| A4 | The pooler harness had no check for six concurrent runners through a pool of ONE; added. | `rem_pooler_harness.py` now 8 checks | IMPLEMENTED AND VERIFIED |
| A5 | Tooling defects found and fixed while building the rehearsal: temp tables not analysed (a plan filled the disk with spill files); stats windows hid requests that were blocked and finished after the migration (now "in flight during the window"); the deadlock control used a race instead of a deterministic transaction and did not fire twice (now it does: the server detected 1 deadlock); a managed-PG probe hung behind a pool of one (now reports NOT APPLICABLE after 8 s); a PgCat check failed because the test dropped a database under the pooler (test artefact, not a product defect). | harness source and logs | IMPLEMENTED AND VERIFIED |
| A6 | 0013 checksum is now `7c05d4e7ce6048b9fe529c83dd4da8be6c70ae1d39fd80e8745731749e22232b`; `schema.sql` stamp updated; docs and the review checklist updated. | section H | IMPLEMENTED AND VERIFIED |

Not changed: any clinical interpretation rule, ACMG/AMP criterion, threshold, transcript policy or classification; amendment HTTP endpoints (no approved contract); any existing-data repair (none exists, none was written).

---

## B. Every test executed (exact commands, results)

Environment variables for the clinical suite: `CLINICAL_TEST_DSN=postgresql://postgres:***@127.0.0.1:PORT/postgres CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=/home/user/GEPER` (a skip counts as a failure).

| Suite | Command (from repo root unless stated) | Server | Result |
|---|---|---|---|
| Clinical, PostgreSQL 16.15 | `python -m pytest -p no:cacheprovider -q -rfE clinical/tests` | native cluster :54340, only the suite's own databases present | 3633 passed, 4080 warnings in 1120.61s (0:18:40) |
| Clinical, PostgreSQL 15.20 | same | container `postgres:15` (Debian) :54315 | 3628 passed, 4080 warnings, 5 errors in 923.99s (0:15:23) |
| Clinical, PostgreSQL 17.12 | same | container `postgres:17-alpine` (musl) :54317 | 3633 passed, 4080 warnings in 1592.41s (0:26:32) |
| `geper/api/tests` | from `geper/`: `python -m pytest -p no:cacheprovider -q -rfE api/tests` | PG 16.15 | 910 passed, 3 skipped, 1 deselected, 1518 warnings in 197.79s (0:03:17) |
| `geper/tests` | from `geper/`: `python -m pytest -p no:cacheprovider -q -rfE tests` | n/a | 57 failed, 4140 passed, 27 skipped, 29 deselected, 1 warning, 17 errors, 2479 subtests passed in 111.40s (0:01:51) (baseline: 57 failed, 17 errors, the same 74 IDs; all need real torch/transformers) |
| mypy | `mypy` (scoped by `mypy.ini`) | n/a | Success: no issues found in 14 source files |
| ruff check | `ruff check --config ruff.toml clinical scripts` | n/a | All checks passed! |
| ruff format | `ruff format --check ...` on every changed or new Python file under `clinical/` and `scripts/` | n/a | 44 files already formatted |
| Scenario matrix, 16 scenarios | `python matrix_pg.py` (init chain: fresh, repeat, 11 to 13 with an audit row, pre-build, INVALID index, empty audit log, doubled retraction, orphan and cross-organisation actors, open writer) | PG 15.20, 16.15, 17.12 | **exit codes identical on all three:** A1:0 A2:0 B1:0 B2:2 B3:2 B4:0 C1:2 C2:0 D1:0 E1:5 E2:2 E3:5 F1:5 F2:2 G1:2 G2:0 |
| Compose validation | `scripts/compose_validation/validate_compose_clinical.sh SCRATCH geper-clinical:new geper-clinical:old PORT` | Docker 29.10, bundled `postgres:16@sha256:f1c3376c...` | **25 PASS, 0 FAIL** |
| PgBouncer 1.22.0, PG 17.12 | `python -m clinical.tests.rem_pooler_harness` | transaction pool of 4, of ONE, session | **8/8 PASS** |
| PgCat 1.2.0, PG 17.12 | `python scripts/pooler_checks/pgcat_harness.py` | transaction pool of 4, of ONE, session | **8/8 PASS** (see A5 for the first, invalid, attempt) |
| Rehearsal | `scripts/migration_rehearsal/rehearsal.py run --scenario {baseline,migrate,held-*,concurrent-runners,inverted-control}` | PG 16.15, scale 1.0 | section C |
| Managed-PG probe (simulation) | `scripts/managed_pg_compat/check_managed_pg.py --yes-create-and-drop-a-scratch-schema` | PG 15/17, several roles, through poolers | section F |
| Negative controls (each run once, each detected) | old 0013 SQL vs the two sessions tests; reversed apply order; `40P01` removed from the retry set; bootstrap lock removed | scratch copies of `clinical/` | all detected |

Test counts moved from 3,629 (previous sprint) by the new tests: `test_rem_bootstrap_concurrency.py` (2), `test_rem_lock_order_*` (two rewritten rows, one added), pooler harness (+1 check).

Test environment notes (not product defects), reported rather than hidden: (1) a full run on a cluster that still holds scratch databases from other work fails `test_bootstrap_empty_database.py` with 5 errors (`DROP ROLE clinical_app ... objects depend on it`); this happened in the first PG16 run (1 failed, 3627 passed, 4080 warnings, 5 errors in 1200.59s (0:20:00)) and in the PG15 run (3628 passed, 4080 warnings, 5 errors in 923.99s (0:15:23)); after dropping the extra databases those files pass (PG15: 19 passed with the two bootstrap files and the privilege-preflight file; PG16: the clean full run above). (2) The first PG16 run also had 1 failure, `test_w171...refers_only_to_files_that_exist`, because the deployment guide already named this report before the report existed; it passes now. (3) PG17 ran clean the first time (3633 passed, 4080 warnings in 1592.41s (0:26:32)).

---

## C. Synthetic workload configuration and measurements

**Database** (generated by `scripts/migration_rehearsal/generate.py --scale 1.0`, schema at migration 0011): users 6,000 in 3 organisations; **sessions 2,003,000** (3,000 live); patients 600,000; consents 600,000; tests 3,000; test_genes 150,000; **orders 1,000,000**; samples 1,200,000; fastq_sets 600,000; **audit_log 10,000,000** (3.4 GB). Cloned per run (`CREATE DATABASE ... TEMPLATE`), so every run starts identical.

**Machine and server:** one 4-core, 15 GB machine shared by PostgreSQL 16.15 (`shared_buffers` 1 GB, `fsync` on), the load generator (Python threads) and the lock sampler; one connection per thread, no pooler.

**Load (open loop):** authenticated requests 200/s (16 threads: the real `DataAccess.session_valid` + one `audit_log` insert); `receive_sample` shape 20/s (samples then orders); `create_order` 20/s; `login` shape 5/s (users then sessions); `create_test` shape 1/s (tests then test_genes). Timeline: 10 s warm-up, operator `CREATE INDEX CONCURRENTLY audit_org_timestamp` under load, 3 s, migration (or the scenario), 10 s tail.

**Acceptance criteria** (fixed in `rehearsal.py` before the results were read; `rehearsal.py criteria` prints them): AC1 completes; AC2 0 server-detected deadlocks and 0 `40P01` among writers; AC3 0 unexpected writer errors; AC4 any authenticated request in flight during the migration <= 10 s and longest completion gap <= 10 s; AC5 wall time <= 120 s warm / 300 s cold; AC6 after a held transaction releases, finish within 30 s; AC7 integrity (all constraints validated, no invalid index, history 12 and 13, untouched tables' counts equal, audit_log did not shrink); AC8 index pre-build under load has 0 writer errors and auth <= 10 s. **These are engineering proposals; the operations owner has not ratified them.**

**Results (final 0013, scale 1.0):**

| Scenario | Migration wall (s) | `users` held (s) | `sessions` held (s) | `orders` held (s) | `tests`/`test_genes` held (s) | Slowest auth request in flight (s) | login (s) | receive_sample (s) | create_test (s) | Server deadlocks | Attempts | Criteria |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| migrate, warm | 6.2 | 1.1 | 0.1 | 3.1 | 5.41 | 0.37 | 1.14 | 3.19 | 4.77 | 0 | 12:applied, 13:applied | all met |
| migrate, cold (server restart + OS cache dropped) | 5.2 | 1.2 | 0.1 | 2.8 | 4.51 | 0.19 | 1.00 | 2.81 | 4.23 | 0 | 12:applied, 13:applied | all met |
| held write tx on orders (12 s) | 13.9 | 1.2 | 0.1 | 2.9 | 13.22 | 0.24 | 0.95 | 4.93 | 6.34 | 0 | 12:applied, 13:FAILED 55P03, 13:applied | all met |
| held write tx on sessions (12 s) | 15.9 | 12.22 | 0.2 | 13.72 | 15.33 | 0.18 | 5.40 | 7.25 | 8.05 | 0 | 12:applied, 13:FAILED 55P03, 13:applied | all met |
| held write tx on users (12 s) | 14.6 | 1.2 | 0.2 | 12.32 | 14.02 | 0.22 | 4.75 | 6.36 | 7.74 | 0 | 12:applied, 13:FAILED 55P03, 13:applied | all met |
| 3 concurrent runners | 4.9 | 1.0 | 0.2 | 2.6 | 4.21 | 0.23 | 0.84 | 2.64 | 3.89 | 0 | 12:applied, 12:skipped, 12:skipped, 13:applied, 13:skipped, 13:skipped | all met |
| inverted-order control | 8.1 | 0.9 | 0.1 | 2.6 | 7.41 | 0.18 | 0.68 | 5.50 | 7.29 | 1 | 12:applied, 13:applied | all met |

How to read it: "held" columns are how long the migration held the lock in the **blocking** modes, sampled every 100 ms (so a value of 0.1 means "seen once"); "slowest ... in flight" is the longest latency of any request of that type that overlapped the migration, measured exactly at the client. Operator index pre-build (`CREATE INDEX CONCURRENTLY` under load): 8.0 to 9.5 s in every scenario with **0 writer errors** and a slowest authenticated request of 0.39 to 0.50 s.

**Answers to the five questions** (for this database, this machine, this load):

1. *How long are `users` and `sessions` locked?* `users` about 1 s (up to about 12 s of wall time, which includes polling for `sessions`, when a long transaction holds a `sessions` row); `sessions` about 0.1 to 0.2 s.
2. *Are authenticated requests blocked?* Only for the length of the `sessions` foreign-key scan: the slowest in-flight request was 0.19 to 0.37 s warm/cold and 0.18 to 0.24 s in the three scenarios where a transaction deliberately held a row for 12 s (before the polling fix: 5.05 s). Writers are another matter: order, sample and consent writes waited 2.6 to 3.2 s (index builds) and up to 5 to 7 s during a failed attempt; `create_test` up to 8 s; `login` up to 5.4 s when the migration was polling for `sessions`. That is the cost of the maintenance window, not an error.
3. *Do retries create unacceptable delay?* With a conflicting transaction held for 12 s the migration made one failed attempt (SQLSTATE 55P03, rolled back completely, history unchanged), paused, and finished 3.9 to 5.9 s after the holder released (AC6 met in all three held scenarios). Total 13.9 to 15.9 s including the 12 s hold.
4. *Do concurrent writers experience errors?* **No error of any kind in any scenario** (the documented release-pairing error did not occur because the load switches shape when the column appears). The deadlock control showed one server-detected deadlock whose victim was the deliberately inverted transaction, not the migration.
5. *Does it complete safely under load?* Yes in every scenario run; integrity checks passed each time. Three concurrent runners: one applied each migration, the others skipped (6 attempts logged).

**Query performance (warm, median of 5):**

| Query | Before (ms) | After (ms) | Plan after |
|---|---|---|---|
| orders_list_keyset | 65.9 | 0.3 | Limit  (cost=0.42..3.05 rows=50 width=24) |
| audit_read_keyset | 454.7 | 0.2 | Limit  (cost=0.56..5.42 rows=100 width=16) |
| fastq_by_sample | 42.4 | 0.2 | Index Scan using fastq_sets_org_sample on fastq_sets  (cost=0.42..8.45 |
| fastq_by_checksums | 48.5 | 0.2 | Index Scan using fastq_sets_org_checksums on fastq_sets  (cost=0.55..8 |

**Stress, 4x authenticated load** (64 threads, about 800 requests/s, the 4 cores saturated): the migration still completed (6.6 s), no error, slowest in-flight authenticated request 0.25 s, no 40P01, no starvation of the `sessions` poll. With a `sessions` row held for 12 s under the same load the migration applied in a single attempt (the holder released just before the 5 s poll budget ended), slowest authenticated request 0.23 s. This shows the poll is not starved at 800 requests/s on this machine; it does not show where starvation begins. If it ever starves, the failure is clean (55P03, rollback, retry, then exit 2) and never an authenticated-request stall.

**Cold vs warm:** cold = server stopped, OS page cache dropped, server started, before the run; the migration took 5.2 s cold and 6.2 s warm in the final series (run-to-run noise is of that order; do not read a difference into it).

**Not covered by the rehearsal (limits, NOT VERIFIED):** real data distributions and sizes; a separate database host; replication or backups running; a pooler in the load path; the application's real request mix; hospital peak concurrency; the actual size of `sessions` (nothing in this repository prunes it, so it may be far larger than 2 M); long-running analytical queries; autovacuum interaction.

---

## D. PostgreSQL compatibility matrix

The project declares PostgreSQL 16 (compose pins `postgres:16@sha256:f1c3376c...`); 15 and 17 were tested in addition. Versions before 15 were not tested and are not claimed.

| Item | 15.20 (Debian image) | 16.15 (Ubuntu package) | 17.12 (Alpine/musl image) |
|---|---|---|---|
| Whole clinical suite | 3628 passed, 4080 warnings, 5 errors in 923.99s (0:15:23) (the 5 errors are item (1) above; those files pass) | 3633 passed, 4080 warnings in 1120.61s (0:18:40) | 3633 passed, 4080 warnings in 1592.41s (0:26:32) |
| Scenario matrix (fresh, repeat, 11 to 13, refusals, preflight exit 5, open writer) | identical exit codes | identical | identical |
| Bootstrap privilege checks (suite `test_rem_bootstrap_privilege_preflight.py`, 12 tests; this is the first run of the PG15 branch) | included in the suite | included | included |
| Role ownership / privilege model (probe, local simulation) | owner + CREATEROLE: model A passes (CREATEROLE alone suffices on 15); plain role: model A FAIL as designed | not run (superuser only) | owner + CREATEROLE: model A **FAIL** on existing roles (needs ADMIN OPTION, PostgreSQL 16+ rule); plain role: FAIL as designed |
| Runner locking | suite + matrix + 6 racing runners | suite + rehearsal | suite + 8/8 pooler checks |
| Preflight | matrix E1 F1 | matrix + rehearsal | matrix |

Caveat for 17: the Alpine image uses musl locale support, so collation-sensitive behaviour differs from the Debian/glibc images; none of the suite's results depended on it, but a glibc 17 was not run.

---

## E. Docker Compose and Kubernetes

**Docker Compose: IMPLEMENTED AND VERIFIED** (Docker 29.10, daemon started with a scratch data root; the repository's own `clinical/Dockerfile.slim` built twice, new and old tree; one deviation: the build needed the sandbox proxy CA for `pip`, supplied through a scratch copy of the Dockerfile, not a repository change). 25 checks passed in `validate_compose_clinical.sh`: fresh init chain (applies 1..13, verdict OK, API ready); repeat init (nothing pending); one `up -d` from nothing starts db, then init, then API in that order (event timestamps); upgrade from 0011 built by the OLD image with a real failed-login audit row: init refuses 0013 with exit 2, names the cause, no traceback, state clean (0012 applied, 0013 not), **the old API keeps serving**; after the operator builds the audit index `CONCURRENTLY`, `--preflight` is clean, init applies 13, the API is replaced and runs the new image; database stopped during init: exit 1 with a one-line message, API `/readyz` reports `not_ready`, recovery after the database returns. **Not covered:** the `clinical-test` profile inside a container, Windows/macOS hosts (see the existing guide), TLS to the database.

**Kubernetes: NOT VERIFIED (BLOCKED BY ENVIRONMENT).** No manifests exist in the repository and no cluster was available. The differences that matter, written into `docs/CLINICAL_DEPLOYMENT.md`: run bootstrap + migrate + verify as ONE Job, not as an `initContainer` of a multi-replica Deployment (concurrent bootstraps failed with XX000 before A3; the migrations themselves were safe with 3 and 6 concurrent runners); `Recreate`/scale-to-zero for 0013's window; `/readyz` and `/healthz` probes; Secret volumes for the `*_FILE` variables with UID/GID 10001; `NetworkPolicy` in place of Compose's internal networks; a Job deadline of at least 30 minutes; a Job killed mid-run rolls back and is safe to repeat.

---

## F. Managed PostgreSQL and poolers: limitations

**Managed PostgreSQL: NOT VERIFIED (BLOCKED BY ENVIRONMENT).** No provider account was accessed and none was available. What exists is a provider-neutral probe, `scripts/managed_pg_compat/check_managed_pg.py` (21 probes: version, encoding, role attributes, database ownership, `CREATE` privilege, the repository's own bootstrap privilege preflight for both models, DDL transactionality, `CREATE INDEX CONCURRENTLY`, FK validation, `lock_timeout` semantics, transaction advisory-lock exclusion between two clients, pooler detection and prepared statements, visibility of other sessions, `statement_timeout`/`idle_in_transaction_session_timeout`, `REVOKE TEMPORARY`, cleanup). It was exercised **only against local simulations**, so a PASS here says nothing about any provider:

| Simulation | Result | What it showed |
|---|---|---|
| PG 17 superuser, direct | 20 PASS, 1 N/A | baseline |
| PG 17 owner + CREATEROLE (non-superuser) | 1 FAIL, 1 WARN | model A fails on pre-existing roles without ADMIN OPTION; cannot see other roles' sessions (blocker report would be incomplete) |
| PG 17 plain role, not owner, `idle_in_transaction_session_timeout=60s` | 1 FAIL, 4 WARN | not owner (REVOKE TEMPORARY / ownership warnings), low idle timeout flagged, model A fails |
| PG 15 owner + CREATEROLE | 0 FAIL, 1 WARN | CREATEROLE alone suffices on 15 |
| PG 15 plain role | 1 FAIL, 4 WARN | as designed |
| PG 17 through PgBouncer pool of ONE | 19 PASS, 2 N/A | the lock-timeout probe cannot run (one server connection); reported, not hidden |
| PG 17 through PgBouncer session mode | 20 PASS, 1 WARN | default prepared statements collide (`_pg3_0 already exists`), which is why the runner connects with `prepare_threshold=None` |
| PG 17 through PgBouncer pool of 4, PgCat pool of 4 | 20 PASS, 1 N/A | pooler detection by SQL is not possible (N/A, stated) |

What a managed provider may do that none of this exercises: forbid `CREATEROLE`/`ADMIN OPTION`, forbid `CREATE INDEX CONCURRENTLY` on some plans, impose a `statement_timeout` or idle-in-transaction kill, route through a pooler of its own, deny `pg_stat_activity` visibility, block `REVOKE ... ON DATABASE`, or restrict `pg_advisory_xact_lock`. The probe tests each; **a DBA must run it against the provider's disposable database** (checklist H6).

**Poolers:** PgBouncer 1.22.0 and PgCat 1.2.0, each in transaction mode (pool of one and of four) and session mode: 8/8 on the final 0013 (new check: six concurrent runners through a pool of ONE). The legacy session-lock characterisation still shows two runners admitted through a pool of one (the reason it was replaced). Other poolers (Odyssey, RDS Proxy, Supavisor, Azure/GCP built-ins) and other PgBouncer versions: NOT VERIFIED.

---

## G. Independent review package and outstanding sign-off: AWAITING INDEPENDENT REVIEW

* `docs/review/MIGRATION_0012_0013_REVIEW_PACKAGE.md`: scope, inventory with SHA-256, reading order, lock-order analysis, refusal behaviour, rollback, evidence index, limitations.
* `docs/review/MIGRATION_0012_0013_REVIEW_CHECKLIST.md`: 48 items (A to I), each with the command to run, the pass criterion, the author's evidence (labelled "NOT a review") and an empty reviewer column (PASS / FAIL / NOT VERIFIED), then an **empty sign-off block** for the independent technical reviewer, the operations owner and the hospital representative.
* The author has **not** reviewed these files as an independent party and does not represent this report as one. Items the author could not verify are marked `NOT VERIFIED (author)` in the checklist (D5, H6, H7).

---

## H. Migration checksums, schema consistency, repository integrity

| Item | Value |
|---|---|
| 0012 `report_chain_uniqueness` | `4a82f7e997232ea1f3ee6babe87bc5c12a82b674b045d774641a01554d1c492a` (unchanged this sprint) |
| 0013 `actor_integrity_and_list_indexes` | `7c05d4e7ce6048b9fe529c83dd4da8be6c70ae1d39fd80e8745731749e22232b` (changed: sessions lock polled, poll bound to the runner's lock timeout) |
| Stamps in `clinical/schema.sql` | both equal the file hashes (`checksum_of`, LF-normalised; equal to plain SHA-256 on this Linux checkout) |
| Schema built from `schema.sql` equals schema built from migrations 1..13 | covered by the package tests inside the clinical suite, all passing |
| Protected C3 files | all eight SHA-256 values identical to the values recorded at the start of the C3 work (`sha256sum -c`: 8/8 OK) |
| Branch / HEAD / stash / staged | `c3-ps1-assembly-identity` / `903cade77dd67eace49a7312b5221d84c4715025` / 0 / 0 |

---

## I. Remaining deployment blockers

1. **AWAITING INDEPENDENT REVIEW:** a reviewer who did not write these files must complete the checklist. Founder decision: a non-author reviewer is required before the migration files enter the repository.
2. **AWAITING HOSPITAL APPROVAL** for any preflight or migration against a database holding patient data; and the clinical-governance owner for any repair of existing invalid rows (F4).
3. **Operations owner** must ratify the acceptance criteria and set the maintenance window (the numbers are for a synthetic database; the real `sessions`/`users` sizes decide the real ones).
4. **Rehearsal on the hospital's real table sizes** (row counts only; no patient data is needed to regenerate a synthetic database of that size) and on the real server class, with the real request mix.
5. **The deployment target decides what is still unverified:** managed PostgreSQL (run the probe), Kubernetes (no manifests, no cluster).
6. Deadlock freedom on paths a code scan cannot see: NOT VERIFIED; needs production-like traffic.
7. Release pairing: the `create_test` change must ship with 0013 (already in the working tree).
8. The files are still uncommitted; nothing is in CI.

---

## J. Final recommendation for requesting hospital migration authorisation

**NO-GO today; CONDITIONAL GO once blockers 1 and 3 are closed.** Reasons: everything an engineer could close without other people or other environments is closed and measured: the lock order, the deadlock retry, the authenticated-request availability under a conflicting transaction (5.05 s to 0.18 s), refusals with identical behaviour on PostgreSQL 15, 16 and 17, the real Compose path, two poolers, concurrent runners and concurrent bootstraps. What stands between this and a request to the hospital is (a) a signature from someone who did not write it, (b) an operations decision on the window, and (c) honest unknowns about the target environment (managed service, Kubernetes, real table sizes) that only the deployer can close. This report does not claim deployment readiness, external validation, managed-provider compatibility or independent approval.


---

## K. Files changed or added in this sprint (all uncommitted)

Modified: `clinical/migrations/0013_actor_integrity_and_list_indexes.sql`, `clinical/schema.sql` (stamp row 13), `clinical/bootstrap.py` (advisory lock), `clinical/tests/rem_pooler_harness.py` (+1 check), `clinical/tests/test_rem_lock_order_and_concurrency.py`, `clinical/tests/test_rem_lock_order_contract.py`, `docs/CLINICAL_DEPLOYMENT.md`.

Added: `clinical/tests/test_rem_bootstrap_concurrency.py`; `scripts/migration_rehearsal/{generate.py,rehearsal.py,README.md}`; `scripts/managed_pg_compat/check_managed_pg.py`; `scripts/compose_validation/validate_compose_clinical.sh`; `scripts/pooler_checks/{pgcat_harness.py,pgcat_txn4.example.toml}`; `docs/review/{MIGRATION_0012_0013_REVIEW_PACKAGE.md,MIGRATION_0012_0013_REVIEW_CHECKLIST.md,FINAL_RELEASE_READINESS_REPORT.md}`.

Evidence outside the repository (scratch): raw rehearsal JSON for every scenario (including the pre-fix `held-sessions` run that measured 5.05 s), suite logs, matrix outputs, compat probe outputs, PgBouncer and PgCat outputs: `.../scratchpad/fixmgr/sprint/`.

Not done and why: a second PgBouncer version (the only other build available was a binary from a third-party package repository; running it was refused by the environment's permission check and was not worked around); Kubernetes; any managed provider; hospital-size rehearsal; amendment endpoints (no approved contract).
