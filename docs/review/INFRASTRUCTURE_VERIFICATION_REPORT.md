# Infrastructure verification report: Docker builds, Compose, CI, deployment package

Date of the runs: 2026-11-28 (UTC 22:44 to 23:20). Working tree: branch `c3-ps1-assembly-identity`, HEAD `903cade`, about 430 uncommitted paths (the
snapshot used for the CI reproduction was taken from `git ls-files -co --exclude-standard`, i.e. what a commit of the working tree would contain).
Worker: verification worker V2. Scope: OPS-N01, OPS-N03, OPS-N04, OPS-N05, OPS-N07, OPS-N13, OPS-N14, TST-N05, TST-N06, TST-N07, TST-N11.

Nothing here is an independent assessment, a hospital, DBA, clinical or legal approval, or a GitHub Actions result. Everything marked "reproduced
locally" ran in a local container (or on the local Docker daemon), not on GitHub. Scratch PostgreSQL only (port 54362). No image was pushed anywhere.

## 1. Summary table

| ID | Classification | One-line evidence |
|---|---|---|
| OPS-N01 | FIXED AND VERIFIED for the credential half (secret delivery and engine-environment scrub). Non-root half is NOT DONE (founder decision) and stays OPEN | Real containers: worker mounts the DSN as a file secret, its PID 1 environment holds only `CLINICAL_WORKER_DSN_FILE`, the real worker connected to the database through it, a child started with the worker's `engine_environment()` carries no credential-like variable; 53 tests incl. the end-to-end one pass inside the image. The processing containers run as root (`uid=0`, no `USER`); the clinical image runs as 10001 |
| OPS-N03 | FIXED AND VERIFIED | Image built; `/app/geper/hyena-dna` is byte-identical (751 files, `diff -r`) to a fresh fetch of `d553021b...`, no `.git`, `standalone_hyenadna.py` present; build log shows `fetch ... d553021b...`, `HEAD is now at d553021` |
| OPS-N04 | FIXED AND VERIFIED for what it claims (digest, pip pin, constraints). Full hashed lock stays NOT DONE | Base `python:3.12-slim-bookworm@sha256:782412e8...` pulled by digest (registry confirms it); `pip==26.3` in the image; 15 of 15 `==` pins of `geper/requirements.constraints.txt` equal the installed versions; build used `-c`. 105 of 120 installed packages are not covered by the constraints file and no package is hash-pinned |
| OPS-N05 | FIXED AND VERIFIED (limits are applied; the numbers remain unmeasured starting points) | `docker compose config` renders mem/swap/cpus/pids for all 11 services of 3 files; running containers show the limits in `docker inspect` and in the cgroup files (e.g. clinical-api 1 GiB, memsw 1 GiB, pids 256, cpu quota 1.0) |
| OPS-N07 | FIXED BUT NOT VERIFIED (not run on GitHub). Local reproduction found three jobs that would go RED, see section 5 | Both action SHAs exist and equal the tags; postgres and python digests exist; gitleaks is pinned by tag only; mypy x2, kim, shared, deployment-files, dependency-audit reproduced green; ruff, geper, secret-scan reproduced red |
| OPS-N13 | FIXED AND VERIFIED (with a stand-in for the postgres test service, see 3.4) | Guard container: clean real checkout exit 0; planted secret file exit 1 naming only the path; with Compose `depends_on`, `clinical-test` is "not started: condition service_completed_successfully not met" |
| OPS-N14 | FIXED AND VERIFIED | Real `docker build` of `clinical/Dockerfile` without the build-arg: exit 1 at the guard (`SUPERSEDED` message); the CI step reproduced |
| TST-N05 | FIXED BUT NOT VERIFIED on GitHub; reproduced locally in a container | `python:3.12-slim-bookworm` + the job's steps: bwa 0.7.17-7+b2 (== Dockerfile pin), freebayes 1.3.6-2, minimap2 2.24; `1396 passed, 3 skipped`; negative control: with `KIM_REQUIRE_TOOLS` and the tools absent the test fails |
| TST-N06 | FIXED BUT NOT VERIFIED on GitHub (defect found and fixed here, see 6.2). Reproduced locally in the CI container | Before: with the three switches ON, in the CI package set, 16 tests ended with a teardown error for an unmocked network call. After the test-only fix: 0 network attempts in the full job run (`1 failed, 5915 passed, 17 errors`, the 17 are the C3 finding, the 1 is the probe-file import check) |
| TST-N07 | FIXED BUT NOT VERIFIED on GitHub; reproduced locally | `-c pytest.ini` deselects 32 opt-in tests; the bridge tests run and pass (25 passed lines) in the job reproduction; the job as a whole is red for other reasons (TST-N06, C3 finding) |
| TST-N11 | FIXED BUT NOT VERIFIED on GitHub; reproduced locally | mypy strict scope 14 files clean, wide scope 181 files clean, canary reports a type error; ruff 0.16.1: clean except 13 findings in 5 untracked files other workers are creating now (list in 5.3) |

