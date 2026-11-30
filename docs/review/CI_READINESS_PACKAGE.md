# B2: CI readiness package (prepared WITHOUT pushing)

**UPDATE 2026-11-30 (WP15): THE FIRST REAL RUN HAPPENED (the founder authorised ONE run); read section 10 first. The statements of this status paragraph and of sections 1 to 9 that 'nothing was pushed' and 'the tree has never run in GitHub Actions' describe 2026-11-29 and are SUPERSEDED by section 10; everything else is kept as written.**

**Status.** Prepared by GEPER Engineering, worker W3, 2026-11-29. **Nothing was committed, staged, pushed or triggered. GitHub verification is PENDING founder action:** the
roughly 430 uncommitted paths of the closure sprint have never run in GitHub Actions, and everything below is a local reproduction in containers. A local run is not a GitHub run:
it does not exercise `actions/checkout`, `actions/setup-python`, GitHub-hosted runner images, service-container health handling, `GITHUB_*` expressions, caching, the
`concurrency` group or the permissions block. The first real run remains the verification for those. This document is not an approval of anything.

## 1. What exists

| Item | State |
|---|---|
| Workflow files | exactly one: `.github/workflows/pytest.yml` (`on: push` and `pull_request`; nine jobs; no `workflow_dispatch`, so **a push (or a pull request) is the only trigger**) |
| Action pins | `actions/checkout@11bd7190...` (v4.2.2) and `actions/setup-python@a26af69b...` (v5.6.0), 40-hex SHAs, verified in the previous sprint against the tags |
| Image pins | python `@sha256:782412e8...`, postgres `@sha256:f1c3376c...` (pulled by digest again today: the registry serves it), gitleaks `v8.30.1@sha256:c00b6bd0...` (**new today**, was tag-only) |
| `actionlint` | 1.7.12 (release binary, SHA-256 `8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8` checked against the project's published `actionlint_1.7.12_checksums.txt`): **no findings** on `pytest.yml`. `shellcheck` and `pyflakes` were not installed, so actionlint's embedded-script checks were off (it printed `Rule "shellcheck" was disabled`) |
| `.gitleaksignore` | **new**, 9 reviewed entries (section 3); the reviewer line is **blank for the founder to sign** |
| Tests of this package | `geper/tests/test_b2_secret_scan_allowlist.py` (digest pin, allow-list shape, no credential-shaped content on an allow-listed line) |

## 2. What a first push would run, job by job, and what I measured locally

Method (as in `INFRASTRUCTURE_VERIFICATION_REPORT.md`): a snapshot of the working tree (`git ls-files -co --exclude-standard`, 1,325 files) committed in a throw-away repository **outside the project**;
each job's `run:` blocks extracted from the YAML by script and executed with `bash -e` in a container of the job image (`python:3.12-slim-bookworm@sha256:782412e8...` plus a layer that trusts the sandbox
proxy CA) with `--network host`; the `postgres:16@sha256:f1c3376c...` service ran as a real container (pulled this time, not a stand-in) on the host's port 5432 with the workflow's password; `uses:` steps replaced
by the mounted tree. Deviations that cannot be avoided here: the proxy CA layer and `pip.conf` proxy line; `deployment-files` ran its Docker steps on the host daemon (a container job cannot run `docker build`);
`pip-audit` needed the proxy CA in `REQUESTS_CA_BUNDLE` (first attempt failed with a TLS verification error, kept as `dependency-audit.first_attempt_proxy_ca_error.log`).

### 2.1 Result per job (local reproduction; GitHub verification PENDING)

