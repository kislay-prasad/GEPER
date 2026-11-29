# B1: the RPT-10 completeness gate versus the protected C3 driver: DECISION PACKAGE

**Prepared by:** worker W2 (verify2 mission). **Nature:** decision-independent preparation only. **Nothing here changes the gate, the protected C3 files or any behaviour.** Nothing in this document is an approval, a clinical statement or a founder decision.

## 0. The one thing the founder must state

The instruction for B1 was "apply Option A as previously recorded". **An "Option A" for this question could not be found** in the master register (114 entries), `GEPER_DECISION_RECONCILIATION.md` (sections 1 to 17), `GEPER_DECISION_SHEET.md`, the closure and verification reports, `APPROVAL_TRACKER.md` (row F-17 says the same), or the conversation record available to the engineering workers. The register's only "Option A" decisions are other questions (DATA-11 application cutover; RPT-13; RPT-22). Nobody may invent its meaning, and this package does not.

**To unblock B1 the founder needs to state, in their own words, which of the four things below is wanted** (or another):

1. keep the gate exactly as built and accept that the protected C3 harness cannot sign (it then stops being a green CI job unless it is changed or retired);
2. relax or specialise the gate for runs with no sample column, and say precisely how (section 5, OPT-2a or OPT-2b);
3. authorise a change to the protected driver, or retirement of the protected harness in favour of a non-protected successor (OPT-3);
4. add a separate, clearly non-clinical validation artefact that is produced outside the sign-off tool (OPT-1b).

And Clinical (row C-15 of the approval tracker, section CL-4 of `B6_CLINICAL_DECISION_REGISTER.md`) must say whether any run with no sample identity may ever be signed, and as what.

## 1. The problem in one paragraph

`signoff.approve` refuses, before it writes anything locally or on the clinical service, any run that is not a complete engine result (RPT-10, "no bypass"). One of the structural checks is that the results document names a sample identity: `vcf_samples` must be a non-empty list of non-empty strings. A **sites-only VCF** (eight columns, no FORMAT and no sample column) gives the engine `vcf_samples == []`, so such a run can never be signed. The protected C3 full-engine driver deliberately feeds the engine such a VCF and then calls the production `signoff.approve(...)` to obtain a signed document to check. The two cannot both hold. With real dependencies the harness's sign step is refused and the protected C3 tests error (the register's VF-05 and blocker B1).

## 2. The exact failing path (measured; every step is pinned by a test)

| Step | Where | What happens |
|---|---|---|
| 1 | `geper/tests/c3_grch37_full_engine_driver.py` lines 103 to 112 | writes the VCF: header `#CHROM POS ID REF ALT QUAL FILTER INFO` (**8 columns**), four BRCA1 sites, no FORMAT, no sample |
| 2 | `geper/pipeline/vcf_parser.py` `VCFParser._parse_column_header` (line 415) | `self.samples = columns[9:] if len(columns) > 9 else []`, so `samples == []` |
| 3 | `geper/pipeline/orchestrator.py` line 979 | `JSONResultBuilder(..., vcf_samples=parser.samples)`, so `geper_results.json` has `"vcf_samples": []`; `run_complete` true, `assembly` GRCh37 |
| 4 | driver line 135 | `signoff.approve(outdir, "Dr. Validation Reviewer", "REG-VALIDATION-0", "Validation Laboratory")` (an unlinked, typed-identity call) |
| 5 | `geper/review/signoff.py` `approve` line 2095 | `_require_structurally_complete(document)`, after the model-hash check and **before any write** |
| 6 | `signoff.py` `structural_completeness_problems` lines 396 to 399 | `samples = document.get("vcf_samples")`; not a non-empty list of non-empty strings, so the code **`sample_identity_missing`** |
| 7 | `signoff.py` `_require_structurally_complete` (line 412) | `SignoffError: This run cannot be signed off: it is not a complete engine result (sample_identity_missing). ... Nothing has been changed.` The driver stops; the harness's checks that need the signed document and PDFs never run |

Only that one code fires: the other five structural checks pass for the harness's document shape (pinned in `test_case_4_...`). The refusal is **independent of the signing-key requirement added by RPT-22**; the order in `approve` makes the sample check come first (the signing preflight is the next statement).

**What was and was not reproduced here.** Steps 1 to 3 and 5 to 7 are reproduced against the real parser and the real `approve` (tests below). The full driver subprocess cannot complete in this sandbox because it imports real `torch`, which is not installed (the 18 "protected baseline" failures here are that import, not RPT-10); worker W7 recorded the same refusal on a live engine run with real dependencies (`B6_CLINICAL_DECISION_REGISTER.md`, CL-4.2). Scratch scripts: `verify2/b1_scratch/reproduce_driver.py` and `reproduce_driver_inprocess.py` (they run the protected driver read-only into scratch directories; the in-process variant stops at an unrecorded ClinGen request, an environment matter unrelated to B1).

