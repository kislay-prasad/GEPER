# GEPER remaining gaps: Stage 1 verification, reconciliation and execution plan (2026-12-02)

**Status of this document:** Stage 1 of the "Remaining Gaps Closure & Execution Plan" directive of 2026-12-02. It records what was VERIFIED in the repository, what the founder decision state is, and the implementation plan. **No code, migration, test or workflow was changed in this stage; nothing was committed, pushed or run on GitHub.** Where a fact could not be verified from the repository it is marked UNVERIFIABLE.

## 1. Repository verification (actual state, read with git)

| Fact | Verified value |
|---|---|
| Branch | `c3-ps1-assembly-identity`; `origin/master`, GitHub `master` and local `HEAD` are all `2a5f002ead5c027845528f03283691dc67b1fe11` |
| The two commits the directive mentions | `d8589b5` is an ancestor of `2a5f002`; they are not in conflict. d8589b5 (the `.gitleaksignore` fix) was the master tip when the final freeze started; four commits followed (below) |
| Commits since d8589b5 | `40ab644` (2026-11-30, the final freeze: ONB-49, ONB-87, ONB-52, ONB-55, records, `[skip ci]`); `aa0b17f` (2026-11-30, empty commit that triggered the one authorised run); `da5f544` (2026-11-30, first packaging attempt: `.gitignore` only, did not work); `2a5f002` (2026-12-01, the working packaging fix: byte-identical copy at `deployment/hyena-dna/Dockerfile`) |
| GitHub Actions runs on those commits | run 675 (id 46401844104, `aa0b17f`): 9 of 9 green; run 676 (id 46408504516, `da5f544`): 9 of 9 green; run 677 (id 46758417047, `2a5f002`): 9 of 9 green. Earlier: run 673 (6 of 9), run 674 (8 of 9) |
| Working tree | clean except the untracked `logs/` (never committed). Before this stage's edits `git status` showed only `?? logs/` |
| Migrations in the repository | `0001` to `0024` (`clinical/migrations/`); rollbacks `0014` to `0024`; **there is no `0025`** (the number appears only in `FOUNDER_DECISION_BRIEFS_FINAL.md` as a proposal) |
| Register | 245 rows: FIXED AND VERIFIED 198, FIXED 1, FIXED BUT NOT VERIFIED 7, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 9, OPEN 7; completion 198 / 203 = 97.5 % (method: `FINAL_INTERNAL_CLOSURE_REPORT.md` section 0) |
| Tracker | `docs/review/APPROVAL_TRACKER.md` had 160 rows (counted by script: F 46, C 19, L 12, DB 20, S 8, I 17, V 5, Q 4, E 29, no duplicate id); after this stage 164 (F 50) |

## 2. Founder decision state (authoritative reading, with the source of each statement)

The directive of 2026-12-02 (the message that started this stage) is the latest explicit founder statement and is treated as authoritative. It is **not** a repository file; the exact time of that message is UNVERIFIABLE from git, so the date 2026-12-02 is the date of this session.

| Item | State before the directive (register / briefs) | State after the directive (this document) |
|---|---|---|
| ONB-41 operator credential tables | OPEN; brief recommended A (accept the residual) | **Directed for implementation** as a database-level credential-access redesign (Option B or C of the brief; the choice between them is part of the Stage 3 design review). Tracker F-37 |
| ONB-51 platform audit visibility | OPEN; brief recommended A | **Directed for implementation**: the narrow Option B (one action, one invitation kind). Tracker F-44 |
| ONB-64 tenant Origin/CSRF protection | OPEN; brief recommended B | **Directed for implementation**: Option B (Origin and Sec-Fetch-Site rule, `CLINICAL_ALLOWED_ORIGINS`). Tracker F-47 (new) |
| ONB-55 database-level residual | OPEN as a decision (F-45); application rule FIXED AND VERIFIED | **Stays open.** The application rule is closed; the database function still accepts the proposer and the refusal is not audited. The directive does not request the migration, so no change is planned |
| ONB-53 retention-policy routes | OPEN decision (F-43) | no directive; stays OPEN |
| ONB-72, VF-26 | OPEN decisions (the 18 protected C3 tests; the stale version-2 pin) | no directive; stay OPEN; had no tracker row, now F-48 and F-49 |
| ONB-74 | FIXED AND VERIFIED; founder confirmation not recorded (F-38) | unchanged |
| ONB-49, ONB-87, the packaging fix, the one-run-per-fix rule | recorded in `FINAL_INTERNAL_CLOSURE_REPORT.md` but without an approval log | recorded in the new tracker row F-50 with the commit SHAs and run ids; approval DATES are those of the commits and runs because the message times are not in the repository |

