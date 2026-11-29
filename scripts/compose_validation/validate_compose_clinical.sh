#!/usr/bin/env bash
# scripts/compose_validation/validate_compose_clinical.sh
# ───────────────────────────────────────────────────────
# Runs the clinical Compose stack for real (bundled PostgreSQL 16, init job, API) and checks migrations 0012/0013 through the
# ACTUAL deployment path. Synthetic, throwaway: everything lives in a scratch directory and in Docker volumes this script
# removes. It touches no file in the repository and publishes the API only on 127.0.0.1:$PORT.
#
#   scripts/compose_validation/validate_compose_clinical.sh SCRATCH_DIR NEW_IMAGE OLD_IMAGE [PORT]
#
#   NEW_IMAGE  the image built from the tree under test        (e.g. geper-clinical:new)
#   OLD_IMAGE  an image built from a tree whose newest migration is 0011 (e.g. from `git archive <commit>`)
#
# Build the images first (clinical/Dockerfile.slim, target runtime). If your network needs a proxy CA for pip inside the
# build, supply it with a scratch copy of the Dockerfile; see docs/CLINICAL_DEPLOYMENT.md "Validation of the deployment path".
#
# Checks (each prints PASS/FAIL):
#   A1 fresh init chain      A2 repeat init     A3 `up -d` dependency order db -> init -> api
#   B1 upgrade from 0011 refuses without the audit index (exit 2), old API keeps serving, state is clean
#   B2 after the operator pre-build: preflight is clean, init applies 0013, API replaced and ready
#   C1 database down during init: clean failure (exit 1), API reports not_ready; recovery after the database returns
set -u
SCRATCH=${1:?scratch dir}; NEW=${2:?new image}; OLD=${3:?old image}; PORT=${4:-18000}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
SEC="$SCRATCH/secrets"; mkdir -p "$SCRATCH"
FAILS=0
ok()   { echo "PASS  $*"; }
bad()  { echo "FAIL  $*"; FAILS=$((FAILS + 1)); }
check(){ if [ "$1" = "$2" ]; then ok "$3"; else bad "$3 (expected '$2', got '$1')"; fi; }

rm -rf "$SEC"; sh "$REPO/scripts/clinical-secrets.sh" --dir "$SEC" >/dev/null 2>&1 || { echo "secrets script failed"; exit 2; }
chown -R 10001:10001 "$SEC" 2>/dev/null || true; chmod 700 "$SEC"
mkenv() { printf 'CLINICAL_IMAGE=%s\nCLINICAL_SECRETS_DIR=%s\nCLINICAL_API_PORT=%s\nCLINICAL_UID=10001\nCLINICAL_GID=10001\n' "$1" "$SEC" "$PORT" > "$2"; }
mkenv "$NEW" "$SCRATCH/env.new"; mkenv "$OLD" "$SCRATCH/env.old"
dc() { ( cd "$REPO" && docker compose -f docker-compose.clinical.yml --env-file "$SCRATCH/env.$1" --profile with-db "${@:2}" ); }
Q()  { docker exec geper-clinical-clinical-db-1 psql -U postgres -d clinical -tAc "$1"; }
ready() { for _ in $(seq 1 40); do curl -sf -m 2 "http://127.0.0.1:$PORT/readyz" >/dev/null && return 0; sleep 2; done; return 1; }
healthy() { for _ in $(seq 1 40); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0; sleep 2; done; return 1; }
cleanup() { dc new down -v >/dev/null 2>&1; }
trap cleanup EXIT

echo "== A1 fresh install"
dc new down -v >/dev/null 2>&1
dc new up -d --no-build --pull never clinical-db >/dev/null 2>&1; healthy geper-clinical-clinical-db-1 || bad "db never healthy"
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 0 "A1 init exit code"
echo "$OUT" | grep -q "applied: 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13" && ok "A1 applied 1..13" || bad "A1 did not apply 1..13"
echo "$OUT" | grep -q "verdict       : OK" && ok "A1 verify verdict OK" || bad "A1 verdict"
dc new up -d --no-build --pull never clinical-api >/dev/null 2>&1; ready && ok "A1 API ready" || bad "A1 API not ready"

echo "== A2 repeat"
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 0 "A2 repeat init exit code"; echo "$OUT" | grep -q "applied: (nothing pending)" && ok "A2 nothing pending" || bad "A2 applied something again"

