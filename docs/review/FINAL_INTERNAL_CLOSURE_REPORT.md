# GEPER final internal engineering closure report (2026-11-30)

**For the founder.** This is the final deliverable of the internal engineering closure. It states what was done in this last phase, what is verified, what is only fixed, what is blocked and by what, which files changed, which tests actually ran and where, and the completion percentage with its calculation. It is factual and states limits plainly.

**What this document is not.** It is engineering evidence from a sandbox (scratch PostgreSQL 15.20, 16.15, 17.12; one Docker host; two real GitHub Actions runs). **It is not an approval, an independent security assessment, a hospital DBA review, or a clinical, legal or production validation. No approver has approved anything. The software is not ready for hospital deployment or clinical use** (verdicts of `docs/review/FINAL_RELEASE_READINESS_ASSESSMENT.md` unchanged; see `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`).

Evidence files (session scratchpad `verify2/`, outside the repository): `FIN_E.md` (worker E: processing image, ONB-57, ONB-59, OPS-N04), `FIN_G.md` (worker G: application work), `FIN_H.md` (worker H: evidence recheck at HEAD), and the earlier files they cite (`F3.md`, `WC.md`, `WD.md`, `ONB70.md`, `WP15.md`, `INDEPENDENT_VERIFICATION_2.md`), plus the facts of GitHub run 674.

## 0. FINAL FREEZE UPDATE (2026-11-30 (3)): read this first; it supersedes the counts and the ONB-49 / ONB-87 rows below

**Follow-up 2026-12-02:** the Stage 1 reconciliation and the execution plan for the directed work (ONB-41, ONB-51, ONB-64) are in `docs/review/REMAINING_GAPS_EXECUTION_PLAN.md`; no status in this report changed.

Sections 1 onward describe the state at the START of the freeze (HEAD d8589b5, work uncommitted); where they differ from this section, this section governs.

Base: `master` = `d8589b54bc38b433f668c14f6bdc3e0ff8cc118c`. The founder's freeze order authorised the final commit and push once four checks pass; this section records them. Done by one engineer in this session; **no independent verifier was used, and nothing here is claimed as independently verified.**

**CHECK 1, ONB-49 (FIXED AND VERIFIED).** The three read-only review routes (`GET /review/reports/{id}/disagreements`, `GET /review/reports/{id}/review-history`, `POST /review/reports/{id}/presented-artifacts/verification`) answered 200 for unknown or foreign report ids. Change: `clinical/data_access.py` helper `_require_report_exists` (organisation-scoped `SELECT 1 FROM reports WHERE org_id = %s AND id = %s`, one message without the identifier) called AFTER `_require_any_role` in the three DAO methods; `clinical/review_endpoints.py` maps `NotFoundError` to the existing uniform 404 in the two handlers that lacked it. Authorisation is not weakened: the role check stays first (a caller without the role still gets 403 for any id), the lookup is scoped to the caller's organisation (a foreign id equals an invented id, and no information leaves the tenant), and no data is returned that was not returned before. Tests: `clinical/tests/test_onb49_review_unknown_report_ids.py`, 8 passed; negative control (organisation filter removed in memory) 5 failed; regression subset of 257 tests (report review, approval, disagreement, tenant isolation, audit) passed three times: default PostgreSQL 16, bound-roles PostgreSQL 17, bound-roles plus MFA PostgreSQL 15.

**CHECK 2, ONB-55 (FIXED AND VERIFIED, APPLICATION-LEVEL ONLY).** `PlatformAccess.issue_activation_code` refuses the operator_admin who proposed the pending operator (after the second factor, so the refusal is not an oracle). Re-run now: `clinical/tests/test_onb55_proposer_cannot_issue_activation.py` 6 passed on PostgreSQL 16; negative controls (in memory): rule removed 3 failed, rule inverted 4 failed, check before the second factor 1 failed. **The frozen database function `platform_operator_issue_activation` (migration 0024, lines 875 to 903) was inspected and is unchanged: it checks that the operator is `pending_activation` and is a bootstrap origin or has `approved_by` set; it does NOT compare the caller with the proposer, so the database still accepts the proposer. The restriction is NOT enforced in the database; a direct call to the function by a holder of the platform role bypasses it. The refusal writes no audit row (the frozen schema offers no function for it).** No frozen migration was modified.

**CHECK 3, ONB-87 (FIXED AND VERIFIED for the offline switch; real-model inference NOT verified).** `geper/models/hyenadna.py`: `HF_HUB_OFFLINE` or `TRANSFORMERS_OFFLINE` (1, true, yes, on) now stops both `git clone` paths: `install_hyenadna_colab` returns False without cloning and `_load_hyenadna_checkpoint` raises `ModelLoadError` naming the directories to pre-seed, before any download. Pre-seeded local directories are used; online behaviour is unchanged. Tests: `geper/tests/test_onb87_hyenadna_offline_no_git.py`, 22 passed; they call the real loader functions with a planted `git` executable that records any invocation and a `socket.connect` guard, and prove neither is touched offline; negative control (offline guard removed in memory) 12 failed. Related geper tests (checkpoint manifest coverage, calibration status, Dockerfile pins, provenance, secret-scan allow-list): 78 passed together with the new file. **Not claimed: real HyenaDNA weights are absent, so no real-model inference was run; ONB-59 stays PARTIALLY VERIFIED.**

