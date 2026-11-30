# Running the processing services (staging)

The processing hand-off is three long-running processes. They are deployed together from one image and share one
SQLite submission store on one host. This is a **controlled staging** setup: it has not been run against real patient
data, the real engine is not exercised by CI, and clinical validity has not been established.

| Service | Command (working directory `/app/geper`) | What it does |
|---|---|---|
| `processing-api` | `python -m uvicorn api.main:app --host 0.0.0.0 --port 8000` | `POST /interpretations` (API key bound to one organisation), `GET /interpretations/{id}`; `/healthz`, `/readyz` |
| `processing-worker` | `python -m api.submission_worker` | Claims queued submissions, runs the engine (`geper/main.py`), records the draft report |
| `processing-retry-worker` | `python -m api.exception_retry_worker` | Retries transient failures, escalates after 6 attempts, re-queues failures an operator resolved with `retry_check` |

`docker-compose.processing.yml` defines all three from `geper:latest` (built by the root `Dockerfile`; see
`docker-compose.yml`). It does not start the clinical database or the clinical service (`docker-compose.clinical.yml`).

## Configuration

Copy `.env.processing.example` to `.env.processing` (untracked) and fill it in. Nothing secret is stored in source control.

| Variable | Used by | Meaning |
|---|---|---|
| `CLINICAL_WORKER_DSN_FILE` | worker, retry worker | Path of the file secret that holds the DSN of the `clinical_worker` role (DATA-11 cutover; never `clinical_app`, never an administrative role). Compose sets it to `/run/secrets/clinical_worker_dsn` and mounts `${CLINICAL_SECRETS_DIR:-./secrets}/clinical_worker_dsn` there (OPS-N01; see "The clinical credential"). Neither it nor the plain `CLINICAL_WORKER_DSN` set = refuses to start. `CLINICAL_DSN` is not read |
| `GEPER_API_KEYS` | API | `key:organisation-uuid`, comma separated; one key to one organisation. Malformed = refuses to start |
| `GEPER_CORS_ORIGINS` | API | Allowed browser origins. Unset = refuses to start (unless `GEPER_DEV_INSECURE=1`, never in staging) |
| `GEPER_VCF_HOST_DIR` | compose | Host directory mounted read-only at `/data/vcf` (= `GEPER_VCF_ROOT`) |
| `GEPER_VCF_ROOT` | API, worker | Set by the compose file. Layout and policy: `docs/VCF_STORAGE.md` |
| `GEPER_SUBMISSION_STORE_PATH` | all three | The SQLite store, on the shared `geper_state` volume |
| `GEPER_SUBMISSION_OUTPUT_ROOT` | worker | Per-submission engine output, on the `geper_output` volume |
| `BIJ_AI_CLI_PATH` | worker | The engine entry point; default `/app/geper/main.py` |
| `EXCEPTION_RETRY_POLL_INTERVAL` | retry worker | Seconds between passes (default 30) |
| `GEPER_WORKER_POLL_INTERVAL` | worker | Seconds between queue polls (default 5) |
| `GEPER_AI_ONLY` | worker | BLAST policy. Compose default **`true`**: BLAST is disabled (see "BLAST policy and internet access"). `0`, `false`, `no` or `off` re-enable it |
| `GEPER_NCBI_EMAIL`, `GEPER_NCBI_API_KEY`, `GEPER_BLAST_DATABASE`, `GEPER_ALPHAMISSENSE_*` | worker | Engine settings, as in `.env.example` |

**VCF storage.** Create `<GEPER_VCF_HOST_DIR>/<organisation UUID>/` for each organisation. The platform writes files there
from outside; the services mount it read-only. The directory must be readable by the container user (`geper`, uid 10002 by default; see "Container user, filesystem and mounts")
and **not world-writable** — a world-writable root is refused at startup.

## The clinical credential, and what the engine can see (OPS-N01)

The `clinical_worker` DSN reaches every organisation's rows (the database binds the tenant per call, but the login can be
bound to any). It is therefore handled as a secret in two ways.

