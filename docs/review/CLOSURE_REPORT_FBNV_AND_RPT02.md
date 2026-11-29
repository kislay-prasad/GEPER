# Closure report: the 10 "fixed but not verified" entries and the founder-answered entry (RPT-02)

Scope: exactly these 11 register entries and nothing else. The other 32 open entries were **not started**.

Restrictions kept: no production or hospital database (a scratch PostgreSQL 16 only, one disposable database per test); no hospital
migration executed; nothing staged, committed, pushed or merged (`HEAD` `903cade`, branch `c3-ps1-assembly-identity`); the eight
protected C3 files are byte-identical (8 of 8); no clinical policy, ACMG criterion, threshold or classification rule changed; no test
was weakened or removed; no Clinical, Legal, Privacy, independent-security or hospital approval is claimed.

**How "verified" was decided.** A status moves to FIXED AND VERIFIED only when the original problem was shown to be gone in an
environment that is equivalent to where it occurs, by a check that I confirmed can fail (a negative control: break the fix, watch the
check fail, restore it byte-for-byte). Where the fix lives in somebody else's environment (a hospital proxy, a CI service, a Docker
daemon, a real S3 bucket, a hospital database), what I could check is stated and the entry stays FIXED BUT NOT VERIFIED with the exact
missing step. The register's own convention applies to migrations: "verified" means on scratch databases only.

> **Part 2 at the end of this document supersedes the statuses below for DATA-11, RPT-20, RPT-02 and PIPE-12** (founder-approved follow-ups
> implemented the same night). Current register totals: FIXED AND VERIFIED 76, FIXED BUT NOT VERIFIED 6, OPEN 32 (114).

## Result at a glance

| ID | Was | Now | Why |
|---|---|---|---|
| DATA-09 | FBNV | **FIXED AND VERIFIED** (scratch PG 16; hospital DBA executes) | original attacks refused on all three tables; 3 controls fail |
| AUTH-16 | FBNV | **FIXED AND VERIFIED** | measured at production bcrypt cost: overlong path 11 ms to 242 ms, now equal to a normal wrong password |
| PIPE-08 | FBNV | **FIXED AND VERIFIED** (default OFF; Clinical review before enabling) | live NCBI, 22 fixtures, replay, 4 controls; one integration gap found and closed |
| RPT-01 | FBNV | FBNV (more evidence) | emulator-level end to end passes; real S3, Docker build and two decisions missing |
| DATA-11 | FBNV | FBNV (**partial**) | consents, orders, exception_events verified; samples, exceptions, users and audit_log INSERT not covered by 0017 |
| OPS-N03 | FBNV | FBNV | the Dockerfile's exact git commands verified; the image build was not run |
| PIPE-12 | FBNV | FBNV (**partial**) | extraction containment verified end to end; no pinned checksums exist |
| TST-N07 | FBNV | FBNV | the CI command verified locally; a CI run is the only proof and is forbidden |
| AUTH-11 | FBNV | FBNV | delegated to the hospital proxy by decision; cannot be verified here |
| RPT-20 | FBNV | FBNV (**partial**) | docstring half verified; the unbound half reproduced and still open |
| RPT-02 | Founder answered, pending | FBNV (**partial**) | platform sample id implemented behind a default-OFF switch; patient identifier gated |

Register totals after this review: FIXED AND VERIFIED 74, FIXED BUT NOT VERIFIED 8, FOUNDER ANSWERED PENDING 0, OPEN 32 (114).

## Issue by issue

### DATA-09: the retention principal can rewrite `retention_days` and un-tombstone
* **Original problem.** `clinical_retention` held table-wide UPDATE on `vcfs`, `interpretations` and `reports`; it could shorten or
  lengthen a retention window and restore a purged record.
* **Implemented.** Migration 0017 (+ rollback): the table-wide grant is replaced by `UPDATE (tombstoned_at, tombstoned_by)`; the
  trigger `enforce_retention_integrity()` on all three tables makes `retention_days` write-once and a tombstone neither removable nor
  rewritable, for every role including the owner.
* **Verification performed.** (1) Read the migration and its rollback. (2) The 205 existing tests of 0017, the privilege boundary and
  retention purge pass. (3) The existing tests prove the trigger only on `reports` and merely assert that the `vcfs` and
  `interpretations` triggers exist, so I wrote new tests that run the original attack statements as `clinical_retention` on all three
  tables (rewrite to 1, 99999 and NULL; un-tombstone; rewrite of a tombstone; a content column; the legitimate purge still works) and
  as the owner. They are now in the repository: `clinical/tests/test_stab_data09_data11_as_the_roles.py`. (4) Negative controls on
  the migration: table-wide grant restored (3 of the new checks fail); tombstone-removal check deleted (3 fail); order trigger and
  exception_events grant removed (1 fails). Each restored and compared byte-for-byte.
