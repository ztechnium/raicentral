#!/usr/bin/env bash
# RAI-WP27: Helm lint + template smoke (no live cluster required).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CHART="${ROOT}/deploy/helm/rai-control-plane"
OUT="${TMPDIR:-/tmp}/raicentral-helm-smoke-$$.yaml"

cleanup() { rm -f "${OUT}"; }
trap cleanup EXIT

if ! command -v helm >/dev/null 2>&1; then
  echo "helm not found on PATH" >&2
  exit 1
fi

echo "==> helm lint"
helm lint "${CHART}" \
  -f "${CHART}/values.yaml" \
  -f "${CHART}/values-smoke.yaml"

echo "==> helm template (smoke overlay)"
helm template smoke "${CHART}" \
  -f "${CHART}/values.yaml" \
  -f "${CHART}/values-smoke.yaml" \
  > "${OUT}"

echo "==> assert rendered resources"
grep -q 'kind: Deployment' "${OUT}"
grep -q 'kind: ConfigMap' "${OUT}"
grep -q 'kind: ServiceAccount' "${OUT}"
grep -q 'kind: Ingress' "${OUT}"
grep -q 'kind: Job' "${OUT}"
grep -q 'alembic' "${OUT}"
grep -q 'pre-upgrade' "${OUT}"
grep -q 'secretKeyRef' "${OUT}"
grep -q 'rai-smoke-secrets' "${OUT}"
grep -q 'path: /health' "${OUT}"
grep -q 'path: /ready' "${OUT}"

echo "==> negative: no plaintext JWT in committed values"
if grep -E 'JWT_SECRET_KEY:\s*["'\'']?.{8,}' "${CHART}/values.yaml" "${CHART}/values-ha.yaml" 2>/dev/null \
  | grep -v 'keys:' | grep -vi 'secretKeyRef' | grep -q .; then
  echo "plaintext JWT-like value found in committed values" >&2
  exit 1
fi

# Ensure Deployment does not inline JWT as a plain env value
if grep -A2 'name: JWT_SECRET_KEY' "${OUT}" | grep -q 'value:'; then
  echo "JWT_SECRET_KEY rendered as plaintext env value" >&2
  exit 1
fi

echo "==> helm template (HA overlay)"
helm template smoke-ha "${CHART}" \
  -f "${CHART}/values.yaml" \
  -f "${CHART}/values-ha.yaml" \
  >/dev/null

echo "helm smoke OK"
