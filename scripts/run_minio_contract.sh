#!/usr/bin/env bash
# The on-site report store contract against a REAL MinIO server, started here in a throw-away container.
#
# What it does, in order:
#   1. makes a throw-away self-signed certificate for localhost (the store refuses plain http, as it must in a hospital);
#   2. starts MinIO in Docker with that certificate (root credentials are random and never printed);
#   3. creates a bucket WITH Object Lock (`mc mb --with-lock`) and a GEPER user that carries ONLY
#      deployment/minio/geper-user-policy.json (plus the two read-only bucket calls the contract's preflight makes,
#      deployment/minio/contract-preflight-policy.json);
#   4. runs `scripts/run_artifact_store_contract.py contract --s3-compatible-endpoint https://localhost:PORT` as that user, delete probes
#      included, and writes the evidence JSON;
#   5. stops and removes the container and its data whatever happened.
#
# Needs: docker, openssl, and a Python with boto3 + pytest that can import `clinical` (pip install -e . ; pip install -r clinical/requirements-dev.lock).
#
#   MINIO_IMAGE=minio/minio:RELEASE...@sha256:...   (optional; the default below)
#   MINIO_PORT=9000                                 (optional)
#   PYTHON=python                                   (optional)
#   EVIDENCE_FILE=minio-contract-evidence.json      (optional)
#
# This is the CI stand-in for a hospital's store. A PASS here says GEPER's store code and policy work against this MinIO release; the
# hospital still runs the same contract once against its own MinIO (docs/ONSITE_OFFLINE_INSTALL.md, step 6).
set -euo pipefail
cd "$(dirname "$0")/.."

MINIO_TAG="${MINIO_TAG:-RELEASE.2025-04-22T22-12-26Z}"
# MINIO_IMAGE overrides everything. Otherwise try the pinned release on quay.io and Docker Hub, then the newest RELEASE tag that
# quay.io lists. Whatever is used is printed with its digest, so the job can be pinned by digest once a run passes.
if [ -z "${MINIO_IMAGE:-}" ]; then
  candidates="quay.io/minio/minio:$MINIO_TAG minio/minio:$MINIO_TAG"
  newest="$(curl -fsS 'https://quay.io/api/v1/repository/minio/minio/tag/?limit=50&onlyActiveTags=true' 2>/dev/null \
    | python3 -c 'import json,sys; t=[x["name"] for x in json.load(sys.stdin)["tags"] if x["name"].startswith("RELEASE.") and x["name"].count(".") == 1 and "cpuv1" not in x["name"]]; print(sorted(t)[-1] if t else "")' 2>/dev/null || true)"
  [ -n "$newest" ] && candidates="$candidates quay.io/minio/minio:$newest"
  for candidate in $candidates; do
    if out="$(docker pull -q "$candidate" 2>&1)"; then MINIO_IMAGE="$candidate"; break; fi
    echo "could not pull $candidate: $out"
  done
  [ -n "${MINIO_IMAGE:-}" ] || { echo "no MinIO image could be pulled"; exit 1; }
fi
PORT="${MINIO_PORT:-9000}"
PY="${PYTHON:-python}"
EVIDENCE="${EVIDENCE_FILE:-minio-contract-evidence.json}"
BUCKET="geper-contract-$(date +%s)"
PREFIX="geper"
NAME="geper-minio-contract-$$"

WORK="$(mktemp -d)"
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  # the container wrote its data as root; remove it from inside a container rather than needing sudo here
  docker run --rm -v "$WORK:/w" --entrypoint sh "$MINIO_IMAGE" -c 'rm -rf /w/data /w/mc' >/dev/null 2>&1 || true
  rm -rf -- "$WORK"
}
trap cleanup EXIT

mkdir -p "$WORK/certs" "$WORK/data" "$WORK/mc/certs/CAs" "$WORK/policies"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" \
  -keyout "$WORK/certs/private.key" -out "$WORK/certs/public.crt" 2>/dev/null
