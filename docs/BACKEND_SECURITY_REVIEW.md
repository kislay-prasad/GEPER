# Backend security review (final closure, section 9)

Scope: the code on branch `backend-gaps-closure` on top of 034cc47 plus the uncommitted final-closure work. This is an engineering review with tool runs and test evidence. It is **not** a penetration test, and nothing here is compliance/security approval.

Legend: **Verified** = a test or a tool run in this closure shows it. **Existing test** = covered by a suite that passed in the final runs; not re-read line by line here. **Open** = needs an owner decision or outside work.

| Area | Result | Evidence |
|---|---|---|
| Tenant isolation | Verified | Clinical suite (PostgreSQL 16) passed; the new portal-audit tests show a denied cross-organisation read is written under the **caller's** organisation and the owner's audit partition learns nothing (`clinical/tests/test_fc_d5_portal_read_audit.py`); worker-level cross-tenant 404 and denied-read audit (`geper/api/tests/test_e2e_fastq_to_report.py`, tenant tests) |
| Authentication / authorisation | Existing test | Role gates on approval, release, exception resolution and review submission (`test_phase_6_*`, `test_w168_review_workflow.py`, `test_identity.py`); a patient session is not a staff credential |
| Failed-login auditing | Existing test | `log_failed_login` writes the one `login_failed` row, surviving the `AuthenticationError` (`clinical/data_access.py`, IDN-09 tests) |
| Denied-access auditing | Verified | Staff report reads (earlier closure) and, now, patient-portal reads: success and denied rows, repeated reads are separate rows (D5 tests) |
| Append-only audit | Verified | `has_table_privilege('clinical_app','audit_log','UPDATE'/'DELETE')` is false (D5 test); `exception_events`, `report_returns`, `reviewer_claims`, `claim_resolutions` append-only by grant (existing migration/immutability tests); a failed audit write fails the act (D5 test with a broken audit writer) |
| Audit rows carry no content or credentials | Verified | Portal audit details are limited to an allow-list of identifier and count keys (asserted in the D5 tests); the correlation id is accepted only as a short `[A-Za-z0-9._-]` token, anything else is replaced by a fresh id |
| Input validation | Verified / existing test | `caller_manifest`: JSON object, 64 KiB cap, validated against the VCF, sample, run and reference; the removed boolean flag is a 422; submission field and QC payload validation (existing API tests); VCF parser/validator tests (Kim and engine) |
| Upload / size limits | Existing test | 64 KiB cap on structured submission fields; engine stderr bounded (4 MiB default); no multipart upload endpoint in the platform API (VCFs are referenced by path under the configured data root, `test_vcf_paths.py`) |
| SQL injection | Existing test, tool run | bandit B608 findings in `clinical/data_access.py` (33) and `geper/api/submission_store.py` (1) are **identical in count to the committed baseline** (the f-string sites compose identifiers/placeholders, values are bound parameters); none was added by this work. Not independently re-triaged site by site |
| Command execution | Verified | No `shell=True` in tracked code. The only `shell=True` sites are in `geper/hyena-dna/huggingface.py`, a **git-ignored third-party directory** that is not part of the repository (the image clones HyenaDNA at a pinned revision at build time, `Dockerfile`); bandit reports it HIGH |
| Secrets | Existing test | gitleaks job green on 034cc47; no key material in manifests; the optional HMAC key is read from `GEPER_CALLER_MANIFEST_HMAC_KEY` and never written to the manifest or the audit |
| Dependencies | **Open** | CI `pip-audit` (clinical lock, constraints) green on 034cc47. A local `pip-audit -r geper/requirements.txt` over the model stack reports 24 advisories: `torch 2.7.1` (11) and `transformers 4.56.2` (13). Fix versions are major upgrades (transformers 5.x) that change model behaviour; this work did not change them. Owner decision |
| Migration safety | Verified | No migration was added in this closure (`clinical/migrations` unchanged); the slim image runs bootstrap and all migrations (schema version 25) against PostgreSQL 16 and answers `/readyz` |
| Backup / restore | Existing evidence | Earlier closure rounds (`docs/` PG audit and rehearsal reports); not re-run here |
| Large files | Existing test | Streaming/gzip handling and truncated-gzip refusal (zero-variant preflight tests); Kim checkpoint input binding tests |
| Worker timeouts, retries, cleanup | Existing test | `INTERPRETATION_TIMEOUT_SECONDS`, retry bound and attempt limit tests (`test_job02_*`, `test_processing_handoff.py`), operator requeue not reusing stale output (`test_e2e_fastq_to_report.py`), bridge job-15 timeout tests |

## Tool results

* `ruff check` on every changed Python file: clean.
* `mypy --config-file mypy.ini`: clean (14 files); `mypy --config-file mypy-wide.ini`: clean (187 files).
* `bandit -ll` over `geper clinical shared bridge kim_pipeline` (tests excluded): 79 medium, 2 high; the two high are the git-ignored vendored file above; no finding is new relative to 034cc47 in the files this work changed.
* `pip-audit`: see Dependencies.

## Not covered

No penetration test, no fuzzing of the VCF parser beyond the existing tests, no review of the deployment network or the hospital's identity provider, and no review of secret handling in the target hosting environment.