## 3. A sites-only unlinked run is NOT a clinically signable report

| | A clinically signable report | An unlinked sites-only run |
|---|---|---|
| Origin | submitted to the clinical platform: D-02 is enforced at submission, so the VCF has exactly **one sample column equal to the platform sample UUID**; the run is **linked** (`clinical_link.json`) | a local engine run by hand or by the C3 harness; no clinical record; nothing ties the output to a person's sample |
| Sample identity in the document | always present (`vcf_samples == [<platform sample UUID>]`) | **absent** (`[]`) |
| Server-side checks at sign-off | claim, submission, two-person approval, the server generates and stores the final signed report, hashes recorded | none (the clinical service is not consulted) |
| What approving would assert | "this interpretation belongs to THIS sample and was reviewed by a named Approver" | a clinician's name on a document that **cannot say whose sample it is** |
| Today | signable | **refused (`sample_identity_missing`), by design** |
| What the C3 harness needs from it | n/a | a signed document and PDFs to inspect: a harness convenience, not a clinical case (C3 validates PS1/PM5 assembly identity on four variants over replayed responses; it does not test clinical sign-off) |

Any option below must keep these two things distinct on every surface a person can read.

## 4. What is already in place and decision-independent (READY)

* **Characterisation tests that pin today's behaviour exactly** (`geper/tests/test_b1_rpt10_gate_characterisation.py`, 14 tests): the five cases the brief asked for (linked with a sample identity: the gate passes and `approve` goes on to the clinical service; linked without: refused **before any clinical contact**; unlinked with a sample column: signed; unlinked sites-only: refused with `sample_identity_missing` and the directory byte-identical; a complete **zero-variant** run: signed, while the same run with no sample column is refused for the identity alone), the protected harness's own VCF as the real parser reads it (`samples == []`), the pure gate function over `[]`, `[""]`, `["  "]`, `None`, and that the other structural codes are independent of the sample rule. Whichever option is chosen, the change to these rows is then visible and deliberate.
* **RPT-22 does not add a second obstacle for the harness.** The signing-key directory is named by `SIGNOFF_SIGNING_KEY_DIR` (not `GEPER_*`) precisely because `test_c3_grch37_full_engine.py::driver_environment` strips every `GEPER_*` variable from the driver subprocess; and `geper/tests/conftest.py` carries a **session-scoped** key directory, so the driver subprocess started from `setUpClass` inherits one. Once B1 is decided, the harness's sign step has a key.
* **The reproduction** (section 2) and the exact failing path.
* **Ready-to-apply change sets for each option, NOT applied** (section 5). They are written as text so that the decision, not engineering, switches anything on.

## 5. The options

Labels here are this package's own (OPT-n); the right-hand column maps them to the clinical-use options CU-A to CU-D in `B6_CLINICAL_DECISION_REGISTER.md` CL-4.3. None of them is "Option A" unless the founder says which is.

### OPT-1: keep the gate; an unlinked run with no sample identity is explicitly NOT SIGNABLE

* **1a (the gate as built).** Nothing changes in `signoff.py`. The protected harness cannot sign, so its tests stay errored with real dependencies until the harness is changed (OPT-3) or retired. Maps to **CU-A**.
* **1b (as 1a, plus a separate artefact).** A distinct, clearly labelled **non-clinical "validation run record"** produced by a different command (not `approve`, never reading or writing `review_status`), carrying a fixed banner ("VALIDATION RUN, NOT A CLINICAL REPORT, NO SAMPLE IDENTITY, NOT SIGNED") in the document and in every rendering, with no clinician identity, no manifest and no way to be exported to a LIMS or released. The harness would call that command; but the protected driver calls `approve`, so **1b needs OPT-3 as well** to help C3. Maps to a narrower **CU-B** (the artefact is not a sign-off).

| Technical consequence | Clinical-safety implication | Tests that change | Clinical must approve |
|---|---|---|---|
| 1a: none. 1b: one new module and CLI subcommand, a renderer banner, and a structural test that the new artefact is unreachable from sign-off, export and release | the safest reading: no signed document ever lacks a sample identity | 1a: none. 1b: new tests only; the 14 characterisation rows unchanged | for 1b: the banner wording, and the rule that it can never be released or exported |

### OPT-2: relax or specialise the gate for runs with no sample column