echo "== A3 dependency order with one 'up -d' from nothing"
dc new down -v >/dev/null 2>&1
EV="$SCRATCH/events.txt"; : > "$EV"; docker events --since 0s --filter type=container --format '{{.Time}} {{.Actor.Attributes.name}} {{.Action}}' > "$EV" 2>&1 & EVPID=$!
sleep 1; dc new up -d --no-build --pull never >/dev/null 2>&1; ready; sleep 1; kill $EVPID 2>/dev/null
t() { grep -E "$1" "$EV" | head -1 | awk '{print $1}'; }
DBH=$(t "clinical-db-1 health_status: healthy"); INS=$(t "clinical-init-1 start"); IND=$(t "clinical-init-1 die"); APS=$(t "clinical-api-1 start")
[ -n "$DBH" ] && [ -n "$INS" ] && [ -n "$IND" ] && [ -n "$APS" ] && [ "$DBH" -le "$INS" ] && [ "$IND" -le "$APS" ] && ok "A3 db healthy ($DBH) <= init start ($INS); init exit ($IND) <= api start ($APS)" || bad "A3 order: $DBH $INS $IND $APS"

echo "== B1 upgrade from 0011"
dc new down -v >/dev/null 2>&1
dc old up -d --no-build --pull never >/dev/null 2>&1; ready && ok "B0 old stack ready" || bad "B0 old stack not ready"
check "$(Q 'select max(version) from schema_migrations')" 11 "B0 database at 0011"
curl -s -m 5 -X POST "http://127.0.0.1:$PORT/auth/login" -H 'content-type: application/json' -d '{"org_id":"00000000-0000-0000-0000-000000000000","email":"nobody@synthetic.invalid","password":"wrong-password-xyz"}' >/dev/null
[ "$(Q 'select count(*) from audit_log')" -gt 0 ] && ok "B1 the real API wrote audit rows" || bad "B1 no audit rows"
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 2 "B1 init refuses with exit 2"
echo "$OUT" | grep -q "migration 0013 refused" && ok "B1 refusal names 0013 and the cause" || bad "B1 refusal text"
echo "$OUT" | grep -q "Traceback" && bad "B1 traceback printed" || ok "B1 no traceback"
check "$(Q 'select max(version) from schema_migrations')" 12 "B1 state is clean (0012 applied, 0013 not)"
curl -sf -m 5 "http://127.0.0.1:$PORT/readyz" >/dev/null && ok "B1 old API still ready during the refusal" || bad "B1 old API not ready"

echo "== B2 operator pre-build, then upgrade"
Q 'CREATE INDEX CONCURRENTLY audit_org_timestamp ON audit_log (org_id, "timestamp", log_id)' >/dev/null
OUT=$(dc new run --rm --no-deps clinical-init python -m clinical.migrate --preflight 2>&1); echo "$OUT" | grep -q "prerequisites for pending migrations: none outstanding" && ok "B2 preflight clean" || bad "B2 preflight"
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 0 "B2 init exit code"; echo "$OUT" | grep -q "applied: 13" && ok "B2 applied 13" || bad "B2 did not apply 13"
dc new up -d --no-build --pull never --no-deps clinical-api >/dev/null 2>&1; ready && ok "B2 replaced API ready" || bad "B2 API not ready"
check "$(docker inspect -f '{{.Config.Image}}' geper-clinical-clinical-api-1)" "$NEW" "B2 API runs the new image"

echo "== C1 database down during init"
docker stop geper-clinical-clinical-db-1 >/dev/null
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 1 "C1 init exit code with the database down"
echo "$OUT" | grep -q "Traceback" && bad "C1 traceback printed" || ok "C1 clean connection message"
curl -s -m 5 "http://127.0.0.1:$PORT/readyz" | grep -q not_ready && ok "C1 API reports not_ready" || bad "C1 API readiness"
docker start geper-clinical-clinical-db-1 >/dev/null; healthy geper-clinical-clinical-db-1
OUT=$(dc new run --rm --no-deps clinical-init 2>&1); RC=$?
check "$RC" 0 "C1 init after the database returned"; ready && ok "C1 API ready again" || bad "C1 API did not recover"

echo "== result: $FAILS failure(s)"
exit $FAILS
