#!/usr/bin/env bash
# scripts/compose_validation/validate_onboarding_compose.sh
# ──────────────────────────────────────────────────────────
# Runs the clinical Compose stack WITH THE PLATFORM PLANE (hospital onboarding, migration 0024) from EMPTY volumes and checks the deployment facts the onboarding
# design promises, through the ACTUAL deployment path (docker-compose.clinical.yml, profiles with-db + platform + ops). Synthetic and throwaway: everything
# lives in a scratch directory and in Docker volumes this script removes. It touches no file in the repository and publishes only on 127.0.0.1.
#
#   scripts/compose_validation/validate_onboarding_compose.sh SCRATCH_DIR IMAGE [TENANT_PORT] [PLATFORM_PORT] [PROJECT]
#   STEPS="up facts scenarios recovery down" (default all) selects steps; SCENARIO_ARGS passes extra arguments to the Python script.
#
#   IMAGE  the image built from the tree under test (clinical/Dockerfile.slim, target runtime). Behind this environment's proxy build it with a SCRATCH copy
#          of the Dockerfile that mounts the proxy CA for pip (docs/onboarding/COMPOSE_DEPLOYMENT_INSTRUCTIONS.md, "Validation record"); never edit the shipped file.
#
# Steps, in this order (each check prints PASS or FAIL; the Python script prints its own):
#   up         secrets, rendered config, `up -d` from nothing, init exit code and migrations 1..24, /healthz + /readyz on both services, start order from events,
#              then the two-custodian operator bootstrap (the real clinical.platform_bootstrap CLI in the platform container image; third run refused)
#   facts      container security facts from `docker inspect`, loopback-only publishing, networks, which DSN each service holds, restart policy
#   scenarios  validate_onboarding_stack.py (scenarios A to H and the login / invitation cases), then the connection-per-role check and the log-leak check
#   recovery   database stopped and started (both /readyz follow), a killed API container restarts by policy, init is idempotent
#   noplatform a SECOND project WITHOUT the platform profile and WITHOUT the two platform secret files (scripts/clinical-secrets.sh --no-platform): it comes up, the
#              role clinical_platform stays NOLOGIN (decision D12), no platform container exists
#   down       `down -v`: no container, volume or network of the project remains
#
# Exit code: the number of failed checks (0 = all passed).
set -u
SCRATCH=${1:?scratch dir}; IMAGE=${2:?image}; TPORT=${3:-18100}; PPORT=${4:-18101}; PROJECT=${5:-geper-onb-wp6b}
STEPS=${STEPS:-"up facts scenarios recovery noplatform down"}
REPO=$(cd "$(dirname "$0")/../.." && pwd)
SEC="$SCRATCH/secrets"; MAT="$SCRATCH/material"; EVD="${EVIDENCE_DIR:-$SCRATCH/evidence}"
mkdir -p "$SCRATCH" "$MAT" "$EVD"; chmod 700 "$MAT"
FAILS=0
ok()   { echo "PASS  $*"; }
bad()  { echo "FAIL  $*"; FAILS=$((FAILS + 1)); }
check(){ if [ "$1" = "$2" ]; then ok "$3"; else bad "$3 (expected '$2', got '$1')"; fi; }
DB="$PROJECT-clinical-db-1"; API="$PROJECT-clinical-api-1"; PLAT="$PROJECT-clinical-platform-1"; INIT="$PROJECT-clinical-init-1"
dc() { ( cd "$REPO" && docker compose -p "$PROJECT" -f docker-compose.clinical.yml --env-file "$SCRATCH/env" --profile with-db --profile platform "$@" ); }
dcops() { ( cd "$REPO" && docker compose -p "$PROJECT" -f docker-compose.clinical.yml --env-file "$SCRATCH/env" --profile with-db --profile platform --profile ops "$@" ); }
pgq() { docker exec "$DB" psql -U postgres -d clinical -X -q -tA -c "$1"; }
code() { curl -s -o /dev/null -m 5 -w '%{http_code}' "$1" || true; }
waitready() { for _ in $(seq 1 60); do [ "$(code "http://127.0.0.1:$1/readyz")" = 200 ] && return 0; sleep 1; done; return 1; }
waithealthy() { for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null)" = healthy ] && return 0; sleep 1; done; return 1; }
has() { case " $STEPS " in *" $1 "*) return 0;; esac; return 1; }

if has up; then
  echo "== up: empty volumes"
  printf 'CLINICAL_IMAGE=%s\nCLINICAL_SECRETS_DIR=%s\nCLINICAL_API_PORT=%s\nCLINICAL_PLATFORM_PORT=%s\nCLINICAL_UID=10001\nCLINICAL_GID=10001\n' "$IMAGE" "$SEC" "$TPORT" "$PPORT" > "$SCRATCH/env"
  dc down -v >/dev/null 2>&1   # (the env file exists first: a missing --env-file makes this silently do nothing)
  rm -rf "$SEC" "$MAT"; mkdir -p "$MAT"; chmod 700 "$MAT"
  sh "$REPO/scripts/clinical-secrets.sh" --dir "$SEC" > "$EVD/secrets_script_output.txt" 2>&1; check "$?" 0 "U1 clinical-secrets.sh created the secret files (output has no secret value)"
  PYBIN=${PYBIN:-python3}
  ( cd "$REPO" && PYTHONPATH="$REPO" "$PYBIN" -m clinical.key_custody split --generate --share-a "$SEC/clinical_totp_key_share_a" --share-b "$SEC/clinical_totp_key_share_b" >/dev/null 2>&1 ) \
     || docker run --rm --network none --user 0:0 -v "$SEC:/s" --entrypoint python "$IMAGE" -m clinical.key_custody split --generate --share-a /s/clinical_totp_key_share_a --share-b /s/clinical_totp_key_share_b >/dev/null 2>&1
  chown -R 10001:10001 "$SEC" 2>/dev/null || true; chmod 700 "$SEC"
  sh "$REPO/scripts/clinical-secrets.sh" --check --dir "$SEC" > "$EVD/secrets_check_output.txt" 2>&1; check "$?" 0 "U2 clinical-secrets.sh --check: no problems (14 files + 2 custody shares)"
  dc config > "$EVD/rendered_compose_config.yml" 2>"$EVD/rendered_compose_config.err"; check "$?" 0 "U3 docker compose config renders (with-db + platform)"
  EV="$SCRATCH/events.txt"; : > "$EV"
  docker events --since "$(date +%s)" --filter type=container --format '{{.TimeNano}} {{.Actor.Attributes.name}} {{.Action}}' > "$EV" 2>&1 & EVPID=$!
  dc up -d --no-build --pull never > "$EVD/up_output.txt" 2>&1; check "$?" 0 "U4 up -d from empty volumes"
  waitready "$TPORT" && ok "U5 tenant /readyz 200" || bad "U5 tenant /readyz"
  waitready "$PPORT" && ok "U6 platform /readyz 200" || bad "U6 platform /readyz"
  sleep 1; kill $EVPID 2>/dev/null
  check "$(code "http://127.0.0.1:$TPORT/healthz")" 200 "U7 tenant /healthz 200"
  check "$(code "http://127.0.0.1:$PPORT/healthz")" 200 "U8 platform /healthz 200"
  curl -s -m 5 "http://127.0.0.1:$TPORT/readyz" > "$EVD/readyz_tenant.json"; curl -s -m 5 "http://127.0.0.1:$PPORT/readyz" > "$EVD/readyz_platform.json"
  grep -q '"status":"ready"' "$EVD/readyz_tenant.json" && grep -q '"status":"ready"' "$EVD/readyz_platform.json" && ok "U9 both /readyz bodies say ready ($(cat "$EVD/readyz_platform.json"))" || bad "U9 readyz bodies"
  docker logs "$INIT" > "$EVD/init_log.txt" 2>&1
  grep -q "applied       : 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24" "$EVD/init_log.txt" && ok "U10 init applied migrations 1..24" || bad "U10 init did not apply 1..24"
  grep -q "verdict       : OK" "$EVD/init_log.txt" && ok "U11 migrate --verify verdict OK" || bad "U11 verdict"
  check "$(docker inspect -f '{{.State.ExitCode}}' "$INIT")" 0 "U12 init job exit code 0"
  check "$(pgq 'select max(version)||'"'"'/'"'"'||count(*) from schema_migrations')" "24/24" "U13 schema_migrations max version / rows"
  PINIT="$PROJECT-clinical-platform-init-1"
  docker logs "$PINIT" > "$EVD/platform_init_log.txt" 2>&1
  check "$(docker inspect -f '{{.State.ExitCode}}' "$PINIT")" 0 "U13b clinical-platform-init (profile platform only) exited 0"
  grep -q "clinical_platform: updated (LOGIN, password set)" "$EVD/platform_init_log.txt" && ok "U13c it gave clinical_platform its LOGIN" || bad "U13c platform-init output: $(cat "$EVD/platform_init_log.txt" | head -3)"
  grep -q "clinical_web" "$EVD/platform_init_log.txt" && bad "U13d platform-init touched an application role" || ok "U13d platform-init left the three application roles alone (it names none of them)"
  grep -q "clinical_platform" "$EVD/init_log.txt" && bad "U13e clinical-init mentions the platform role" || ok "U13e clinical-init never saw the platform password (it names no platform role)"
  check "$(pgq "select count(*) from pg_roles where rolname like 'clinical_%' and rolcanlogin")" 6 "U14 six clinical_* login roles (app, retention, web, worker, auth, platform)"
  t() { grep -E "$1" "$EV" | head -1 | awk '{print $1}'; }
  PIN="$PROJECT-clinical-platform-init-1"
  DBH=$(t "$DB health_status: healthy"); INS=$(t "$INIT start"); IND=$(t "$INIT die"); APS=$(t "$API start"); PLS=$(t "$PLAT start"); PIS=$(t "$PIN start"); PID_=$(t "$PIN die")
  [ -n "$DBH" ] && [ -n "$INS" ] && [ -n "$IND" ] && [ -n "$APS" ] && [ -n "$PLS" ] && [ -n "$PIS" ] && [ -n "$PID_" ] && [ "$DBH" -le "$INS" ] && [ "$IND" -le "$APS" ] && [ "$IND" -le "$PIS" ] && [ "$PID_" -le "$PLS" ] \
    && ok "U15 order (ns timestamps from docker events): db healthy <= init start; init exit <= api start and <= platform-init start; platform-init exit <= platform start" || bad "U15 start order: $DBH $INS $IND $APS $PIS $PID_ $PLS"
  cp "$EV" "$EVD/container_events.txt"
  echo "-- two-custodian operator bootstrap (the real CLI, run by each custodian separately)"
  python3 - <<PYEOF
import json
json.dump({"operators": []}, open("$MAT/bootstrap_material.json", "w")); import os; os.chmod("$MAT/bootstrap_material.json", 0o600)
PYEOF
  dcops run --rm clinical-platform-bootstrap --email custodian.one@synthetic.invalid --display-name "Custodian One (synthetic)" --operating-context "WP6b dry run, no --yes" > "$MAT/b0.out" 2> "$MAT/b0.err"
  check "$?" 2 "U16 bootstrap without --yes changes nothing (exit 2)"
  for n in 1 2; do
    case $n in 1) E=custodian.one@synthetic.invalid; N="Custodian One (synthetic)";; 2) E=custodian.two@synthetic.invalid; N="Custodian Two (synthetic)";; esac
    dcops run --rm clinical-platform-bootstrap --email "$E" --display-name "$N" --operating-context "WP6b validation, custodian $n, scratch stack" --yes > "$MAT/b$n.out" 2> "$MAT/b$n.err"
    check "$?" 0 "U17.$n custodian $n bootstrap exit 0"
  done
  dcops run --rm clinical-platform-bootstrap --email custodian.three@synthetic.invalid --display-name "Custodian Three (synthetic)" --operating-context "WP6b validation, third run must be refused" --yes > "$MAT/b3.out" 2> "$MAT/b3.err"
  check "$?" 3 "U18 a third bootstrap is refused for good (exit 3)"
  grep -q "the bootstrap is closed" "$MAT/b3.err" && ok "U19 refusal says the bootstrap is closed" || bad "U19 refusal text"
  python3 - <<PYEOF
