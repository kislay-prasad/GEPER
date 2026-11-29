# Real-S3 / Object Lock verification: what is ready, what is emulated, and the exact list the infrastructure owner must supply

**Classification: BLOCKED BY INFRASTRUCTURE.** Nothing in this document, in `docs/review/s3/` or in the tools it names has been run against Amazon S3 or
any real object store. Everything that was run used an EMULATOR (moto 5.2.6) and is labelled **EMULATED** wherever it appears. An emulator is not AWS:
it does not evaluate IAM or bucket policy, accepts a wrong `ChecksumSHA256`, accepts a raw retention shortening, and honours `BypassGovernanceRetention`
in ways AWS does not. This is not an independent assessment, not a hospital or Legal approval, and not a production validation.

Prepared by worker W6, 2026-11-29. Evidence of the emulated runs: section 5. Disaster recovery of the same store: `DISASTER_RECOVERY_RUNBOOK.md`.

## 1. What the infrastructure owner must provide (the complete list)

| # | Resource | Detail | Why |
|---|---|---|---|
| I-1 | A **disposable TEST bucket** | created WITH Object Lock enabled (cannot be added later without AWS Support) and versioning; default retention none or GOVERNANCE, never COMPLIANCE; a lifecycle rule that expires only the `final/contract-*` prefix after the test retention has passed (optional) | the contract run writes throw-away locked objects |
| I-2 | The **production-shaped bucket** (may be created later) | Object Lock at creation, versioning, Block Public Access, ownership `BucketOwnerEnforced`, SSE-KMS default, logging, no lifecycle expiry; policies from `docs/review/s3/` with the placeholders filled in | the doctor checks it read-only |
| I-3 | **IAM roles** | `application` (policy `application_principal_policy.json`); `auditor/doctor` (`auditor_doctor_policy.json`); `break-glass` (the only principal the bucket policy exempts from the delete/bypass denies; MFA required; in COMPLIANCE mode it can still delete nothing); `infrastructure-admin` (the only principal allowed to change the bucket); `dr-reader` (read-only, used by `scripts/dr_verify_artifacts.py`); optionally a separate `legal-hold` identity (a **decision**: the implemented code holds the hold permission in the application role) | proves the deny matrix with two real identities |
| I-4 | **KMS key** | customer-managed, key policy `kms_key_policy.json`, rotation on, deletion window 30 days, in the same region as the bucket; bucket key enabled | SSE-KMS default encryption; **a disabled or deleted key makes every locked object unreadable** |
| I-5 | **Region and endpoint** | the AWS region; whether traffic goes over a VPC gateway endpoint or the internet; any HTTPS proxy and its CA bundle | the application ignores `AWS_ENDPOINT_URL*` by design (VF-11), so a VPC endpoint must be reachable at the standard regional name |
| I-6 | **Credentials for the test window** | short-lived credentials (role assumption) for the application role and the auditor role, issued by the owner; never pasted into chat or committed | the tools read the standard AWS credential chain |
| I-7 | **An approved test window** and a named person present | the run creates objects that cannot be removed before their retention date (GOVERNANCE: removable with the break-glass bypass; COMPLIANCE: removable by nobody) | change control |
| I-8 | The **lock-mode and staging-retention decisions** | founder with Legal/Privacy (`RPT01_D07_LOCK_MODE_COMPARISON.md`, `RPT01_D07_STAGING_RETENTION_PROPOSAL.md`) | the COMPLIANCE run is irreversible; do it last and only after the decision |
| I-9 | A **replicated or backed-up copy** of the bucket (for DR item R-7) | S3 replication or AWS Backup for S3 into a second bucket | decides whether version ids survive a copy |

## 2. The single command, step by step (nothing here has been run against AWS)

```
# 0. environment: ordinary AWS credential chain; AWS_ENDPOINT_URL and AWS_ENDPOINT_URL_S3 must be UNSET (the tool refuses otherwise)
export AWS_PROFILE=...   # or role credentials; the region via --region

# 1. READ-ONLY doctor (auditor role). Creates nothing. Exit 0 pass, 1 a check failed, 4 some checks unreadable (the missing IAM action is named)
python scripts/run_artifact_store_contract.py doctor --bucket TEST_BUCKET --region REGION \
    --expect-lock-mode GOVERNANCE --staging-days N --simulate-role-arn APPLICATION_ROLE_ARN --evidence-file doctor_test.json

# 2. the provider contract + enforcement probes, as the APPLICATION role, on the TEST bucket, GOVERNANCE, 2-day throw-away locks
python scripts/run_artifact_store_contract.py contract --bucket TEST_BUCKET --region REGION --lock-mode GOVERNANCE \
    --confirm-disposable-bucket TEST_BUCKET --retention-days 2 --evidence-file contract_gov.json

# 3. once, with the break-glass-free application role, the three expected-refused deletes (each EXPECTED to answer AccessDenied):
python scripts/run_artifact_store_contract.py contract ... --include-denied-delete-probes

# 4. the production-shaped bucket, read-only: python scripts/run_artifact_store_contract.py doctor --bucket PROD_BUCKET ...
# 5. only after the lock-mode decision, and only if COMPLIANCE is the chosen mode: the same contract with --lock-mode COMPLIANCE --allow-compliance-irreversible
```