**New finding of the freeze restore test (FIXED in the follow-up packaging commit; not a register row).** `geper/hyena-dna/Dockerfile` was listed in the deployment manifest but is inside `geper/hyena-dna/`, a NESTED Git repository (its own `.git`, remote HazyResearch/hyena-dna) that `.gitignore` also ignores, so a fresh clone lacked the file and `deployment_package_manifest.py verify` failed with `MISSING`. A first attempt (a `.gitignore` exception, commit da5f544) could not work because Git does not track files inside a nested repository. The fix: a byte-identical copy is tracked as `deployment/hyena-dna/Dockerfile` (it also equals the upstream file at the pinned commit d553021), the manifest script and the deployment manifest name that path, the nested repository is untouched, and `.gitignore` is back to ignoring the directory. Nothing builds from that file (the image clones the pinned source in its builder stage), so no build reference changed.

**Final counts.** Register 245 rows: FIXED AND VERIFIED **198**, FIXED 1, FIXED BUT NOT VERIFIED 7, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 9, OPEN **7** (VF-25, VF-26, ONB-41, ONB-51, ONB-53, ONB-64, ONB-72). **Completion: 198 / 203 = 97.5 %** by the same method as before (denominator = register rows minus BLOCKED BY EXTERNAL APPROVAL, BLOCKED BY INFRASTRUCTURE, NOT APPLICABLE, the six founder-decision rows and the six rows that need one more authorised CI run; numerator = FIXED AND VERIFIED). Variants: strict (only external, infrastructure and not-applicable rows removed) 198 / 215 = **92.1 %**; with ONB-51 and ONB-53 kept as engineering rows 198 / 205 = **96.6 %**; keeping the six CI-dependent rows in 198 / 209 = **94.7 %**. Every row weighs the same; the percentage measures the register, not clinical or deployment readiness (**NOT READY**).

**The 5 internal engineering items still in the denominator:** PIPE-12 (FIXED BUT NOT VERIFIED: publisher authenticity, second person on a second network, Evo 2 GPU load, SPiP/R end to end), ONB-82 (FIXED BUT NOT VERIFIED), ONB-57 (**NOT VERIFIED**: no 0023-level artifact exists; 7 of 9 hashed sources are recoverable, `maintenance.py` and `schema.sql` match nowhere), ONB-59 (**PARTIALLY VERIFIED**: the real worker path ran with stubbed weights and a replay-only network; real models absent), VF-25 (OPEN, not reproduced). Nothing else is silently retired. Other limits unchanged: processing image **5.71 GB**; six BLOCKED BY INFRASTRUCTURE rows (VF-10b, AUTH-14b, RPT-13, RPT-13b, ONB-56, AUTH-11); fifteen BLOCKED BY EXTERNAL APPROVAL rows; six founder decisions (briefs in `FOUNDER_DECISION_BRIEFS_FINAL.md`); six rows (VF-06, OPS-N07, TST-N11, ONB-77, ONB-79, ONB-90) need one authorised CI run after the push.

### 0.2 Manifest and package verification (commands; the digests are in the manifest files themselves, not repeated here because this report is listed in one of them)

1. `python scripts/build_staged_migration_package.py --first 14 --last 24 --update-doc docs/review/B4_STAGED_MIGRATION_PACKAGE.md`, then the package built into a scratch directory with `--out DIR --force` and checked with `--verify DIR` and `cd DIR && sha256sum -c SHA256SUMS` (the migrations are unchanged in this freeze, so the migration digests did not move).
2. DATA-11 assessment package: the hash rows of sections 8, 8a and 8b were re-measured in place (two rows for `clinical/data_access.py` changed, as ONB-49 changed that file; no row for a migration changed).
3. `python scripts/deployment_package_manifest.py generate --out docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` and `verify --manifest docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`, then `sha256sum -c` over the same file.
4. `python scripts/build_handoff_manifest.py generate --version ENGINEERING-HANDOFF-2026-11-29-v1 --out docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256`, then `verify`, then `sha256sum -c`; the patterns gained `geper/tests/test_onb87_*.py` and `geper/models/hyenadna.py`.
5. Results: recorded in the pre-commit report of the freeze (all verifiers reported OK; any failure would have stopped the commit). These manifests are integrity records of a local tree, **not** a signed release and **not** independent verification.

### 0.1 Tests and checks actually run in the freeze (one engineer, one sandbox; exit code 0 unless stated)

Environment: Linux sandbox; scratch PostgreSQL clusters 16.15 (port 54900, default mode), 17.12 (54901, `CLINICAL_TEST_BOUND_ROLES=1`) and 15.20 (54902, bound roles plus `CLINICAL_TEST_BOUND_ROLES_MFA=1`), one fresh database per run; `CLINICAL_TEST_DSN=... CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 PYTHONPATH=<repo> python -m pytest -p no:cacheprovider -q -W ignore::DeprecationWarning <files>`. No hospital or production database.

| Check | Result |
|---|---|
| `clinical/tests/test_onb49_review_unknown_report_ids.py` | 8 passed; negative control 5 failed |
| 257-test regression subset (report review, approval, disagreement, tenant isolation, audit) in the three modes | 257 passed in each (233 s, 244 s, 252 s) |
| `clinical/tests/test_onb55_proposer_cannot_issue_activation.py` | 6 passed; negative controls 3, 4 and 1 failed |
| `geper/tests/test_onb87_hyenadna_offline_no_git.py` | 22 passed; negative control 12 failed |
| HyenaDNA-related and allow-list guard tests (`test_onb87_*`, `test_b2_secret_scan_allowlist` (5), `test_pipe12_checkpoint_manifest_coverage`, `test_calibration_status`, `test_ops_n03_dockerfile_pins_hyenadna`, `test_model_version_provenance`) | 78 passed (15 subtests) |
| Final focused set (368 tests): the three founder-batch document-pin files, `test_stab_overnight_data_gates`, `test_w171_compose_and_secrets`, migration tests (`test_onb_db_migration`, `test_stab_migrations_0014_0017`, 0012, 0013), `test_stab_rpt07_release_verifies_integrity`, the ONB-49, 51, 52, 55 and platform no-store tests, the allow-list test, `test_rpt22_manifest_signing`, `test_c3_ci_exclusion_guard` | 368 passed in 153 s (before the documents were last regenerated; the pin and manifest tests are re-run below) |
| `ruff check .` (ruff 0.16.x, whole repository, as the CI job) | All checks passed |
| `mypy --config-file mypy.ini` / `mypy --config-file mypy-wide.ini` | no issues in 14 / 187 source files |
| Eight protected C3 files vs the hashes pinned by `test_c3_ci_exclusion_guard` and vs `git show HEAD:<file>` | all eight equal in both comparisons; the 18 protected test ids are still in `geper/tests/c3_ci_deselected_ids.txt` (18 lines) and the workflow is unchanged |