Cross-cutting findings that are not one of my issues but surfaced here and need the lead (details in section 6):

1. The protected C3 full-engine tests error with real torch (CI environment): `SignoffError: sample_identity_missing`. 17 errors in the geper CI job.
2. New files of other workers fail the existing guards: `ruff` (13 findings) and `test_api_imports_are_declared` (`boto3` in `v3_probe_rpt_chain.py`).
3. `gitleaks` on history finds 5 items (two C2 test fixtures); the working tree adds 3 (test credentials). The secret-scan job would be red on its first run.
4. Documentation gap: the processing containers (root, `cap_drop: ALL`) cannot read a 0600 secret file owned by uid 10001.

## 2. Environment, and the changes I made to the sandbox

* Docker 29.10.0, Compose v5.7.1. The lead's daemon used the `vfs` storage driver, which stores every layer as a full copy: building the 4.2 GB processing
  image would not have fitted in about 14 GB. I restarted the daemon with `--storage-driver overlay2 --data-root /tmp/dockerd_root/data2` (everything
  else as the lead had it; log `/tmp/dockerd_root/log2.txt`) and deleted the old `vfs` data root. The daemon is still running and now holds no images.
* The sandbox proxy intercepts TLS, and plain HTTP through it answers 405. Builds therefore used `--network host`, `--build-arg HTTPS_PROXY=...`
  (not `HTTP_PROXY`), and a harness-only base image `geper-harness-base:pinned` = `FROM python:3.12-slim-bookworm@sha256:782412e8...` plus the proxy CA,
  a `/etc/pip.conf` `cert=` line and a `/etc/gitconfig` `sslCAInfo`. It was passed with `--build-arg PYTHON_IMAGE=geper-harness-base:pinned`.
  Consequence: the repository's own `ARG PYTHON_IMAGE` default was not what was pulled in the build; the digest was verified separately
  (registry `HEAD` returns 200 for `sha256:782412e8...`, and `docker pull python:3.12-slim-bookworm@sha256:782412e8...` succeeded). The built images contain
  the extra CA file and `/etc/pip.conf`/`/etc/gitconfig`, which the repository's Dockerfiles do not create.
* Docker Hub anonymous pulls: the python image and `ghcr.io/gitleaks/gitleaks:v8.30.1` were pulled; `postgres:16@sha256:f1c3376c...` and `hello-world`
  answered `toomanyrequests: You have reached your unauthenticated pull rate limit`. Not retried in a loop. The postgres digest was confirmed to exist
  through the registry API (`HEAD ... /manifests/sha256:f1c3376c...` returns 200 `application/vnd.oci.image.index.v1+json`).
* Compose overrides for the sandbox live in the scratchpad (`override.clinical.yml`, `override.processing.yml`, `override.test.yml`): host networking,
  other ports (18062, 18063), a stand-in for the postgres test service. No repository file was changed for this.
* At the end: all containers, images, volumes and build cache removed (`docker system df` shows zero), scratch databases dropped, secrets directory deleted.
  Free disk afterwards 23 GB.

## 3. Docker images

### 3.1 Every Dockerfile the repository defines

| File | Result |
|---|---|
| `Dockerfile` (processing/engine, `geper:latest`) | BUILT (both stages), about 5 minutes, id `sha256:8963754fe23a...`, 4.23 GB, 120 pip packages |
| `Dockerfile.bridge-ready` (`FROM geper:latest`) | BUILT on top of the above, id `1740ddfeae57`, same 4.23 GB (adds one script) |
| `clinical/Dockerfile.slim` target `runtime` | BUILT, id `a86442f145ad...`, 285 MB, `User=10001:10001`, `pip check`: "No broken requirements found" |
| `clinical/Dockerfile.slim` target `test` | BUILT, id `c426e0da6fea...`, 299 MB, `pip check` clean |
| `clinical/Dockerfile` (legacy) | REFUSES to build, proven with a real `docker build` (3.3) |
| `geper/hyena-dna/Dockerfile` (vendored upstream, `FROM nvcr.io/nvidia/pytorch:22.07-py3`, GPU, compiles flash-attention) | NOT BUILT: not part of any compose file or of the shipped image (the runtime image copies the source only), needs the NVIDIA registry and a GPU toolchain; out of scope |

Logs (scratchpad `v2/`): `build_processing.log`, `build_slim_runtime.log`, `build_slim_test.log`, `legacy_refuse.log`.

### 3.2 What was inspected in the processing image (OPS-N03, OPS-N04)