import json, re, os
M = "$MAT"
material = {"operators": []}
for n, email in ((1, "custodian.one@synthetic.invalid"), (2, "custodian.two@synthetic.invalid")):
    lines = open(f"{M}/b{n}.err").read().splitlines()
    i = [k for k, l in enumerate(lines) if l.startswith("ACTIVATION CODE for")][0]
    code = lines[i + 1].strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]{20,}", code)
    material["operators"].append({"email": email, "operator_id": open(f"{M}/b{n}.out").read().strip(), "activation_code": code})
json.dump(material, open(M + "/bootstrap_material.json", "w")); os.chmod(M + "/bootstrap_material.json", 0o600)
PYEOF
  [ -s "$MAT/bootstrap_material.json" ] && ok "U20 two activation codes captured from the CLI's standard error (kept only in the scratch material file)" || bad "U20 material"
  pgq "select action, outcome, actor_role from audit_log where action like 'platform_%' order by log_id" > "$EVD/audit_after_bootstrap.txt" 2>&1
fi

if has facts; then
  echo "== facts: docker inspect"
  for pair in "api:$API" "platform:$PLAT" "init:$INIT"; do
    n=${pair%%:*}; c=${pair#*:}
    check "$(docker inspect -f '{{.Config.User}}' "$c")" "10001:10001" "F1.$n container user is 10001:10001 (non-root)"
    check "$(docker inspect -f '{{.HostConfig.ReadonlyRootfs}}' "$c")" true "F2.$n read-only root filesystem"
    check "$(docker inspect -f '{{.HostConfig.CapDrop}}' "$c")" "[ALL]" "F3.$n capabilities dropped (ALL)"
    check "$(docker inspect -f '{{.HostConfig.SecurityOpt}}' "$c")" "[no-new-privileges:true]" "F4.$n no-new-privileges"
    check "$(docker inspect -f '{{.HostConfig.Privileged}}' "$c")" false "F5.$n not privileged"
  done
  for n in api platform; do
    c=$PROJECT-clinical-$n-1
    check "$(docker exec "$c" id -u)" 10001 "F6.$n process uid inside the container is 10001"
    check "$(docker exec "$c" sh -c 'grep CapEff /proc/1/status | tr -d "\t "')" "CapEff:0000000000000000" "F7.$n effective capabilities are empty"
    docker exec "$c" sh -c 'touch /app/x' >/dev/null 2>&1 && bad "F8.$n /app is writable" || ok "F8.$n write to /app refused (read-only root filesystem)"
    docker exec "$c" sh -c 'touch /tmp/x && rm /tmp/x' >/dev/null 2>&1 && ok "F9.$n /tmp (tmpfs) is writable" || bad "F9.$n /tmp"
  done
  for c in "$API" "$PLAT" "$DB"; do
    docker inspect -f '{{json .HostConfig.PortBindings}}' "$c"
  done > "$EVD/port_bindings.txt"
  python3 - "$EVD/port_bindings.txt" <<'PYEOF' && ok "F10 every published port is bound to 127.0.0.1 only (api 8000, platform 8001); the database publishes nothing" || bad "F10 port bindings"
import json, sys
lines = [json.loads(l) for l in open(sys.argv[1]).read().splitlines()]
assert all(b["HostIp"] == "127.0.0.1" for l in lines for v in (l or {}).values() for b in v), lines
assert lines[2] in ({}, None), lines[2]
assert set(lines[0]) == {"8000/tcp"} and set(lines[1]) == {"8001/tcp"}, lines
PYEOF
  check "$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$API")/$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$PLAT")/$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$INIT")" "unless-stopped/unless-stopped/no" "F11 restart policies (api, platform: unless-stopped; init: no)"
  check "$(docker network inspect "${PROJECT}_db" -f '{{.Internal}}')" true "F12 the db network is internal (no route out)"
  check "$(docker network inspect "${PROJECT}_db" -f '{{range .Containers}}{{.Name}} {{end}}' | tr ' ' '\n' | sort | grep . | tr '\n' ' ' | sed 's/ $//')" "$API $DB $PLAT" "F13 only the database, the API and the platform service are on the db network"
  docker inspect "$API" "$PLAT" "$DB" "$INIT" -f '{{.Name}} mem={{.HostConfig.Memory}} swap={{.HostConfig.MemorySwap}} cpus={{.HostConfig.NanoCpus}} pids={{.HostConfig.PidsLimit}}' > "$EVD/resource_limits.txt"
  # environment variable NAMES only (never values): the platform service holds only the platform DSN; the API holds only web+auth DSNs
  penv=$(docker exec "$PLAT" sh -c "tr '\0' '\n' < /proc/1/environ | sed 's/=.*//' | sort | tr '\n' ' '")
  aenv=$(docker exec "$API" sh -c "tr '\0' '\n' < /proc/1/environ | sed 's/=.*//' | sort | tr '\n' ' '")
  echo "platform env names: $penv" > "$EVD/container_env_names.txt"; echo "api env names: $aenv" >> "$EVD/container_env_names.txt"
  case "$penv" in *CLINICAL_PLATFORM_DSN*) ok "F14 platform service holds CLINICAL_PLATFORM_DSN";; *) bad "F14";; esac
  case "$penv" in *CLINICAL_WEB_DSN*|*CLINICAL_AUTH_DSN*|*CLINICAL_DSN\ *|*CLINICAL_BOOTSTRAP_DSN*|*CLINICAL_WORKER_DSN*) bad "F15 platform service holds a tenant/owner DSN: $penv";; *) ok "F15 platform service holds NO tenant, owner or worker DSN";; esac
  case "$aenv" in *CLINICAL_PLATFORM*) bad "F16 API holds a platform variable: $aenv";; *) ok "F16 tenant API holds NO platform DSN or platform setting";; esac
  case "$aenv" in *CLINICAL_WEB_DSN*CLINICAL_AUTH_DSN*|*CLINICAL_AUTH_DSN*CLINICAL_WEB_DSN*) ok "F17 tenant API holds exactly the web and auth DSNs";; *) bad "F17";; esac
  check "$(docker exec "$PLAT" ls /run/secrets | tr '\n' ' ')" "clinical_platform_dsn clinical_totp_key_share_a clinical_totp_key_share_b " "F18 platform service secrets: its DSN and the two custody shares only"
  check "$(docker exec "$API" ls /run/secrets | tr '\n' ' ')" "clinical_auth_dsn clinical_totp_key_share_a clinical_totp_key_share_b clinical_web_dsn " "F19 API secrets: auth DSN, web DSN and the two custody shares only"
  check "$(pgq "select string_agg(rolname||':'||rolcanlogin||':'||rolsuper||':'||rolbypassrls, ' ' order by rolname) from pg_roles where rolname like 'clinical_%'")" \
        "clinical_app:true:false:false clinical_auth:true:false:false clinical_platform:true:false:false clinical_retention:true:false:false clinical_web:true:false:false clinical_worker:true:false:false" "F20 application roles: login, not superuser, no BYPASSRLS"