**Not run (stated, not inferred):** the full clinical suite (6491 tests) after the ONB-49 change (the 257-test regression subset and the 368-test focused set ran instead; the earlier full runs predate ONB-49), the full bound-roles PostgreSQL 17 suite, the geper job on CPU torch, Docker images, any real model. Statements about those rely on the earlier runs recorded below and are not repeated here.

**Release package exclusions:** `logs/` (53 MB, untracked) is not added; the working tree contains no migration, workflow, Dockerfile, `.gitleaksignore`, frontend or clinical-rule change in this freeze; no credential, model cache or test log is in the change set (pattern scan of the diff and the seven new files found none).

**Integrity and tooling in this phase**: see section 0.1 above; manifest and package verification results are in section 0.2.

## 1. Scope and starting state

* Repository `/home/user/GEPER`, branch `c3-ps1-assembly-identity`, `master` equal to HEAD **d8589b5** (`d8589b54bc38b433f668c14f6bdc3e0ff8cc118c`).
* The working tree holds **UNCOMMITTED changes** by workers G (application code, tests, onboarding documents) and E (one documentation section) and by the consolidation worker (records). They stay uncommitted awaiting the founder (section 4). The untracked directory `logs/` is not part of this work and is not listed or included anywhere.
* Starting point of this phase: the register at 240 rows (FIXED AND VERIFIED 186, FIXED 5, FIXED BUT NOT VERIFIED 9, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 5, OPEN 12), the tracker at 152 rows, completion 186 of 201 = 92.5 %.
* GitHub: **run 673** (id 46327284609, commit 37f08ad, 2026-11-30T00:10Z): 6 of 9 jobs green, concluded FAILURE. **Run 674** (id 46363701677, commit 12fc496, tree identical to e068b38): 8 of 9 jobs green; the `geper/ pytest` job failed on two tests (section 7). The content of 12fc496 equals HEAD except `.gitleaksignore` and three documents or manifests (4 files, 11 lines). **No further run is authorised.**
* Rules kept: no git write commands (no add, commit, push, stash, checkout, reset, clean), no CI action, the eight protected C3 files untouched, nothing deleted, no migration, no Compose, workflow or Dockerfile edit.

## 2. What was done in this phase

| Item | Action | Evidence file | Result |
|---|---|---|---|
| Run 674 | read all nine job logs; classified each job | FIN_H.md section 3; run 674 | 8 of 9 green; `geper/` job red on 2 allow-list guard tests (my commit-prefixed `.gitleaksignore` entry); recorded as ONB-90 and in ONB-77 |
| `.gitleaksignore` correction (d8589b5) | entry changed to the short path:rule:line form; checked locally | FIN_H.md section 1 | guard test 5 passed; gitleaks 8.30.1 `no leaks found` over 500 commits; NOT confirmed on GitHub |
| OPS-N04 (processing image) | built the image from `git archive HEAD` with the hash-pinned lock | FIN_E.md section 2 | exit 0, 8m25s, 5.71 GB, `--require-hashes`, 122 pins; FIXED AND VERIFIED |
| ONB-59 (real engine path) | ran the 35 replacement tests in the image; ran real API, queue, worker, `main.py` into the Docker clinical DB with organisation binding | FIN_E.md section 3 | 35 passed; A has 1 run, 1 VCF, 1 interpretation, 1 report, B has 0; cross-organisation negative control passed; replay-only network; PARTIALLY verified, stays NOT VERIFIED for real models |
| ONB-87 (new) | recorded the HyenaDNA loader `git clone` offline gap seen in that run | FIN_E.md sections 3.3, 3.5 | recorded here as OPEN; FIXED AND VERIFIED in the final freeze (section 0) |
| ONB-57 | searched every reachable source for a 0023-level image or hash-equal tree | FIN_E.md section 1 | none exists; stays NOT VERIFIED with the exact missing artifact |
| ONB-52 | implemented enrolment without `org_id` (resolver with the login rules) | FIN_G.md section 2 | 19 tests; negative controls; FIXED AND VERIFIED |
| ONB-55 | application rule: the proposer cannot issue the activation code | FIN_G.md section 3 | 6 tests; negative controls; FIXED AND VERIFIED with a stated residual (DB function unchanged, refusal not audited) |
| ONB-42 | bootstrap CLI prints the next-step line (third operator_admin) | FIN_G.md section 8 | tested; FIXED AND VERIFIED |
| ONB-63 | analysed; docstring coupling paragraph | FIN_G.md section 4 | closed as NOT APPLICABLE (advisory by design) |
| ONB-49 | analysed; patch prepared, not applied (file outside the allowed list) | FIN_G.md section 5 | recorded here as OPEN; patch applied and tested in the final freeze: FIXED AND VERIFIED (section 0) |
| ONB-53, ONB-51 | analysed; test pinning the audit facts; briefs | FIN_G.md sections 6, 7 | OPEN, founder decisions (F-43, F-44) |
| VF-25 | three ordered bound + MFA runs | FIN_G.md section 1 | not reproduced; root cause not proven; stays OPEN with a triage instruction |
| ONB-69, ONB-80 | stress loops in a log file | FIN_H.md section 4 | 60 of 60 idle; 30 of 30 under load; FIXED AND VERIFIED (finite runs, not proof) |
| VF-24, ONB-84, ONB-85, TST-N05 | matched claims to log lines of run 674 | FIN_H.md section 3 | FIXED AND VERIFIED (TST-N05 with a caveat) |
| Non-root reproduction | the two server-log tests as user postgres (uid 102), cwd clinical/ | FIN_H.md section 4 | 2 passed, 1 skipped (LOCAL-ONLY) |
| Integration recheck | 851-test group, geper 442, shared 43, emulated S3/DR 91 + 70 | FIN_H.md section 6 | all passed on a pristine d8589b5 copy |
| Six infrastructure rows | re-examined what is locally testable | FIN_H.md section 5 | all stay BLOCKED BY INFRASTRUCTURE with the precise dependency |
| 18 protected C3 tests | re-verified the exclusion, the guard and the hashes | FIN_H.md section 2 | unchanged (section 6) |
| Records (this worker) | register, reconciliation 22, stabilization 33, tracker, external list, mission report addendum, `docs/PROCESSING_DEPLOYMENT.md` (two outdated sentences), this report | FIN_CONSOL.md | counts recomputed by script (section 10) |

