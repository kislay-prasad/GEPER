# Storage, backup/restore, PostgreSQL compatibility and report-integrity verification (worker V3)

Date of the runs: 2026-11-28, about 22:44 to 23:45 UTC. Branch `c3-ps1-assembly-identity`, working tree with about 420 uncommitted paths.
Nothing in the product was changed by this work. The only files created are this document and the probe archive
`docs/review/verification_probes_v3/` (scripts stored as `.txt` so no suite collects or lints them).

**This is not an independent assessment, not a hospital/DBA/clinical/legal approval and not a production validation.** Everything that
touched object storage was an emulator and is labelled **EMULATED (moto), not real S3**. Nothing touched a hospital database. No
credential was used: the sandbox `AWS_*` variables are proxy placeholders and were not used against anything; every emulator run
overrode them with the literal dummy value `testing` and pointed boto3 at `http://127.0.0.1` only.

The tree was being edited by other workers while this ran (see section 7: `clinical/migrations/0022*`, `0023*` and `clinical/schema.sql` changed
at 23:12 and 23:19 and the new `test_verify_data11_*` files were rewritten at 23:22 and 23:27). Each result states what it ran against.

## 0. Result table

| ID / item | Classification | One-line evidence |
|---|---|---|
| RPT-01 | **FIXED BUT NOT VERIFIED** (further verified, still not closeable) | Real renderer + real PostgreSQL + real sign-off tool: disk bytes == stored object bytes == recorded SHA-256, three-way, in memory and on EMULATED S3 in both lock modes; tamper refused with exact messages. Still missing: a real bucket, the real image, lock-mode and staging-retention decisions, the DBA's 0019 statement (section 2.1). |
| RPT-02 | **FIXED BUT NOT VERIFIED** (partial, as the register says) | Default run (flag OFF) carries NO platform identity and NO patient identifier; flag-ON experiment shown separately; D-02 17 tests pass. Waiting on Clinical review and the patient-identifier approval (section 2.2). |
| RPT-13 | **FIXED BUT NOT VERIFIED** (implemented scope verified by real runs; the push-to-published-files part is **BLOCKED, founder decision**) | A real retraction makes `list_pending` show RETRACTED and the export gates refuse; the signed files stay byte-identical and carry no signal until an operator runs `refresh-revision` (section 2.3). |
| RPT-22 | **FIXED BUT NOT VERIFIED** (hash gate verified; unauthenticated manifest **BLOCKED, founder decision**) | A reviewed document with its hash dropped and a regenerated manifest is refused (exact messages). A full forgery of an UNLINKED run (edited, hash recomputed, manifest regenerated) still passes every local gate, as the register says (section 2.4). |
| Object storage + Object Lock | **EMULATED only; real S3 BLOCKED** | 46 contract/behaviour tests pass against a moto server in GOVERNANCE and COMPLIANCE; the repository's own real-S3 runner passes 9/9 against the emulator. Real enforcement, IAM, KMS, region, consistency: BLOCKED (section 3). |
| Logical backup/restore | **VERIFIED on scratch PostgreSQL 16** (small database, 12 MB) with 4 documentation findings | Row counts and per-table checksums, 124 RLS policies, grants, ledger and `migrate --verify` all match after restore; failure injection fails loudly only because `--verify` exists (section 4). |
| Physical backup + WAL archive PITR | **VERIFIED on a separate scratch PostgreSQL 16 cluster** | Recovery to a target time restored exactly the rows committed before it, twice; a missing archive fails loudly. Not part of the shipped stack (section 4.4). |
| Artifact store alongside the database | **VERIFIED for "same bucket"; GAP for "copied bucket"** | Report chain verifies after a database restore against the intact bucket; a manual copy of the objects changes version ids and every report then fails closed with no remap tool (section 4.5). |
| PostgreSQL compatibility 15 / 16 / 17 | **VERIFIED on all three** for the chain 0001..0023, repeat, preflight and upgrades from 11/13/17/21 with data | PG 15.20, 16.15, 17.12 actually run (section 5). |

## 1. Environment and provenance

| Item | Value |
|---|---|
| PostgreSQL 16 | 16.15 (Ubuntu apt), my cluster port 54363; extra scratch clusters 54370/54371 (PITR), 54372 and 54373 (restore targets) |
| PostgreSQL 15 | **15.20** from `apt.postgresql.org` (`postgresql-15_15.20-1.pgdg24.04+1_amd64.deb` and the client package), cluster port 54378 |
| PostgreSQL 17 | **17.12** from `apt.postgresql.org` (`postgresql-17_17.12-1.pgdg24.04+1_amd64.deb` and the client package), cluster port 54377 |
| How the 15/17 binaries were obtained | downloaded over HTTPS, SHA-256 checked against the repository's `Packages` index (4 of 4 OK), unpacked with `dpkg-deb -x` under `/tmp/v3_pg15`, `/tmp/v3_pg17` (not installed system-wide). **The PGDG GPG signature was not verified** (key not present). No Docker daemon was used. |
| Report renderer | reportlab 5.1.2, Pillow 13.0.0, requests 2.34.2 (the pins in `clinical/requirements.txt`), importable in the shared venv; additionally a separate venv built with `pip install --no-deps -r clinical/requirements.lock` + `pip check` (clean) |
| S3 emulator | moto 5.2.6 server (`pip install 'moto[server]'`, venv `/tmp/v3_moto`), boto3/botocore 1.44.13 (the version in the lock), `moto_server -H 127.0.0.1 -p 54481` |
| Python | 3.12.3 |

## 2. Part A: the four report-integrity issues

All Part A runs use the repository's own code with a real PostgreSQL database (migration-equivalent `schema.sql`), the real
`DataAccess`, the real FastAPI app reached by the real sign-off tool over its HTTP adapter (`review.signoff.approve`, no database
connection in the tool), the **real renderer in a separate process** (`clinical/final_report.py` -> `geper/report/final_render_cli.py`,
reportlab, real PDFs) and, as the only double, the object store. The probe is `docs/review/verification_probes_v3/v3_probe_rpt_chain.py.txt`
(copy to `geper/api/tests/v3_probe_rpt_chain.py` to run; it is deliberately not named `test_*`).

The document that is signed is the repository's own signing fixture (`geper/tests/test_signoff.py::_make_document`: 3 variants, GRCh38,
one VCF sample `SAMPLE01`), stored as the interpretation's `run_document`. It is not an engine run and not a clinical case.
The fixture creates its report outside the VCF-to-report retention chain, so `reports.retention_days` was set by an UPDATE before release
(exactly what `test_stab_d07_final_artifact_gate.py` does).

### 2.1 RPT-01: signed PDFs/JSON bound to the document the server sealed

**Acceptance criteria** (register Status + closure appendices): (a) after sign-off the server renders the final results JSON and both
PDFs and stores the exact bytes in immutable object storage; (b) PostgreSQL holds only SHA-256, size, object key and version id; (c) object
first, row second, every write and read hash-verified; (d) release and LIMS export fail closed unless the artefact exists and re-verifies;
(e) the lock is extended, never shortened, at first release; (f) a legal hold suspends tombstoning; (g) a local file that differs from the
server document is refused at sign-off; (h) the contract against a real bucket; (i) the real image; (j) lock-mode and staging-retention decisions.