* Base: `python:3.12-slim-bookworm@sha256:782412e85d0f0984994c290652577d4018aff08145c85b262bb63dc0c7522254` (124 MB), identical to the digest pinned in
  `Dockerfile`, `clinical/Dockerfile.slim` and the workflow. Python 3.12.14, `pip 26.3` (as the Dockerfile pins).
* Constraints: installed with `-c /tmp/geper-constraints.txt` for `geper/requirements.txt` and `kim_pipeline/requirements.txt`. All 15 `==` entries
  (fastapi 0.141.1, starlette 1.8.0, uvicorn 0.52.4, pydantic 2.14.1, pydantic-core 2.50.1, requests 2.34.2, certifi 2026.10.18, charset-normalizer 3.5.3,
  idna 3.20, urllib3 2.8.0, pillow 13.0.0, reportlab 5.1.2, pyyaml 6.0.3, psycopg 3.3.5, psycopg-binary 3.3.5) equal the installed versions.
  torch/torchvision/torchaudio are `2.7.1+cpu` / `0.22.1+cpu` / `2.7.1+cpu`; transformers 4.56.2; enformer-pytorch 0.8.12; borzoi-pytorch 0.5.1; mmsplice 2.4.0
  (hash-checked install, `--require-hashes`).
* HyenaDNA (OPS-N03): build step `git init /opt/hyena-dna-src && git fetch --depth 1 ... d553021b483b82980aa4b868b37ec2d4332e198a && git checkout --detach FETCH_HEAD`;
  log: `* branch d553021b... -> FETCH_HEAD`, `HEAD is now at d553021 Merge pull request #32 from jondeaton/dev`. `geper/models/hyenadna.py:80`
  `_HYENADNA_REPO_COMMIT` is the same SHA. I fetched that commit independently and `diff -r` against `docker cp` of `/app/geper/hyena-dna` is empty
  (751 files); no `.git` directory anywhere under the image's `/app`.
* Shipped tools: `bwa=0.7.17-7+b2`, `samtools=1.16.1-1`, `bcftools=1.16-1`, `tabix=1.16+ds-3`, `libhts3=1.16+ds-3` (equal to the Dockerfile pins and
  to what the CI jobs read from it), freebayes `v1.3.10` compiled from the tag.
* Not pinned at build time (accurate list, none new): builder-stage `apt-get install` of build tools and of the freebayes dependencies (floating Debian
  bookworm), runtime `git` and `git-lfs`, `libcurl4 ...` (floating), freebayes by TAG `v1.3.10` (a movable ref, with its submodules at the commits the tag records),
  `intervaltree~=3.1.0` (a range), and every transitive Python dependency outside the 15-line constraints file (105 of 120 packages, none hash-pinned).
  No `git clone` of a branch HEAD and no `curl`/`wget` download exists in the log other than the above.
* `pip check` inside the build prints four lines (`mmsplice 2.4.0 requires cyvcf2 / kipoiseq / pyranges, which is not installed`, installed with
  `--no-deps` on purpose and documented in the Dockerfile; and `borzoi-pytorch 0.5.1 has requirement transformers>=4.57.6, but you have 4.56.2`, the
  documented accepted conflict). The step is `pip check || echo ...`, so it can never fail the build; the echoed text mentions only the borzoi conflict.
  A new, unknown conflict would pass silently. Suggestion (not applied): compare the output with an expected list instead of `|| echo`.
* The processing image has no `USER` (root) and no `HEALTHCHECK` of its own (Compose supplies the health checks).

### 3.3 OPS-N14: the legacy Dockerfile

```
docker build --network host --build-arg BASE_IMAGE=python:3.12-slim-bookworm@sha256:782412e8... -f clinical/Dockerfile -t geper-legacy-probe:refuse .
#6 ERROR: process "/bin/sh -c if [ \"$I_UNDERSTAND_THIS_IS_SUPERSEDED\" != \"1\" ] ... exit 1 ..." did not complete successfully: exit code: 1
1.356 clinical/Dockerfile is SUPERSEDED and weaker than clinical/Dockerfile.slim (root, no file secrets, no log redaction). ...
exit=1; no image was created
```
Without `--build-arg BASE_IMAGE`, the default `geper:latest` is the processing image and the build fails earlier only if that image is absent; with it present the
same guard instruction is the first one after `FROM`. The CI step (`docker build ... empty-context`) was also run and passes (`SUPERSEDED` appears in the log).
The positive path (`--build-arg I_UNDERSTAND_THIS_IS_SUPERSEDED=1`) was not built (not needed to prove the refusal).

## 4. Running what was built

### 4.1 Clinical stack (OPS-N01 delivery side, OPS-N05, migrations, health)

Real `docker compose -f docker-compose.clinical.yml -f override.clinical.yml up clinical-api` against the scratch PostgreSQL (database `clinical_v2`),
secrets created by the repository's own `scripts/clinical-secrets.sh --dir <outside the repo> --db-host 127.0.0.1` (all `ok`, modes 600):
* `clinical-init` ran `python -m clinical.bootstrap && python -m clinical.migrate --migrate && --verify` from the image: roles created, `applied: 1..23`,
  `pending: (none)`, `version: 23`, `verdict: OK` (the repository has 23 migration files).
