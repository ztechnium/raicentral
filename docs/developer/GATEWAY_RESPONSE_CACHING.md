# Gateway response caching (RAI-WP21)

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP17 (unified gateway), RAI-WP20 (virtual keys), RAI-WP49 (tenant isolation)

Exact and semantic response caching on the governed provider gateway path. Cache hits never skip authorization. Keys are tenant-scoped. TTL and policy fingerprints gate reuse.

## Behavior

```text
Client request
  → authenticate (runtime credential or virtual key)
  → authorize (ALWAYS)
  → ALLOW only:
       exact lookup (tenant + provider + model + params + body hash)
       else semantic lookup (same namespace + local embedding similarity)
       → hit + matching policy fingerprint + cache epoch → return cached body
       → miss → upstream → store (TTL)
```

| Mode | Keying | Header |
|---|---|---|
| Exact | Full request body SHA-256 + generation params | `x-rai-cache: exact` |
| Semantic | Prompt embedding cosine ≥ threshold (default 0.92) | `x-rai-cache: semantic` |

Streaming requests are not cached in this work package.

## Policy revalidation

A cached entry is served only when:

1. TTL has not expired
2. `cache_epoch` matches the current epoch (invalidate bumps it)
3. `policy_fingerprint` matches the **current** ALLOW decision (`policy_version`, `authority_snapshot_id`, decision, mode, reason codes)

Mismatch → miss (upstream called again).

## Tenant isolation

All storage keys use `tenant_cache_key(...)`. Cross-tenant reads are refused. Community Edition resolves the default tenant when no request tenant is bound.

## Admin API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/providers/cache/stats` | Hit/miss/invalidation counters |
| `GET` | `/v1/providers/cache/policy` | Effective per-tenant policy |
| `PUT` | `/v1/providers/cache/policy` | Upsert TTL / exact / semantic / threshold |
| `POST` | `/v1/providers/cache/invalidate` | Tenant purge or global epoch bump |

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `ENABLE_CACHE` | `true` | Master cache switch |
| `PROVIDER_GATEWAY_RESPONSE_CACHE_ENABLED` | `true` | Exact cache |
| `PROVIDER_GATEWAY_SEMANTIC_CACHE_ENABLED` | `true` | Semantic index |
| `PROVIDER_GATEWAY_RESPONSE_CACHE_TTL_SECONDS` | `300` | Entry TTL |
| `PROVIDER_GATEWAY_SEMANTIC_CACHE_THRESHOLD` | `0.92` | Cosine threshold |
| `REDIS_URL` | `redis://localhost:6379` | Optional shared backend |

Embeddings are a **local hashing trick** (no external embedding provider call).

## Virtual keys

RPM/TPM reservation still runs before authorize. Cache hits settle usage from the cached body when present — they do not bypass rate limits.

## Verification

```bash
uv run pytest tests/provider_gateway/test_response_caching_wp21.py -q
```