* **It is a file, not a value.** The compose file declares a file secret (`secrets/clinical_worker_dsn`, the file
  `scripts/clinical-secrets.sh` already writes), mounts it at `/run/secrets/clinical_worker_dsn` in the two workers only (not the API),
  and sets `CLINICAL_WORKER_DSN_FILE`. The worker reads the file at start-up (`api/service_health.py::load_secret_files`, the
  same rules as `clinical/docker-entrypoint.sh`: both the variable and the file set is refused, as is an unreadable or empty file;
  only `CLINICAL_WORKER_DSN` and `CLINICAL_DSN` are ever followed; the value is never printed). The DSN is not in `docker
  inspect`, `docker compose config` or `.env.processing`. A plain `CLINICAL_WORKER_DSN` environment value still works for a
  deployment that cannot mount a file (the workers accept either), but the compose file no longer sets it.
* **The engine never receives it.** The submission worker starts the engine (`geper/main.py`, which loads third-party model code
  at run time and runs as the container user) with a scrubbed copy of its environment
  (`api/submission_worker.py::engine_environment`): every `CLINICAL_*` and `GEPER_CLINICAL_*` variable, `GEPER_API_KEYS`,
  `DATABASE_URL`, `PG*` and any variable whose name contains `DSN`, `PASSWORD`, `PASSWD` or `SECRET` is removed;
  `GEPER_NCBI_API_KEY`, `HF_TOKEN` and `HUGGING_FACE_HUB_TOKEN` are kept because the engine uses them for its own downloads and
  lookups. It is a deny list on purpose: the engine reads several hundred `GEPER_*` tunables, and an allow list that silently
  dropped one would change a clinical threshold. A variable named otherwise that carries a database credential would pass, so
  keep credentials in files. `geper/api/tests/test_ops_n01_engine_environment.py` starts a real child through the real worker and
  reads back the environment it received.

The scrubbed environment removes the casual exposure (an inherited variable, `docker inspect`); it does not make the engine a
sandbox. What bounds the engine now is the container itself (next section): it runs as an unprivileged user, on a read-only root
filesystem, without capabilities, and can read only the secret the worker was given by ownership.

## Container user, filesystem and mounts (VF-16, B9 part 4)