| Job | Local result | Detail (logs in the engineering scratch area `verify2/w3/ci/`) |
|---|---|---|
| mypy | **GREEN** | strict scope 14 files, wide scope 181 files, the canary reports a type error (run twice: 25 s and 17 s) |
| ruff | **RED** because of ONE finding that is not W3's: `clinical/tests/bound_roles.py:539` F401 (unused import `clinical.tests.bound_roles_classification as c`, another worker's untracked file, in flux: it was line 493 in an earlier run). W3's own F811 findings in `test_vf07_trusted_proxies.py` and an F841 in `test_b2_secret_scan_allowlist.py` were found by this run and fixed. `ruff 0.16.1` as pinned | with that one file excluded the job is green |
| geper/ pytest | **RED, and the only cause is the protected C3 conflict (B1)**: `6097 passed, 26 skipped, 32 deselected, 17 errors` in 8 min 31 s, **all 17 errors are `SignoffError: ... not a complete engine result (sample_identity_missing)`** (`grep -c sample_identity_missing` = the 17 tracebacks, no other failing id). The 32 deselected prove `-c pytest.ini`; 25 bridge tests passed | the 17 ids are listed below |
| kim_pipeline/ pytest | **GREEN** | htslib pins read from the Dockerfile and checked with `dpkg-query`; `1396 passed, 3 skipped, 399 subtests` (144 s of test time; skips: `blastn` is deliberately not installed) |
| clinical/ pytest (PostgreSQL) | **RED, 14 failed + 2 errors out of 5175 (5159 passed), none caused by W3's changes** | see the table in 2.3: 8 are other workers' in-flight work (route census 82 -> 83 handlers, the new key-custody names in the guard script and in the slim Dockerfile, the renderer's new imports of `manifest_signing.py` / `revocation.py` missing from the slim image list, a release/retraction race test), 2 are harness artefacts (the sandbox runs the job on the host network, where the postgres image trusts 127.0.0.1, so a wrong-password test is not refused), 2 ERRORS are **a real CI blocker**: tests that need `CLINICAL_TEST_PG_LOG` (a path to the server's own log) cannot run on a GitHub service container and the job treats a skip as a failure |
| shared/ pytest | **GREEN** | `39 passed, 4 skipped` |
| deployment files | **GREEN** (host daemon) | compose `config -q` x3, the OPS-N01 grep and the OPS-N05 limits script, `bin/guard-tests.sh` (`passed=46 failed=0`), slim image build, `id -u` = 10001 and the import check, legacy `Dockerfile` refuses to build, `node --test` |
| dependency audit | **GREEN** | `No known vulnerabilities found` x3 (queried the real PyPI vulnerability service through the proxy; time-dependent) |
| secret scan | **GREEN with `.gitleaksignore`** | section 3 |

### 2.2 The 17 failing test ids of `geper/ pytest` (all `SignoffError: sample_identity_missing`; the protected C3 conflict B1; nothing else is red)

```
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_document_level_facts
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_hgvs_c_is_reported_on_the_ensembl_transcript_not_on_nm_007294
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_lims_json_and_csv
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_pdfs_never_present_the_own_record_as_an_anchor
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_ps1_pm5_status_anchors_and_explicit_own_record_exclusion
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_sign_off_content_hash_and_determinism
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_exclusion_reason_is_recorded_in_the_json_document
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_own_record_is_not_independent_evidence_in_the_structured_result
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_production_geper_report_md_never_presents_the_own_record_as_an_anchor
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_reviewed_markdown_never_presents_the_own_record_as_an_anchor
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngine::test_the_run_completed_on_recorded_data_only
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_ps1_pm5_outcomes_equal_the_predictions_and_the_default_run
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_own_record_is_excluded_on_its_grch37_coordinates
  geper/tests/test_c3_grch37_full_engine.py::TestGrch37FullEngineCoordinateIdentityPath::test_the_run_completed_on_recorded_data_only
  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_reports_do_not_present_the_own_record_as_an_anchor_in_grch38_either
  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_same_ps1_pm5_outcomes_as_grch37_and_as_the_predictions
  geper/tests/test_c3_grch37_full_engine.py::TestGrch38Control::test_the_control_completed_and_used_only_the_declared_sources
```
The protected driver `geper/tests/c3_grch37_full_engine_driver.py:135` calls `signoff.approve(...)` on a sites-only VCF (no sample column), and the new completeness rule (`geper/review/signoff.py`, RPT-10) refuses it. No protected file and no gate was touched; B1 stays with the founder.

**A defect found by this run and fixed (W3): the geper job could not have reached those 17.** The first full run gave `1 failed, 5707 passed, 762 errors`: the job runs inside a container and reaches PostgreSQL by its **service name** `postgres`, while the TST-07 network guard (`GEPER_BLOCK_NETWORK=1`, switched on by TST-N06) refused every non-loopback name lookup, so every database-backed test errored with `failed to resolve host 'postgres': network access outside loopback blocked`. The previous reproduction pointed the DSN at 127.0.0.1 and could not see it. Fix (minimal, no weakening): `geper/_test_hygiene.py` accepts an exact host list `GEPER_NETWORK_ALLOWED_HOSTS` (no wildcard, no network, the addresses it resolves to are allowed for connections), the geper job sets it to `postgres` only, and `geper/tests/test_b2_network_guard_allowed_host.py` (11 tests) proves the named host passes and every other name and address is still refused; negative control: with the name exemption removed the first test fails. The same run also showed that one test of W3's own (`test_vf16_...` skipped when run as root) turned red under `GEPER_REQUIRE_DEPS=1` (a skip not on the allow-list is a failure); it now runs as an unprivileged uid even from root.

### 2.3 clinical/ pytest: the 16 non-passing rows (5159 passed)