**F-41 is already used.** F-41 authorised one run "after the commit d8589b5". That run was executed (the freeze run 675 on `aa0b17f`), and two further runs (676, 677) were separately authorised by the founder's packaging messages. The directive says "F-41 authorizes exactly one confirming run"; the repository shows F-41 consumed. This stage therefore treats the directive itself as the authority for **one further** run after the Stage 3 and 4 fixes, and records it as such (F-50). A run can only start with a push, and the directive forbids a push without separate authorisation; the run therefore **cannot be started by this plan alone** (stated limitation, section 7).

**Decisions after the Stage 1 review (2026-12-02):** ONB-41 Option B approved; ONE shared migration 0025 for ONB-41 and ONB-51 approved, **conditional on 0024 being independently assessed first**: engineering may write and rehearse 0025 on scratch clusters, but it must not be applied or released before that assessment exists. The Stage 1 documents were approved for a local commit only (no push, no CI). Stage 3 proceeds with ONB-64 alone and stops for review.

## 3. Items in the directive that are already done (verified in the repository, not to be rebuilt)

| Directive item | What exists | Register status | Evidence in the repository |
|---|---|---|---|
| RPT-06 durable disagreement acknowledgment and resolution | migration `0014_report_review_workflow.sql` (two append-only tables), DAO methods, routes | FIXED AND VERIFIED | the tests named in the register row RPT-06 (not re-listed here); rollback `0014_report_review_workflow.rollback.sql` exists; `test_onb49_review_unknown_report_ids.py` covers the review routes |
| RPT-21 rejection or return with reasons, correction history | same migration `0014` | FIXED AND VERIFIED | the tests named in the register row RPT-21; same rollback |
| RPT-11 retraction notification delivery, acknowledgment, completion | migration `0015_retraction_notification_worklist.sql`, rollback `0015` | FIXED AND VERIFIED | the tests named in the register row RPT-11; rollback `0015_retraction_notification_worklist.rollback.sql` exists |
| "Migration 0014: DATA-09 and DATA-11 permission restrictions" | `0014` is the review workflow. DATA-09 (retention principal immutability) is `0017_least_privilege_grants.sql`; DATA-11 is `0021` to `0023` | DATA-09 FIXED AND VERIFIED; DATA-11 BLOCKED BY EXTERNAL APPROVAL (hospital DBA execution, independent assessment) | rollbacks `0017`, `0021` to `0023`; scratch rehearsals on PostgreSQL 15, 16, 17 in the B11 and B12 evidence |

These need **no new implementation**. Re-implementing them would duplicate frozen, assessed migrations. The only open part of DATA-11 is external (DBA approval and execution, independent assessment).

## 4. Migration plan (no conflicting numbers)

* The repository ends at **0024**, which is **unassessed** (independent assessment of 0024: PENDING, external; the assessor package `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` section 17 covers it).
* ONB-41 (credential redesign) and ONB-51 (audit visibility) both need a migration. The briefs name `0025` for each; **they must share ONE migration, `0025_platform_credential_and_audit_hardening.sql`**, and its rollback `0025_..rollback.sql`. ONB-64 needs no migration. ONB-55 (the proposer check in the database) is NOT part of 0025 unless the founder asks (it would add `a.operator_id <> o.created_by` to `platform_operator_issue_activation`).
* 0025 is **additive on top of the frozen 0024** (it defines new definer functions and tightens grants and policies; it does not edit 0024). "Assess 0024 first" is an external gate: the DBA runbook and the assessor must treat 0024 and 0025 as consecutive stages (the B4 package range becomes 14 to 25, hashes regenerated). Engineering assessment of 0024 in this plan means re-reading it for the interfaces 0025 depends on (section 5, Stage 3); it is not the independent assessment.
* All migration work runs on scratch PostgreSQL 15, 16 and 17 clusters only. Nothing runs against a hospital or production database.

## 5. Implementation plan (Stage 3 onward; waits for review of this document)

