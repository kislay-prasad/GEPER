#!/usr/bin/env bash
# The application through a REAL PgBouncer (B12, W6): see docs/review/PGBOUNCER_VERIFICATION.md. SCRATCH PostgreSQL only.
#
#   W6_PGBOUNCER_BINS='1.22.0=/path/to/root1,1.26.1=/path/to/root2'   each root holds usr/sbin/pgbouncer and usr/lib/x86_64-linux-gnu (libevent, c-ares),
#                                                                      e.g. `apt-get download pgbouncer libevent-2.1-7t64 libcares2` and `dpkg-deb -x` each .deb
#                                                                      into the root. NOTHING is installed system-wide. PgBouncer refuses to run as root, so
#                                                                      the harness starts it with `-u postgres` (run this script as root or as that user).
#   CLINICAL_TEST_DSN=postgresql://postgres:PW@127.0.0.1:PORT/agent_db   a SCRATCH server; the harness REBUILDS schema public in that database
#   PYTHON=/path/to/python   (psycopg, pyotp, pytest, fastapi, the repository requirements)
#   W6_PGBOUNCER_MEASURED=out.json   (optional) the measurements as JSON
#
# About 20 minutes for two versions x four configurations (transaction/session x pool 1/4); most of it is the migration-runner harness.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${W6_PGBOUNCER_BINS:?set W6_PGBOUNCER_BINS (see the header)}"
: "${CLINICAL_TEST_DSN:?set CLINICAL_TEST_DSN to a scratch database}"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1
exec "${PYTHON:-python}" -m pytest -p no:cacheprovider -q --no-header -W ignore --tb=short -o python_files='w6_*.py' clinical/tests/w6_pgbouncer_checks.py "$@"