cp "$WORK/certs/public.crt" "$WORK/mc/certs/CAs/public.crt"
chmod 644 "$WORK/certs/private.key"  # read inside the container; the key is throw-away and dies with $WORK

ROOT_USER="root$(openssl rand -hex 6)"
ROOT_PASS="$(openssl rand -hex 24)"
APP_USER="geper$(openssl rand -hex 6)"
APP_PASS="$(openssl rand -hex 24)"
echo "::add-mask::$ROOT_PASS" 2>/dev/null || true
echo "::add-mask::$APP_PASS" 2>/dev/null || true

for f in geper-user-policy.json contract-preflight-policy.json; do
  sed -e "s/REPLACE_BUCKET/$BUCKET/g" -e "s/REPLACE_PREFIX/$PREFIX/g" "deployment/minio/$f" > "$WORK/policies/$f"
done

docker run -d --name "$NAME" -p "127.0.0.1:$PORT:9000" \
  -e MINIO_ROOT_USER="$ROOT_USER" -e MINIO_ROOT_PASSWORD="$ROOT_PASS" \
  -v "$WORK/data:/data" -v "$WORK/certs:/certs:ro" -v "$WORK/mc:/mc" -v "$WORK/policies:/policies:ro" \
  "$MINIO_IMAGE" server /data --certs-dir /certs >/dev/null
echo "MinIO image: $MINIO_IMAGE"
docker image inspect --format 'MinIO image digest: {{join .RepoDigests ", "}}' "$MINIO_IMAGE" || true

if docker exec "$NAME" sh -c 'command -v mc' >/dev/null 2>&1; then
  mc() { docker exec -e MC_CONFIG_DIR=/mc "$NAME" mc "$@"; }
else
  # this server image ships without the client: run the client image on the host network with the same config and policy files
  MC_IMAGE="${MC_IMAGE:-quay.io/minio/mc:RELEASE.2025-04-16T18-13-26Z}"
  mc() { docker run --rm --network host -e MC_CONFIG_DIR=/mc -v "$WORK/mc:/mc" -v "$WORK/policies:/policies:ro" "$MC_IMAGE" "$@"; }
  MC_ALIAS_URL="https://localhost:$PORT"
fi
for _ in $(seq 1 60); do
  if mc alias set local "${MC_ALIAS_URL:-https://localhost:9000}" "$ROOT_USER" "$ROOT_PASS" >/dev/null 2>&1 && mc admin info local >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
mc --version | head -1
mc admin info local >/dev/null || { docker logs "$NAME" | tail -50; echo "MinIO did not come up"; exit 1; }

mc mb --with-lock "local/$BUCKET"
mc admin user add local "$APP_USER" "$APP_PASS" >/dev/null
mc admin policy create local geper-user /policies/geper-user-policy.json
mc admin policy create local geper-contract-preflight /policies/contract-preflight-policy.json
mc admin policy attach local geper-user --user "$APP_USER"
mc admin policy attach local geper-contract-preflight --user "$APP_USER"

set +e
AWS_ACCESS_KEY_ID="$APP_USER" AWS_SECRET_ACCESS_KEY="$APP_PASS" \
  env -u AWS_ENDPOINT_URL -u AWS_ENDPOINT_URL_S3 -u AWS_PROFILE \
  "$PY" scripts/run_artifact_store_contract.py contract \
    --s3-compatible-endpoint "https://localhost:$PORT" --ca-bundle "$WORK/certs/public.crt" \
    --bucket "$BUCKET" --confirm-disposable-bucket "$BUCKET" --region us-east-1 \
    --lock-mode GOVERNANCE --retention-days 1 --prefix "$PREFIX" \
    --include-denied-delete-probes --evidence-file "$EVIDENCE"
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
  echo "---- MinIO server log (last 40 lines) ----"
  docker logs "$NAME" 2>&1 | tail -40
fi
exit "$rc"
