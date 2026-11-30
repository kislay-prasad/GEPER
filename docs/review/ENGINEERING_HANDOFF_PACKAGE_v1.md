# GEPER engineering handoff package v1 (2026-11-29)

**ADDENDUM 2026-11-30 (WP15): read `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` section "ADDENDUM 2026-11-30: closure after the handoff" and `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md` (the final list of what only external parties can close) after this file. The statements below that nothing was committed or pushed and that no CI was triggered describe 2026-11-29 and are SUPERSEDED: the coordinator committed and pushed (35b0c31 to 82c7eb7) and ONE GitHub Actions run (run 673) happened: 6 of 9 jobs green, 3 red on findings that are fixed but not re-run, the run concluded FAILURE. The manifest numbers in this file (234 files, the body hash, the manifest file hash) are those of 2026-11-29; the coordinator regenerates and verifies them after the 2026-11-30 documents and this addendum does not change them.**

**Status: READY FOR FOUNDER REVIEW. Not an approval, not an assessment, not a signed release.** Nothing was staged, committed, pushed, merged or branch-changed, and no CI was triggered [2026-11-29 state, SUPERSEDED, see the addendum above]. The founder reviews this package and controls Git.

## The integrity manifest

| Item | Value |
|---|---|
| File | `docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256` (sha256sum format, deterministic, grouped by part) |
| Version | `ENGINEERING-HANDOFF-2026-11-29-v1` |
| Files listed | 234 |
| `MANIFEST-BODY-SHA256` | `2b068dd9a61e1a53dbe78db5609c71a1715561518c3872973df481dbb5157df2` |
| sha256 of the manifest file | `ca0f5545e43c2540b31cb67492cd5f4a5f11be9480611653a6acc4d684f60d60` |
| Generator | `scripts/build_handoff_manifest.py` (standard library only; parts I and J were added at the final freeze for the onboarding backend, the replacement harness and the protected C3 files) |

Verify (read-only):

```bash
cd <repository root>
python3 scripts/build_handoff_manifest.py verify --manifest docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256
# independent of the script: every line is `sha256sum` format
grep -E '^[0-9a-f]{64}  ' docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256 | sha256sum -c -
```

It reports `VERIFY OK` only if every listed file matches, nothing listed is missing and no file matching the part patterns is unlisted. A locally computed hash proves that the tree equals the tree the manifest was generated from; **it is not publisher authentication.** This file (`ENGINEERING_HANDOFF_PACKAGE_v1.md`) is deliberately NOT in the manifest, because it carries the manifest's own hash.

| Part | Files |
|---|---|
| A frozen migrations, rollbacks and schema | 39 |
| B security architecture, threat model, tenant-isolation evidence, assessor package | 23 |
| C verification reports and trackers | 14 |
| D model and resource provenance | 9 |
| E container hardening, CI readiness, deployment files | 13 |
| F storage, Object Lock, disaster recovery | 11 |
| G hospital DBA, proxy/SSO, infrastructure and staging | 9 |
| H clinical validation, Legal/Privacy and Clinical decision registers | 12 |
| I hospital onboarding backend: platform plane, tenant surface, tests, documents, validation scripts | 87 |
| J B1 replacement harness, CI id exclusion and the eight protected C3 files (byte-identical to the baseline) | 16 |

The manifest covers the review package (migrations, security sources, onboarding backend sources and tests, documents, scripts, protected C3 files), not every file of the working tree: the whole uncommitted tree is in the point-in-time backup delivered separately to the founder (its checksum is in the delivery message: a backup that contains this package cannot carry its own hash).

## The deployment package hash list

`docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`: 155 files, manifest body sha256 `56d10b339322c04ee1dd7fde94f6558b1dacb25e86bb754c1b10f5bdc28bf5be`; verify with `python3 scripts/deployment_package_manifest.py verify --manifest docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`.

## Read in this order

1. `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` (sections A to G: B1-B12, onboarding backend, verification results, reconciliation with exact counts, integrity, verdicts, completion percentage and its calculation, known limitations, outstanding external verification).
2. `GEPER_BACKEND_MASTER_REGISTER.md` (231 rows on 2026-11-29; **240 rows on 2026-11-30**), `GEPER_DECISION_RECONCILIATION.md` sections 18 to 21, `docs/review/APPROVAL_TRACKER.md` (146 rows on 2026-11-29; **152 rows on 2026-11-30**), `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`.
3. `docs/review/ONBOARDING_DESIGN.md` and `docs/onboarding/` (13 documents: operator guide, organisation-management API, staff-administration API, authentication and organisation-resolution flow, role and permission matrix, tenant-isolation evidence, hospital administrator guide, onboarding runbook, Compose deployment instructions, environment variables and secrets, migration 0024 rollback and DBA notes, two known-limitation documents).
4. `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`, `B4_STAGED_MIGRATION_PACKAGE.md`, `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`, `C3_REPLACEMENT_HARNESS.md`, `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, `CI_READINESS_PACKAGE.md`.

## What the founder is asked to decide or confirm

* Confirm or narrow the engineering addition ONB-74 (resend of a pending invitation that proposes Administrator also needs the fresh MFA code).
* Confirm that the implemented bootstrap-code recovery (`reissue-code`, job `clinical-platform-recovery`, owner credential, one hospital authoriser + one independent GEPER Security verifier, limit of 3, audited) is the mechanism meant.
* Resolution of the 18 deselected protected C3 tests (tracking `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, status OPEN) and, if wanted, authorisation of ONE further CI run to confirm the fixes of the three jobs that failed in the first run (the first run was authorised and executed on 2026-11-30; tracker F-39).
* The decisions only the founder/DBA can take: moving the operator credential check into the database (ONB-41); VF-26 (a protected test pins content-hash v2).

## Not done by anyone (outstanding external verification)

Independent security assessment (0022/0023/0024); hospital DBA review and execution approval of 0014..0024; Legal/Privacy decisions and the hospital's privacy position on invitee e-mail retention; Clinical decisions; real S3 with Object Lock; hospital proxy, SSO, staging and managed PostgreSQL; a real GitHub Actions run; clinical validation; model publisher authentication; real-person verification of the recovery attesters. See section G of the final report and `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`. [On 2026-11-30 "a real GitHub Actions run" is no longer in this list as 'not done': ONE run happened and concluded FAILURE with three red jobs fixed but not re-run.]
