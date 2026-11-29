# Review checklist: migrations 0012 and 0013 (for a reviewer who did not write them)

**Purpose.** A genuinely separate reviewer decides, item by item, whether migrations 0012 and 0013, the runner changes and the
preflight are fit to be put in front of the hospital for authorisation. **The author's column is evidence offered to the
reviewer. It is not a review and it is not approval.** Nothing below is signed; the sign-off block at the end is empty on purpose.

**How to mark.** `PASS` = you ran or read it yourself and the criterion holds. `FAIL` = it does not hold (write why).
`NOT VERIFIED` = you could not check it (write what is missing). Do not mark PASS from the author's column alone: where a command
is given, run it. Anything the author could not verify is already marked `NOT VERIFIED (author)` so you can see what is open.

Setup for the commands: repository root, branch `c3-ps1-assembly-identity`, a throwaway PostgreSQL 16 you may destroy
(`CLINICAL_TEST_DSN=... CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=$PWD`). Never a real or hospital database.

## A. Provenance and integrity

| # | Check | How to verify | Pass criterion | Author's evidence (NOT a review) | Reviewer |
|---|---|---|---|---|---|
| A1 | The two migration files hash to the stamps in `schema.sql` | `python - <<<'from clinical.migrate import checksum_of;import glob;[print(f,checksum_of(open(f,"rb").read())) for f in sorted(glob.glob("clinical/migrations/001[23]_*.sql"))]'` and `grep -n "report_chain_uniqueness\|actor_integrity" clinical/schema.sql` | both hashes appear verbatim in the stamp rows | matched on the final tree (see report H) | |
| A2 | `schema.sql` and migrations 1..13 build the same catalogue | run `clinical/tests/test_dbp11_*`, `test_dbp32_*`, `test_callset_migration.py` | all pass; read the equivalence assertions, do not trust the names | pass; `schema.sql` diff reviewed line by line by the author only | |
| A3 | The eight protected C3 files are unchanged | `sha256sum` each of `geper/PS1_PM5_ASSEMBLY_IDENTITY.md`, `geper/tests/c3_grch37_full_engine_driver.py`, `c3_grch37_replay.py`, `test_c3_grch37_full_engine.py`, `geper/tests/fixtures/c3_grch37_brca1_capture/{PROVENANCE.md,capture_minimized.jsonl.gz,minimize_capture.py,provenance.json}` against the list in the report | identical to the recorded hashes | identical | |
| A4 | No clinical rule, ACMG/AMP criterion, threshold, transcript policy or classification changed | `git diff --stat` then read every hunk outside `clinical/migrations`, `clinical/migrate.py`, `clinical/migration_preflight.py`, `clinical/bootstrap.py`, `clinical/data_access.py`, `clinical/app.py`, tests, docs, scripts | no hunk touches interpretation logic | none touched | |
| A5 | Nothing was staged, committed or pushed by the author | `git status`, `git log -1`, `git stash list` | HEAD `903cade`, nothing staged, no stash | confirmed at the end of the work | |

## B. Migration 0012 (report-chain uniqueness)

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| B1 | The migration changes no row, column, grant or constraint | read `clinical/migrations/0012_report_chain_uniqueness.sql` | only `LOCK TABLE ... IN SHARE MODE`, a read-only refusal block, three `CREATE UNIQUE INDEX`, post-conditions | as described | |
| B2 | Index keys are right: retraction `(org_id, report_id)` (the FULL key, founder decision F2); `amendments_one_successor (org_id, supersedes_amendment_id) WHERE ... IS NOT NULL`; `amendments_one_first_per_original (org_id, original_report_id) WHERE supersedes_amendment_id IS NULL` | read the three statements; compare with `retract_report` / `create_amendment` in `clinical/data_access.py` | the keys express "one retraction per report, one successor per amendment, one first amendment per original" and nothing stricter | package tests plant violations and legitimate chains | |
| B3 | Existing duplicates are refused with counts and nothing is repaired | `pytest clinical/tests/test_dbp11_migration_0012_report_chain_uniqueness.py clinical/tests/test_rem_data_preflight.py -k "retraction or fork or refus"` | refusal names counts, not rows; database unchanged afterwards | passes; negative controls detected | |
| B4 | The application's own serialisation still holds without the indexes | read `retract_report`, `create_amendment` (`FOR NO KEY UPDATE` on the report row, org-scoped, after the role check) and `clinical/tests/test_rem_dbp11_report_chain_concurrency.py` | exactly one retraction under 8 parallel callers; one linear chain under 6 | passes | |
| B5 | A unique-violation maps to the existing, structured refusal; no SQL reaches the client | `clinical/tests/test_rem_api_error_handling.py`, `REPORT_CHAIN_UNIQUE_CONSTRAINTS` | JSON error, no SQL, exception still logged | passes | |

