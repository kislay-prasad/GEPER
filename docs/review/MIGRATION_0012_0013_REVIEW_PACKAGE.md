# Review package: migrations 0012 and 0013 (and the runner, preflight and bootstrap changes they depend on)

**Status: AWAITING INDEPENDENT REVIEW.** Prepared by the engineering author. Nothing in this package is an approval. The reviewer
must not be an author of these files, and decides with `MIGRATION_0012_0013_REVIEW_CHECKLIST.md` (PASS / FAIL / NOT VERIFIED per
item). The author's own evidence is offered to save the reviewer time, not to replace the reviewer's checks.

Branch `c3-ps1-assembly-identity`, HEAD `903cade77dd67eace49a7312b5221d84c4715025`; everything below is **uncommitted** in the working tree
(nothing staged, nothing pushed). Synthetic data only; no patient data, no production or hospital database was ever touched.

## 1. What is being asked of the reviewer

Decide whether these two forward-only migrations, the runner that applies them, the read-only preflight that predicts their refusals,
and the bootstrap change are fit to be put in front of the hospital for authorisation to run against a database holding patient data.
They add: three unique indexes protecting the retraction/amendment chain (0012); eleven composite actor foreign keys on seven tables,
`test_genes.org_id` (backfilled, `NOT NULL`, keyed), and four indexes (0013). They never repair or delete existing rows: invalid data is
REFUSED with counts and nothing changes.

## 2. File inventory (SHA-256 of the working-tree bytes at the time of writing)

| File | SHA-256 |
|---|---|
| `clinical/migrations/0012_report_chain_uniqueness.sql` | `4a82f7e997232ea1f3ee6babe87bc5c12a82b674b045d774641a01554d1c492a` |
| `clinical/migrations/0013_actor_integrity_and_list_indexes.sql` | `7c05d4e7ce6048b9fe529c83dd4da8be6c70ae1d39fd80e8745731749e22232b` |
| `clinical/schema.sql` | `400dfb4fc2e8e978ba837d9f8c06ba0074d5b7123d79d661097ecc3a4d8f7f10` |
| `clinical/migrate.py` | `0dfb5fe1c893eb90ba5da5119ba853c931bb0c5896c76e2560f15e6db5b28054` |
| `clinical/migration_preflight.py` | `6e7175f78a2c4f9334f354266f6a38971fffd11d3338a2a29b7ac14c7152ffb3` |
| `clinical/bootstrap.py` | `29795d7fc3ac9e3ef57f102be4591a00235b8c808f0a16caaadd9bd77b08aa07` |
| `clinical/data_access.py` | `452311dd2c6e238aaed3589ff2162df52734a47436a78e469352c9acb1646f2e` |
| `clinical/app.py` | `ed8c33f9ef7b12ec2461af25c985d07d800fdb857b9b2e7711e6c4488e2f1d26` |
| `clinical/tests/rem_pooler_harness.py` | `75bc9b82a6f5bd0d8c30aafdd9487de789cb8022d576f8e6d3a4bb93b3fdb9ab` |
| `clinical/tests/test_dbp11_migration_0012_report_chain_uniqueness.py` | `e28892f5bd0820ed303aadb772321f3954915384bc0cb994070650897af409b7` |
| `clinical/tests/test_dbp32_migration_0013_actor_integrity_and_indexes.py` | `283430fb3728308f42cbc5e3260f81f2c86b189ea41b81bdf58eac0416f0fd1c` |
| `clinical/tests/test_rem_0012_0013_upgrade_and_recovery.py` | `64b1fcd59be98297de32f7241525932328a0fb64674acf7c95391c547052c7fe` |
| `clinical/tests/test_rem_bootstrap_concurrency.py` | `abf28ff1d8a34e84aa506edae507eb983fe1afe576ae9735981854e68b363036` |
| `clinical/tests/test_rem_bootstrap_privilege_preflight.py` | `902185a6c9842a6032ce73688cd866f81449889a33824bed13322d52dc5f8f79` |
| `clinical/tests/test_rem_data_preflight.py` | `724afba905896ab4f5b1be7c1b5e76a3a8b14e49e8d2d65c0f18e2d0147d7962` |
| `clinical/tests/test_rem_dbp11_report_chain_concurrency.py` | `f04048d0aede7e0c51376075bf66389f8c6e1f1ee3ba0f1f3be9928823e64fe1` |
| `clinical/tests/test_rem_lock_order_and_concurrency.py` | `4d6869438c8a94eb82e1647443169af72f407654f1d2e0a6275e0785c57db867` |
| `clinical/tests/test_rem_lock_order_contract.py` | `e0493c7666043a4dffcbacc3d0bb0925ada205a59869f373e6ff174294dc80d0` |
| `clinical/tests/test_rem_migration_runner_lock_strategy.py` | `0a847abc6c7a832c6eac4bd04f0c0e1957c994c328f6f3be13867e769fe225ea` |
| `clinical/tests/test_rem_runner_ordering_and_retry.py` | `ea4772029963850fd70449a08ac2b4e94a835aa432ac32886a1912123cd40791` |
| `clinical/tests/test_rem_api_error_handling.py` | `56e74bf247965cfda785bcd854f8ce4d23da04910ce5913675d66e2a6288ce00` |
| `scripts/migration_rehearsal/generate.py` | `c2565618d602d2bf2d8dba45f4f8f8c680a450032c5e3177244fc44e9091310f` |
| `scripts/migration_rehearsal/rehearsal.py` | `ca97c7d8c57d7324a677ae8041595597a370ee89f812f9d81f1d8d8ee8fa43a3` |
| `scripts/migration_rehearsal/README.md` | `403f625b74659da10ac9ac3b0da17efa11ff447c0bc718fc552f3998b96c180c` |
| `scripts/managed_pg_compat/check_managed_pg.py` | `106885d50b950a4a9d987bf07b0aafdfdc6aed2cc7dfecd56c21609fc273f66e` |
| `scripts/compose_validation/validate_compose_clinical.sh` | `bee959195936d5303d8b5021c192a0e8e234cc165a50cdce9aa540380bbaa3c0` |
| `scripts/pooler_checks/pgcat_harness.py` | `7110cb66110d77d7e05fe1d91c9930cbce3514b1916c9f13fafbde3a0d38a68d` |
| `scripts/pooler_checks/pgcat_txn4.example.toml` | `11edf9dfae4358354fe76123f0b3a569dbe69cb14504411842ad3b44af464e98` |

