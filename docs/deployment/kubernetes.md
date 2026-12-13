# Deploy on Kubernetes (RAI-WP27)

RaiCentral Community Edition Helm chart for a **single-organization** control
plane. Powered by [Ztechnium](https://ztechnium.com).

Chart path: `deploy/helm/rai-control-plane/`

## What you get

| Resource | Purpose |
|---|---|
| Deployment + Service | API gateway (`/health`, `/ready`) |
| ConfigMap | Non-secret configuration |
| ServiceAccount | Workload identity for pods |
| Job (Helm `pre-upgrade`) | `alembic upgrade head` before rolling upgrades |
| Optional Ingress / HPA / PDB | Edge routing and HA (see `values-ha.yaml`) |

Secrets are **never** stored in committed values. Point
`secrets.existingSecret` at a Secret you create out-of-band.

## Prerequisites

- Kubernetes 1.25+ and Helm 3.12+
- Managed PostgreSQL (and Redis when you enable cache/rate limits)
- Container image for `rai-gateway` available to the cluster

## 1. Create the Secret

```bash
kubectl create namespace raicentral

kubectl -n raicentral create secret generic rai-db \
  --from-literal=DATABASE_URL='postgresql://USER:PASS@HOST:5432/rai_gateway' \
  --from-literal=JWT_SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=EVIDENCE_ENCRYPTION_KEY="$(openssl rand -hex 32)" \
  --from-literal=REDIS_URL='redis://redis.raicentral.svc:6379/0'
```

Do not commit these values. Prefer External Secrets Operator or sealed secrets in
production.

## 2. Install

```bash
helm upgrade --install rai ./deploy/helm/rai-control-plane \
  -n raicentral \
  -f deploy/helm/rai-control-plane/values.yaml \
  --set secrets.existingSecret=rai-db \
  --set postgresql.existingSecret= \
  --set image.repository=ghcr.io/example/rai-gateway \
  --set image.tag=1.0.2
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

## 3. Smoke checks

```bash
kubectl -n raicentral rollout status deploy/rai-rai-control-plane
kubectl -n raicentral port-forward svc/rai-rai-control-plane 8000:8000
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

Offline chart smoke (no cluster):

```bash
./scripts/ops/helm_smoke.sh
```

## 4. Upgrades

With `migration.enabled=true` (default), `helm upgrade` runs a **pre-upgrade**
Job that executes `alembic upgrade head` before new pods start. The container
entrypoint also migrates on boot as a safety net.

```bash
helm upgrade rai ./deploy/helm/rai-control-plane \
  -n raicentral \
  -f deploy/helm/rai-control-plane/values.yaml \
  --set secrets.existingSecret=rai-db \
  --set postgresql.existingSecret= \
  --set image.tag=NEW_TAG
```

## Negative paths

| Case | Expected |
|---|---|
| Missing `secrets.existingSecret` and `postgresql.existingSecret` with `secrets.create=false` | `helm template` / install fails closed |
| Plaintext `JWT_SECRET_KEY` under Deployment `env.value` | Must not appear; chart uses `secretKeyRef` only |
| Database unavailable | `/ready` → 503; `/health` stays 200 (WP06) |

## Terraform

See [terraform.md](terraform.md) for the Helm-release module under
`deploy/terraform/rai-control-plane/`.

## Related

- Docker Compose: [docker.md](docker.md)
- Production operations / HA drills: [../operations/PRODUCTION_OPERATIONS.md](../operations/PRODUCTION_OPERATIONS.md)
- Chart README: `deploy/helm/rai-control-plane/README.md`
