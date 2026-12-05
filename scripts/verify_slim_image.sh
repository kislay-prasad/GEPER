#!/usr/bin/env bash
# Runtime checks for the SLIM CLINICAL IMAGE (default tag geper-clinical:slim). Does not build it.
#   docker build -f clinical/Dockerfile.slim -t geper-clinical:slim .
#   scripts/verify_slim_image.sh [image] <geper_results.json produced by geper/main.py>
# Checks (each fails the script): (1) runs as non-root; no model weights/checkpoints in the image; (2) the renderer and the
# negative-result / mtDNA modules import; (3) final_render_cli renders signed JSON + full + short PDFs from a real engine
# document with NO network (--network none); (4) the negative-result gate runs inside the image; (5) with a private PostgreSQL
# reachable via PG_DSN_BASE (e.g. postgresql://postgres:pw@127.0.0.1:55321), bootstrap + all migrations + verify succeed and
# the service answers /healthz and /readyz 200. Step 5 is skipped, loudly, when PG_DSN_BASE is unset.
set -euo pipefail
IMAGE="${1:-geper-clinical:slim}"; RESULT="${2:?path to a geper_results.json}"
work="$(mktemp -d)"; trap 'rm -rf "$work"; docker rm -f slimsvc >/dev/null 2>&1 || true' EXIT; chmod 777 "$work"
python3 - "$RESULT" "$work/in.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
json.dump({"document": d, "overrides": [], "signer": {"full_name": "Test Signer", "registration_number": "TEST-0",
           "hospital": "Test Hospital"}, "reviewed_at": "2026-01-01T00:00:00Z", "revision": {}}, open(sys.argv[2], "w"))
PY
[ "$(docker run --rm --entrypoint "" "$IMAGE" id -u)" != 0 ] || { echo "FAIL: image runs as root"; exit 1; }
[ -z "$(docker run --rm --entrypoint "" "$IMAGE" sh -c 'find /app /opt -name "*.pt" -o -name "*.safetensors" -o -name "*.ckpt" 2>/dev/null | head -1')" ] || { echo "FAIL: weights in image"; exit 1; }
docker run --rm --network none --entrypoint "" "$IMAGE" sh -c 'cd /app/geper && PYTHONPATH=/app:/app/geper python -c "
import importlib
for m in (\"report.negative_result\",\"report.report_generator\",\"report.summary\",\"report.summary_short\",\"report.models\",\"pipeline.mtdna.population\",\"review.signoff\"): importlib.import_module(m)
import os
os.environ.update(GEPER_QC_MEAN_COVERAGE_DEPTH_PASS_MIN=\"30\",GEPER_QC_BASES_AT_20X_PASS_MIN=\"90\",GEPER_QC_Q30_SCORE_PASS_MIN=\"85\")
from report import negative_result as n
q={k:{\"status\":\"found\",\"value\":v,\"reason\":None} for k,v in dict(mean_coverage_depth=40.0,bases_at_20x=95.0,q30_score=90.0).items()}
assert n.qc_gate(q, lims_status_passed=True)[\"state\"]==\"resolved\"; print(\"imports + qc_gate ok\")"'
docker run --rm --network none -v "$work:/work" --entrypoint "" "$IMAGE" sh -c 'cd /app/geper && PYTHONPATH=/app/geper python -m report.final_render_cli /work/in.json /work/out' >/dev/null 2>&1
for f in signed_results.json full.pdf short.pdf render_meta.json; do [ -s "$work/out/$f" ] || { echo "FAIL: renderer did not write $f"; exit 1; }; done
echo "render ok (no network): $(ls "$work/out" | tr '\n' ' ')"
if [ -n "${PG_DSN_BASE:-}" ]; then
  # PG_DSN_BASE = postgresql://postgres:<pw>@127.0.0.1:<port>  (a PRIVATE throwaway cluster; scripts/private_test_pg.sh)
  hostport="${PG_DSN_BASE#postgresql://*@}"; superuser_dsn="${PG_DSN_BASE}/clinical"
  psql "${PG_DSN_BASE}/postgres" -c 'drop database if exists clinical' -c 'create database clinical' >/dev/null
  run="docker run --rm --network host --entrypoint docker-entrypoint.sh \
    -e CLINICAL_BOOTSTRAP_DSN=$superuser_dsn -e CLINICAL_APP_PASSWORD=app-pw -e CLINICAL_RETENTION_PASSWORD=ret-pw \
    -e CLINICAL_WEB_PASSWORD=web-pw -e CLINICAL_WORKER_PASSWORD=wrk-pw -e CLINICAL_AUTH_PASSWORD=aut-pw \
    -e CLINICAL_DSN=postgresql://clinical_app:app-pw@$hostport/clinical $IMAGE"
  $run sh -c "python -m clinical.bootstrap && python -m clinical.migrate --migrate && python -m clinical.migrate --verify" | tail -3
  docker run --rm -v "$work:/keys" --entrypoint "" "$IMAGE" python -c "
from clinical import key_custody as k
a, b = k.split(k.generate_key_list()); open('/keys/a','w').write(a); open('/keys/b','w').write(b)"
  docker run -d --name slimsvc --network host -v "$work:/keys:ro" \
    -e CLINICAL_WEB_DSN=postgresql://clinical_web:web-pw@$hostport/clinical -e CLINICAL_AUTH_DSN=postgresql://clinical_auth:aut-pw@$hostport/clinical \
    -e CLINICAL_TOTP_KEY_SHARE_A_FILE=/keys/a -e CLINICAL_TOTP_KEY_SHARE_B_FILE=/keys/b "$IMAGE" >/dev/null
  for _ in $(seq 1 30); do curl -sf http://127.0.0.1:8000/healthz >/dev/null && break; sleep 2; done
  curl -sf http://127.0.0.1:8000/healthz && echo && curl -sf http://127.0.0.1:8000/readyz && echo
else
  echo "SKIPPED step 5 (database startup): PG_DSN_BASE not set"
fi