**Run (default, flag OFF, in-memory store), 2026-11-28 23:32 UTC, `PROBE OFF ...`:**

| Check | Result |
|---|---|
| files in run directory after `approve()` | `clinical_link.json, geper_patient_meta.json, geper_report_full.pdf, geper_report_short.pdf, geper_results.json, geper_signoff_audit.log, geper_signoff_manifest.json` |
| sizes (json / full / short), disk vs recorded | 22518 / 134839 / 115169, identical to the recorded sizes |
| disk bytes == bytes read back from the store, per file | True / True / True |
| sha256(disk) == recorded sha256 | True / True / True |
| manifest sha256 == recorded sha256 | True / True / True |
| downloaded bytes (`get_final_report_artifact`) == stored == disk | True for results-json, full-pdf, short-pdf; digest equals sha256 |
| `record_presented_artifacts` then `verify_presented_artifacts(disk hashes)` | `{'recorded': True, 'matches': {all three True}, 'all_match': True}` |
| `verify_report_integrity` | True |
| `report_final_artifacts.document_sha256` == `document_binding_sha256(server run_document)` | True |
| `report_final_artifacts.content_hash` == `reports.content_hash` (the approval seal) | True |
| signed JSON `content_hash` == `compute_content_hash(signed JSON)` (version 3) | True |
| second `finalise_report` | `created: False`, same hashes (idempotent, cannot replace bytes) |
| `release_report` | released; store lock after release: `COMPLIANCE`, retain-until 2036-11-25 (release + 3650 days, was staging 7 days) |
| `reconcile_final_artifacts` after release | `checked 1`, all lists empty |

*Criterion nuance, stated plainly.* The register's original "required test" says "manifest carries server hash equal to
`reports.content_hash`". The implemented design is different and supersedes it: the manifest's `clinical.final_report` block carries
`document_sha256` (hash of the canonical server document) and the three file hashes; the server's approval seal (`reports.content_hash`) is
recorded beside the stored artefacts (`report_final_artifacts.content_hash`, verified equal above) and is **not** in the manifest. The local
signed-JSON content hash (`f240b2f969858542...`) and the server seal are two distinct records by design (`equal: False`).

**Tamper tests (exact refusals, linked run, real service):**