## C. Migration 0013 (actor integrity, `test_genes.org_id`, four indexes)

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| C1 | The eleven composite actor foreign keys are exactly: `orders.ordered_by`; `samples.collected_by/received_by/qc_recorded_by`; `consents.recorded_by/withdrawn_by`; `tests.approved_by`; `role_assignments.assigned_by/revoked_by`; `sessions.terminated_by`; `test_genes.added_by`, each `(org_id, actor) -> users (org_id, user_id)` | read the `ALTER TABLE ... ADD CONSTRAINT` statements; query `pg_constraint` after applying | 11 + `test_genes_test_org_fk`; names as above; nothing on `audit_log`, `patient_sessions`, TEXT actors | `clinical/tests/test_dbp32_*` | |
| C2 | Nullable actor columns are `MATCH SIMPLE` (a NULL actor is not checked) | read the file header and the constraints | no NOT NULL added to any actor column | as stated | |
| C3 | `test_genes.org_id` is backfilled from the parent test, then `NOT NULL`, then keyed to `tests (test_id, org_id)`; an older build's `create_test` is refused inside its own transaction | read part 2; run the package test for the refusal | no row is left without an organisation; nothing half-written | passes | |
| C4 | Invalid existing data is REFUSED before any write lock, with per-column row counts, and nothing changes | `pytest clinical/tests/test_rem_lock_order_and_concurrency.py -k refused` and the matrix rows F1/F2 in the report | `orders.ordered_by=1`-style message, `test_genes.org_id` absent afterwards, exit 2 | passes | |
| C5 | The audit index is NEVER built inside the migration when `audit_log` has rows; an operator-built index is ADOPTED only if valid, ready, live, non-unique, no predicate, no expression, no options and the exact key list; anything else raises | read part 5 and `test_dbp32_*` "adopt" rows | refusal text names the remedy; no DROP/REINDEX in the file | passes | |
| C6 | The sessions lock is requested NOWAIT and polled, and raises `lock_not_available` after 5 s | read the `DO` block before `ADD CONSTRAINT sessions_terminated_by_user_fk` | no waiting lock request on `sessions`; give-up uses wall-clock time | rehearsal scenario `held-sessions`: authenticated requests no longer stalled (report C) | |
| C7 | The four indexes are the ones the code paths need (`orders_org_created`, `fastq_sets_org_sample`, `fastq_sets_org_checksums`, `audit_org_timestamp`) | read part 3; compare with `list_orders`, `find_fastq_set_by_checksums`, `read_audit` | keys match the `ORDER BY` / `WHERE` of the queries | plans measured at 2M/10M rows (report C) | |

## D. Lock order and deadlocks

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| D1 | The list of application multi-table writers is complete | **do your own scan**: `grep -n "FOR UPDATE\|INSERT INTO\|UPDATE " clinical/data_access.py` and every `@transactional` method; also `geper/` callers of `DataAccess`; compare with `KNOWN_WRITERS` in `clinical/tests/test_rem_lock_order_contract.py` | no writer you find takes two tables in an order the migration inverts | six writers found by the author's scan | |
| D2 | The migration's lock order agrees with every one of them | `pytest clinical/tests/test_rem_lock_order_contract.py` | passes; negative control: swap two `LOCK TABLE` lines and it fails | passes; negative controls detected | |
| D3 | Real interleavings do not deadlock and the harness can see one | `pytest clinical/tests/test_rem_lock_order_and_concurrency.py` | passes (includes `TestTheHarnessCanSeeAnInversion`) | passes | |
| D4 | A deadlock victim is rolled back completely and retried | `pytest clinical/tests/test_rem_runner_ordering_and_retry.py` | the real-deadlock row passes | passes | |
| D5 | No deadlock can occur on a path a code scan cannot see (nested/dynamic calls, other services, owner-run scripts, production traffic) | needs a production-like load on a production-sized copy | -- | **NOT VERIFIED (author).** Rehearsal on synthetic data found 0 server-detected deadlocks in its runs; that is not a proof | |

## E. Runner (`clinical/migrate.py`)

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| E1 | One runner at a time per migration, transaction-scoped advisory lock, released by PostgreSQL | read `_take_xact_lock`, `_apply_one`; `test_rem_migration_runner_lock_strategy.py` | six racing runners apply each migration once | passes | |
| E2 | Migrations apply in ascending order and none runs before its predecessor is recorded, even when runners split a set | `test_rem_runner_ordering_and_retry.py` | passes; reversing the loop makes 3 rows fail | passes (negative control run) | |
| E3 | A failed migration rolls back and releases the lock without the caller's help | `TestAFailedMigrationReleasesTheRunnerLock...` | passes | passes | |
| E4 | Table-lock waits are bounded (5 s x 5 attempts), retried on 55P03 and 40P01, and exhaustion is a clean exit 2 naming the blockers (pid/role/state/age, never SQL text) | `_apply_bounded`, `_describe_blockers`; the retry rows | no query text anywhere in the output | passes | |
| E5 | Exit codes 0/1/2/3/4/5 mean what `docs/CLINICAL_DEPLOYMENT.md` says; no traceback on a refusal | run the matrix rows A..G, or `scripts/compose_validation/validate_compose_clinical.sh` | as documented | 14 matrix rows x PG 15/16/17; compose script 25/25 | |
| E6 | Connections disable prepared statements (pooler safety) | grep `prepare_threshold` | set to `None` in migrate and bootstrap | yes | |

