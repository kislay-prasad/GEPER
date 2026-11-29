# VF-16 / B9 part 4: non-root processing containers, end-to-end verification

**Date of the runs:** 2026-11-29 (UTC 03:00 to 03:25). **Worker:** W3. **Scope:** founder decision VF-16 (Option A): non-root processing containers, read-only
root filesystem, minimum capabilities, explicit writable mounts, end-to-end tests. **Classification: FIXED AND VERIFIED** for the configuration, the image and
the synthetic job path on this host; **not verified** for the real models, a hospital host and the production volumes (section 6).

Nothing here is an independent assessment or an approval. The images were built in a sandbox through a TLS-intercepting proxy with a harness base image
(`python:3.12-slim-bookworm@sha256:782412e8...` plus the proxy CA, as in `INFRASTRUCTURE_VERIFICATION_REPORT.md`); the stack ran with host networking and
other ports because bridge networking is disabled there (an override file outside the repository; no repository file was changed for the sandbox). The
database is a scratch PostgreSQL 16.15 cluster; the data are synthetic (one organisation, one order and sample created by the test fixtures); no hospital
data, no hospital database, no image was pushed.

## 1. What changed

| File | Change |
|---|---|
| `Dockerfile` | creates the `geper` user (10002:10002, `ARG GEPER_UID/GEPER_GID`), creates the mount points `/data/state`, `/data/output`, `/data/hf_cache`, `/data/logs`, hands exactly those and the two cache directories to it; `/app`, `/opt/venv` and the tools stay root-owned. The image default user is unchanged (root) so the standalone `docker run` modes are not affected |
| `docker-compose.processing.yml` | `user: "${GEPER_UID:-10002}:${GEPER_GID:-10002}"`, `read_only: true`, tmpfs `/tmp` (sized), `cap_drop: [ALL]` with no `cap_add`, `no-new-privileges`; named volumes for exactly the writable paths (incl. the new `geper_logs`; the Hugging Face cache moved from `/root/.cache/huggingface` to `/data/hf_cache` with `HF_HOME`); read-only tmpfs masks for the image's `VOLUME` paths that nothing writes to; `HOME=/tmp`, `PYTHONDONTWRITEBYTECODE=1`, `GEPER_LOG_DIR` per service |
| `geper/utils/logger.py` | **defect found by the first real run:** `os.makedirs(<log dir>)` ran outside the `try` that was meant to degrade to console-only logging on a read-only filesystem, so every process crashed at import with `OSError: [Errno 30] Read-only file system: '/app/geper/logs'`. Moved inside the `try` |
| `geper/api/service_health.py` | a `PermissionError` on the secret file now says `permission denied for uid N. Give the secret file to that uid (chown N <file>) or set GEPER_UID/GEPER_GID ...` (never the content) |
| `.env.processing.example`, `docs/PROCESSING_DEPLOYMENT.md`, `docs/CLINICAL_DEPLOYMENT.md` | user, mounts, the secret ownership rule, the one-time `chown` of volumes that already exist |
| `geper/api/tests/test_vf16_processing_container_hardening.py` (new) | file-level guards (negative controls in section 5) |

**Capabilities.** None is re-added. Each candidate was considered and none is needed: `NET_BIND_SERVICE` (the API listens on 8000), `CHOWN`/`DAC_OVERRIDE`/`FOWNER`
(the volumes are owned by the container user; the secret is read by ownership), `SETUID`/`SETGID` (the process never changes user), `NET_RAW` (no ping/raw socket), `SYS_ADMIN`
(no mount). The verified run (section 3) exercised the API, both workers, the engine entry point and a job end to end with all five capability sets empty.

