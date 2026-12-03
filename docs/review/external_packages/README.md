# External evidence packages (index)

**Every package below is BLOCKED BY EXTERNAL APPROVAL. These are evidence and checklist documents prepared by engineering; none is an assessment, an approval, a DBA review, a clinical statement or a legal opinion. No signature, date, reviewer or approver is filled anywhere: each field reads "to be completed by <role>".**
Prepared 2026-12-03, branch `c3-ps1-assembly-identity`, repository HEAD `cf36e31105196b5c22142ae2a66e31865fc6aaa7`. Document-only: no code, test, manifest, register, tracker or protected file was edited; nothing was committed; nothing was run against a hospital, staging or production system.

| Package | Audience | Status | Prerequisites |
|---|---|---|---|
| [`INDEPENDENT_ASSESSMENT_MIGRATIONS_0024_0025.md`](INDEPENDENT_ASSESSMENT_MIGRATIONS_0024_0025.md) | Independent security assessor (commissioned by the founder; tracker S-08, F-19) | BLOCKED BY EXTERNAL APPROVAL | Founder commissions and names an assessor who did not write the migrations; frozen copy of the five hashed files; a scratch PostgreSQL 15, 16 or 17; 0024 assessed before 0025 |
| [`INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md`](INDEPENDENT_ASSESSMENT_ONB41_ONB51_ONB64.md) | Same assessor (or one with application-security scope) | BLOCKED BY EXTERNAL APPROVAL | Same; the migrations package read first; FastAPI and a scratch PostgreSQL for the tests (FastAPI was not installed where this was written, so the origin-guard test file could not be collected there) |
| [`HOSPITAL_DBA_STAGING_PACKAGE.md`](HOSPITAL_DBA_STAGING_PACKAGE.md) | Hospital DBA, infrastructure and operations owner | BLOCKED BY EXTERNAL APPROVAL | 0024 independently assessed before 0025; hospital DBA review; staging on the hospital's PostgreSQL major (15, 16 or 17 only tested); hospital proxy and pooler; maintenance window; signed deployment package |
| [`CLINICAL_AND_LEGAL_PRIVACY_APPROVALS_PACKAGE.md`](CLINICAL_AND_LEGAL_PRIVACY_APPROVALS_PACKAGE.md) | Hospital Clinical owner / laboratory director; Legal/Privacy officer or counsel | BLOCKED BY EXTERNAL APPROVAL | Named role holders (none named in the repository); the registers `B5` and `B6`; for the retention floor, Legal's schedule; DBA sizing run of audit rows (tracker DB-17) |

## Hashes at the time of writing (`sha256sum`, 2026-12-03; recomputed at the end of the work and unchanged)

| File | sha256 |
|---|---|
| `clinical/migrations/0024_platform_operators_and_onboarding.sql` | `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` |
| `clinical/migrations_rollback/0024_platform_operators_and_onboarding.rollback.sql` | `790e692226c4912588e6979d70167cb8c98f2451e08f650665f627e88a637165` |
| `clinical/migrations/0025_platform_credential_verifier_and_onboarding_audit.sql` | `162fb77c4de5474e92bf0e82751fe718756ea52f409c8e47a882b996b280c629` |
| `clinical/migrations_rollback/0025_platform_credential_verifier_and_onboarding_audit.rollback.sql` | `d8cf98709902fe80c055d3c91a43fc2cc6fedba29189e6d47f5ef6014933f878` |
| `clinical/schema.sql` | `81d3b16510612fd776e3f94c4dab84bd1bbd8428d7a802f5ac06610852235a88` |

Definer functions: 80 after 0025 (31 earlier + 38 from 0024 + 11 from 0025; static parse of `schema.sql` agrees: 80 `SECURITY DEFINER`). The full list with grants is in the migrations package.

## Founder decisions recorded (not reopened)

ONB-41 Option B; ONB-51 restricted invitation-audit visibility by the definer function `platform_initial_admin_acceptances` (migration 0025); ONB-53 Option C (founder-approved; implementation status per register, where row ONB-53 read OPEN and "not built" when checked, and another agent is implementing it); ONB-55 Option A; ONB-64 Option B; ONB-72 Option 1; VF-26 Option A; VF-06 independent reviewer required, none named.

## What the evidence is, and is not

* Engineering evidence only, produced by the authors of the code: local scratch PostgreSQL 15, 16 and 17 (1523 passed, 1 skipped, in each of three modes), and GitHub Actions runs 678 to 681 (`docs/review/FINAL_RELEASE_READINESS_2026-12-03.md` records 678, 679 and 680 in detail; run 681's jobs beyond what the founder-supplied instruction states are not recorded in a repository file I read). **None of it is independent.**
* ONB-57: no original 0023-level artifact exists; a derived reconstruction (manifest sha256 `567b739e9ba3570b3d4f3d0ac306390294db5461129f788a341aa9755ee34190`, 1366 files, 5341 passed) is not the original. Old-application-against-new-database behaviour is NOT VERIFIED (`docs/review/ONB57_0023_LEVEL_RECONSTRUCTION.md`).
* No Docker campaign, restore matrix or PgBouncer run exists for the 0025 tree (records exist for the 0024-era tree, and PgBouncer at migration 23).

## Repository documents found stale or inconsistent (so recipients are not misled)

* `docs/onboarding/MIGRATION_0024_ROLLBACK_AND_DBA_NOTES.md` section 1 lists a `schema.sql` hash `dc105eef...` that 0025 superseded.
* `docs/review/HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` predates 0025 (69 definer functions; no 0025 step). `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` lists 0025 in its table but its rollback chain has no 0025 step. `docs/review/B4_STAGED_MIGRATION_PACKAGE.md` does not mention 0025.
* `docs/onboarding/MIGRATION_0025_ROLLBACK_AND_DBA_NOTES.md` says "tested here on 16 only"; the readiness report records 15, 16 and 17.
* `docs/onboarding/OPERATOR_PLANE_KNOWN_LIMITATIONS_AND_EXTERNAL_APPROVALS.md` R1 and R3 describe the pre-0025 state.
* Tracker row F-44 still says "implementation not started" for ONB-51 although 0025 implements it.
* `docs/onboarding/MODEL_LICENCE_AND_PROVENANCE_FINDINGS.md` exists but was untracked (not committed) when this was written.
* The 0024 migration was edited in place once before first use; any document quoting its first hash (`4729fc1c...`) is stale.

Nothing in this directory replaces the repository's own registers; the coordinator updates those.