| Row | Cause | Owner |
|---|---|---|
| `test_closure_data11_residual_risks.py::TestTheServerLogHoldsNoUsableToken::...` (ERROR), `test_verify_data11_http_surface.py::...server_logging_every_statement` (ERROR) | **skipped because `CLINICAL_TEST_PG_LOG` is not set; the job treats a skip as a failure.** A GitHub service container has no log file the job can read, and the service takes no start-up arguments, so these two DATA-11 tests can never pass in this job as written | lead / the DATA-11 worker: either an allow-listed skip for exactly these two reasons in `clinical/tests/conftest.py` (a decision), or run them in a job that starts its own PostgreSQL with `logging_collector` |
| `test_idn08_..::test_eighty_handlers_are_plain_functions`, `test_w139_..::test_eight_cases_on_every_authenticated_staff_route...`, `test_w155_..::test_every_served_route_but_the_five_public_ones...`, `test_w157_..::TestTheRouteCensusGrewByExactlyTwo`, `test_portal_endpoints_http.py::TestTheStaffDependencyWasNotWidened` | route census / source-text pins that predate a route or a dependency added by another worker (handlers 82 -> 83) | the worker who added the route re-authors the pin with a comment |
| `test_ops_n05_n13_n14_deployment_files.py::...refuses_a_checkout_that_contains_a_secret_file...[secrets/clinical_totp_secret_keys]`, `test_w170_deployment_files.py::...test_no_secret_is_baked_into_the_image_definition` | D-09 key custody (W1) renamed the secrets; the guard script and slim Dockerfile text are mid-change | W1 |
| `test_stab_slim_image_renderer.py` (4 rows) | the renderer now imports `geper/review/manifest_signing.py` and `revocation.py`, which the slim image's copy list does not carry | the RPT-22 worker |
| `test_stab_data06_release_vs_retraction.py::test_a_release_racing_a_retraction_waits...` | the release raced the retraction and received `ReportRetractedError` (a behaviour change of the retraction work) | RPT-13 worker |
| `test_ops_n12_role_password_verifier.py::..._scram_verifier_and_login_with_the_original_password_works`, `test_stab_auth12_...::test_a_different_configuration_is_never_answered_from_another_ones_result` | **harness artefact**: both log in with a WRONG password and expect a refusal; with the job on the host network the postgres image's `pg_hba.conf` trusts 127.0.0.1, so it is accepted. On a GitHub runner the service is reached through the docker bridge and is password-authenticated (not measured here) | none |


## 3. Secret scanning (gitleaks)

**Tool provenance.** `gitleaks_8.30.1_linux_x64.tar.gz` downloaded from the GitHub release `v8.30.1`; its SHA-256
`551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb` equals the line for that file in the release's own `gitleaks_8.30.1_checksums.txt`. **That checks download integrity against
the publisher's own checksum file served from the same place; it is not independent authentication of the publisher.** The binary reports `8.30.1`. The workflow runs the container image instead:
`ghcr.io/gitleaks/gitleaks:v8.30.1`, whose digest is `sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f` (read from the registry on pull; the previous sprint recorded the same value).
Its `/usr/bin/gitleaks` is not byte-identical to the release tarball's binary (different SHA-256: the image is built separately), so the release checksum does not vouch for the image; the
**digest pin** is what makes the workflow reproducible, and the workflow now uses `...:v8.30.1@sha256:c00b6bd0...`.

**What was scanned, always with `--redact` (no value was printed; findings were classified by structure: key name, length, character class, decoded content):**

| Scan | Result before the allow-list | After |
|---|---|---|
| Full git history (490 commits, 88 MB, `--log-opts=--all`) | **5 findings**, all `generic-api-key`, all commit `26864ae`, in `geper/tests/fixtures/c2_content_hash_legacy_documents.json` (1) and `geper/tests/fixtures/c2_clinvar_record_types.json` (4) | no leaks |
| Working tree incl. untracked files (1,277 files, 69 MB; `--no-git`) | **12 findings** (the same 5, plus 7 in three untracked or new test files) | no leaks |
| The workflow's exact `docker run ... detect --source /repo --redact --no-banner --verbose` on a commit of the working tree, and on the real repository's history | **the exact `docker run` command with the pinned image: no leaks (exit 0) over a commit of the working tree (1 commit, 70 MB, 4 min in the container) AND over the real repository's 490 commits (exit 0)**. Negative controls: without `.gitleaksignore` the same scan finds the **12** findings (exit 1); with it in place a planted credential-shaped value (randomly generated, discarded) is still found (`generic-api-key`, exit 1) | see the left cell |

