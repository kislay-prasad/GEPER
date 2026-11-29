# The application through a real PgBouncer (B12): measured results and the recommended configuration

**Status: MEASURED ON SCRATCH BY ENGINEERING (worker W6, 2026-11-29). NOT RUN ON ANY HOSPITAL SYSTEM. NOT A DBA OR SECURITY APPROVAL.** Real PgBouncer binaries, scratch PostgreSQL 16.15, synthetic data, the
application's own code and roles. It replaces the earlier statement that "a real PgBouncer" was untested (`DATA11_APPLICATION_CUTOVER.md`, the register's DATA-11 note) and extends the migration-runner measurements
of `clinical/tests/rem_pooler_harness.py`, which were made with PgBouncer 1.22.0 only. A scratch result shows how the application behaves behind these two PgBouncer versions with these settings; it says nothing about a hospital's
pooler, network, TLS, authentication back end or load. This is not an independent assessment.

## 1. What was run

| Item | Value |
|---|---|
| PgBouncer 1.22.0 | Ubuntu 24.04 package `pgbouncer 1.22.0-1build4` (fetched with `apt-get download`, which verifies it), unpacked with `dpkg-deb -x` into a scratch directory; nothing installed system-wide; libevent 2.1.12 and c-ares 1.27.0 from the same repositories |
| PgBouncer 1.26.1 | `pgbouncer_1.26.1-1.pgdg24.04+1_amd64.deb` from `apt.postgresql.org`, SHA-256 `f3b3036a0d371cc3f4bac07f438adbddcd8539f6449dedbc39904b1890acbaef` checked against the repository's `Packages` index; unpacked the same way. **The PGDG GPG signature was not verified** (the key is not present), as in V3's note for the PostgreSQL 15/17 packages |
| How it ran | `pgbouncer -u postgres <ini>` (PgBouncer refuses to run as root), on loopback, `auth_type = scram-sha-256` with a scratch `userlist.txt`, TLS off (loopback only) |
| Database | scratch PostgreSQL 16.15, the repository's `schema.sql` state (migrations 1 to 23) built by `build_world`, roles `clinical_web`, `clinical_worker`, `clinical_auth` with real LOGINs (scratch password) |
| Matrix | 2 versions x {transaction, session} x pool size {1, 4} = 8 configurations; each rendered from `docs/review/pgbouncer/pgbouncer.ini` with only mode, pool size, ports, paths, TLS-off and auth file overridden |
| Harness | `clinical/tests/w6_pgbouncer_checks.py` (not collected by the suite: it needs a binary the repository does not ship), run by `scripts/pooler_checks/run_pgbouncer_checks.sh`; **113 tests, all passed, about 50 s** (final tree 2026-11-29) |
| What the application does | one connection per request, opened and closed per request (`clinical/endpoints.py`: `psycopg.connect` per request behind a counting gate of `CLINICAL_MAX_WEB_CONNECTIONS` = 32 and `CLINICAL_MAX_AUTH_CONNECTIONS` = 16 per process), the tenant bound **per transaction** in `clinical_private.tenant_binding` keyed by (backend pid, transaction id) |

**A defect in the first versions of the harness, recorded because it looked like a pooler fault:** the pooler's stdout was a pipe nobody read; PgBouncer also logs to stdout, the 64 kB pipe filled and the pooler **blocked
in `write(2)`**, answering nothing (even its admin console). It first showed up with 1.26.1 because it logs more. It is fixed (stdout/stderr go to the null device, the log goes to its file). **The lesson for operations:
a PgBouncer whose standard output or standard error is a pipe nobody drains will freeze.** Run it under systemd or with `logfile` set and stdout redirected.

## 2. Results

All figures are from the final run; "ok" means every assertion held. Times are loopback, tiny, and not a performance claim.

### 2.1 The tenant binding never leaks between clients (both versions, all four configurations)