* **2a (relax with a visible label, CU-B).** `structural_completeness_problems` no longer returns `sample_identity_missing` for an **unlinked** run whose `vcf_samples` is empty; instead `approve` signs it with a mandatory visible marker ("NO SAMPLE IDENTITY: NOT FOR CLINICAL USE") on both PDFs and in the signed JSON, bound into the content hash under a new hash version, and the LIMS export and any release refuse such a document. **A linked run still requires a sample identity.**
* **2b (a declared validation mode, CU-C).** The relaxation exists only behind an explicit mode that the clinical worker and the clinical service never pass (a separate entry point). The harness driver would still call plain `approve`, so 2b also needs a change to the protected driver (OPT-3) to pass the mode.

| Technical consequence | Clinical-safety implication | Tests that change | Clinical must approve |
|---|---|---|---|
| a new branch in a patient-safety gate; a new content-hash version (the verifier must keep verifying older versions); renderer and export changes; `sample_identity_missing` is removed from the unlinked path | **a signed document with no sample identity exists** (2a) or a switchable bypass exists (2b, which Engineering recommends against); a mislabelled copy could be mistaken for a clinical report | `test_case_4_...`, the removal row `samples_*` in `test_rpt_c_signoff_integrity.py` and the register's probe test change; all other rows stay; new tests for the label, the hash version, the export and release refusals | the label wording; that such a document may exist at all; the release and export prohibition |

*Ready-to-apply core of 2a (not applied):* in `structural_completeness_problems(document, *, linked: bool = True)`, add the sample check only `if linked or document.get("validation_only") is True`; `approve` passes `linked=link is not None`; the unlinked, empty-sample path sets `document["validation_only"]=True` before hashing and prints the banner in both renderers. The negative controls to run: restore the old check and see the new rows fail.

### OPT-3: change the protected driver or retire the protected harness (CU-D)