**Classification of every finding (each is a synthetic or public value; none looked real):**

| # | File : line | What the match is | Verdict |
|---|---|---|---|
| 1 | `geper/tests/fixtures/c2_content_hash_legacy_documents.json:169` | a 64-hex SHA-256 under the key `clinvar_key_absent`: a content hash of a synthetic record | synthetic fixture value |
| 2 | `geper/tests/fixtures/c2_clinvar_record_types.json:1` (4 matches, one fingerprint: one-line JSON) | four `"key"` values of the form `GENE_c<pos><change>` / `GENE_star<allele>` (`SLC26A2_c1957TA`, `CYP2C19_c1004GA`, `CYP2C19_star23`, `BRCA1_c68_69del`): public variant labels | public nomenclature, not a key |
| 3 | `clinical/tests/test_stab_auth09_route_census_hostile_inputs.py:225,226` | a 26-character test password for patient-login accounts created inside an in-process test against a throw-away database (over-long and NUL e-mail bounds test); the literal occurs only in this untracked file | synthetic test credential |
| 4 | `geper/api/tests/test_ops_n01_engine_environment.py:107` | the NAME `GEPER_NCBI_API_KEY` in a tuple of variable names (the value used is the placeholder `n01-ncbi-key`) | a name, not a value |
| 5 | `geper/tests/test_pipe12_w4_esm2_evo2_pins.py:35,36,42,43` | two 40-hex git blob SHA-1s of public Hugging Face files (integrity pins) and two base64 blobs that decode to public tokenizer/config JSON | public integrity pins and data |

`.gitleaksignore` lists each as a global fingerprint `path:rule-id:line` (works in both git mode and `--no-git`; one entry covers a finding in every commit). The reviewer line is blank. **Nothing was removed or rewritten:
nothing needed rotation, and history was not touched.** The ignore entries suppress a rule on a line, so a real secret pasted later on one of those lines would be hidden; the entries are pinned to line numbers on purpose
(moving the line makes the job report it again for another review), and `test_b2_secret_scan_allowlist.py` refuses an allow-listed line that contains a private-key block, an AWS key id, or a GitHub/Slack/Stripe token shape.
Negative controls and the allow-list's effect are in section 2 (scans C and D).

## 4. The exact commands the founder would run (DO NOT RUN THEM FROM THIS DOCUMENT; they are listed so each can be checked first)

**Preconditions.** (1) The sign-off lines below are filled. (2) The seven open items of section 6 are decided. (3) `git status` is reviewed path by path: the working tree holds ~430 paths of several workers; the list of what is
excluded by `.gitignore` (secrets, models, caches) is `git status --ignored`. (4) No file under `secrets/`, no `.env*` other than the `*.example` files, no `*.dump` and no model weights are staged.

```bash
cd /path/to/GEPER

# 0. look before staging (read-only)
git status --short | wc -l
git status --short | grep -vE '^( M|\?\?) ' || true                      # anything that is not a plain modification or untracked file
git ls-files -co --exclude-standard | grep -E '(^|/)(secrets|\.env($|\.[a-z]+$))|\.(pem|key|dump|pt|safetensors|ckpt)$' | grep -v '\.example$' || echo "no secret-shaped file would be staged"

# 1. the local gates the workflow also enforces (each must be clean before you push)
ruff check --no-cache .                                  # same ruff as CI: pip install ruff==0.16.1
mypy --config-file=mypy.ini && mypy --config-file=mypy-wide.ini
docker run --rm -v "$PWD:/repo" -w /repo ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f \
    detect --source /repo --no-git --redact --no-banner                            # the working tree incl. untracked files: must say "no leaks found"

# 2. a branch, so master is untouched and the run is a push to a branch (the workflow triggers on any push)
git switch -c ci-readiness-closure-2026-11-29
git add -A                                                # after step 0; or add by path
git status --short | head -50                             # re-read what is staged
git commit -m "Closure sprint 2026-11-29: B1-B12 work (CI readiness run)"

# 3. push = trigger (there is no workflow_dispatch). The run starts on GitHub and cannot be started any other way
git push -u origin ci-readiness-closure-2026-11-29

# 4. watch (gh must be authenticated to kislay-prasad/GEPER)
gh run list --branch ci-readiness-closure-2026-11-29 --limit 3
gh run watch "$(gh run list --branch ci-readiness-closure-2026-11-29 --limit 1 --json databaseId --jq '.[0].databaseId')"
gh run view <run-id> --json jobs --jq '.jobs[] | [.name, .conclusion] | @tsv'
gh run view <run-id> --log-failed | less                  # failing steps only
```
A pull request instead of (or after) the push runs the same jobs against the merge ref, and the `concurrency` group then cancels an older run of the same PR. Do not merge before the run is green and reviewed.
**Sign-off (blank until done):** workflow reviewed by ____________ on ________; `.gitleaksignore` reviewed by ____________ on ________; push authorised by ____________ on ________.