## 3. Every remaining item, in three groups

Counts after this phase (superseded by section 0 for the final state): register **245 rows** = FIXED AND VERIFIED 196, FIXED 1, FIXED BUT NOT VERIFIED 7, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 9, OPEN 9. **FINAL (section 0): FIXED AND VERIFIED 198, OPEN 7, the other counts unchanged.**

### 3.1 VERIFIED (closed in this phase or confirmed by it)

| Id | Status | One-line reason and limit |
|---|---|---|
| OPS-N04 | FIXED AND VERIFIED | image rebuilt from the committed tree with `--require-hashes`, 122 pins (built under a proxy CA via a scratch Dockerfile copy; digest not stable evidence; CI workflow hashing not re-examined) |
| TST-N05 | FIXED AND VERIFIED | toolchain tests ran and were required in the kim job (run 674: 1450 passed, 4 skipped); caveat: only bwa equals the shipped pin, freebayes 1.3.6 and minimap2 2.24 are not the shipped builds |
| VF-24 | FIXED AND VERIFIED | both server-log tests passed in the clinical job of run 674 |
| ONB-84, ONB-85 | FIXED AND VERIFIED | run 674: server-log tests passed; the root-only test is skipped with `LOCAL-ONLY:` (local-only by design, it can never run on GitHub) |
| TST-N06, TST-N07 | FIXED AND VERIFIED (stay) | hygiene switches ON and 30 bridge tests passed again in run 674 |
| ONB-69, ONB-80 | FIXED AND VERIFIED | 60 of 60 idle and 30 of 30 loaded runs, in a log file; finite runs |
| ONB-37 | FIXED AND VERIFIED | the documented commands ran as written (WC.md); no independent reader of the documents |
| ONB-42 | FIXED AND VERIFIED | CLI next-step line, tested; naming the third operator is a hospital act |
| ONB-52 | FIXED AND VERIFIED | 19 tests in three modes, negative controls |
| ONB-55 | FIXED AND VERIFIED | application-only; the frozen DB function still accepts the proposer; the refusal is not audited without a migration |
| ONB-63 | NOT APPLICABLE | advisory by design (nothing fixed, no action owed) |
| ONB-74 | FIXED AND VERIFIED (stays) | as implemented; the founder's confirmation is not recorded (F-38) |
| ONB-86, ONB-88, ONB-89 | NOT APPLICABLE | evidence records of this phase, no action owed |

### 3.2 FIXED BUT NOT VERIFIED, NOT VERIFIED, FIXED, or OPEN engineering (internal; not blocked by a third party)

| Id | Status | One-line reason | Exact missing dependency |
|---|---|---|---|
| OPS-N07 | FIXED BUT NOT VERIFIED | 8 of 9 jobs green in run 674; the nine have never been green together | one authorised run after d8589b5 with the `geper/` job green (F-41) |
| TST-N11 | FIXED BUT NOT VERIFIED | mypy 14 and 187 files and ruff verified on GitHub; gitleaks file changed in d8589b5 | the same confirming run (F-41) |
| VF-06 | FIXED BUT NOT VERIFIED | gitleaks green on 12fc496's file (835 commits); the d8589b5 entry form has not run on GitHub | the confirming run (F-41); the reviewer line of `.gitleaksignore` is blank (founder, S-07) |
| ONB-77 | FIXED BUT NOT VERIFIED | records runs 673 and 674 | the confirming run (F-41) |
| ONB-79 | FIXED BUT NOT VERIFIED | original finding verified on GitHub; entry form changed | the confirming run; reviewer line |
| ONB-90 | FIXED BUT NOT VERIFIED | `geper/` job red in run 674, fixed in d8589b5, guard 5 passed locally | the confirming run (F-41) |
| PIPE-12 | FIXED BUT NOT VERIFIED | no weight is publisher-authenticated; second review on the same machine | publishers, a second person on a second network (external, X-08) |
| ONB-82 | FIXED | documentation response to an upstream PostgreSQL `pg_restore` defect; not further verifiable | none (upstream defect; no independent reader) |
| ONB-57 | NOT VERIFIED | older application image against a 0024 database never run | **the previous release's image (deployed at 0023) or a hash-equal 0023 source tree: none exists** (7 of 9 W5 hashes recoverable; `clinical/maintenance.py`, `clinical/schema.sql` match nowhere; GHCR listing refused 403); rollout order stated: migrate first, then the new application (F-40) |
| ONB-59 | NOT VERIFIED (PARTIALLY verified) | real engine with real models not run | model weights (absent from the image); the 17 evidence stages (off); a full-engine network capture or live network; main.py start-up probes run as shipped; signing in the worker run; peak memory (I-17) |
| ONB-87 | FIXED AND VERIFIED (final freeze, section 0) | was: the loader ran `git clone` even with `HF_HUB_OFFLINE=1`; now offline mode never starts Git and fails clearly | real weights still have to be pre-seeded by their owner (E-28); real-model inference offline NOT run |
| VF-25 | OPEN | not reproduced in 3 ordered runs; root cause not proven | a recurrence, with `data_access._STAFF_MFA_MANDATORY` logged at fixture setup (E-29 also asks for a full bound-roles PG17 run) |

