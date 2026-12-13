# Production operations (RAI-WP06)

Operator guide for **health probes**, **metrics**, **alerts**, **HA reference
deployment**, and **outage drills** on a self-hosted RaiCentral instance.

## Health probes

| Probe | Path | Meaning | HTTP |
|-------|------|---------|------|
| Liveness | `GET /health` | Process is up (no dependency checks) | 200 + `status=healthy` |
| Readiness | `GET /ready` | PostgreSQL (and configured Redis/policy cache) usable; gateway not draining | **200** when ready; **503** + `status=not_ready` when not |
| Version | `GET /version` | Build/schema metadata (no secrets) | 200 |

Kubernetes: chart probes use `/health` (liveness) and `/ready` (readiness). Compose
healthchecks use `/health` so a dependency blip does not kill the process.

```bash
curl -fsS "$RAI_BASE_URL/health"
curl -fsS "$RAI_BASE_URL/ready"   # fails (non-2xx) when not ready
curl -fsS "$RAI_BASE_URL/version"
```

## Metrics

Gateway SLO samples (overhead, policy, provider latency, error rates) are exposed on:

```bash
curl -fsS "$RAI_BASE_URL/v1/providers/_gateway/status"
```

Fields include `slo`, `policy_cache`, `lifecycle`, `fail_closed_matrix`, and
`enforcement_mode`. Use these for dashboards or scrape via an HTTP exporter; a
dedicated Prometheus scrape endpoint is not required for Community Edition.

## Alerts

Subscribe integrations to the catalog in `rai_gateway.events.alert_catalog`
(enforcement deny/monitor/approval, risk findings, approval lifecycle). Create
channels under alert integrations (Slack, webhooks, etc.). Delivery failures are
recorded as `FAILED` — treat that as a drill negative.

## HA reference deployment

```bash
helm upgrade --install rai ./deploy/helm/rai-control-plane \
  -f deploy/helm/rai-control-plane/values.yaml \
  -f deploy/helm/rai-control-plane/values-ha.yaml \
  --set secrets.existingSecret=rai-db \
  --set postgresql.existingSecret=
```

`values-ha.yaml` sets `replicaCount: 2`, enables **PodDisruptionBudget**
(`minAvailable: 1`), and enables **HPA** (`minReplicas: 2`). Pair with managed
PostgreSQL and keep provider API keys only on gateway pods. Full install,
secrets, and upgrade hooks: `docs/deployment/kubernetes.md` (RAI-WP27).

## Outage drills

Run periodically (for example after each release candidate):

1. **DB outage** — stop Postgres or break `DATABASE_URL`; expect `/ready` → 503
   `not_ready` with `checks.postgresql=unavailable`; `/health` still 200; ENFORCE
   denies new governed calls (fail-closed).
2. **Gateway drain** — `POST /v1/providers/_gateway/lifecycle/drain`; `/ready`
   becomes not ready while in-flight work finishes; `resume` restores accepting.
3. **Alert path** — trigger an `enforcement.deny` (or use a test integration) and
   confirm delivery; force a delivery error and confirm status `FAILED`.
4. **HA disruption** — with the HA overlay, delete one gateway pod; PDB keeps
   `minAvailable`; Service continues answering `/health`.

Automated proofs: `uv run pytest tests/operations/test_production_operations_wp06.py -q`.

Manual helper: `scripts/ops/outage_drill.sh` (non-destructive curls + checklist).

## Related

- Disaster recovery: `docs/operations/BACKUP_RESTORE_DR.md` (RAI-WP05)
- Fail-closed: `docs/public/operations/fail-closed.md`
- Network enforcement production readiness: `deploy/network-enforcement/PRODUCTION_READINESS_TESTS.md`
