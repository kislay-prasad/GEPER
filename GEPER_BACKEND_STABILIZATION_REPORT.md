# GEPER backend stabilisation report (repair sprint, 28–29 November)

Companion to `GEPER_BACKEND_MASTER_REGISTER.md` (the single issue register: every issue, its evidence, root cause, remediation, tests and status).
Nothing in this sprint was staged, committed, pushed or merged; no branch was created or deleted; no production database was touched and no migration was run against any real database. All changes are uncommitted in the working tree, on top of the uncommitted work that was already there.

## 1. Where things stand

| | Count |
|---|---|
| Issues in the register | **113** (96 confirmed, 12 suspected, 5 missing features) |
| FIXED AND VERIFIED | **42** (sections 3, 10-13) |
| FIXED BUT NOT VERIFIED | **4** (OPS-N03 image not built; RPT-20 docs half only; PIPE-12 extraction only; DATA-12 partial — see 10-13) |
| OPEN (no decision needed; not reached yet) | **41** |
| REQUIRES MY DECISION | **26** |
| BLOCKED | 0 |

Priority view: P0 — 12 fixed and verified, 1 partial, **0 open**, 16 waiting on your decision (RPT-01 and RPT-04 moved there in the second stretch). P1 — 18 fixed, 1 partial, 38 open, 7 decision. P2 — 5 fixed, 12 open, 3 decision.

"Verified" means: a regression test that fails on the old code and passes on the new (a negative control I actually ran — either the old file from git, or the fix switched off in a copy), plus the targeted suites around it. Where I could not do that the register says so.

## 2. Test results (exact)

All runs on a scratch PostgreSQL 16 cluster started for this sprint (`127.0.0.1:54350`, database `agent8`, flagged disposable), not on any real database.

| Suite | Result |
|---|---|
| `clinical/tests` (full, PostgreSQL) | **3669 passed, 0 failed** (16 min 31 s), after the fixes in section 5 |
| `geper/api/tests` (full) | 939 passed, 3 skipped, 1 deselected, **1 failed**: a test that checks a line number cited in a docstring (`submission_worker.py` cites `main.py:341`; my OPS-N09 edit moved the line to 358). I corrected the citation; `test_submission_worker.py` then passed (20). The full api suite was not re-run after that one-line docstring change. |
| `geper/tests` (full) | 57 failed, 4216 passed, 27 skipped, 29 deselected, 17 errors. **The failing set is identical to the pre-sprint baseline** (74 = 57 + 17): all stub / missing-dependency artefacts, including the 17 errors in the protected `test_c3_grch37_full_engine.py`, which needs a real `torch` that is not installed here. No new failure. |
| `mypy` (the CI-scoped ACMG path, `mypy.ini`) | Success: no issues in 14 source files |
| `ruff check` on all 123 changed Python files | All checks passed |
| C3 protected files (8) | `sha256sum -c` against the start-of-sprint hashes: all 8 OK |

An earlier full clinical run (3664 passed) found **5 failures, all caused by my own changes** — three tests that pinned role-less access to the exception worklist, one that pinned "a second failure after escalation opens a new exception", and one real deadlock (DATA-06 first used `FOR SHARE`, two simultaneous portal releases deadlocked on the unique index). Each was fixed or its test adjusted with a stated reason (section 5), re-run three times, and the whole suite was then run again (row above).

New tests written this sprint: about 141, in 18 new files. Roughly a dozen existing tests were changed, all listed in section 5 with why.

## 3. What was fixed (FIXED AND VERIFIED)

Genomic pipeline integration
- **PIPE-01 / 02 / 03** — a resumed run could carry results from a different VCF, a different build, or a reviewed report. The checkpoint is now bound to a SHA-256 of the VCF bytes + assembly + samples; a mismatch starts clean (the old file is moved aside, not overwritten), a reviewed document is refused, and results are keyed on original coordinates.
- **PIPE-04 / 15** — VCF records the engine silently dropped (invalid allele characters, POS < 1) are now counted exactly, example-listed (capped), written to the result document and shown in the reviewer-attention text of the PDFs and Markdown, so a reviewer can see that part of the file was not analysed.
- **PIPE-05** — assembly detection matched substrings anywhere in the header; it is now structural (`##reference=`, `##contig assembly=`), refuses when both builds are named or the declared build contradicts the chr1 length, and then requires `--assembly`.
- **PIPE-06** — ClinGen overlap queried the GRCh38 Ensembl REST for GRCh37 input; now routed by build.
- **PIPE-09** — 73 boolean environment parsers treated any unrecognised string (including an empty `GEPER_X_OFFLINE=`) as True. Now an explicit vocabulary; unset/empty = default; anything else fails at start-up. `GEPER_AI_ONLY` keeps its documented fail-safe (anything but 0/false/no/off = on) — my first version broke that and an existing test caught it.

Authentication and tenant isolation
- **AUTH-01** — exception work items had no role gate (a role-less account or an Auditor could read the worklist and overwrite resolutions). Reading needs a staff role (Auditor included) or the worker's System session; resolving needs an operational role; the action must be a known value; a second resolve is a no-op that keeps the first decision. Tenant isolation unchanged (another organisation's exception is still a 404).
- **AUTH-03** — the failed-login counter was a read-modify-write; parallel wrong passwords could stay under the lockout. Now one atomic UPDATE (staff and patient logins).
- **DATA-07** — one TOTP code could open two sessions in parallel; now a compare-and-set on the used step (replay audited).

Orders, samples, QC, data integrity
- **DATA-05** — place / cancel / receive could interleave and leave an order in a state none of them intended; now serialised on the order row with state predicates.
- **DATA-06** — a release racing a retraction could leave a consumer owed a notification that was never recorded; now both take the same row lock.
- **DATA-08** — audit decorators were stacked in the wrong order on five methods, so the audit row and the work were not one transaction; corrected and a structural test over all 111 doubly-decorated methods added.
- **DATA-02 (part)** — pipeline-record writing is System-only; read receipts need a staff role. The rest of DATA-02 is a decision (below).

Workers, storage
- **JOB-05 / JOB-09** — the same `submission_key` with a different VCF/sample/order was answered "200 replay" and silently attributed to the first sample; it is now **409** naming the differing fields. Concurrent identical requests no longer raise `IntegrityError` / `database is locked` (existence check and insert are one `BEGIN IMMEDIATE`): 8 simultaneous requests × 10 trials gives 1 created + 7 replayed, 0 exceptions.
- **JOB-02** — a job that always times out looped for ever (escalation fired while the last retry was running; the next failure opened a fresh exception at attempt 0). Escalation now waits for an in-flight retry, and a failure on an order whose exception is already escalated attaches to it instead of restarting the cycle. Not done: a cap on total engine attempts and per-organisation queue fairness (head-of-line blocking) — still open inside the register entry.
- **JOB-07** — the FASTQ scanner followed symlinks, so one organisation's `incoming/` could have another's reads recorded as its own. Symlinked files and a symlinked `incoming` directory are now refused by name; a file that changes size while being hashed defers that set instead of recording a fragment checksum.
- **JOB-13** — `update_status` wiped `interpretation_id` / `run_document_ref` on any call that did not repeat them; now preserved. The proposed predecessor-state guard was not added (existing tests force crash states through this method).

Deployment / config
- **OPS-N02** — the HPO gene-to-phenotype file was fetched over plain HTTP; default is https and a non-https URL is refused. (The optional SHA-256 recording was not added.)
- **OPS-N09** — an empty or blank `GEPER_CORS_ORIGINS` silently became `*` with credentials; now treated as not set, `*` is refused outside `GEPER_DEV_INSECURE=1`, entries are trimmed. The same shape in `kim_pipeline/api/main.py` is **not** changed.

Tests that could not fail
- **TST-N02** — `test_receipt_is_append_only` swallowed its own `assert False` and ran as superuser. Now runs as `clinical_app` and requires `InsufficientPrivilege` for UPDATE and DELETE; granting those privileges makes it fail.
- **TST-N03** — two "creates verified / not-verified audit entry" tests asserted nothing and never reached the audit code. They now assert the audit line, and a tampered-document case asserts refusal and no "verified" line.

## 4. Fixed but not verified

- **JOB-04** (truncated input): the engine parser now turns a truncated/corrupt `.vcf.gz` into a named `VCFParsingError` (negative control: the truncated test fails without it). Not done: the preflight validators still map I/O faults to content verdicts and do not read `.gz` to the end, and a plain VCF cut at a line boundary cannot be detected without a completeness contract from whatever places the file (manifest or expected checksum, atomic publish). That last part is your decision.

## 5. Behaviour changes you should know about, and existing tests I changed

None of these changes a clinical rule, interpretation, threshold or classification. They change how the platform behaves at its edges, and some existing tests pinned the old behaviour. I changed those tests only where the old assertion *was the defect*, and said why in the test:

| Change | Existing test(s) touched | Why |
|---|---|---|
| Replaying a `submission_key` with different work is 409 (JOB-05) | `test_submission_store.py` (×2), `test_interpretations_api.py` (×3), `test_processing_handoff.py` (×1) | They sent a different VCF/sample/consent under a reused key and expected a replay. They now send identical work for the replay and additionally assert the 409. |
| Role-less staff get 403 on exception routes (AUTH-01) | `test_w132_logout.py` (×2), `test_w139_remaining_w132_items.py` (×1) | They used the worklist as a cookie probe with a role-less account and expected 200. They now assert 403 ("authenticated, not permitted"), which still distinguishes from the 401 anonymous refusal. |
| A failure on an escalated exception attaches to it (JOB-02) | `test_phase_5d_retry_scheduler.py` (×1) | The test created a third exception with the same reason on an escalated order to get a distinct id; it now uses a different reason. The listing behaviour it tests is unchanged. |
| Stronger tests | `test_phase_7_commit2_amendments.py` (TST-N02), `test_content_verification.py` (TST-N03) | Strengthened, not weakened. |
| Malformed boolean env values fail at start-up (PIPE-09) | none | Intended. Previously they silently turned features on. |
| `GEPER_CORS_ORIGINS=*` refused outside the dev flag (OPS-N09); non-https HPO URL refused (OPS-N02) | none | Deployments that relied on either must set the dev flag / use https. |

## 6. Requires your decision (22)

Clinical or policy
- **DATA-01** — a patient born on 29 February crashes retention arithmetic. Fix needs a convention: does the 18th birthday fall on 28 Feb or 1 Mar in non-leap years?
- **DATA-03 / DATA-04 / TST-N01** — consent withdrawal is not honoured after queue time (placement, receipt, recording, approval, release), `check_consent` disagrees with the approved Policy C, and tests pin "withdrawn while the engine runs still records a completed result". All three are one consent-workflow decision.
- **RPT-03** — approval and release ignore consent, order state and cancellation.
- **AUTH-04** — an Administrator can grant themselves Interpreter + Approver and sign off and release alone (no second person).
- **RPT-02, RPT-05, RPT-06, RPT-11, RPT-12, RPT-16, RPT-21** — report identity, retraction/replacement validation, reviewer-disagreement handling, notification debts, LIMS export of retracted reports, superseded reports in the portal, no reject/return path. Each changes report workflow.
- **DATA-02 (rest)** — who may call `create_interpretation`, `create_report`, `create_reanalysis` (an earlier explicit ruling says this is separate), and whether a receipt may name a user other than the caller (existing tests pin it).
- **AUTH-07** — patient name/DOB in the append-only audit log.

Architecture / deployment
- **AUTH-02** — the login throttle is one global bucket behind the shipped reverse proxy; the right fix needs your trusted-proxy topology.
- **JOB-01 / PIPE-10** — Kim (FASTQ→VCF) resumes by sample id only. Latent (nothing in the clinical path calls it), and the right scope depends on D-18: is Kim supported or retired? If supported I will bind its checkpoint to the input hashes the same way as PIPE-01..03.
- **PIPE-07** — reference-sequence queries select the build on the default coordinate system (suspected).
- **JOB-04 (rest)** — storage contract for how VCFs are placed.

Migration (a separate decision from execution; nothing run)
- **DATA-09, DATA-11** — retention principal can rewrite `retention_days`; `clinical_app` keeps table-wide UPDATE on several tables. Both need a migration.

Other
- **TST-N12** — the 74 known `geper/tests` failures: one needs a decision (see the register).

## 7. Still open (67), the ones that matter most

P0 open: **RPT-01** (signed PDFs/JSON are not bound to the document the server sealed) and **RPT-04** (approval/release/retraction without a complete signing identity). The rest are P1/P2 across reports (RPT), pipeline (PIPE), workers (JOB-03 stranded `interrupted` jobs, JOB-06 infrastructure faults recorded as engine failures, JOB-08 memory, JOB-10/11/12), deployment (OPS-N03 unpinned HyenaDNA, OPS-N06 unhealthy workers not restarted, OPS-N10–N14) and tests/CI (TST-N06 hygiene guards off in CI, TST-N07 `bridge/` tests never run in CI). The register has the evidence and the proposed fix for each.

## 8. Known gaps in what I can claim

- **Not tested here:** Docker/compose behaviour (no engine), real torch / aligner stages, the protected C3 end-to-end test (needs real torch), anything against a production-sized or managed PostgreSQL beyond the earlier rehearsal work.
- **Mocked vs real:** the new pipeline tests drive the real `GeperPipeline.run()` with the per-variant engine, network prefetch, startup validation and PDF writers stubbed; the clinical and API tests use real PostgreSQL and the real DAO/worker/store. JOB-07's scanner tests use a recording fake DAO (what is tested is which files the scanner will hand over).
- **Single-shot negative controls:** each "fails before" statement was observed once in this session; the concurrency tests are deterministic interleavings where I could make them so (row-lock holders) and repeated-trial stress where I could not (JOB-09).
- **Not independently reviewed.** Nothing here is a security, clinical or migration approval.

## 9. Readiness

The backend is **not yet ready for a clinical go-live**; it is materially safer than it was at the start of the sprint. The data-integrity and tenant-isolation defects that could be fixed without a policy call are fixed and verified (cross-tenant FASTQ ingestion, wrong-sample replay attribution, lost update races on orders, login-throttle bypass, unauthenticated-in-effect exception edits, resumed-run contamination, unannounced dropped variants). What stands between this and a go-live is mostly **your decisions** (consent workflow, report identity/binding, who may create interpretations and reports, the Administrator-can-self-approve gap) and the report-binding work (RPT-01/04), not routine bugs.

Suggested order for the next session: (1) your answers on DATA-01, the consent cluster, AUTH-04 and D-18; (2) RPT-01 / RPT-04 / RPT-03; (3) JOB-03, JOB-06 and the remaining worker items; (4) deployment items OPS-N03/N06; (5) the CI gaps TST-N06/N07 so the new tests are enforced.

## 10. Second stretch (continuation): P0 closed out, P1/P2 started

The seven audits were already complete (reports in `SCR/audit2/AREA1..7`, register built from them); this stretch continued remediation. Final state of the P0 list: nothing open. Full results of the last runs: `clinical/tests` 3685 passed / 3 failed before two reverts below, the three were then fixed by the reverts and re-run (197 passed in the targeted re-run); `geper/api/tests` **950 passed, 3 skipped, 0 failed**; `geper/tests` 57 failed + 17 errors = the unchanged 74-test baseline, **no new failure** (checked by test id); ruff clean on all changed Python; scoped mypy clean; C3 hashes unchanged; nothing staged.

