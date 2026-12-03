# ONB-57: the 0023-level application tree (DERIVED, reconstructed; not an original release artifact)

Prepared 2026-12-03, branch `c3-ps1-assembly-identity` (HEAD `22e66fd`). Nothing here was committed, pushed or deployed. No register, tracker, manifest or protected C3 file was edited. `logs/` was not touched. Every database used was a throw-away PostgreSQL 16.15 cluster started for this task (ports 55571 to 55574, password `wp1pw`); no production or hospital database was involved. Every figure below comes from a command run during this task; the raw outputs are in `docs/review/evidence/onb57/` (small files) or in the scratchpad (large files, paths below).

## 1. Result in five lines

1. **No original 0023-level artifact exists in any source that could be examined** (section 2). Migrations 0012 to 0023 and their code appear together with 0024 for the first time in commit `35b0c31`.
2. A 0023-level tree was therefore **reconstructed from `git archive 35b0c31`** by removing 0024 and reverting only what 0024 introduced. It is a **DERIVED artifact** and must never be described as the original or as a release.
3. Manifest of the reconstructed tree: **1366 files, SHA-256 of the manifest file `567b739e9ba3570b3d4f3d0ac306390294db5461129f788a341aa9755ee34190`** (file: `docs/review/evidence/onb57/MANIFEST_0023_derived.sha256`).
4. Strongest evidence: **13 files are byte-identical to SHA-256 values recorded on 2026-11-29T05:34:49Z** (the W5 measurement in `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 8a): `clinical/data_access.py`, `schema.sql`, `maintenance.py`, `tenancy.py`, `auth_endpoints.py`, `credential_endpoints.py`, `admin_endpoints.py`, `app.py`, `bootstrap.py` and four test files. A further 43 recorded files that 0024 did not change are byte-identical as well. **Not verifiable against any recorded hash: 42 modified files, of which 36 are test or test-support files** (section 7).
5. Part D (the ONB-57 compatibility check) was run: the 0023-level code runs against a database with the 0024 schema, and the failures that remain are assertions that pin the 0023 catalogue (section 6). It was not run through Docker (daemon unavailable) and `/readyz` was not hit live.

## 2. A. Sources checked for an original 0023-level artifact

| # | Source | Command or evidence | Finding |
|---|---|---|---|
| 1 | Git refs and tags | `git for-each-ref`, `git tag -l` | 6 refs: `heads/c3-ps1-assembly-identity` `22e66fd`, `heads/master` `903cade`, `remotes/origin/{c3-ps1-assembly-identity 22e66fd, clinical-expert-brief ddfdd85, master 2a5f002}`, tag `validation-baseline-2026-08-21` `a1a2f2e`. |
| 2 | Every commit in the object store | `git rev-list --all` plus `git fsck --unreachable --no-reflogs` (441 unreachable commits, 1161 trees, 352 blobs), 1013 distinct commits in all; highest migration number in each commit's `clinical/migrations/` | Distribution of the highest migration number: 0 for 835 commits, 3 for 2, 4 for 11, 5 for 2, 6 for 35, 9 for 71, 10 for 2, 11 for 34, **24 for 17, 25 for 4, and none anywhere between 12 and 23**. No commit holds migrations 0012 to 0023 without 0024. `903cade` (parent of `35b0c31`) has 0001 to 0011 only. List of the 21 commits at 24 or higher: `evidence/onb57/git_commits_with_migration_0024_or_later.txt`. |
| 3 | Reflog and dangling objects | `git reflog --all` (99 entries); `git count-objects -v` (1202 loose, 7522 packed) | Nothing outside the commit set of row 2. |
| 4 | Every blob by content hash | SHA-256 of all 3955 blobs (reachable and unreachable) compared with the 17 W5 values that the reconstruction does not match | 0 hits (`evidence/onb57/w5_unmatched_oracle_search.txt`). |
| 5 | `origin/clinical-expert-brief`, `validation-baseline-2026-08-21` | covered by rows 1 and 2 | Both are before 0012 (highest migration 11 or lower). |
| 6 | Tarballs and archives under `/tmp`, `/home`, `/root` | `scan_tars.py`: 63 archives opened, members listed; 32684 members also hashed against the 17 values | 17 contain migrations. The `1_worktree_snapshot.tar.gz` backups (`geper_backup_*`, `bundle_verify_*`, `restore_final*`, `GEPER_FREEZE_BACKUP_*`) all hold 0024. The `5_scratchpad_evidence.tar.gz` archives top out at 0023 but hold evidence copies, not a tree. The two review bundles hold 0012/0013 only. 0 hash hits. Full list: `evidence/onb57/tar_scan_final.txt`. |
| 7 | Loose directories | `find / -name 0023_application_cutover_legacy_role_retirement.sql`, then test for a sibling 0024 | Seven directories hold 0024 (`restore_*/repo`, the repository, my archive of `35b0c31`). Without 0024: `scratch_pkg` (below), `w3/pkg` (migrations only), and pytest temporary directories (synthetic, a few files). |
| 8 | `scratch_pkg` (`verify2/w3/stage/scratch_pkg/clinical/`, 103 files, written 2026-11-29 04:20Z) | `cmp` against the reconstruction | A **non-test, 0023-level snapshot, not a release artifact**. Used as an oracle for source files: `tenancy.py`, `auth_endpoints.py`, `credential_endpoints.py`, `admin_endpoints.py`, `app.py`, `bootstrap.py`, `docker-entrypoint.sh`, `migration_preflight.py` are copied from it and are byte-identical. It holds no tests. |
| 9 | W3 staged migration package (`w3/pkg`, `MANIFEST.json`, built 2026-11-29 04:19:54Z from `903cade`) | `sha256sum` of its 20 migration and rollback files against the reconstruction | 19 match. **`0023_application_cutover_legacy_role_retirement.sql` differs** (older `worker_job_bind` without the INSERT-first race fix; `evidence/onb57/w3_package_vs_reconstructed_0023.txt`). So two different "0023-level" states existed on 2026-11-29. The reconstruction targets the later W5 state, whose 0023 hash it matches. |
| 10 | Docker images and image tarballs | `docker images` | `docker` is installed but the daemon is not reachable (`Cannot connect to the Docker daemon`). No image tarball was found by row 6. Not checkable. |
| 11 | Recorded hashes in review manifests | `DEPLOYMENT_PACKAGE_SHA256.txt` (162 lines) and `ENGINEERING_HANDOFF_PACKAGE_v1.sha256` (269 lines) | Both describe the 0024-era tree (`data_access.py` `b1143f28...`, `schema.sql` `81d3b165...`). `git log --all -S` for the W5 values finds only `35b0c31`. |
| 12 | The W5 measurement | `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 8 (76 rows; my parser read 74 of them, listed in `w5_hash_check.tsv`) and section 8a (30 files whose hash changed since W5) | **The only record of the 0023-level state by hash.** It gives hashes for 9 application sources and some tests, not for the tree as a whole. |
| 13 | `/tmp/restore_final3_19449/scratch/verify2/wp3_evidence/data_access.before.py` | hash against W5 | Source of `data_access.py` (W5-exact). |

Conclusion for A: **there is no original.** The nearest recorded states are W5 (by hash, partial) and the 04:20Z snapshot (files, no tests).

## 3. B. Method

Working directories (scratchpad `S=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/onb57`):

* `$S/ref_35b0c31`: pristine `git archive 35b0c31` (tree `611c28d77...`; 1436 files; its manifest hash `917adfd0f53f5af8a3e58c1a0a2aed93e64c61328353c73568e0c1b6dbbf00f7`; confirmed equal to a second fresh `git archive` extraction by `sha256sum` of every file).
* `$S/recon`: the reconstructed tree.

Steps, in order:

1. Removed migration 0024 and its rollback; the 0024 block (lines 4507 to 6139 of `schema.sql`), the stray 0024 grant in the `schema_migrations` section and the 0024 stamp row were removed from `schema.sql`.
2. Removed what exists only because of 0024: `clinical/onboarding_endpoints.py`, `platform_access.py`, `platform_app.py`, `platform_bootstrap.py`, `platform_endpoints.py`, `route_classes.py`; 45 test files and support modules (`test_onb_*`, `onb_*`, `platform_support.py`); `docs/onboarding/` (13 files); `scripts/onboarding_demo_seed.py` and `scripts/compose_validation/*` (3 files). 70 files in all.
3. For the source files, took the oracle that exists (rows 8 and 13) and reproduced the W5 hash where one is recorded. `maintenance.py` and `schema.sql` have no oracle file; both were produced by reverse-editing `35b0c31` and **their SHA-256 equals the W5 value** (so they are exact even though no source file existed).
4. For tests, support modules, compose, env, secrets script and `mypy-wide.ini`: hand-reverted only the hunks that name 0024 or the onboarding workstream, using the markers in the files (`MIGRATION 0024`, `WP2/3/4/9`, `WPfix`, `HOSPITAL ONBOARDING`). Where a test had a pre-0024 version in `903cade` it was diffed against it; most tests of the later migrations do not exist there, so those were edited by hand. Numeric pins (route counts, table counts, function counts, secret-file counts, handler census) were set to the value that the reconstruction itself measures, cross-checked with doc section 17.7 ("Pins that moved"), and then proven by the suite (section 5).
5. `docs/CLINICAL_DEPLOYMENT.md`: edited (secrets count back to twelve, two platform rows, the 0024 sentence in the restore procedure, and the "Onboarding and platform plane" section removed), because `test_w171_compose_and_secrets.py` fails on dangling references to `docs/onboarding/`.

Complete record: `evidence/onb57/changed_files.tsv` (127 rows: 57 modified, 70 deleted, each with its provenance class and both SHA-256 values). The classes: **W5-HASH-VERIFIED 13, COPIED from `scratch_pkg` 2, DERIVED 42** (36 tests and test support, 6 others: `.env.clinical.example`, `docker-compose.clinical.yml`, `docs/CLINICAL_DEPLOYMENT.md`, `mypy-wide.ini`, `scripts/build_staged_migration_package.py`, `scripts/clinical-secrets.sh`).

## 4. C. Manifest, provenance, completeness

* Manifest: `(cd $S/recon && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum)`, 1366 lines, file SHA-256 `567b739e9ba3570b3d4f3d0ac306390294db5461129f788a341aa9755ee34190`. 1436 files of `35b0c31` minus 70 deleted equals 1366; no file was added.
* Patch of the reconstruction against `35b0c31`: `$S/recon_vs_35b0c31.patch` (`diff -ruN`, 36823 lines, 127 file entries, SHA-256 `f737b1fd2894835046e58d5b9aae556a80ec55d15691028507a45ddaafd3ac6a`). **It is large and lives only in the scratchpad; copy it somewhere durable if the reconstruction is to be reused.**
* Replay: `evidence/onb57/replay_from_patch.sh PATCH MANIFEST OUT_DIR` does `git archive 35b0c31`, applies the patch and checks the manifest. It was run: output `TREE MATCHES MANIFEST` and `FILE COUNT MATCHES MANIFEST`. (File modes differ in one file, `verify_data11_support.py`, 664 against 644, a `patch` artifact; the manifest hashes content only.)
* Completeness: `diff -rq 35b0c31 recon` lists exactly 57 modified and 70 removed files, none added (and no file outside `clinical/`, `docs/CLINICAL_DEPLOYMENT.md`, `docs/onboarding/`, the compose and env files, `mypy-wide.ini` and `scripts/`). The whole patch adds 160 lines (55 of them in W5-verified files, 105 in derived files; all 105 are in `evidence/onb57/added_lines_in_derived_files.txt` for review) and removes 34228. It adds no feature.
* Residual 0024 references: `evidence/onb57/residual_0024_references.txt` (section 7 explains each).

## 5. C. Internal consistency (all on the tested copy, identical to the manifested tree by `diff -rq`)

| Check | Command | Result |
|---|---|---|
| Python compile | `python -m compileall -q clinical scripts geper` (Python 3.13.18) | exit 0 |
| Import | every `clinical.*` top-level module plus `clinical.app` | 29 of 29 import |
| Lint | `ruff check --no-cache clinical scripts geper` (ruff 0.16.9, repository `ruff.toml`) | All checks passed (pristine `35b0c31`: also passed). `ruff format --check clinical` is not clean in either tree (67 and 86 files), so it is not a gate. |
| Migration chain | `python -m clinical.migrate --migrate` of the reconstructed tree on an empty database (roles created first) | applied 1 to 23, status `version 23`, verdict `OK` (`chain_0001_0023_apply.txt`) |
| Schema equivalence | `pg_dump --schema-only` of the chain-built database against a database built from the reconstructed `schema.sql` | 28 diff lines: the column position of `users.totp_last_used_step` and the order of its column-ACL block, nothing else. The **same kind of difference exists in the untouched `35b0c31` pair** (chain 1 to 24 against its `schema.sql`, 24 diff lines), so it predates the reconstruction. Files: `schema_equivalence_pg_dump*.diff`. |
| Full clinical suite | `run_shards.sh` (3 shards on 3 clusters, one cluster each because roles are cluster-wide), run on a copy | **5341 passed, 2 skipped, 0 failed, 0 errors** (shards: 1936 + 1588 + 1817). The two skips are the sanctioned `LOCAL-ONLY` skip of `pg_server_log.py` (PostgreSQL will not run as root); both were re-run and confirmed individually. Per-shard tails: `pytest_clinical_shard{0,1,2}.txt`. |

Earlier passes of the suite in this task had failures (a stale `docs/onboarding/` reference and leftover databases on the clusters); they were fixed and the run above is the clean one over the final tree.

## 6. D. The ONB-57 compatibility check: 0023-level code against a 0024 database

Docker was not used (daemon unreachable). Two things were run, both on scratch PostgreSQL 16.15.

**D0. Direct probes** (`evidence/onb57/d_probes_0024_database.txt`): database `chain23` = migrations 1 to 23, `chain24` = 1 to 24.

* `SELECT * FROM organisations` as `clinical_web` and `clinical_worker`: allowed on 0023, **`permission denied` on 0024** (and `clinical_auth` is denied on both). `SELECT org_id, name, disabled` still works as `clinical_web` on 0024.
* `INSERT INTO organisations` as `clinical_web`: refused on both (row-level security on 0023, table privilege on 0024). `clinical_app` can still insert on both.
* The 0023-level migration runner against the 0024 database: `applied 1..24, pending none, version 24, verdict OK`. So the 0023-level runner does not flag a newer database.

**D1. The whole 0023-level suite with the database built from the 0024 `schema.sql`** (reconstructed tree, `schema.sql` replaced by the one in `35b0c31`; same 3 shards): 5105 passed, 27 failed, 210 errors. 218 of the 237 failing or erroring entries have **one harness cause**: the 0023-level generic table seeder in `verify_data11_support.py` has no recipe for the new table `staff_invitations` (`CheckViolation staff_invitations_creator_matches_purpose`) and the module-scoped `world` fixture fails, so the behavioural modules that depend on it did not run (classification by text match: `d1_failures_classified.tsv`).

**D2. The same modules with that one harness gap closed.** In a scratch copy, the seeder was patched to skip `staff_invitations` (the only change; the production code is untouched) and the 24 modules that had any non-pass in D1 were re-run: **711 passed, 42 failed, 0 errors, 1 skipped** (the `LOCAL-ONLY` skip). All 24 modules now run. Per-test list with the first error line: `d2_failures.tsv`. The 42 failures are all catalogue, census or version assertions that pin the 0023 state; they fall in these groups:

* the schema version is 24 not 23 (`assert 24 == 23`, history and stamp comparisons, "a fresh database is at the latest version");
* the forty-table census sees `staff_invitations`, `platform_operators`, `platform_sessions`, `platform_operator_backup_codes` and the sixth login role `clinical_platform`;
* the definer-function set grows (the "31 functions" census; new `_invitation_*`, `_operator_*`, `_organisation_*` functions);
* the privilege-set tests: the new roles lose table-level `SELECT/INSERT/UPDATE` on `organisations` and gain column-level `SELECT` on new `organisations` columns (and `SELECT(status)` for `clinical_auth`); `UPDATE` on `organisations` is no longer permitted to the role the test uses; `permission denied for table staff_invitations` in the "unbound role sees nothing" census;
* schema.sql against migrations catalogue-equivalence tests, and `test_b11_catalogue_conformance` (the `INSERT INTO organisations` at `data_access.py:4061` and `UPDATE organisations SET disabled` at `:8862` are still refused; the refusal reason changed from row-level security to a table privilege, as the D0 probes show, which I infer is why the 0023 partition no longer explains them).

The behavioural modules **pass** against the 0024 schema once the seeder runs: real-login bound-role HTTP (`test_b11_http_real_login_bound_roles`), worker and compromised credentials, the worker-job bind race, the HTTP surface, sessions and authenticator, pooling and transactions, bound-role functional, provisioning reach and the DAO cross-tenant census.

What D does **not** show: it does not run the container image, `docker-entrypoint.sh`, or `/readyz` live (the verdict above is the runner's, not an HTTP probe); it runs the DAO and HTTP tests under the repository's bound-role harness with the database built from `schema.sql` rather than migrated step by step (the migrated 0024 database was probed with SQL and the runner only); and a pass here does not prove behaviour on the original, only on this derived tree.

## 7. The exact residual gap (what cannot be called confirmed)

1. **No original exists, and none can be proven equal.** For the 42 DERIVED files there is no recorded hash and no oracle file anywhere (rows 4 and 6 searched all blobs and 32684 archive members). They are the reconstruction's best reading of "35b0c31 minus what 0024 added".
2. **Ten test and test-support files are modified and do not match their W5 value:** `bound_roles.py`, `bound_roles_classification.py`, `test_b11_catalogue_conformance.py`, `test_stab_auth14_credential_lifecycle.py`, `test_stab_data11_application_cutover.py`, `test_verify_data11_http_surface.py`, `test_verify_data11_migrations_and_rollback.py`, `test_verify_data11_privileges_and_bypass.py`, `test_verify_data11_tenant_matrix.py`, `verify_data11_support.py`. The difference to W5 may be edits made between W5 and `35b0c31` that are not 0024 (so correctly kept) or imperfect reverts; the hashes cannot tell which. `conftest.py` is unmodified and differs from W5 for the same reason (its 903cade to 35b0c31 diff contains the TST-N14 timeout hook and markers, no onboarding token).
3. **Tests that exist only from 35b0c31 have no pre-0024 version to diff against.** About 36 test files were edited by hand; their numeric pins are what the reconstruction measures and the suite confirms they are self-consistent, not that they equal the original values.
4. **Choices I could not settle:**
   * `bound_roles.py` still contains `enrol_accounts_when_mfa_is_on` (marked "WPfix", described as test infrastructure for the 0012/0013 upgrade-path test) because `test_rem_0012_0013_upgrade_and_recovery.py` calls it. Whether the original had it is unknown; it is a no-op when the second factor option is off.
   * `scripts/build_handoff_manifest.py` (new at `35b0c31`) still carries a part "I" whose globs name the 0024 files, `docs/onboarding/*.md` and `scripts/onboarding_demo_seed.py`. It is a packaging tool, not application code, and was not run for this task; it will match nothing for those patterns. Whoever builds a 0023-level handoff package must edit it.
5. **Documents were not reverted** (outside the brief's scope) except `docs/CLINICAL_DEPLOYMENT.md`. 20 documents still describe 0024, among them `GEPER_BACKEND_MASTER_REGISTER.md`, the APPROVAL_TRACKER, `DATA11_*` and the DBA runbooks (list in `residual_0024_references.txt`). Separately, six documents in the W5 table (`DEPLOYMENT_SECURITY_HEADERS.md`, `B11_BOUND_ROLE_SUITE_COVERAGE.md`, `DATA11_APPLICATION_CUTOVER.md`, `DATA11_ISOLATION_REVIEW.md`, `DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`, `MIGRATION_0014_0017_DBA_RUNBOOK.md`) differ from their W5 hash because they were edited after W5; they were left as they are.
6. **Two "0023-level" states existed** (row 9). The reconstruction is the W5 state. A hospital DBA package built from the 04:19Z W3 staging holds the older `0023` migration (hash `a17db08a...`).
7. **The base is `35b0c31`.** `HEAD` is `22e66fd` and holds migration 0025 and later application changes; none of those are in the reconstruction.
8. **The patch and the large logs are in the scratchpad only** (paths in sections 4 and 6; the logs' hashes are in the `*_summary_shard*.txt` headers). The scratchpad can be cleared.
9. **Environment limits:** no Docker; `/readyz` not exercised live; scratch clusters were PostgreSQL 16.15 only (the register mentions 15 and 17); the suite ran as root, so the one `LOCAL-ONLY` skip is untested here.

## 8. Files

`docs/review/evidence/onb57/`: `MANIFEST_0023_derived.sha256`, `changed_files.tsv`, `added_lines_in_derived_files.txt`, `w5_hash_check.tsv`, `w5_unmatched_oracle_search.txt`, `w3_package_vs_reconstructed_0023.txt`, `tar_scan_final.txt`, `git_commits_with_migration_0024_or_later.txt`, `static_checks.txt`, `chain_0001_0023_apply.txt`, `chain_0001_0024_apply.txt`, `schema_equivalence_pg_dump.diff`, `schema_equivalence_pg_dump_35b0c31_baseline.diff`, `pytest_clinical_shard{0,1,2}.txt`, `pytest_shard_assignment.txt`, `d_probes_0024_database.txt`, `d1_*`, `d2_*`, `residual_0024_references.txt`, `replay_from_patch.sh`.

Scratchpad (`$S` above): `recon/` (the tree), `ref_35b0c31/`, `recon_vs_35b0c31.patch`, `res_r5_*.txt`, `res_d1_*.txt`, `res_d2_*.txt`, `recon_d/` and `recon_d2/` (the D copies).