* `clinical-api` healthy; `GET /healthz` -> `200 {"status":"alive"}`; `GET /readyz` -> `200 {"status":"ready","database":"ok","schema":"ok"}`.
* `docker inspect`: `User=10001:10001`, `ReadonlyRootfs=true`, `CapDrop=[ALL]`, `no-new-privileges:true`, Memory 1073741824, MemorySwap 1073741824, NanoCpus
  1000000000, PidsLimit 256. Inside: `id` = `uid=10001(clinical)`, capabilities all zero, `touch /app/x` -> `Read-only file system`, `/tmp` writable (tmpfs).
  cgroup files: `memory.limit_in_bytes 1073741824`, `memory.memsw.limit_in_bytes 1073741824`, `pids.max 256`, `cpu.cfs_quota_us 100000`.
* `/run/secrets` holds exactly the three secrets the API is given (`clinical_web_dsn`, `clinical_auth_dsn`, `clinical_totp_secret_keys`). The `*_FILE` variables
  point at them; the entrypoint then exports the values into the uvicorn process (its `/proc/1/environ` contains `CLINICAL_WEB_DSN`, `CLINICAL_AUTH_DSN`,
  `CLINICAL_TOTP_SECRET_KEYS`). That is how the clinical service has always worked; OPS-N01 concerns the processing worker and its engine subprocess. A
  `docker exec` shell does not see them.

### 4.2 Processing stack (OPS-N01 engine half, OPS-N05)

Real `docker compose -f docker-compose.processing.yml -f override.processing.yml up` with the built `geper:latest`:
* `processing-api`, `processing-worker`, `processing-retry-worker` all `healthy` (the heartbeat healthchecks work), the worker logs `DataAccess initialized for
  clinical records and exceptions` (it connected to the database as `clinical_worker` through the file secret) and `Starting interpretation worker loop`.
* Limits in `docker inspect`: api 2 GiB / 1 cpu / 512 pids; worker 24 GiB / 2 cpus / 2048 pids; retry worker 1 GiB / 0.5 cpu / 256 pids; worker cgroup files show
  25769803776 / 2048 / quota 200000.
* Secret handling: `/run/secrets/clinical_worker_dsn` exists only in the two workers (`ls /run/secrets` fails in the API). The worker's PID 1 environment names
  only `CLINICAL_WORKER_DSN_FILE`; no DSN value is in `/proc/1/environ`. A probe run with `docker exec` inside the worker (script
  `engine_probe.py`): after the worker's own `load_secret_files()` the process has `CLINICAL_WORKER_DSN` (the worker needs it) and `CLINICAL_WORKER_DSN_FILE` is
  gone; the environment `submission_worker.engine_environment()` hands to the engine contains the `GEPER_*` settings, `BIJ_AI_CLI_PATH`, `PATH`, `PYTHONPATH`, `HOME`, `LANG` and similar, and no name
  that contains DSN, PASSWORD, SECRET, `CLINICAL_` or DATABASE_URL; a real child started with that `env=` confirmed the list; the source passes
  `env=engine_environment()` to `spawn_tracked`.
* End to end in the image: `pytest -c pytest.ini api/tests/test_ops_n01_engine_environment.py api/tests/test_processing_services.py` inside `geper:latest`
  against the scratch database: 53 passed, 1 failed. The failure (`test_the_blast_policy_reaches_only_the_submission_worker...`) reads
  `/app/.env.processing.example`, which `.dockerignore` (`.env.*`) keeps out of the image on purpose: an artefact of running repository tests inside the
  image, not a product defect (the file exists in the repository).
* The containers run as root: `Config.User` is empty, `id -u` = 0, `ReadonlyRootfs=false`. Only `cap_drop: ALL` and `no-new-privileges` apply. This is
  the register's "NOT DONE (founder decision plus an image change)", confirmed.
* A finding from getting the worker to start: with the secret file owned by uid 10001 (what the clinical stack needs and what `clinical-secrets.sh` tells you to
  `chown` to) the worker refuses to start: `secret_file_unreadable: CLINICAL_WORKER_DSN_FILE points at a file that is missing or unreadable` and restarts in a loop.
  Root without `CAP_DAC_OVERRIDE` (all capabilities are dropped) cannot read another user's 0600 file. It works when `clinical_worker_dsn` is owned by root
  (mode 600) while the other secrets stay owned by 10001. Nothing in `docs/PROCESSING_DEPLOYMENT.md` says this. Not a code defect; an operator trap. Suggested
  documentation line: "`clinical_worker_dsn` must be readable by the processing containers' user (root today); keep it owned by that user".

