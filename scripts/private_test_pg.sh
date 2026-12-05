#!/usr/bin/env bash
# Start a PRIVATE, throwaway PostgreSQL cluster for ONE test runner and print the env exports for it.
#
# Why: the clinical DB fixtures DROP SCHEMAS. Two runners (two agents, two worktrees, a runner and a
# developer) pointed at one cluster destroy each other's state and produce spurious errors. Every runner
# therefore gets its own cluster dir and its own port, derived from the runner name.
#
# Usage:   eval "$(scripts/private_test_pg.sh start  <runner-name>)"     # prints exports
#          scripts/private_test_pg.sh stop <runner-name>
# Needs:   PostgreSQL 16 server binaries (PG_BIN, default /usr/lib/postgresql/16/bin). When run as root the
#          cluster is owned by the 'postgres' OS user. Data lives under ${GEPER_TEST_PG_ROOT:-/tmp/geper_test_pg}.
set -euo pipefail
cmd="${1:?start|stop}"; name="${2:?runner name}"
PG_BIN="${PG_BIN:-/usr/lib/postgresql/16/bin}"
root="${GEPER_TEST_PG_ROOT:-/tmp/geper_test_pg}"; dir="$root/$name"
# Stable port in 55000-59999 from the runner name; override with GEPER_TEST_PG_PORT.
port="${GEPER_TEST_PG_PORT:-$((55000 + $(printf '%s' "$name" | cksum | cut -d' ' -f1) % 5000))}"
pw="${GEPER_TEST_PG_PASSWORD:-testpw-$name}"
run() { if [ "$(id -u)" = 0 ]; then su postgres -c "$1"; else bash -c "$1"; fi; }
case "$cmd" in
  start)
    if [ ! -d "$dir/data" ]; then
      mkdir -p "$dir"; [ "$(id -u)" = 0 ] && chown postgres "$dir"
      printf '%s' "$pw" > "$dir/pw"; [ "$(id -u)" = 0 ] && chown postgres "$dir/pw"
      run "$PG_BIN/initdb -D '$dir/data' -U postgres --auth=scram-sha-256 --pwfile='$dir/pw' >/dev/null"
    fi
    run "$PG_BIN/pg_ctl -D '$dir/data' -o '-p $port -c listen_addresses=127.0.0.1 -c unix_socket_directories=$dir' -l '$dir/log' -w start >/dev/null" || true
    echo "export CLINICAL_TEST_DSN='postgresql://postgres:$pw@127.0.0.1:$port/postgres'"
    echo "export CLINICAL_TEST_DB_DISPOSABLE=1 CLINICAL_REQUIRE_DB=1"
    ;;
  stop)
    run "$PG_BIN/pg_ctl -D '$dir/data' -m fast stop" || true ;;
  *) echo "usage: $0 start|stop <runner-name>" >&2; exit 2 ;;
esac
