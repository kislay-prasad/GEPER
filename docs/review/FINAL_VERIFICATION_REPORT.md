# GEPER final release verification sprint: verification report (2026-11-28 / 29)

**What this is.** Engineering evidence from a sandbox with scratch PostgreSQL clusters, real local tooling, a Docker daemon the sprint started itself, and limited network access. **It is not an independent security assessment, not hospital DBA approval, not a GitHub Actions result, not a clinical or legal approval, and not production validation.** Nothing was staged, committed, pushed or merged; no hospital or production system was contacted; no migration was run outside scratch databases; no default-OFF feature was switched on; the eight protected C3 files are byte-identical to the baseline. Where something could not be run, it says BLOCKED and why; an emulator is labelled an emulator; a locally computed hash is never called publisher authentication.

Companion documents (all new, all in `docs/review/`):

| Document | Content |
|---|---|
| `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md` | package for an independent security assessor (no assessment has occurred) |
| `PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md` | all 49 pinned artefacts + 2 unpinned, trust category, loader tests, licences |
| `INFRASTRUCTURE_VERIFICATION_REPORT.md` | Docker builds, running stacks, CI job reproduction, deployment manifest |
| `STORAGE_BACKUP_COMPATIBILITY_VERIFICATION.md` | S3/Object Lock (emulated), backup/restore, PostgreSQL 15/16/17 |
| `CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, `APPROVAL_TRACKER.md` | six approval packages (sign-off blocks blank) and an 85-row tracker (all NOT OBTAINED) |
| `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md` | DBA/deployment checklist, every command observed on a scratch database |
| `DEPLOYMENT_PACKAGE_SHA256.txt` | integrity manifest of the working tree (not a signed release) |
| `FINAL_RELEASE_READINESS_ASSESSMENT.md` | the founder-level verdict, blockers, owners, dependencies |

## 1. The 21 partially verified issues

Classification: FV = fixed and verified; FNV = fixed but not verified; BLOCKED = engineering verification complete as far as this environment allows, the remaining gap is an external approval, a founder decision, or infrastructure nobody here can supply; OPEN = a defect or engineering gap remains. Evidence column = where the exact commands and outputs are.

| ID | Result | Evidence in one line | Detail |
|---|---|---|---|
| OPS-N01 | **FV** (credential/env half); non-root NOT done (founder decision) | real worker container: DSN as file secret, engine child env has no credential-like names, 53 tests inside the image | INFRASTRUCTURE §3-4 |
| PIPE-07 | **FV** | 21 guard tests + live tests; 6 fail when the guard is removed; real Ensembl GRCh37 = GRCh37 host = recorded C3 capture; real MMSplice scoring identical on both builds | PIPE12 report |
| RPT-01 | **BLOCKED** (real S3, image render, lock-mode decision) | real renderer + PostgreSQL + sign-off tool: disk = stored object = recorded SHA-256, emulated S3 in both lock modes, tamper refusals | STORAGE §2 |
| RPT-02 | **BLOCKED** (Clinical review; patient-identifier approval) | default run (flag OFF) has no sample id/patient identifier; flag-ON experiment labelled; content hash unchanged | STORAGE §2; approval pkg 2, 3 |
| AUTH-14 | **BLOCKED** (founder policy decisions) | decision-independent scope verified over HTTP on the bound roles: 8 new + 54 existing tests | DATA11 package |
| DATA-11 | **BLOCKED** (independent assessment; hospital DBA) | 997 tests / 31 files, real logins for 5 roles, every org-scoped table; **3 real defects found and fixed** (section 2) | DATA11 package |
| OPS-N03 | **FV** | real build: image's HyenaDNA tree equals a fresh fetch of the pinned commit (751 files, no .git) | INFRASTRUCTURE §3 |
| OPS-N04 | **FV** (digest, pip, constraints); hashed lock NOT DONE | base pulled by digest; 15/15 `==` pins equal installed; 105 of 120 packages unconstrained | INFRASTRUCTURE §3 |
| OPS-N05 | **FV** (numbers unmeasured) | limits render for 11 services and are applied in running containers | INFRASTRUCTURE §4 |
| OPS-N07 | **BLOCKED** (needs a push and a real GitHub run) | every job reproduced locally in a container; action SHAs exist and equal tags; newest remote run #672 is the OLD workflow on 903cade | INFRASTRUCTURE §5 |
| PIPE-12 | **FNV** (mechanism verified; ESM-2/Evo 2 unpinned, AlphaMissense reuse, no publisher authentication) | 299 tests; 4 mutations fail 2-65 tests; real checkpoints tampered and refused before parsing | PIPE12 report |
| RPT-13 | **BLOCKED** (founder decision: push to published files) | real retraction: RETRACTED shown once refresh-revision ran; files carry no signal before | STORAGE §2 |
| TST-N05 | **BLOCKED** (no GitHub run) | container reproduction: 1,396 passed, 3 skipped; bwa equals the Dockerfile pin; KIM_REQUIRE_TOOLS negative control | INFRASTRUCTURE §5 |
| TST-N06 | **BLOCKED** (no GitHub run); defect found here and fixed | 16 network-guard teardown errors reproduced and removed (4 test files, test-only, assertions unchanged); negative control restores the 16 | INFRASTRUCTURE §6.2 |
| TST-N07 | **BLOCKED** (no GitHub run) | `-c pytest.ini` deselects 32 opt-in tests; bridge tests run | INFRASTRUCTURE §5 |
| AUTH-11 | **BLOCKED** (hospital reverse proxy) | real-request census over all 92 operations: the app sets none of the four headers, as decided | DATA11 package; INFRASTRUCTURE |
| OPS-N13 | **FV** (stand-in postgres test database) | guard exits 0 clean, exits 1 with only the path when a secret file is planted; compose refuses to start the test container | INFRASTRUCTURE §4 |
| OPS-N14 | **FV** | real `docker build` of the legacy Dockerfile refused, exit 1, no image | INFRASTRUCTURE §3 |
| PIPE-16 | **FV** | 105 tests, mutations fail; one real NCBI qblast (61.6 s, 3 hits), cached on repeat; deadline fired against an EMULATED stalled server | PIPE12 report |
| RPT-22 | **BLOCKED** (founder decision: authenticating the manifest) | hash gates refuse as designed; a full forgery of an UNLINKED run passes every local gate; refused on a LINKED run | STORAGE §2 |
| TST-N11 | **BLOCKED** (no GitHub run) | mypy 14 and 181 files clean, canary fires; ruff clean; reproduced in the job image | INFRASTRUCTURE §5 |

Counts: FV 8, FNV 1, BLOCKED 12 (five of them blocked only on a first GitHub run), OPEN 0 among these 21. Across all 114 issues: FV 101, FNV 1, BLOCKED 12, OPEN 0, REQUIRES MY DECISION 0 (see the register totals line).

## 2. New findings made by this sprint

Fixed (migrations 0022/0023 are applied nowhere, so edited in place, with rollbacks, schema blocks, checksum stamps, definer pin list and runbook updated):

| # | Finding | Severity | Status |
|---|---|---|---|
| VF-01 | **The INSERT-only provisioning role `clinical_app` could become an Administrator of any EXISTING organisation** (insert a user with its own enrolment-code hash, insert an Administrator assignment, enrol, log in; measured 200/204). Fixed in 0023 by `provisioning_may_insert` (users and role_assignments inserts admitted only for an organisation that has none yet); 29 definer functions now. Negative control re-opens it; legitimate provisioning still works. Remaining reach, accepted (R-7): it can create organisations and write audit rows for any organisation. | HIGH | FIXED AND VERIFIED |
| VF-02 | Web and worker could write `patient_logins.auth_verified_at` (the authenticator's single-use mark) through a table-wide UPDATE inherited by a later-added column. Column-level UPDATE now. | low | FIXED AND VERIFIED |
| VF-03 | Three retraction routes (review assign, review complete, notification events) answered HTTP 500 under the bound roles (`SELECT ... FOR UPDATE` on append-only tables whose UPDATE the request role lacks); invisible to every earlier test because they ran as the database owner. Advisory lock instead. | medium | FIXED AND VERIFIED; the class is OPEN (VF-04) |

Open or blocked (not fixed here; each with owner and dependency in the readiness assessment):

| # | Finding | Status |
|---|---|---|
| VF-04 | The whole clinical suite has NOT been run under the bound roles (it is pinned to legacy mode); only locking clauses were censused after VF-03. More bound-role-only failures may exist. | OPEN (engineering) |
| VF-05 | **The RPT-10 completeness gate refuses the protected C3 driver's sites-only VCF** (`SignoffError: sample_identity_missing`): with real torch the 17 protected C3 full-engine tests ERROR and the geper CI job cannot be green. The protected files cannot be edited; the gate (this sprint's RPT-10) or the protected driver must change: founder decision. Locally, without torch, the same 18 baseline failures occur for a different reason, which masks it. | OPEN, founder decision |
| VF-06 | gitleaks: 5 findings in two C2 fixtures in history and 3 test credentials in the working tree; the secret-scan job needs a reviewed `.gitleaksignore` and a digest pin. | OPEN, decision |
| VF-07 | `docker-compose.clinical.yml` does not pass `CLINICAL_TRUSTED_PROXIES` to the API container; `DEPLOYMENT_SECURITY_HEADERS.md` names `/health` where the route is `/healthz`. | OPEN (small) |
| VF-08 | `clinical.migrate --migrate` applies every pending migration (no per-stage cap); a refusal part-way leaves the earlier migrations applied. Staged approval works only from a package copy holding only the approved files. | OPEN (recommendation) |
| VF-09 | PIPE-12: ESM-2 and Evo 2 unpinned (refused); AlphaMissense cache reuse trusts a sidecar MD5; SPiP R packages from CRAN unpinned; no manifest digests stamped into the run document; no second person has re-derived the digests; Python model-stack dependencies version-pinned without hashes. | OPEN |
| VF-10 | Restore needs `clinical.migrate --verify` as a hard step (a plain-SQL dump cut at a statement boundary restores with exit 0 and no RLS). No procedure restores the database and the artefact bucket together; a copied bucket changes version ids and every report fails closed. | OPEN (procedure) |
| VF-11 | `AWS_ENDPOINT_URL` silently redirects `S3ObjectStore` although its docstring says it takes no endpoint override (the emulator accepted a retention shortening and a wrong checksum, so the client guard and read-back verification are load-bearing). | OPEN (hardening) |
| VF-12 | `status` reads CONSISTENT for a forged but self-consistent linked run; its "Content binding: NOT VERIFIED" notice is stale. | OPEN (minor) |
| VF-13 | With the platform-sample-id flag ON the short PDF wraps the UUID mid-identifier. | OPEN (presentation; flag OFF) |
| VF-14 | The authenticator can read `patients` and `audit_log` across tenants (a trial revoke broke a flow because `role_assignments` is needed). | OPEN, accepted-risk candidate |
| VF-15 | The local unlinked sign-off path can still print patient name, DOB and gender; existing audit rows may hold names. | OPEN, decision |
| VF-16 | Processing containers run as root with `cap_drop: ALL`; the worker DSN secret file must be root-owned. | OPEN, founder decision (OPS-N01) |
| VF-17 | PIPE-08: the dbSNP rule adds +6.25 confidence and up to about +0.55 priority; a synthetic variant moved Low (35.2) to Moderate (41.5); the full-run GRCh37 comparison is missing. | BLOCKED on Clinical |
| VF-18 | The application has no erasure or anonymisation function and cannot delete stored objects; a deletion request touching a signed report cannot be served in either Object Lock mode. | BLOCKED on Legal/Privacy |
| VF-19 | The DBA runbook's rollback listing omitted `DELETE FROM schema_migrations WHERE version = 22` and `= 21` (the DBA checklist supplies them). | doc defect (fixed in the runbook, section 5) |

## 3. Commands that reproduce the headline evidence

All from `/home/user/GEPER` with `PY=<scratch>/fixmgr/venv_s4/bin/python`, `PYTHONPATH=/home/user/GEPER`, `CLINICAL_TEST_DSN=postgresql://postgres:<pw>@127.0.0.1:<port>/<db>`, `CLINICAL_TEST_DB_DISPOSABLE=1`, `CLINICAL_REQUIRE_DB=1`, and `CLINICAL_TEST_PG_LOG=<server log>` for the server-log test:

