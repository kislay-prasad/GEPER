#!/usr/bin/env bash
# EMULATED S3 (moto) checks for the final-artefact store, the doctor/runner and the disaster-recovery tool. NOT real S3.
#
#   MOTO_SERVER_BIN=/path/to/moto_server   (a venv with `moto[server]`; only needed for the server-mode runs)
#   PYTHON=/path/to/python                 (the repository's venv: boto3, psycopg, pytest, moto)
#   CLINICAL_TEST_DSN=postgresql://...     (a SCRATCH PostgreSQL; the DR class rebuilds its `public` schema)  CLINICAL_TEST_DB_DISPOSABLE=1
#   MOTO_PORT=54491                        (optional)
#
# 1. in-process moto: error injection, immutability, doctor, runner refusals, DR tool (clinical/tests/w6_*.py)
# 2. server mode (needs MOTO_SERVER_BIN): the repository runner `contract` command in both lock modes, and the V3 module (46 tests)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1 CLINICAL_TEST_DB_DISPOSABLE="${CLINICAL_TEST_DB_DISPOSABLE:-1}" CLINICAL_REQUIRE_DB=1
"$PY" -m pytest -p no:cacheprovider -q --no-header -W ignore -o python_files='w6_*.py' clinical/tests/w6_emulated_s3_checks.py clinical/tests/w6_dr_checks.py
if [ -n "${MOTO_SERVER_BIN:-}" ]; then
  PORT="${MOTO_PORT:-54491}"
  "$MOTO_SERVER_BIN" -H 127.0.0.1 -p "$PORT" >/dev/null 2>&1 &
  SERVER=$!
  trap 'kill $SERVER 2>/dev/null || true' EXIT
  sleep 3
  export AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing
  unset AWS_CA_BUNDLE AWS_ENDPOINT_URL AWS_ENDPOINT_URL_S3
  EP="http://127.0.0.1:$PORT"
  for MODE in GOVERNANCE COMPLIANCE; do
    "$PY" - <<PY2
import boto3
c = boto3.client("s3", endpoint_url="$EP", region_name="us-east-1")
c.create_bucket(Bucket="emul-$MODE", ObjectLockEnabledForBucket=True)
PY2
    "$PY" scripts/run_artifact_store_contract.py contract --bucket "emul-$MODE" --region us-east-1 --emulated-endpoint "$EP" \
      --lock-mode "$MODE" --confirm-disposable-bucket "emul-$MODE" --allow-compliance-irreversible --include-denied-delete-probes
  done
  V3_COPY="$(mktemp -d)/v3_moto_contract_tests.py"
  cp docs/review/verification_probes_v3/v3_moto_contract_tests.py.txt "$V3_COPY"
  V3_S3_ENDPOINT="$EP" "$PY" -m pytest -p no:cacheprovider -q --no-header -W ignore --rootdir "$(dirname "$V3_COPY")" "$V3_COPY"
fi