### 4.3 OPS-N13: the test guard

* Guard alone (`docker compose --profile test run --rm --no-deps clinical-test-guard`, project directory = a copy holding only the compose file): clean tree exit 0;
  a file `secrets/clinical_web_dsn` -> `REFUSING to start the clinical test runner: a secret file is inside the checkout it mounts: /repo/secrets/clinical_web_dsn`
  exit 1; `secrets/postgres_password` the same. Only the path is printed, not the content.
* The real working tree mounted read-only at `/repo`: `docker compose ... --profile test up clinical-test`: guard exits 0, the stand-in database becomes healthy,
  `clinical-test` starts as 10001 on a read-only mount and its command (`pytest clinical/tests/test_ops_n05_n13_n14_deployment_files.py`) passes: 31 passed.
* With the planted secret file in the mounted directory: `Container geper-clinical-clinical-test-guard-1 Error service "clinical-test-guard" didn't complete
  successfully: exit 1` and `Container geper-clinical-clinical-test-1 not started: condition "service_completed_successfully" of service "clinical-test-guard"
  not met`; `docker ps -a` shows `clinical-test-1 Created` (never started), exit code of `up` 1.
* Caveat: `clinical-test-db` (postgres) could not be pulled (rate limit), so the override replaces it with the clinical image running a sleep and a trivial
  healthcheck; the database for the tests was the scratch cluster. The mount itself is, as the register says, deliberately not narrowed.

### 4.4 OPS-N05 rendered limits (`docker compose config --format json`, all profiles)

| File | Service | mem = swap | cpus | pids | user |
|---|---|---|---|---|---|
| docker-compose.yml | geper | 24 GiB | 2 | 2048 | root |
| docker-compose.processing.yml | processing-api | 2 GiB | 1 | 512 | root |
| | processing-worker | 24 GiB | 2 | 2048 | root |
| | processing-retry-worker | 1 GiB | 0.5 | 256 | root |
| docker-compose.clinical.yml | clinical-api | 1 GiB | 1 | 256 | 10001 |
| | clinical-db | 2 GiB | 1 | 256 | (postgres image default) |
| | clinical-init | 512 MiB | 1 | 128 | 10001 |
| | clinical-provision | 512 MiB | 1 | 128 | 10001 |
| | clinical-test | 2 GiB | 1 | 512 | 10001 |
| | clinical-test-db | 1 GiB | 1 | 256 | (postgres image default) |
| | clinical-test-guard | 64 MiB | 0.25 | 32 | 10001 |

`docker compose config -q` succeeds for all three files (all profiles); no processing service carries `CLINICAL_DSN` / `CLINICAL_WORKER_DSN` by value (grep rc 1).
Sizes are unmeasured starting points; no out-of-memory behaviour was exercised.

## 5. CI

### 5.1 The remote history (evidence about the OLD commit only)

GitHub MCP, read only: `kislay-prasad/GEPER` has 681 workflow runs. The newest, run 45559393748 (run number 672, push to `master`, 2026-11-25 06:16 to 06:33),
head commit `903cade77dd67eace49a7312b5221d84c4715025` (which is the local HEAD, so none of the roughly 430 uncommitted paths has ever run), concluded `success` with
exactly five jobs: `kim_pipeline/ pytest`, `shared/ pytest (process control)`, `geper/ pytest`, `mypy (ACMG interpretation path)`, `clinical/ pytest (PostgreSQL)`;
their steps use `actions/checkout@v4`/`setup-python@v5`, i.e. the OLD workflow. None of the new jobs (ruff, deployment-files, dependency-audit, secret-scan), the wide
mypy, the pinned actions or the new steps ever ran on GitHub. This says nothing about the current files.

### 5.2 Static checks of the current `.github/workflows/pytest.yml`