**Two P0s ended as decisions, not fixes**
- **RPT-04** (approve/release/retract as an account with no printed identity). I built the audit's fix, measured it, and reverted it: it reverses a recorded ruling (`test_r10_clinician_identity` pins "legacy accounts approve exactly as before; the gate is at the point of use") and broke 242 tests / 74 fixture errors; in production it would stop every Approver without a recorded identity from approving. Options in the register.
- **RPT-01** (signed PDFs not bound to the sealed document): blocked by the already-recorded decision DBP-04 (which byte string is the signed object).

**Two more reverts the full clinical run forced** (each contradicted a recorded structural guard, so they are decisions): **AUTH-11** (response-security-header middleware vs the "clinical app adds no middleware" guard; the proxy is the recommended place) and **AUTH-13** (system-principal sessions as bearers; the fix needs a `users` read in session validation, which a guard records the human refused).

**Fixed and verified in this stretch** (details, files and negative controls per item are in the register): RPT-07 (release re-verifies the approval hash), RPT-09 (corrupt patient meta is never overwritten), RPT-15 (LIMS export needs server approval), RPT-17 (CSV formula injection), RPT-18 (PDF markup in engine strings), AUTH-06 (login field bounds), AUTH-10 (duplicate patient e-mail is a 409), JOB-10 (store waits for a busy lock), OPS-N08 (stand-in engine refused), OPS-N11 (malformed security tunables), PIPE-14 (REF mismatch always reaches the document), TST-N13 (a test that compared a directory with itself). **Fixed but not verified:** OPS-N03 (Dockerfile pins the HyenaDNA commit; a static test checks it, but no Docker engine here to build the image).

**Residuals worth knowing:** no request-body size cap (AUTH-06; proxy/ASGI), no WAL for the SQLite store pending your confirmation of the volume type (JOB-10), the stand-in engine file is still inside the image (OPS-N08), and a handful of audit items I looked at and left alone because their evidence needs a real fixture (PIPE-08, suspected) or a deployment/CI change I cannot run here (TST-N04..N07, N09..N11, OPS-N05..N07).

**Behaviour changes to be aware of:** a `GEPER_ALLOW_STANDIN_ENGINE=1` flag is now needed to run the stand-in engine; malformed `CLINICAL_LOGIN_*` values refuse to start; a release of a report whose seal no longer verifies is refused (400); a sign-off with an unreadable `geper_patient_meta.json` is refused before anything is written; a linked run's LIMS export needs the server to say approved/released.

## 11. Third stretch: the requested list, the decision sheet, and integration results

**Decision sheet:** `GEPER_DECISION_SHEET.md` — all 26 pending decisions (the 22 you counted plus RPT-01, RPT-04, AUTH-11, AUTH-13), grouped into nine decisions with a recommendation, consequences and dependencies each. Nothing in it is implemented.

**RPT-01 and RPT-04 — investigated, not fixable within approved policy.** RPT-01 (which object is signed) is recorded in the earlier register as needing clinical approval (D-06/D-07); the audit's smallest step presupposes that choice. RPT-04 reverses the R10 ruling pinned by `test_r10_clinician_identity`, and gating *retraction* would also have blocked a safety retraction by an Approver without a printed identity. Both are in the sheet with a recommended option.

| ID | Result | Evidence |
|---|---|---|
| JOB-04 | **Fixed and verified** (gz half): preflight reads a compressed VCF to the end of its stream; truncated/corrupt -> `vcf_unreadable`. Plain-text truncation needs the storage-contract decision | 5 new tests; control: 2 fail; `test_clinical_domain` 122 pass |
| JOB-02 | **Fixed and verified**: hard cap on engine attempts per submission (`GEPER_MAX_ENGINE_ATTEMPTS`, default 10; requeue refuses past it) and round-robin queue order across organisations | 8 new tests; control: 2 fail |
| JOB-13 | **Fixed and verified for the safety-relevant transition**: `complete` is terminal (`InvalidStatusTransition`, `force=True` override). A FULL predecessor table was tried and **not adopted**: 19 existing tests seed arbitrary statuses through `update_status`. Seven tests that deliberately force a completed row back now pass `force=True` | 9 tests; control: guard test fails |
| OPS-N02 | **Fixed and verified**: the fetch already recorded a SHA-256 (found on inspection); the gap was verification. A cache that no longer matches its recorded hash is not reused, not even as the stale fallback | 7 tests; control: 2 fail |
| OPS-N09 (kim) | **Fixed and verified** in `kim_pipeline/api/main.py` | 9 tests; control: 7 fail; kim `test_api` 61 pass |
| API suite | complete rerun, **0 failures** (the earlier failure was a docstring line citation, already fixed) | 962 passed, 3 skipped, 1 deselected |
| RPT-08 (next defect) | **Fixed and verified**: PDFs are dry-run rendered before any clinical write | new test + 962 api pass |
| OPS-N10 | **Fixed and verified**: root-owned secrets no longer suggest `CLINICAL_UID=0` | 1 test; control fails |
| RPT-20 | docs half only (see register) | 2 tests |

**Integration run, final state of this tree**

| Area | What ran | Result |
|---|---|---|
| Clinical API + database | full `clinical/tests` on a real PostgreSQL 16 (HTTP via the real FastAPI app, real DAO, real migrations/bootstrap) | **3689 passed, 0 failed** |
| Background workers + storage | full `geper/api/tests`: real worker/retry processes, real SQLite store, real clinical database, real subprocess engine (the stand-in) | **962 passed, 3 skipped, 0 failed** |
| Genomic pipeline + reports | full `geper/tests` (real PDF/CSV/JSON generation, resume/assembly/VCF parsing, orchestrator driven with per-variant stages stubbed) | 57 failed + 17 errors = the unchanged 74-test baseline (stub/missing-dependency artefacts incl. the protected C3 test); one new failure caused by my RPT-08 change (`test_signoff_publication_crash`) was fixed and its file re-run (76 passed). The full `geper/tests` run was **not repeated after that last fix** |
| kim_pipeline | full run | 1315 passed, 4 failed — all environmental (2 need `PYTHONPATH` for the `shared` package, 2 need `setuptools`, absent in this venv); the two path ones pass with `PYTHONPATH` set |
| Lint / types / protected files | ruff on all changed files; scoped mypy; C3 hashes; staging | all clean / 8 of 8 unchanged / nothing staged |
| Docker | `docker compose config` on all three compose files | **valid**. The Docker CLI is installed but **there is no daemon** (`/var/run/docker.sock` absent): no image was built, no container started, the compose-run validation scripts and the OPS-N03 image change were **not exercised** |

**Still mocked or untested — stated plainly**
- **Docker:** nothing built or run (above).
- **The real engine:** every worker test uses the stand-in engine; the real engine needs torch/model weights/network and is not run. The real aligner (Kim FASTQ->VCF) is not run.
- **External data sources** (ClinVar, gnomAD, Ensembl, dbSNP, BLAST, ClinGen): not contacted; pipeline tests use fixtures/stubs. PIPE-08 (GRCh37 dbSNP matching) is unverified for exactly this reason.
- **PostgreSQL:** version 16 only in this run (earlier sprints covered 15/17 for the migration work); no managed-service or production-sized database.
- **Proxy / TLS / browser:** AUTH-02/AUTH-11 behaviours depend on a reverse proxy that does not exist here.
- **Concurrency:** deterministic interleavings where possible, repeated-trial stress otherwise; not a soak test.
- **CI:** none of this ran in the project's CI.
- **Process note:** two fixes I built this stretch contradicted recorded guards and were reverted before (AUTH-11, AUTH-13, RPT-04); this stretch's JOB-13 full table was likewise abandoned. Those are decisions, not defects waved through.

## 12. Next defect: AUTH-09 (input bounds)

Patient names are now 1 to 300 characters without NUL bytes (400 after the role gate; an unauthorised caller still gets 403 first); a list `offset` is capped, a NUL in `q` and the `9999-12-31` date overflow are 400 instead of 500; audit-detail strings are NUL-escaped and cut at 4000 characters in the shared audit writer, so a failed attempt keeps its audit row and a 2 MB value is no longer copied into the append-only log. 5 new tests (3 fail with the changes reverted). Full runs after the change: `clinical/tests` **3695 passed, 0 failed**; `geper/api/tests` **962 passed, 3 skipped, 0 failed**. Residual: other free-text filters and request bodies are not yet bounded.

## 13. AUTH-09 follow-up and the next confirmed P1 defects

