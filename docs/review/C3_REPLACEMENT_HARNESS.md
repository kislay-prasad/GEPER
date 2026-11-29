# C3 replacement harness: the platform-identity successor of the protected full-engine tests (B1)

**Prepared by:** worker W10 (verify2 mission), 2026-11-29. **Authority:** the founder's decision on B1 ("B1 APPROVED: Proceed with Option 1a + Option 3b", five points, quoted in section 1). **Scope:** the development environment only. Nothing here is a clinical statement, a clinical approval or a CI result: the one CI-shaped fact below was measured **locally** and GitHub has not run any of it.

> **2026-11-29 (WP11) cross-reference:** the CI treatment of the 18 protected ids is now decided and implemented (explicit-id `--deselect` in the `geper-tests` job, tests preserved, tracking OPEN): `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md`; see the update note at the end of section 8. "Not deselected" below describes the state when this document was written.

## 0. The honest summary (read this first)

* The RPT-10 sample-identity gate (`signoff.structural_completeness_problems`, `_require_structurally_complete`, and their one call in `approve`) is **exactly as it was**. It was not edited, bypassed, relaxed, parameterised or made conditional. A new test file proves that for hostile arguments, environment variables and document values, and pins the gate's shape (section 6).
* The eight protected C3 files are **byte-identical** (SHA-256 checked before and after: `sha256sum -c` of the baseline file reports OK for all eight; a test now pins the hashes, section 6).
* The protected tests are **still in the tree, still run, and still fail the same way**: without `torch` (this repository's shared test environment) **1 failed + 17 errors** (the 18 baseline ids); with real `torch` and the model stack installed, **the same 17 ids error, each with `SignoffError: ... (sample_identity_missing)`**, and the other 32 of the file's 49 tests pass. **They are not retired, hidden, deselected or skipped by this work.** Section 8 states the founder decision this leaves open and the exact list of 18 ids.
* The replacement harness runs the **same replayed full-engine path** with a VCF that carries a valid platform-controlled sample identity, signs through the **production `approve`** (the same call as the protected driver), and all 18 protected ids have a replacement of the same name. With real `torch`: **35 replacement tests pass** (section 7). Without `torch` they error loudly at set-up with the driver's `ModuleNotFoundError: No module named 'torch'` (honest local error, not a skip).
* **One protected assertion could not be ported unchanged, and it was hidden until now.** `test_sign_off_content_hash_and_determinism` pins `content_hash_version_of(doc) == 2`; every new approval has written version **3** since RPT-20. The protected test has never been able to reach that line (it stops at the sign-off), so even a relaxed gate would not have turned it green. The replacement asserts 3, with a comment saying so (section 4, difference D1). Nothing else was weakened.

## 1. The decision, and what was done for each point

| # | Founder's words | Done |
|---|---|---|
| 1 | "Keep the RPT-10 sample-identity gate completely unchanged. No bypass or relaxation for unlinked sites-only VCF runs." | `geper/review/signoff.py` was not touched by this work. `geper/tests/test_b1_rpt10_platform_identity_regression.py` pins the gate (signature, one unconditional check, call order in `approve`, a normalised-source hash) and proves no argument, environment variable or document value avoids it. A real-engine sites-only run through the replacement driver is **refused** (`TestAnUnlinkedSitesOnlyRunIsStillRefusedByTheRealEngine`). |
| 2 | "Preserve all eight protected C3 files byte-identically." | Verified (section 0). No protected file was opened for writing; the replacement imports `c3_grch37_replay` and reads the capture fixtures, nothing is copied back. |
| 3 | "Create a new, non-protected test harness that supplies a valid platform-controlled sample identity and exercises the full engine through the normal sign-off process." | `geper/tests/c3_platform_identity_driver.py` and `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py` (section 2; why the second sits in `api/tests`). |
| 4 | "Add regression tests covering both linked and unlinked VCF cases. Unlinked runs must be rejected for clinical sign-off." | `geper/tests/test_b1_rpt10_platform_identity_regression.py` (43 tests, no `torch`, no database), plus the engine-level refusal above. Cases (i) to (vi) of the brief are tests 1 to 6; the structure tests are 7. |
| 5 | "Do not silently retire or hide the existing protected tests. Document how the replacement harness covers their intended functionality and report any remaining baseline failures honestly." | This document, section 4 (coverage, id by id) and section 8 (baseline). |

## 2. What was added (all new, none protected)

| File | Role |
|---|---|
| `geper/tests/c3_platform_identity_driver.py` | The subprocess driver. Three blocks are the protected driver's text **character for character** (the replay set-up with every disclosed deviation, the engine construction and run, the status report); a structural test compares them with the protected file. The differences: it takes `--sample-id <uuid>` and writes the VCF with `FORMAT` and exactly one sample column equal to that UUID (`GT 0/1` on each of the four records); with `--sites-only` it writes the protected driver's 8-column VCF and records what the production `approve` does with it. |
| `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py` | The replacement tests (35): 18 ported (assertions verbatim, `self.assert*` and `subTest` included), 6 about the platform identity itself, 4 about the real-engine refusal of a sites-only run, 7 about staying in step with the protected files. |
| `geper/tests/test_b1_rpt10_platform_identity_regression.py` | The regression tests (43). |
| `geper/tests/test_b1_rpt10_gate_characterisation.py` | **Unchanged** (the 14 characterisation tests of the decision package). |

**Why the replacement tests sit in `api/tests` and not next to the protected file in `tests/`.** Issuing a platform sample needs the real clinical `DataAccess` with staff sessions, and this repository's convention is that the production policies those calls pass through (AUTH-15 mandatory MFA, AUTH-14 password policy, D-09 key custody, DATA-11 tenant mode) are pinned off only in the two suite conftests, each with its own `MonkeyPatch`, and structural tests prove the pins live nowhere else (`test_the_suite_pins_live_only_in_the_two_conftests`, `test_the_pins_live_only_in_the_two_conftests_each_with_its_own_monkeypatch`, `test_the_key_directory_pin_lives_only_in_the_conftests_and_the_signing_tests`). `geper/api/tests/conftest.py` carries those pins, the disposable-database guard (`CLINICAL_TEST_DSN`, `CLINICAL_TEST_DB_DISPOSABLE`, `CLINICAL_REQUIRE_DB`) and the per-test signing-key directory that the driver subprocess inherits. Putting the module there needed **no new pin and no change to any conftest**. The driver, which has no such need, sits next to the protected driver in `geper/tests/`.

## 3. How the replacement works (the same path, one input difference)

```
scratch PostgreSQL (CLINICAL_TEST_DSN, disposable)
  -> real DataAccess: organisation -> staff (Administrator, Orderer, Lab technician) -> test -> patient -> consent
     -> order -> place_order -> receive_sample  (returns uuid.uuid4(): THE platform sample UUID)  -> record_qc passed
     -> get_sample reads it back
  -> driver subprocess: --sample-id <that UUID>
       VCF:  ##FORMAT=<ID=GT,...>  #CHROM POS ID REF ALT QUAL FILTER INFO FORMAT <UUID>   (exactly one sample column, D-02)
       the same replayed engine (GeperPipeline, GRCh37 or GRCh38 control, offline flags, ai_only, recorded HTTP only)
       -> geper_results.json: vcf_samples == [<UUID>], run_complete true
       -> production signoff.approve(outdir, "Dr. Validation Reviewer", "REG-VALIDATION-0", "Validation Laboratory")   (unlinked, typed identity: the protected driver's call)
       -> ReportGenerator render, export_lims JSON and CSV   (as the protected driver)
  -> the test process: DataAccess.validate_vcf_sample_column(<the VCF>, <the sample>) == "sample_column_ok"  (the clinical service's own D-02 check)
                      manifest_signing.verify_manifest_file(run) with the key directory the subprocess inherited
```

* **Signing key.** The per-test key directory of `api/tests/conftest.py` (an Ed25519 key outside the run directory, set through the process environment, which the harness passes on exactly as the protected harness does; `GEPER_*` variables are stripped from the driver, the key-directory variable is not named `GEPER_*`) is what the driver's `approve` signs with. The harness verifies the resulting manifest in the test process right after the run, and checks the key directory is outside the run directory (`TestThePlatformIdentityOfTheSignedRun::test_the_signing_key_directory_works_for_the_drivers_subprocess`).
* **One engine run per build per module** (cached, as in the protected module), so the 35 tests cost five short engine runs (GRCh37, GRCh37 with the UID shortcut bypassed, GRCh38 control, the missing-esearch abort, the sites-only refusal); measured 87 s for the module.
* **What the sample column changes in the results document** (a diff of two real runs, GRCh37, differing only in the VCF): `vcf_samples` (`[]` against `[<UUID>]`); per variant a `variant_allele_fractions` entry keyed by the UUID (`status: not_run`, because the record's FORMAT declares neither AD nor AF); the sign-off's own fields; and a temp-directory path. **Nothing in any rule result, anchor, classification or HGVS differs.** The reports now print the UUID as the Sample ID (full PDF, short PDF, LIMS JSON `run.sample_id`, LIMS CSV `sample_id`); the Markdown files do not print it.

## 4. Coverage: every protected test id

### 4.1 The 18 baseline ids (the ones that fail or error today), and their replacements

Replacement ids are in `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py`; class names are the protected ones with `PlatformIdentity` added, method names are identical (a test, `test_every_protected_driver_test_has_a_replacement_of_the_same_name`, enforces the pairing and the count of 18).

| # | Protected id (`geper/tests/test_c3_grch37_full_engine.py::`) | What it checks | Replacement (`...platform_identity.py::`) | Difference |
|---|---|---|---|---|
| 1 | `TestGrch37FullEngine::test_the_run_completed_on_recorded_data_only` | the GRCh37 run used recorded data only (nothing unrecorded, no network escape, no proxy, no disk cache; allowed hosts; nothing derived) | `TestPlatformIdentityGrch37FullEngine::test_the_run_completed_on_recorded_data_only` | verbatim |
| 2 | `TestGrch37FullEngine::test_document_level_facts` | assembly GRCh37, 4 variants, `hgvs_g` on `NC_000017.10`, the transcript (ENST00000471181, strand -1, 1884 aa, `ensembl_api`), the codon-24 match set (9 matches, schema 2), exactly the variant's own ClinVar record `variant_match`, LIMS findings and genomic HGVS | `...Grch37FullEngine::test_document_level_facts` | verbatim |
| 3 | `TestGrch37FullEngine::test_ps1_pm5_status_anchors_and_explicit_own_record_exclusion` | PS1/PM5 status and anchors per variant; the own record excluded with reason `own_record_confirmed_by_variant_level_lookup`; never a PM5 anchor | `...Grch37FullEngine::test_ps1_pm5_status_anchors_and_explicit_own_record_exclusion` | verbatim |
| 4 | `TestGrch37FullEngine::test_the_own_record_is_not_independent_evidence_in_the_structured_result` | the own record is in no supporting or conflicting evidence line | same name under `...Grch37FullEngine` | verbatim |
| 5 | `TestGrch37FullEngine::test_the_reviewed_markdown_never_presents_the_own_record_as_an_anchor` | the signed document's Markdown render | same name | verbatim |
| 6 | `TestGrch37FullEngine::test_the_production_geper_report_md_never_presents_the_own_record_as_an_anchor` | `geper_report.md` as the production run wrote it, and its PS1/PM5 rows equal the reviewed render's | same name | verbatim |
| 7 | `TestGrch37FullEngine::test_pdfs_never_present_the_own_record_as_an_anchor` | full and short PDF text | same name | verbatim (the short PDF now also contains the Sample ID; the assertions on anchors and positions are unaffected) |
| 8 | `TestGrch37FullEngine::test_lims_json_and_csv` | LIMS CSV header is the pinned one, the triggered criteria per finding, no own record in evidence, reference assembly, genomic HGVS | same name | verbatim |
| 9 | `TestGrch37FullEngine::test_the_exclusion_reason_is_recorded_in_the_json_document` | each own-record exclusion and its reason in the signed JSON | same name | verbatim |
| 10 | `TestGrch37FullEngine::test_sign_off_content_hash_and_determinism` | reviewed status, content-hash **version**, `verify_content_hash`, `compute_content_hash`, determinism, tamper detection on the V3 PS1 anchor | same name | **D1**: the version asserted is **3** (the protected test says 2). Everything else verbatim |
| 11 | `TestGrch37FullEngine::test_hgvs_c_is_reported_on_the_ensembl_transcript_not_on_nm_007294` | exact `hgvs_c` per variant on ENST00000471181 (transcript-scope finding, characterised) | same name | verbatim |
| 12 | `TestGrch37FullEngineCoordinateIdentityPath::test_the_run_completed_on_recorded_data_only` | the `--bypass-own-uid-shortcut` run is isolated; nothing derived | `TestPlatformIdentityGrch37FullEngineCoordinateIdentityPath::...` | verbatim |
| 13 | `TestGrch37FullEngineCoordinateIdentityPath::test_the_own_record_is_excluded_on_its_grch37_coordinates` | with the UID shortcut off, the own record is recognised by its GRCh37 coordinates (`own_record_same_position_and_alleles`) | same name | verbatim |
| 14 | `TestGrch37FullEngineCoordinateIdentityPath::test_ps1_pm5_outcomes_equal_the_predictions_and_the_default_run` | same PS1/PM5 outcomes and ACMG classification as the default run | same name | verbatim |
| 15 | `TestGrch38Control::test_the_control_completed_and_used_only_the_declared_sources` | GRCh38 control: only the declared derived/frozen sources | `TestPlatformIdentityGrch38Control::...` | verbatim |
| 16 | `TestGrch38Control::test_same_ps1_pm5_outcomes_as_grch37_and_as_the_predictions` | GRCh38 control gives the same PS1/PM5 outcomes and classification as GRCh37 and the predictions | same name | verbatim |
| 17 | `TestGrch38Control::test_reports_do_not_present_the_own_record_as_an_anchor_in_grch38_either` | the same anchor counts in Markdown, PDF, LIMS CSV header, and the content hash verifies | same name | verbatim |
| 18 | `TestAnUnrecordedRequestStopsTheRealEngine::test_removing_one_recorded_clinvar_search_aborts_the_run_and_names_the_request` | a capture with one esearch removed aborts the real engine with `UnrecordedRequest` naming it | `TestAnUnrecordedRequestStopsTheRealEnginePlatformIdentity::...` | verbatim. (This protected id passes with real `torch` and fails without it: it never reaches the sign-off, so B1 is not its cause.) |

**Assertions that cannot hold with a sample column:** none. Every assertion of the 17 sign-off-dependent tests holds with the platform sample column, and 16 of them were ported unchanged; the 17th has the one difference D1.

### 4.2 Differences, stated precisely

* **D1: content-hash version 2 -> 3.** `report/models.py` has `CONTENT_HASH_VERSION = 3` (RPT-20: the first version that binds the printed patient block), `SUPPORTED_CONTENT_HASH_VERSIONS = (1, 2, 3)`, and `approve` writes the current version. The protected test pins 2. It was written before RPT-20 and has not been able to reach that line since (the run stops at the gate), so the stale pin was invisible. This is a latent failure of the protected file that **would remain even if B1 were resolved by any route that let it sign**. It is reported here, not fixed there (the file is protected).
* **D2: the VCF has a sample column and a `GT` of `0/1` on each record.** That is the point of the replacement. The results differ only as listed in section 3.
* **D3: the DAO set-up.** The run needs a real database (the protected run does not). Locally the tests need the scratch PostgreSQL; in CI the geper job already has one (`CLINICAL_TEST_DSN`, `CLINICAL_REQUIRE_DB=1`: a missing database is a failure there, not a skip).

### 4.3 The other 31 protected tests (they pass today and need no replacement)

These do not run the sign-off, so B1 does not touch them, and they stay as they are: `TestCaptureFixtureIntegrity` (4, fixture hashes and provenance), `TestReplayLayerStrictness` (14, the replay layer refuses anything unrecorded), `TestOfflineChecksOnRecordedData` (8, offline checks on the recorded data), `TestGrch37RecordIdentityOnRecordedRecords` (5, `identify_record` on the real records). With real `torch` all 31 pass, as does the abort test (id 18); without it, 31 pass and the abort test fails (the driver cannot import `torch`). The replacement harness reuses the same replay module and the same capture fixtures, by import and read only.

### 4.4 New coverage the protected tests cannot give (sample identity)

| Replacement test | What it checks |
|---|---|
| `TestThePlatformIdentityOfTheSignedRun::test_the_sample_uuid_was_issued_by_the_real_clinical_data_access_layer` | canonical lower-case UUID version 4, found by `DataAccess.get_sample`, QC passed |
| `...::test_the_input_vcf_is_in_the_d02_shape_the_clinical_service_enforces` | one sample column, `FORMAT`, ten fields per record, and the clinical service's own `validate_vcf_sample_column(vcf, sample)` returns `sample_column_ok` |
| `...::test_the_signed_document_names_the_sample_identity` | `vcf_samples == [<uuid>]`, complete, `reviewed`, the gate finds no problem |
| `...::test_the_reports_and_the_lims_export_carry_the_sample_identity` | both PDFs, LIMS JSON `run.sample_id`, LIMS CSV `sample_id` |
| `...::test_the_signing_key_directory_works_for_the_drivers_subprocess` | the manifest verifies against the key directory the subprocess inherited (outside the run directory, status active, no warnings), content hash agrees, the manifest, both PDFs and the JSON agree |
| `...::test_the_run_is_unlinked_and_was_signed_through_the_normal_process` | no `clinical_link.json`, the production `approve` signed, an audit log exists |
| `TestAnUnlinkedSitesOnlyRunIsStillRefusedByTheRealEngine` (4 tests) | the protected harness's own VCF through the same real engine and the production `approve`: complete run, `vcf_samples == []`, the gate's **only** problem is `sample_identity_missing`, refused with the exact message, the run directory byte-identical across the refusal (no manifest, no LIMS, `review_status` still `draft`), the VCF equals the protected driver's, and PS1/PM5 results are the same as in the signed run |
| `TestTheReplacementDriverStaysInStepWithTheProtectedDriver` (7 tests) | the three shared blocks equal the protected driver's text (and the comparer detects drift); the sign-off call is the protected driver's call and the only `signoff` function used, with no patch the protected driver lacks; the protected driver still writes the sites-only VCF; `QUERIES`, `BY_COORD`, the flags and the allowed hosts equal the protected module's; the one-to-one pairing of the 18 ids; the eight protected files' SHA-256 |

## 5. The regression tests (part 4 of the brief): `geper/tests/test_b1_rpt10_platform_identity_regression.py`

Run with no `torch`, no database and no network, through the real `VCFParser`, the real `JSONResultBuilder` (zero-variant case), the real `approve`.

| Test | Pins |
|---|---|
| `test_1_...` | **(i)** an unlinked sites-only run is rejected (`sample_identity_missing`, "not a complete engine result", "Nothing has been changed"), the directory byte-identical, same file names, `review_status` still `draft` |
| `test_2_...` | **(ii)** an unlinked run with a platform sample column is signable; the signed document carries `vcf_samples == [<uuid>]`; the manifest, PDFs and JSON agree |
| `test_3_...` | **(iii)** a linked run without a sample identity is refused before any clinical contact (the stand-in service is never reached) |
| `test_4_...` | **(iv)** a linked run with the platform identity proceeds to the clinical-service step (the stand-in records first contact) |
| `test_5_...`, `test_5b_...` | **(v)** the complete zero-variant run, as today: signed with a sample column, refused for the identity alone without one |
| `test_6_...` (7 cases) | **(vi)** a sample column that is not the platform UUID, **characterised, not changed** (below) |
| `test_7_...` (30 tests) | the gate cannot be avoided: no extra parameter on `approve` or on the gate functions (read from the live signature and from the source); the sample check is one unconditional top-level statement with this exact condition; the code `sample_identity_missing` is decided in one place; `approve` calls the gate as a plain top-level statement after the model-hash check and before the patient-meta read, the signing preflight, the clinical branch and the publication; one caller per gate function; 18 plausible bypass variables and every variable the sign-off modules read, each with 13 hostile values (at least 150 attempts), unlinked sites-only still refused with nothing written; every `approve` parameter and six invented ones; 20 hostile `vcf_samples` values and 10 decoy keys, unlinked and linked; the other structural codes untouched; a hash of the normalised gate body |

**What today's behaviour is for a sample column that is not a platform UUID (case vi).** The sign-off gate asks only that `vcf_samples` be a non-empty list of non-blank strings; it does not compare the name with any platform UUID. So an unlinked run with `PATIENT01`, a different UUID, the platform UUID in capitals or padded with spaces, or **two** sample columns is **signable**, and the document keeps the column(s) verbatim; a linked run with any of these passes the gate and reaches the clinical service. A blank or empty name is refused (`sample_identity_missing`) like no column. The "exactly one column equal to the platform UUID" rule is the clinical service's D-02 check at submission (`DataAccess.validate_vcf_sample_column`): for the same files it returns `vcf_sample_mismatch` (a name, a different UUID, a blank or empty name), `vcf_multi_sample` (two columns) and `sample_column_ok` (capitals, padded: compared as UUIDs). Whether the sign-off tool itself should ever compare the two is **not decided here**; the characterisation makes any later decision visible. (An unlinked run has no platform sample to compare with; a linked run's link carries one. This is a founder/Clinical question, noted, not acted on.)

**Negative controls (run in memory, the gate file never edited).** A scratch plugin weakened the gate while the regression file ran: dropping the code from the gate's result: 30 failed; making `_require_structurally_complete` a no-op: 28 failed; an environment-variable bypass (`GEPER_ALLOW_NO_SAMPLE=1`): the environment test failed (and only it); and four source-level mutations (a conditional call in `approve`, a relaxed condition, a `linked=` switch, an environment read in the gate) each failed the structure tests that name them. The replacement harness: two altered expectations in a temporary copy of the module (V3's PS1 status, V1's HGVS) failed 3 of the 3 tests that read them; the drift comparer's own negative control is a test.

## 6. Commands (exact)

Environment facts for the commands: the geper job's convention (`geper/pytest.ini`, `GEPER_DEV_INSECURE=1`, `PYTHONPATH` the repository root). Replace `$PY` with the interpreter.

```bash
cd geper
export PYTHONPATH=<repo-root> GEPER_DEV_INSECURE=1

# (a) the PROTECTED harness (read-only; unchanged): 49 tests
$PY -m pytest -c pytest.ini tests/test_c3_grch37_full_engine.py -p no:cacheprovider -q --no-header -rfE
#     without torch: 1 failed, 17 errors (the 18 baseline ids), 31 passed
#     with real torch: 32 passed, 17 errors, every one SignoffError ... (sample_identity_missing)

# (b) the REPLACEMENT harness (needs real torch and the scratch PostgreSQL, disposable)
export CLINICAL_TEST_DSN=postgresql://<user>:<password>@127.0.0.1:<port>/<db> CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1
export GEPER_REQUIRE_REAL_HEAVY_DEPS=1          # the session refuses to start on the fake torch/transformers stubs (as in CI)
$PY -m pytest -c pytest.ini api/tests/test_c3_grch37_full_engine_platform_identity.py -p no:cacheprovider -q --no-header -rfE
#     with real torch: 35 passed (about 90 s); without torch: 7 pass (the no-engine tests), 27 error and 1 fails with the driver's torch import error

# (c) the REGRESSION tests (shared environment, no torch, no database) and the 14 characterisation tests
$PY -m pytest -c pytest.ini tests/test_b1_rpt10_platform_identity_regression.py tests/test_b1_rpt10_gate_characterisation.py -p no:cacheprovider -q --no-header
#     57 passed
```

CI: the geper job's `python -m pytest -c pytest.ini tests/ api/tests/ ../bridge/tests -v -rs` collects all three files above with its database service and real CPU torch; nothing in the workflow was changed.

### 6.1 The real-dependency run (how the "with real torch" numbers were obtained)

* Environment: a temporary virtual environment, `python3.12` (3.12.3), `pip 24.0`, outside the repository; **removed when finished** (section 9).
* Install, exactly the hash-pinned lock the processing image uses (every file verified by SHA-256; no dependency resolution):
  `pip install --require-hashes --no-deps --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple -r geper/requirements-model-stack.lock` (122 packages; torch `2.7.1+cpu`, transformers `4.56.2`, tensorflow `2.21.0`, numpy `2.5.5`, pytest `9.2.0`, psycopg `3.3.5`, pypdf `7.2.0`, cryptography `50.0.2`). It succeeded at the first attempt. The venv was 3.4 GB. `bcrypt` is not needed (the harness uses the plain test hasher that `api/tests/test_signoff_clinical_link.py` uses; the CI job installs `bcrypt` for a different test).
* Run: the commands above with that interpreter, from `geper/`, `GEPER_REQUIRE_REAL_HEAVY_DEPS=1`, the scratch PostgreSQL at `127.0.0.1:54362`. Evidence logs: the engineering scratch area `verify2/W10_evidence/` (`protected_with_torch_run.txt`, `replacement_with_torch_run.txt`).
* Results: protected file **32 passed, 17 errors, 107 subtests passed in 66 s** (`SignoffError: This run cannot be signed off: it is not a complete engine result (sample_identity_missing)` x17; no other failure); replacement module + regression + characterisation **92 passed, 90 subtests passed in 89 s** (35 + 43 + 14).

## 7. What is and is not shown

| Claim | Evidence | Status |
|---|---|---|
| The gate is unchanged and cannot be avoided for an unlinked sites-only run | `geper/review/signoff.py` untouched by this work; 43 regression tests; negative controls | FIXED AND VERIFIED (a test of today's text; there is no earlier committed version to diff: the gate itself is part of the uncommitted closure work) |
| The replacement covers the 18 protected ids | pairing test; 35 replacement tests pass with real torch | FIXED AND VERIFIED (locally, with real dependencies) |
| The replacement runs on CI | the geper job has a database and CPU torch; **no GitHub run has happened** | FIXED, NOT VERIFIED: the first push is the verification (same caveat as every job) |
| The protected tests are not retired | untouched, still collected, still failing as baseline | as stated in section 8 |

## 8. The protected tests remain, and what that means for CI (a FOUNDER decision, not made here)

**Baseline, unchanged by this work, measured:**

| Environment | Result of `tests/test_c3_grch37_full_engine.py` |
|---|---|
| shared environment, no `torch` | 31 passed, **1 failed + 17 errors** (the 18 baseline ids; cause: the driver subprocess cannot import `torch`) |
| real `torch` and the model stack | 32 passed, **17 errors** (cause: `SignoffError ... (sample_identity_missing)`; the abort test passes) |

So the `geper/ pytest` job stays **RED** on exactly these ids in the real CI environment (17 errors) until the founder decides how to treat them.

> **Update 2026-11-29 (WP11): the founder confirmed option 2 in a stricter form.** All 18 protected tests are preserved (byte-identical, runnable locally, not retired) and are excluded from the `geper-tests` CI job by **explicit test-id `--deselect` only** (no `-k`, no `--ignore`, no marker), with tracking: `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` (status OPEN, owner the founder, resolution conditions, commands), `geper/tests/c3_ci_deselected_ids.txt`, and the guard `geper/tests/test_c3_ci_exclusion_guard.py`. The sentences of this document that say the protected tests are not deselected describe the state when it was written; the replacement harness described here is the CI coverage of the same behaviour, and the exclusion is not a validation of the protected behaviour. Options the founder has (none was taken; nothing in the workflow, the protected files or the test tree was changed for any of them):

1. **keep red** (the honest state: the protected harness cannot sign by design);
2. a documented, id-listed **deselect** in the geper job (`--deselect` for each id below, with a comment citing this decision);
3. **retire** the protected tests in favour of the replacement (a later, explicit act; the replacement covers every id, section 4);
4. any other treatment the founder states.

**The exact list of the 18 protected ids** (to deselect or retire; the 17 that error with real torch are 1 to 17, id 18 fails only without torch):

```
 1  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_document_level_facts
 2  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_hgvs_c_is_reported_on_the_ensembl_transcript_not_on_nm_007294
 3  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_lims_json_and_csv
 4  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_pdfs_never_present_the_own_record_as_an_anchor
 5  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_ps1_pm5_status_anchors_and_explicit_own_record_exclusion
 6  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_sign_off_content_hash_and_determinism
 7  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_exclusion_reason_is_recorded_in_the_json_document
 8  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_own_record_is_not_independent_evidence_in_the_structured_result
 9  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_production_geper_report_md_never_presents_the_own_record_as_an_anchor
10  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_reviewed_markdown_never_presents_the_own_record_as_an_anchor
11  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_run_completed_on_recorded_data_only
12  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_ps1_pm5_outcomes_equal_the_predictions_and_the_default_run
13  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_own_record_is_excluded_on_its_grch37_coordinates
14  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_run_completed_on_recorded_data_only
15  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_reports_do_not_present_the_own_record_as_an_anchor_in_grch38_either
16  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_same_ps1_pm5_outcomes_as_grch37_and_as_the_predictions
17  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_the_control_completed_and_used_only_the_declared_sources
18  geper/tests/test_c3_grch37_full_engine.py::TestAnUnrecordedRequestStopsTheRealEngine::test_removing_one_recorded_clinvar_search_aborts_the_run_and_names_the_request
```

Note for that decision: if the founder chose to make the protected tests sign (any route that is not this one), item 6 would still fail on the stale `content_hash_version == 2` pin (difference D1), so "relax the gate" would not have turned the job green on its own.

## 9. Housekeeping and limits

* Temporary venv `/tmp/w10_venv`, its pip cache `/tmp/w10_pipcache` and the scratch run directories were deleted when finished; at least 10 GB stayed free throughout (lowest observed free space about 20 GB).
* No git staging, commit, push, stash or reset; no CI trigger; no migration touched; scratch PostgreSQL port 54362 only; no real patient data (the patient created for the sample is synthetic and the database is disposable).
* The replacement driver duplicates the protected driver's three shared blocks (it cannot import a script that acts at import time); the drift test makes that duplication safe against silent divergence, in both directions.
* Not covered: the unhinted GRCh37 gene-overlap path, AI-model evidence and every other limit the protected module's docstring lists apply unchanged to the replacement. These are software-behaviour checks on recorded real data, not clinical validation, and they are not an approval of anything.