**What `contract` creates and cleans.** About 25 object versions under `<prefix>/final/contract-<random>/`, each locked until now + `--retention-days`
(1 to 30; the repository's own contract uses 2040 and is therefore never used against a real bucket). It cleans nothing and deletes nothing itself: the
store interface has no delete method and the tool calls none, except the three opt-in probes that attempt a delete on an object this very run wrote, expecting
refusal. The one thing it undoes is a legal hold it placed (it releases every hold still ON under its own prefix and reports the count). It refuses to run unless
`--confirm-disposable-bucket` repeats the bucket name, refuses COMPLIANCE without `--allow-compliance-irreversible`, refuses an ambient endpoint, and its
preflight refuses a bucket without versioning and Object Lock.

**Preflight of the doctor** (also run first by `contract`): bucket exists and region; versioning Enabled; Object Lock enabled and the default retention's mode and days
against `CLINICAL_ARTIFACT_LOCK_MODE` and the staging days; Block Public Access (four settings); ownership controls; default encryption is SSE-KMS with a named key and the key is
`Enabled`; the bucket policy denies insecure transport, version deletion and governance bypass for every principal, and allows no foreign principal; no lifecycle rule that
expires or transitions; access logging; replication (informational); optionally the IAM policy simulation of the application role (delete, bypass and bucket administration must not be allowed).

## 3. What only the real service can show (the blocked list), and the probe that will show it

| ID | Property | Emulator result (EMULATED) | Probe on the real bucket |
|---|---|---|---|
| R-1 | S3 itself refuses a write whose body does not match `ChecksumSHA256` (`BadDigest`) | accepted | `probe.wrong_checksum_refused` |
| R-2 | COMPLIANCE: nobody, including the account owner, can shorten or remove; GOVERNANCE: shortening needs `s3:BypassGovernanceRetention`, which the application lacks | a raw `put_object_retention` shortening is accepted | `probe.raw_shortening_refused`, `probe.version_delete_*` |
| R-3 | The deny matrix of the application policy and bucket policy (delete, bypass, bucket administration, unversioned read, write without a lock mode) | no IAM evaluation | doctor `--simulate-role-arn`; probes `unversioned_read_refused`, `put_without_lock_header_refused`, the three delete probes |
| R-4 | The calls the code makes are exactly covered by `application_principal_policy.json` (in particular: does `head_object` need `s3:GetObjectRetention` and `s3:GetObjectLegalHold` to return the lock headers, and does `ListBucketVersions` honour the `s3:prefix` condition) | not evaluated | the contract run as the application role: any missing action shows as `ArtifactStoreUnavailable (AccessDenied)` naming the operation |
| R-5 | KMS: SSE-KMS default encryption works with the key policy and no SSE headers from the client; `kms:ViaService` condition holds; what a disabled key does to reads | not modelled | contract run + doctor `kms.key_state`; a disable/enable of the TEST key is a separate approved step |
| R-6 | **A retain-until date is kept to the whole second** (the data layer's `retention_short` comparison used sub-second precision; fixed here by comparing whole seconds, a change made without S3 evidence) | moto keeps or truncates depending on its mode | confirm on the contract run that `head.retain_until == requested` (the contract asserts equality; the runner now requests whole seconds) |
| R-7 | **Whether replication / AWS Backup / a copy preserves version ids** (the database pins them; V3 found a manual copy changes them) | a copy changes them | I-9, then `scripts/dr_verify_artifacts.py verify` against the replica; if they differ, `remap-plan` |
| R-8 | Read-after-write of the version id relied on by `verified_put`; throttling (`SlowDown`) and timeouts all map to `ArtifactStoreUnavailable` | single-process emulator | the contract run under realistic network; the retry policy is the boto3 default and is not tuned |
| R-9 | Lifecycle: delete markers are not protected by a lock | not configured | the doctor reports any expiring rule |
| R-10 | VPC endpoint / proxy / TLS 1.2 minimum condition in the bucket policy | plain HTTP loopback | the contract run through the production network path |

## 4. What was changed in the code and why (VF-11 and the runner)

* `clinical/artifact_store.py`: the S3 client ignores every configured endpoint; `settings_from_environment` refuses `AWS_ENDPOINT_URL` / `AWS_ENDPOINT_URL_S3`; start-up
  (`clinical/app.py` import) and `/readyz` (`artifact_store_misconfigured`) refuse them when the store is configured; the single test-only override
  `CLINICAL_ARTIFACT_S3_TEST_ENDPOINT_URL` is refused unless the module pin `TEST_ENDPOINT_OVERRIDE_ENABLED` is True (production default False, no environment variable can set it, only
  the conftest fixture `emulated_s3_endpoint_pin` and tests set it), accepts only a loopback URL, and marks the recorded store identity `s3-emulated:`.
* `clinical/data_access.py` (one line): `reconcile_final_artifacts` compares the retention date to whole seconds.
* `clinical/tests/artifact_store_contract.py`: honours `CLINICAL_CONTRACT_RETENTION_DAYS` (whole-second dates), set only by the runner.
* `scripts/run_artifact_store_contract.py`: rewritten into the `doctor` and `contract` commands above. `scripts/dr_verify_artifacts.py`: disaster recovery (separate document).

## 5. Evidence of the emulated runs (2026-11-29, EMULATED: moto 5.2.6, scratch PostgreSQL 16.15)

| Run | Result |
|---|---|
| `clinical/tests/test_w6_s3_endpoint_selection.py` (VF-11, no network) | 24 passed; negative controls: removing the settings refusal (6 failed), the client's endpoint ignore (1), the default-False pin (4), the loopback check (5), the readyz check (1) |
| `clinical/tests/test_w6_s3_policy_and_calls.py` (calls derived from the AST of `S3ObjectStore`; policies run through a local evaluator) | 46 passed; negative controls: an allowed `DeleteObjectVersion` (1 failed), a missing `PutObjectRetention` (2), a dropped bypass deny (1), an inverted TLS rule (6), a broken SSE guard (3), a new `delete_object` call in the code (3) |
| `scripts/run_emulated_s3_checks.sh`, in-process moto (`clinical/tests/w6_emulated_s3_checks.py`, `w6_dr_checks.py`) | 91 passed (contract x2 modes; immutability, retention, legal hold, error injection on every code path; the doctor against bare and fully configured buckets; runner refusals; the shipped policies accepted by moto IAM; the DR tool) |
| the repository runner `contract` against a moto SERVER, both modes, with the three delete probes | 9 contract tests passed per mode; probes: the emulator-known differences reported as WARN with the stated reason, none as FAIL |
| V3's 46 moto tests (`docs/review/verification_probes_v3/v3_moto_contract_tests.py.txt`), re-run on the final code against the moto server | 48 passed (its production-configuration test was re-authored for VF-11, and two negative tests were added) |
| Policy validation tools: moto IAM `create_policy` and `put_bucket_policy` accept the shipped files and reject a broken one; **parliament 1.6.4** (AWS IAM linter, temp venv) on the placeholders-filled files: `application_principal_policy.json` 0 findings, `auditor_doctor_policy.json` 0 findings, `kms_key_policy.json` only the expected `RESOURCE_STAR` (a key policy's `Resource: *` is the key itself) and one `PERMISSIONS_MANAGEMENT_ACTIONS` note, `bucket_policy.json` only linter typing notes (it types `"1.2"` for `s3:TlsVersion` as a string and lacks the key for two unrelated actions). **AWS Access Analyzer / the IAM policy simulator were NOT run (no account)** | 
| Existing D-07 suites after the changes (`test_stab_d07_final_artifact_gate`, `test_stab_d07_artifact_store`, `test_stab_rpt01_final_report`) | 82 passed |

**Error injection that the emulator CAN show** (client wrapper returning what a failing or lying service returns), per lock mode: a checksum refused by the server (`BadDigest`); no version id and `null`
version id; a version id naming another object (read-back hash mismatch) and a non-existent version; a truncated body and a flipped bit on read and on read-back; throttling, internal error, timeout,
access denied on every operation (always `ArtifactStoreUnavailable`, never the AWS message); a shorter retention (refused by the client before any request); a legal hold (blocks removal even with the bypass flag, independent of retention); listing
pagination with a failure mid-listing. Each is an asserted test in `w6_emulated_s3_checks.py`.

## 6. Who does what

| Step | Owner | Evidence returned to GEPER engineering |
|---|---|---|
| I-1 to I-9 | cloud account owner / infrastructure, with the security officer | the resource ARNs (not secrets) and the approved window |
| Doctor, contract, probes | infrastructure owner, engineer present | the three `--evidence-file` JSON files and the console output |
| Lock-mode, retention, legal-hold identity | founder with Legal/Privacy | the written decision |
| Closing RPT-01's real-bucket item | GEPER engineering after the evidence | an update of the register; until then RPT-01 stays FIXED, NOT VERIFIED |