Protected C3 files (unchanged; the eight hashes are recorded in the checklist item A3 and in the report, section H).

## 3. Reading order (about two hours for the first pass)

1. `clinical/migrations/0012_report_chain_uniqueness.sql` (short) then `0013_actor_integrity_and_list_indexes.sql` (the header is the design
   document: lock order, durations, refusals, rollback).
2. `clinical/migrate.py`: `_take_xact_lock`, `_apply_one`, `_apply_bounded`, `_describe_blockers`, `preflight_report`, `main` exit codes.
3. `clinical/migration_preflight.py`: the data checks and prerequisites.
4. `clinical/bootstrap.py`: `check_privileges`, `ensure_roles` (new advisory lock).
5. `docs/CLINICAL_DEPLOYMENT.md`: "How the migration runner takes locks", "Upgrading to migrations 0012 and 0013", "Kubernetes".
6. The tests named in the checklist, running them yourself.

## 4. Lock-order analysis (the part most worth attacking)

A migration that locks table A then B deadlocks with an application transaction that writes B then A. So 0013 takes locks in one fixed
order, held to its single commit, chosen to agree with every multi-table writer the author found by scanning `clinical/data_access.py`:

| Step | Locks | Agrees with |
|---|---|---|
| 0 | none (reads only) | invalid data is refused here, before any write lock |
| 1 | `tests` (SRX) then `test_genes` (ACCESS EXCLUSIVE) | `create_test`: tests THEN test_genes |
| 2 | `samples`, `orders`, `consents` (SRX), `fastq_sets` (SHARE), then the three index builds | `receive_sample`: samples THEN orders |
| 3 | `users`, `role_assignments` (SRX) and ten foreign keys | `login`, `provision_organisation`, `_create_system_session` |
| 4 | `sessions`: requested `NOWAIT` and polled every 20 ms up to the runner's lock timeout (5 s default), then its one foreign key | `users` THEN `sessions` writers; no waiting request is ever queued on `sessions` |
| 5 | `audit_log` (adopt the operator-built index, or build it if the table is empty) | every audited act ends with an `audit_log` write |