| Check | Result |
|---|---|
| One client alternating a bound transaction and an unbound one on the same server connection (5 pairs; pool of one: always the same backend pid) | the unbound transaction sees **nothing**, `bound_tenant()` is NULL, in every configuration |
| 8 concurrent clients of two tenants, 25 bound + 25 unbound transaction pairs each (200 pairs per configuration), pool of 1 and of 4 | no client ever saw the other tenant; the unbound transactions saw nothing; 0.16 to 0.36 s |
| N clients (N = pool size) each holding a BOUND transaction open, alternating tenants, plus one more client queued by the pooler | the queued client waited (1.0 s, by construction) and **saw nothing** when served, transaction and session mode, pool 1 and 4 |
| The worker's `worker_job_bind` through the pooler | the bound organisation only; nothing after commit |
| `clinical_private.tenant_binding` after the traffic | rows left: 2 to 40 per configuration, of which 0 or 1 (pool 1) / 0 to 1 (pool 4) belonged to a backend still alive; they bind nothing and `python -m clinical.maintenance purge-bindings` removes them (the binder cleans its own backend's rows in band) |

### 2.2 The real HTTP application through the pooler (`CLINICAL_WEB_DSN` and `CLINICAL_AUTH_DSN` pointed at it)

| Check | Result |
|---|---|
| `/readyz` | 200 ready through the pooler (web role and auth role) |
| 6 concurrent HTTP clients (two tenants) x 15 authenticated `/auth/me` + 15 forged-token requests | every valid request answered with its **own** organisation, every forged token 401; 1.3 to 1.8 s |
| server connections used by the `clinical_web` role right after that burst | **1 with a pool of 1, 4 with a pool of 4**: the pooler multiplexes up to 6 concurrent clients onto the pool |
| Login with password and TOTP through the pooler (as the `clinical_auth` role), then `/auth/me`, then logout, then `/auth/me` again | **204**, 200, 204, 401 in every configuration; the session minted through the pooler is the one validated through the pooler |
| Not covered | the full cookie/CSRF surface, patient portal login, report rendering under load, TLS to the pooler, SCRAM verifiers from `pg_authid` instead of a plain userlist |

### 2.3 What breaks, and what does not (the findings)

| # | Finding | Evidence | Consequence |
|---|---|---|---|
| P-1 | **A session-level `SET` leaks to the next client in transaction mode unless the reset query runs after every transaction.** With `server_reset_query_always = 0` (the PgBouncer default) a second client saw `statement_timeout = 1234ms` set by the first; with `server_reset_query = DISCARD ALL` and `server_reset_query_always = 1` it saw the default | both versions, transaction pool of one | the recommended ini sets both. The application source contains **no** session-level `SET` and no session advisory lock (a source scan in the harness: 0 occurrences outside the characterised legacy lock), so this protects against a future change or an operator's `psql` through the pooler |
| P-2 | **`SET LOCAL` never leaks** | all configurations | the safe form if a setting is ever needed |
| P-3 | **Session advisory locks are not exclusive in transaction mode**: two clients both obtained the same `pg_try_advisory_lock` (same backend with pool 1; 1.26.1 pool 4 even on different backends: `DISCARD ALL` after each statement also drops session locks) | measured on both | the migration runner's old session lock was exactly this defect. The **current runner uses a transaction-scoped lock** (`pg_advisory_xact_lock`) and the repository's `rem_pooler_harness` passes through every configuration: "a runner refuses while another holds the lock", "6 concurrent runners apply each migration exactly once", "the repeat applies nothing", and the characterisation that the **legacy session lock admitted two runners** (transaction pool of one) still reproduces. A transaction-scoped lock is exclusive across clients with a pool of 4 (the second client did not obtain it) |
| P-4 | **psycopg's server-side prepared statements**: with `max_prepared_statements = 0` the driver's default (`prepare_threshold = 5`) fails behind a transaction pool (2 errors in 14 executions: `prepared statement "_pg3_0" does not exist`), on both versions; with `max_prepared_statements = 200` (PgBouncer 1.21+) the default driver setting works (0 errors) | transaction pool of 4, both versions | the request path of the application uses the driver default, so **`max_prepared_statements` must be set** (the recommended ini sets 200). The migration and bootstrap commands connect with `prepare_threshold=None` and need nothing |
| P-5 | A pool of ONE server connection serialises everything: a client holding a transaction open blocks every other client (they queue until `query_wait_timeout`) | the "queued client waited 1.0 s" rows | size the pool for the slowest transaction; the application's own gate (32 + 16 connections per process) is on the client side of the pooler |
| P-6 | Session mode works but gives no multiplexing: each client holds a server connection for its whole session; with a pool of 1 the second client waits for the first to disconnect | all session rows | not recommended for the request path; acceptable for the migration runner (it is how the runner's session-pool checks passed) |
| P-7 | The migration runner behind the pooler | `rem_pooler_harness` passed in all 8 configurations | the runner is supported through a transaction pooler of one or more server connections and through a session pooler; the DBA may still run it directly, which is the recommendation (it needs no pooler and holds its own lock) |
| P-8 | A PgBouncer whose standard output is an undrained pipe freezes (section 1) | observed on 1.26.1 | operational |

## 3. The recommended configuration

`docs/review/pgbouncer/pgbouncer.ini` (placeholders `REPLACE_*` are the hospital's). The choices and their evidence:

| Setting | Value | Why (finding) |
|---|---|---|
| `pool_mode` | `transaction` | the application binds the tenant per transaction (2.1); session mode also works (P-6) but multiplexes nothing |
| `server_reset_query` + `server_reset_query_always` | `DISCARD ALL` + `1` | P-1. Cost: one extra statement per transaction and it also deallocates server-side prepared statements, which `max_prepared_statements` tracking re-creates (P-4 passed with it in force) |
| `max_prepared_statements` | `200` | P-4 (PgBouncer 1.21 or later; **older versions are not covered**) |
| `auth_type` / `auth_file` | `scram-sha-256`, SCRAM verifiers | never a plaintext userlist in production (the harness used scratch plaintext passwords) |
| `default_pool_size`, `max_db_connections` | 20 / 60 (examples) | must satisfy `max_db_connections` + the migration/operator sessions < the database's `max_connections` minus reserved; `scripts/managed_pg_preflight.py` computes the budget |
| `query_wait_timeout` | 15 | a request that cannot get a server connection fails in bounded time, matching the application's own 2 s gate + 503 |
| `idle_transaction_timeout` | 60 | a client that dies inside a transaction cannot hold a server connection (and its tenant binding) forever; pair it with the database's `idle_in_transaction_session_timeout` |
| `client_tls_sslmode` / `server_tls_sslmode` | `require` / `verify-full` | patient data must not cross the network in clear; **not tested here (loopback, TLS off)** |
| `log_connections`, `log_disconnections`, `verbose = 0` | on / on / 0 | evidence without logging statements or parameters |
| `listen_addr` | the private interface only | the pooler must not be reachable from outside the application network |

**Not decided by this document:** whether the hospital uses a pooler at all (a managed PostgreSQL may offer its own: RDS Proxy, Cloud SQL / Azure built-in poolers behave differently and were not tested), the pool sizes
for the real load, and the TLS and authentication set-up.

## 4. The checks the DBA repeats on the hospital's pooler (section 6 of the checklist)

1. Run `scripts/managed_pg_preflight.py` **through** the pooler: its `connections.pooler_in_front` line must say a transaction pooler is in front (several backends served six statements) and nothing else may FAIL.
2. Run `scripts/pooler_checks/run_pgbouncer_checks.sh` against a scratch database on the same server with the hospital's PgBouncer version and its ini (the harness renders the file; to test the hospital's own file, copy it over `docs/review/pgbouncer/pgbouncer.ini` on the scratch host and keep the placeholders valid).
3. Run `python -m clinical.migrate --migrate` and `--verify` both **directly** and, once, through the pooler.
4. Confirm `max_prepared_statements` and the reset query in `SHOW CONFIG`.
5. Record the PgBouncer version: only 1.22.0 and 1.26.1 were measured; other versions, PgCat (1.2.0 earlier, migration runner only), pgpool and the managed poolers are **not verified**.

## 5. State

| Item | State |
|---|---|
| Binding, HTTP flows, login, session state, prepared statements, locks, migration runner through real PgBouncer 1.22.0 and 1.26.1 | **FIXED AND VERIFIED on scratch** (113 tests); the DATA-11 "real PgBouncer not tested" gap is closed for these two versions |
| The recommended ini | prepared, **its values are the hospital's**; TLS, SCRAM verifier auth and the real load are **NEEDS HOSPITAL** |
| A hospital pooler, a managed pooler, other versions | **NOT VERIFIED; NEEDS HOSPITAL** |