## 5. Expected result per job, and what to do when it fails

| Job (workflow name) | Expected on GitHub | If it fails |
|---|---|---|
| `mypy (ACMG interpretation path)` | green (strict 14 files, wide 181, canary sees a type error) | read the mypy error; both configs must stay clean; never loosen `mypy.ini` to pass (the canary test fails if you do) |
| `ruff (lint, whole repository)` | green once the files named in section 2 are fixed by their owners | `ruff check --no-cache .` locally with `ruff==0.16.1`; fix the finding; the canary step in the job proves the rule set is on |
| `geper/ pytest` | **RED until B1 is decided**: 17 errors, all `SignoffError: sample_identity_missing` in the protected C3 full-engine tests (ids in section 2). Anything else red is a new defect | compare the failing ids with the 17; any other id is a regression to fix; do not edit the protected C3 files and do not weaken `RPT-10` |
| `kim_pipeline/ pytest` | green; reads the htslib pins from `Dockerfile` and fails if apt no longer has them | the pin message names the package; moving a pin is a deliberate decision (see the Dockerfile comment) |
| `clinical/ pytest (PostgreSQL)` | green | see section 2 for the local result; a failure on GitHub only is most likely the service container or the file mode of a secret test: read the first error |
| `shared/ pytest (process control)` | green | read the failing test; POSIX process tests are the usual suspects on a different kernel |
| `deployment files (Compose validation, slim image build)` | green: compose `config -q` x3, the OPS-N01/N05 greps, 46 guard-script checks, slim image builds and runs as 10001, legacy Dockerfile refuses to build, node frontend tests | a compose change that breaks a pin test: re-author the test with a comment on the decision that replaced it; never delete it |
| `dependency audit (pip-audit)` | green today; **time-dependent**: a new advisory against a pinned package turns it red without any change of ours | bump the pin deliberately (constraints/lock files) and re-run; or record a reviewed exception |
| `secret scan (gitleaks)` | green with `.gitleaksignore` (history 490 commits + the new commit) | a NEW finding: open the file locally, classify it; **real** -> remove it, rotate it (history cannot be rewritten without a force-push decision), never allow-list it; **synthetic** -> add a fingerprint with a reason and have it reviewed |

## 6. Open items that affect the first run