### 3.3 BLOCKED

**A. Needs a founder authorisation or decision (not an external approval)**

| Id | Status | One-line reason | Exact missing dependency |
|---|---|---|---|
| ONB-49 | FIXED AND VERIFIED (final freeze, section 0) | was: three review routes answered 200 for unknown ids (no data disclosed); now a uniform 404, role check first | none (F-42 is satisfied by the founder's freeze order) |
| ONB-53 | OPEN | retention-policy routes not built; DB support exists; risk: retention shortened to 1 day | founder with Clinical decides A, B or C (F-43) |
| ONB-51 | OPEN | policy `platform_read` hides the hospital-side `invitation_accepted` row; the break-glass row is visible once an operator exists | founder or assessor decision; a migration to change (F-44) |
| ONB-41 | OPEN | operator credential tables readable by the unbound platform process | founder or DBA decision (F-37) |
| ONB-64 | OPEN | no Origin or CSRF check on the tenant app (SameSite=Strict is the control) | founder decision (information item) |
| ONB-72 | OPEN | resolution of the 18 protected C3 tests excluded in CI | founder decision (F-17) |
| VF-26 | OPEN | the protected test pins content-hash version 2, code writes 3 | founder decision; the file is protected (F-17) |

Briefs for ONB-41, 51, 53, 55 residual, 64, 72, 74 and VF-26 are in `docs/review/FOUNDER_DECISION_BRIEFS_FINAL.md`.

**B. Needs one authorised CI run:** OPS-N07, TST-N11, VF-06, ONB-77, ONB-79, ONB-90 (listed in 3.2; one run, tracker F-41).

**C. BLOCKED BY INFRASTRUCTURE (6)**

| Id | Exact dependency |
|---|---|
| VF-10b | a real versioned Object Lock bucket with KMS and a second replica bucket or AWS Backup vault, then `run_artifact_store_contract.py contract` and `dr_verify_artifacts.py verify` (emulated runs: 91 + 70 passed, moto server contract 9 per lock mode, V3 48 passed; labelled EMULATED, not real S3) |
| AUTH-14b | the mail adapter is not built; needs a reset-flow decision and an approved outbound channel (SMTP relay or e-mail API) |
| ONB-56 | the same outbound channel; the `handover` default works and is tested |
| RPT-13, RPT-13b | a delivery channel, recipient contact data, an overdue service level and a worklist owner (the server side is built and re-tested) |
| AUTH-11 | the hospital's approved reverse-proxy configuration (the header recipe was verified against a real nginx 1.27 stand-in, not re-run) |

**D. BLOCKED BY EXTERNAL APPROVAL (15)**

| Id | Party (EXTERNAL_ONLY item) |
|---|---|
| ONB-61, DATA-11 | hospital DBA review and execution approval of 0014 to 0024 (X-01) |
| ONB-60, DATA-11 | independent security assessment (X-02) |
| VF-17, RPT-02, VF-13b, PIPE-18, CL-19 | Clinical (X-03) |
| VF-15, VF-18, RPT-01, ONB-75 | Legal/Privacy (X-04); VF-15 and VF-21 also X-12 |
| VF-09 | model publishers and a second reviewer (X-08) |
| D-09b | the hospital's named custodians (X-09) |
| VF-21 | Legal/Privacy and the founder (X-12) |

## 4. Changes made and files affected

**All of the following are UNCOMMITTED, awaiting the founder's approval (tracker F-46).** `logs/` is excluded. The list is `git status --short` at the end of this phase plus this report.

**Application code (4, worker G)**

* `clinical/data_access.py` (ONB-52 resolver; ONB-52 audit organisation fallback), `clinical/auth_endpoints.py` (optional `org_id` in the enrolment request), `clinical/platform_access.py` (ONB-55 rule), `clinical/platform_bootstrap.py` (ONB-42 next-step line).

**Tests (5)**

* modified: `clinical/tests/bound_roles_classification.py` (ONB-52 module registered as MFA-exempt), `clinical/tests/test_w171_compose_and_secrets.py` (docstring paragraph only, ONB-63).
* new: `clinical/tests/test_onb51_platform_audit_visibility.py` (2 tests), `clinical/tests/test_onb52_enrolment_without_org.py` (19), `clinical/tests/test_onb55_proposer_cannot_issue_activation.py` (6 plus the ONB-42 CLI test).

**Documents (modified 16, new 2)**

* onboarding (G, E): `docs/onboarding/AUTHENTICATION_AND_ORGANISATION_RESOLUTION_FLOW.md`, `HOSPITAL_ADMINISTRATOR_GUIDE.md`, `MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` (E: section 10.7, ONB-57), `OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md`, `ORGANISATION_MANAGEMENT_API.md`, `PLATFORM_OPERATOR_GUIDE.md`, `STAFF_ADMINISTRATION_API.md`, `TENANT_PLANE_KNOWN_LIMITATIONS.md`.
* records (this worker): `GEPER_BACKEND_MASTER_REGISTER.md`, `GEPER_DECISION_RECONCILIATION.md` (section 22), `GEPER_BACKEND_STABILIZATION_REPORT.md` (section 33), `docs/review/APPROVAL_TRACKER.md` (section 16, rows F-41 to F-46, E-28, E-29), `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`, `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` (addendum 2026-11-30 (2), sections D and F), `docs/review/FINAL_RELEASE_READINESS_ASSESSMENT.md` (banner), `docs/PROCESSING_DEPLOYMENT.md` (two outdated sentences replaced with the dated facts; nothing else).
* new: `docs/review/FOUNDER_DECISION_BRIEFS_FINAL.md` (G), `docs/review/FINAL_INTERNAL_CLOSURE_REPORT.md` (this report).

Not touched: migrations, `schema.sql`, Compose files, workflows, Dockerfiles, `geper/**`, `kim_pipeline/**`, the eight protected C3 files. The manifests and hash tables (`DEPLOYMENT_PACKAGE_SHA256.txt`, the handoff manifest) were NOT regenerated: the documents above changed, so their `verify` commands will report changes until the coordinator regenerates them.

## 5. Tests actually executed

**On GitHub (real runs)**

| Run | Job | Result |
|---|---|---|
| 673 (37f08ad) | mypy, ruff, geper, shared, deployment, pip-audit green; kim, gitleaks, clinical red | geper `6186 passed, 26 skipped, 50 deselected`; clinical `2 failed, 6463 passed, 1 error` (details in the mission report addendum) |
| 674 (12fc496) | kim_pipeline | `1450 passed, 4 skipped` |
| 674 | clinical (PostgreSQL 16.15 service, unprivileged runner) | `6465 passed, 1 skipped, 12301 warnings in 2874.24s` (47m54s) |
| 674 | geper/ pytest | `2 failed, 6184 passed, 26 skipped, 50 deselected` (the two allow-list guard tests); hygiene switches ON, environment verification 17 passed |
| 674 | mypy (14 and 187 files), ruff, pip-audit (3 x `No known vulnerabilities found`), shared, deployment files (guard-script tests 39 passed, 4 skipped), gitleaks (835 commits, no leaks) | all success |

**Locally (this phase; scratch PostgreSQL, no GitHub)**

| By | Environment | Command or scope | Result |
|---|---|---|---|
| G | default, PostgreSQL 16.15, fresh DB | full `pytest clinical/tests` | 6491 passed, 2 skipped, 0 failed (3116 s) |
| G | bound roles + MFA, PostgreSQL 15.20 | full `pytest clinical/tests` | 6491 passed, 2 skipped, 0 failed (3520 s) |
| G | bound roles, PostgreSQL 17.12 | structural subset (2557 tests) | 2556 passed, 1 skipped (1315 s) |
| G | bound roles + MFA, PostgreSQL 15.20 | structural subset | 2556 passed, 1 skipped (1370 s) |
| G | PG16 / PG17 / PG15 | the new modules alone | 19 + 8 passed; 19 passed; 19 passed |
| G | VF-25 | three ordered bound + MFA runs (PG15.20) | 248 passed, 1 skipped; 2556 passed, 1 skipped; 6491 passed, 2 skipped |
| G | local | ruff `check --no-cache .`; mypy.ini (14) and mypy-wide.ini (187) | all clean |
| H | pristine d8589b5 copy, PG16.15 | 851-test group (migration, tenant isolation, authentication, MFA, audit, report signing and retraction, privileges, bound-role harness) | 851 passed, 0 failed, 0 skipped (297 s) |
| H | same | geper report-integrity group (11 files); `shared/tests` | 442 passed (45 s); 43 passed |
| H | same | emulated S3/DR; policy tests; moto server contract | 91 passed; 70 passed; rc 0 (9 per lock mode; V3 48 passed) |
| H | same | `test_b2_secret_scan_allowlist.py`; gitleaks 8.30.1 | 5 passed; 500 commits, no leaks |
| H | postgres uid 102, cwd clinical | the two server-log tests + w171 root-only | 2 passed, 1 skipped (LOCAL-ONLY) |
| H | PG16.15 loops | ONB-69; ONB-80 (6 CPU busy loops, load 4.0 to 9.5) | 60 of 60; 30 of 30 |
| E | Docker, PostgreSQL 16.15, processing image | migrate + verify as uid 10002; replacement harness; protected-file group; real API, queue, worker, engine path | version 24 OK twice; 35 passed (90 subtests); 100 passed, 17 errors (the documented protected ids); job complete, A 1/1/1/1, B 0/0/0/0 |
| consolidation | no database | `test_stab_founder_batch1_report_rules.py`, `test_stab_founder_batch2_two_person.py`, `test_stab_founder_batch3_perimeter_and_privacy.py`, `test_stab_overnight_data_gates.py`, `test_w171_compose_and_secrets.py` after the document edits | 109 passed, 34 skipped (the DB tests skip: `CLINICAL_TEST_DSN` unset), 0 failed; `geper/api/tests` processing-document tests 52 passed, 7 skipped |

Earlier evidence still cited: F3 (full clinical suite in three modes, 6464 / 6464 / 6463 + one flake fixed afterwards, before G's changes), WC (Docker validation 394 PASS, 0 FAIL on PostgreSQL 15.20, 16.15 and 17.12; backup, restore, PITR and the DR drill on 15/16/17), F1 (migration grid 9 x 1401 passed, 1 skipped).

**Limits stated plainly.** A FULL bound-roles run on PostgreSQL 17 was NOT re-run after G's changes (only the structural subset). G's code changes are uncommitted and have not run on GitHub. No torch exists in H's VM, so the protected harness and the replacement harness reach their real-torch outcome only in the image (E) and in F2/C2. The geper, shared and kim suites were not re-run after G's changes (G did not touch those directories).

## 6. The 18 protected C3 tests and the eight protected files

* The 18 ids are deselected in `.github/workflows/pytest.yml` (lines 459 to 476: exactly 18 `--deselect` options, equal as a set to `geper/tests/c3_ci_deselected_ids.txt`; no other deselect; a naive grep finds 20 because two comment lines mention `--deselect`). The guard `geper/tests/test_c3_ci_exclusion_guard.py`: **12 passed** (including the id-to-replacement pairing).
* Run WITHOUT deselects in the shared environment (no torch): 1 failed + 17 errors in 15.89 s, every one `ModuleNotFoundError: No module named 'torch'`; same as the F2/C2 baseline. The replacement harness `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py` (35 tests): 7 passed, 1 failed, 27 errors with a PG16 DSN in that environment (all 28 are the torch import); **35 passed inside the processing image with real torch** (E) and in F2/C2.
* **Hashes unchanged: 8 of 8 OK before and after every worker's run** (`sha256sum -c` against the baseline; `git status` shows no change to them).
* **Nothing hidden:** no `mark.skip`, `xfail`, `skipTest`, `unittest.skip`, `importorskip`, `pytest.skip` or `deselect` in the protected test, the replay module or the driver. The deselect is explicit by id and tracked OPEN (ONB-72, owner the founder). The 17 errors in the image are the documented protected ids (`sample_identity_missing`), identical to `C3_REPLACEMENT_HARNESS.md`.
* **Note on `geper/tests/conftest.py`** (new since 903cade, +58 lines): an autouse session fixture that pins a per-session manifest-signing key directory so that the protected harness's `setUpClass` subprocess can sign (RPT-22). It adds no skip or deselect; disclosed for completeness.

## 7. The `.gitleaksignore` correction at d8589b5

* **Finding (run 674, `geper/` job):** `geper/tests/test_b2_secret_scan_allowlist.py::test_every_entry_is_a_path_rule_line_fingerprint_of_an_existing_line` and `::test_the_allow_listed_lines_hold_no_high_confidence_credential_shape` failed. Cause: the entry added for ONB-79 used the commit-qualified fingerprint form (commit:path:rule:line), which the guard does not accept (it accepts path:rule:line of existing lines). A test-versus-config inconsistency written by the coordinator; the literal is a synthetic passphrase, not a credential.
* **Fix (d8589b5):** the entry now uses the short form. **Local evidence:** the guard test passes (5 passed); gitleaks 8.30.1 `detect --source /home/user/GEPER --redact`: 500 commits scanned, no leaks found. The same scan with `--no-git` shows 12 generic-api-key findings because fingerprints then carry the absolute scan path; that is not the CI mode.
* **Not confirmed on GitHub** (no further run authorised). The gitleaks job passed in run 674 with 12fc496's version of the file (835 commits, no leaks). The reviewer line of `.gitleaksignore` is blank (founder, S-07). Rows: ONB-90, ONB-79, VF-06, OPS-N07, TST-N11, ONB-77 stay FIXED BUT NOT VERIFIED.

## 8. Integration recheck

Code state: since 35b0c31 there is no change to `clinical/*.py` (apart from worker G's uncommitted files), migrations, `geper/review`, `geper/api`, `shared`, Compose files, Dockerfiles, `clinical/artifact_store.py`, `scripts/dr_*` or `clinical/migrate.py` (checked by H against git). C2.md and F2.md predate 35b0c31, so F3, WC and run 674 carry their validity.

| Area | Evidence and date | Result | Limit |
|---|---|---|---|
| Migration compatibility | H 2026-11-30 (851 group incl. test_onb_db_migration, vf08, verify_data11 rollback, stab_migrations_0014_0017, w151); F1 2026-11-29 grid 9 x 1401 passed on PG 15/16/17; run 674 clinical 6465 passed; E: migrate + verify to version 24 inside the processing image | passed | hospital DBA approval not obtained; ONB-57 NOT VERIFIED |
| Tenant isolation | H (test_onb_http_cross_tenant, dao_cross_tenant, b11 census); F3; run 674; E (cross-organisation job refused, B has 0 rows) | passed | ONB-49 (info), ONB-41 residual |
| Authentication | H (login, w9 harness, auth12); loops 60/60 and 30/30; G ONB-52 | passed | finite loops |
| MFA | H (w164, auth15); F3 mode 3; G bound + MFA PG15 6491 passed | passed | VF-25 not reproduced, root cause unproven |
| Audit | H (w120, w121, w173, data14, auth05, onb_db_audit); run 674 | passed | ONB-55 refusal not audited; ONB-51 visibility |
| Report integrity and signing | H geper group 442 passed, shared 43; run 674 geper job 6184 passed (+2 guard failures only, unrelated); E: 35 harness tests in the image | passed | signing is not part of the real worker run (ONB-59) |
| Worker permissions / bound roles | H (privileges, roles, harness); F3 modes 2 and 3; G structural subset bound PG17 2556 passed; E: worker DSN sees only its organisation | passed | **full bound-roles run on PG17 not re-run after G's changes** |
| Docker | run 674 deployment job; WC 2026-11-30 (394 PASS on PG 15.20/16.15/17.12); E 2026-11-30 (processing image built and run, VF-16 facts, three services healthy) | passed | one Docker host; no TLS proxy, browser, managed DB or PgBouncer; H did not run Docker |
| PostgreSQL 15 / 16 / 17 | F1 grid; F3 (16, 17, 15); WC (Docker on all three); G (16 default, 17 bound subset, 15 bound + MFA) | passed | scratch clusters and one Docker host |
| Backup / restore | H 2026-11-30 w6 in-process 91 passed; WC 2026-11-30 (91 passed on 15.20, 16.15, 17.12; restore of a post-0024 dump) | passed | `pg_restore` crashes on some corrupted archives (ONB-82, upstream) |
| DR | H (emulated bucket, 91 + 70 passed, moto server rc 0); WC (dr_drill 200 reports OK) | passed on an EMULATOR | real replication, KMS, Object Lock = VF-10b (blocked) |

## 9. Remaining external-only blockers

* Everything only an external party can close is in **`docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`** (hospital DBA review and approval of 0014 to 0024, independent security assessment, Clinical, Legal/Privacy, real S3 with Object Lock and KMS, the hospital proxy, a notification channel, model publisher authenticity, custodians, a hospital-like platform and the real models). Nothing in it has been approved or decided by any named party.
* **Three founder items that need an authorisation:**
  1. **One confirming CI run after d8589b5** (tracker F-41): to see nine of nine jobs green and confirm the `.gitleaksignore` form; the head commit's message must not contain the skip-marker text (ONB-83); engineering never pushes.
  2. **Authorise `clinical/review_endpoints.py`** for the ONB-49 patch (F-42); the patch text is in `FIN_G.md` section 5 and is untested.
  3. **Review and commit the uncommitted work** of workers E and G and these records (F-46); the manifests and hash tables are regenerated by the coordinator afterwards.
* Founder decisions with briefs: ONB-41, ONB-51, ONB-53, ONB-55 residual, ONB-64, ONB-72, VF-26 and the confirmation of ONB-74 (tracker F-37, F-38, F-43 to F-45, F-17).

## 10. The completion percentage and its calculation

Method unchanged (WP15 and 2026-11-29): the denominator removes rows outside the engineering target, rows waiting for a founder decision and rows that need one more authorised CI run; the numerator counts FIXED AND VERIFIED only.

| Step | Rows | Count |
|---|---|---|
| Register rows (114 + 41 + 90) | all | **245** |
| minus BLOCKED BY EXTERNAL APPROVAL | RPT-01, RPT-02, DATA-11, VF-09, VF-13b, VF-15, VF-17, VF-18, VF-21, PIPE-18, CL-19, D-09b, ONB-60, ONB-61, ONB-75 | -15 |
| minus BLOCKED BY INFRASTRUCTURE | RPT-13, AUTH-11, VF-10b, AUTH-14b, RPT-13b, ONB-56 | -6 |
| minus NOT APPLICABLE | ONB-38, 62, 63, 65, 76, 83, 86, 88, 89 | -9 |
| = strict denominator | | **215** |
| minus founder decisions (6) | VF-26 (protected file), ONB-41 (credential check in DB: founder or DBA), ONB-51 (only a migration changes the policy), ONB-53 (retention routes: founder with Clinical), ONB-64 (CSRF/Origin: founder information item), ONB-72 (the 18 deselected protected tests) | -6 |
| minus rows that need one more authorised CI run (6) | VF-06, OPS-N07, TST-N11, ONB-77, ONB-79, ONB-90 | -6 |
| = **denominator** | | **203** |
| **numerator** (FIXED AND VERIFIED) | 106 + 26 + 64 | **196** |

**Completion = 196 / 203 = 96.6 %** (WP15: 186 / 201 = 92.5 %; 2026-11-29: 178 / 195 = 91.3 %).

**Variants.** Strict, only external, infrastructure and not-applicable rows removed: 196 / 215 = **91.2 %** (WP15 strict: 186 / 214 = 86.9 %). With ONB-51 and ONB-53 kept in the denominator as engineering rows (the WP15 founder list of four): 196 / 205 = **95.6 %**. Keeping the six CI-dependent rows in as well: 196 / 209 = 93.8 %.

**Why the figure moved.** Ten rows became FIXED AND VERIFIED on new evidence (OPS-N04, TST-N05, VF-24, ONB-37, 42, 52, 55, 69, 84, 85); ONB-51 and ONB-53 left the engineering denominator because the evidence turned them into decisions; one row (ONB-90) was added and excluded as CI-dependent; three evidence records (ONB-86, 88, 89) were added as NOT APPLICABLE; ONB-63 became NOT APPLICABLE.

**Caveats.** Every row weighs the same; the exclusions of founder decisions are a choice of method and the percentage rises when decisions are moved out; several FIXED AND VERIFIED rows carry a stated residual (ONB-55 application-only, TST-N05 one matching pin, ONB-37 no independent reader, ONB-69 and ONB-80 finite runs, OPS-N04 built under a proxy CA); G's code is uncommitted and has not run on GitHub; **two GitHub Actions runs are not a green CI, and the nine jobs have never been green together**; the percentage measures the register, not clinical or deployment readiness, which is NOT READY.

**(Superseded by section 0: ONB-49 and ONB-87 are closed; 5 remain.) The 7 remaining internal engineering items in the denominator at the start of the freeze, by id:** PIPE-12, ONB-82, ONB-57, ONB-59, VF-25, ONB-49, ONB-87 (statuses and missing dependencies in section 3.2 and 3.3.A). The excluded founder-decision rows (6) and CI-dependent rows (6) are listed in the table above.
