#!/usr/bin/env bash
# Logical backup of PostgreSQL + optional onboarding sources + secrets inventory.
# Usage: ./scripts/disaster_recovery/backup.sh [output-dir]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-${ROOT}/backups/$(date -u +%Y%m%dT%H%M%SZ)}"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT}/docker-compose.yml}"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
GATEWAY_SERVICE="${GATEWAY_SERVICE:-rai-gateway}"
WORKER_SERVICE="${WORKER_SERVICE:-rai-onboarding-worker}"
PGUSER="${POSTGRES_USER:-rai_user}"
PGDATABASE="${POSTGRES_DB:-rai_gateway}"

mkdir -p "${OUT_DIR}"
cd "${ROOT}"

echo "Backing up to ${OUT_DIR}"

if docker compose -f "${COMPOSE_FILE}" ps --status running -q "${WORKER_SERVICE}" >/dev/null 2>&1; then
  docker compose -f "${COMPOSE_FILE}" stop "${WORKER_SERVICE}"
  RESTART_WORKER=1
else
  RESTART_WORKER=0
fi

docker compose -f "${COMPOSE_FILE}" exec -T "${POSTGRES_SERVICE}" \
  pg_dump -U "${PGUSER}" -d "${PGDATABASE}" --format=custom \
  > "${OUT_DIR}/rai-db.dump"

if docker compose -f "${COMPOSE_FILE}" ps --status running -q "${GATEWAY_SERVICE}" >/dev/null 2>&1; then
  docker compose -f "${COMPOSE_FILE}" exec -T "${GATEWAY_SERVICE}" \
    tar -czf - -C /var/lib/rai/onboarding-sources . \
    > "${OUT_DIR}/rai-onboarding-sources.tar.gz" || {
      echo "WARN: onboarding sources archive skipped (path missing or empty)" >&2
      rm -f "${OUT_DIR}/rai-onboarding-sources.tar.gz"
    }
else
  echo "WARN: ${GATEWAY_SERVICE} not running; skipping onboarding sources" >&2
fi

if [[ "${RESTART_WORKER}" -eq 1 ]]; then
  docker compose -f "${COMPOSE_FILE}" start "${WORKER_SERVICE}"
fi

# Secrets inventory — never copies secret values; only records whether env vars are set.
python3 - <<'PY' "${OUT_DIR}/secrets-inventory.json"
import json, os, sys
from pathlib import Path

out = Path(sys.argv[1])
required = [
    "EVIDENCE_ENCRYPTION_KEY",
    "JWT_SECRET_KEY",
    "DATABASE_URL",
]
optional = [
    "EVIDENCE_ENCRYPTION_KEY_PREVIOUS",
    "POSTGRES_PASSWORD",
    "REDIS_URL",
    "OBJECT_STORAGE_BACKEND",
]
inventory = {
    "required": {k: bool(os.environ.get(k)) for k in required},
    "optional": {k: bool(os.environ.get(k)) for k in optional},
    "note": "Values are never written. Store .env / secret-manager material offline and encrypted.",
}
out.write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
missing = [k for k, present in inventory["required"].items() if not present]
if missing:
    print(f"WARN: required secrets not set in this shell: {', '.join(missing)}", file=sys.stderr)
    print("      Re-run with env loaded (e.g. set -a; source .env; set +a) or complete inventory offline.", file=sys.stderr)
else:
    print(f"Wrote secrets inventory to {out}")
PY

cat > "${OUT_DIR}/MANIFEST.txt" <<MANIFEST
RaiCentral backup
created_utc=$(date -u +%Y-%m-%dT%H:%M:%SZ)
database_dump=rai-db.dump
onboarding_sources=$( [[ -f "${OUT_DIR}/rai-onboarding-sources.tar.gz" ]] && echo rai-onboarding-sources.tar.gz || echo MISSING)
secrets_inventory=secrets-inventory.json
MANIFEST

echo "Backup complete: ${OUT_DIR}"
ls -la "${OUT_DIR}"
