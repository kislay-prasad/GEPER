# GEPER engineering handoff package v1 (2026-11-29)

**Status: READY FOR FOUNDER REVIEW. Not an approval, not an assessment, not a signed release.** Nothing was staged, committed, pushed, merged or branch-changed, and no CI was triggered. The founder reviews this package and controls Git.

## The integrity manifest

| Item | Value |
|---|---|
| File | `docs/review/ENGINEERING_HANDOFF_PACKAGE_v1.sha256` (sha256sum format, deterministic, grouped by part) |
| Version | `ENGINEERING-HANDOFF-2026-11-29-v1` |
| Files listed | 233 |
| `MANIFEST-BODY-SHA256` | `dde2934b107bb152fcf8578cc840e257820d923742faa07717543566e77ec581` |
| sha256 of the manifest file | `249484fce9a0c5df8703fb28cd0b10d66bbd68ccfddec3fda02ae7b9ef4b3fc6` |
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

`docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`: 155 files, manifest body sha256 `3ce04e26dee80e2a081679bc2845700ea1976b0e54da2c75103099cb70cdb053`; verify with `python3 scripts/deployment_package_manifest.py verify --manifest docs/review/DEPLOYMENT_PACKAGE_SHA256.txt`.

## Read in this order

1. `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` (sections A to G: B1-B12, onboarding backend, verification results, reconciliation with exact counts, integrity, verdicts, completion percentage and its calculation, known limitations, outstanding external verification).
2. `GEPER_BACKEND_MASTER_REGISTER.md` (231 rows), `GEPER_DECISION_RECONCILIATION.md` sections 18 to 20, `docs/review/APPROVAL_TRACKER.md` (146 rows).
3. `docs/review/ONBOARDING_DESIGN.md` and `docs/onboarding/` (13 documents: operator guide, organisation-management API, staff-administration API, authentication and organisation-resolution flow, role and permission matrix, tenant-isolation evidence, hospital administrator guide, onboarding runbook, Compose deployment instructions, environment variables and secrets, migration 0024 rollback and DBA notes, two known-limitation documents).
4. `docs/review/DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`, `B4_STAGED_MIGRATION_PACKAGE.md`, `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`, `C3_REPLACEMENT_HARNESS.md`, `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, `CI_READINESS_PACKAGE.md`.

## What the founder is asked to decide or confirm

* Confirm or narrow the engineering addition ONB-74 (resend of a pending invitation that proposes Administrator also needs the fresh MFA code).
* Confirm that the implemented bootstrap-code recovery (`reissue-code`, job `clinical-platform-recovery`, owner credential, one hospital authoriser + one independent GEPER Security verifier, limit of 3, audited) is the mechanism meant.
* Resolution of the 18 deselected protected C3 tests (tracking `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`, status OPEN) and, when ready, authorisation of a first real CI run (not authorised now).
* The decisions only the founder/DBA can take: moving the operator credential check into the database (ONB-41); VF-26 (a protected test pins content-hash v2).

## Not done by anyone (outstanding external verification)

Independent security assessment (0022/0023/0024); hospital DBA review and execution approval of 0014..0024; Legal/Privacy decisions and the hospital's privacy position on invitee e-mail retention; Clinical decisions; real S3 with Object Lock; hospital proxy, SSO, staging and managed PostgreSQL; a real GitHub Actions run; clinical validation; model publisher authentication; real-person verification of the recovery attesters. See section G of the final report.