**The secret.** Compose ignores `uid`/`gid`/`mode` of a file secret (it bind-mounts the host file as it is; also noted for Compose 5.4.0 in `docker-compose.clinical.yml`; measured
on Compose 5.7.1 with a minimal service: the long syntax `uid: 10002, gid: 10002, mode: 0400` printed `secrets.s.uid: uid is not supported outside Swarm mode and will be ignored` (and the same for gid and mode), and the file inside the container was still `-rw------- 12345 12345`, the host file's owner and mode), and with every capability dropped even uid 0 cannot read another uid's `0600` file. The mechanism is therefore
**ownership**: `chown 10002:10002 secrets/clinical_worker_dsn` (or set `GEPER_UID/GEPER_GID` to its owner). No entrypoint that reads the file as root and then drops privileges was added:
that needs root and the `SETUID`/`SETGID` capabilities that the decision removes.

## 2. The ownership trap, demonstrated (secret owned by root, as `scripts/clinical-secrets.sh` leaves it under `sudo`)

```
ERROR: refusing to start (submission_worker) -- clinical_dsn_missing: CLINICAL_WORKER_DSN is not set (the clinical database both workers write to).
ERROR: refusing to start (submission_worker) -- secret_file_unreadable: CLINICAL_WORKER_DSN_FILE points at a file that is missing or unreadable: permission denied for uid 10002. Give the secret file to that uid (chown 10002 <file>) or set GEPER_UID/GEPER_GID to its owner (docs/PROCESSING_DEPLOYMENT.md, 'Container user, filesystem and mounts').
ERROR: refusing to start (submission_worker) -- clinical_dsn_missing: CLINICAL_WORKER_DSN is not set (the clinical database both workers write to).
```
The API (no secret) started and was healthy; both workers restarted in a loop; no secret content was printed.

## 3. Real containers (`docker compose up`, image built from the repository `Dockerfile`)

Commands: `docker compose -p w3proc -f docker-compose.processing.yml -f <harness override> --env-file <outside the repository> up -d`, after `chown 10002:10002` on the secret.
All three services became `healthy` (the heartbeat and `/readyz` health checks work unchanged under the read-only root). The "Env-has-DSN-value" line printed by the harness is empty by construction
(a placeholder of the probe script); the meaningful line is "Env names mentioning DSN/PASSWORD/SECRET": only `CLINICAL_WORKER_DSN_FILE`, a path, in the two workers, and nothing in the API.

```
### 1. docker inspect (User, ReadonlyRootfs, CapDrop, CapAdd, SecurityOpt, Privileged, PidMode, NetworkMode(sandbox override), Binds/Mounts, Tmpfs)
w3proc-processing-api-1
  User=10002:10002 ReadonlyRootfs=true CapDrop=[ALL] CapAdd=[] SecurityOpt=[no-new-privileges:true] Privileged=false PidMode='' IpcMode=private Devices=[]
  Tmpfs=map[/app/geper/geper_output:size=1m,mode=0555 /app/geper/model_cache:size=1m,mode=0555 /root/.cache/huggingface:size=1m,mode=0555 /tmp:size=64m,mode=1777]
  Mem=2147483648 Pids=512
  Env-has-DSN-value: 
  Mounts:
    volume /data/logs rw=true vol=w3proc_geper_logs
    volume /data/state rw=true vol=w3proc_geper_state
    bind /data/vcf rw=false src=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w3/e2e/vcf

  Env names mentioning DSN/PASSWORD/SECRET:
w3proc-processing-worker-1
  User=10002:10002 ReadonlyRootfs=true CapDrop=[ALL] CapAdd=[] SecurityOpt=[no-new-privileges:true] Privileged=false PidMode='' IpcMode=private Devices=[]
  Tmpfs=map[/app/geper/geper_output:size=1m,mode=0555 /root/.cache/huggingface:size=1m,mode=0555 /tmp:size=4g,mode=1777]
  Mem=25769803776 Pids=2048
  Env-has-DSN-value: 
  Mounts:
    volume /data/hf_cache rw=true vol=w3proc_geper_hf_cache
    volume /data/logs rw=true vol=w3proc_geper_logs
    volume /data/output rw=true vol=w3proc_geper_output
    volume /data/state rw=true vol=w3proc_geper_state
    bind /data/vcf rw=false src=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w3/e2e/vcf
    volume /app/geper/model_cache rw=true vol=w3proc_geper_model_cache
    bind /run/secrets/clinical_worker_dsn rw=false src=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w3/e2e/secrets/clinical_worker_dsn

  Env names mentioning DSN/PASSWORD/SECRET:
    CLINICAL_WORKER_DSN_FILE=<value hidden>
w3proc-processing-retry-worker-1
  User=10002:10002 ReadonlyRootfs=true CapDrop=[ALL] CapAdd=[] SecurityOpt=[no-new-privileges:true] Privileged=false PidMode='' IpcMode=private Devices=[]
  Tmpfs=map[/app/geper/geper_output:size=1m,mode=0555 /app/geper/model_cache:size=1m,mode=0555 /root/.cache/huggingface:size=1m,mode=0555 /tmp:size=64m,mode=1777]
  Mem=1073741824 Pids=256
  Env-has-DSN-value: 
  Mounts:
    volume /data/logs rw=true vol=w3proc_geper_logs
    volume /data/state rw=true vol=w3proc_geper_state
    bind /data/vcf rw=false src=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w3/e2e/vcf
    bind /run/secrets/clinical_worker_dsn rw=false src=/tmp/claude-0/-home-user-GEPER/8416f4ea-02fc-517a-b82d-6729309942d3/scratchpad/verify2/w3/e2e/secrets/clinical_worker_dsn

  Env names mentioning DSN/PASSWORD/SECRET:
    CLINICAL_WORKER_DSN_FILE=<value hidden>

### 2. inside the worker: identity, capabilities, no-new-privs
uid=10002(geper) gid=10002(geper) groups=10002(geper)
CapInh:	0000000000000000
CapPrm:	0000000000000000
CapEff:	0000000000000000
CapBnd:	0000000000000000
CapAmb:	0000000000000000
NoNewPrivs:	1
Seccomp:	2
pid1 cmd: python -m api.submission_worker 

### 3. writes to non-mounted paths must FAIL (worker; then the same on api and retry worker)
-- w3proc-processing-worker-1
   refused: /app/x
   refused: /app/geper/x
   refused: /opt/venv/x
   refused: /usr/x
   refused: /etc/x
   refused: /home/geper/x
   refused: /root/x
   refused: /data/x
   refused: /data/vcf/x
   refused: /run/x
   refused: /var/x
   refused: /app/geper/geper_output/x
   refused: /app/geper/logs
   python write to /app: OSError: [Errno 30] Read-only file system: '/app/geper/evil.py'
   remount attempt:        dmesg(1) may have more information after failed mount system call.
-- w3proc-processing-api-1
   refused: /app/x
   refused: /app/geper/x
   refused: /opt/venv/x
   refused: /usr/x
   refused: /etc/x
   refused: /home/geper/x
   refused: /root/x
   refused: /data/x
   refused: /data/vcf/x
   refused: /run/x
   refused: /var/x
   refused: /app/geper/geper_output/x
   refused: /app/geper/logs
   python write to /app: OSError: [Errno 30] Read-only file system: '/app/geper/evil.py'
   remount attempt:        dmesg(1) may have more information after failed mount system call.
-- w3proc-processing-retry-worker-1
   refused: /app/x
   refused: /app/geper/x
   refused: /opt/venv/x
   refused: /usr/x
   refused: /etc/x
   refused: /home/geper/x
   refused: /root/x
   refused: /data/x
   refused: /data/vcf/x
   refused: /run/x
   refused: /var/x
   refused: /app/geper/geper_output/x
   refused: /app/geper/logs
   python write to /app: OSError: [Errno 30] Read-only file system: '/app/geper/evil.py'
   remount attempt:        dmesg(1) may have more information after failed mount system call.

### 4. the mounted writable paths WORK (worker)
   writable (expected): /tmp
   writable (expected): /data/state
   writable (expected): /data/output
   writable (expected): /data/logs/worker
   writable (expected): /data/hf_cache
   writable (expected): /app/geper/model_cache
   VCF root is read-only: touch: cannot touch '/data/vcf/x': Read-only file system
   api: store writable: yes, output not mounted: touch: cannot touch '/data/output/x': Read-only file system

### 5. privilege escalation attempts must FAIL
   su root: Password: su: Authentication failure
   sudo present: no sudo
   setuid via python os.setuid(0): PermissionError: [Errno 1] Operation not permitted
   chown to root: chown: changing ownership of '/tmp/o': Operation not permitted
   chmod u+s on a copy of /bin/sh in /tmp then exec: sh: 1: /tmp/sh2: Permission denied
   binary exec from /tmp (noexec tmpfs): not executed
   raw socket (CAP_NET_RAW): PermissionError: [Errno 1] Operation not permitted
   bind port 80 (CAP_NET_BIND_SERVICE): PermissionError: [Errno 13] Permission denied
   mount a filesystem:        dmesg(1) may have more information after failed mount system call.
   read the secret file as the worker user (needed, by ownership): -rw------- 1 10002 10002 106 N
readable
   other secrets are not mounted: clinical_worker_dsn
   api container has no /run/secrets: ls: cannot access '/run/secrets': No such file or directory
```

### 3.1 A synthetic job through the real path

API `POST /interpretations` (organisation-bound API key) -> submission store on `geper_state` -> `processing-worker` (read the DSN from the file secret, connected as role `clinical_worker`) ->
the stand-in engine as a real child process (`GEPER_ALLOW_STANDIN_ENGINE=1`, **test-only; it is not the genomic pipeline**) -> output on `geper_output` -> clinical record written.

```
### submit a synthetic job through the real path (API -> SQLite store -> worker -> stand-in engine child -> clinical record)
POST /interpretations -> HTTP 202
submission id: f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45
  poll 1: queued
  poll 2: complete
{'status': 'complete', 'error_message': None, 'assembly': None}
```
```
### output written by the engine child to the explicit output volume (owner/uid):
geper:geper 750 /data/output
geper:geper 755 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/attempt.json
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/record_pending.json.recorded
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/geper_results.json
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/clinical_link.json
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/engine_stderr.log
geper:geper 644 /data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45/clinical_link_marker.json
### the worker's own process DID read the secret (it connected): clinical rows written by role clinical_worker
sequencing_runs|1
vcfs|1
interpretations|1
reports|1
### health
w3proc-processing-retry-worker-1 Up About a minute (healthy)
w3proc-processing-api-1 Up About a minute (healthy)
w3proc-processing-worker-1 Up About a minute (healthy)
### engine log (tmpfs /tmp): the stand-in records argv and the environment the engine child RECEIVED
engine invocations: 1
child argv[1:]: ['/data/vcf/71e60737-688e-423c-8d44-f44ce2d54532/input.vcf', '--assembly', 'GRCh38', '--output-dir', '/data/output/f8b69cd2-7a8d-4c7f-9ac7-d9f7dbfc5b45', '--no-resume']
credential-like names in the engine child's environment: []
settings the engine child still receives: ['BIJ_AI_CLI_PATH', 'GEPER_AI_ONLY', 'GEPER_ALLOW_STANDIN_ENGINE', 'GEPER_ALPHAMISSENSE_HG19_LOCAL', 'GEPER_ALPHAMISSENSE_HG38_LOCAL', 'GEPER_BLAST_DATABASE', 'GEPER_CACHE_DIR', 'GEPER_ENABLE_SPIP', 'GEPER_HEARTBEAT_FILE', 'GEPER_LOG_DIR', 'GEPER_NCBI_API_KEY', 'GEPER_NCBI_EMAIL', 'GEPER_SUBMISSION_OUTPUT_ROOT', 'GEPER_SUBMISSION_STORE_PATH', 'GEPER_VCF_ROOT', 'HF_HOME', 'HOME', 'PYTHONDONTWRITEBYTECODE', 'PYTHONPATH', 'PYTHONUNBUFFERED', 'PYTHON_SHA256', 'PYTHON_VERSION', 'STANDIN_LOG', 'STANDIN_MODE']
child has CLINICAL_WORKER_DSN_FILE: False | CLINICAL_WORKER_DSN: False
### the engine child's own filesystem view (a child of the worker): writes outside the mounts fail
worker process: uid 10002 has CLINICAL_WORKER_DSN in ITS environment (needed to connect): False (PID 1 env, from /proc/1/environ, has only the _FILE name: True )
  child write /app/geper/x: OSError: [Errno 30] Read-only file system: '/app/geper/x'
  child write /usr/x: OSError: [Errno 30] Read-only file system: '/usr/x'
  child write /tmp/x: allowed
  child write /data/output/x: allowed
```
(The line "worker process: ... has CLINICAL_WORKER_DSN in ITS environment: False" refers to the `docker exec` helper process, which is not the worker; the relevant facts are that the PID 1
environment holds only the `_FILE` name and that the engine child received neither variable and no credential-like name.)

### 3.2 The real engine entry point, offline, under the same restrictions

`docker exec -w /app/geper processing-worker python /app/geper/main.py --vcf <the synthetic VCF> --assembly GRCh38 --output-dir /data/output/real-engine-probe --no-resume` (stand-in flag unset):
the real pipeline ran to the end of its offline path (no model weights and no network in the sandbox: every evidence service reported offline, exit code 3 = DEGRADED, as designed),
wrote `geper_results.json`, `geper_report.md`, two PDFs and the benchmark files into the output volume, wrote its rotating log to `/data/logs/worker`, created the `alphamissense`, `hyenadna`,
`plugin_model_cache` and `torch` directories in the model-cache volume, and logged **0** occurrences of `Read-only file system` / `Permission denied` / `Errno 13` / `Errno 30` in 551 lines.

## 4. The clinical stack and the proxy were verified in the same session
See `docs/review/HOSPITAL_PROXY_AND_SSO_DEPLOYMENT_CHECKLIST.md` (part 1, section 1.5). `clinical-api` ran as 10001, read-only, as before.

## 5. Tests and negative controls

`geper/api/tests/test_vf16_processing_container_hardening.py`: user is unprivileged (default id >= 1000); `read_only`; `cap_drop: [ALL]`, no `cap_add`; `no-new-privileges`; no
`privileged`/host namespace/devices/socket/sysctls; the writable surface equals the listed named volumes per service and is never a host bind; the VCF root is `ro`; every image `VOLUME` is
mounted or masked; the Dockerfile user ids equal the compose defaults and only the mount points are chowned; the environment redirects every default write location; the logger degrades to
console when the log directory cannot be created; the secret mechanism and ownership rule are documented (one row skips when run as root). Negative controls (break, see red, restore by reverse replacement):

| Break | Test that went red |
|---|---|
| `read_only: false` | `test_the_root_filesystem_is_read_only_and_no_capability_is_added_or_kept` |
| `cap_add: [NET_BIND_SERVICE]` | `test_nothing_gives_a_container_host_level_power` |
| `user: "0:0"` | `test_the_containers_no_longer_run_as_root` |
| an extra writable host bind on the worker | `test_the_writable_surface_is_exactly_the_listed_mounts` |
| the logger without the fix (first real container run) | every container exited at import with `OSError: [Errno 30] Read-only file system: '/app/geper/logs'` |

OPS-N01's earlier statement ("non-root half not done") in `docs/PROCESSING_DEPLOYMENT.md` was replaced; the existing `geper/api/tests/test_ops_n01_engine_environment.py` and
`clinical/tests/test_ops_n05_n13_n14_deployment_files.py` rows are unchanged.

## 6. What remains

| Item | Owner |
|---|---|
| Real models (ESM-2, Enformer, Borzoi, HyenaDNA, SpliceBERT, RNA-FM, MMSplice, ...) were not run: a library that writes to a path not listed in `docs/PROCESSING_DEPLOYMENT.md` fails with "Read-only file system" the first time; add that path as a named volume, never make the root writable | GEPER Engineering, first staging run with weights |
| One-time `chown 10002:10002` of any volume that already exists from the earlier root version | deployer |
| `/tmp` sizes (64m / 4g / 64m) and the memory they consume are unmeasured starting points | deployer, with the OPS-N05 sizing |
| Running on the hospital host (a different Docker/Podman, user namespaces, SELinux/AppArmor profiles, bind-mount ownership) | hospital infrastructure |