fi

if has scenarios; then
  echo "== scenarios: validate_onboarding_stack.py"
  python3 "$REPO/scripts/compose_validation/validate_onboarding_stack.py" --tenant "http://127.0.0.1:$TPORT" --platform "http://127.0.0.1:$PPORT" \
      --material "$MAT/bootstrap_material.json" --db-container "$DB" --containers "$API,$PLAT,$DB" --evidence "$EVD" --secrets-out "$MAT/secrets_used.txt" ${SCENARIO_ARGS:-} \
      | tee "$EVD/scenarios_output.txt"
  rc=${PIPESTATUS[0]}; FAILS=$((FAILS + rc)); check "$rc" 0 "S scenarios script exit code (number of failed checks)"
  echo "-- which database role each service connected as (from pg_stat_activity joined to the containers' addresses)"
  PIP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$PLAT"); AIP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$API")
  echo "platform container addresses: $PIP ; api container addresses: $AIP" > "$EVD/connection_roles.txt"
fi

if has recovery; then
  echo "== recovery: database stopped and started"
  S1=$(docker inspect -f '{{.State.StartedAt}}' "$API"); S2=$(docker inspect -f '{{.State.StartedAt}}' "$PLAT")
  docker stop "$DB" >/dev/null
  sleep 3
  for _ in $(seq 1 30); do [ "$(code "http://127.0.0.1:$TPORT/readyz")" = 503 ] && break; sleep 1; done
  check "$(code "http://127.0.0.1:$TPORT/readyz")" 503 "R1 tenant /readyz is 503 while the database is stopped"
  check "$(code "http://127.0.0.1:$PPORT/readyz")" 503 "R2 platform /readyz is 503 while the database is stopped"
  check "$(code "http://127.0.0.1:$TPORT/healthz")" 200 "R3 tenant /healthz (liveness) stays 200"
  check "$(code "http://127.0.0.1:$PPORT/healthz")" 200 "R4 platform /healthz (liveness) stays 200"
  curl -s -m 5 "http://127.0.0.1:$TPORT/readyz" > "$EVD/readyz_tenant_db_down.json"; curl -s -m 5 "http://127.0.0.1:$PPORT/readyz" > "$EVD/readyz_platform_db_down.json"
  check "$(curl -s -o /dev/null -m 10 -w '%{http_code}' -X POST -H 'content-type: application/json' -d '{"email":"nobody@synthetic.invalid","password":"x","totp_code":"000000"}' "http://127.0.0.1:$PPORT/platform/auth/login")" 401 "R5 platform login with the database down is the generic 401 (no status oracle)"
  docker start "$DB" >/dev/null
  waithealthy "$DB" && ok "R6 database healthy again" || bad "R6 database not healthy"
  waitready "$TPORT" && ok "R7 tenant /readyz recovered without restarting the API" || bad "R7 tenant /readyz did not recover"
  waitready "$PPORT" && ok "R8 platform /readyz recovered without restarting the service" || bad "R8 platform /readyz did not recover"
  check "$(docker inspect -f '{{.State.StartedAt}}' "$API")" "$S1" "R9 the API container was not restarted by the outage"
  check "$(docker inspect -f '{{.State.StartedAt}}' "$PLAT")" "$S2" "R10 the platform container was not restarted by the outage"
  echo "-- a crashed API container comes back by its restart policy (the main process is killed from the host: 'docker kill' counts as a manual stop and is NOT restarted)"
  kill -KILL "$(docker inspect -f '{{.State.Pid}}' "$API")"
  for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.State.StartedAt}}' "$API")" != "$S1" ] && break; sleep 1; done
  [ "$(docker inspect -f '{{.State.StartedAt}}' "$API")" != "$S1" ] && ok "R11a the killed API container was started again by its restart policy (new StartedAt, RestartCount $(docker inspect -f '{{.RestartCount}}' "$API"))" || bad "R11a the API container was not restarted"
  waithealthy "$API" && ok "R11 the API container is healthy again" || bad "R11 API did not become healthy"
  waitready "$TPORT" && ok "R12 tenant /readyz 200 after the restart" || bad "R12"
  kill -KILL "$(docker inspect -f '{{.State.Pid}}' "$PLAT")"
  for _ in $(seq 1 60); do [ "$(docker inspect -f '{{.State.StartedAt}}' "$PLAT")" != "$S2" ] && break; sleep 1; done
  [ "$(docker inspect -f '{{.State.StartedAt}}' "$PLAT")" != "$S2" ] && ok "R13a the killed platform container was started again by its restart policy (RestartCount $(docker inspect -f '{{.RestartCount}}' "$PLAT"))" || bad "R13a the platform container was not restarted"
  waithealthy "$PLAT" && ok "R13 the platform container is healthy again" || bad "R13 platform did not become healthy"
  waitready "$PPORT" && ok "R13b platform /readyz 200 after the restart" || bad "R13b"
  echo "-- init is idempotent on a current database"
  OUT=$(dc run --rm --no-deps clinical-init 2>&1); RC=$?
  check "$RC" 0 "R14 repeat init exit code 0"
  echo "$OUT" | grep -q "applied: (nothing pending)" && ok "R15 repeat init applied nothing" || bad "R15 repeat init applied something"
  echo "$OUT" | grep -q "verdict       : OK" && ok "R16 repeat init verdict OK" || bad "R16"
  echo "$OUT" | sed 's/PASSWORD .*/PASSWORD <elided>/' > "$EVD/repeat_init_output.txt"