* Parses with PyYAML; nine jobs: mypy, ruff, geper-tests, kim_pipeline-tests, clinical-tests, shared-tests, deployment-files, dependency-audit, secret-scan.
  (`actionlint` was not installed; no structural linter other than YAML parsing and the repository's own tests was run.)
* Every `uses:` is pinned to a 40-hex SHA: `actions/checkout@11bd7190...` and `actions/setup-python@a26af69b...`. Both SHAs exist and are exactly the
  commits the tags `v4.2.2` and `v5.6.0` point to (`git ls-remote https://github.com/actions/checkout.git refs/tags/v4.2.2*` and the same for setup-python).
  The GitHub MCP could not read those two repositories (restricted to this repository), hence `ls-remote`.
* Image digests: `python:3.12-slim-bookworm@sha256:782412e8...` and `postgres:16@sha256:f1c3376c...` both exist in Docker Hub. `ghcr.io/gitleaks/gitleaks:v8.30.1`
  exists (digest `sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f`) but the workflow pins it by TAG, not digest, unlike the register's
  "containers by digest". Suggestion: use `gitleaks:v8.30.1@sha256:c00b6bd0...`.

### 5.3 Local reproduction, job by job (reproduced locally in a container, not on GitHub)

Method: tree snapshot (`git ls-files -co --exclude-standard`, 1224 files) copied to a clean directory; each job's `run:` blocks extracted from the YAML by script
(`extract.py`, `bash -e` per step, the job's `env:` and `working-directory:` honoured), run in a container of the job image (the pinned python digest plus the harness
CA layer) with `--network host`. `uses:` steps replaced by the mounted tree. Deviations, each necessary: PostgreSQL service replaced by the scratch cluster
(DSN rewritten), `--network host`, pip reaches the network through the sandbox proxy, `deployment-files` ran on the host daemon with the harness build args.
Logs: scratchpad `v2/ci/<job>.log`.

| Job | Result | Detail |
|---|---|---|
| mypy | GREEN | strict scope `Success: no issues found in 14 source files`; wide scope `no issues found in 181 source files`; canary reports `Incompatible return value type` |
| ruff | RED | 13 findings (3 F401, 10 F841) in 5 UNTRACKED files created by other workers during this sprint: `geper/api/tests/v3_probe_rpt_chain.py` (7), `clinical/tests/test_verify_data11_tenant_matrix.py` (2), `..._pooling_and_transactions.py` (2), `..._privileges_and_bypass.py` (1), `..._http_surface.py` (1). With those five files excluded: `All checks passed!` (ruff 0.16.1). The canary step (B006 mutable default) reports a finding (armed) |
| geper-tests | RED (first run; after the TST-N06 fix 1 failed + 17 errors, section 6.2) | `1 failed, 5915 passed, 26 skipped, 32 deselected, 33 errors in 661 s`. The 32 deselected prove `-c pytest.ini` works; `verify_environment.py` printed PASS lines and WARN for CUDA, BLAST+, disk (no FAIL); torch `2.7.1+cpu`, no CUDA packages. 25 bridge tests passed. The red items: (a) 17 errors in `test_c3_grch37_full_engine.py` (section 6.1); (b) 16 errors at teardown from the TST-N06 network guard (section 6.2); (c) 1 failure `test_api_imports_are_declared` because the untracked `v3_probe_rpt_chain.py` imports `boto3`/`botocore` |
| kim_pipeline-tests | GREEN | htslib pins read from the Dockerfile and checked with dpkg-query; bwa `0.7.17-7+b2 == Dockerfile pin`; freebayes 1.3.6-2 (Debian, NOT the shipped v1.3.10, as the workflow says), minimap2 2.24; `KIM_REQUIRE_TOOLS=bwa,minimap2,freebayes,samtools,bcftools,tabix`; `1396 passed, 3 skipped, 399 subtests` (skips: two need `blastn`, which is deliberately not installed, and one needs the `build` package, a new skip that this job does not guard) |
| clinical-tests | install GREEN, suite not run | `requirements-dev.lock` installs; `pytest --collect-only`: 4797 tests collected. The full suite was left to the lead as instructed |
| shared-tests | GREEN | `32 passed, 4 skipped` (before my new test file existed in the snapshot) |
| deployment-files | GREEN | compose `config -q` x3; the `OPS-N01` grep and the `OPS-N05` limits script; `bin/guard-tests.sh` `passed=46 failed=0`; slim image build; `id -u` = 10001 and the import check; legacy refusal (`SUPERSEDED` in the log); `node --test` 29 pass 0 fail |
| dependency-audit | GREEN | `pip-audit==2.10.1 --no-deps --disable-pip -r` for the two clinical lock files and the constraints file: `No known vulnerabilities found` x3 (it queried the real PyPI vulnerability service through the proxy) |
| secret-scan | RED (needs triage) | `ghcr.io/gitleaks/gitleaks:v8.30.1 detect --redact` exactly as in the workflow, over the local history (490 commits, 88 MB): 5 leaks, all `generic-api-key` in `geper/tests/fixtures/c2_clinvar_record_types.json` (4) and `c2_content_hash_legacy_documents.json` (1), commit 26864ae. They look like synthetic fixture keys, but nobody has triaged them and there is no `.gitleaksignore`, so the job fails on its first run. `detect --no-git` on the working tree: 8 findings (the same fixtures plus `clinical/tests/test_stab_auth09_route_census_hostile_inputs.py` (2) and `geper/api/tests/test_ops_n01_engine_environment.py` (1): test passwords/placeholders) |

Not exercised: the `actions/checkout`/`setup-python` actions themselves, GitHub-hosted runner images, service containers (postgres), `GITHUB_*` expressions,
concurrency, caching. The first real run remains the verification for those.

## 6. Findings that need a decision or a fix

### 6.1 The protected C3 full-engine tests fail in the CI environment (real torch)

17 errors in `geper/tests/test_c3_grch37_full_engine.py` (three test classes, including `TestGrch38Control`): the real engine now completes (`Successful predictions: 4`,
`Failed: 0`) and then the protected driver `geper/tests/c3_grch37_full_engine_driver.py:135` calls `signoff.approve(...)`, which raises
`SignoffError: This run cannot be signed off: it is not a complete engine result (sample_identity_missing)`. `structural_completeness_problems()` /
`_require_structurally_complete` in `geper/review/signoff.py` are new in the working tree (absent from HEAD; register RPT-10); the driver writes a sites-only VCF (no
sample column), so `vcf_samples` is empty. The old CI run (903cade) passed because that guard did not exist. In the lead's local runs these tests fail earlier (no torch),
which hides this. Either the sign-off rule must accept that input or the protected driver must supply a sample; both are decisions for the lead (I may not edit the protected files).
Until then the geper CI job cannot be green. Owner: lead / RPT-10.

### 6.2 TST-N06: network guard errors in the CI package set (fixed here, test-only)

16 tests ended with `1 non-loopback network attempt(s) during this test (blocked): ["getaddrinfo 'rest.ensembl.org'"]` (one with `raw.githubusercontent.com`) when the geper
job was reproduced in the CI package set: `test_assembly_all_mito_exception.py` (3), `test_assembly_preflight_is_wired_into_the_run.py` (4),
`test_pipe01_03_resume_guard.py` (8, an untracked file), `test_spliceformer_integration.py::...test_manager_predict_never_crashes_for_any_of_the_three` (1). Where the register
says "run locally with all three ON: 0 network attempts", the local environment evidently did not take these paths (tensorflow, torch and einops are present in CI).

Root causes (found with a stack trace printed from the guard in a scratch copy): (a) `GeperPipeline.__init__` -> `_capture_startup_provenance` ->
`provenance.capture_ensembl_release()` calls `https://rest.ensembl.org/info/data` at construction (all three pipeline test modules); (b) with tensorflow installed the
MMSplice batch prefetch asks Ensembl for exon annotation (`test_pipe01_03_resume_guard.py::_run`; the assembly tests stop earlier, at `prefetch_regions`, so they never reach it);
(c) with torch and `einops` present the SpliceFormer plugin downloads its checkpoint from `raw.githubusercontent.com`. Prefetch is NOT disabled anywhere: the assembly tests still
reach `SequenceContextGenerator.prefetch_regions` (they patch it to capture the assembly), as before.

FIX APPLIED (test-only, lead-authorised, `Edit` with small unique replacements; no product code, no protected file):
* `test_assembly_all_mito_exception.py::_pipeline` and `test_assembly_preflight_is_wired_into_the_run.py::_pipeline`: one more `mock.patch.object(orchestrator,
  "capture_ensembl_release", ...)` returning the dict the real function returns when Ensembl is unreachable (`version` None, `error` set), so the run behaves exactly as offline.
* `test_pipe01_03_resume_guard.py`: the same patch in `_pipeline`, plus `mock.patch.object(pipeline, "_prefetch_mmsplice_results", lambda variants: None)` in the two places that
  call `pipeline.run` (`_run` and `test_a_prior_result_for_a_variant_outside...`), next to the existing `prefetch_regions` patch.
* `test_spliceformer_integration.py::test_manager_predict_never_crashes_for_any_of_the_three`: `mock.patch("requests.get", side_effect=requests.ConnectionError(...))` around the loop
  (`requests` is imported inside the loader function, so the module attribute is patched). The assertion (`None` or a dict, never an exception) is unchanged and nothing else is mocked.
  Each change carries a `TST-N06` comment saying why. No test was removed, skipped or loosened.

VERIFICATION (container with the CI package set, `GEPER_REQUIRE_REAL_HEAVY_DEPS=1 GEPER_REQUIRE_DEPS=1 GEPER_BLOCK_NETWORK=1`, `-c pytest.ini`, umask 022):
* The four files alone: before (the pre-fix files restored in the container) `46 passed, 2 skipped, 16 errors` (32 "non-loopback" lines); after `46 passed, 2 skipped, 0 errors`.
  That before/after run is the negative control: removing the patches makes the network guard fail exactly the same 16 tests at teardown.
* The whole geper job command (`python -m pytest -c pytest.ini tests/ api/tests/ ../bridge/tests -v -rs`): before `1 failed, 5915 passed, 26 skipped, 32 deselected, 33 errors`;
  after `1 failed, 5915 passed, 26 skipped, 32 deselected, 17 errors in 428 s`, zero "non-loopback" messages. The remaining 17 errors are the C3 finding (6.1), the 1 failure is
  `test_api_imports_are_declared` caused by the untracked `v3_probe_rpt_chain.py` (6.3). So the job is still red, for reasons outside TST-N06.
* `ruff` (0.16.1, the repository's `ruff.toml`) is clean on the four edited files. (A first after-run in a container with umask 0000 showed 18 extra `vcf_root_world_writable`
  failures in `api/tests`: an artefact of that container's umask, gone with umask 022; the CI runner uses 022.)

### 6.3 New files of other workers break two existing guards

`ruff` (13 findings) and `test_api_imports_are_declared` fail because of untracked files `geper/api/tests/v3_probe_rpt_chain.py` and
`clinical/tests/test_verify_data11_*.py`. If they are meant to be committed they must be cleaned (unused variables/imports; declare or avoid `boto3`); if they are
scratch they must not be left in the tree that gets committed.

### 6.4 Smaller observations

* `pip check || echo ...` in the processing Dockerfile cannot fail the build (3.2).
* The CI freebayes is Debian 1.3.6, the image ships 1.3.10 (declared in the workflow; not evidence about the shipped binary).
* `apt-get install freebayes` in the kim job pulls `python3.11` as a dependency into the job container (harmless for the tests, noted).
* `clinical-tests` runs `pip install --upgrade pip` unpinned (not changed by OPS-N04).
* The processing image has no `USER` and no `HEALTHCHECK` of its own; Compose provides the latter.

## 7. Deployment package integrity manifest (task 4)

* Tool: `scripts/deployment_package_manifest.py` (new, standard library only, read-only: `generate` prints/writes the manifest and never touches the tree; `verify`
  compares). Manifest: `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` (135 files; `sha256sum` format, two `#` header lines; body digest
  `1cae0795ec3e12950e70d03cd1972f7f8b7cff4da42b2e69fc25cae261f5a507` at 23:2x UTC; it had already changed once during this session because another worker edited
  an in-scope file, which is why the manifest must be regenerated last). Scope: all migrations, rollbacks and `clinical/schema.sql`; every Dockerfile and
  `.dockerignore`; Compose files and `.env*.example`; requirements, constraints and lock files and `pyproject.toml`; `.github/workflows/*`, `.pre-commit-config.yaml`,
  `ruff.toml`, `mypy*.ini`; entrypoint and deployment scripts (`docker-entrypoint.sh`, `log_config.json`, `clinical-secrets.sh`, `bin/*.sh`, compose validation script, the
  manifest tool itself); the three deployment documents; and the sources of `clinical/` (service, models, genome_analysis), `geper/api`, `geper/review`, `geper/report`,
  `geper/config.py`, `geper/component_identity.py` (tests excluded).
* Deterministic: two generations are byte-identical (`cmp`), also under the venv python; `grep -v '^#' manifest | sha256sum -c` passes.
* Tamper proof (temp copy of the manifest scope, `verify` exit code): pristine 0; one byte appended to migration 0017: `CHANGED`, 1; `USER 10001:10001` edited in
  `Dockerfile.slim`: `CHANGED`, 1; a workflow action SHA edited: `CHANGED`, 1; a rollback file deleted: `MISSING`, 1; an extra migration `0024_evil.sql` added:
  `UNLISTED (new file in the package scope)`, 1; a constraints pin edited: `CHANGED`, 1; restored copy: 0; a malformed manifest: exit 2. Unit tests:
  `shared/tests/test_deployment_package_manifest.py`, 7 passed (picked up by the `shared-tests` job); ruff and `mypy --strict` clean on both new files.
* WHAT THIS IS NOT: it is an integrity manifest of the working tree at the moment it was generated (the tree is changing under concurrent workers: regenerate it as the
  last step before any hand-off). It is not a signed release, not a build attestation and not publisher authentication; anyone who can edit the tree can regenerate it.
  It does not cover the built images (their ids change with every build; the layers are not reproducible here) nor Python packages fetched at build time (only the
  version pins). Signing and keeping the manifest where an attacker with tree access cannot rewrite it remain open.

## 8. What remains, and who owns it

| Item | Owner |
|---|---|
| Decide 6.1 (sign-off sample identity vs the protected C3 driver) | lead / RPT-10 |
| (done) TST-N06 test fix applied and verified in the container (6.2); review and keep it | lead |
| Clean or remove the untracked probe files (6.3) | whoever created them (V-workers) |
| Triage the five gitleaks history findings and add a reviewed `.gitleaksignore`; pin gitleaks by digest | lead / security |
| First GitHub Actions run of the committed tree (the only verification of the runner-specific parts) | founder (needs a commit and a push, which are forbidden here) |
| Non-root processing containers, a hashed lock of the processing image, measured resource limits, narrowing the test mount | founder decisions (unchanged) |
| Document the secret-file ownership requirement of the processing containers (4.2) | lead (documentation) |
| Regenerate `docs/review/DEPLOYMENT_PACKAGE_SHA256.txt` immediately before any hand-off | lead |