| Stage | Scope | Method | Done when |
|---|---|---|---|
| 3a ONB-64 | Origin and Sec-Fetch-Site middleware in `clinical/app.py`, additive `CLINICAL_ALLOWED_ORIGINS`; requests with neither header pass; document in the runbook | tests for same-origin, cross-origin, cross-site, allow-listed origin, no headers, proxy-rewritten Host; negative controls; no migration | targeted and route-census tests pass |
| 3b ONB-51 | 0025 part 1: widen `platform_read` on `audit_log` to the one action `invitation_accepted` for `initial_administrator` invitations | scratch-database tests of the new visibility and of everything it must NOT show (other actions, tenant rows, other invitation kinds); negative controls | `test_onb51_*` updated, isolation tests unchanged |
| 3c ONB-41 | 0025 part 2: a `SECURITY DEFINER` credential verifier (pgcrypto `crypt()` verifies the existing bcrypt hashes) and column and table privileges so `clinical_platform` can no longer SELECT the hash, the encrypted authenticator secret or the backup-code hashes; login, activation and recovery paths use it. **Design review needed first:** Option B (full verifier) or C (column-level shrink) and the lock-out risk (the break-glass CLI covers only never-activated bootstrap operators) | design note, then tests: existing bcrypt credentials still log in, wrong password counts toward lockout, no direct SELECT of the secret columns, recovery and activation work, rollback restores 0024 grants | platform suite and bound-roles run green on PostgreSQL 15, 16, 17 |
| 4 migration rehearsal | fresh 0001 to 0025, 0023 to 0025 upgrade, rollback 0025, repeat, runner checksum, preflight | scratch clusters | rehearsal log recorded |
| 5 regression | platform, tenant, auth, MFA, audit, report integrity, secret-scan, manifests, ruff, mypy; bound-roles and MFA modes | as in the freeze | results recorded, not inferred |
| 6 one CI run | after a push authorised separately | monitor nine jobs | run URL and result recorded |

Restrictions kept in every stage: the eight protected C3 files, the 18 deselected test IDs and the 35-test replacement harness are not touched; the RPT-10 sample-identity gate is not relaxed; no ACMG or clinical rule changes; `logs/` is never committed.

## 6. Unresolved technical items (what is technically possible, and what is not)

| Item | Status now | What engineering can still do | What cannot be done internally |
|---|---|---|---|
| PIPE-12 | FIXED BUT NOT VERIFIED | re-run the integrity and manifest tests as regression only | publisher authenticity, a second person on a second network, Evo 2 GPU load, SPiP/R end to end |
| ONB-82 | FIXED | none beyond the existing evidence | not a verification gap internally; label to be reconciled (the register says FIXED, reports said FIXED BUT NOT VERIFIED: it is FIXED, 1 row) |
| ONB-57 | NOT VERIFIED | nothing new: no 0023-level artifact exists | an original 0023-level application image (tracker F-40) |
| ONB-59 | NOT VERIFIED in the register (partially evidenced: real worker path with stubbed weights) | none without the real models | real model weights and a GPU or CPU run of the real models |
| VF-25 | OPEN (not reproduced in two full runs) | one more reproduction attempt only if a failing log appears | needs a failing run to diagnose |

The register's own wording for ONB-59 is NOT VERIFIED with partial evidence; earlier reports called it PARTIALLY VERIFIED. Both are kept as written and the difference is recorded here, not hidden.

## 7. CI and push limitation

The directive forbids a push or a CI run without separate explicit authorisation and, at the same time, authorises one confirming run. The workflow runs only on `push` and `pull_request`, so a run needs a pushed commit. This plan therefore stops before Stage 6 and reports the limitation instead of working around it.

## 8. External boundaries (separate from internal completion)

Hospital DBA approval and execution of migrations; independent security assessment; clinical approval of workflow definitions and retention; legal and privacy approval; hospital infrastructure, proxy, identity and operations; model publisher authenticity and real-world custodian validation. None of these is claimed. The software is **not ready** for hospital deployment or clinical use.

## 9. Classification of every item in the directive (as of this stage)

| Item | Class |
|---|---|
| RPT-06, RPT-11, RPT-21, DATA-09 | DONE AND VERIFIED |
| DATA-11 | BLOCKED BY EXTERNAL APPROVAL |
| ONB-49, ONB-87 (offline switch only), ONB-52, ONB-55 (application level) | DONE AND VERIFIED |
| ONB-55 database-level residual | OPEN (decision) |
| ONB-41, ONB-51, ONB-64 | OPEN (directed; plan above; not started) |
| ONB-53, ONB-72, VF-26, VF-25 | OPEN |
| PIPE-12 | FIXED BUT NOT VERIFIED |
| ONB-82 | FIXED (register label; see section 6) |
| ONB-57, ONB-59 | NOT VERIFIED (ONB-59 partly evidenced) |
| ONB-90, VF-06, OPS-N07, TST-N11, ONB-77, ONB-79 | FIXED BUT NOT VERIFIED until their confirming run is recorded against the register (green runs 675 to 677 exist; the rows have not been re-classified) |
| Hospital DBA, assessor, Clinical, Legal and Privacy, infrastructure, publisher | BLOCKED BY EXTERNAL APPROVAL |

The completion figure stays **198 / 203 = 97.5 %**; this stage changes no status and adds no completion.