**AUTH-09 follow-up — complete (fixed and verified).** Root cause: only some fields were checked, and only for vocabulary; length, NUL bytes and numeric range were checked nowhere, so hostile values reached the database (500s, lost audit rows) or were stored whole.
- *Central* (`clinical/data_access.py`): every bound parameter is screened for NUL bytes, and PostgreSQL data exceptions (SQLSTATE 22xxx, except division by zero, which would be our own defect) become `ClientDataError` — a `ValueError`, so a 400 — with fixed text that never repeats the value. The audit writer escapes NUL in resource ids as well as details.
- *Filters:* `state`, `priority`, `scope`, `status` and the worklist `owner` are at most 200 characters (every vocabulary they filter is a short word).
- *Bodies* (checked after each method's role gate, so 403 still comes first): notes, reasons, `basis` and `clinical_indication` at most 10,000 characters; scope, priority, sample type at most 200; patient-login e-mail 320 and password 1024; clinician-identity fields 300; patient name 1 to 300. None may contain NUL.
- *Routes:* the worklist, exception-resolve, consent and patient-login routes now answer these as 400 (the first two used to answer 500).
- *Existing contracts:* every limit sits far above any value the product writes; no existing test disagreed. Not touched: reviewer-claim and genome/call-set bodies (they have their own bounds), and `create_user` (no HTTP route).
- *Tests:* `test_stab_auth09_input_bounds.py` (5) and `test_stab_auth09_route_census_hostile_inputs.py` (7). The census is built from the app's own OpenAPI document, sends a NUL byte, a 300 KB string and an out-of-range integer to every mounted route as three different staff roles, and requires no 5xx and no unhandled exception, so routes added later are covered automatically. With the fixes switched off it reproduces the audit's worklist 500.

**Next confirmed defects fixed this batch**

| ID | Root cause | Fix | New tests | Remaining risk |
|---|---|---|---|---|
| AUTH-05 | audit `actor_role` was "newest assignment" | the role that satisfied the call's gate; cleared per top-level call | 3; control: 2 fail | rows written before keep the old value |
| DATA-12 (partial) | an already-superseded consent was silently overwritten; simultaneous withdrawals overwrote the first time | supersession of an already-superseded consent is a 400; withdrawal locks the row (first time/actor survive) | 5 (incl. 4 threads: 1 ok, 3 refused) | a supersedes pointer matching nothing is still accepted (an existing test pins it) -> decision sheet; no `UNIQUE(org_id, superseded_by)` (migration) |
| TST-N09 | tenant isolation relied on each author writing a twin test | mechanical census: org B calls every id-bearing route with org A's real ids; no 2xx and no existence oracle | 1; control (org predicate dropped) fails | only patient/consent/order/exception/test/user ids are exercised |
| PIPE-12 (partial) | the SpliceBERT archive filter was a prefix test that admits `..` | only normalised regular files inside the checkpoint prefix; `data` filter where available | 2 | no checkpoint SHA-256 pinning (no trusted values to pin); the standalone kaggle script is unchanged |
| OPS-N06 | Compose never restarts a merely unhealthy worker; the docs implied it did | docs corrected; opt-in watchdog `GEPER_WORKER_WATCHDOG=1` exits the worker when its loop is silent past the role's limit | 5; control: 2 fail | off by default (a deployment choice); no alert path |

**What I narrowed after the full runs caught conflicts (not weakened tests).** My first DATA-12 refused a `supersedes_id` that matched nothing; an existing test (`test_w162`) pins that as a 201, and a structural guard (`test_dbp31_transaction_guard`) forbids writing before refusing in the withdrawal path. Both were respected: the change was narrowed to the non-conflicting parts, and the pointer question is in the decision sheet.

**Test results after this batch (exact)**
- `clinical/tests` (real PostgreSQL 16): **3711 passed, 0 failed**.
- `geper/api/tests`: **967 passed, 3 skipped, 1 deselected, 0 failed**.
- `geper/tests`: 57 failed + 17 errors = the unchanged 74-test baseline; compared test by test, no new failure.
- `ruff` on all changed Python files and scoped `mypy`: clean. The 8 C3 protected files: unchanged (`sha256sum -c`). Nothing staged; `HEAD` unchanged.

**Open P1 items examined and deliberately not changed**
- TST-N06 / TST-N07 (CI never runs `bridge/` tests, hygiene guards off in CI): the fix is an edit to the CI workflow, which I cannot run here; `bridge/tests` do pass locally (24).
- AUTH-12 (a PostgreSQL connection per anonymous request): the real fix is a connection pool, which changes per-request connection semantics the `transactional` decorator relies on.
- PIPE-08 (dbSNP matching on GRCh37, suspected): needs a real GRCh37 dbSNP fixture to confirm.
- Everything else on the open P1 list needs a decision or a migration (see `GEPER_DECISION_SHEET.md`).

## 14. Founder-decision Batch 1 (DATA-12, RPT-03, RPT-05, RPT-12, RPT-16)

Authority: founder decisions 3, 14, 15, 18, 19 (recorded wording in `GEPER_DECISION_RECONCILIATION.md`, written before any code was changed). No migration, no production database, no protected file touched.

| Issue | Change | Where |
|---|---|---|
| DATA-12 | a `supersedes_id` that names no consent of this patient and organisation answers **404** and records nothing; an already-superseded target is refused | `clinical/data_access.py` `record_consent` |
| RPT-03 | approval and release refuse when the order is cancelled or the consent withdrawn (`ConsentOrOrderBlocksReportError`); the engine result may still be recorded as a draft; an already released report keeps its state | `_approve_report`, `_release_report`, `_require_report_consent_and_order_active` |
| RPT-05 | a retraction's replacement must be the same patient's report (same organisation was already structural); unresolvable patient refused | `retract_report` |
| RPT-12 | LIMS export (JSON and CSV) of a retracted report fails closed: no file, `export_blocked` audit entry | `geper/report/export_lims.py` |
| RPT-16 | a superseded report cannot be released to the portal | `_release_report` |

**Existing tests changed (each pinned behaviour the founder decision reverses; nothing weakened):** `test_w162` (201 -> 404), `test_stab_data12` pointer test, six rows in `test_consent_characterization` (approve/release after withdrawal now refused), `test_w136` positive twin (original released to the portal *before* it is amended), `test_w169` (late portal release of a superseded original is now asserted refused; edge pinned in w136), four rows in `geper/tests/test_report_revision_status.py` and two in `geper/api/tests` (retracted export now refused; CSV column layout re-pinned on a non-retracted status; positive twin added for the service path).

**New tests:** `clinical/tests/test_stab_founder_batch1_report_rules.py` (6). Negative controls: with the RPT-03/RPT-05/RPT-16 checks removed, 5 of the 6 fail; the sixth (`test_a_retraction_without_a_replacement_is_unchanged`) passes by design, as it guards behaviour that must NOT change. With the RPT-12 refusal removed, 7 tests fail. Both files restored byte-identically (`cmp`).

**Results (each suite run alone against its own database; runs that were executed concurrently on one database produced spurious "Authentication failed" errors and were discarded, and a `-n 4` run that executed nothing was not counted):**
- `clinical/tests`: **3717 passed, 0 failed, 0 errors**
- `geper/api/tests`: **968 passed, 3 skipped, 0 failed**
- `geper/tests`: 57 failed + 17 errors = the **unchanged 74-test baseline** (same ids as the original run; no new failure, none fixed)
- ruff clean on all changed Python files; scoped mypy (`mypy.ini`): no issues in 14 source files; C3 protected files: 8 of 8 unchanged; nothing staged; `HEAD` still `903cade`.

**Not covered by this batch:** cancelling queued/running jobs (decision 2 beyond the approval/release block; conflict C1 with decision 14 is still open); RPT-06, RPT-11, RPT-21, RPT-01, RPT-02, DATA-01 (need design or approvals, see the reconciliation).

## 15. Founder-decision Batch 2 (AUTH-04 and mandatory two-person approval)

Authority: founder decisions 4 (AUTH-04), 12 and D-05 (mandatory two-person approval). No migration, no production database, no protected file touched. Conflict C4 stands: only the **Approver** self-grant is refused (the founder's words); Interpreter self-grant is unchanged.

**What changed**

| Where | Change |
|---|---|
| `clinical/data_access.py` `assign_role` | an Administrator cannot grant THEMSELVES Approver (`SelfRoleGrantError`, an `AuthorizationError`, after the Administrator gate, before anything is read or written) |
| `_approve_report` | refuses (`TwoPersonApprovalError`) when the approver, or the user acting in the session, **created the report or recorded any reviewer claim on it**. Placed after the state check and before the consent check and every write, so a refused approval changes nothing. Retraction is deliberately outside the rule |
| `clinical/review_endpoints.py`, `clinical/admin_endpoints.py` | the two routes answer 403 **with the specific reason** (no identifier in it) instead of the generic 403 |
| `geper/review/signoff.py`, `geper/review/cli.py` | the sign-off tool was one person doing claim, submit and approve. It is now two steps: **`prepare`** (an Interpreter records the concurrence with stated grounds and submits; signs no file) and **`approve`** (a different Approver; refuses a still-draft run with a message that says to run `prepare`; takes no reason; the manifest records `approval_model: two_person`). New CLI subcommand `prepare` |

**Fixture impact, measured before fixing (the full suites, rule on, nothing else changed):** clinical **248** tests broke (156 failed, 92 setup errors), all from one cause, a fixture in which one all-roles account prepares and approves; API **87** (all from the sign-off tool's one-person flow); `geper/tests` **0**.

**Fixture changes (each test keeps what it proved; nothing was weakened):** a shared helper `clinical/tests/second_approver.py` (a separate Approver, created lazily through the real `assign_role`, so the positive path is exercised too) used in `test_w135`, `test_w134`, `test_w136`, `test_genome_analysis_endpoints`, `test_consent_characterization`; per-file separate approvers in `test_w122_retraction` (the Interpreter prepares, `approver_a` signs, so identity assertions on Dr A. Rao still hold), `test_content_immutability_trigger`, `test_report_state_is_a_control` (the concurrence is recorded by the preparer), `test_w117_sole_signatory`, `test_w120_audit_resource_id`, `test_stab_founder_batch1_report_rules`. In `geper/api/tests` the shared linked-run fixture is now a *prepared* run (`linked_run_dir`), with `draft_linked_run_dir` kept for override-before-approval and prepare tests; refusal tests now assert "still under review with only the preparer's one claim" where they used to assert "draft, no claims"; the test that asserted a reason is required by `approve` now asserts it is required by `prepare`.

**New tests:** `clinical/tests/test_stab_founder_batch2_two_person.py` (11): self-grant refused and nothing written; a grant to someone else and a second administrator's grant work; Interpreter self-grant unchanged; the Administrator gate runs first; the creator cannot approve and the report is untouched; a claim-recorder cannot approve; a session cannot record the preparer as the approver; separate Interpreter and Approver complete the workflow and the integrity hash verifies; the preparer may **retract** (outside the rule); a released report can still be retracted **after consent withdrawal**. Plus `TestMandatoryTwoPersonApproval` (6) in `test_signoff_clinical_link.py`, a two-person negative and positive end to end through the tool and the service in `test_signoff_over_http.py` (also `prepare` over the CLI), the adapter state machine, and an HTTP route test for the self-grant 403 in `test_w152_admin_surface.py`.

**Negative controls:** with the two-person check removed, 6 of the new tests fail (4 in the clinical file, 1 through the tool, 1 through the service); with the self-grant check removed, 1 fails (the others in that file guard behaviour that must not change). `clinical/data_access.py` was restored byte-identically (`cmp`) after each.

**Results (each suite alone, serial):**
- `clinical/tests`: **3729 passed, 0 failed, 0 errors**
- `geper/api/tests`: **976 passed, 3 skipped, 0 failed**
- `geper/tests`: 57 failed + 17 errors = the unchanged 74-test baseline (identical ids); none new
- ruff clean on every changed Python file; scoped mypy: no issues in 14 source files; 8 of 8 C3 files unchanged; nothing staged; `HEAD` `903cade`

**Remaining risks**
1. **Deployment impact.** A hospital that signs with one all-roles account can no longer sign: it needs two people (an Interpreter and a separate Approver). That is the decision, but onboarding and runbooks must say so.
2. **The claim kind is still `sole_signatory`.** Renaming it needs a schema change. It now records the *preparer's* own concurrence (never an independent second clinician's), and the code and docstrings say so.
3. **"Prepared" is defined as creator-or-claim-recorder.** There is no `submitted_by` column. A person who only clicked "submit" (the Interpreter always records the claim first in the tool) is covered; a path that submits without recording a claim would not be, and cannot exist in the tool.
4. **Unlinked, filesystem-only sign-offs** (no clinical record) are untouched: there is no server-side report to enforce the rule on.
5. `create_report` still has no role gate (DATA-02, pending).
6. Not yet done: the interpretation-creation role gate (DATA-02), and everything in the later batches.

## 16. Founder-decision batches 3 to 5 (perimeter and privacy, cancellation, Kim, test environment)

Authority: the founder decision record (AUTH-02, AUTH-07, AUTH-11, AUTH-13, JOB-01/PIPE-10, PIPE-07, TST-N12, and DATA-03/DATA-04/TST-N01 with RPT-03). No migration, no production database, no protected file touched (8 of 8 C3 files byte-identical, checked after every batch). Everything is uncommitted and unstaged; `HEAD` is `903cade`.

| Decision | What now exists | Evidence |
|---|---|---|
| AUTH-02 | `CLINICAL_TRUSTED_PROXIES` (addresses/CIDRs; bad entries dropped). Unset = nothing trusted, header ignored (unchanged). A request from a configured proxy is attributed to the rightmost hop that is not itself a trusted proxy; any other case falls back to the socket peer. Used by the login throttle and the address recorded on a session | 14 DB-free tests; controls: 6 fail with the header ignored, 4 with it trusted from anyone |
| AUTH-07 | `patient_created` audit entries (success, denied and error rows) carry `sex` only; no name or date of birth. Existing rows untouched | 2 tests; control: 2 fail with the old builder |
| AUTH-13 | guard test: no logging call in the modules that mint or use the system session takes a session id (with a known-positive); the system session id reaches no audit row | behaviour unchanged, no schema change |
| AUTH-11 | `docs/DEPLOYMENT_SECURITY_HEADERS.md` (the four headers, nginx example, trusted-proxy setting); guard that the clinical app has no middleware | status FIXED BUT NOT VERIFIED: it takes effect only when the hospital configures its proxy |
| Cancellation (DATA-03/TST-N01) | queued job whose order was cancelled or consent withdrawn: terminal `cancelled` (never retried); running job: the order and its consent are re-read every `GEPER_CANCEL_POLL_SECONDS` (default 10) by a watcher thread, and the engine process group is stopped gracefully (escalating to a hard kill), nothing it wrote is recorded, the order keeps its exception; a result that completes before the interrupt lands is recorded as a draft and cannot be approved or released | 9 tests; controls: 2 / 3 / 1 fail with each piece removed |
| JOB-01 / PIPE-10 | the Kim checkpoint records the SHA-256 of R1 (and R2); resuming completed stages for different reads under one sample id is refused, as is a legacy checkpoint with no recorded inputs | 10 tests; control: 3 fail with the check removed |
| TST-N12 | explicit `skipif(stubs active)` on exactly the 54 stub-dependent tests (23 + 13 + 10 + 6 + 2) plus one more of the same kind (`test_provenance`); `einops` installed in the test environment (already in `geper/requirements.txt`, so CI runs them) | `geper/tests` failures 74 -> 18 (all in the protected C3 test file), skipped 27 -> 82 |
| PIPE-07 | read-only inspection done (hashes identical before and after). The recorded real responses show `coord_system_version=GRCh37` on the main host returns the GRCh37 sequence, so `/sequence/region` selects the build correctly. `/overlap/region` (MMSplice) is not in the fixtures: unverified, needs a live smoke test | no code change justified |

**Existing tests changed because a founder decision reverses what they pinned (none weakened):** `test_clinical_domain` and `test_w162` (audit details no longer carry name/date); the two queued-job rows in `test_worker_consent_withdrawal_during_run` (`failed` -> `cancelled`).

**Results of the last full runs (each suite alone, serial):**
- `clinical/tests`: **3754 passed, 0 failed**
- `geper/api/tests`: **982 passed, 3 skipped, 0 failed**
- `geper/tests`: 4263 passed, 81 skipped, **2 failed + 17 errors**, all in `test_c3_grch37_full_engine.py` (protected; needs real torch) except `test_provenance`, marked afterwards and re-run (39 passed, 1 skipped); the whole suite was not repeated after that one mark
- `kim_pipeline/tests`: **1329 passed, 27 skipped, 0 failed** (with `setuptools` and the repo root on the path in the test environment)
- ruff clean on every changed file; scoped mypy: no issues in 14 source files

**Remaining risks:** (1) the in-run re-check is a poll, so a result that completes inside the interval is recorded as a blocked draft (by design, reading R-b); (2) a cancelled job's order exception is written best-effort: if the clinical database is unreachable at that instant the exception is missing, the cancellation itself is on the submission and in the log; (3) the watcher uses the worker's clinical connection from a second thread while the main thread waits; the main thread stops and joins the watcher (30 s bound) before using it again; (4) AUTH-02 and AUTH-11 are effective only when the hospital configures them; (5) hashing large FASTQ files adds start-up time to a Kim run.

## 17. Overnight autonomous sprint (final)

Authority: the founder decision record, the scratch-only migration clarification and the overnight instruction. **Nothing is staged, committed, pushed or merged; no branch was created or deleted; `HEAD` is `903cade` on `c3-ps1-assembly-identity`; no production or hospital database was connected to, inspected or modified; no migration was executed anywhere except on disposable scratch databases of a local PostgreSQL 16.15; all 8 protected C3 files are byte-identical to the start (hash comparison after the last run).**

### 17.1 Results of the final full runs (each suite alone, serial, after the last code change)

| Suite | Result |
|---|---|
| `clinical/tests` | **3836 passed, 0 failed, 0 errors** (includes the 28 migration tests on scratch databases) |
| `geper/api/tests` | **994 passed, 3 skipped, 1 deselected (`live_network`), 0 failed** |
| `geper/tests` | 4263 passed, 82 skipped, 31 deselected, **1 failed + 17 errors, all 18 in the protected `test_c3_grch37_full_engine.py`** (needs the real `torch` model stack; same 18 as the previous stretch) |
| `kim_pipeline/tests` | **1337 passed, 27 skipped, 0 failed** |
| `bridge/tests` (run from `geper/`, as CI now does) | **30 passed** |
| ruff check | clean on all 234 changed or new Python files (`ruff format --check` would reformat 45 of them, formatting only; CI does not run it; not applied, to avoid unrelated churn) |
| mypy (`mypy.ini`) | no issues in the **14 configured source files**; that scope does NOT include any file changed in this sprint (the clinical, worker and sign-off code is outside it). Extra, informal: `--strict` on the two new `report_binding.py` copies: clean |

**Baseline comparison for `geper/tests`:** original 74 failures = 56 stub or missing-dependency artefacts (now explicit `skipif`, stubs active, `einops` installed) + the 18 protected-C3 tests that need real `torch`. Now: 18 failures, all the protected C3 file. **Real regressions: 0.** Skipped is not passed: 82 skipped there, 3 in api, 27 in kim.

**A first full clinical run during this stretch found 14 failures and 5 errors, all caused by this sprint's own changes** (new triggers and grants, new routes and methods, the Interpreter gate), and all fixed before the final run above: structural guards that count routes, handlers and tables (updated, none weakened), tests whose raw-SQL owner-level edits are now stopped by the new triggers (`tamper` now lifts the new guard for the same single statement), tests that expected a trigger error where the privilege now refuses first (accept either, both mean "refused"), two tests that pinned the old defect ("a cancelled order can be restored", "interrupted rows stay interrupted"), and two negative controls that used `create_report` as the example of an ungated method (moved to `ping`/`session_valid`). Three scratch databases leaked by interrupted runs (two of mine from the earlier rollback comparison, one from a killed trigger test) broke the bootstrap test (`DROP ROLE` blocked); they were dropped. One of my own changes (AUTH-08) was **reverted** because it contradicts a standing ruling (17.4).

### 17.2 Issue totals, start to end of the overnight stretch

Start: FIXED AND VERIFIED 56, FIXED BUT NOT VERIFIED 4, FOUNDER ANSWERED PENDING 11, OPEN 42 (113). **End: FIXED AND VERIFIED 69, FIXED BUT NOT VERIFIED 8, FOUNDER ANSWERED PENDING 1 (RPT-02, external gate), OPEN 35.** The register has the per-issue evidence.

* **Fixed and verified (13 more):** DATA-01, DATA-02, DATA-04, RPT-01, RPT-06, RPT-11, RPT-21, JOB-03, JOB-06, JOB-12, JOB-15, TST-N04, TST-N08.
* **Fixed, not verified (4 more):** DATA-09 and DATA-11 (migration 0017: scratch PostgreSQL 16.15 only, not run on 15 or 17, not executed on a hospital database), RPT-04 (see 17.4), TST-N07 (CI workflow edited; CI not triggered).
* **Still open and worth saying:** AUTH-08 (needs a decision), JOB-08 (stderr buffering fixed; VCF caps and resource limits are operational values), JOB-11, JOB-14, PIPE-08, PIPE-11, PIPE-13, PIPE-16, DATA-10, DATA-13, DATA-14, DATA-15, DATA-16, RPT-10, RPT-13, RPT-14, RPT-19, RPT-22, AUTH-12, AUTH-14, AUTH-15, AUTH-16, OPS-N01, N04, N05, N07, N12, N13, N14, TST-N05, N06, N10, N11, N14, PIPE-07 (suspicion not reproduced). I reviewed all 42 starting items; the ones above were not changed because they need a decision (RPT-10, RPT-22, DATA-10, DATA-13, RPT-14, AUTH-14/15: mandatory fields, cut-offs, role mapping, MFA policy), a deployment or CI environment I cannot validate (OPS-*, TST-N06), or are suspected only (PIPE-08/13/16, JOB-11).

### 17.3 What was built (by module)

* **Migrations (prepared for the hospital DBA, never executed on a hospital database):** `clinical/migrations/0014_report_review_workflow.sql`, `0015_retraction_notification_worklist.sql`, `0016_report_presented_artifacts.sql`, `0017_least_privilege_grants.sql`; rollback scripts in `clinical/migrations_rollback/`; `clinical/schema.sql` carries the equivalent DDL and the four checksum stamps; `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` (prerequisites, execution, verification SQL, rollback, risks, recovery table, evidence).
* **`clinical/data_access.py`:** Interpreter gate (DATA-02); Policy-C `get_order_consent_state` and the 29-Feb manual-review stop (DATA-01/04); open-disagreement block, acknowledgement and resolution (RPT-06); `return_report`, resubmission rule and history (RPT-21); notification worklist and events (RPT-11); document-hash binding, `record_presented_artifacts`, `verify_presented_artifacts` (RPT-01). **`clinical/review_endpoints.py`:** nine routes (route table in `docs/CLINICAL_DEPLOYMENT.md`); the approval route requires `document_sha256`. **`clinical/retention.py`:** the new tables join the tombstone cascade (tested as `clinical_retention` itself). **`clinical/report_binding.py`** and the identical **`geper/review/report_binding.py`**.
* **Sign-off tool:** sends the document hash with the approval; new `record-artifacts` command; HTTP adapter updated.
* **Worker:** JOB-03 (interrupted rows no longer stranded), JOB-06 (infrastructure faults are transient), JOB-08 (stderr to `engine_stderr.log`, tail only). **Kim:** JOB-12. **Bridge:** JOB-15.

### 17.4 Decisions and gates (nothing here was decided by me)

* **Implemented exactly as decided:** DATA-01, DATA-02, DATA-04, RPT-01, RPT-06, RPT-11, RPT-21, DATA-09/11 (package only), plus everything of the earlier batches.
* **New questions for the founder:** (1) **AUTH-08**: I wrote and tested a fix (read the user/login/patient/organisation `disabled` flags with the session row) and **reverted it**, because the w133 ruling, pinned by `test_w133_structural_guards.py` and `test_w133d_writer_guard.py`, says session validation reads only the sessions table. Either amend that ruling (one extra join on the hottest path) or add an organisation-disable writer that terminates its sessions. (2) **RPT-04**: is the permanent retraction record plus the worklist plus the review history enough for "subsequent review", or is a formal review state wanted? Server-side enforcement of a complete signing identity on write is also not done (it would refuse every approver without a recorded identity). (3) **RPT-01**: the PDFs embed the approval stamp, so their bytes cannot exist before approval; the DOCUMENT hash is verified before sign-off and the file hashes are recorded after. Please confirm that is what "match" was meant to be.
* **External gates, unchanged and not claimed:** RPT-02 identifier format (Clinical + Legal/Privacy); the age policy behind DATA-01; D-18 independent security assessment (**none has occurred**); hospital reverse-proxy headers and `CLINICAL_TRUSTED_PROXIES`; hospital DBA approval and execution of 0014-0017; independent clinical validation and hospital acceptance; real external genomic data and model validation (including end-to-end MMSplice).

### 17.5 Status of the main areas

* **Report lifecycle:** draft, under review, returned (with reasons, corrections, history), approved (two-person; open disagreements block; document hash verified), released (consent and order checked), retracted (separate, immediate, notified through a tracked worklist), amended. Tested over HTTP with real sessions.
* **Authentication and tenant isolation:** unchanged this stretch except as above; the route census (68 routes) and the tenant-twin census cover every new route (a report or claim in another organisation reads exactly like one that does not exist).
* **Consent and cancellation:** two separate workflows (cancellation stops queued jobs, interrupts running ones, blocks approval and release; retraction is never blocked by consent), Policy C now also in `validate_order_for_submission`. The best-effort exception write when the clinical database is unavailable is unchanged (logged, recorded on the submission); I did not find a safe improvement without a schema or policy change.
* **Pipeline and checkpoints:** JOB-01/PIPE-10 unchanged and verified; PIPE-07 live tests added (marker `live_network`, excluded by default): the build parameter is honoured by both Ensembl endpoints.

### 17.6 Negative controls (check removed, tests fail, check restored byte for byte, `cmp` verified)

0017 weakened (4 migration tests fail); disagreement check removed (2); document-binding check removed (1); revised-after-return check removed (1); worklist order check removed (1); author-may-resolve (1); route stops requiring the hash (1); sign-off tool stops sending the hash (6); retention cascade statements removed (2); Interpreter gate removed (6); 29-Feb check removed (2); Policy C replaced (1); JOB-03 branch removed (2); JOB-06 classification off (2); JOB-08 pipes restored (1); JOB-12 pending not reconciled (1); JOB-15 timeout and results check removed (2); AUTH-08 (3, before it was reverted). One control I started was a no-op and is not counted.

### 17.7 What was NOT done or NOT proven

* Migrations 0014-0017 were tested on **PostgreSQL 16.15 only** (no 15 or 17 locally, no Docker daemon). The hospital DBA must run `clinical/tests/test_stab_migrations_0014_0017.py` on the supported version in a scratch database first.
* CI was not triggered; the workflow edits (bridge tests) are unverified in CI.
* Mocks are not live integration: the Kim FASTQ-to-VCF path is still skipped locally (no bwa, minimap2, freebayes); external-API behaviour is covered by the recorded fixtures and the two live tests, not by a full real run.
* Retention cascade for the new tables is verified; purge timing for them follows their parent's clock.

### 17.8 Exact next steps (for you)

1. Answer the three questions in 17.4 (AUTH-08, RPT-04, RPT-01).
2. Hospital change control for 0014-0017: give the DBA the runbook and the four migration files and four rollback scripts; they run `python -m pytest clinical/tests/test_stab_migrations_0014_0017.py -q` on their PostgreSQL version against a scratch database, then follow the runbook.
3. Review and commit the working tree yourself (the commit boundary is yours): `git status` shows 147 modified and 115 new files, nothing staged. Suggested first look: `git diff --stat` and `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md`.
4. To reproduce every number here: `CLINICAL_TEST_DSN=<scratch DSN> CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1 python -m pytest clinical/tests -q`, then `geper/api/tests`, `geper/tests`, `kim_pipeline/tests` (from `kim_pipeline/`), and `bridge/tests` (from `geper/`), each alone.

## 18. Founder decisions AUTH-08, RPT-04 and RPT-01: implemented

Authority: the founder decision record "AUTH-08, RPT-04, RPT-01". Restrictions unchanged: scratch databases only, nothing staged, committed, pushed or merged, no branch created or deleted, no hospital or production access. `HEAD` is `903cade` on `c3-ps1-assembly-identity`.

| Item | Status | Evidence |
|---|---|---|
| AUTH-08 | FIXED AND VERIFIED | The w133 ruling is kept (session validation reads only the sessions tables). `disable_organisation` (new) terminates every staff and patient session of the organisation in the same transaction; `set_user_disabled` and `set_patient_login_disabled` already did so for their subjects. A structural test fails if any writer of a `disabled` flag omits the matching session termination (control known to fail). 4 tests; a negative control (patient-session termination removed) failed 2. No schema change. |
| RPT-04 | FIXED AND VERIFIED (migration 0018 not executed on a hospital database) | Retraction stays immediate. A separate, append-only, audited review stage (`retraction_review_events`: opened, assigned, completed) records the assigned reviewer, derived status, reviewer identity and time, outcome and notes, and the full history; notification delivery or acknowledgement is not a review. 10 DAO tests + route tests; 3 negative controls. |
| RPT-01 | FIXED AND VERIFIED (migration 0019 not executed on a hospital database; renderer deployment open, see below) | Canonical content hash verified before sign-off; only the separate Approver signs; the server renders the final JSON and both PDFs after sign-off (separate process), stores the exact bytes and SHA-256 (`report_final_artifacts`, DB-enforced hash, one row per report, idempotent), re-verifies the hash on every read, and the tool verifies each download. The canonical pre-sign-off hash and the final-file hashes are separate recorded values. 14 + 7 + 4 tests (incl. a real renderer run). |

New tests in total: 39 (4 + 10 + 14 + 7 + 4) across five files. Migrations 0018 and 0019 apply, roll back and equal `schema.sql` on scratch PostgreSQL 16 (equivalence tests pass). Both are forward-only with manual rollback scripts in `clinical/migrations_rollback/`; the DBA runbook now covers 0014 to 0019.

**Final verification (this stretch, scratch PostgreSQL 16.15 only; the cluster had stopped once mid-run, so the chain was restarted from the beginning and the figures below are from the complete second run):**

| Suite | Result |
|---|---|
| `clinical/tests` | 3872 passed, 0 failed, 0 skipped |
| `geper/api/tests` | 998 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4263 passed, 82 skipped, 31 deselected, 1 failed + 17 errors: all 18 in the protected `test_c3_grch37_full_engine.py` (real `torch` needed; same 18 as the baseline) |
| `kim_pipeline/tests` | 1337 passed, 27 skipped |
| `bridge/tests` (from `geper/`) | 30 passed |
| `ruff check` (all changed Python files, 240) | clean |
| `mypy` (14 files) | clean |
| 8 protected C3 files | `sha256sum -c` against the start-of-sprint hashes: 8 of 8 OK |
| `git status` | 146 modified, 124 untracked, nothing staged, `HEAD` unchanged |

Route census is now 76 routes (8 added: 4 RPT-04, 4 RPT-01). The test-count total is not directly comparable with section 17 because fixture-derived counts and the new tests changed.

**Consequences and blockers reported, not decided silently**

1. **Renderer deployment (blocker for RPT-01 in the documented deployment).** `clinical/Dockerfile.slim`, used by `docker-compose.clinical.yml`, carries no report tree and no `reportlab`. In that image the clinical service reports the final-report renderer as unavailable and the sign-off tool refuses before approving. A deployment decision is needed (renderer in the clinical image, the full `clinical/Dockerfile`, or a sidecar). It could not be built or tested here (no Docker daemon, hash-pinned lock files). No image was changed. Recorded in the DBA runbook section 7b.
2. **Patient block on linked PDFs.** Server-rendered PDFs use only server-held data, so the patient block is the de-identified default plus the physician until RPT-02's identifier format is approved; the typed patient-meta sidecar no longer appears on linked PDFs.
3. **Storage.** The final PDFs and JSON are stored as bytes in PostgreSQL (one row per report); plan for table growth and backup size.
4. **Design choices inside the decisions, easy to change:** review outcome vocabulary `confirmed` / `confirmed_with_follow_up` / `not_confirmed`; the reviewer must be an enabled Approver and not the retractor; an organisation is disabled by Administrators for their own organisation only, not exposed over HTTP.
5. **Formatting churn.** A project-wide `ruff format` was run once during this work and reformatted some pre-existing files; one pinned line in `geper/report/summary.py` is protected with `# fmt: off/on`. Review `git diff --stat` for formatting-only hunks.
6. **Residue unchanged:** a `disabled` flag set directly by operator SQL still does not end sessions (documented).

**External gates unchanged:** no independent security, clinical, privacy, legal, migration or hospital approval is claimed. Migrations 0014 to 0019 have not been run on any hospital database. RPT-02 stays founder-answered, pending Clinical and Legal/Privacy.

**Register totals:** 113 issues: FIXED AND VERIFIED 71, FIXED BUT NOT VERIFIED 7, FOUNDER ANSWERED PENDING IMPLEMENTATION 1, OPEN 34.

## 19. Renderer decision ("Option A"), storage findings, and open-issue review

Authority: the founder's renderer decision and the instruction to fix confirmed, authorised code-level open issues that need no new decision. Restrictions unchanged: no production or hospital database, scratch PostgreSQL 16 only, nothing staged, committed, pushed or merged, all eight C3 files byte-identical (8 of 8 hash-checked), `HEAD` `903cade` on `c3-ps1-assembly-identity`.

### 19.1 The final-report renderer in the slim clinical image

| Requirement | Result |
|---|---|
| Inspect dependency and lock files | `clinical/requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `requirements-dev.lock`. The locks are exact-version pins, **not hash-verified** (stated in their headers and in `docs/CLINICAL_DEPLOYMENT.md`). That position is unchanged and was not weakened. |
| Add the renderer and ReportLab | `reportlab==5.1.2`, `Pillow==13.0.0`, `requests==2.34.2` added to `requirements.txt` and locked with `certifi`, `charset-normalizer`, `urllib3`. The renderer's own code is copied into `clinical/Dockerfile.slim` BY NAME: 55 Python files plus the header logo (about 2 MB), derived from the renderer's real import closure; the pipeline, models and the rest of `geper/` stay out. The build-context allow-list admits exactly those files (no wildcards). |
| Do not arbitrarily modify or bypass lock files | Six lines were added to each lock, by small explicit edits; every previously locked line is unchanged. Both locks were installed into fresh Python 3.12.3 virtualenvs: `pip check` clean, and the installed set equals the file. `certifi` is held at `2026.7.22`, the version the dev lock already pinned, so the two locks agree. **Caveat:** the base image is CPython 3.12.14; the resolution was done on 3.12.3 (no Docker daemon here) and the lock headers say so. Regenerate on the base image at the next real build. |
| Build and test the image | **Not possible: there is no Docker daemon.** `docker build` was NOT run. What was done instead: a virtualenv installed from the locks, a tree made of exactly the Dockerfile's listed files, and the real renderer run from it. |
| Final PDF, approval stamp, stored hashes, download verification | The 14-test real-database RPT-01 file passes with the renderer pointed at that trimmed tree. A direct probe of a trimmed-tree render shows the signer's name, registration number and a reviewed stamp on the full (8 pages) and short (2 pages) PDFs. A new test proves the trimmed tree renders the **same signed JSON and the same PDFs** as the full tree, and that dropping the logo changes the PDF (the comparison is sensitive). |
| Image size before and after | **Not measured** (no build). Estimate from the installed virtualenv: 86 MB before, 113 MB after (Pillow's bundled libraries are 14 MB of that), plus about 2 MB of renderer files: roughly 29 MB uncompressed. Measure with `docker image ls` on a real build. |
| Regression tests | See 19.4. |
| Documentation | `docs/CLINICAL_DEPLOYMENT.md` (new subsection "The final-report renderer in the image") and the DBA runbook section 7b are rewritten from "blocker" to the implemented state and what is still unverified. |

**A real defect found by doing this and fixed:** the report stack's logger creates `<cwd>/logs` at import. The hardened clinical container has a read-only root filesystem, so the renderer would have crashed at import in the documented deployment (reproduced on a read-only mount: `OSError: Read-only file system`). The service now gives each render its own temporary log directory (`GEPER_LOG_DIR`, under `/tmp`, removed with the render). A test proves nothing is written under the renderer tree; a negative control proves the logger would otherwise write there.

New tests: `clinical/tests/test_stab_slim_image_renderer.py` (13): Dockerfile and allow-list agree, every listed file exists and is small and has no tests, every file the renderer imports is listed and none is dead weight, locks pin the stack exactly and agree, `requirements.txt` agrees with the lock, the not-hash-pinned statement stays, trimmed-versus-full render equality, logo sensitivity, nothing written under the tree, and the service's private log directory. Four negative controls (drop the log override, drop the logo, drop an imported module, unpin a package in one lock) each fail the expected tests. Two guard tests (`test_w170_deployment_files.py`) were updated deliberately: the direct-dependency set gains exactly `reportlab`, `pillow`, `requests`, and the build-context allow-list may now admit `geper/` files as exact names only (no wildcards, no tests, no secrets).

**Not verified (needs Docker):** `docker build`, image size, `pip install --no-deps` inside the base image, behaviour on the container's actual read-only filesystem, and an end-to-end sign-off against a built image.

### 19.2 PostgreSQL bytea versus immutable object storage (findings only) — **recommendation withdrawn, see section 20.1**

Written up in `docs/review/RPT01_FINAL_PDF_STORAGE_FINDINGS.md`. **The storage architecture was not changed.** Measured on a 3-variant sample: 272 KB per signed report (22 KB JSON, 135 KB and 115 KB PDFs; PDFs compress only to about 80 percent). Recommendation: keep PostgreSQL `bytea` for now (it is the only option that keeps sign-off atomic with its bytes and restores consistently without new infrastructure; the integrity anchor is the stored hash, which works with either store). Object storage's real advantage is protection against a database superuser; compliance-mode object lock also prevents early erasure. Two governance questions decide it: must the design resist a database superuser, and may a signed report ever have to be erased before retention ends. Optional later tuning (not applied): `STORAGE EXTERNAL` on the three `bytea` columns, since PDFs are incompressible.

### 19.3 Review of the 34 open register issues

I read every open entry. Most carry a founder decision, an external gate or an environment requirement; those were left alone. What was fixed, what was partly fixed, and what was investigated:

| Issue | Outcome |
|---|---|
| AUTH-16 | **Fixed, not verified (timing).** An over-72-byte password now spends one bcrypt check before being refused (bcrypt 5 refused it in microseconds, skipping the equalising work). Never accepted by truncation (tested). Call-count tests; negative control fails 4. Wall-clock parity not measured; the 0.4 to 1.3 ms counter-UPDATE residual is unchanged. |
| DATA-10 | **Partly fixed.** A huge stored retention value can no longer break the purge for the whole organisation (`LEAST(retention_days, 3650000)` in the four purge statements); negative control fails all 4 tests. The floor and ceiling on `set_retention_policy` stay open: policy numbers pending counsel. |
| DATA-16 and RPT-19 | **Partly fixed.** The patient-portal report readers no longer load every report's whole `run_document`; the one reader that needs documents fetches them in a second statement re-bound to the session's patient and organisation (the existing structural guard required that, and it is why the statement binds the patient again). 4 tests; negative control fails 2. The tombstone predicate stays open (ruling E7 / IDN-20, and existing guards pin its absence). |
| JOB-14 | **Partly fixed.** A failed or cancelled upload write now removes the partial file (any exception, not only the size cap) and does not swallow the error. 5 new tests; negative control fails 5. Retention sweep and quota stay open (operational values). |
| TST-N14 | **Partly fixed.** Fixed sleeps replaced by polling in four places; five consecutive clean runs of the lock-order test. No per-test timeout added (needs a new locked package and a chosen limit). |
| OPS-N13 | **Guidance only.** The deployment document now says to keep `CLINICAL_SECRETS_DIR` outside the repository before running the test profile. The mount itself is unchanged: every compose-level fix I could see fails if `./secrets` is absent and none can be validated without Docker. |
| PIPE-08 | **Now confirmed (evidence only, not fixed).** A live read of the public dbSNP record for rs80357906 shows `spdi` is GRCh38-only and the GRCh37 position sits in `chrpos_prev_assm`, which the code never reads, so GRCh37 queries cannot match. Not fixed on purpose: the fix changes which rsIDs and downstream ClinVar and 1000 Genomes lookups GRCh37 runs receive, next to the protected C3 GRCh37 work, and it needs a reviewed fixture set that does not exist. For the founder and the clinical owner. |
| AUTH-12 | Not done. Both remedies change a contract (a connection pool changes the per-request connection model; hiding `/readyz` detail changes what operators see). Needs a choice. |
| OPS-N07, TST-N05, TST-N06, TST-N10, TST-N11 | Not done. These are CI configuration and coverage items; CI cannot be triggered or validated here. |
| DATA-13, DATA-14, DATA-15, RPT-10, RPT-13, RPT-14, RPT-22, PIPE-11, PIPE-13, PIPE-16, JOB-08, JOB-11, OPS-N01, OPS-N04, OPS-N05, OPS-N12, OPS-N14, AUTH-14, AUTH-15, PIPE-07 | Not done: each depends on a ruling, a capacity number, an environment, a protected file, or a deployment choice (the register's `needs_decision` field names it). |

Register totals now: FIXED AND VERIFIED 71, FIXED BUT NOT VERIFIED 8, FOUNDER ANSWERED PENDING 1, OPEN 33 (113). RPT-01's entry was updated to say the renderer is now in the slim image.

### 19.4 Verification, complete second run

| Suite | Result |
|---|---|
| `clinical/tests` | 3900 passed, 0 failed, 0 skipped |
| `geper/api/tests` | 998 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4263 passed, 82 skipped, 31 deselected, 1 failed + 17 errors: all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline) |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| Slim-dependency virtualenv (locks only): renderer, RPT-01, deployment and open-issue files | 82 passed; RPT-01 file 14 passed against the trimmed tree |
| `ruff check` (244 changed Python files), `mypy` (14 files) | clean |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | 153 modified, 126 untracked, nothing staged |

Formatting note: `ruff format --check` flags only `geper/report/summary.py`, where one source line is pinned by a test behind a `# fmt: off`; it is left as it is.

## 20. D-07 storage reconciliation, PIPE-08 proposal, Docker status, and the 33 open entries

Restrictions unchanged: no production or hospital database, scratch PostgreSQL 16 only, no hospital migration, nothing staged, committed, pushed or merged, all eight C3 files byte-identical (8 of 8), `HEAD` `903cade` on `c3-ps1-assembly-identity`.

### 20.1 PDF storage and founder decision D-07 (corrects section 19.2)

**My earlier recommendation was wrong and is withdrawn.** Section 19.2 recommended keeping `bytea` without checking it against D-07. D-07 (as the founder stated it) specifies **immutable, versioned object storage with object lock and the hashes in PostgreSQL**. The repository's decision sheet records D-07 only as "where the signed artefact of record lives", so the storage answer is taken from the founder's statement.

* What exists (migration 0019, `finalise_report`) is an **interim** form: bytes in PostgreSQL. It is not the approved architecture. It has not been run on any hospital database, and it should not be run as the final design before the founder authorizes the storage change.
* `docs/review/RPT01_D07_OBJECT_STORAGE_DESIGN.md` works out how D-07 preserves each required property, **design only, nothing implemented**:
  * **Atomic sign-off:** approval stays one database transaction; finalise becomes object-first, row-second (render, put to the versioned lock-enabled bucket under a content-addressed key, read back by version id and verify, then one insert of the references and hashes). A committed row can never point at missing or wrong bytes; orphans are harmless and reconciled. The approved-but-not-yet-finalised window is the same as today and needs release to refuse a report with no final artifact (proposed, not decided).
  * **Immutability, hash verification, two distinct integrity records:** unchanged or stronger. One real loss is stated: the database's own `CHECK (sha256(bytes) = hash)` can no longer exist because PostgreSQL no longer holds the bytes; it is replaced by verification at write, at read, and by a reconciler.
  * **Retention (rulings D0c, D3, D4):** the application gets put, get-by-version and extend-retention only, never delete; the retain-until date is extended at first release (the clock starts at release); tombstone stays a PostgreSQL flag.
  * **Legal holds:** do not exist anywhere in the code today. Designed as the store's legal hold plus an append-only `report_legal_holds` table, with retention purge refusing any held report.
* **Verified from the official Amazon S3 documentation:** versioning is required and locks apply to versions; compliance mode cannot be shortened or removed by anyone including the root user; governance mode can be bypassed with a specific permission; retention can be extended in both modes; legal hold is independent of retention and blocks deletion; per-object settings override bucket defaults; a lifecycle rule cannot expire a locked version. **Not verified:** SHA-256 checksum read-back, enabling lock on an existing bucket, and all MinIO behaviour (its documentation page redirected and was not read).
* **Founder-gated parameters it surfaces:** authorization to implement and what to do with migration 0019 (ship, replace before it is ever run, or hold); governance versus compliance mode (depends on the erasure question DBP-18/21 with Legal/Privacy); the staging retention; who may place and release a legal hold; whether release refuses a report with no final artifact; which object store the hospital will run.
* **Register consequence:** RPT-01 is downgraded from FIXED AND VERIFIED to **FIXED BUT NOT VERIFIED** (the report logic and its tests stand; the storage form is not the approved architecture and the image is not built).

### 20.2 PIPE-08 (GRCh37 dbSNP position): proposal, verified fixtures, and a related defect fixed

* **Proposal, not implemented** (`docs/review/PIPE08_GRCH37_DBSNP_PROPOSAL.md`). The defect was **confirmed on live public data** and on **ten verified fixtures** (`docs/review/pipe08_fixtures/`, SHA-256 per captured response; dbSNP's `chrpos_prev_assm`, the GRCh37 HGVS in dbSNP's docsum and Ensembl's GRCh37 mapping agree on all ten). With `verify_fixtures.py` (exit 0 only if every check holds): the CURRENT rule attributes **0 of 22** GRCh37 queries (21 of 22 on GRCh38); the PROPOSED rule (compare against `chrpos_prev_assm`) attributes 21 of 22, parity with GRCh38, and refuses every negative control. The one record neither rule attributes is a pre-existing comparator limit (a duplication in a G-run), also failing on GRCh38.
* **Evidence-routing and clinical impact:** no ACMG criterion reads dbSNP (it is read once, for the `evidence_queries_completed` gate, which looks at `error`). What would change on GRCh37 runs: the dbSNP block and line, the Indian-population-frequency section, and, where the ClinVar positional search missed a record the rsID search finds, `clinvar_result.primary_record` and what is built from it (BP6, the interpretation summary). That last effect is real and **unmeasured**: it needs a non-protected GRCh37 capture set. The protected C3 harness stubs dbSNP as "not found" and switches the 1000 Genomes stage off, so it is neither affected nor evidence for the new behaviour.
* **Needs** Clinical review and founder authorization; recommended default-off flag for the first deployment. Regression-test plan and rollout are in the document.
* **PIPE-17 (new, fixed and verified):** while preparing it I measured that the 1000 Genomes rsID fallback sent GRCh37 coordinates to the GRCh38 host: on the same 22 queries **0 right, 21 none, 1 WRONG** (TP53 17-7577121-G-A resolved to rs1246790916, so another variant's population frequencies would have been shown). Fixed in the PIPE-06 pattern: **20 right, 2 none, 0 wrong**. 5 new tests; a negative control fails 2; the 35 existing related tests pass. No decision needed, no protected file touched or affected.

### 20.3 Docker

`docker info` was re-checked at the start and end of this stretch: **there is still no Docker daemon**. The slim image with the renderer **has not been built**, no image size was measured, and **no build verification is claimed**. The prepared work stands as described in section 19.1; it must be built and tested (`docker build`, import check, sign-off flow, image size before and after) in a Docker-capable environment.

### 20.4 Review of all 33 open entries

Every open entry was reviewed. Separated by what is actually standing in the way:

| Class | Entries |
|---|---|
| **Confirmed defect, partly fixed (the fixed part verified; the rest needs a decision, a value or an environment)** | DATA-10, DATA-16, RPT-19, JOB-14, JOB-11, TST-N10, TST-N14, OPS-N13 (guidance only) |
| **Confirmed defect, the fix needs a decision** | DATA-13 (which roles resolve exceptions), DATA-14 (privacy ruling on audit identifiers), DATA-15 (is identical FASTQ content ever legitimate; migration), JOB-08 (size caps), OPS-N04 (baseline date), OPS-N05 (capacity numbers), PIPE-11 (is self-install allowed), **PIPE-13 (now confirmed by reading `main.py`: exit code 0 for a degraded run; what counts as degraded is a clinical-owner decision)**, RPT-10 (which fields are mandatory), RPT-13 (how a retraction reaches published files), RPT-14 (DBP-05), OPS-N12, OPS-N14 (retire the legacy image), AUTH-12 (pool or `/readyz` contract), AUTH-14 and AUTH-15 (missing features, authentication policy), OPS-N01 (non-root processing stack) |
| **Confirmed, proposal written, gated on Clinical and founder** | PIPE-08 |
| **CI or coverage items that cannot be validated without CI** | OPS-N07, TST-N05, TST-N06, TST-N11 (the mypy scope is deliberately narrow and pinned by a canary test; widening it is a policy choice) |
| **Suspected, not reproduced, or external gate** | PIPE-07 (live tests show the build parameter is honoured; end-to-end MMSplice validation remains an external gate), RPT-22 (legacy cut-off decision), PIPE-16 (default egress and cache age are operator decisions) |

Two entries moved this stretch in a way worth stating: **PIPE-08 and PIPE-13 are now CONFIRMED** (were SUSPECTED); **AUTH-16 moved to FIXED BUT NOT VERIFIED** in section 19 and stays there.

**Fixed in this stretch (besides PIPE-17):**

* **JOB-11 (partial):** both workers now connect with TCP keepalives (30 s idle, 10 s interval, 3 probes) in addition to the connect timeout, so a query on a connection whose peer silently disappeared fails within about a minute and the existing exit-and-restart path takes over (it used to block for the kernel default, hours). 2 tests, a negative control fails both. A server-side `statement_timeout` is deliberately not set (its value depends on the slowest legitimate query; a test pins that none is set).
* **TST-N10 (partial):** the worker's validator is now checked against a document written by the REAL writer (`JSONResultBuilder`), and the stand-in used by every other worker test is checked against that real shape: 8 tests; negative controls fail 1 and 4. The opt-in whole-engine test still needs the network and is not in CI.

### 20.5 Verification, complete run on the final tree

| Suite | Result |
|---|---|
| `clinical/tests` | 3900 passed, 0 failed, 0 skipped |
| `geper/api/tests` | 1008 passed, 3 skipped, 1 deselected (+10: 8 engine-contract, 2 worker keepalive) |
| `geper/tests` | 4268 passed, 82 skipped, 31 deselected, 1 failed + 17 errors: all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline); +5 are the PIPE-17 tests |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (249 changed or new Python files), `mypy` (14 files) | clean |
| PIPE-08 fixture verifier | exit 0 (A 21/22, B 0/22, C 21/22, all negative controls refused) |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | 155 modified, 128 untracked, nothing staged; no scratch database left |

Register: **114 entries** (PIPE-17 added): FIXED AND VERIFIED 71, FIXED BUT NOT VERIFIED 9, FOUNDER ANSWERED PENDING 1, OPEN 33.

## 21. Founder decisions D-07, RPT-01 and PIPE-08: implementation

Restrictions unchanged: no production or hospital database, scratch PostgreSQL 16 only, no hospital migration executed, nothing staged, committed, pushed or merged (`HEAD` `903cade` on `c3-ps1-assembly-identity`), eight protected C3 files byte-identical. No Clinical, Legal, Privacy, independent security or hospital approval is claimed anywhere below.

### 21.1 D-07 final-artefact storage

* **Architecture as approved.** Bytes of the final signed results JSON and both PDFs live in immutable, versioned, object-locked storage. PostgreSQL keeps only SHA-256, size, object key and version id. `clinical/artifact_store.py` defines a provider-independent `FinalArtifactStore` protocol with **no delete method**, `verified_put` and `verified_read` (hash checked on write and on every read), an in-memory test double, and an S3 provider (no endpoint override). The provider contract is executable (`clinical/tests/artifact_store_contract.py`, `scripts/run_artifact_store_contract.py`) so another provider can be proven against the same tests. **No MinIO or other S3-compatible provider is claimed.**
* **Atomic sign-off preserved.** Object first, row second: put, read back by version id and verify, then one INSERT of references and hashes. A committed row can never point at an object that was not stored and verified; an orphaned object is harmless and found by reconciliation.
* **Reconciliation.** `reconcile_final_artifacts` and `GET /review/final-artifacts/reconciliation` re-read every stored artefact and report missing and corrupted objects.
* **No application-level delete.** No delete method exists in the interface; the retention purge only sets the tombstone (ruling D4); deployment documentation states the bucket identity must not hold delete or governance-bypass permission.

### 21.2 Migration 0019

History inspected: 0019 was introduced in this working tree only, was never released, and was applied only to disposable scratch databases. It was therefore **revised in place** (reference-only table, no `bytea`; rollback script and `schema.sql` block and checksum stamp regenerated) instead of adding a forward migration. If a DBA finds that any shared environment applied the old 0019, do not rewrite it there: a forward migration is needed (the runbook says so, `docs/review/MIGRATION_0014_0017_DBA_RUNBOOK.md` 7b). New migration 0020 adds the legal-hold workflow. Both were tested on scratch databases only (fresh versus upgraded equivalence, repeat run, rollback script reviewed, never applied by the runner).

### 21.3 Founder-gated parameters (nothing invented)

| Parameter | State |
|---|---|
| Object-lock mode (Governance v Compliance) | Not selected. `docs/review/RPT01_D07_LOCK_MODE_COMPARISON.md` compares early deletion and erasure, legal holds, retention expiry, administrator override, security implications and cloud/on-prem compatibility. No default in code: the service fails closed without `CLINICAL_ARTIFACT_LOCK_MODE`. Needs Legal/Privacy input. |
| Staging retention period | Not invented. `docs/review/RPT01_D07_STAGING_RETENTION_PROPOSAL.md` is an evidence-based proposal for Legal/Privacy and Clinical; no default in code. Founder approves the duration. Existing retention decisions (clock from release, tombstone, application cannot delete) and legal holds suspending deletion are preserved. |
| Hospital legal-hold personnel | The role `Legal and Privacy` and the workflow exist; which people hold it is a hospital decision. No statutory requirement is asserted. |
| Object store provider | S3 is the first implementation; on-premises provider choice is open and untested. |

### 21.4 Legal holds (migration 0020)

Role `Legal and Privacy`. Append-only `report_legal_hold_events` with a guard trigger. Place a hold (reason and scope, who and when), request release, review release by a **different** authorised reviewer (reason, reviewer, timestamp). A held report is never tombstoned, and the hold mirrors to the store's legal-hold flag. Routes: place, list, request release, review release, reconciliation (five new routes; every structural pin updated and rechecked).

### 21.5 Fail-closed release

`_release_report` refuses unless the final artefact exists, its stored hash re-verifies against the store, and the approval state is valid (409 `final_artifact_not_ready`; store outage 503 `final_artifact_store_unavailable`). `report/export_lims.py` applies the same gate, as does the revision-status view. A draft or incomplete artefact is never a released clinical report. Negative controls: removing the gate fails the targeted tests; each was restored byte-for-byte.

### 21.6 PIPE-08

Implemented behind the default-OFF flag `GEPER_DBSNP_GRCH37_PREV_ASSEMBLY_MATCH` (details and measurements in `docs/review/PIPE08_GRCH37_DBSNP_PROPOSAL.md`, section 10). Verified GRCh37 fixtures; positive and negative controls; GRCh37 and GRCh38 tested (GRCh38 identical on and off); evidence-routing changes documented. **Finding for Clinical:** the confidence engine reads dbSNP `match_status`, so enabling it adds +6.25 to confidence and up to +0.55 to the priority score on GRCh37 variants that gain a match. No ACMG criterion or classification policy was changed. **Clinical review is required before the flag is enabled in any clinical environment**; it is enabled nowhere.

### 21.7 Other changes in this stretch

Role vocabulary now has eight roles; deployment files (`docker-compose.clinical.yml`, `.env.clinical.example`, `docs/CLINICAL_DEPLOYMENT.md`) carry the non-secret store settings with empty defaults (so a deployment with nothing configured fails closed). boto3 and its dependencies were added to both lock files (not hash-pinned, as before).

### 21.8 What is verified and what is not

* **Verified (scratch PostgreSQL 16 and unit level):** the D-07 logic, gate, retention extension, legal-hold workflow, reconciliation, migrations 0019 and 0020, the provider contract against the in-memory double, the S3 request shapes against botocore's service model, PIPE-08 on fixtures.
* **Not verified:** any real S3 bucket or Object Lock behaviour; MinIO or any other provider; the slim image (no Docker daemon, never built, size growth only estimated at about 61 MB); migrations on any shared or hospital database; PIPE-08 against Clinical review.
* **Consequences to accept:** releases fail closed until a store, lock mode and staging retention are configured; reports approved earlier have no final artefact and cannot be released until finalised; the image grows.

### 21.9 Verification, complete run on the final tree

| Suite | Result |
|---|---|
| `clinical/tests` | 3969 passed, 0 failed, 0 skipped (the last two derived-count pins, 8 x 70 = 560 staff-route cases and 30 review handlers, were corrected and rerun) |
| `geper/api/tests` | 1008 passed, 3 skipped, 1 deselected |
| `geper/tests` | 4302 passed, 82 skipped, 31 deselected, 1 failed + 17 errors: all 18 in the protected `test_c3_grch37_full_engine.py` (same as baseline, needs real `torch`); +34 are the PIPE-08 tests |
| `kim_pipeline/tests` | 1342 passed, 27 skipped |
| `bridge/tests` | 30 passed |
| `ruff check` (254 changed or new Python files), `mypy` (14 files) | clean (new test files given the repo's fixture-import idiom, then formatted and the affected tests rerun: 239 passed) |
| 8 protected C3 files | 8 of 8 hash-identical |
| `git status` | nothing staged; `HEAD` `903cade` on `c3-ps1-assembly-identity`; no scratch database left |

Register: **114 entries**: FIXED AND VERIFIED 71, FIXED BUT NOT VERIFIED 10 (PIPE-08 added to the list), FOUNDER ANSWERED PENDING 1, OPEN 32.

### 21.10 Decisions and approvals still needed (none invented)

1. Object-lock mode (Governance v Compliance), with Legal/Privacy input.
2. Staging retention duration, from the proposal reviewed by Legal/Privacy and Clinical.
3. The hospital personnel who hold the `Legal and Privacy` role, and Legal/Privacy confirmation of the hold workflow.
4. Which object store the hospital deployment uses; a real-bucket test (and any other provider) before it is claimed.
5. A DBA confirmation that no shared environment applied the earlier 0019.
6. A real Docker build of the slim image and a measured size.
7. Clinical review of PIPE-08, including the confidence and priority effect, before the flag is enabled anywhere clinical.

## 22. Closure review of the 10 "fixed but not verified" entries and RPT-02

Full issue-by-issue report: `docs/review/CLOSURE_REPORT_FBNV_AND_RPT02.md`. Only these 11 entries were reviewed; the 32 open entries were not started. Restrictions unchanged (scratch PostgreSQL 16 only, nothing staged or committed, 8 of 8 C3 files byte-identical, no approval claimed).

| Entry | Outcome |
|---|---|
| DATA-09 | **Fixed and verified** (scratch PG 16; the DBA executes). The original attacks are refused on `vcfs`, `interpretations` and `reports`; the earlier tests had proved only `reports`. |
| AUTH-16 | **Fixed and verified.** Measured at production bcrypt cost: an over-long password took 11.6 ms against about 246 ms for a normal wrong password; now 242.9 ms. |
| PIPE-08 | **Fixed and verified**, flag still OFF. Live NCBI confirms. A missing test for the orchestrator's pass-through of the assembly was found and added. Clinical review before enabling. |
| RPT-01 | Stays FBNV. The S3 provider and the production path pass against an S3 emulator in both lock modes; real S3, an image build and two decisions remain. |
| DATA-11 | Stays FBNV, **partial**: consents, orders, exception_events verified; `samples`, `exceptions`, `users` and the `audit_log` tenant question are not covered by 0017. |
| OPS-N03, PIPE-12, TST-N07, AUTH-11, RPT-20 | Stay FBNV, each with its exact missing step (an image build; checkpoint digests; a CI run; the hospital proxy; a manifest-contract decision). |
| RPT-02 | Platform sample id **implemented behind a default-OFF switch**; patient identifier not implemented (its format is the external approval). Now FBNV (partial). |

Register: FIXED AND VERIFIED 74, FIXED BUT NOT VERIFIED 8, FOUNDER ANSWERED PENDING 0, OPEN 32 (114). Clinical 3979, geper/api 1008, geper 4313 (the same 18 failures in the protected C3 file), kim 1342, bridge 30; ruff and mypy clean.

## 23. Founder-approved follow-ups: DATA-11, RPT-20, PIPE-12 and D-02 for RPT-02

Full detail and classification: `docs/review/CLOSURE_REPORT_FBNV_AND_RPT02.md`, Part 2. Restrictions unchanged: scratch PostgreSQL 16 only, no hospital or production access or migration, nothing staged, committed, pushed or merged, eight C3 files byte-identical, no default-OFF clinical feature enabled, the other 32 open entries not started.

* **DATA-11 (A, fixed and verified on scratch):** migration 0021 narrows `users`, `samples`, `exceptions` to the columns the code writes, makes `org_id` immutable on them, and adds context-conditional row-level security on those three and `audit_log`, bound to the authenticated session by the data-access layer. 58 tests with real role logins plus the real `DataAccess` run over the application role. Limit: it binds an authenticated transaction to its organisation; it does not defend against a compromised application role. The hospital DBA executes it (runbook 7c).
* **RPT-20 (A):** the printed patient block is bound into content hash version 3, the document and the manifest; `refresh_revision` refuses an edited metadata file; earlier versions and manifests untouched.
* **PIPE-12 (B, partial):** manifest of 49 artifacts and 4 bundles, independent verifier with no bypass, wired into every loader before release and reuse; ESM-2 and Evo 2 refused until pinned; digests are GEPER's trust-on-first-use.
* **D-02 / RPT-02 (B, partial):** one sample column equal to the platform sample UUID, multi-sample rejected, at submission validation; the platform-sample-ID switch and the patient identifier remain OFF and gated.
* **PIPE-08:** unchanged, flag OFF.

Register: FIXED AND VERIFIED 76, FIXED BUT NOT VERIFIED 6, FOUNDER ANSWERED PENDING 0, OPEN 32 (114). Clinical 4055, geper/api 1014, geper 4456 (the same 18 failures in the protected C3 file), kim 1342, bridge 30; ruff and mypy clean.

**Consequences to accept:** ESM-2 and Evo 2 are unavailable until pinned; lab pipelines must name the VCF sample column with the platform sample UUID; 0021 must be deployed with the matching application build.

## 24. Security and integrity review of the 23 follow-ups

Detail: `docs/review/SECURITY_REVIEW_2026-11-28.md`. Scratch databases only; nothing staged or committed; the eight C3 files byte-identical; no product code changed in this review (tests, a proposed prototype file and documents only).

* **DATA-11: not tenant-isolated.** The application role sets its own `clinical.org_id` (three forging methods demonstrated), so the policies catch bugs, not a compromised or injected application; only 4 of 40 organisation-scoped tables have row-level security; the binding was unset for 80% of statements on those tables in a 347-test sample. A stronger, unforgeable binding was prototyped and tested (20 tests, 6 negative controls) and still cannot stop a compromised application from minting or reading a live session. Status: FIXED BUT NOT VERIFIED (partial).
* **PIPE-12: authenticity.** None of 49 artifacts is authenticated by its publisher; 16 have an independent second channel (10 SpliceFormer, 6 MMSplice); 33 only a same-origin checksum; ESM-2 and Evo 2 unpinned. Movable references remain in four loaders.
* **RPT-20 and D-02:** local manifests are unsigned (a consistent rewrite by someone with directory write access is undetected locally; linked runs are protected by the clinical service's recorded hash); UUID forms and header edge cases tested.

Register: FIXED AND VERIFIED 75, FIXED BUT NOT VERIFIED 7, OPEN 32 (114).

## 25. Fast-track security sprint: DATA-11 architecture and PIPE-12 pinned references

Detail: `docs/review/CLOSURE_REPORT_FBNV_AND_RPT02.md`, Part 4. Restrictions unchanged (scratch PostgreSQL 16 only; no hospital or production access or migration; nothing staged, committed, pushed or merged; eight C3 files byte-identical; no default-OFF feature enabled; no clinical or ACMG/AMP change; the other 32 open entries not started).

* **DATA-11 (B, partial):** migration 0022 builds database-authenticated sessions with hashed identifiers, deny-by-default row-level security on all 40 organisation-scoped tables for the new roles, separate `clinical_web`, `clinical_worker` and `clinical_auth` roles, and a tenant binding the application cannot control (private schema, definer-only writes, one organisation per transaction, no policy reads a setting). 54 tests with real role logins, 11 negative controls, rollback equivalence, DBA runbook 7d, independent-assessment checklist. **Not in force for the running application:** no application code uses the new roles; the cutover, the migration dropping the legacy permissive policies (36 tables), the suite run as the new roles, PostgreSQL 15/17, DBA execution and the independent assessment are outstanding.
* **PIPE-12 (B, partial):** SpliceFormer (commit), RNA-FM (HuggingFace revision), SPiP (commit) and MMSplice (version and wheel SHA-256 through `pip --require-hashes`) pinned; unapproved values refused; evidence class recorded per artifact (none publisher-authenticated; 16 independently cross-checked; the rest same-origin); 294 tests, five mutations. ESM-2 and Evo 2 unpinned and refused; SPiP transcriptome files cannot be pinned by identifier.

Register: FIXED AND VERIFIED 75, FIXED BUT NOT VERIFIED 7, FOUNDER ANSWERED PENDING 0, OPEN 32 (114). Clinical 4136, geper/api 1014, geper 4630 (the same 18 failures in the protected C3 file), kim 1342, bridge 30; ruff and mypy clean.


## 26. DATA-11 application cutover (Option A)

Detail: `docs/review/DATA11_APPLICATION_CUTOVER.md` (design and deployment), `docs/review/DATA11_SECURITY_ASSESSMENT_CHECKLIST.md` (sections H and I), `docs/review/CLOSURE_REPORT_FBNV_AND_RPT02.md` Part 5 (results and integrity). Restrictions unchanged: scratch PostgreSQL 16 only; no hospital or production access or migration; no deployment; nothing staged, committed, pushed or merged; the eight C3 files byte-identical; no default-OFF feature enabled; no clinical or ACMG/AMP change; the other 32 open entries not started; no external approval claimed.

* **Authentication.** Login runs as `clinical_auth` and mints a 256-bit token; only its SHA-256 is stored; the cookie carries the token, not the row id.
* **Tenant binding.** Every transaction of a request binds the organisation from the live session through `bind_tenant`, and refuses (rolled back, one 401) on any mismatch. The organisation is never an argument.
* **Roles.** Web, worker and authenticator connect as their own roles on their own DSNs, with no fallback to the shared DSN; the worker's system principal is no longer a bearer credential. Migration 0023 retires `clinical_app` to four INSERTs, binds `clinical_retention` per organisation and drops every legacy permissive policy; the runner learned to retire the earlier migrations' now-false post-conditions explicitly.
* **Found and fixed on the way:** 0022's post-condition used the privilege-filtered `information_schema` (readiness would have reported drift as the web role; 0022 was not applied anywhere, so it was corrected in place); refusal and error audit rows were written after a rollback with no binding; the patient-session validation path had to keep reading only the session row (w133 ruling); about 75 test modules ran the data-access layer as the legacy role: they now run on the pre-cutover state (`clinical/tests/precutover.py`) and a test proves from the migration's own snapshot that the new roles hold exactly what the legacy role held, minus the credential tables and the two secret columns.
* **PDF-renderer test:** root cause the minute-resolution "PDF Rendered" wall-clock row; the test is stricter, not weaker (compared renders must fall in one minute; the cause is pinned).
* **Not done, and why:** the independent assessment and the hospital DBA's approval are external; a Docker/Compose rehearsal and PostgreSQL 15/17 were not run here; `clinical_auth` remains a high-value credential; no scheduler runs the retention purge or `purge_tenant_binding()`.

## 27. Final closure sprint (2026-11-29)

Full results and per-issue evidence: `docs/review/CLOSURE_SPRINT_2026-11-29.md`. Scratch PostgreSQL only; nothing committed, staged or deployed; protected C3 files unchanged; no clinical-policy change.

* **Register:** 114 issues: FIXED AND VERIFIED 90, FIXED BUT NOT VERIFIED 21, REQUIRES MY DECISION 3, OPEN 0 (before this sprint: 75 / 7 / 32 open).
* **Residual DATA-11 risks:** (1) session minting needs a fresh single-use authentication mark for exactly the target user, with caps and a database-written audit row; a compromised authenticator can still mint for an active user (documented); (2) the worker binds only through `worker_job_bind`, an immutable job to organisation registry; a fully compromised worker can start a new job for any organisation (documented); (3) the raw session token no longer reaches SQL (hashes only), verified against a server log with full statement and parameter logging; (4) `purge_tenant_binding()` is owned by the DBA, in-band clean-up added, `python -m clinical.maintenance` provided. Migrations 0022/0023 (still unapplied anywhere) were edited accordingly; 28 definer functions; DBA runbook updated.
* **Groups:** authentication (AUTH-12/14/15), patient data (DATA-10/13/14/15/16, RPT-19), report integrity (RPT-10/13/14/22), pipeline and worker (PIPE-07/11/13/16, JOB-08/11/14), CI and deployment (OPS-N01/04/05/07/12/13/14), test reliability (TST-N05/06/10/11/14).
* **Not verified (external):** every CI change (never run on GitHub), every Docker/Compose change (no daemon; `docker compose config` only), real NCBI qblast, real MMSplice scoring and the C3 engine test (no torch here), independent assessment, hospital DBA approval.
* **Existing tests changed because they pinned a defect** (each named in the closure document): chatty-engine stderr on disk, MMSplice `--break-system-packages` retry, cache-age default 0, four sign-off fixtures lacking `run_complete`, the report-revision fixture lacking a content hash, the credential-lifecycle pin, one retention test that set an out-of-range value through the setter.

## 28. Founder decisions applied: mandatory MFA, withdrawn reports (2026-11-28)

Detail: `docs/review/CLOSURE_SPRINT_2026-11-29.md` section 8 and appendices G, H. Scratch PostgreSQL only; nothing staged or committed.

* **AUTH-15.** Mandatory second factor for every staff member, no grace period, no switch. Login, every request and every gate refuse an unenrolled account; secure first enrolment (password, Administrator-issued one-time code, first authenticator code, then access); two-custodian recovery; an Administrator cannot enrol someone else's factor. Migration 0022 (still unapplied anywhere) gained four authenticator-only columns. Limits: the database cannot verify a TOTP code; an Administrator who issues an account's enrolment code could enrol first; recovery needs two Administrators; patient MFA not covered; the older suite pins the policy off in one fixture.
* **DATA-16 / RPT-19.** A retracted (or tombstoned) report disappears from patient portal access at once and is replaced by one fixed withdrawal notice (report id and two dates only, no findings); history is never rewritten; withdrawn-report access is audited. The two switches the sprint had built (`CLINICAL_REQUIRE_MFA_ROLES`, `CLINICAL_PORTAL_HIDE_TOMBSTONED_REPORTS`) are removed.
* **Register:** FIXED AND VERIFIED 93, FIXED BUT NOT VERIFIED 21, REQUIRES MY DECISION 0, OPEN 0.

## 29. Final release verification sprint (2026-11-28/29)

Reports: `docs/review/FINAL_VERIFICATION_REPORT.md`, `FINAL_RELEASE_READINESS_ASSESSMENT.md`, `DATA11_INDEPENDENT_ASSESSMENT_PACKAGE.md`, `PIPE12_MODEL_INTEGRITY_AND_PROVENANCE_REPORT.md`, `INFRASTRUCTURE_VERIFICATION_REPORT.md`, `STORAGE_BACKUP_COMPATIBILITY_VERIFICATION.md`, `CLINICAL_LEGAL_PRIVACY_APPROVAL_PACKAGES.md`, `APPROVAL_TRACKER.md`, `HOSPITAL_DBA_MIGRATION_AND_DEPLOYMENT_CHECKLIST.md`, `DEPLOYMENT_PACKAGE_SHA256.txt`.

* The 21 partially verified issues were each exercised: 8 now FIXED AND VERIFIED, 12 BLOCKED on an external approval, decision or infrastructure (six of them only on a first GitHub run), PIPE-12 FIXED BUT NOT VERIFIED (ESM-2/Evo 2 unpinned, no publisher-authenticated weights).
* The DATA-11 verification found and fixed one HIGH defect (the INSERT-only provisioning role could become Administrator of any existing organisation), one low (web/worker could write `patient_logins.auth_verified_at`) and one medium (three retraction routes returned 500 under the bound roles). Migrations 0022/0023 changed again and are still applied nowhere.
* Docker: the processing, bridge-ready and slim images build; the legacy Dockerfile is refused; the clinical stack runs as uid 10001. GitHub Actions: never run on this tree. S3/Object Lock: emulated only. Backup/restore and PostgreSQL 15/16/17: verified on scratch.
* Open and blocked items with owners: `FINAL_RELEASE_READINESS_ASSESSMENT.md`.

## 30. B1-B12 closure mission (2026-11-29)

Full report: `docs/review/FINAL_CLOSURE_MISSION_REPORT.md`. Register (114): FIXED AND VERIFIED 102, FIXED BUT NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 8, BLOCKED BY INFRASTRUCTURE 2, OPEN 0; plus 40 additional findings listed separately (combined 154: 125 / 5 / 18 / 5 / 1 open as stated at the time of the closure mission; **RECOMPUTED BY SCRIPT LATER ON 2026-11-29, see section 31: the 40 additional rows are now 41 and the combined 155 rows read FIXED AND VERIFIED 127, FIXED BUT NOT VERIFIED 4, BLOCKED BY EXTERNAL APPROVAL 17, BLOCKED BY INFRASTRUCTURE 5, OPEN 2**). Highlights: the whole clinical suite now also runs under the restricted database roles and found and fixed F-6 (a legitimate Approver was refused because role gates dropped the tenant binding), F-7, F-8, F-9 and a worker_job_bind race; five founder security decisions implemented; non-root containers proven on real containers; trusted-proxy configuration validated; per-stage migration control; DR tooling for database plus bucket (emulated bucket); model digests re-derived by an independent reviewer on the same machine (62 of 62). Not done and not claimed: independent security assessment, DBA approval, Legal/Privacy and Clinical decisions, a GitHub Actions run, real S3/Object Lock, hospital proxy/SSO/staging, clinical validation. [UPDATE 2026-11-30: one GitHub Actions run now exists and the counts of this section are superseded, see section 32.]

## 31. Onboarding workstream and B1 (2026-11-29)

Register: `GEPER_BACKEND_MASTER_REGISTER.md` (VF-04, VF-26, ONB-01 to ONB-76 at the final freeze). Decisions: `GEPER_DECISION_RECONCILIATION.md` section 19 (D1 to D12, all CONFIRMED by the founder 2026-11-29) and section 20 (final freeze decisions). Tracker: `docs/review/APPROVAL_TRACKER.md` (146 rows at the final freeze, sections 13 and 14). **Subsections 31.1 to 31.5 describe the state at the WP8 reconciliation; where a statement was overtaken at the final freeze it is marked SUPERSEDED in place and 31.6 gives the final state.** Contracts: `docs/review/ONBOARDING_DESIGN.md`. Evidence files named WPn.md are the workers' results files in the session scratchpad (`verify2/`), outside the repository. **This section describes engineering work on scratch PostgreSQL and one Docker host. It is not an approval, an independent assessment, a hospital DBA review or a clinical, legal or production validation. The UI is out of engineering scope by founder instruction (nothing in frontend/ or site/ changed).**

### 31.1 B1 (RPT-10 gate versus the protected C3 driver) and B11 (VF-04)

* **B1, decided by the founder 2026-11-29 as Option 1a + 3b and implemented** (W10.md): the RPT-10 sample-identity gate is unchanged; the eight protected C3 files are byte-identical (`sha256sum -c`: 8 OK after all work); a non-protected replacement harness supplies a platform-controlled sample identity (the sample UUID issued by the real clinical `DataAccess.receive_sample`) and signs through the production `approve`: `geper/tests/c3_platform_identity_driver.py`, 35 replacement tests in `geper/api/tests/`, 43 regression tests and the 14 characterisation tests; with real torch 2.7.1+cpu: protected file 32 passed + 17 errors (all `sample_identity_missing`), the three new files 92 passed; negative controls run in memory (30 tests fail when the gate result is stripped of `sample_identity_missing`, 28 when the structural check is made a no-op, and the environment test fails alone for an environment-variable bypass). **Not done by engineering and still the founder's:** how the `geper` CI job treats the 18 protected ids (keep red, id-listed deselect, retirement). **Not verified:** nothing has run on GitHub. **New finding (register VF-26, OPEN):** the protected `test_sign_off_content_hash_and_determinism` pins content-hash version 2 while approvals write version 3 since RPT-20; fixed only in the replacement.
* **B11 / VF-04** (WPfix.md): the full `pytest clinical/tests` (6,333 tests, fresh PostgreSQL cluster per mode) gave **6331 passed, 2 skipped, 0 failed, 0 errors** in default mode (PostgreSQL 16.15), bound-roles mode (17.12) and bound-roles + mandatory MFA mode (15.20); the 2 skips are the sanctioned LOCAL-ONLY `pg_server_log.py` skips. VF-04 is FIXED AND VERIFIED with the residual stated in the register: the mass run keeps its documented exempt list (B11 document section 4), each mode ran on one PostgreSQL version, scratch clusters only, and three files changed after the runs (`platform_endpoints.py`, `route_classes.py`, `test_onb_platform_no_store.py`). Four test-infrastructure items were fixed without loosening any pin (an MFA-enrolment helper for tests that build their own role connection, two documented allow-list entries in `test_dbp31_transaction_guard.py`, a tenant enrolment in `test_onb_platform_separation.py`); no genuine defect of the onboarding code was found by the full runs. VF-25 (two order-dependent MFA-mode failures with an unexplained cause) did not occur but stays OPEN.

### 31.2 What was built (backend only; every figure from the named results file)

| Part | What | Evidence |
|---|---|---|
| Migration 0024 | role `clinical_platform` (NOLOGIN unless a platform password is supplied); tables `platform_operators`, `platform_operator_backup_codes`, `platform_sessions`, `staff_invitations`, `clinical_private.operator_binding`; 27 new `organisations` columns with 10 CHECKs; 38 new SECURITY DEFINER functions (30 role-facing: 22 platform, 5 tenant, 3 authenticator; 8 internal; 69 definer functions in the database); row policies; column-level narrowing of `clinical_web`/`clinical_worker` on organisations; a 1,718-line migration and a 136-line rollback (DESTRUCTIVE for the new tables); sha256 `9b72fbb9ba80aebdc88f719213416b32c456965f58fd6a1885ba413ecb23d242` (rollback `790e6922...`, schema.sql `dc105eef...`); migrations 0001 to 0023 and their rollbacks byte-identical (33 files) | WP1.md, WP1b.md, WP6a.md |
| DB-level tests | 8 `test_onb_db_*` modules (365 tests) plus `test_onb_db_bound_reads.py` (31); the 14 pin rows listed in WP1.md re-derived with comments (none loosened); 10 negative controls in WP1b, 7 in WP1 | WP1.md, WP1b.md |
| Platform plane | `clinical/platform_access.py`, `platform_endpoints.py` (25 routes), `platform_app.py`, `platform_bootstrap.py`; compose service `clinical-platform` (profile `platform`) and profile-gated `clinical-platform-init`; 164 tests in 11 modules | WP2.md, WP6b.md |
| Tenant data layer | invitations, activation, password-reset invitation, profile, D5 step-up ticket, D6 last-Administrator guard, organisation-aware `login_resolving`, `create_organisation` fenced; 316 tests in 9 modules | WP3.md |
| Tenant HTTP surface | 13 new routes (route census 94 to 107); `NoEchoRoute`; `RecursionError` handler; 93 tests in 7 modules | WP4.md |
| Documents | 13 documents under docs/onboarding/, an appended section of docs/CLINICAL_DEPLOYMENT.md, DBA runbook section 7f | WP6a.md, WP6b.md |

### 31.3 What was verified, with exact numbers

* **Scratch PostgreSQL**: 0024 on 15.20, 16.15 and 17.12 (fresh chain, upgrade from 0023 with data, repeat refused, rollback then reapply, catalogue equal to schema.sql; sets of 1,910 passed on 15.20 and 17.12 and 2,226 on 16.15 in WP1b, each with one WP4 pin that WPfix reports green); full clinical suite (31.1).
* **Docker, one host** (Docker 29.10.0, Compose v5.7.1, bundled postgres:16 = PostgreSQL 16.15; WP6b.md): image built from the working tree; migrations 1 to 24 applied from empty volumes; `/healthz` and `/readyz` on tenant and platform; **95 of 95 stack-level checks and 298 of 298 HTTP checks, 393 PASS, 0 FAIL, 1,262 requests**: operator bootstrap and registration, invitation and activation, staff administration, separation of duties, cross-tenant isolation (66 id-carrying routes x 7 principals A to B = 462 requests and x 6 B to A = 396; the owner-level snapshot of all 41 organisation-scoped tables of the victim hospital identical after each direction), suspension and reactivation by two operators, organisation context, the same address in two hospitals, throttling, role and secret hygiene (176 secret values in none of three containers' logs).
* **Findings fixed**: platform reads tied to the operator binding (WP2 F-1, by WP1b); the country-length 22001 and null-name 23502 refusals (WP1b); a request body nested thousands of levels deep answered 500 on the tenant and platform apps (now 422); the platform plane returned its one-time secrets without `Cache-Control: no-store` (now on every `/platform/*` response, measured in Docker); the shipped Compose gave `clinical_platform` LOGIN in every deployment (WP6b F-1, verified in Docker); the platform 422 echoed the request body including the password (WP6b F-2: fixed by the coordinator, **run of its test not yet recorded**, register ONB-46 FIXED) [SUPERSEDED: the final campaign contains the test and ONB-46 is FIXED AND VERIFIED, 31.6].

### 31.4 What was NOT verified, not done, or open

* No independent security assessment and no hospital DBA review of 0024 exists (ONB-60, ONB-61); no approval of any kind was obtained; decisions D1 to D12 are adopted defaults awaiting the founder (ONB-65) [SUPERSEDED 2026-11-29: the founder CONFIRMED all twelve, 31.6].
* Docker evidence is **one platform, PostgreSQL 16.15 only**: PostgreSQL 15 and 17 are verified at database level outside Docker (ONB-58); never run: a pre-0024 application image against a 0024 database (ONB-57), an upgrade of a database holding data under Docker, the worker queue path, a TLS proxy, a browser, PgBouncer, backup and restore, load, GitHub Actions (ONB-59). `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` verifies as `17 changed, 0 missing, 9 unlisted` (checked read-only by WP8) [at the final freeze: regenerated by the coordinator, see `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` section E, ONB-39]; the B4 and assessment packages are not claimed as regenerated here (ONB-39).
* Open: the operator credential tables are readable without a binding (documented residual, founder or DBA decision, ONB-41); operator MFA recovery needs a third operator_admin (ONB-42) and lapsed bootstrap codes have no software recovery path (ONB-50, see the marker below); Administrator grant needs no step-up while revoking does, and resend of a password-reset invitation needs none (ONB-47, ONB-48, founder D5) [SUPERSEDED: both FIXED AND VERIFIED, 31.6] [lapsed bootstrap codes (ONB-50): SUPERSEDED, FIXED AND VERIFIED with a stated residual, 31.6]; enrolment with an optional org_id is not provided (ONB-52); platform audit blind spots (ONB-51); the invitation token is delivered by hand-over only (ONB-56, no outbound channel).

### 31.5 Register counts reconciled by script (as of the WP8 reconciliation; SUPERSEDED by 31.6)

Parsed from the status columns of the actual tables (`scratchpad/wp8/count_register.py`): the 114 entries FIXED AND VERIFIED 102, FIXED BUT NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 8, BLOCKED BY INFRASTRUCTURE 2, OPEN 0 (summary table and entries agree); the additional findings 41 rows: 25 / 2 / 9 / 3 / 2 open; combined 155: FIXED AND VERIFIED 127, FIXED BUT NOT VERIFIED 4, BLOCKED BY EXTERNAL APPROVAL 17, BLOCKED BY INFRASTRUCTURE 5, OPEN 2; with the 65 onboarding entries 220 rows: FIXED AND VERIFIED 168, FIXED 2, FIXED BUT NOT VERIFIED 4, NOT VERIFIED 3, BLOCKED BY EXTERNAL APPROVAL 20, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 2, OPEN 15. The previously stated 125 / 5 / 18 / 5 / 1 (154 rows) was stale.

### 31.6 Final freeze (2026-11-29): the final state

Decisions of the founder, stated 2026-11-29 and recorded in `GEPER_DECISION_RECONCILIATION.md` section 20; evidence in the campaign results files `F1.md`, `F2.md`, `WP9.md`, `WP10.md`, `WP11.md` (session scratchpad, outside the repository). **Still engineering evidence on scratch PostgreSQL and one Docker host: not an approval, not an independent assessment, not a hospital DBA review, not a GitHub Actions result.**

* **Decisions.** D1 to D12 CONFIRMED by the founder (D4 as implemented; D9 with a SEPARATE external item, the hospital's / Privacy officer's privacy position: ONB-75, tracker L-12; no purge job is built). D5 extended; the recovery process of lapsed bootstrap codes decided; the 18 protected C3 tests preserved and excluded in CI by explicit test id with tracking OPEN (owner the founder); the seven model-stack failures stay NOT VERIFIED; NO authorisation of a push or a first real CI run; the handoff without staging, committing or pushing.
* **Onboarding backend (final).** Fresh second-factor step-up for every Administrator grant and revocation and for the resend of a password-reset invitation, audited (WP9; ONB-47 and ONB-48 FIXED AND VERIFIED); engineering ALSO gated the resend of a pending invitation that proposes Administrator, recorded FOR FOUNDER CONFIRMATION (ONB-74, tracker F-38). Break-glass `reissue-code` for a lapsed bootstrap code: exactly one authorised hospital representative and one independent GEPER Security verifier, owner DSN only, audited, in its own Compose job `clinical-platform-recovery` (WP10; ONB-50 and ONB-73 FIXED AND VERIFIED; **residual: software cannot verify identities**, the human procedure is `docs/onboarding/PLATFORM_OPERATOR_GUIDE.md` section 4.4). CI exclusion of the 18 protected ids by explicit `--deselect` (WP11): mechanism ONB-71 FIXED AND VERIFIED locally, resolution tracking ONB-72 OPEN.
* **Campaign numbers.** Clinical suite `pytest clinical/tests`: **6457 passed, 2 skipped** in each of the three modes (bound roles PostgreSQL 17.12; bound + MFA 15.20; default 16.15 on its third run after two single-test failures: the connection-bound burst test under load, ONB-70, OPEN, cause not established, NOT VERIFIED as a product defect; and a TOTP step-boundary flake of `test_onb_dao_login.py`, ONB-69, the test FIXED, 0 failures in 60 isolated runs after against 4 in about 126 before: evidence, not proof); migration/DB grid **1401 passed, 1 skipped in each of 9 runs**; targeted groups 2286 passed; geper/shared signing set 484 passed; ruff and mypy (14 and 187 files) clean (F1.md). API 1082 passed (28 torch-only errors in the replacement module in the shared environment), the real-torch replacement harness 35 passed, `geper/tests` with the 18 CI deselects 4987 passed / 0 failed and without them exactly the 18 ids, kim 1417, shared 43, bridge 30 (F2.md). **Docker, one host, PostgreSQL 16.15 bundled: 394 PASS, 0 FAIL** (95 stack-level + 299 HTTP, including `Z.5`: ONB-68 FIXED AND VERIFIED); **the break-glass recovery job 57 PASS, 0 FAIL**; backup and restore with the documented `CREATE ROLE clinical_platform NOLOGIN;` step verified end to end (ONB-66); physical base backup and point-in-time recovery drilled on a scratch cluster.
* **Not verified, not done, or open (final).** No independent assessment of 0024 or the platform plane (S-08), no hospital DBA review (DB-20), no approval of any kind; PostgreSQL 15 and 17 verified at database level only, not under Docker (ONB-58); never run: a pre-0024 image against a 0024 database (ONB-57), an upgrade of a database with data under Docker, the worker queue path, a TLS proxy, PgBouncer, a browser, a restore under Docker, GitHub Actions (ONB-59, ONB-76); the seven model-stack failures (ONB-67); open rows ONB-41, 42, 49, 51, 52, 53, 55, 63, 64, 70, 72 and VF-25, VF-26; the founder's own UI work is out of engineering scope (ONB-38). The deployment manifest, the B4 package and the assessment tables are regenerated and verified by the coordinator after this documentation pass (ONB-39).
* **Counts, recomputed by script after the last edit [SUPERSEDED 2026-11-30 by section 32.3: 240 rows, FIXED AND VERIFIED 186, OPEN 12; the 'FIXED AND VERIFIED 178 ... OPEN 13' below counted ONB-70 as OPEN although worker A had already closed it, the correct figures at that moment were 179 and 12].** Register: 114 entries unchanged (102 / 2 / 8 / 2 / 0); the 41 additional rows (25 / 2 / 9 / 3 / 2 open); combined 155 (127 / 4 / 17 / 5 / 2 open); the 76 ONB rows: FIXED AND VERIFIED 51, FIXED 2, NOT VERIFIED 4, BLOCKED BY EXTERNAL APPROVAL 3, BLOCKED BY INFRASTRUCTURE 1, OPEN 11, NOT APPLICABLE 4; **all three tables 231 rows: FIXED AND VERIFIED 178, FIXED 2, FIXED BUT NOT VERIFIED 4, NOT VERIFIED 4, BLOCKED BY EXTERNAL APPROVAL 20, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 4, OPEN 13**. Tracker: **146 rows = 123 approval rows (99 NOT OBTAINED, 24 other) + 23 engineering follow-ups.**

## 32. Closure day 2: the first real GitHub Actions run and the final records (2026-11-30, WP15)

Full report: `docs/review/FINAL_CLOSURE_MISSION_REPORT.md` ("ADDENDUM 2026-11-30" and sections B2, B7, B11, C, D, F, G). Register: `GEPER_BACKEND_MASTER_REGISTER.md` (ONB-77 to ONB-85 added, ONB-57, 58, 59, 63, 66, 67, 69 to 73, 76 and the CI rows updated). Decisions: `GEPER_DECISION_RECONCILIATION.md` section 21. External-only list: `docs/review/EXTERNAL_ONLY_REQUIREMENTS.md`. **Engineering evidence only: one GitHub Actions run, scratch PostgreSQL 15/16/17, Docker on one host; not an approval, an independent assessment, a hospital DBA review or a clinical, legal or production validation.**

### 32.1 The first real CI run (workflow `pytest` run 673, id 46327284609, push to master at 37f08ad, 2026-11-30T00:10Z; the founder authorised ONE run)

THE RUN CONCLUDED FAILURE. 6 of 9 jobs green: mypy (both configs), ruff, `geper/ pytest` (6186 passed, 26 skipped, 50 deselected, 2992 subtests passed in 459.85 s; real torch 2.7.1+cpu; the 18 protected C3 ids deselected by explicit id and none ran; the guard tests passed), `shared/`, deployment files (Compose validation of all three files and profiles, slim image build, unprivileged-user check, superseded-Dockerfile refusal), dependency audit (pip-audit). 3 FAILED on genuine findings: `kim_pipeline/` (2 failed, 1447 passed: a latent defect, the first upload-triggered sweep skipped on a host up for less than 600 s, register ONB-78) the secret scan (1 finding in 829 commits: a synthetic passphrase literal in a test, ONB-79) and the `clinical/ pytest (PostgreSQL)` job (2 failed, 6463 passed, 1 error in 48m43s: two server-log tests whose child pytest started in the wrong working directory, ONB-84, and a root-only test whose skip lacked the LOCAL-ONLY prefix, ONB-85; test-harness defects, not product defects; the first time the clinical suite ran on GitHub); all FIXED afterwards (db8907f, 6bf3e7a, 82c7eb7), NOT re-run on GitHub (no further run authorised).

### 32.2 What else was closed or found since 2026-11-29

ONB-70 (the connection-bound burst test) was a measurement defect of the test, product unchanged (FIXED AND VERIFIED). ONB-67: the seven torch/model-stack ids were test defects (ids 1 to 5, fixed in 15e491b with 8 sibling tests made hermetic) and two environment effects (ids 6 and 7, explained, no edit); in CI's environment they give 3 passed, 4 skipped. ONB-58: PostgreSQL 15.20 and 17.12 under Docker 394 PASS, 0 FAIL each. ONB-57 stays NOT VERIFIED (no 0023-level image can be built from the repository; supported order: migrate first, then the new application). ONB-59: the clinical-link part of the worker path met (26 PASS, stand-in engine), the real engine and the processing image not run. Backup, restore, PITR and the DR drill verified on 15/16/17 (ONB-81); `pg_restore` itself crashes on some corrupted archives, a PostgreSQL defect answered in the runbook (ONB-82). The full clinical suite after the fixes (F3): 6464 passed, 2 skipped, 0 failed in default (PG 16.15) and bound-roles (PG 17.12) mode; 6463 passed, 2 skipped, 1 failed in bound + MFA mode (PG 15.20): a second test flake (a login-race timing assumption, ONB-80), fixed in 186d038; the suite was NOT re-run in full after that one-test change.

### 32.3 Counts (recomputed by script after the last edit; supersede 31.5 and 31.6; SUPERSEDED 2026-11-30 (2) by section 33.3, kept for history)

Register: 114 entries FIXED AND VERIFIED 104, FIXED BUT NOT VERIFIED 5, BLOCKED BY EXTERNAL APPROVAL 3, BLOCKED BY INFRASTRUCTURE 2, OPEN 0; the 41 additional rows unchanged (25 / 2 / 9 / 3 / 2 open); the 85 ONB rows: FIXED AND VERIFIED 57, FIXED 5, FIXED BUT NOT VERIFIED 2, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 3, BLOCKED BY INFRASTRUCTURE 1, OPEN 10, NOT APPLICABLE 5; **all three tables 240 rows: FIXED AND VERIFIED 186, FIXED 5, FIXED BUT NOT VERIFIED 9, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 5, OPEN 12**. Tracker: **152 rows = 125 approval rows (98 NOT OBTAINED, 27 other) + 27 engineering follow-ups.** Completion percentage: see the final report, section F (186 of 201 = 92.5 %, with the strict variant 186 of 212 = 87.7 % and the caveats).

## 33. Final internal engineering closure (2026-11-30 (2), HEAD d8589b5)

Full report: `docs/review/FINAL_INTERNAL_CLOSURE_REPORT.md`. Register: `GEPER_BACKEND_MASTER_REGISTER.md` (ONB-86 to ONB-90 added; OPS-N04, TST-N05, VF-24, ONB-37, 42, 52, 55, 69, 84, 85 moved to FIXED AND VERIFIED; ONB-63 NOT APPLICABLE). Decisions: `GEPER_DECISION_RECONCILIATION.md` section 22. **Engineering evidence only: scratch PostgreSQL, Docker on one host, GitHub runs 673 and 674; not an approval, an independent assessment, a hospital DBA review or a clinical, legal or production validation. The work of workers E and G is UNCOMMITTED.**

### 33.1 What was found and done

* **Run 674** (id 46363701677, commit 12fc496): 8 of 9 jobs green, the `geper/ pytest` job red on two allow-list guard tests (a commit-prefixed `.gitleaksignore` entry added by the coordinator), fixed in d8589b5 and not confirmed on GitHub; the nine jobs have never been green together.
* **Processing image (OPS-N04, ONB-59):** built from the committed tree, exit 0 in 8m25s, 5.71 GB, hashed lock installed with `--require-hashes`, 122 pins; the real API, queue, worker and engine CLI wrote into the Docker clinical database with organisation binding (A: 1 run, 1 VCF, 1 interpretation, 1 report; B: none) using a replay-only network; model weights are absent and 17 evidence stages are off, so ONB-59 stays NOT VERIFIED for the real engine. New finding ONB-87: the HyenaDNA loader runs `git clone` of Hugging Face, which an offline deployment must pre-seed or block.
* **ONB-57** stays NOT VERIFIED: no 0023-level image or hash-equal source tree exists (7 of 9 W5-hashed sources recoverable; `clinical/maintenance.py` and `clinical/schema.sql` match nowhere; GHCR listing refused).
* **Application changes (G, uncommitted):** ONB-52 (enrolment without organisation, 19 tests), ONB-55 (the proposer cannot issue the activation code; application-only, refusal not audited), ONB-42 (CLI next-step line), the bound-roles classification registration; VF-25 not reproduced in 3 ordered runs (stays OPEN).
* **Verification:** full clinical suite default PG16 6491 passed, 2 skipped; full bound + MFA PG15 6491 passed, 2 skipped; structural subset bound PG17 2556 passed, 1 skipped; a FULL bound-roles run on PG17 was NOT re-run after G's changes.

### 33.2 Not done

Real S3/Object Lock, the hospital proxy, a mail channel, publisher authenticity, the real engine with models, the previous release's image, any approval or independent assessment, a confirming CI run (tracker F-41).

### 33.3 Counts (recomputed by script after the last edit; supersede 32.3)

Register: 114 entries FIXED AND VERIFIED 106, FIXED BUT NOT VERIFIED 3, BLOCKED BY EXTERNAL APPROVAL 3, BLOCKED BY INFRASTRUCTURE 2; 41 additional rows 26 / 1 / 9 / 3 / 2 open; 90 ONB rows: FIXED AND VERIFIED 64, FIXED 1, FIXED BUT NOT VERIFIED 3, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 3, BLOCKED BY INFRASTRUCTURE 1, OPEN 7, NOT APPLICABLE 9; **all three tables 245 rows: FIXED AND VERIFIED 196, FIXED 1, FIXED BUT NOT VERIFIED 7, NOT VERIFIED 2, BLOCKED BY EXTERNAL APPROVAL 15, BLOCKED BY INFRASTRUCTURE 6, NOT APPLICABLE 9, OPEN 9**. Tracker: **160 rows = 131 approval rows (104 NOT OBTAINED, 27 other) + 29 engineering follow-ups.** Completion: 196 of 203 = 96.6 % on the founder's method, 91.2 % strict, with caveats (report section 10).
