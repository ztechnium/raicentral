#!/usr/bin/env bash
# Non-destructive outage-drill checklist for RAI-WP06.
# Usage: RAI_BASE_URL=http://127.0.0.1:8001 ./scripts/ops/outage_drill.sh
set -euo pipefail

BASE="${RAI_BASE_URL:-http://127.0.0.1:8001}"

echo "== Liveness =="
curl -fsS "$BASE/health" | tee /dev/stderr | grep -q '"status":"healthy\|"status": "healthy"'

echo
echo "== Readiness (must be ready for a green drill baseline) =="
code=$(curl -sS -o /tmp/rai_ready.json -w '%{http_code}' "$BASE/ready")
cat /tmp/rai_ready.json
echo
if [[ "$code" != "200" ]]; then
  echo "FAIL: expected HTTP 200 when instance is healthy (got $code)" >&2
  exit 1
fi
grep -q '"status": "ready"\|"status":"ready"' /tmp/rai_ready.json

echo
echo "== Version =="
curl -fsS "$BASE/version"

echo
echo "== Gateway metrics / status =="
curl -fsS "$BASE/v1/providers/_gateway/status" | head -c 2000
echo

echo
echo "Manual negatives (do not automate destructively here):"
echo "  1) Break DB → expect /ready HTTP 503 + not_ready"
echo "  2) POST $BASE/v1/providers/_gateway/lifecycle/drain → /ready not_ready"
echo "  3) POST $BASE/v1/providers/_gateway/lifecycle/resume → restore"
echo "  4) Force alert delivery failure → FAILED status"
echo "  5) With values-ha.yaml: delete one pod; Service stays up"
echo
echo "Automated: uv run pytest tests/operations/test_production_operations_wp06.py -q"
echo "OK: baseline probe drill passed against $BASE"