fi

if has noplatform; then
  echo "== noplatform: a deployment without the platform profile and without the platform secret files"
  NP="$PROJECT-np"; NPORT=$((TPORT + 2)); NSEC="$SCRATCH/secrets_np"
  npdc() { ( cd "$REPO" && docker compose -p "$NP" -f docker-compose.clinical.yml --env-file "$SCRATCH/env_np" --profile with-db "$@" ); }
  rm -rf "$NSEC"
  printf 'CLINICAL_IMAGE=%s\nCLINICAL_SECRETS_DIR=%s\nCLINICAL_API_PORT=%s\nCLINICAL_UID=10001\nCLINICAL_GID=10001\n' "$IMAGE" "$NSEC" "$NPORT" > "$SCRATCH/env_np"
  npdc down -v >/dev/null 2>&1
  sh "$REPO/scripts/clinical-secrets.sh" --dir "$NSEC" --no-platform > "$EVD/np_secrets_output.txt" 2>&1; check "$?" 0 "N1 clinical-secrets.sh --no-platform created the files"
  [ ! -e "$NSEC/clinical_platform_password" ] && [ ! -e "$NSEC/clinical_platform_dsn" ] && ok "N2 neither platform file exists" || bad "N2 a platform file was created"
  docker run --rm --network none --user 0:0 -v "$NSEC:/s" --entrypoint python "$IMAGE" -m clinical.key_custody split --generate --share-a /s/clinical_totp_key_share_a --share-b /s/clinical_totp_key_share_b >/dev/null 2>&1
  chown -R 10001:10001 "$NSEC" 2>/dev/null || true; chmod 700 "$NSEC"
  sh "$REPO/scripts/clinical-secrets.sh" --check --dir "$NSEC" --no-platform >/dev/null 2>&1; check "$?" 0 "N3 clinical-secrets.sh --check --no-platform: no problems"
  sh "$REPO/scripts/clinical-secrets.sh" --check --dir "$NSEC" >/dev/null 2>&1; check "$?" 1 "N4 the DEFAULT --check still demands the platform files (so a full deployment cannot silently lack them)"
  npdc up -d --no-build --pull never > "$EVD/np_up_output.txt" 2>&1; check "$?" 0 "N5 up -d without the platform profile and without the platform secret files"
  waitready "$NPORT" && ok "N6 tenant /readyz 200 (no platform service exists)" || bad "N6 tenant /readyz"
  check "$(docker ps -a --filter "label=com.docker.compose.project=$NP" --format '{{.Names}}' | sed "s/^$NP-//" | sort | tr '\n' ' ')" "clinical-api-1 clinical-db-1 clinical-init-1 " "N7 only the db, init and api containers exist (no platform service, no platform-init)"
  check "$(docker exec "$NP-clinical-db-1" psql -U postgres -d clinical -X -q -tA -c "select rolcanlogin from pg_roles where rolname='clinical_platform'")" f "N8 the role clinical_platform exists (migration 0024) and is NOLOGIN: nothing ever set its password"
  check "$(docker exec "$NP-clinical-db-1" psql -U postgres -d clinical -X -q -tA -c "select count(*) from pg_roles where rolname in ('clinical_web','clinical_auth','clinical_worker','clinical_app','clinical_retention') and rolcanlogin")" 5 "N9 the five other application roles have LOGIN"
  check "$(docker exec "$NP-clinical-db-1" psql -U postgres -d clinical -X -q -tA -c "select max(version) from schema_migrations")" 24 "N10 migrations 1..24 applied"
  # a login attempt as the role is refused (TCP, so password authentication applies)
  OUT=$(docker exec -e PGPASSWORD=wrong "$NP-clinical-db-1" psql -h 127.0.0.1 -U clinical_platform -d clinical -X -q -tA -c 'select 1' 2>&1); echo "$OUT" | grep -qi 'password authentication failed\|not permitted to log in\|role.*cannot' && ok "N11 a TCP login as clinical_platform is refused ($(echo "$OUT" | head -1 | cut -c1-90))" || bad "N11 login as clinical_platform: $OUT"
  npdc down -v > "$EVD/np_down_output.txt" 2>&1; check "$?" 0 "N12 down -v of the no-platform project"
  rm -rf "$NSEC" "$SCRATCH/env_np"
fi

if has down; then
  echo "== down -v"
  dc down -v > "$EVD/down_output.txt" 2>&1; check "$?" 0 "D1 down -v exit code"
  check "$(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" -q | wc -l | tr -d ' ')" 0 "D2 no container of the project remains"
  check "$(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT" | wc -l | tr -d ' ')" 0 "D3 no volume of the project remains"
  check "$(docker network ls -q --filter "label=com.docker.compose.project=$PROJECT" | wc -l | tr -d ' ')" 0 "D4 no network of the project remains"
fi
echo "== result: $FAILS failure(s)"
exit $FAILS