```bash
$PY -m pytest -p no:cacheprovider -q clinical/tests            # full clinical suite (section 4)
$PY -m pytest -p no:cacheprovider -q geper/api/tests           # API
$PY -m pytest -p no:cacheprovider -q geper/tests               # GEPER (18 protected-baseline C3 failures without torch)
(cd kim_pipeline && $PY -m pytest -p no:cacheprovider -q tests)
(cd geper && $PY -m pytest -p no:cacheprovider -q ../bridge/tests)
ruff check --no-cache . ; mypy --config-file=mypy.ini ; mypy --config-file=mypy-wide.ini
sha256sum -c <baseline of the eight protected files>
python scripts/deployment_package_manifest.py verify --manifest docs/review/DEPLOYMENT_PACKAGE_SHA256.txt
```

The per-issue commands (container builds, compose, CI job reproduction, moto, pg_dump/pg_restore, pg_basebackup + WAL, PostgreSQL 15/17 from PGDG packages, model digests, Ensembl, NCBI) are in the companion reports above.

## 4. Final regression

See the end of this file.

Final run, all workers stopped, scratch PostgreSQL 16.15 (2026-11-29):

| Suite | Result |
|---|---|
| `clinical/tests` | **4,814 passed, 0 failed** (includes the 997-test DATA-11 verification set, the 66 AUTH-15 tests, the 50 portal-withdrawal tests, and the server-log test with `CLINICAL_TEST_PG_LOG`) |
| `geper/api/tests` | 1,052 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4,774 passed, 82 skipped; 1 failed + 17 errors = the 18 protected C3 baseline tests in `test_c3_grch37_full_engine.py` (no torch in the shared venv) |
| `kim_pipeline/tests` | 1,363 passed, 27 skipped (CI-tool tests skip here; 1,396 passed, 3 skipped inside the CI-faithful container) |
| `bridge/tests` | 30 passed |
| `ruff check` (whole tree), `mypy --config-file=mypy.ini` (14 modules), `mypy --config-file=mypy-wide.ini` (181 modules) | clean |

**The 18 protected C3 failures, compared with the original baseline:** the set of test ids is identical to the baseline of the previous sprint runs (diffed id by id: no new, no missing). They are `test_c3_grch37_full_engine.py`: 1 failure + 17 errors, caused locally by the absence of torch. **Caveat (VF-05):** with real torch (reproduced in the CI-faithful container by V2) the same 17 tests error for a different reason (`SignoffError: sample_identity_missing`, the RPT-10 gate against the protected driver's sites-only VCF), so the local baseline of 18 masks a real CI failure; this is the first blocker in the readiness assessment.

Tests changed this sprint (none weakened, none deleted or skipped): TST-N06 (four geper test helpers now patch the Ensembl release capture / MMSplice prefetch / SpliceFormer download; assertions unchanged; negative control restores the 16 network-guard errors); the DATA-11 pin list and one privilege-matrix test (a comment explains the column-level UPDATE change); the DATA-11 verification set (new files only).

Working tree: HEAD `903cade`, branch `c3-ps1-assembly-identity`, nothing staged, all eight protected C3 files byte-identical (8 OK), no hospital or production system touched. The Docker daemon started for this sprint was left stopped of images/containers (disk freed).