* **Result.** All pass; every control fails.
* **Final status.** FIXED AND VERIFIED, on scratch PostgreSQL 16 only (the register's convention for migrations).
* **Remaining.** Hospital DBA reviews and executes 0017 (runbook `MIGRATION_0014_0017_DBA_RUNBOOK.md`); PostgreSQL 15 and 17 not run
  (not available here); no hospital database was touched.

### DATA-11: `clinical_app` keeps table-wide UPDATE on consents, orders, samples, exceptions, exception_events, users
* **Original problem.** The application role could rewrite consent history, order state and the exception log in place.
* **Implemented.** Migration 0017: `exception_events` append-only for the application; UPDATE on `consents` limited to
  `withdrawn_at, withdrawn_by, superseded_by` and on `orders` to `state, placed_at, cancelled_at`; triggers keep consent history and
  order transitions (identity columns immutable; withdrawal cannot be undone; supersession set once; terminal orders frozen; only
  cancellation moves an order backwards).
* **Verification performed.** The original evidence statements replayed as `clinical_app` and refused: `UPDATE consents SET
  recorded_at`, `UPDATE exception_events`, `DELETE FROM exception_events`, and `UPDATE orders SET state='draft'` on a placed order. The
  application's own writes still work (the whole clinical suite runs under the narrowed grants). Controls as for DATA-09.
* **Finding that keeps this entry open.** 0017 deliberately leaves **table-wide UPDATE on `samples`, `exceptions` and `users`**, which
  are in the entry's own title, and the entry's evidence also records that `audit_log` accepts an INSERT with any `org_id` (no
  row-level security). I measured the current state (`has_table_privilege`: all three still True; `audit_log` INSERT True; no RLS) and
  pinned it in a test so any later change is noticed. The columns the application actually writes are enumerable from the code
  (`users`: failed-login counters, lock, TOTP step, profile, disabled, TOTP secret; `samples`: QC fields; `exceptions`: retry and
  status), so narrowing them is a bounded migration, but it is a schema change that needs your decision and the DBA.
* **Final status.** FIXED BUT NOT VERIFIED (partial): verified for consents, orders and exception_events.
* **Remaining blocker.** A follow-up migration for `samples`, `exceptions`, `users` and the `audit_log` tenant question (decision and
  DBA); the same DBA execution gate as DATA-09.

### OPS-N03: the image ships HyenaDNA source cloned at an unpinned HEAD
* **Original problem.** The Dockerfile cloned HEAD, bypassing the loader's pinned commit, and then deleted `.git`.
* **Implemented.** The Dockerfile does `git init`, `fetch --depth 1` of the exact commit the loader pins (`d553021b...`), `checkout
  --detach FETCH_HEAD`, then removes `.git`; a static test keeps the two commits equal.
* **Verification performed.** I **ran those exact git commands** outside Docker against the real upstream: the fetch by SHA is
  accepted, `HEAD` equals the pin (`d553021b483b82980aa4b868b37ec2d4332e198a`), and `standalone_hyenadna.py` (what the loader imports)
  is present. This closes the one specific doubt the register recorded (whether GitHub serves a fetch by SHA). Static tests pass and
  fail on two controls (old unpinned clone: 2 fail; a different SHA: 1 fails).
* **Final status.** FIXED BUT NOT VERIFIED.
* **Remaining blocker.** A real `docker build` (no Docker daemon exists here, only the client binary). I will not claim an image build.

### PIPE-08: dbSNP matching on GRCh37 never matches
* **Original problem.** The match compared a GRCh37 query position with dbSNP's GRCh38 SPDI, so 0 of 22 GRCh37 queries were
  attributed.
* **Implemented (founder-authorised, default OFF).** Flag `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH`; on GRCh37 the match uses
  `chrpos_prev_assm`. GRCh38 and every other path are unchanged. No ACMG criterion or classification policy changed.
* **Verification performed.** 27 unit tests + verifier (A: 21 of 22 on GRCh38; B: 0 of 22 on GRCh37 today; C: 21 of 22 proposed; the
  one miss is a known homopolymer limit that also misses on GRCh38). **Live NCBI check today:** with the flag off, rs429358 and rs334
  on GRCh37 return no rsID; with it on, they return rs429358 and rs334, and GRCh38 is identical either way. The downstream replay
  reproduced the earlier numbers: 21 of 22 attributed; BP6 differs in 0 of 22; ACMG classification differs in 0 of 22; the ClinVar
  candidate set changes in 2 of 22 (rs1801133 gains three candidate records); confidence rises by 5.31 to 6.25 points and priority by
  0.42 to 0.55 where dbSNP flips. Negative controls: flag default ON (2 tests fail); rule never active (122 fail); rule active on
  GRCh38 (109 fail).
* **Gap found and closed.** The one integration point, `GeperPipeline._run_dbsnp_stage` handing the run's assembly to the client, was
  pinned by **no test**: removing the pass-through left 61 tests green. I added three tests (call arguments for GRCh37 and GRCh38; an
  end-to-end stage result with the flag on and off; GRCh38 unchanged). With the pass-through removed, three of them now fail.
* **Final status.** FIXED AND VERIFIED, with the flag **OFF**.
* **Remaining.** Clinical review before the flag is enabled in any clinical environment, in particular the confidence and priority
  increase above (a dbSNP match alone raises the score on a variant ClinVar does not know).

### PIPE-12: model checkpoint downloads have no integrity check; SpliceBERT archive extracted with `extractall`
* **Original problem.** Traversal-capable extraction and no digest check on downloaded model files.
* **Implemented.** The extraction screens members (regular files only, no `..`, no absolute or backslash names, normalised path stays
  under the checkpoint prefix) and uses tarfile's `data` filter. **Not implemented:** per-checkpoint SHA-256 pinning.
* **Verification performed.** The existing tests cover only the member filter. I ran the **whole function** (`download_and_extract_checkpoint`)
  against crafted archives with a traversal member, a deeper traversal, an absolute path, a symlink and a hardlink, and confirmed
  nothing is written outside the checkpoint directory, the genuine files extract, the archive and temp directory are removed, and an
  archive with nothing safe fails without leaving a checkpoint. These are now repository tests
  (`test_pipe12_splicebert_download_and_extract_end_to_end.py`). Control: with the old prefix-only filter and no extraction filter, 2
  of the 3 fail. Python 3.12 (the image's) has `tarfile.data_filter`.
* **Final status.** FIXED BUT NOT VERIFIED (partial): containment verified; integrity not done.
* **Remaining blocker.** Trustworthy SHA-256 values for each checkpoint. They must come from the model authors or from a procedure you
  approve (for example recording the digest of a downloaded file you have vetted); I will not invent them. The SpliceFormer loader
  (`torch.load` on a downloaded file) and the standalone Kaggle script were not changed.

### TST-N07: bridge/ tests were run by no CI job
* **Original problem.** `bridge/` ships in the image but its tests ran nowhere.
* **Implemented.** The geper job now runs `python -m pytest tests/ api/tests/ ../bridge/tests -v -rs`.
* **Verification performed.** The workflow parses; the geper job runs in `python:3.12-slim-bookworm` with working directory `geper`;
  the bridge tests import only the standard library, pytest and the `bridge` package. From `geper/` the combined command collects
  5,475 tests with no module-name collisions, and the bridge tests alone pass (30; the register said 24 before two were added).
* **Final status.** FIXED BUT NOT VERIFIED.
* **Remaining blocker.** A real CI run, which I am forbidden to trigger. Nothing else is missing.

### AUTH-11: no `Cache-Control: no-store` or security headers on PHI responses
* **Original problem.** Responses carried none of the headers.
* **Implemented (founder decision: at the hospital reverse proxy, no application middleware).** `docs/DEPLOYMENT_SECURITY_HEADERS.md`
  (four headers, an nginx example with `always`, the trusted-proxy setting, a `curl` check) and a guard test that the clinical app has
  no middleware and the document names the headers.
* **Verification performed.** Read the document against the code: `CLINICAL_TRUSTED_PROXIES` is the real setting
  (`clinical/auth_endpoints.py`); the guard test and the 40 related tests pass. nginx is not installed here, so the example was not
  executed.
* **Final status.** FIXED BUT NOT VERIFIED. By design the fix takes effect only in the hospital's proxy.
* **Remaining blocker.** The hospital configures the proxy and runs the `curl` check from the document against it.

### AUTH-16: passwords over 72 bytes skip the bcrypt work
* **Original problem.** An over-long password was refused in microseconds, skipping the equalising work.
* **Implemented.** `BcryptHasher.verify` spends one bcrypt check on the first 72 bytes, discards it and refuses; truncation never
  becomes acceptance.
* **Verification performed.** The register said wall-clock parity was never measured, so I measured it through the real login route,
  with the known user hashed at production cost 12 (the test harness uses 4 rounds, which would have hidden the effect), 100
  interleaved samples each, bootstrap 95% intervals. **Before the fix** (old code patched in): an over-long password took 11.6 ms
  while any other wrong password takes about 246 ms, so the response time alone identifies "over-long". **After:** over-long 242.9 ms
  known and 241.6 ms unknown; a normal wrong password 246.6 ms and 245.8 ms. The known-versus-unknown difference is 1.2 ms (interval
  -1.5 to 3.3) for over-long and 0.8 ms (-0.5 to 2.3) for a normal wrong password: indistinguishable, and the same on both paths. The
  existing 15 tests pass; restoring the early return fails 4.
* **Final status.** FIXED AND VERIFIED.
* **Residual, unchanged.** A known/unknown difference of about 1 ms in about 245 ms may exist on every wrong-password path (the failure
  counter update on a known user). It is inside the measurement noise at this sample size, is not specific to over-long passwords, and
  the login throttle is 10 per minute.

### RPT-20: the sign-off hash and manifest do not bind the patient metadata
* **Original problem.** Two halves: the content-hash docstring contradicted the code, and the derived current-status copies read an
  unbound, editable patient-metadata file.
* **Implemented.** The docstring was corrected (the code has always included `assembly`, so correcting the code instead would have
  invalidated existing signed hashes); a behavioural test pins it. **Not done:** binding patient metadata into the manifest.
* **Verification performed.** Docstring half: 2 tests pass. **Remaining half reproduced:** after sign-off I edited
  `geper_patient_meta.json` to add a patient name and ran `refresh_revision`; the signed PDF does not show it and the **current-status
  PDF does**. The manifest keys are unchanged (no patient-metadata hash). Context: since RPT-01 the **document of record** for a linked
  report is the server-rendered artefact, which never reads that file, so this exposure is now limited to the operator-local
  current-status copies, which state on every page that they are a copy and not a sign-off.
* **Final status.** FIXED BUT NOT VERIFIED (partial).
* **Remaining blocker.** Adding `patient_meta_sha256` changes the manifest key set, which the code documents as a fixed contract, and
  depends on the identity decision (RPT-02's patient identifier). That is a contract decision, not a defect fix I am authorised to
  make alone. A smaller alternative for you to consider: have `refresh_revision` refuse when the patient-metadata file differs from the
  one present at sign-off, without changing the manifest.

### RPT-01: signed PDFs/JSON not bound to the document the server sealed
* **Original problem.** The approval hash sealed a different document than the one printed.
* **Implemented.** Server-side final rendering after sign-off; D-07 object-locked storage with hashes in PostgreSQL; fail-closed
  release (see stabilization report section 21).
* **Verification performed in addition to the earlier suite.** The S3 provider was only ever checked against botocore's request model.
  I now ran the **full provider contract (9 tests) against an S3 emulator (moto) in both lock modes (18 pass)** and the **production
  path end to end** (environment settings, then finalise, then release, then read-back) in both modes: fail closed before finalising;
  three object versions with the configured lock mode; lock extended at release; removal of an object version blocks release; a
  COMPLIANCE version cannot be deleted even with the bypass flag. Controls: objects written without lock parameters (2 fail); the
  client-side never-shorten check removed (2 fail, so the emulator does not itself refuse shortening and that guard is load-bearing);
  checksum parameters removed (**0 fail: the emulator does not enforce them**, so the server-side checksum on write is not exercised
  by anything here, only the read-back verification is).
* **Final status.** FIXED BUT NOT VERIFIED.
* **Remaining blockers.** (1) The contract against a real S3 bucket (`scripts/run_artifact_store_contract.py`, needs a disposable
  bucket and credentials); an emulator is not AWS. (2) A real image build with the renderer (no Docker). (3) Decisions: lock mode and
  staging retention, with Legal/Privacy. (4) The DBA confirms no shared environment applied the first 0019.

### RPT-02: signed report carries no patient and no platform sample identity
* **Original problem.** The signed PDF/JSON carry only the VCF header's sample name; nothing identifies the platform sample or the
  patient.
* **Reconciled with the decisions already given.** Founder decision: the platform sample ID and an approved privacy-preserving patient
  identifier, never the full name; the **format** of the identifier needs Clinical and Legal/Privacy approval. I read the platform
  sample ID as approved and the patient identifier as the gated item.
* **Implemented (the authorised part).** `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` (default OFF). When on, finalising passes the platform
  sample id (resolved through interpretation, VCF and sequencing run to the sample) to the renderer, which writes `platform_sample_id`
  into the signed JSON and prints a "Platform Sample ID" row in both PDFs, beside the VCF-derived "Sample ID". It is not in the
  content hash (the stored artefact's SHA-256 binds it), so sealed hashes are unaffected. If the switch is on and the sample cannot be
  resolved, finalising refuses and renders and stores nothing. The render input never contains a patient name or any patient
  identifier. It is off by default because a new identifier on a signed clinical document is a content change for Clinical to review,
  as for PIPE-08.
* **Not implemented, on purpose.** The patient identifier (its format is the external approval); the refusal of a linked sign-off whose
  VCF sample name does not match the platform sample (needs the sample-name contract, D-02, which has no decision).
* **Verification.** 5 renderer tests (JSON and both PDFs carry it; shown in addition to the VCF sample id; absent without it; not in the
  content hash; no patient name reaches the output) and 5 service tests (default off, payload with and without, no patient fields,
  refusal when unresolvable and nothing stored). Six negative controls, each failed the intended tests: full-PDF row removed (2),
  short-PDF row removed (2), renderer ignores the identity (3), row always printed (3), switch ignored (1), unresolvable silently
  omitted (1).
* **Final status.** FIXED BUT NOT VERIFIED (partial). It is no longer "pending implementation".
* **Remaining.** Clinical review of how the platform sample id appears, then enabling the switch; Clinical and Legal/Privacy approval of
  the patient-identifier format, which is the only part still waiting for anyone outside engineering.

## Regression on the final tree

All suites run sequentially on the final tree against the scratch PostgreSQL 16:

| Suite | Result |
|---|---|
| `clinical/tests` | 3979 passed, 0 failed, 0 skipped (3969 before this review + 5 RPT-02 + 5 DATA-09/11) |
| `geper/api/tests` | 1008 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4313 passed, 82 skipped, 31 deselected, 1 failed + 17 errors, all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline; needs real `torch`); +11 are the new PIPE-08 stage, RPT-02 and PIPE-12 tests |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (258 changed or new Python files), `mypy` (14 files) | clean |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | nothing staged; `HEAD` `903cade`; no scratch database left behind |

One regression was introduced and fixed during the review: placing the new RPT-02 method in `clinical/data_access.py` swapped the
decorator order on `finalise_report`, and the existing structural test `test_stab_data08_decorator_order` caught it (1 failure in the
first full run). The order was restored and the whole clinical suite was run again from the start; the figures above are from that
second run.

## Changes made during this review

* Production code: `clinical/data_access.py` (RPT-02 switch and identity resolution), `geper/report/final_render_cli.py`,
  `geper/report/summary.py`, `geper/report/summary_short.py` (the "Platform Sample ID" row, shown only when supplied).
* Deployment: `docker-compose.clinical.yml`, `.env.clinical.example`, `docs/CLINICAL_DEPLOYMENT.md` (the switch, empty by default).
* New tests: `clinical/tests/test_stab_data09_data11_as_the_roles.py`, `clinical/tests/test_stab_rpt02_platform_sample_id.py`,
  `geper/tests/test_rpt02_platform_sample_id_on_the_final_report.py`,
  `geper/tests/test_pipe12_splicebert_download_and_extract_end_to_end.py`, and three stage tests added to
  `geper/tests/test_pipe08_dbsnp_grch37_prev_assembly.py`. No existing test was changed or removed in this review.
* Evidence scripts (not tests; need moto or about two minutes): `docs/review/closure_probes/`.
* Documents: the register, `GEPER_DECISION_RECONCILIATION.md` section 10, this report.
* moto was installed only in the scratch test virtualenv, not in the repository or its lock files.

## What I need from you

Nothing blocks the review itself. Decisions and external steps that would move entries further:

1. **DATA-11:** whether to commission the follow-up migration for `samples`, `exceptions`, `users` and the `audit_log` tenant question.
2. **RPT-20:** whether to bind patient metadata into the manifest (a contract change) or only make `refresh_revision` refuse when the file changed.
3. **PIPE-12:** where trustworthy SHA-256 values for the model checkpoints come from.
4. **RPT-02:** Clinical review of the Platform Sample ID row, and Clinical and Legal/Privacy approval of the patient-identifier format.
5. **PIPE-08:** Clinical review of the confidence and priority effect before the flag is enabled.
6. **External steps:** a Docker build (OPS-N03, RPT-01), one CI run (TST-N07), the hospital proxy check (AUTH-11), a real-bucket contract run
   (RPT-01), the DBA executing 0017 and confirming 0019's history.

---

# Part 2: the founder-approved follow-ups (DATA-11, RPT-20, PIPE-12) and D-02 for RPT-02

Authority: the founder's instruction to finish the currently authorised closure work. Restrictions unchanged (scratch PostgreSQL 16 only, no hospital or production access or migration, nothing staged, committed or pushed, eight C3 files byte-identical, no default-OFF clinical feature enabled, the other 32 open entries not started).

## DATA-11: tenant isolation and least privilege (migration 0021)

* **Original problem (the half 0017 left).** `clinical_app` held table-wide UPDATE on `users`, `samples` and `exceptions`, and `audit_log` accepted an INSERT for any `org_id`.
* **Implemented.** `clinical/migrations/0021_tenant_isolation_and_least_privilege.sql` + rollback, `schema.sql` block and stamp, DBA runbook section 7c. Column-scoped UPDATE on the three tables (exactly the columns the code writes, read off the code); `org_id` immutable on them for every role; `audit_log` bound to the authenticated organisation (NULL still allowed); row-level security, enabled but not forced, on `users`, `samples`, `exceptions` and `audit_log`, with `clinical_retention` kept working through explicit policies. The data-access layer sets the transaction-local `clinical.org_id` from the authenticated `Session` (never from a bare argument), in the `transactional` and `auditable` wrappers.
* **Verified (scratch PG 16).** 58 tests with real logins as `clinical_app` and `clinical_retention`: every written column permitted and every other refused (a test pins each table's granted set against the literal lists), `org_id` immutable for the owner, cross-tenant SELECT, UPDATE, INSERT and audit write refused with the other tenant's rows proven to exist, org-less probe rows hidden from a tenant, the binding clears at commit, and the real `DataAccess` run over a `clinical_app` connection through login, failed login, identity, QC, disable, exceptions and the audit read. Existing structural pins updated for the new facts (`test_privilege_boundary.py`: three more column-scoped tables). Negative controls: table-wide grant restored (7 fail), RLS not enabled on `users` (3), audit insert policy permissive (1), org-immutable trigger removed (1), DAO does not bind the context (2 fail after I added the tests that pin it).
* **The limit, stated plainly.** The policies bind an authenticated transaction to its own organisation and catch a path that mislabels or crosses tenants. They are permissive when no organisation is bound (login, system actors), and they do **not** defend against a fully compromised application role, which can set the setting itself. A per-tenant database role would, and is a different architecture.
* **Not run.** The rest of the suite under the narrowed role (it runs as the owner); PostgreSQL 15 and 17; the hospital DBA executing 0021.
* **Final status.** FIXED AND VERIFIED (scratch only, per the register's migration convention).

## RPT-20: patient metadata bound into the signed manifest and the content hash

* **Implemented.** `report/patient_binding.py` (digest of the printed patient block); content hash **version 3** (versions 1 and 2 untouched, so nothing signed earlier is rewritten or stops verifying); `patient_meta_sha256` in the document and the manifest (the earlier fixed key-set pin updated, as approved); the server renderer binds its own block; `refresh_revision` refuses when the metadata file no longer describes the signed block, writes nothing, and says a legitimate correction is a **new report version**; the status inspector reports `patient_meta_changed` separately. A manifest without the key is not checked.
* **Verified.** 22 unit tests, 6 against a real clinical service; the original reproduction is now refused; 4 negative controls fail 7, 2, 2 and 6 tests. Existing pins moved with the version (`content_hash_version` 3, the manifest key set, the unknown-version case now 4).
* **Final status.** FIXED AND VERIFIED.
* **Note for you.** A tampered metadata file does not make the signed report itself invalid (its files still verify); it blocks deriving anything new from the edited file. That was a deliberate choice to avoid flipping existing linked runs that have extra hand-typed fields in the file into a "hold" state.

## RPT-02 and D-02

* **Implemented, without asking again.** D-02 enforced at submission validation: exactly one VCF sample column, equal to the platform sample UUID; multi-sample VCFs rejected (`vcf_multi_sample`), any other name `vcf_sample_mismatch`, with an exception owned by the lab operator and no engine run. 17 tests; 44 worker and handoff tests whose fixture VCFs used a placeholder sample name now name the sample UUID (assertions untouched). `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` stays OFF; no patient identifier is printed.
* **Final status.** FIXED BUT NOT VERIFIED (partial), because the identifier format is an external approval and the switch is off by design.

## PIPE-12: GEPER-maintained SHA-256 checkpoint manifest and independent verification

* **Implemented.** `geper/pipeline/models/checkpoint_manifest.json` (49 pinned artifacts and 4 bundles; source URL, digest, size, what it covers, provenance, `verified_on`), `checkpoint_integrity.py` (streaming SHA-256; mismatched, missing, unlisted, empty or malformed digests and missing files are refused; no bypass switch), and `docs/MODEL_CHECKPOINT_INTEGRITY.md` (provenance and exact commands, update procedure, what it does and does not prove, mismatch behaviour, known gaps). Wired before release and before **reuse** in SpliceBERT (archive digest before extraction, extracted files as a bundle, a failed refresh never replaces a good cache), SpliceFormer (before every `torch.load`), HyenaDNA, RNA-FM (all three routes before unpickling), Enformer, Borzoi, MMSplice (including the executed `layers.py`) and SPiP.
* **Where the digests come from.** GEPER computed them from real downloads on 2026-11-28 (two downloads where practical). They were cross-checked where an upstream publishes a checksum: the SpliceBERT archive against Zenodo's MD5, the MMSplice wheel against PyPI, the large HuggingFace files against their LFS oid, the SPiP files against SourceForge's sha256. **This is trust-on-first-use by GEPER, not an attestation by the model authors, and nothing here has been independently validated.**
* **Verified.** 121 new tests; the 711-test neighbouring set passes with 0 failures (77 skipped, mostly "needs real torch"); 27 mutations of the verifier and the loaders each made at least one test fail (each file restored and compared). Includes tampered cache rejected on reuse and archive digest checked before extraction.
* **What is not done, and what it costs.** ESM-2 `model.safetensors` (about 2.6 GB) and Evo 2 (tens of GB) were not downloaded tonight, so they are **not pinned and are refused (fail closed)**. That includes the ESM-2 cache the Docker image seeds, so those two models are **unavailable until someone pins them**. Borzoi `pytorch_model.bin` is not pinned. The RNA-FM edits were not run against real torch. The standalone Kaggle script and `scripts/compare_rna_fm_embeddings.py` are not wired.
* **Existing tests edited** (no assertion removed or weakened): the archive end-to-end tests now serve a manifest pinning each crafted archive (so they become "hostile but correctly hashed" cases); four tests that use synthetic fixtures stand the gate aside in the test only, not in production code.
* **Final status.** FIXED BUT NOT VERIFIED (partial).
* **Next action.** Pin ESM-2 and Evo 2 (needs a larger download than was attempted), run `test_rna_fm.py` and the loader suites with real torch, and have the digests independently re-derived before any clinical use.

## Part 2 regression on the final tree

| Suite | Result |
|---|---|
| `clinical/tests` | 4055 passed, 0 failed, 0 skipped |
| `geper/api/tests` | 1014 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4456 passed, 82 skipped, 31 deselected, 1 failed + 17 errors: all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline; needs real `torch`) |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (284 changed or new Python files), `mypy` (14 files) | clean |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | nothing staged; `HEAD` `903cade` on `c3-ps1-assembly-identity`; no scratch database left behind |

Failures met and fixed on the way (none by weakening a test): 9 in the first full run, all caused by my own changes and each corrected at the cause: a second `SECURITY DEFINER` function (dropped: the call-set migration pins exactly one, and the retention role cannot read `organisations`), four decorator tests that use a connection double (binding now skips a connection with no cursor), evidence scripts under `docs/` caught by the repository's "one release path" scan (renamed `.py.txt`), the `DATA-11` residual-surface test (now asserts the narrowed state), and fixtures whose VCF named a placeholder sample instead of the platform UUID (D-02).

## Part 2 classification

**A. Fixed and verified (75 of 114):** DATA-09, AUTH-16, PIPE-08 (flag OFF), RPT-20, plus the 71 earlier. (DATA-11 was listed here the same night and moved to B by the security review below.)

**B. Fixed but not verified (7):** (DATA-11 added by the security review: least privilege verified, tenant isolation not achieved.)

| ID | Exact blocker | Next action |
|---|---|---|
| DATA-11 | The application role chooses its own organisation context, and 36 of 40 organisation-scoped tables have no row-level security (docs/review/DATA11_ISOLATION_REVIEW.md) | Founder decides whether the database must resist a compromised application; if so, the DB-authenticated-session design (prototype shows the binding step) plus an independent security assessment |
| RPT-01 | Real S3 bucket never tested (emulator only); slim image never built; lock mode and staging retention undecided | Run `scripts/run_artifact_store_contract.py` against a disposable bucket; Docker build; founder decides lock mode and retention with Legal/Privacy |
| RPT-02 | Patient-identifier format awaits Clinical and Legal/Privacy; platform-sample-ID switch OFF pending Clinical review | Clinical reviews the row, then enable `CLINICAL_REPORT_PLATFORM_SAMPLE_ID`; approve the identifier format |
| PIPE-12 | ESM-2 (2.6 GB) and Evo 2 (tens of GB) not pinned and so refused; digests are GEPER's trust-on-first-use; RNA-FM edits not run with real torch | Pin the two; run the loader suites with real torch; independent re-derivation of the digests before clinical use |
| OPS-N03 | `docker build` never run (no Docker daemon) | Run the build |
| TST-N07 | CI never run (forbidden) | One CI run |
| AUTH-11 | Takes effect only in the hospital's reverse proxy | Hospital configures the proxy and runs the document's `curl` check |

**C. Open (32):** unchanged; not started.

**D. Blocked by external approval or infrastructure** (cross-cutting): Clinical review of PIPE-08 (flag OFF), of the Platform Sample ID row, and of the confidence/priority effect; Clinical and Legal/Privacy approval of the patient identifier; Legal/Privacy input on the object-lock mode and staging retention; hospital DBA execution of 0017 and 0021 and the 0019 history confirmation (PostgreSQL 15 and 17 not run); a Docker daemon; a CI run; a real S3 bucket; real torch for the loader suites.



---

# Part 3: security and integrity review of the same night's changes

See `docs/review/SECURITY_REVIEW_2026-11-28.md` (findings by severity), `docs/review/DATA11_ISOLATION_REVIEW.md` and
`docs/review/PIPE12_AUTHENTICITY_ASSESSMENT.md`. Outcome in one paragraph: DATA-11's row-level security can be forged by the application
role and covers 4 of 40 organisation-scoped tables, so it is least privilege plus defence in depth, **not tenant isolation** (status moved to
fixed but not verified, partial); none of the 49 pinned model artifacts is authenticated by its publisher (16 have an independent second
channel, 33 a same-origin checksum), which PIPE-12's own text now says. Register totals after the review: FIXED AND VERIFIED 75, FIXED BUT
NOT VERIFIED 7, OPEN 32 (114).

---

# Part 4: fast-track security sprint (DATA-11 architecture, PIPE-12 pinned references)

Restrictions unchanged: scratch PostgreSQL 16 only; no hospital or production access; no hospital migration executed; nothing staged,
committed, pushed or merged; the eight C3 files byte-identical; no default-OFF feature enabled; no clinical or ACMG/AMP policy change; the
other 32 open entries not started; no external approval or validation claimed.

## DATA-11: database-enforced tenant isolation, built and tested; not in force for the application

**Built** (migration `0022_database_authenticated_tenant_isolation.sql`, its rollback, DBA runbook section 7d,
`docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`):

1. **Database-authenticated sessions with hashed identifiers.** `sessions` and `patient_sessions` gain `token_hash` (SHA-256 of a 256-bit bearer
   token generated by the authenticator; the database never stores the token). Sessions are created only by `mint_session` and
   `mint_patient_session`, executable by `clinical_auth` alone.
2. **Deny-by-default row-level security on every organisation-scoped table** (derived from the catalogue; all 40 tables) for the new roles:
   `org_id = bound_tenant()`.
3. **Separate roles.** `clinical_web` (binds a token; no access to the session, credential or binding tables; cannot read password hashes or
   TOTP secrets; cannot mint), `clinical_worker` (the only role that may call `bind_system_tenant`), `clinical_auth` (credential checks and
   minting). The legacy `clinical_app` and `clinical_retention` roles are unchanged.
4. **No application-controlled organisation context.** The binding is a row in `clinical_private.tenant_binding`, a schema no application role
   can open, written only by SECURITY DEFINER functions, taken from a live session row found by token hash, one organisation per transaction;
   no policy reads a setting.

**Tested** (`clinical/tests/test_stab_data11_database_authenticated_isolation.py`, 54 tests, real logins as each role): deny by default on every
table for reads and writes; cross-tenant read, update and insert refused; the old setting ignored; expired, terminated, unknown, short and
session-id-as-token refused; binding ends with the transaction and does not reach another connection; no privilege on the session tables,
minting or system binding for web and worker; the authenticator cannot read sessions or bind; tokens stored hashed; no readable secrets; no
`SET ROLE`, DDL or policy change; definer functions pin their search path and are not executable by PUBLIC; legacy roles unchanged;
rollback restores the post-0021 catalogue and the migration replays. **Negative controls:** 11 mutations (policy reads the setting, session
table granted, minting granted to web, terminated sessions bind, system binder granted to web, secret column granted, a table skipped,
rebinding allowed, binding schema exposed, lifetime check removed, unbound made permissive) each fail the intended tests; a twelfth (dropping
the backend id from the binding key) is not a control, because transaction ids are cluster-unique.

**Pins updated, not weakened:** the call-set migration's "exactly one SECURITY DEFINER function" pin now lists the nine named functions; the
prototype review test that said "only four tables have RLS" now states the legacy position; `ORG_SCOPED` and catalogue-equivalence tests pass
unchanged (the binding table lives in a private schema; `schema_migrations` privileges for the new roles are deliberately left to the cutover).

**NOT done, and it is what stands between this and "tenant-isolated in the product":**

| Item | Why it matters | Next action |
|---|---|---|
| Application cutover | Nothing in the running application uses the new roles yet: an authenticator process (`clinical_auth`), the token cookie, the data-access layer binding through `bind_tenant` at the start of every transaction instead of the setting, web and worker connecting as the new roles | Application work; its own design and test programme |
| Drop the legacy permissive policies | Until then `clinical_app` and `clinical_retention` are still cross-tenant on 36 tables (the four that 0021 bound are the exception) | A cutover migration (not written) |
| Full suite as the new roles | The 4,000-test suite runs as the owner | After cutover |
| Independent security assessment | None has occurred | External; checklist prepared |
| PostgreSQL 15 and 17; hospital DBA execution of 0021 and 0022 | Not run | DBA; external |

Limits (also in the migration header): a compromised `clinical_auth` can mint for any user (keep it small, separate, monitored and audited); a
compromised `clinical_web` can use only tokens it has seen; `clinical_worker` may bind any organisation by design. **Status: FIXED BUT NOT
VERIFIED (partial).**

## PIPE-12: the four mutable references pinned

| Reference | Now | Refused | Evidence class |
|---|---|---|---|
| SpliceFormer production | commit `2c225dc23794007d7fc0db6b710b5addf2330303` (default of `GEPER_SPLICEFORMER_SOURCE_REF`) | any other commit, any tag, a non-40-hex string | independently cross-checked (Zenodo archive of the tag) |
| RNA-FM / mRNA-FM | HuggingFace revision `91d4a46d28d8054a7b429955e8fc0c253ba0afd6` on every fetch | any other revision (no fallback) | same-origin checksum |
| SPiP (GitHub files) | commit `cae95fe0ee7a2602630b7a4eacbf7cfa0e1763f0` (was `master`) | any other commit | same-origin checksum |
| MMSplice | `mmsplice==2.4.0`, wheel SHA-256 `d70a3a28...b60a`, installed with `pip --require-hashes --only-binary=:all:` in the Dockerfile and the runtime fallback | an installed version other than 2.4.0; any other wheel | independently cross-checked (PyPI wheel, sdist and GitHub blobs identical for the six files used) |

I re-checked the identifiers live myself (`git ls-remote` for the SpliceFormer tag and the SPiP head, the HuggingFace API sha, PyPI's JSON): all
match. **No artifact is publisher-authenticated** (no publisher of these signs releases or publishes a checksum; GitHub's `web-flow` signature only
shows GitHub performed a merge). Pinning removes silent drift; it adds no authentication; the SHA-256 values remain GEPER's trust-on-first-use
hashes, cross-checked as stated. The two SPiP transcriptome files on SourceForge cannot be pinned to an identifier (unversioned download URL).
294 tests in the pipe12 set pass; five mutations (movable tag back, RNA-FM without revision, SPiP back to master, Dockerfile hash dropped,
version check disabled) each fail the intended tests. Model weights and clinical interpretation behaviour are unchanged. **Status stays FIXED BUT
NOT VERIFIED (partial)**: ESM-2 and Evo 2 are still unpinned and refused; real-torch tests not run; no independent re-derivation.

## Part 4 regression on the final tree

| Suite | Result |
|---|---|
| `clinical/tests` | 4136 passed, 0 failed (one transient failure in `test_stab_slim_image_renderer` in the full run, a byte comparison of two PDFs rendered a moment apart; it passed on 7 isolated reruns and is probably clock-dependent; it is not caused by these changes and is recorded rather than hidden) |
| `geper/api/tests` | 1014 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4630 passed, 82 skipped, 31 deselected, 1 failed + 17 errors, all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline; needs real `torch`) |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (all changed Python files), `mypy` (14 files) | clean |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | nothing staged; `HEAD` `903cade` on `c3-ps1-assembly-identity`; no scratch database left behind |

Problems found and fixed during the sprint (none by weakening a test): the privilege copy in 0022 differed between a fresh and an upgraded database
for `schema_migrations` (excluded; the cutover grants it); the binding table made the readiness table census 42 instead of 41 (moved to the private
schema `clinical_private`); a negative control of mine left a stale grant on the private schema in the shared scratch database, which tripped two
readiness checks and two provisioning tests, so the migration now revokes every application role's access to that schema and table explicitly
(idempotent) and the polluted schema was dropped. Pinned: the call-set migration's definer-function list.


# Part 5: DATA-11 application cutover (founder decision: Option A, approved)

Restrictions unchanged: scratch PostgreSQL 16 only; no hospital or production database touched; no hospital migration executed; nothing deployed;
nothing staged, committed, pushed or merged; the eight C3 files byte-identical; no default-OFF feature enabled; no clinical or ACMG/AMP policy change;
the other 32 open entries not started; no external approval or validation claimed. **The independent security assessment and the hospital DBA's approval
remain mandatory before clinical deployment, and neither has happened.**

## What was built

Design, deployment order and residual risks: `docs/review/DATA11_APPLICATION_CUTOVER.md`. Assessment brief (sections H and I added): `docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md`.
DBA runbook section 7e and the 0023 rollback: `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md`.

| Requirement | What exists |
|---|---|
| 1. Authentication | `clinical/session_tokens.py` (256-bit tokens, strict canonical parsing); `login` / `patient_login` in `auth` mode mint through `mint_session` / `mint_patient_session`; only `sha256(token)` is stored; the cookie carries the token (HttpOnly, Secure, SameSite=Strict), not the row id; validation, idle refresh, logout and every revocation go through the database; only `clinical_auth` can mint |
| 2. Tenant binding | `_bind_database_tenant` in the data-access layer: the token is handed to `bind_tenant` on every transaction, the returned organisation, principal and session must equal the session object's, otherwise rollback and one generic refusal; no organisation argument anywhere on the request path; the audit rows of refused or failed calls are re-bound before they are written; a missing, malformed, unknown, expired, revoked, wrong-kind or mismatched token fails closed |
| 3. Roles | `clinical_web` serves requests, `clinical_worker` serves the workers (system principal is a marker, not a `sessions` row), `clinical_auth` verifies and mints; three DSNs with no fallback to the shared DSN (a process refuses to start without its own; `/readyz` names a missing one); migration 0023 retires `clinical_app` to INSERT on `organisations`, `users`, `role_assignments`, `audit_log`, binds `clinical_retention` to one organisation per transaction, drops all legacy permissive policies, adds tenant-bound administrator functions (organisation and actor from the binding, live Administrator required); bootstrap, secrets script, entrypoint, both compose files and deployment documents updated |
| 4. Tests | 164 in `test_stab_data11_application_cutover.py` with real logins for five roles: login, logout, expiry, revocation; forged, stolen, malformed, replayed, expired, wrong-kind and legacy-UUID tokens; hand-assembled session objects; all 40 organisation-scoped tables read and written across tenants as web, as worker and unbound; missing tenant context; pooled-connection reuse and rollback; web vs worker vs authenticator vs retention vs legacy permissions; 30 tests of attempts to change the tenant identity (forged setting, second bind, binding-table writes, search-path override, role switching, DDL, policy removal, injection-shaped text); the real HTTP application on the bound default; wiring pins; a clinical workflow as the request role and the worker; negative controls; proof from the migration's snapshot that the new roles hold exactly what the legacy role held minus the credential tables and the secret columns. Rollback and replay of 0023 and 0022 in `test_stab_data11_database_authenticated_isolation.py` |
| 5. Verification | table below; the PDF-renderer test investigated separately (next section) |

## The intermittent PDF-renderer test: root cause, not hidden, not weakened

`test_stab_slim_image_renderer.py::test_the_trimmed_tree_renders_the_same_report_as_the_full_tree` compares two PDFs rendered a few seconds apart. **Cause:** both
PDFs print a "PDF Rendered" row holding the wall-clock time at **minute** resolution (`geper/report/summary.py:1038`, `summary_short.py:450`, format
`%Y-%m-%d %H:%M IST`). Two renders on either side of a minute boundary differ by that one row.
**Reproduced** (script and output kept in the session scratchpad, `pdf_flake_repro.py`): two renders inside one minute are byte-identical (after the existing
PDF date/ID normalisation) for the full and the short PDF; one render, a wait for the next minute, a second render differ, and extracting the text of both
shows exactly one differing line in each PDF, `2026-11-28 22:06 IST` against `22:07 IST`. That is why it failed once in a full run and passed seven times alone.
**Fix, in the test only (the product is correct: a real report should say when it was rendered):** the two renders that are compared must fall inside one
wall-clock minute and are repeated if a boundary is crossed (up to five attempts, then the test fails); the logo-sensitivity control, which asserts the PDFs
*differ*, uses the same rule so that a minute change alone could not make it pass. Nothing is ignored in the comparison, and a new test pins the
three source facts the explanation rests on so it cannot go stale silently. Not changed: the product's PDF.

## Findings made and fixed during the cutover (none by weakening a test)

1. Migration 0022's post-condition counted tables through the privilege-filtered `information_schema`; as `clinical_web` (which by design cannot see the three credential tables) `/readyz` reported `schema_drift`. Rewritten on `pg_catalog` (0022 was not applied anywhere; the `schema.sql` stamp was regenerated). A pre-existing test had predicted this ("if a future REVOKE changes that, this row goes red"); it went red and was updated with the measurement.
2. Earlier migrations' post-conditions (0017: two, 0021: three) asserted privileges the cutover deliberately removes, which would have reported drift after 0023. Their files are frozen (checksums), so `clinical/migrate.py` gained an explicit table of superseded post-conditions by exact expression, effective only once 0023 is recorded.
3. Refusal and error audit rows were written after a rollback, outside any binding, and would have failed row-level security. They are re-bound from the same session first.
4. The patient-session validation path had to keep reading only the session row (the w133 ruling); a definer function over `patient_sessions` supplies the patient id.
5. Roughly 75 test modules ran the data-access layer as the legacy role; the call-set and several others now run on the pre-cutover state through `clinical/tests/precutover.py`, and the privilege-boundary suite (126 tests) now exercises the request role bound exactly as the application binds it. The module that proves the new roles hold what the legacy role held is `TestTheNewRolesHoldWhatTheLegacyRoleHeld`.
6. The processing compose file, secrets script, entrypoint and the in-process adapter tests assumed one shared DSN and one dependency for login and requests; updated, with their pins.

## Negative controls (11 mutations, all caught)

Binding disabled in the data-access layer; audit rows not re-bound; token kind not checked; system principal minting a bearer session; `session_touch` skipped;
the default flipped to legacy; the definer functions' administrator checks removed (a single layer is redundant by design: both had to go for the test to
fail); the legacy role keeping its table privileges; the retention policy unbound; the cookie value set to the row id; the web role falling back to the
shared DSN. Each fails the intended tests and every file was restored byte-for-byte. Negative controls inside the suite itself: row-level security
switched off, expiry removed, revocation removed, a grant to the legacy role, a legacy-style policy recreated, the system marker given to the request role.

## Part 5 regression on the final tree

| Suite | Result |
|---|---|
| `clinical/tests` | **4303 passed, 0 failed** (up from 4136: 164 cutover tests plus the retargeted and rewritten ones) |
| `geper/api/tests` | 1014 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4630 passed, 82 skipped, 31 deselected, 1 failed + 17 errors, all 18 in the protected `test_c3_grch37_full_engine.py` (same as the baseline; needs real `torch`) |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` clinical, geper, bridge; `mypy` (14 files) | clean (three older findings in two `kim_pipeline` test files, unchanged by this work, are listed here rather than fixed: unused import `math`, unused local `eur_prob`) |
| 8 protected C3 files | **8 of 8 hash-identical** to the baseline |
| Git | nothing staged; `HEAD` `903cade` on `c3-ps1-assembly-identity`; no commit, branch change, push or merge; the work is uncommitted in the working tree as before; the scratch database holds only the shared test database `agent8` |

## Register (114 entries)

FIXED AND VERIFIED 75, FIXED BUT NOT VERIFIED 7, OPEN 32. **DATA-11 stays FIXED BUT NOT VERIFIED**: the cutover is implemented and tested on scratch databases but is not
deployed, has had no independent assessment and no DBA approval.

## What remains, exactly

* **External, mandatory:** the independent security assessment; the hospital DBA's approval and execution of 0014-0023; PostgreSQL 15/17 (not run here).
* **Not run here:** the Docker image build and the Compose stack with the new secrets and DSNs (the compose files are parsed and pinned by tests, not executed); a load test of the policies on production-sized tables.
* **Accepted by design, for the founder to confirm (assessment section I):** `clinical_auth` can mint for any active user and holds UPDATE on `users` and `patient_logins`; `clinical_worker` can bind any organisation; the token reaches the database as a bind parameter (never enable parameter logging); every user logs in again at cutover; bound-session times come from the database clock.
* **Operational, nobody owns yet:** a schedule for `purge_tenant_binding()`; a scheduler for the retention purge (a library only).

## Part 6: final closure sprint (2026-11-29)

The 32 issues that were OPEN at the end of Part 5 were each worked: reproduced, fixed, tested with a negative control, and classified. Result: 15 FIXED AND VERIFIED, 14 FIXED BUT NOT VERIFIED, 3 REQUIRES MY DECISION, 0 OPEN. Evidence per issue, the commands that ran, and the list of founder decisions and external blockers are in `docs/review/CLOSURE_SPRINT_2026-11-29.md`. The FIXED BUT NOT VERIFIED entries each state what is missing: a GitHub Actions run, a Docker build, real network or model access, or an independent reviewer. None of this is an independent assessment, hospital approval or production validation.

## Part 7: the last three founder decisions (2026-11-28)

AUTH-15 (mandatory second factor), DATA-16 (retracted reports leave the patient portal) and RPT-19 (the patient sees a fixed withdrawal notice) were decided and implemented; the register has no OPEN and no REQUIRES MY DECISION entries (93 fixed and verified on scratch databases, 21 fixed but not verified because they need CI, Docker, real data or an outside reviewer). See `docs/review/CLOSURE_SPRINT_2026-11-29.md` section 8.