| # | Item | Effect on the first run | Owner |
|---|---|---|---|
| 1 | **B1: the 17 protected C3 errors** (section 2.2) | `geper/ pytest` red; the only red row in that job | founder (decision), not W3 |
| 2 | **Two DATA-11 tests need a PostgreSQL server log file** (`CLINICAL_TEST_PG_LOG`) and the clinical job treats a skip as a failure (section 2.3) | `clinical/ pytest` red on GitHub no matter what else is fixed | lead / DATA-11 worker: decide an allow-listed skip or a separate job |
| 3 | The other `clinical/` rows of section 2.3 (route census pins, key-custody names in the guard script and slim Dockerfile, the renderer's new imports vs the slim image list, the release/retraction race) are in-flight work of other workers | `clinical/ pytest` red until each worker re-authors its pin | the named workers |
| 4 | One ruff finding in `clinical/tests/bound_roles.py` (unused import, another worker's file) | `ruff` red | its author |
| 5 | `.gitleaksignore` reviewer line is blank | none technically; a blank reviewer means nothing was approved | founder / named security reviewer |
| 6 | A **new** advisory against a pinned package turns `dependency audit` red without any change of ours | possible at any time | maintainers |
| 7 | **GitHub verification itself**: checkout/setup-python behaviour, the service-container wiring (the postgres service is reached by the name `postgres` in a job container and by `localhost` in the clinical job, which declares `ports:`; the local reproduction used the host network for both), the `concurrency` and `permissions` blocks, runner image differences, rate limits on Docker Hub for the pulls | unknown until the first run | founder action: push, then read section 5 |
| 8 | The workflow was changed by W3 in two places only: the gitleaks digest pin (and a comment) and the `GEPER_NETWORK_ALLOWED_HOSTS: postgres` line in the geper job (and a comment). `actionlint` was run after both | none | |


## 7. B1 DECIDED 2026-11-29 (appended): what it changes for the first run (no command to push is given here)

The founder decided B1 as **Option 1a + Option 3b** (`B1_RPT10_DECISION_PACKAGE.md`, section 9): the RPT-10 gate stays exactly as built, the eight protected C3 files stay byte-identical, and a non-protected replacement harness now exists (`C3_REPLACEMENT_HARNESS.md`). Effect on the jobs in section 2.1, measured **locally only** (GitHub has run none of it):

| Job | Effect |
|---|---|
| `geper/ pytest` | **still RED on the same 17 protected ids** (`SignoffError ... (sample_identity_missing)`; the list in section 2.2 and, with the 18th id that fails only without torch, in `C3_REPLACEMENT_HARNESS.md` section 8) until the founder decides how to treat them: keep red, an id-listed `--deselect` with a comment, or retirement. **Engineering has not changed the workflow, the protected files or the test tree for that, and has not hidden or skipped any of them.** |
| `geper/ pytest` (new tests) | three new files are collected by the existing command and need nothing new: `geper/tests/test_b1_rpt10_platform_identity_regression.py` (43, no torch/database), `geper/api/tests/test_c3_grch37_full_engine_platform_identity.py` (35; they run the real engine, so they need the job's real CPU torch and its PostgreSQL service, and fail loudly without them, like the protected module and like every `api/tests` database test under `CLINICAL_REQUIRE_DB=1`; five short engine runs, about 90 s), and the 14 characterisation tests as before. Measured locally with the hash-pinned model-stack lock installed in a temporary venv (torch 2.7.1+cpu): 92 passed for these three files. **Not verified on GitHub**: the first push is the verification, as for every row of this document |
| Counts | with real torch the protected file is 32 passed + 17 errors; in the shared test environment without torch, `geper/tests` is 4975 passed, 82 skipped, 1 failed + 17 errors (exactly the 18 baseline ids and nothing else) and `geper/api/tests` is 1082 passed with the replacement module's 27 errors + 1 failure (its torch-dependent tests; no other id) |
| Other jobs | unchanged |

Open item 1 of section 6 is therefore **decided in principle and still red in effect**: the decision on how to treat the 18 ids is the founder's.


## 8. UPDATE 2026-11-29 (onboarding workstream, WP8): rows of sections 2.3 and 6 that are stale, and what the new tree adds for the first run (no command to push is given here)

Local measurements only; **GitHub has run none of it.** Sources: `WPfix.md` and `W10.md` (the workers' results files in the session scratchpad, outside the repository).

* **`clinical/ pytest (PostgreSQL)`:** the full `pytest clinical/tests` now collects **6,333 tests** and gave 6331 passed, 2 skipped, 0 failed, 0 errors in default mode (PostgreSQL 16.15), bound-roles mode (17.12) and bound-roles + MFA mode (15.20) on fresh clusters (runs 15:16 to 16:02). The 16 non-passing rows of section 2.3 and the "in-flight pins of other workers" of section 6 item 3 are therefore **superseded for the tree of that moment**; the 2 skips are the LOCAL-ONLY `pg_server_log.py` skips that the job's skip-is-failure rule must tolerate as VF-24 describes (not verified on a runner). Three files changed afterwards (`clinical/platform_endpoints.py`, `clinical/route_classes.py`, `clinical/tests/test_onb_platform_no_store.py`), so re-run the job's command on the final tree before relying on the figure. `test_w171_*` reads `docker-compose.clinical.yml` and `scripts/clinical-secrets.sh`; anyone editing either must re-run it.
* **New files collected by the existing command:** the `test_onb_db_*`, `test_onb_dao_*`, `test_onb_platform_*` and `test_onb_http_*` modules (they need the job's PostgreSQL service and `CLINICAL_REQUIRE_DB=1`, like every database test; the clinical job's database is the service container, not a scratch cluster), plus new Compose and secrets pins (`test_onb_platform_compose.py`, changes in `test_w171_*`, `test_w170_*`). The deployment-files job validates Compose with `config -q`: the new profiles (`platform`, `ops`, and the profile-gated `clinical-platform-init`) were checked with `docker compose config` by WP6a and WP6b locally, not by the job.
* **Lint and types:** `ruff check --no-cache .` All checks passed with ruff 0.16.9 and `mypy` Success (14 files strict, 187 files wide), measured by WPfix. **The workflow pins ruff 0.16.1**, a different version from the one measured: not verified with the pinned version.
* **`geper/ pytest` and B1:** section 7 stands (still red on the same 18 protected ids until the founder decides). One more fact from W10: the protected `test_sign_off_content_hash_and_determinism` also fails on a stale content-hash version pin (2, current 3), so relaxing the gate alone would not have turned the job green (register VF-26).
* **Image and Compose:** WP6b built the slim runtime image from the working tree (no Dockerfile edit needed) and ran the stack, 393 of 393 checks, on one Docker host with PostgreSQL 16.15 (register ONB-34). `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` is stale (`verify`: 17 changed, 0 missing, 9 unlisted, read-only check by WP8): the `deployment files` job and any manifest step must see the regenerated manifest (tracker E-20).


## 9. UPDATE 2026-11-29 (WP11, final freeze): the `geper/ pytest` job now deselects the 18 protected C3 ids by explicit id

**Founder confirmation (2026-11-29):** the 18 protected C3 tests are PRESERVED (in the repository, byte-identical, runnable locally, not retired) and excluded **in CI only, by explicit test-id deselection**, with tracking: `C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` (status OPEN, owner the founder, resolution conditions, the 18 ids, the exact commands). This supersedes the "still RED on the same 18/17 ids until the founder decides" rows of sections 2.2, 6 (open item 1), 7 and 8, which record the state before the decision and are left unchanged as history.

| Item | State |
|---|---|
| Workflow change | `.github/workflows/pytest.yml`, job `geper-tests`, step `Run pytest`: the same command plus 18 `--deselect tests/test_c3_grch37_full_engine.py::<Class>::<test>` options (ids relative to the job's working directory `geper/`), commented with the tracking reference. **No `-k`, no `--ignore`, no `-m` expression, no marker**; the other jobs and every other line of the geper job are unchanged. |
| Pinned by | `geper/tests/test_c3_ci_exclusion_guard.py` (12 tests, no torch/database): workflow list == `geper/tests/c3_ci_deselected_ids.txt` == the 18 ids written out in the test == the ids in the tracking document; no other option or `PYTEST_ADDOPTS` in the job; every id still exists in the protected file and has a same-named replacement in `geper/api/tests`; the eight protected files keep their SHA-256. Negative controls (a dropped deselect line, an added `-k`/`--ignore`/`-m`/extra `--deselect`, a swapped id) turn it red. |
| Expected state of the job after this change | **no failure or error from the 18 protected ids** (they are not collected for run). With the first real push every other result of sections 2 to 8 stands as a local measurement, and the replacement harness (35 tests, same names, in `api/tests`) is the CI coverage of the same behaviour. Locally, shared environment, `geper/tests` with the 18 deselected: **4987 passed, 82 skipped, 0 failed, 0 errors** (the 4975 of section 7 plus the 12 guard tests). Collect-only with the job's exact arguments: 32 opt-in tests + the 18 = 50 deselected of 6262. |
| What the exclusion is not | not a validation of the protected behaviour by CI, not clinical validation, not a relaxation of the RPT-10 gate. The seven model-stack failures C2 observed outside CI (register ONB-67) are **not** deselected and remain NOT VERIFIED (`C3_PROTECTED_TESTS_CI_EXCLUSIONS.md` section 6). |
| What is still not run | **no real GitHub run of any job.** The workflow was checked with `actionlint` 1.7.12 (clean) and by the guard and the existing `test_ci_command_keeps_optin_tests_out.py`; whether the first push turns the job green is not verified. Whether the CI image has real torch (so that id 18 would pass rather than fail without torch) is not verified. |

## 10. UPDATE 2026-11-30 (WP15): the first real GitHub Actions run (workflow `pytest` run 673, id 46327284609)

**What ran.** The founder authorised ONE run. It started with the push to master of commit 37f08ad465d0de24872bf74180c5b8dea3e1954e at 2026-11-30T00:10Z. Evidence: the log of the `geper/ pytest` job (`scratchpad/ci_log/job.log`, read in full) and the coordinator's report of the other jobs (their logs were not read for this reconciliation). The commands of section 4 were not used by engineering; the commits and pushes were made by the coordinator (register ONB-76). **This document still gives no command to push.**

**Result per job against the expectations of section 5 (which are SUPERSEDED where they say otherwise).**

| Job | Section 5 expected | Actual on GitHub |
|---|---|---|
| `mypy (ACMG interpretation path)` (both configs) | green | **SUCCESS** |
| `ruff (lint, whole repository)` | green | **SUCCESS** |
| `geper/ pytest` | RED on the 17 protected ids (section 5); green with the 18 deselects (section 9) | **SUCCESS**: `6186 passed, 26 skipped, 50 deselected, 2016 warnings, 2992 subtests passed in 459.85s`; torch 2.7.1+cpu REAL (no stub), transformers 4.56.2, `verify_environment.py` 17 passed and 0 failures; the 18 protected C3 ids were deselected by explicit id and none ran; the 12 guard tests passed; the replacement harness passed (35 PASSED lines); the hygiene switches were ON (GEPER_REQUIRE_REAL_HEAVY_DEPS=1, GEPER_REQUIRE_DEPS=1, GEPER_BLOCK_NETWORK=1, GEPER_NETWORK_ALLOWED_HOSTS=postgres) and the 762 database errors did not occur; all 26 skips are allowed ones (optional enformer/borzoi packages absent, a SpliceBERT checkpoint not in the cache, a Windows path feature) |
| `kim_pipeline/ pytest` | green | **FAILURE**: 2 failed, 1447 passed (`test_job14_upload_lifecycle.py`, two tests): a GENUINE latent defect (register ONB-78): `upload_lifecycle._last_sweep` started at 0.0 and `time.monotonic()` is the host UPTIME on Linux, so on a host up for less than SWEEP_MIN_INTERVAL (600 s) the first upload-triggered sweep was skipped. FIXED in db8907f (start at -inf) with a regression test (simulated 5 s uptime, negative control) in 6bf3e7a; 12 passed locally; NOT re-run on GitHub |
| `clinical/ pytest (PostgreSQL)` | green | **FAILURE** (job 141548897495, 00:10:21Z to 00:59:51Z): `= 2 failed, 6463 passed, 12301 warnings, 1 error in 2923.70s (0:48:43) =` (the first time the clinical suite ran on GitHub, PostgreSQL 16.15 service, unprivileged runner). The 2 failures: `test_closure_data11_residual_risks.py::TestTheServerLogHoldsNoUsableToken::test_with_full_statement_and_parameter_logging_the_log_still_holds_no_token` and `test_verify_data11_http_surface.py::TestSensitiveValuesAreWhereTheyShouldBeAndNowhereElse::test_the_whole_enrolment_login_and_credential_lifecycle_with_the_server_logging_every_statement`: they start a child pytest on a throw-away server with a node id relative to the repository root while the job runs with `working-directory: clinical` (`ERROR: file or directory not found`): a test-harness cwd defect in `clinical/tests/pg_server_log.py`, NOT a product defect (ONB-84; the very tests VF-24 was about: they DID start a throw-away PostgreSQL on the runner). The 1 error: `test_w171_compose_and_secrets.py::test_ops_n10_root_owned_secret_files_never_suggest_running_the_service_as_root` needs uid 0, the unprivileged runner skipped it and `CLINICAL_REQUIRE_DB=1` turns a skip without the `LOCAL-ONLY:` prefix into a failure (ONB-85). FIXED in 82c7eb7 (the child starts at the repository root; the skip reason carries the prefix), NOT re-run on GitHub; that test can never run in the GitHub job |
| `shared/ pytest (process control)` | green | **SUCCESS** |
| `deployment files (Compose validation, slim image build)` | green | **SUCCESS** (Compose validation of all three files and profiles, guard-script tests, slim image build, unprivileged-user check, superseded-Dockerfile refusal, Chromosome Explorer tests) |
| `dependency audit (pip-audit)` | green today, time-dependent | **SUCCESS** |
| `secret scan (gitleaks)` | green with `.gitleaksignore` | **FAILURE**: 1 finding in 829 commits: `clinical/tests/test_onb_platform_no_store.py` line 61, a made-up passphrase literal written for a no-echo test in commit 35b0c31 (synthetic, not a credential; ONB-79). FIXED in db8907f (the variable renamed; the full commit-qualified fingerprint added to `.gitleaksignore`, now 10 entries, the reviewer line still BLANK); clean locally with the same pinned gitleaks 8.30.1 over this clone's 495 commits (GitHub scanned 829: this clone lacks other branches); NOT re-run on GitHub |

**Totals.** THE RUN CONCLUDED FAILURE: 6 of 9 jobs green, 3 red on genuine findings that are fixed but not re-run. The workflow, the pinned images and actions, the CPU-torch install and the explicit-id exclusion of the 18 protected tests (section 9) were exercised on a real runner. Section 9's last row ('no real GitHub run of any job'; 'whether the CI image has real torch ... is not verified') is answered: ONE run exists, and torch is real in that job.

**The skip-marker pitfall (register ONB-83).** A commit whose message contains the literal text of the CI skip marker (square-bracket skip ci) starts no workflow run, even when the text is only quoted: the push of 15e58aa started no run for that reason, and the pushes after the run (db8907f, 15e491b, 6bf3e7a, 186d038, 82c7eb7) carry the marker on purpose and started none. Whoever authorises a further run must make the head commit's message free of the marker text.

**What is NOT established and what a further run would add** (a further run is NOT authorised: tracker F-39): the three fixes confirmed on GitHub (kim, gitleaks, the clinical harness); the kim job's log for the FASTQ-to-VCF toolchain tests (register TST-N05); the nine jobs green together (register OPS-N07).
