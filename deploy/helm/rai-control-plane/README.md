# RaiCentral Helm chart (`rai-control-plane`)

Community Edition Kubernetes packaging for the RaiCentral API gateway
(**RAI-WP27**). Powered by Ztechnium. Single organization per deployment.

## Prerequisites

- Kubernetes 1.25+
- Helm 3.12+
- External PostgreSQL (and Redis when used)
- A Kubernetes Secret with at least `DATABASE_URL`, `JWT_SECRET_KEY`,
  `EVIDENCE_ENCRYPTION_KEY`

## Install

```bash
kubectl -n raicentral create secret generic rai-db \
  --from-literal=DATABASE_URL='postgresql://...' \
  --from-literal=JWT_SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=EVIDENCE_ENCRYPTION_KEY="$(openssl rand -hex 32)" \
  --from-literal=REDIS_URL='redis://redis:6379/0'

helm upgrade --install rai ./deploy/helm/rai-control-plane \
  -n raicentral --create-namespace \
  -f deploy/helm/rai-control-plane/values.yaml \
  --set secrets.existingSecret=rai-db \
  --set postgresql.existingSecret=
```

HA overlay (RAI-WP06):

```bash
helm upgrade --install rai ./deploy/helm/rai-control-plane \
  -n raicentral \
  -f deploy/helm/rai-control-plane/values.yaml \
  -f deploy/helm/rai-control-plane/values-ha.yaml \
  --set secrets.existingSecret=rai-db \
  --set postgresql.existingSecret=
```

## Secrets

| Key | Required | Notes |
|---|---|---|
| `DATABASE_URL` | yes | PostgreSQL DSN |
| `JWT_SECRET_KEY` | yes | Session / token signing |
| `EVIDENCE_ENCRYPTION_KEY` | yes | Trajectory content encryption |
| `REDIS_URL` | optional | Policy cache / rate limits |
| `AUDIT_INTEGRITY_HMAC_KEY` | recommended | Signs audit checkpoints; SIEM export needs it |

Default `secrets.create=false`. Lab-only `secrets.create=true` + `secrets.data`
is supported for smoke clusters; never commit real values.

## Upgrades

With `migration.enabled=true` (default), a Helm `pre-upgrade` Job runs
`alembic upgrade head` before new pods roll out. First install relies on the
container entrypoint migration; upgrades use the hook. The entrypoint remains
a safety net on every start.

```bash
helm upgrade rai ./deploy/helm/rai-control-plane -n raicentral \
  -f deploy/helm/rai-control-plane/values.yaml
```

## Smoke

```bash
./scripts/ops/helm_smoke.sh
```

See `docs/deployment/kubernetes.md`.