* **3a.** Edit `c3_grch37_full_engine_driver.py` (and its input VCF) to carry a sample column. The protected file and its pinned expectations change: **only the founder can authorise it** (it is one of the eight protected files).
* **3b.** Leave the eight protected files as the historical record and write a **non-protected successor harness** that supplies a sample identity (the protected tests then stay failing or are marked retired by the founder's decision).

| Technical consequence | Clinical-safety implication | Tests that change | Clinical must approve |
|---|---|---|---|
| the gate is untouched; the harness's synthetic input changes (3a: a protected-file edit; 3b: a new harness) | none for patients (the patient-safety gate is not weakened); the harness then validates the same four variants with an input that resembles a submitted run | 3a: the protected test file's expectations about the VCF (if any); 3b: new test file(s) | nothing clinical; the founder authorises the protected-file change |

### Engineering's recommendation (not a decision)

OPT-1a for every clinical-use path, without exception (a signed clinical report with no sample identity is exactly what the gate exists to prevent; no clinical case needs it, because every submitted run has one), and **OPT-3 (3a or 3b) for the harness**, because the harness conflict is a test-infrastructure question. If Clinical wants identity-less validation documents at all, OPT-1b is the narrowest mechanism; 2b creates a switchable path around a patient-safety gate and is recommended against. This restates `B6_CLINICAL_DECISION_REGISTER.md` CL-4.4.

## 6. What stays true whichever option is chosen

* Linked, server-rendered runs always have a sample identity (D-02) and are unaffected.
* A zero-variant complete run with a sample column is a negative result and is signed today (pinned); that is a separate decision recorded in the closure sprint (one added code if the founder wants it refused).
* RPT-22 (signed manifests) and RPT-13 (retraction propagation) apply to every signed run.
* No ACMG/AMP criterion, threshold, classification or interpretation rule is involved.

## 7. Evidence

| Item | Where |
|---|---|
| Characterisation tests (14) | `geper/tests/test_b1_rpt10_gate_characterisation.py` |
| The gate and its 14 removal cases | `geper/review/signoff.py` 376 to 420; `geper/tests/test_rpt_c_signoff_integrity.py` |
| The protected driver text (read only) | `geper/tests/c3_grch37_full_engine_driver.py` 103 to 135 |
| Live demonstration with real dependencies | W7-C6, `B6_CLINICAL_DECISION_REGISTER.md` CL-4.2 |
| Scratch reproduction scripts | `verify2/b1_scratch/` (scratchpad; read-only use of the protected files) |
| Protected files byte-identical | the eight files were not opened for writing by this work |

## 8. Approval block (blank)

| Field | Founder | Clinical |
|---|---|---|
| Name and role (own hand) | | |
| Date | | |
| Meaning of the earlier "Option A" in the founder's own words | | n/a |
| Decision (OPT-1a / 1b / 2a / 2b / 3a / 3b / other) | | |
| Label wording and release / export rule for any non-clinical document | n/a | |

## 9. DECIDED 2026-11-29: OPT-1a + OPT-3b (appended; sections 0 to 8 above are the record as prepared, unchanged)

**Section 0 (the one thing the founder must state) and section 8 (the approval block) are answered by this note.** The founder decided B1 in their own words: *"B1 APPROVED: Proceed with Option 1a + Option 3b. 1. Keep the RPT-10 sample-identity gate completely unchanged. No bypass or relaxation for unlinked sites-only VCF runs. 2. Preserve all eight protected C3 files byte-identically. 3. Create a new, non-protected test harness that supplies a valid platform-controlled sample identity and exercises the full engine through the normal sign-off process. 4. Add regression tests covering both linked and unlinked VCF cases. Unlinked runs must be rejected for clinical sign-off. 5. Do not silently retire or hide the existing protected tests. Document how the replacement harness covers their intended functionality and report any remaining baseline failures honestly. This is authorization to implement and test this solution in the development environment only."*

| Item | Outcome |
|---|---|
| Decision | **OPT-1a** (the gate as built; an unlinked run with no sample identity is NOT SIGNABLE) **+ OPT-3b** (a non-protected successor harness; the protected files stay as the historical record). Not 1b, 2a, 2b or 3a. |
| Scope | the development environment only; this is not a clinical approval and the Clinical column of section 8 is not filled in by it |
| What was implemented (worker W10, 2026-11-29) | `geper/tests/c3_platform_identity_driver.py` and `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py` (the replacement harness: the same replayed full engine, a VCF with FORMAT and exactly one sample column equal to a platform sample UUID issued by the real clinical data-access layer, signed by the production `approve`); `geper/tests/test_b1_rpt10_platform_identity_regression.py` (43 tests: linked and unlinked, the zero-variant run, non-UUID sample columns characterised, and proof that no argument, environment variable or document value avoids the gate). `geper/review/signoff.py` and the eight protected files were not touched (checked by SHA-256 before and after). The 14 characterisation tests of section 4 are unchanged. |
| Where it is documented | `docs/review/C3_REPLACEMENT_HARNESS.md`: the id-by-id coverage of the 18 protected baseline ids, the exact commands, the real-dependency run, and the list of the 18 ids |
| Remaining baseline failures (reported, not hidden) | protected file without `torch`: 1 failed + 17 errors; with real `torch`: the same 17 ids error with `sample_identity_missing` (32 of its 49 tests pass). The `geper/ pytest` job therefore stays red on those ids until the founder decides how to treat them (keep, an id-listed deselect, or retirement): **not done by engineering** |
| A latent failure found on the way | the protected `test_sign_off_content_hash_and_determinism` pins content-hash version 2, but every new approval writes version 3 since RPT-20; it has never been able to reach that line. Any route that made the protected harness sign would still have failed there. The replacement asserts 3 (coverage document, difference D1) |
| Still open (not decided here) | whether the sign-off tool should ever compare a run's sample column with the platform sample UUID (today only the clinical service's D-02 check at submission does; the gate accepts any non-blank name, characterised in the regression tests, case vi); Clinical's row C-15 (whether any run with no sample identity may ever be signed, and as what) is unaffected: under OPT-1a the answer in the software is "never" |

## 10. CI treatment CONFIRMED 2026-11-29 (appended; sections 0 to 9 above are unchanged)

The open point left in section 9 ("the `geper/ pytest` job therefore stays red on those ids until the founder decides how to treat them") is answered by the founder's confirmation of 2026-11-29: **PRESERVE all 18 protected C3 tests** (in the repository, byte-identical, runnable locally, not retired) and **exclude them in CI by explicit test-id deselection only** (`--deselect <node id>` per id; no `-k` pattern, no `--ignore` of a file or directory, no marker that could hide other tests), **with tracking for resolution**.

| Item | Outcome |
|---|---|
| Implemented (WP11) | 18 `--deselect` options in the `Run pytest` step of the `geper-tests` job of `.github/workflows/pytest.yml`; `geper/tests/c3_ci_deselected_ids.txt`; the guard `geper/tests/test_c3_ci_exclusion_guard.py`; the tracking document `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` (status OPEN, owner the founder). The gate, the eight protected files and all application code are untouched. |
| Resolution conditions (all in the tracking document, section 3) | a founder-approved change of the protected harness; or a retirement decision; or Clinical approving an unlinked-run policy (row C-15) with a matching founder-approved gate change. Until then the exclusion stays and the guard pins it. |
| Not implied | the protected behaviour is **not** validated by CI (the replacement harness is the CI coverage); this is not clinical validation and decides nothing for Clinical's section 8 column. |
