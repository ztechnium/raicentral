#!/usr/bin/env bash
# Restore PostgreSQL (and optional onboarding sources) from a backup directory.
# Usage: ./scripts/disaster_recovery/restore.sh <backup-dir>
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BACKUP_DIR="${1:?backup directory required}"
COMPOSE_FILE="${COMPOSE_FILE:-${ROOT}/docker-compose.yml}"
POSTGRES_SERVICE="${POSTGRES_SERVICE:-postgres}"
GATEWAY_SERVICE="${GATEWAY_SERVICE:-rai-gateway}"
WORKER_SERVICE="${WORKER_SERVICE:-rai-onboarding-worker}"
PGUSER="${POSTGRES_USER:-rai_user}"
PGDATABASE="${POSTGRES_DB:-rai_gateway}"

DUMP="${BACKUP_DIR}/rai-db.dump"
[[ -f "${DUMP}" ]] || { echo "Missing ${DUMP}" >&2; exit 1; }

cd "${ROOT}"

if [[ -f "${BACKUP_DIR}/secrets-inventory.json" ]]; then
  python3 "${ROOT}/scripts/disaster_recovery/verify_restore.py" \
    --inventory "${BACKUP_DIR}/secrets-inventory.json" \
    --require-env || {
      echo "Secrets inventory check failed. Fix env / inventory before restore." >&2
      exit 1
    }
fi

echo "Stopping application services before restore..."
docker compose -f "${COMPOSE_FILE}" stop "${GATEWAY_SERVICE}" "${WORKER_SERVICE}" 2>/dev/null || true

echo "Restoring database ${PGDATABASE} from ${DUMP}"
# Drop/recreate public objects via pg_restore --clean when possible.
docker compose -f "${COMPOSE_FILE}" exec -T "${POSTGRES_SERVICE}" \
  dropdb -U "${PGUSER}" --if-exists "${PGDATABASE}"
docker compose -f "${COMPOSE_FILE}" exec -T "${POSTGRES_SERVICE}" \
  createdb -U "${PGUSER}" "${PGDATABASE}"
docker compose -f "${COMPOSE_FILE}" exec -T "${POSTGRES_SERVICE}" \
  pg_restore -U "${PGUSER}" -d "${PGDATABASE}" --no-owner --role="${PGUSER}" \
  < "${DUMP}"

if [[ -f "${BACKUP_DIR}/rai-onboarding-sources.tar.gz" ]]; then
  echo "Restoring onboarding sources..."
  docker compose -f "${COMPOSE_FILE}" start "${GATEWAY_SERVICE}"
  # shellcheck disable=SC2002
  cat "${BACKUP_DIR}/rai-onboarding-sources.tar.gz" | \
    docker compose -f "${COMPOSE_FILE}" exec -T "${GATEWAY_SERVICE}" \
      tar -xzf - -C /var/lib/rai/onboarding-sources
else
  echo "WARN: onboarding sources archive missing; DB metadata alone is incomplete for originals" >&2
  docker compose -f "${COMPOSE_FILE}" start "${GATEWAY_SERVICE}" || true
fi

docker compose -f "${COMPOSE_FILE}" start "${WORKER_SERVICE}" || true

python3 "${ROOT}/scripts/disaster_recovery/verify_restore.py" \
  --inventory "${BACKUP_DIR}/secrets-inventory.json" \
  --database-url "${DATABASE_URL:-}" \
  || echo "WARN: post-restore verify reported issues (see above)" >&2

echo "Restore finished. Confirm /ready and run a governance smoke check."
