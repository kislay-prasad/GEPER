# Migration rehearsal (synthetic data only)

Reproducible rehearsal of migrations 0012 and 0013 against a production-SIZED synthetic database, under concurrent
authenticated and write load. **No patient data, no production credentials, no real organisation.** Everything is generated
from counters and `gen_random_uuid()`.

## What it answers

1. How long are `users` and `sessions` (and every other table 0013 touches) locked?
2. Are authenticated requests blocked, and for how long?
3. Do the runner's retries (lock timeout, deadlock victim) create unacceptable delay?
4. Do concurrent writers see errors?
5. Does the migration finish safely under load, and is the database sound afterwards?

## Run it (throwaway PostgreSQL 16 server only; the scripts create and drop databases freely)

```bash
export PYTHONPATH=$PWD
ADMIN=postgresql://postgres:PW@127.0.0.1:5432/postgres
createdb ... rh_base                              # an EMPTY database
CLINICAL_BOOTSTRAP_DSN=postgresql://postgres:PW@127.0.0.1:5432/rh_base \
CLINICAL_APP_PASSWORD=x CLINICAL_RETENTION_PASSWORD=y  python -m clinical.bootstrap
python scripts/migration_rehearsal/generate.py --dsn postgresql://postgres:PW@127.0.0.1:5432/rh_base --scale 1.0
python scripts/migration_rehearsal/rehearsal.py run --admin-dsn $ADMIN --template rh_base --scenario migrate --out migrate.json
python scripts/migration_rehearsal/rehearsal.py criteria        # prints the acceptance criteria
```

Each run clones `rh_base` (`CREATE DATABASE ... TEMPLATE`), so the template is never migrated and runs are independent. Needs
about 5 GB of disk per clone at scale 1.0 (dropped after the run unless `--keep-db`), about 13 GB for the template cluster.

### Profile at `--scale 1.0` (row counts are a pure function of the scale)

users 6,000 (3 organisations) - sessions 2,003,000 - patients 600,000 - consents 600,000 - tests 3,000 - test_genes 150,000 -
orders 1,000,000 - samples 1,200,000 - fastq_sets 600,000 - audit_log 10,000,000. The database starts at migration 0011.

### Scenarios

| `--scenario` | What it does |
|---|---|
| `baseline` | the load alone, no migration: the noise floor |
| `migrate` | load; operator pre-builds the audit index with `CREATE INDEX CONCURRENTLY`; one runner applies 0012 and 0013 |
| `migrate --cache cold --restart-cmd CMD` | the same after CMD restarts the server (and may drop the OS cache) |
| `held-orders` / `held-sessions` / `held-users` | a write transaction that stays open for `--hold` seconds on that table when the migration starts |
| `concurrent-runners` | three migration runners started together, under load |
| `inverted-control` | adds writers that take `orders` THEN `samples`, AGAINST the lock-order contract: a negative control that must produce a detected deadlock which the migration survives |

### Load (one connection per thread, no pooler; open loop at a target rate)

`auth` 200/s (16 threads; the real `DataAccess.session_valid` plus an audit insert), `receive` 20/s (samples then orders),
`create_order` 20/s, `login` 5/s (users then sessions), `create_test` 1/s (tests then test_genes). The write shapes are SQL
transcriptions of the DAO methods' table order, not calls to them; `clinical/tests/test_rem_lock_order_contract.py` ties the
production writers to the same order.

## Acceptance criteria (proposed by engineering; the operations owner must ratify them)

`python scripts/migration_rehearsal/rehearsal.py criteria` prints them. They are fixed in the source and are not adjusted to
results. A PASS means "the rehearsal at this scale, on this hardware, met the criterion". It is **not** a prediction for any
other database, and not an authorisation.

## Limits (read before quoting a number)

* One machine: the database, the load generator and the sampler share 4 cores; a real deployment separates them.
* Lock hold and wait durations come from a 100 ms sampler (resolution stated in the output); application latencies are exact.
* Synthetic distribution: uniform; real session, audit and order tables are skewed and may be larger or smaller.
* Local disk, no replication, no pooler, no managed-service limits (see `scripts/managed_pg_compat/`).
* `sessions` volume is an ASSUMPTION (no retention job prunes it in this repository). Measure the real one before relying on any figure.