**Writers found by the author's scan** (also pinned in `test_rem_lock_order_contract.py::KNOWN_WRITERS`): `create_test`, `receive_sample`, `login`,
`set_user_disabled`, `provision_organisation`, `_create_system_session`; every audited act ends with `audit_log`. **The reviewer should redo this scan
independently** (checklist D1).

Evidence offered: contract test (negative control: swapping two lock lines fails it); eleven deterministic two-session interleavings on a real
server including a harness self-check that a deliberately inverted toy migration does deadlock; a real deadlock where the migration is the victim and
the runner retries (`test_rem_runner_ordering_and_retry.py`); a deterministic deadlock control under load in the rehearsal (the server detected 1
deadlock, the inverted transaction was the victim, the migration still applied).

**NOT VERIFIED (author), and stated as such:** deadlock freedom on paths a scan cannot see (nested/dynamic calls, other services, owner-run scripts) and
under real production traffic.

## 5. Existing-data refusal behaviour

Both migrations count violating rows first and raise with counts, changing nothing: `0012`: reports retracted more than once, amendments with more than one
successor, originals with more than one first amendment. `0013`: per actor column, rows naming a user that does not exist in the row's own organisation
(split into missing and cross-organisation by the preflight); `audit_log` with rows and no operator-built index; an index of the agreed name that is not the
agreed index. `python -m clinical.migrate --preflight` (counts, exit 5) and `python -m clinical.migration_preflight --details VERSION` (identifiers only)
show the same findings **read-only, before** `--migrate`. No command in the repository repairs a row (founder decision F4: authorised human review).
Matrix rows E1-E3 and F1-F2 in the report show the refusals on PostgreSQL 15, 16 and 17 with identical exit codes and unchanged state.

## 6. Rollback and recovery

Forward-only. Rollback = restore the backup taken before the window. The manual reversal block in "Upgrading to migrations 0012 and 0013" is only for a
database with no later migration, together with putting back an image without these files; `test_rem_0012_0013_upgrade_and_recovery.py` executes that block.
A refused or interrupted run is safe to repeat (every migration is one transaction): matrix B2/B3, Compose B1/C1.

## 7. Evidence index (all synthetic, all local)

| Evidence | Where | Result |
|---|---|---|
| Clinical suite, PostgreSQL 16.15 / 15.20 / 17.12 | report section B | see report |
| `geper/api/tests`, `geper/tests` (baseline compare), mypy, ruff | report section B | see report |
| Scenario matrix (16 scenarios x 3 versions) | report section D | exit codes identical |
| Compose path (25 checks) | `scripts/compose_validation/validate_compose_clinical.sh` | 25/25 |
| Rehearsal (2,003,000 sessions, 10,000,000 audit rows; load) | `scripts/migration_rehearsal/`, report section C | all acceptance criteria met |
| Poolers: PgBouncer 1.22.0 (3 modes), PgCat 1.2.0 (3 modes) | `clinical/tests/rem_pooler_harness.py`, `scripts/pooler_checks/` | 8/8 each |
| Managed-PostgreSQL probe, local simulations | `scripts/managed_pg_compat/` | simulation only |

## 8. Known limitations and unresolved risks

See report sections F and I. In one line each: no managed-PostgreSQL provider verification; no Kubernetes cluster run; rehearsal is synthetic, one 4-core
machine, uniform data; `sessions` volume assumed; deadlock freedom on unscanned paths NOT VERIFIED; hospital approval and independent sign-off outstanding.

## 9. What would change the author's mind

Any lock-order inversion the reviewer finds against a writer the author did not list; any path that writes `sessions` or `users` for longer than
the measured windows; a refusal that leaves state behind; a printed identifier that is patient data; any statement in the checklist's author column that
the reviewer cannot reproduce.
