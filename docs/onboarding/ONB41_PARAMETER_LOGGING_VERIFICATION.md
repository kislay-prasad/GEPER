# ONB-41: can the plaintext password leak through PostgreSQL logging? (measured on PostgreSQL 15, 16 and 17)

**Status: MEASURED on scratch PostgreSQL 15.x, 16.x and 17.x (Ubuntu / PGDG packages) on 2026-12-02. Not measured on the hospital's server.**

## Why it matters
After migration 0025 the platform service sends the candidate password (and activation code, backup code) as a **bind parameter** of `platform_cred_*` function calls. psycopg 3 uses server-side binding (extended protocol, `$1 ... $n`): the value is never spliced into the SQL text, so statement text, `pg_stat_activity.query` and `pg_stat_statements.query` never hold it. The remaining risk is the server log, where parameters can be written next to a statement.

## Measurement (probe: a function called with a marker password, ten calls, one failing call, one slow call; the log is searched for the marker)
| Setting in force for the session | PG 15 | PG 16 | PG 17 |
|---|---|---|---|
| PostgreSQL defaults | no leak | no leak | no leak |
| `log_statement = 'all'` | **LEAK** (`DETAIL: parameters: $1 = ...`) | **LEAK** | **LEAK** |
| `log_min_duration_statement = 0` | **LEAK** | **LEAK** | **LEAK** |
| `log_min_duration_statement = 10` (only calls slower than that) | **LEAK** (the slow call) | **LEAK** | **LEAK** |
| `log_parameter_max_length_on_error = -1`, a failing call | **LEAK** | **LEAK** | **LEAK** |
| `auto_explain.log_min_duration = 0` with `log_nested_statements` | no leak (PG 15 does not log parameters; the GUC `auto_explain.log_parameter_max_length` does not exist) | **LEAK** | **LEAK** |
| `log_statement = 'all'` + `log_parameter_max_length = 0` | no leak | no leak | no leak |
| `log_min_duration_statement = 0` + `log_parameter_max_length = 0` | no leak | no leak | no leak |
| `log_parameter_max_length_on_error = 0` (the default) | no leak | no leak | no leak |
| `auto_explain` + `auto_explain.log_parameter_max_length = 0` | n/a | no leak | no leak |
| `log_statement='all'` + both length settings = 0 | no leak | no leak | no leak |
| `pg_stat_statements` and `pg_stat_activity` (any setting) | no value | no value | no value |

Server-side error text: `ERROR: invalid input syntax ...` echoes the offending VALUE when a cast fails (PostgreSQL behaviour); the `CONTEXT` line for the bind parameter is masked (`$1 = '...'`). The platform functions never cast a candidate secret, never `RAISE` it, and the service maps a value PostgreSQL cannot carry (NUL, non-string) to a non-credential string (`_db_secret`), so no error message holds one.

## What the application now does (code, cannot be bypassed by configuration except one explicit opt-out)
`clinical/parameter_logging_guard.py` reads, with `current_setting`, the values in force for the platform connection itself and refuses (503 `service_unavailable`, a CRITICAL log naming the SETTINGS only) every call that would send a secret — `login`, `activation_begin`, `activation_complete`, `change_password` — when:
* `log_parameter_max_length_on_error <> 0`; or
* `log_parameter_max_length <> 0` AND (`log_statement = 'all'` OR `log_min_duration_statement >= 0`); or
* `auto_explain.log_min_duration >= 0` AND `auto_explain.log_parameter_max_length` exists and is `<> 0` (PostgreSQL 16 and later).
The verdict is cached for 5 minutes. `CLINICAL_PLATFORM_ALLOW_PARAMETER_LOGGING=1` disables the refusal (development only; any other value does not). Tests: `clinical/tests/test_onb41_parameter_logging_guard.py` (matrix, cache, opt-out, real server, refusal on every secret-carrying call).

**Limits, stated:** the guard sees only settings visible to the connection (an `auto_explain` that is not loaded into that session shows no setting; a log shipper or a network tap that records the wire protocol is outside the database); it cannot see the log destination; and a logging setting changed after the 5-minute cache is picked up at the next refresh.

## Mandatory DBA settings (the application cannot guarantee them)
1. `ALTER ROLE clinical_platform SET log_parameter_max_length = 0;` and `ALTER ROLE clinical_platform SET log_parameter_max_length_on_error = 0;` (the second is the default). These are superuser-only settings, so the role cannot undo them.
2. If `auto_explain` is loaded (PostgreSQL 16 and later): `ALTER ROLE clinical_platform SET auto_explain.log_parameter_max_length = 0;` (or do not log nested statements for that role).
3. Never enable `log_statement = 'all'`, `log_min_duration_statement` or statement-level audit extensions (pgaudit with `pgaudit.log_parameter = on`) for that role without (1).
4. Protect the log destination as a place where other secrets may appear; rotate the logs under the hospital's retention rules.
5. Confirm on the hospital's own PostgreSQL major version (tested here on 15, 16, 17 only) by running the probe procedure above or `clinical/tests/test_onb41_parameter_logging_guard.py` against a staging database.