Founder decision VF-16 ("non-root processing containers, read-only root filesystem, minimum capabilities, explicit writable mounts,
end-to-end tests") is implemented in `docker-compose.processing.yml` and the root `Dockerfile`. This replaces the earlier state in
which the three containers ran as root with `cap_drop: ALL` (register OPS-N01, "non-root half").

| Control | Setting |
|---|---|
| User | the image's `geper` user, **uid:gid 10002:10002** (`user: "${GEPER_UID:-10002}:${GEPER_GID:-10002}"`). The image itself still defaults to root so `docker run` of the standalone modes in `DOCKER.md` is unchanged; only this compose file selects the user |
| Root filesystem | `read_only: true`. `/app`, the virtualenv and the tools are root-owned and read-only; the process cannot change the code it runs |
| Capabilities | `cap_drop: [ALL]`, **no `cap_add`**. None is needed: nothing binds a port below 1024, changes ownership, opens a raw socket or mounts a filesystem (the compose file's tests fail if one is added) |
| Privilege gain | `no-new-privileges:true`; no `privileged`, no host PID/IPC/network namespace, no devices, no Docker socket |
| Writable `/tmp` | a tmpfs (`GEPER_API_TMP_SIZE` 64m, `GEPER_WORKER_TMP_SIZE` 4g, `GEPER_RETRY_WORKER_TMP_SIZE` 64m), mode 1777, **mounted `noexec`** (Docker's default for tmpfs; the engine does not need to execute anything from it, and the verified run did not). It counts against the container's memory limit. `HOME` is `/tmp` |

**The whole writable surface** (anything else fails with "Read-only file system"):

| Path | Service | What it is | Volume |
|---|---|---|---|
| `/data/state` | api, worker, retry worker | the SQLite submission store | `geper_state` |
| `/data/output` | worker | per-submission engine output (`GEPER_SUBMISSION_OUTPUT_ROOT`) | `geper_output` |
| `/app/geper/model_cache` | worker | `GEPER_CACHE_DIR`: model and dataset caches | `geper_model_cache` |
| `/data/hf_cache` | worker | Hugging Face cache (`HF_HOME`); it used to be `/root/.cache/huggingface` | `geper_hf_cache` |
| `/data/logs/<service>` | all three | the engine's rotating log file (`GEPER_LOG_DIR`, one sub-directory per service) | `geper_logs` |
| `/tmp` | all three | scratch and the heartbeat file | tmpfs |

The VCF root `/data/vcf` is a **read-only** bind of `GEPER_VCF_HOST_DIR` in every service. The Dockerfile's three `VOLUME` paths that
nothing writes to (`/app/geper/geper_output`, `/root/.cache/huggingface`, and `/app/geper/model_cache` outside the worker) are masked with
empty, root-owned, non-writable tmpfs mounts, so Docker does not create anonymous writable volumes there. The writable mounts are **named
volumes**, never a host directory. A new named volume takes the owner of the directory it is mounted over in the image, which the
Dockerfile hands to `geper` (`/data/state`, `/data/output`, `/data/hf_cache`, `/data/logs`, the model cache); **a volume that already
exists, and a volume created by an earlier root version of this stack, keeps its old owner**: change it once
(`docker run --rm -v <volume>:/v alpine chown -R 10002:10002 /v`) or the container logs a permission error when it first writes.

**The secret is readable by ownership, not by a mode setting.** Docker Compose bind-mounts a file secret as it is and **ignores the secret's
`uid`, `gid` and `mode`**, and a container with `cap_drop: ALL` has no `CAP_DAC_OVERRIDE`, so even root could not read another user's `0600`
file. The file `clinical_worker_dsn` must therefore be **owned by the container user** (or `GEPER_UID`/`GEPER_GID` must be set to its
owner):

```bash
chown 10002:10002 "${CLINICAL_SECRETS_DIR:-./secrets}/clinical_worker_dsn"   # keep mode 600
```

`scripts/clinical-secrets.sh` creates the file as the invoking user (root under `sudo`); the clinical stack's secrets are owned by
10001 and the processing worker's by 10002, which is deliberate: neither container can read the other's secrets. With the wrong owner the
workers refuse to start with `secret_file_unreadable: ... permission denied for uid 10002. Give the secret file to that uid (chown 10002 <file>) ...`
(they never print the content) and restart in a loop; the API, which has no secret, starts normally.

**Changing the user.** Set `GEPER_UID`/`GEPER_GID` in `.env.processing` (for instance to a host user that owns the secret and the VCF
directory). The numeric id has no `/etc/passwd` entry in the image unless it is 10002; that is harmless (`HOME` is set explicitly), but then
the volumes created from the image still belong to 10002 and need the one-time `chown` above.

**What was proved by running it** (real image, real compose file, scratch PostgreSQL with a scratch clinical database, no hospital data):
`docs/review/VF16_NONROOT_PROCESSING_VERIFICATION.md`. In short: `docker inspect` shows `User=10002:10002`, `ReadonlyRootfs=true`,
`CapDrop=[ALL]`, no `CapAdd`, `no-new-privileges`; `/proc/1/status` shows all capability sets zero; 13 write attempts to unmounted paths in each
container failed; the six mounted paths accept writes; `setuid(0)`, `su`, a setuid copy of the shell, `chown`, raw sockets, binding port 80 and
`mount` all failed; a synthetic job submitted through the API was processed by the worker and the stand-in engine and written to the clinical
database; the engine child's environment contained no credential; and the REAL engine entry point ran to completion of its offline path
without a single permission error. **Not proved:** the real models (not present in the sandbox, so their cache writes under
`GEPER_CACHE_DIR`/`HF_HOME` are unmeasured), and anything on a hospital host or with the real processing volumes.

## Resource limits (OPS-N05)

Every service sets `mem_limit`, `memswap_limit` (equal: an over-limit container is killed instead of swapping the host), `cpus`
and `pids_limit`; the numbers below are **unmeasured starting points** (the repository holds no measured peak of a real engine
run) and are set in `.env.processing`.

| Service | Memory | CPUs | Processes | Variable prefix |
|---|---|---|---|---|
| `processing-worker` (runs torch / TensorFlow models for up to 1800 s a job) | 24 GB | 2 | 2048 (threads count) | `GEPER_WORKER_` |
| `processing-api` | 2 GB | 1 | 512 | `GEPER_API_` |
| `processing-retry-worker` | 1 GB | 0.5 | 256 | `GEPER_RETRY_WORKER_` |

Measure the worker's peak resident memory on your largest realistic input (`docker stats` during a run) and set the limit to that
plus headroom. A limit that is too low turns a legitimate run into an out-of-memory kill, which the retry path then repeats as a
transient failure (up to 6 times). Docker refuses a CPU limit above the host's CPU count.

## BLAST policy and internet access

**BLAST is off by default in this deployment.** `docker-compose.processing.yml` gives the submission worker
`GEPER_AI_ONLY=${GEPER_AI_ONLY:-true}`. In AI-only mode the engine makes no NCBI BLAST submission, no local `blastn` call
and no BLAST cache lookup, and relies on the DNA/RNA/protein models plus the evidence databases below. The engine's own
default is the opposite (`false`), so research use of the engine outside this compose file is unchanged. It is a setting,
not a code change: put `GEPER_AI_ONLY=false` in `.env.processing` to turn BLAST back on. Only `0`, `false`, `no` and `off`
mean "off"; any other value, including a typo, leaves AI-only on.

**Why this is the default.** With no local BLAST database the engine's default (`auto`) submits **remote NCBI BLAST**. That
call has no deadline of its own: in a trial run it was still waiting after 20 minutes. The only bound is the worker's
30-minute kill, which is recorded as a transient failure (`bij_ai_timeout`) and **retried automatically, up to 6 times** (a backoff of 30 s, 1, 2, 4, 8 and 15 minutes, then 15 minutes again before escalation: about 45 minutes in all; a retry pass that finds the earlier retry still queued or running is not counted),
so one VCF could cause up to seven runs, each submitting its remote BLAST queries again. If you set `GEPER_AI_ONLY=false`,
provide a local database (`GEPER_BLAST_DATABASE`; the image does **not** contain `blastn` -- `ncbi-blast+` was removed from it, see the `Dockerfile` comment, so a deployer must supply a `blastn` binary) so BLAST runs locally, where the engine
puts a time limit on each search.

**Which services still need the internet.** AI-only mode removes only BLAST. The submission worker still calls out to the
sources below (hosts as written in `geper/config.py`; which are contacted depends on the enabled sources and the variant).
The API and the retry worker need only the clinical database and the local volumes.

| Purpose | Hosts |
|---|---|
| Reference sequence and annotation | `rest.ensembl.org`, `ftp.ensembl.org` |
| ClinVar, dbSNP | `eutils.ncbi.nlm.nih.gov`, `api.ncbi.nlm.nih.gov`, `ftp.ncbi.nlm.nih.gov` |
| Population frequency | `gnomad.broadinstitute.org` |
| Gene-disease validity, variant curation | `erepo.clinicalgenome.org`, `search.clinicalgenome.org`, `ftp.clinicalgenome.org`, `clingen.igib.res.in` |
| Functional assays | `api.mavedb.org` |
| Conservation | `api.genome.ucsc.edu` (PhyloP, PhastCons), `myvariant.info` (GERP) |
| Protein and structure context | `rest.uniprot.org`, `ftp.uniprot.org`, `www.ebi.ac.uk` (InterPro), `alphafold.ebi.ac.uk` |
| Phenotype and disease datasets (cached after the first download) | `purl.obolibrary.org` (HPO), `www.orphadata.com` (Orphanet), `ontology.jax.org` |
| AlphaMissense catalogue (multi-GB, unless `GEPER_ALPHAMISSENSE_*_LOCAL` is set) | `storage.googleapis.com` |
| Model weights on first use (unless the cache volume is pre-seeded) | Hugging Face for ESM2, RNA-FM, HyenaDNA and the plugin models (named in the model loaders, not `config.py`), and `github.com` |
| Only with `GEPER_AI_ONLY=false` and no local database | NCBI remote BLAST |

Model weights are downloaded into the `geper_model_cache` and `geper_hf_cache` volumes; allow the worker outbound access,
or pre-populate those volumes. A source that cannot be reached is **recorded, not hidden**: the variant's entry carries the
error text, the scores are `null` (never 0), and the report says the most recent query failed. Read the document's `errors`
and the report's provenance section before relying on a result.

**Known issue: UCSC conservation fails TLS verification in the image (investigated, not fixed here).** In the image built
for this deployment, every request to `api.genome.ucsc.edu` failed with `CERTIFICATE_VERIFY_FAILED: unable to get local
issuer certificate` (3 of 3 attempts; the engine retries each of its two conservation queries 3 times per variant). UCSC's
certificate is issued by InCommon and chains to eMudhra's *emSign* root. The CA bundle that Python's `requests` uses
(`certifi`, 117 roots) does not trust it; the container's system bundle (`/etc/ssl/certs/ca-certificates.crt`, 150 roots)
does, and a request using that bundle succeeded. Other services verified normally. Until this is resolved, PhyloP and
PhastCons evidence is missing (recorded as an error, as above). Verification must stay on; the likely remedy is to point
`REQUESTS_CA_BUNDLE` at the system bundle for the worker, which widens the trust set for every `requests` call and so
needs a deliberate decision and a test. It has not been applied.

## Start and stop

```
docker compose -f docker-compose.yml build                     # builds geper:latest (large)
docker compose -f docker-compose.processing.yml --env-file .env.processing config   # checks the settings
docker compose -f docker-compose.processing.yml --env-file .env.processing up -d
docker compose -f docker-compose.processing.yml --env-file .env.processing ps       # health status
docker compose -f docker-compose.processing.yml --env-file .env.processing stop     # graceful
```

## Startup, health and shutdown behaviour

- **Startup validation** (`api/service_health.py`, also `python -m api.service_health check-config <role>`): a service
  prints every configuration problem and exits 1 **before** taking work. Checks: `GEPER_VCF_ROOT` set, an existing
  directory, readable, not world-writable (API and worker); the store directory writable (all); `CLINICAL_WORKER_DSN` set
  (workers); the engine file exists and the output root is writable (worker). The workers also exit 1 if the clinical
  database cannot be reached. The API checks at startup and reports problem *codes* on `/readyz`.
  There is no switch that disables the VCF-root check.
- **Health.** API: `/healthz` (alive) and `/readyz` (200 only with a valid configuration, otherwise 503 and codes).
  Workers: each rewrites a heartbeat file on every pass of its loop; the container health check fails when it is stale
  (retry worker 300 s; submission worker 1800 s engine timeout + 300 s, because it does not loop during an engine run).
  A crashed worker is restarted by `restart: unless-stopped`. **A worker that is merely hung is NOT restarted:** under plain
  Docker Compose a failing health check only marks the container `unhealthy`; `restart:` reacts to the process EXITING, never to
  health. Either run an external supervisor / alert on `unhealthy`, or set `GEPER_WORKER_WATCHDOG=1` (off by default): a thread
  then makes the worker exit with status 1 when its main loop has not beaten for longer than the limit above, so `restart:` takes
  over (OPS-N06); the interrupted job is recovered by the existing startup reconciliation.
- **Liveness vs readiness (API).** `/healthz` only says the process answers. `/readyz` says the API can take a submission
  safely: it fails (503, problem codes only) when `GEPER_VCF_ROOT` is missing, unreadable or world-writable, when the store
  directory is not writable, or when a store file exists but cannot be opened as a SQLite database
  (`store_unreadable`). `/readyz` does **not** check PostgreSQL: the API itself reads and writes only the SQLite store and the
  VCF root; the clinical database is the workers' dependency. The compose health check uses `/readyz`.
  **Queue and worker visibility (JOB-11).** The submission worker also records its heartbeat in the shared submission store, and
  `/readyz` adds three more codes: `worker_not_beating` (jobs have been queued for more than `GEPER_QUEUE_WORKER_GRACE_SECONDS`,
  default 120, and the worker has not beaten for longer than the engine timeout + 300 s, or never has), `queue_stalled` (the oldest
  queued job has waited longer than `GEPER_QUEUE_MAX_AGE_SECONDS`, default 14400; 0 turns it off) and `disk_low:store` /
  `disk_low:vcf_root` (free space below `GEPER_MIN_FREE_BYTES`, default 256 MiB; 0 turns it off). Codes only: no id, path,
  organisation or count appears on the unauthenticated route. An operator reads the numbers with
  `python -m api.service_health queue-status` inside a container that mounts the store (JSON: queued, oldest queued age, worker
  heartbeat age, problems). The free-space probe covers the volumes the API container mounts; the output volume is the worker's.
  A `503` here means "do not send me traffic until someone looks", not "the API process is broken"; a supervisor that restarts
  on `unhealthy` should treat `worker_not_beating` as a signal to restart the **worker**, not the API.
- **Clinical database loss (workers).** Each pass the worker first checks the database connection. While it is unreachable
  the worker claims nothing and stops beating its heartbeat; after 3 failed checks in a row it exits 1 and the supervisor
  restarts it (a lost connection does not recover in place). Start-up connection attempts time out after 10 s. A job that
  is **already running** when the database disappears fails, and its clinical exception cannot be written at that moment
  (WRK-07). The submission row stays `failed` and unconfirmed (`exception_recorded_at` is empty); once the database is
  back, the retry worker's recovery pass gives every such failure from the last 7 days its exception (at most 20 per
  organisation per pass, oldest first), and the normal retry then re-queues it. If the engine had already finished, the
  retry records the saved output (`record_pending.json`) without running the engine again. Rows that failed before the
  `exception_recorded_at` column existed are treated as already handled. Still check the worker log after any database
  outage: a failure older than 7 days is not recovered automatically (re-queue it with `SubmissionStore.requeue`).
- **Shutdown.** On SIGTERM/SIGINT a worker finishes the job it is on and claims no more. The submission worker's
  grace period is 120 s; a job still running then is killed. Its row stays `running`, becomes `interrupted` at the next
  start, and is completed only if its clinical record had already been written. Partial output is never published: the
  clinical record is written in one transaction after a validated, hash-verified run.
- **Logs.** json-file, rotated (20 MB x 5). Worker logs include failure messages and engine stderr, which can contain
  file paths: treat them as sensitive and restrict who can read them. This change did not audit them for patient data.

## Local smoke test on Windows (Docker Desktop)

**Status: the steps below have NOT been run.** The override file has been checked with `docker compose config` only and has
not been validated against a running Docker engine; on 2026-11-30 the image WAS built from the committed tree (`git archive` of HEAD d8589b5): 5.71 GB on disk, exit 0 in 8m25s, with the hash-pinned model-stack lock installed with `--require-hashes` (all 122 pins installed, nothing else except pip 26.3). Treat it as the intended
procedure, and record what actually happens the first time.

- **Two separate Compose projects.** `docker-compose.clinical.yml` is the project `geper-clinical` (database, one-shot
  `clinical-init`, clinical API). `docker-compose.processing.yml` is a second project: run it with `-p geper-processing`.
  They share no network, and neither file refers to the other.
- **A local-only network override is needed to use the bundled clinical database.** The bundled database sits on the
  clinical project's `db` network, which is `internal: true` and publishes no port; the processing project's default network
  cannot reach it. Join the two workers (not the API, which does not use the database) to that network from a file kept
  **outside the repository** (for example `C:\geper-local\processing.local.override.yml`):

  ```yaml
  services:
    processing-worker:
      networks: [default, clinical_db]
    processing-retry-worker:
      networks: [default, clinical_db]
  networks:
    clinical_db:
      external: true
      name: geper-clinical_db      # confirm with `docker network ls` once the clinical project exists
  ```

  Pass it as a second `-f`. The connection string written by `scripts/clinical-secrets.sh` already uses the host
  `clinical-db`, which resolves on that network. The workers read the DSN from the file secret `secrets/clinical_worker_dsn`
  (`CLINICAL_WORKER_DSN_FILE`), so nothing needs copying into `.env.processing`; keep `CLINICAL_SECRETS_DIR` the same as the clinical
  project's.
- **Use a named volume for the VCF root in the first Docker Desktop test.** The services refuse a `GEPER_VCF_ROOT` that is
  world-writable, and a bind mount of a Windows folder is expected to be presented to the container with open permissions
  (not yet confirmed here). In the same override file, mount a Docker named volume over `/data/vcf` instead (compose merges
  by container path, so it replaces the bind mount), and copy the synthetic VCFs into `<org-uuid>/` in it with a one-off
  container. `GEPER_VCF_HOST_DIR` must still be set to any value, because the base file requires it.

  ```yaml
  services:
    processing-api:         { volumes: ["geper_vcf:/data/vcf:ro"] }
    processing-worker:      { volumes: ["geper_vcf:/data/vcf:ro"] }
    processing-retry-worker: { volumes: ["geper_vcf:/data/vcf:ro"] }
  volumes:
    geper_vcf:
  ```
- **Keep secrets out of the build context.** Generate them outside the repository (`CLINICAL_SECRETS_DIR`, set in
  `.env.clinical`). `.dockerignore` excludes `secrets/`, nested `.env*` files, keys, SQLite databases and the local
  `data/`, `output/` and submission-state folders, because the root image is built with `COPY . /app`.
- **First engine: the stand-in.** To exercise the plumbing without model downloads, set
  `BIJ_AI_CLI_PATH=/app/geper/api/tests/standin_engine.py` **and `GEPER_ALLOW_STANDIN_ENGINE=1`** in `.env.processing` (OPS-N08: without the flag the start-up check refuses any engine path inside a `tests` directory, because the stand-in writes a placeholder result with gene `STANDIN`). Whether the built image contains that
  test file has not been verified: the root image is built with `COPY . /app`, and `.dockerignore` is the thing that would
  exclude it. Check the path in the container before relying on it. The real engine needs the models and outbound network
  access.

## Limitations

- **Single host.** The processing claim is an atomic update in a SQLite file. Run one `processing-worker` per store and
  keep all three services on the same machine and volume. Not safe across hosts or on a network filesystem.
- The compose file was validated with `docker compose config` only; the multi-gigabyte image was not built and the
  containers were not started as part of this change (UPDATE 2026-11-30, ONB-87: with `HF_HUB_OFFLINE=1` or `TRANSFORMERS_OFFLINE=1` the HyenaDNA loader no longer runs `git clone`; it uses the pre-seeded model directories or fails with a clear `ModelLoadError` (22 tests; real weights and real-model inference were NOT verified); without the switch the online clone is unchanged; verified facts: the image was built from the committed tree (`git archive` of HEAD d8589b5): 5.71 GB on disk, exit 0 in 8m25s, with the hash-pinned model-stack lock installed with `--require-hashes` (all 122 pins installed, nothing else except pip 26.3); the three services then ran healthy under the shipped Compose file, with a scratch override that adds a network and offline variables and touches no security setting).
- The engine has not been run by CI, FASTQ input is not connected to this workflow (it starts from a VCF), and no
  clinical validation has been done.
- The containers run as an unprivileged user on a read-only root filesystem (VF-16, "Container user, filesystem and mounts"). The
  real models were not run in the verification, so a model library that writes somewhere not listed there will fail with
  "Read-only file system" the first time it does; put that path on a named volume (do not make the root writable) and add it to the list.
