# Cross-provider model management (RAI-WP18)

**Edition:** Community Core  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP17 Unified AI Gateway

## Scope

Manage the **provider/model catalog**, **credential allowlists**, **health checks**, and **data residency** settings used by the governed gateway.

| Concern | Implementation |
|---|---|
| Provider registry | Adapter registry + `/v1/providers/catalog/providers` |
| Model registry | Existing `model_resources` + catalog list API |
| Credentials | `ProviderCredentialService` refs/grants (`allowed_providers` / `allowed_models`) |
| Allowlists | `POST /v1/providers/catalog/allowlist/evaluate` |
| Health | `POST /v1/providers/catalog/providers/{provider}/health` |
| Residency | `region` / `data_residency` on `model_resources` |

## API

- `GET /v1/providers/catalog/providers`
- `GET /v1/providers/catalog/models?provider=&status=`
- `PATCH /v1/providers/catalog/models/{id}/residency`
- `POST /v1/providers/catalog/allowlist/evaluate`
- `POST /v1/providers/catalog/providers/{provider}/health`

Health probes never send provider secrets. Responses never include secret material.

## Fail-closed decisions

`evaluate_allowlist` returns `DENY` when:

- the model is not registered
- the model is not `ACTIVE`
- required residency does not match `data_residency`
- an active credential grant exists but does not allow the provider/model

## Verification

```bash
uv run pytest tests/provider_gateway/test_model_management_wp18.py -q
```