| Tamper | Where refused | Message (verbatim) |
|---|---|---|
| 1 bit of the stored full PDF flipped in the object store (in-memory double's `tamper_for_test`, a lock would forbid it on S3) | `get_final_report_artifact` | `FinalReportIntegrityError: the stored full-pdf of report <id> is missing or does not match its recorded hash` |
| same | `release_report` | `FinalArtifactNotReadyError: The stored full-pdf of report <id> does not match its recorded hash; it is not released.` |
| same | `reconcile_final_artifacts` | `corrupt: [{report_id, kind: full-pdf}]`; the other two files still served intact |
| stored object removed | `release_report` | `FinalArtifactNotReadyError: The stored full-pdf of report <id> is missing; it is not released.` and `reconcile`: `missing: [full-pdf]` |
| 1 bit of the full PDF on disk | `require_complete_publication`, `require_reviewed(output_dir)`, `export_lims_json` | `LIMS export refused: this run's sign-off publication is incomplete or inconsistent (geper_report_full.pdf_differs_from_manifest). The files on disk do not match the manifest written at approval, or the manifest is missing. Do not export this run until it has been investigated (`status` shows where its sign-off stands).` |
| same | `record_presented_artifacts` | `Refusing to record the presented artefacts: the files in this directory no longer match the sign-off manifest (pdf_sha256). Nothing has been sent.` |
| same | `list_pending`, `status` | `('DRAFT', ['geper_report_full.pdf_differs_from_manifest'])`; `INVESTIGATE / APPROVED_FILES_INCOMPLETE_BY_YOU`, hold |
| manifest `pdf_sha256` first digit changed | same gates | same `..._differs_from_manifest` refusal |
| manifest `content_hash` removed | gates | `... (manifest_lacks_content_hash) ...` |
| results JSON classification edited ("Pathogenic" -> "Benign"), local `content_hash` recomputed, manifest regenerated, PDFs untouched (linked run) | `export_lims_json` | `LIMS export refused: the run's signed results file is not the final signed artefact the clinical record holds (its SHA-256 differs from the recorded one). Nothing is exported.` ; `record_presented_artifacts`: `The document this sign-off was prepared from is not the document the server stores for the report...` |
| local `geper_results.json` edited BEFORE `approve()` | `approve()` | `ValueError: The document this sign-off was prepared from is not the document the server stores for the report. Nothing was approved; render the report again from the server's current document.` Directory byte-identical afterwards (True); server report state still `under_review`. |

*Observation (not a defect against the register, a limit worth stating).* For that last forged linked run, the `status` command answered
`CONSISTENT / SIGNED_OFF_BY_YOU` and `list_pending` answered `REVIEWED`: they do not compare the local files with the server's recorded
final-artefact hashes (the LIMS export and `record_presented_artifacts` do). `status` still prints its own notice "Content binding: NOT VERIFIED",
which is now stale wording because export and recording do bind. Not changed (a feature, not a minimal fix).

**On EMULATED S3 (moto), both lock modes, production configuration path** (`CLINICAL_ARTIFACT_STORE=s3`, bucket, region, lock mode,
staging days through `settings_from_environment` -> `S3ObjectStore`; boto3's own `AWS_ENDPOINT_URL` pointed it at the emulator; no repository
code changed): the same chain gave the same three-way equality, release extended the object lock to 2036-11-25 in the stated mode,
`reconcile` clean, second finalise idempotent. Object Lock effects on a report's objects (`PROBE S3LOCK`, `PROBE S3RM`):

| Action | GOVERNANCE | COMPLIANCE |
|---|---|---|
| `place_legal_hold` through the DAO | store `legal_hold = True`, reconcile clean | same |
| raw `delete_object` of a version WITH `BypassGovernanceRetention`, legal hold ON | `AccessDenied` | `AccessDenied` |
| raw delete WITH bypass, no hold | **DELETED** (a principal with bypass can erase a signed artefact) | `AccessDenied` |
| after a bypass delete: `get_final_report_artifact` / `release_report` / `reconcile` | `FinalReportIntegrityError` / `FinalArtifactNotReadyError: ... is missing; it is not released.` / `missing: [full-pdf]` | not reachable (delete refused; release succeeds) |

**Other evidence run today:** `clinical/tests/test_stab_rpt01_final_report.py`, `test_stab_d07_artifact_store.py`, `test_stab_d07_final_artifact_gate.py`,
`test_stab_rpt01_rpt04_routes.py`, `test_stab_rpt07_release_verifies_integrity.py`, `test_stab_slim_image_renderer.py`,
`geper/api/tests/test_signoff_rpt01_binding.py` and the RPT-02/RPT-22 files: **194 passed, 5 subtests** (23:35 UTC, final tree).

**The renderer in "the image minus the OS layer":** a venv built only from `clinical/requirements.lock` (`pip check` clean), a tree built from the
exact `COPY` list of `clinical/Dockerfile.slim` (57 geper files + `clinical/*.py`), `GEPER_REPORT_ROOT` default, rendered the same payload as
the full tree: signed JSON **byte-identical** (flag OFF and ON), both PDFs the same size and **identical extracted text**; the PDF byte streams
differ only by embedded render time. This does not replace an image build.

**What stays missing for RPT-01 (and who):**
1. The contract against a REAL bucket (`scripts/run_artifact_store_contract.py`; needs a disposable bucket and credentials) -- infrastructure owner. BLOCKED.
2. A real `docker build` of `clinical/Dockerfile.slim` and a render inside it on its read-only root filesystem -- **BLOCKED on V2's image**. What to run once it exists:
   run `clinical.final_report.render_final_report(payload)` inside the built image (default render root `/app/geper`, `--network none --read-only --tmpfs /tmp`) with the payload
   that `docs/review/verification_probes_v3/v3_render_payload.py.txt` writes, and compare the signed JSON byte-for-byte and the PDF text with the host render (`v3_render_with.py.txt` is the host-side driver; drop its `GEPER_REPORT_ROOT` line inside the image).
3. Lock-mode (GOVERNANCE vs COMPLIANCE) and staging-retention decisions (founder with Legal/Privacy). The behaviour table above is the technical input.
4. The DBA's confirmation that no shared environment applied the first (superseded) migration 0019.

### 2.2 RPT-02: patient and platform sample identity on the signed report

**Acceptance criteria** (register + founder decision, `GEPER_DECISION_RECONCILIATION.md` row 13): the platform sample id and an approved privacy-preserving
patient identifier, never the full name; the identifier format needs Clinical and Legal/Privacy approval. Implemented: the platform sample id behind
the default-OFF `CLINICAL_REPORT_PLATFORM_SAMPLE_ID` ("Platform Sample ID" row in both PDFs, `platform_sample_id` in the signed JSON, not in the content
hash, refuses to finalise if on and unresolvable); D-02 enforced at submission (exactly one VCF sample column equal to the platform sample UUID).
Not implemented, deliberately: the patient identifier; a second D-02 check at sign-off.

**Default run (flag unset; `os.environ.get(...)` = None, `DataAccess._platform_sample_id_enabled()` = False).** Real signed report, real PDFs:
- signed JSON has **no** `platform_sample_id` key; `vcf_samples = ['SAMPLE01']`.
- full PDF (8 pages) identity lines: `Sample: SAMPLE01 Run: BIJ-RUN-20260806T00000 ...`, `Patient` / `De-identified / Research Sample`, `Sample ID` / `SAMPLE01`. The platform sample UUID of that interpretation (`sequencing_runs.sample_id`) appears **nowhere**; short PDF (2 pages) likewise.
- So with the default configuration a signed report carries **no platform identity and no patient identifier**. This is the intended default, not a fix of the original finding.

**SEPARATE LABELLED EXPERIMENT: what turning the flag ON would change** (flag set only in that test process's environment through `monkeypatch`; no default
changed, nothing committed). Same signing fixture, same renderer:
- signed JSON: new key `platform_sample_id` = the interpretation's `sequencing_runs.sample_id` (equal: True), +64 bytes (22518 -> 22582).
- full PDF: a new row **`Platform Sample ID` / `<uuid>`** directly under `Sample ID` / `SAMPLE01`; page count unchanged (8); +109 bytes. Short PDF: the same row; page count unchanged (2); +51 bytes.
- **Layout finding for Clinical's review:** in the short PDF the 36-character UUID wraps in the middle of the identifier (`a52553d9-5786-4c5e-a13b-bd49bcc` / `1a2b2`), so text extraction and a reader see two fragments. The full PDF keeps it on one line.
- local content hash unchanged (`f240b2f969858542...` in both runs, so sealed hashes are unaffected); the stored artefact SHA-256s differ (they bind what was printed); the server seal changes only because each run is a new report.
- the `Patient` row is still `De-identified / Research Sample`. With D-02 holding for submitted runs, the VCF-derived `Sample ID` equals the platform UUID, so the new row would repeat the same value on submitted runs (redundant but consistent; in this fixture they differ because the fixture VCF sample is `SAMPLE01`).
- the same on EMULATED S3 in both lock modes (`platform_sample_id` in JSON equals the sequencing run's sample id).

**Tests run:** `test_stab_rpt02_d02_vcf_sample.py` (23 incl. parametrised: single column equal passes; case/whitespace not a difference; gzip; mismatching names; 2+ columns refused even when one equals the UUID; trailing tab; refusal path with a lab-operator exception), `test_rpt02_platform_sample_id_on_the_final_report.py` (renderer: JSON and both PDFs carry it, shown in addition to the VCF id, absent without it, not in the hash, no patient name), `test_stab_rpt02_platform_sample_id.py` (default OFF, payload with/without, no patient fields, refusal when unresolvable and nothing stored): **33 passed**.

**Gap noted, not new:** nothing at sign-off cross-checks the VCF sample name against the platform sample (D-02 is enforced at submission only), so a hand-made interpretation like this fixture signs successfully with `SAMPLE01`. The register records this as deliberate.

**Remaining (external):** Clinical review of how the row appears (including the short-PDF wrap above) then enabling the switch; Clinical and Legal/Privacy approval of the patient-identifier format.

### 2.3 RPT-13: retraction visibility on disk

**Acceptance criteria:** `list-pending --clinical-email` shows a per-run `retraction` field (`not_applicable | retracted | not_retracted | unknown`, never "not retracted" without a check) and a known retraction changes REVIEWED to RETRACTED; `require_reviewed(output_dir)` and the LIMS export refuse when `report_revision_status.json` records a retraction; how a retraction reaches already-published files is a BLOCKED founder decision.

**Real run (`PROBE RETR`, linked, signed run; retraction recorded with `retract_report`):**

| Moment | Observation |
|---|---|
| before retraction, `list_pending` without credentials | `('REVIEWED', 'unknown')` (a linked run is never called "not retracted" unchecked) |
| before retraction, with credentials | `('REVIEWED', 'not_retracted', 'clinical_service')` |
| after retraction, **files on disk** | **byte-identical to the signed ones; no signal on disk** (the blocked founder-decision part, observed) |
| after retraction, `list_pending` without credentials | `('REVIEWED', 'unknown', ...NOT checked: a retraction is held only by the clinical service...)` |
| after retraction, with credentials | `('RETRACTED', 'retracted', 'clinical_service')` |
| `status()` | `INVESTIGATE / RETRACTED`: "The report is retracted on the clinical service. Nothing here should be finalised or exported." |
| `require_reviewed(doc, "LIMS export", output_dir)` before any refresh | **PASSED** (no on-disk record yet: documented gap) |
| `export_lims_json` with the live status | `LIMS export refused: this report has been retracted by the clinical record. A retracted report is not exported.` |
| `refresh_revision` | wrote exactly `report_current.md, report_current.pdf, report_revision_status.json, report_short_current.pdf`; the signed json/PDFs/manifest/link/patient_meta are byte-identical afterwards (the audit log gains a line); the current-status PDF carries the RETRACTED banner |
| after refresh: `require_reviewed(output_dir)` and `export_lims_json` | `LIMS export refused: this report has been RETRACTED (recorded in 'report_revision_status.json' by the last `refresh-revision`). A retracted report is not consumed automatically; the signed files on disk still read 'reviewed' because they are never altered after sign-off.` |
| after refresh: `list_pending` without credentials | `('RETRACTED', 'retracted', 'last_refresh_file')` |
| the signed full PDF | carries no retraction banner (False) |
| `release_report` after the retraction | **released, not refused**; one `retraction_notifications` row exists (DATA-06 design: a release after a retraction records a notification debt). Reported as an observation for policy owners. |

Tests: `geper/tests/test_rpt_c_signoff_integrity.py` 49 passed. **Still blocked:** the founder decision on how a retraction reaches already published files (footer line, scheduled refresh, pushed status file). Until then the only on-disk retraction signal is the operator-run `refresh-revision`.

### 2.4 RPT-22: manifest and content-hash gate

**Acceptance criteria:** a document beside a manifest must carry `content_hash` and so must the manifest (`document_lacks_content_hash`, `manifest_lacks_content_hash`) at the export gate, `require_reviewed` with a directory, and `list_pending`; document-only callers keep the legacy path; the unauthenticated manifest is a BLOCKED founder decision.

| Case | Result (verbatim) |
|---|---|
| UNLINKED run, hash dropped from the JSON, manifest regenerated to match | `require_reviewed(output_dir)` and `export_lims_json`: `LIMS export refused: this run's sign-off publication is incomplete or inconsistent (document_lacks_content_hash, manifest_lacks_content_hash). ...` |
| LINKED run, same tamper | the same refusal; `record_presented_artifacts`: `The artefact hashes presented do not match the final artefacts the server generated and stored for this report; what is presented must be those bytes.`; `status`: `INVESTIGATE / LOCAL_HASH_ABSENT` |
| document-only caller (`require_reviewed(doc, "LIMS export")` with no run directory) | PASSED, the documented legacy path |
| **UNLINKED run, classification edited, hash recomputed with `compute_content_hash`, manifest regenerated** | `require_reviewed(output_dir)` **PASSED**: the unauthenticated-manifest residual, demonstrated end to end (the PDFs were not regenerated; an attacker who also regenerates them is the same residual) |
| the same forgery on a LINKED run | export refused by the comparison with the server's recorded final-artefact hash (above); the local gates alone pass |

Tests: `test_rpt_c_signoff_integrity.py` (49) passed. **Still blocked:** founder decision on authenticating the manifest (HMAC/signature with an off-directory key, require linked runs, or accept). `docs/SIGNOFF_RECOVERY_DESIGN.md` Decision 3 row "Is a missing local content hash refused?" is still out of date (noted by the closure sprint, not edited).

## 3. Part B1: object storage and Object Lock

**Everything in this section is EMULATED (moto), not real S3.** Method: `moto_server` on a local port; the repository's contract
(`clinical/tests/artifact_store_contract.py`) subclassed in a scratch module (`v3_moto_contract_tests.py.txt`) with `S3ObjectStore(bucket, mode, prefix, client=<boto3 client with endpoint_url>)`
(the class accepts an injected client; nothing was changed), plus Object Lock behaviour probes, both lock modes, a fresh bucket created with
`ObjectLockEnabledForBucket=True` per test.

| Test | In-memory (22:52) | EMULATED GOVERNANCE | EMULATED COMPLIANCE |
|---|---|---|---|
| repository contract (9 tests: no delete/overwrite surface, version id, second write = new version, checksum refusal, missing object, extend never shorten, legal hold, list, verified_put/read) | pass (part of 110 passed) | pass | pass |
| bucket has Object Lock enabled + versioning enabled | n/a | `ObjectLockEnabled: Enabled`, versioning Enabled | same |
| write records mode and retention on the version (`head_object`) | n/a | `GOVERNANCE`, 2040-01-01 | `COMPLIANCE`, 2040-01-01 |
| delete of a locked version | n/a | `AccessDenied` | `AccessDenied` |
| delete with `BypassGovernanceRetention=True` | n/a | **succeeds** (then `verified_read` raises `ArtifactObjectMissing`) | `AccessDenied` |
| unversioned delete | n/a | adds a delete marker; the version stays readable | same |
| overwrite | n/a | new version, old version intact | same |
| shortening retention | `ArtifactRetentionError` | client guard refuses; **a raw `put_object_retention` shortening was ACCEPTED by the emulator** | same: accepted (real S3 refuses shortening in COMPLIANCE; the emulator cannot show it). The client-side guard is load-bearing. |
| legal hold blocks delete even with bypass; independent of retention | pass | `AccessDenied` | `AccessDenied` |
| write with a WRONG `ChecksumSHA256` | refused by the double | **ACCEPTED by the emulator** (real S3 answers BadDigest) | same. Server-side checksum on write is therefore not exercised here; the repository's read-back (`verified_put`) is what protects. |
| altered bytes on the read path | `ArtifactObjectCorrupt` | `verified_read` and `verified_put` both refuse | same |
| bucket without Object Lock / without versioning | n/a | `ArtifactStoreUnavailable: S3 put_object failed (InvalidRequest)` | same |
| missing bucket | n/a | `ArtifactStoreUnavailable: S3 put_object failed (NoSuchBucket)` | same |
| `settings_from_environment` + `AWS_ENDPOINT_URL` | n/a | store built, write and lock OK | same |
| `scripts/run_artifact_store_contract.py` (the repository's real-S3 runner, bucket `CLINICAL_TEST_S3_BUCKET`, endpoint via `AWS_ENDPOINT_URL`) | n/a | **9 passed** (this script hard-codes GOVERNANCE) | n/a |

Total of the scratch module: **46 passed**, 2.3 s. End to end on the emulator: section 2.1 (finalise, release, lock extension, hold, removed version).
Staging retention: the initial lock was the configured 7 days; first release extended it to release + `reports.retention_days`; `reconcile_final_artifacts` reported no
`retention_short`, no orphans. There is **no code that sweeps or deletes** (by design, no delete method); the "sweep" the repository has is `reconcile_final_artifacts`
(read, re-hash, orphans, hold mismatch, short retention), exercised above.

**Finding (low).** `S3ObjectStore` documents "takes NO endpoint override on purpose", but boto3 (>= 1.28) reads `AWS_ENDPOINT_URL` / `AWS_ENDPOINT_URL_S3`
from the environment, so an environment variable alone redirects the store to any host. I used exactly that. `docker-compose.clinical.yml` does not pass such a variable,
but nothing refuses it. A start-up check (refuse when an endpoint override variable is set) would make the statement structurally true.

### What only real S3 can show (BLOCKED)

| Item | Why the emulator cannot show it | Owner (role) | Prerequisites |
|---|---|---|---|
| Real Object Lock enforcement (COMPLIANCE immutability against every principal including the account owner; GOVERNANCE bypass needing `s3:BypassGovernanceRetention`; refusal to shorten COMPLIANCE retention; lock across versions) | moto accepted a raw shortening and honours bypass differently from AWS in details | cloud account owner / infrastructure | disposable bucket with Object Lock + versioning, credentials with put/get/head/list-versions/put-object-retention/put-object-legal-hold; run `scripts/run_artifact_store_contract.py`, then the section-2.1 chain against it |
| IAM and bucket policy (no delete, no bypass, legal-hold separation, least privilege per role, SCPs) | the emulator has no IAM evaluation | infrastructure + security | the actual policy documents and two test identities (service, legal) to prove deny |
| Server-side checksum on write (`BadDigest`) | accepted a wrong checksum | infrastructure | the real-bucket contract run above, plus one raw `put_object` with a wrong `ChecksumSHA256` |
| KMS (SSE-KMS key policy, decrypt failures, key rotation/deletion effect on locked versions) | not modelled; `S3ObjectStore` sends no SSE parameters and relies on bucket default encryption | infrastructure + security | the chosen key and bucket default encryption |
| Region / endpoint behaviour, VPC endpoints, TLS, proxies, throttling (`SlowDown`), retries and timeouts (everything maps to `ArtifactStoreUnavailable`, fail closed) | local plain HTTP | infrastructure | the deployment network and region |
| Consistency and replication (read-after-write on the version id relied on by `verified_put`; whether replicas or backups keep the **same version ids**, which the database pins; section 4.5) | single-process in-memory emulator | infrastructure | a replicated or backed-up bucket |
| Lifecycle rules (delete markers are not protected by lock) | not configured | infrastructure | the bucket's lifecycle configuration |
| Lock mode and staging retention values | decisions, not facts | founder with Legal/Privacy | `RPT01_D07_LOCK_MODE_COMPARISON.md`, `RPT01_D07_STAGING_RETENTION_PROPOSAL.md`, and the table above |

## 4. Part B2: backup and restore (scratch PostgreSQL only)

Source: a database built by the repository's own flow (schema.sql path) holding one signed, released, legally held report whose three objects are on the EMULATED S3
(GOVERNANCE), 301 patients with consents, 640 audit rows; **12 MB, 41 tables, 40 with row-level security, 124 policies, 23 ledger rows**. Source snapshot
`snap_src.json` (per-table row count and md5 of sorted row hashes; policies; RLS flags; table, column and routine grants; database ACL; roles; ledger; indexes;
constraints; functions; triggers; extensions). Tools: `pg_dump`/`pg_restore` 16.15. This is a small database: the sizes and times are not a production estimate.

### 4.1 Logical backup

| Command | Size | Time |
|---|---|---|
| `pg_dump -Fc` | 427,298 bytes | 0.10 s |
| `pg_dump -Fc --create` | 427,298 bytes | 0.08 s |
| `pg_dump -Fp --create` (plain SQL) | 575,006 bytes | 0.08 s |
| `pg_dumpall --globals-only` | 1,647 bytes (6 `CREATE ROLE`, includes password hashes: treat as a secret) | 0.05 s |

### 4.2 Restore scenarios (target clusters had no clinical roles at the start)

| Scenario | Result |
|---|---|
| **S1** `pg_restore` into a cluster with NO roles, no `--exit-on-error` | exit code **1**, "errors ignored on restore: 297" (`role "clinical_web" does not exist` x137, `clinical_retention` x106, `clinical_auth` x45, `clinical_app` x6, `clinical_worker` x3); policies restored **0 of 124**; `migrate --verify` exit 3 `schema_migration_not_verifiable` |
| S1b same with `--exit-on-error` | stops at the first error: `role "clinical_auth" does not exist` (`CREATE POLICY auth_all ...`) |
| **S2** the documented procedure: `python -m clinical.bootstrap` (5 roles), `pg_restore --exit-on-error`, verify | restore 0.49 s, exit 0. `migrate --verify` BEFORE the TEMPORARY step: **exit 3 `schema_drift`** ("migration 10 (call_sets) is recorded as applied, but the database does not satisfy it: NOT has_database_privilege('clinical_app', ... 'TEMP')..."); `PUBLIC` holds TEMPORARY on the restored database (`t`). After the documented `REVOKE TEMPORARY ...` step: **verdict OK, exit 0**. The documentation's observation is confirmed. |
| S2 comparison against the source snapshot | identical: 41 tables with row counts and md5 checksums, 124 policies, RLS flags, table/column/routine grants, ledger (23 rows), owners, triggers, indexes, functions, database ACL, privileges. Differences: roles (the source's bound roles were NOLOGIN without passwords because the source came from the test fixture, the restored ones are the bootstrap's LOGIN roles) and one CHECK expression whose `pg_get_constraintdef` text is parenthesised differently (`call_sets_source_filename_check`; same meaning) |
| roles on the restored database | `clinical_web`, `clinical_worker`, `clinical_auth` log in; `clinical_app` (retired by DATA-11 cutover) has no table privileges (`permission denied for table patients`); `clinical_app` cannot delete from `audit_log` |
| **S3** plain SQL (`pg_dump -Fp --create`) restored with `psql -v ON_ERROR_STOP=1` | 0.57 s, exit 0, `--verify` OK, snapshot identical apart from ACL entry order and the CHECK text |
| **S4** `pg_restore --create --exit-on-error` of the `--create` dump | 0.44 s; **no PUBLIC TEMPORARY after restore (`f`), `--verify` OK without the manual REVOKE** |
| **S6** roles from `pg_dumpall --globals-only` instead of the bootstrap | alternative works: roles keep LOGIN attributes and password hashes exactly; the TEMPORARY step is still required for a non-`--create` restore |
| explicit database grants and per-database settings | **tested here (the document says not tested):** a database with `ALTER DATABASE ... SET statement_timeout`, `ALTER ROLE ... IN DATABASE ... SET`, `GRANT CONNECT/TEMPORARY` to roles: a plain `pg_restore -d` of the dump **loses all three** (datacl back to default, no settings); `pg_restore --create` carries all three. |
| what a dump does NOT carry (confirmed) | roles (cluster level), their passwords and attributes, role membership, and (without `--create`) the database ACL and database/role-in-database settings |

### 4.3 Failure injection (all on the same dump)

| Injection | pg_restore / psql exit | State left behind | `migrate --verify` |
|---|---|---|---|
| custom dump truncated to half | **1**, `pg_restore: error: could not read from input file: end of file` | empty database (0 tables) | exit 3 `schema_not_initialised` |
| custom dump truncated by its last 300 bytes | **1**, same message | **41 tables and 301 patients present** (a partial database) | exit 3 `schema_drift` ("... baseline ... constraint 'exception_events_org_exception_fk' exists; ...") |
| 64 bytes corrupted in the middle | **1**, `invalid byte sequence for encoding "UTF8"` | 21 tables, no data | exit 3 |
| same corruption without `--exit-on-error` | exit **1** with the error shown, partial database | partial | exit 3 `schema_drift` |
| plain SQL truncated mid-statement | psql **3** (`invalid input syntax for type uuid`) with `ON_ERROR_STOP` | partial, no ledger | exit 3 `schema_migrations_pending` |
| **plain SQL truncated at a clean boundary (just before the post-data section)** | psql **0** (success) | **all 301 patients and 640 audit rows, but no constraints, no indexes, no RLS policies, RLS not enabled** | exit **3 `schema_drift`** |
| restore into a non-empty database | **1**, `schema "clinical_private" already exists` | unchanged | n/a |

Conclusion: a truncated or corrupted restore always fails loudly **in the restore tool's exit code when the dump is a custom-format archive**; a plain SQL dump cut at a statement boundary exits 0 and leaves
a database with data but **no tenant isolation**. The documented mandatory `migrate --verify` after every restore is what catches it, so it must never be skipped; restoring into a scratch database and
swapping afterwards (not restoring over the live one) would limit the damage of a bad restore.

### 4.4 Physical base backup and point-in-time recovery (separate cluster, ports 54370/54371)

`wal_level=replica`, `archive_mode=on`, `archive_command='test ! -f DIR/%f && cp %p DIR/%f'`, `track_commit_timestamp=on`. The clinical database was loaded, the documented TEMPORARY step applied, `migrate --verify` OK (exit 0) on the primary.

| Step | Result |
|---|---|
| `pg_basebackup -Fp -X stream -c fast` | 0.24-0.34 s, **51 MB**, `pg_verifybackup`: "backup successfully verified" |
| workload | batch A: 100 single-row transactions; target time T = `2026-11-28 23:00:24.663717+00` (after the last A commit); batch B: 100 more; then `DELETE` of 50 batch-A rows (the simulated accident) |
| WAL archive | 4 segments, 49 MB, `pg_stat_archiver`: archived 4, failed 0 |
| recovery 1: `recovery_target_time = T`, `recovery_target_action = promote` | 0.32 s; log `recovery stopping before commit of transaction ... time 23:00:26.7`; **A rows = 100 (including the 50 later deleted), B rows = 0**; not in recovery; every clinical table identical to the pre-workload snapshot (only the marker table differs); `migrate --verify` verdict OK, exit 0 |
| recovery 2: target = the stored clock time of the 37th B row, `recovery_target_inclusive=off` | **B rows = 36**; every surviving row's commit timestamp <= target (`true`); the 50 deleted A rows are present (delete was after the target) |
| negative control: `restore_command` pointing at an empty archive | `FATAL: recovery ended before configured recovery target was reached`; server does not start |
| roles in the physically recovered cluster | all five `clinical_*` roles present (a physical backup carries them, unlike a dump) |

The shipped stack does not configure any of this (`docker-compose.clinical.yml` sets no `archive_mode`), so the documentation's "No point-in-time recovery" is accurate for the product as shipped; this
shows PostgreSQL's PITR works on the schema. Secrets, MFA key, the object store and monitoring remain outside.

### 4.5 The artifact store alongside the database

Restored database `v3_s2` on the fresh cluster, EMULATED S3, `DataAccess` run on the restored database (`restore_chain.py`):

| Case | Result |
|---|---|
| **A. database restored, the original bucket intact** | login works on the restored database; `verify_report_integrity` True; the final record present; all three artefacts served byte-identical to the run directory and to their recorded hashes; `verify_presented_artifacts(run-dir hashes)` all match; `reconcile_final_artifacts` clean; the fail-closed gate passes (all three objects re-read and re-hashed); run-directory manifest consistent |
| **B. database restored, objects restored by a manual copy into a NEW bucket** (hash-identical bytes, **new version ids**) | `verify_report_integrity` True but every artefact refused: `FinalReportIntegrityError: the stored results-json of report <id> is missing or does not match its recorded hash` (x3); `reconcile`: `missing` x3; the release gate: `FinalArtifactNotReadyError: The stored results-json of report <id> is missing; it is not released.` `verify_presented_artifacts` (database only) still all match. |

**Gap (finding).** The database pins `*_version_id`. A restore that does not preserve version ids (a manual copy, as shown) leaves every report failing closed with no tool to re-point the
rows, and nothing in `docs/CLINICAL_DEPLOYMENT.md` or `RPT01_D07_OBJECT_STORAGE_DESIGN.md` describes recovery for the pair (database + bucket), the order, or the version-id requirement. Whether S3 replication or
AWS Backup for S3 preserve version ids is **unverified here** (real S3 needed; listed above). A disaster-recovery procedure for the pair, and a decision on a re-pointing tool, are open items for the infrastructure owner and the product owner.

### 4.6 Documentation items this changes

- "Not tested: explicit grants are carried with `--create`": now tested, carried (section 4.2).
- "Cross-version restores were not tried": tried (section 5.3): a dump restores into a same-or-newer major; an older `pg_restore` refuses a newer archive.
- "No point-in-time recovery": true for the shipped stack; PITR itself verified on a separate scratch cluster.

## 5. Part B3: PostgreSQL compatibility and migration preflight

### 5.1 Versions actually run

| Version | Binary | Run |
|---|---|---|
| **15** | 15.20 (PGDG .deb, extracted) | yes |
| **16** | 16.15 (Ubuntu) | yes |
| **17** | 17.12 (PGDG .deb, extracted) | yes |

### 5.2 Migration chain through the real runner (`python -m clinical.migrate`, CLI subprocess), 23:24 UTC, final tree

Roles first by `python -m clinical.bootstrap` (all five) on 15 and 17 (16: roles already present). Per version, scratch databases:

| Scenario | 15.20 | 16.15 | 17.12 |
|---|---|---|---|
| fresh empty database: `--preflight` lists 1..23 pending; `--migrate` applies 1..23; `--verify` OK; `--migrate` again "(nothing pending)"; `--preflight` after "(none)"; `--status` | pass | pass | pass |
| upgrade from 11 with data (9 tables seeded: 3 organisations, 3 users, patients, orders, samples, consents, 3 reports, tests, test genes): `--preflight` "14 of 14 evaluated, none would block"; `--migrate` applies 12..23; `--verify` OK; row counts and per-table content digests unchanged (0013's added `test_genes.org_id` and 0022's added `users` columns excluded, as the repository's own helper does) | pass | pass | pass |
| upgrade from 13 / 17 / 21 with the same data | pass | pass | pass |

`5 passed` per version (`v3_compat_migration_chain.py.txt`). The seeding helpers are the repository's own (`_world` in the 0012/0013 tests); at 17 and 21 the same seed was used.

### 5.3 Repository test files run on each version

Command (per version, own cluster, `CLINICAL_TEST_DSN=.../agent_db`, `CLINICAL_TEST_DB_DISPOSABLE=1`, `CLINICAL_REQUIRE_DB=1`): `pytest -q` over the migration files (`test_w126m_*` x4, `test_rem_0012_0013_upgrade_and_recovery`, `test_stab_migrations_0014_0017`, `test_rem_data_preflight`, `test_dbp11_*`, `test_dbp32_*`, `test_callset_migration`, `test_w147/w149/w161/w167/w151`, `test_rem_migration_runner_lock_strategy`), the RLS/role/isolation files (`test_stab_data11_*`, `test_verify_data11_*`, `test_closure_data11_residual_risks`, `test_stab_data09_data11_as_the_roles`, `test_privilege_boundary`) and, run alone afterwards, the bootstrap group (`test_bootstrap_empty_database`, `test_rem_bootstrap_concurrency`, `test_rem_bootstrap_privilege_preflight`, `test_w153_*`, `test_ops_n12_*`).

| Version | Run 1 (23:07-23:23): migration + RLS + role files | Bootstrap group | Run 2 (23:25-23:30, tree quiet): all `verify_data11` + `stab_data11` + residual-risks + data09 + privilege_boundary |
|---|---|---|---|
| 16.15 | 967 passed, 1 failed | 50 passed | 636 passed, 1 failed |
| 15.20 | 963 passed, 5 failed | 50 passed | 636 passed, 1 failed |
| 17.12 | 967 passed, 1 failed | 50 passed | 636 passed, 1 failed |

Every failure is in the **new, untracked** `clinical/tests/test_verify_data11_*.py` files that another worker was writing while these ran, against a `clinical/schema.sql` and migrations `0022`/`0023` that changed during the runs (23:12 and 23:19; test files rewritten 23:22 and 23:27). The failure sets differ between runs and versions only
because of when each run started. The one that is stable across the quiet run on all three versions is
`test_verify_data11_tenant_matrix.py::TestTheLegacyRoleAfter0023::test_residual_characterisation_the_provisioning_role_can_insert_rows_for_any_existing_organisation` (the insert as the provisioning role is now refused by row-level security, `42501 new row violates row-level security policy for table "users"`, while the test still asserts `ok`; the file changed at 23:27, during the run). It fails identically on 15, 16 and 17, so it is not a version difference. I did not touch these files; the owner (DATA-11 verification) should rerun them on a quiet tree. At 23:06, before the 23:12 grants change, the same test file also showed `UPDATE patient_logins SET auth_verified_at = now()` succeeding as `clinical_web`; that no longer reproduces on the 23:2x tree, which is consistent with a fix in flight (not verified by me beyond the passing run).

No PostgreSQL-version-specific failure was found: nothing failed on 15 or 17 that did not also fail on 16 for the same stated reason, and the chain, preflight and upgrades are identical on all three. `test_closure_data11_residual_risks` (needs the server log) passed on all three with `CLINICAL_TEST_PG_LOG` set to each scratch server's log.

### 5.4 Cross-version dump and restore (new)

| Direction | Result |
|---|---|
| dump by `pg_dump` 16, `pg_restore` 17 into PG 17 (`--exit-on-error`) | exit 0, 301 patients and 640 audit rows, 124 policies, snapshot identical apart from the CHECK text |
| dump by `pg_dump` 16 (custom), `pg_restore` 15 into PG 15 | refused: `pg_restore: error: unsupported version (1.15) in file header` (loud) |
| plain SQL from `pg_dump` 16, `psql` 15 into PG 15 | worked (exit 0, 301 patients, 124 policies; not a supported direction, tried) |
| dump by `pg_dump` 17 (custom), `pg_restore` 16 | refused: `unsupported version (1.16) in file header` |
| database migrated on 15, dumped by `pg_dump` 15, restored by `pg_restore` 16 | exit 0, TEMPORARY step, `--verify` OK |

A database restored from the 22:54 source after the 23:12/23:19 edits to migration 0022/0023 reports `schema_migration_checksum_mismatch` ("migration 22 (database_authenticated_tenant_isolation) was applied from different bytes than the file now on disk; the file has been edited since it ran"). That is the runner's immutability guard doing its job on a scratch database built from the earlier file; it is not a PostgreSQL issue, but it tells the lead that **migrations 0022 and 0023 were edited after scratch databases had applied them today**.

## 6. Findings and open items for owners (nothing was changed in the product)

1. **Restore without verify can leave a database with no tenant isolation** (4.3): a plain SQL dump truncated at a statement boundary restores with exit 0. Keep `migrate --verify` mandatory after every restore; consider restoring to a scratch database and swapping. Owner: operations / DBA.
2. **No procedure for restoring database and bucket together; version ids are pinned** (4.5). A manual object copy fails every report closed with no remap tool. Owner: infrastructure + product owner. Needs a real replicated bucket to settle whether replication preserves version ids.
3. **`AWS_ENDPOINT_URL` redirects `S3ObjectStore`** although the module says it takes no endpoint override (3). Low; a start-up refusal would close it.
4. **`status` can read CONSISTENT for a forged-but-self-consistent linked run**, and its "Content binding: NOT VERIFIED" notice is stale now that export and record-artifacts bind (2.1). The binding checks exist elsewhere; this is wording and a possible small enhancement, not a hole in the export gate.
5. **Short PDF wraps the platform UUID in the middle of the identifier** when the flag is on (2.2). Clinical review item.
6. **`release_report` is not refused for a retracted report** (2.3); a notification row is written. By design per DATA-06; for policy owners to confirm.
7. Documentation to update: explicit grants carried by `--create`; cross-version restore behaviour; a DR section for the report store.
8. A new, untracked DATA-11 verification suite was failing on all three PostgreSQL versions during the runs because it and `schema.sql`/0022/0023 were changing; rerun it on a quiet tree.

## 7. Reproducing

All scripts are in `docs/review/verification_probes_v3/` (as `.txt`). Roughly: start a scratch PostgreSQL; export the environment in `BRIEF.md`; copy `v3_probe_rpt_chain.py.txt` to `geper/api/tests/v3_probe_rpt_chain.py` and run
`pytest -s geper/api/tests/v3_probe_rpt_chain.py` (add `V3_S3_ENDPOINT=http://127.0.0.1:<port> V3_LOCK_MODE=GOVERNANCE|COMPLIANCE AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing` and `env -u AWS_CA_BUNDLE` for the emulator, with a running `moto_server`);
run `v3_moto_contract_tests.py.txt` as a scratch pytest module; `v3_restore_scenarios.sh.txt`, `v3_restore_chain.py.txt` and `v3_pitr.sh.txt` for section 4 (they expect the dumps and a second cluster described there);
`v3_compat_migration_chain.py.txt` and `v3_run_pg_tests.sh.txt` for section 5. Remove the copied probe from `geper/api/tests` afterwards (it would otherwise be linted).

## 8. Backup, restore and PITR repeated on the 0024 schema under PostgreSQL 15, 16 and 17 (2026-11-30, closing package, worker C)

Everything in sections 4 and 5 was run on schemas older than 0024 and mostly on one PostgreSQL major. This section is the repeat on the **final schema (migrations 1 to 24)**, with the Docker stack of `docs/onboarding/COMPOSE_DEPLOYMENT_INSTRUCTIONS.md` as the source: engineering evidence on scratch data, not an assessment. Raw logs are kept by the engineer (not in the repository).

### 8.1 Logical backup, restore and cross-version restore (Docker, seeded stack)

Three seeded stacks (demo seed: 2 hospitals, 12 accounts; 45 tables, 261 rows, 132 policies, 44 tables with row-level security, 24 ledger rows) on `postgres:15` (15.20), `postgres:16` (16.15) and `postgres:17` (17.12) by digest; `pg_dump -Fc --create` by the source's own major (561,552 / 561,501 / 566,679 bytes); fresh target containers; the runbook sequence of `DISASTER_RECOVERY_RUNBOOK.md` step 2 to 4 (`python -m clinical.bootstrap`, `CREATE ROLE clinical_platform NOLOGIN;`, `pg_restore --create --exit-on-error -d postgres`, `python -m clinical.migrate --verify`).

| Archive | Target | `pg_restore` | `--verify` | Result |
|---|---|---|---|---|
| 15 | 15 | exit 0 | OK | counts, per-table MD5, policies, grants, ledger, functions, indexes, triggers, owners identical |
| 16 | 16 | exit 0 | OK | identical |
| 17 | 17 | exit 0 | OK | identical |
| 15 | 16 | exit 0 | OK | identical |
| 16 | 17 | exit 0 | OK | identical |
| 15 | 17 | exit 0 | OK | identical |
| 16 | 15 | **exit 1** `unsupported version (1.15) in file header`; nothing created | n/a | refused, loud |
| 17 | 16 | **exit 1** `unsupported version (1.16) in file header` | n/a | refused |
| 17 | 15 | **exit 1** `unsupported version (1.16) in file header` | n/a | refused |

The only snapshot differences, in every direction, are understood: the platform role (`LOGIN` with a password in the source, `NOLOGIN` after the restore), the database ACL (same entries, other order) and the text of 374 CHECK constraints (equal once parentheses and white space are removed). `clinical.maintenance verify-reports` printed `RESULT: CONSISTENT` after each restore.

### 8.2 Truncated and corrupted dumps; the `pg_restore` crash (exit 139)

* **Truncated** custom-format dumps (half, and the last 300 bytes missing): `pg_restore` exits 1 on 15.20, 16.15, 16.16 and 17.12 (client-side read, no server needed).
* **Corrupted** dumps: for each of the three archives 100 positions x two shapes (one byte inverted; 64 bytes inverted) = 600 corrupted files, each read by `pg_restore -f /dev/null` of 15.20, 16.15, 16.16 and 17.12 (an older `pg_restore` refuses a newer archive before reading it):

| Archive | `pg_restore` | files | exit 0 (accepted) | exit 1 (refused) | **exit 139 (SIGSEGV)** |
|---|---|---|---|---|---|
| 15 | 15.20 | 200 | 126 | 59 | **15** |
| 15 | 16.15 / 16.16 / 17.12 | 200 each | 130 / 124 / 124 | 55 / 61 / 61 | **15** each (the same 15 files) |
| 16 | 16.15 / 16.16 / 17.12 | 200 each | 130 / 128 / 128 | 62 / 64 / 64 | **8** each (the same 8 files) |
| 17 | 17.12 | 200 | 129 | 62 | **9** |

  The **crash is deterministic, version-independent and happens while reading the archive's table of contents**: the same corrupted files crash every compatible `pg_restore`, and `pg_restore -l` (list only, no database) crashes too (`Segmentation fault`, exit 139). Restoring such a file into a database (`pg_restore -d ... --exit-on-error`, PostgreSQL 16.15) also exits 139 with **no table restored** and `migrate --verify` answers `schema_not_initialised`. **Classification: a robustness defect of PostgreSQL's `pg_restore` on malformed input (a client crash, not a GEPER defect and not a server crash); it is present in the latest minor of each major as pulled on 2026-11-29 (15.20, 16.16, 17.12); whether it has been reported or fixed upstream was not looked up.** The engineering response is procedural: **any non-zero exit of `pg_restore`, 139 included, means the restore FAILED** (added to `DISASTER_RECOVERY_RUNBOOK.md` step 3 and `docs/CLINICAL_DEPLOYMENT.md`).
* **Corruption that the read accepts is not necessarily harmless**: of 60 corrupted PG16 archives that the client-side read accepted with exit 0, restoring each into a database with `--exit-on-error` was refused for 44 (41 of them `invalid byte sequence for encoding "UTF8"`, one `relation already exists`) and gave a database equal to the source for 16 (the flipped byte fell where it changes nothing the snapshot compares; the snapshot excluded the roles, database ACL and CHECK-text sections); **none produced a database that differed from the source and was accepted**. That is a sample, not a proof: a corrupted dump can restore silently if the damage lands in text that is still valid SQL, so `python -m clinical.migrate --verify` and a row-count comparison with the source are mandatory after every restore (the runbook's step 4).

### 8.3 Physical base backup and point-in-time recovery on 15, 16 and 17

`wal_level=replica`, `archive_mode=on`, `track_commit_timestamp=on`; the seeded 0024 database restored into each scratch cluster (the procedure of section 4.4, re-run by a copy of the engineering script parametrised by major; Ubuntu/PGDG binaries 15.20, 16.15, 17.12; ports 54510 to 54515); `pg_basebackup -Fp -X stream -c fast`, 100 + 100 single-row commits, a destructive `DELETE`, recovery to a target time.

| | PG 15.20 | PG 16.15 | PG 17.12 |
|---|---|---|---|
| `pg_basebackup` | 4.58 s, 51 MB | 3.66 s, 50 MB | 3.95 s, 51 MB |
| `pg_verifybackup` | OK | OK | OK |
| WAL archive | 4 segments, 49 MB, failed 0 | same | same |
| `migrate --verify` on the primary | exit 0 | exit 0 | exit 0 |
| recovery 1, target T: rows | 100 A (incl. the 50 later deleted), 0 B | same | same |
| clinical tables vs the pre-workload snapshot | identical (only the scratch table `v3_marks` differs, as it must) | same | same |
| recovery 2, target inside batch B | 36 B rows, every survivor committed before the target, the 50 deleted rows present | same | same |
| `migrate --verify` on the recovered database | `verdict : OK`, exit 0 | same | same |
| roles in the recovered cluster | all six `clinical_*` roles (a physical backup carries them) | same | same |
| negative control (empty archive) | `FATAL: recovery ended before configured recovery target was reached`, no start | same | same |

### 8.4 The repository's DR drill and emulated-S3 suites on each major

`scripts/dr_drill.py --reports 200 --newer 20` on a scratch cluster of each major with a loopback `moto` 5.2.6 (EMULATED, not real S3), after the seed of `clinical/tests/w6_dr_checks.py`; plus `clinical/tests/w6_emulated_s3_checks.py` and `w6_dr_checks.py` in process: **91 passed on 15.20, 91 on 16.15 (reference), 91 on 17.12**. Drill: dump 608,108 / 608,163 / 613,256 bytes; `migrate --verify` OK; verify of the restored database against the original bucket 600 objects OK with 60 orphans classified `report_unknown_to_restored_database` (the 20 reports written after the backup); verify against a bucket copy (new version ids) fails closed (exit 1); remap plan 200 reports, 0 skipped; audited apply 200 rows `dr_final_artifact_version_remap`; verify after remap 600 OK; RTO of the logical path 6.67 / 6.60 / 6.29 s, with copy and remap 30.07 / 28.58 / 27.92 s (15 / 16 / 17).

### 8.5 Not covered by this repeat

A physical standby or a managed service's snapshot; real S3 or KMS; a production-sized database (all figures are for 261 rows); pgBackRest or Barman; restoring into a major older than the dump's (not supported by `pg_restore`).