## F. Preflight (`clinical/migration_preflight.py`, `migrate --preflight`)

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| F1 | Strictly read-only | read the connection setup; `pytest clinical/tests/test_rem_data_preflight.py -k read_only` | a READ ONLY transaction; no DDL/DML anywhere in the module | passes | |
| F2 | Default output is counts only; `--details` is identifiers only; no name, date of birth, free text, SQL | read the output code; run both on the matrix data | only UUIDs and counts | passes | |
| F3 | It never reports "none would block" when a check was not evaluated | `-k not_evaluated` | prints `NOT EVALUATED`, exit code non-zero where specified | passes | |
| F4 | A missing, INVALID or conflicting audit index is reported before `--migrate` | `-k audit_index` | `STOP (operator)` and exit 5 | passes | |
| F5 | Nothing in the repository repairs, deletes or rewrites an existing row | `grep -n "DELETE FROM\|UPDATE .* SET\|TRUNCATE" clinical/migrate.py clinical/migration_preflight.py clinical/migrations/0012* clinical/migrations/0013*` (the one backfill of `test_genes.org_id` is the only write) | only the documented backfill | as stated | |

## G. Rollback and recovery

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| G1 | The documented manual reversal works and leaves the schema as at 0011 | `pytest clinical/tests/test_rem_0012_0013_upgrade_and_recovery.py` (it executes the SQL block from the guide) | passes | passes | |
| G2 | The guide says rollback is a restore from backup and the manual block is only for a database with no later migration, together with putting back the older image | read "Upgrading to migrations 0012 and 0013" | stated | yes | |
| G3 | A refused or interrupted run is safe to repeat | matrix B2/B3, Compose B1/C1 | same state, same refusal, exit 2 / 1 | passes | |

## H. Evidence you should re-run or inspect

| # | Check | How to verify | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|---|
| H1 | Whole clinical suite on PostgreSQL 16 | `pytest clinical/tests` with the environment above | 0 failed, 0 skipped | see report B | |
| H2 | `geper/api/tests`, mypy, ruff | per `README`/CI | clean / same as baseline | see report B | |
| H3 | Rehearsal methodology and acceptance criteria are appropriate | read `scripts/migration_rehearsal/README.md`, `rehearsal.py criteria`; re-run `generate.py` + `rehearsal.py run --scenario migrate` | you agree the criteria; your run meets them | see report C | |
| H4 | Compose path | `scripts/compose_validation/validate_compose_clinical.sh` (needs Docker) | 0 failures | 25/25 on the author's machine | |
| H5 | PostgreSQL 15 / 17 | run the clinical suite against each | 0 failed | see report D | |
| H6 | A managed PostgreSQL service | `scripts/managed_pg_compat/check_managed_pg.py` against YOUR provider's disposable database | no FAIL | **NOT VERIFIED (author)**: no provider account was available; local simulations only | |
| H7 | Kubernetes | none shipped | -- | **NOT VERIFIED (author)**: no manifests in the repository, no cluster; analysis only (report E) | |
| H8 | A pooler other than PgBouncer 1.22.0 | `clinical/tests/rem_pooler_harness.py` | all executed checks hold | see report F | |

## I. Operations and authorisation

| # | Check | Pass criterion | Author's evidence | Reviewer |
|---|---|---|---|---|
| I1 | The maintenance-window requirement and the audit-index pre-build are stated where an operator will read them | stated in `docs/CLINICAL_DEPLOYMENT.md` | yes | |
| I2 | Release pairing is stated (`create_test` writes `test_genes.org_id` in the same release as 0013) | stated | yes | |
| I3 | Hospital approval is still required before any preflight or migration touches a database holding patient data | recorded as outstanding | outstanding | |
| I4 | Clinical-governance owner decides any repair of existing invalid rows (founder decision F4); no command repairs | recorded | yes | |

## Sign-off (intentionally empty)

| Role | Name | Date | Decision (APPROVE / APPROVE WITH CONDITIONS / REJECT) | Conditions |
|---|---|---|---|---|
| Independent technical reviewer (not an author of these files) | | | | |
| Operations owner (ratifies the rehearsal acceptance criteria and the maintenance window) | | | | |
| Hospital representative (authorises any run against patient data) | | | | |
