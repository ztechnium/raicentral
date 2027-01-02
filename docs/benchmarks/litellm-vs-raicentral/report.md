# RAICentral vs LiteLLM — Architecture Review & Benchmark Report

**Date:** 2027-01-02  
**Role:** Principal Engineer Architecture Review  
**Scope:** Local isolated benchmark, source-level trace of model and tool-call paths, profiling root-cause analysis, and deployment-mode recommendation.

> **Evidence Labels used throughout this report:**
> - **Measured** — directly observed from benchmark runs, SQL counters, `cProfile`, or Postgres queries in this session.
> - **Confirmed in Code** — verified directly in source files at the pinned commits below.
> - **Vendor Docs** — stated in repository docs/READMEs (distinguished from runtime verification).
> - **Hypothesis** — plausible inference not yet directly measured or proven in isolation.

---

## Executive Verdict

| Question | Answer | Evidence |
|---|---|---|
| **1. Which parts of LiteLLM’s architecture are stronger or simpler than ours?** | LiteLLM `v1.116.0` is markedly stronger on the **model data plane**: end-to-end async I/O, a native Rust-backed auth cache (`UserApiKeyCache`) eliminating warm-path DB reads, batched off-path spend writes (`DBSpendUpdateWriter`) with byte/row budgets, `429`-capable Router fallback/cooldowns, and broad provider/ecosystem maturity. RAICentral is markedly stronger on **agent-action governance**: canonicalized SHA-256 `action_digest`, row-locked single-use human approval consumption, separation of duties, durable enforcement receipts, parameter-level tool policies, and built-in DNS-rebinding socket guards. | Confirmed in Code & Measured |
| **2. How much latency and resource cost does each product add?** | On 1 uvicorn worker (`mock-fast`, 0 ms upstream, cache off): **LiteLLM** adds **~20.9 ms** p50 at `c=1` (**38.3 req/s**, peak **44.2 req/s** at `c=4`, **0 errors** through `c=64`), at **492–538 MB RSS** (**833 MB** with MCP loaded). **RAICentral** adds **~136.6 ms** p50 at `c=1` (**7.0 req/s**, peak **8.4 req/s**, **120 errors** at `c=64`), at **218–246 MB RSS** (gateway process alone — **2.2× lower RAM** than LiteLLM). On **S3 streaming** (20 ms paced chunks), LiteLLM adds **+23.1 ms TTFT** (`52.9 ms` vs `29.8 ms` direct) vs RAICentral's **+105.2 ms TTFT** (`135.0 ms`). **Crucially**, these basic paths do different work: RAICentral runs **137.45 SQL queries and 8.15 commits per model call** even in basic mode, while LiteLLM basic YAML has **0 DB reads** on the request path. | Measured |
| **3. Which technical improvements should we bring into RAICentral?** | Do **not** rewrite the gateway first — fix the measured self-inflicted hot-path pathologies: (1) move `RiskReviewBridge.process_pending()` off the request path and fix its O(N) `RiskSignal` scan (**94.1% of tool DENY latency**), (2) actually wire `shared_policy_cache.get()/put()` (currently **0 callers**), (3) fix `_risk_authorization_overlay` (**43.9% of S2 CPU**) & duplicate `eligibility.evaluate()` calls, (4) add `429` route-level fallback, and (5) coalesce commits (`8–10 → 2–3/call`) & skip redundant per-request DNS lookups. Full specs & acceptance tests are in [backlog.md](backlog.md). | Measured & Confirmed in Code |
| **4. Should RAICentral own the model gateway, use LiteLLM for inference, or support both?** | **Support both deployment modes (Option 3) — with LiteLLM as the recommended inference backend for high-throughput/multi-provider enterprise deployments today, while keeping RAICentral's lightweight built-in gateway for self-contained single-stack deployments and prioritizing RAICentral's engineering investment on agent-action governance + the Top 5 hot-path fixes.** | Measured, Confirmed in Code & Strategic Synthesis |

---

## Pinned Revisions & Test Environment

| Item | Value |
|---|---|
| **RAICentral repo** | `https://github.com/ztechnium/raicentral` (clean clone, working tree clean) |
| **RAICentral tested commit** | `main` @ `6f91b8646c0da5ea1f46dc2111cf2fcb7ce06eb3` |
| **RAICentral latest release tag** | `v1.0.2` @ `cb9d799cb26341559d4640c9c43f268dac3c4c3e` (`main` is **150 commits ahead**, 0 behind) |
| **RAICentral license** | `Apache-2.0` (`LICENSE`, `LICENSING.md` — no proprietary/closed code in repo) |
| **LiteLLM repo** | `https://github.com/BerriAI/litellm` (clean detached clone, working tree clean) |
| **LiteLLM tested release** | `v1.116.0` @ `ebddb944097ff8699a4b6c9478b7f08287c2cbcb` (latest non-prerelease release & PyPI version as of 2027-01-02) |
| **LiteLLM license** | Dual: `MIT` outside `litellm/enterprise/` (`LICENSE:1-26`); proprietary BerriAI Enterprise License inside `litellm/enterprise/` (`litellm/enterprise/LICENSE.md:1-37`) |
| **Workspace note** | Benchmark harness & raw artifacts run in an isolated sidecar directory (`raicentral-litellm-benchmark`) so product source stayed untouched during baseline capture. Optimization branch `perf/gateway-hotpath-and-429-fallback` commits the fixes and this summary locally without pushing. |
| **Hardware & OS** | Windows 10 Pro 10.0.19045 x64, Intel Core i7-7820HQ (4 physical / 8 logical cores), 63.38 GB RAM |
| **Runtime & DB** | Python `3.12.10` (three isolated venvs: `.venv-raicentral`, `.venv-litellm`, `.venv-bench`), PostgreSQL `18.3` isolated cluster (`127.0.0.1:5439`, `raicentral_bench` & `litellm_bench`) |
| **Gateway parity settings** | `workers = 1` on both; `LITELLM_RUST_FIRST = false` (standard Python proxy); response cache OFF; semantic cache OFF; message/prompt logging OFF; `max_retries = 2`, `timeout = 1.0 s` for S5; `MCP_ALLOW_HTTP = true`, `MCP_ALLOW_PRIVATE_HOSTS = true` for loopback mocks |
| **Package manifests** | [results/env_raicentral.txt](results/env_raicentral.txt), [results/env_litellm.txt](results/env_litellm.txt), [results/env_bench.txt](results/env_bench.txt), [results/environment.json](results/environment.json) |

---

## 1. Architecture Trace

### 1.1 Model Request Path

| Stage | RAICentral (`6f91b8646c`) | LiteLLM (`v1.116.0`, `ebddb94409`) | Key Difference |
|---|---|---|---|
| **Ingress** | FastAPI `async def` catch-all `/providers/{provider_name}/{api_version}/{path:path}` (`provider_gateway/router.py:66-82`) injecting sync SQLAlchemy `db: Session = Depends(get_db)`. In-memory header/rate/stream limits (`provider_gateway/api.py:66-146`). | FastAPI `async def chat_completion` (`litellm/proxy/proxy_server.py:13475-13600`) with ~20 Starlette ASGI middlewares (`admission_control`, `gzip`, `security_headers`, `telemetry`, etc. — seen in `profiles/litellm_profile_s2.txt`). | **Confirmed in Code:** Both use FastAPI, but RAICentral checks out a sync Postgres session at ingress on every request. |
| **Authentication & Key Cache** | Runtime API key (`rai_rt_...`) or virtual key (`rai_vk_...`) resolved synchronously in `run_in_threadpool(self._authorize)` (`provider_gateway/proxy.py:423-511`). `VirtualKeyService.authenticate` queries Postgres by SHA-256 hash (`virtual_keys/service.py:298-325`; coalesces `last_used_at` writes to 30 s). **`shared_policy_cache` (`production/policy_cache.py:122-474`) has zero callers of `.get()` or `.put()` in `src/rai_gateway/`.** | `async def user_api_key_auth` (`litellm/proxy/auth/user_api_key_auth.py:4070`) backed by `UserApiKeyCache` (`common_utils/user_api_key_cache.py:67-90`) on native Rust `AuthCacheStore` (in-memory + optional Redis). | **Confirmed in Code:** Huge architectural gap. LiteLLM hits RAM on warm auth; RAICentral hits Postgres on every call even though it already built a cache class. |
| **Routing, Model Lookup & Retries** | `resolve_model_id` queries **all** active `ModelResource` rows for provider per request (`proxy.py:100-119`). `_handle_routed` (`proxy.py:182-279`) uses DB-backed `GatewayRouteProfile` + in-memory circuit breakers (`routing/service.py:140-260`). **Fallback triggers on `>= 500` or `ProviderGatewayError`, NOT on `429`** (`UpstreamTransport._open` retries `429`/`503` on the same URL first: `transport.py:24, 96-112`). | `litellm.Router` (`litellm/router.py:2, 81-170`) with in-memory deployment list, `num_retries`, `max_fallbacks`, `fallbacks`, `allowed_fails`, `cooldown_time`, `enable_weighted_failover`, plus `fallback_access_check` / `fallback_budget_check` / `fallback_rate_limit_check` (`router.py:34-36`). | **Confirmed in Code & Measured:** LiteLLM recovers from `429` via fallback; RAICentral does not. RAICentral circuit-breaks timeouts faster than LiteLLM's default config. |
| **Budget & Rate Checks** | In-memory RPM (`production/limits.py:34-48`) + Postgres atomic `reserve_limits` with `with_for_update()` (`virtual_keys/service.py:637, 663, 672`) + `RuntimeEnforcementService._budget_authorization_check` (`runtime_enforcement/service.py:265`). | Async rate-limit hooks (`hooks/parallel_request_limiter_v3.py`, Redis-optional) + cached key/team/org budget checks; spend increments queued asynchronously. | **Confirmed in Code:** RAICentral favors strict synchronous atomicity (pre-call lock + commit); LiteLLM favors low latency (eventual consistency on spend). |
| **Upstream HTTP & SSRF Guard** | Pooled `httpx.AsyncClient` (`max_connections=200`, `max_keepalive_connections=50`) with `guard_connections(client, address_blocked)` (`transport.py:37-61`, `core/connection_guard.py:1-120`) preventing DNS rebinding at socket open. **Redundant `validate_upstream_url` also runs `socket.getaddrinfo` per request in threadpool** (`proxy.py:766-768`, `upstream_guard.py:102-151`). | `AsyncHTTPHandler` (`litellm/llms/custom_httpx/http_handler.py:129-226, 975-986`) with configurable `httpx.Limits`, optional HTTP/2 connection spread & graceful GOAWAY draining. | **Confirmed in Code:** RAICentral has stronger default DNS-rebinding protection at socket open, but pays a redundant per-request DNS lookup on pooled connections. |
| **Streaming** | `relay_stream` (`provider_gateway/streaming.py:77-163`) passes upstream bytes through untouched, tracks `FIRST_TOKEN` / cancel handle, settles usage in `on_done` (`proxy.py:920-965`). | Async generator stream wrapper (`CustomStreamWrapper`) yielding SSE chunks immediately with async post-stream logging. | **Confirmed in Code & Measured:** Both stream chunks without buffering the full body; RAICentral's TTFT lag is purely pre-upstream sync DB work. |
| **Usage Settlement & Logging** | `prepare()` commits before upstream call (`proxy.py:777-790`); `finalize_gateway_execution` runs **two separate commits** (`service.py:514, 517`); `get_db()` commits again on teardown (`core/database.py:50-65`). `DeferredWriter` (`core/deferred.py:1-92`, 2 threads, `max_pending=256`) defers *derived* evidence only — authoritative rows commit inline. | `DBSpendUpdateWriter` (`litellm/proxy/db/db_spend_update_writer.py:896-990`) queues spend updates in memory/Redis and flushes in byte- & row-budgeted batches (`db/spend_log_batching.py:1-144`) to bound Prisma Rust engine RSS. Background status updates via `asyncio.create_task` (`proxy_server.py:13943, 14115, 14336`). | **Confirmed in Code:** Core reason LiteLLM sustains 5×+ higher single-worker throughput. Note that `DeferredWriter` in RAICentral still competes for the **same Python GIL**. |
| **Optional Native Acceleration** | Pure Python + `psycopg2-binary`. | Optional supervised Rust-first forwarder (`litellm/proxy/rust_forward/mode.py:1-161`, `LITELLM_RUST_FIRST`), plus Rust `AuthCacheStore` bridge (`litellm/rust_bridge`). Not enabled in this benchmark (`LITELLM_RUST_FIRST=false`). | **Confirmed in Code:** LiteLLM has a much higher future performance ceiling via Rust components. |

### 1.2 Agent Tool Call & Approval Path

| Capability | RAICentral Core (`6f91b8646c`) | RAICentral Demo App (`examples/payments_demo`) | LiteLLM (`v1.116.0`) |
|---|---|---|---|
| **Tool invocation endpoint** | `POST /v1/runtime/actions/execute` (`runtime_enforcement/api.py:107`) & `McpGatewayProxy` (`mcp_gateway/proxy.py:37-255`). **Confirmed in Code.** | `ActionService` & `RaiClient` (`examples/payments_demo/core/rai_client.py:1-120`) calling `/v1/runtime/actions/execute`. | `POST /mcp-rest/tools/call` (`litellm/proxy/mcp_server/rest_endpoints.py:121, 1395-1475`) + `/mcp` JSON-RPC mount. **Confirmed in Code & Measured.** |
| **Tool authorization granularity** | Identity + approved version + dependency check + **parameter-level policy rules** (`merchant_id not_in`, `currency neq`, `amount gte`, `not_exists`). Note: **default posture allows unmatched tool actions** (`examples/payments_demo/catalog.py:6-8`). | Defines `merchant-refund-ops` rules & `ToolRuntimeServer` (`/invoke`). | **Tool-name allowlist/disallowlist** (`allowed_tools`, `disallowed_tools`, `mcp_server_manager.py:493-498`) + server access/IP filter + optional per-server guardrails. **No native parameter-level policy engine for business actions.** |
| **Human approval taxonomy** | **Exact-action execution approval:** canonicalized payload + SHA-256 `action_digest` (`approval/canonicalizer.py:1-34`), durable `ApprovalRequest` (`approval/service.py:42-400`), separation of duties, atomic single-use `with_for_update()` consumption (`approval/consumption.py:34-160`). **Confirmed in Code & Measured (S7).** | Supplies `CaseStore` (approval SLA), HMAC-verified `WebhookReceiver`, `ReplayWorker` (`RETRY_EXACT_ACTION`), `parameters.request_id` tool-side dedup, and SQLite `Ledger`. | **MCP server registration approval only:** `approve_mcp_server` / `reject_mcp_server` (`litellm/proxy/mcp_server/db.py:2709-2792`) flips `approval_status` (`draft`/`pending_review`/`active`/`rejected`). **Zero** `action_digest` or exact-action single-use approval consumption found in `policy_engine`, `control_plane`, `decisions_endpoints`, or `agent_endpoints`. **Confirmed in Code.** |
| **Decision history & audit** | Durable `runtime_enforcement_receipts` linked to `authority_digest`, `policy_bundle_digest`, `action_digest`, `approval_request_id`, `approval_consumed`. Optional sequential hash-chain `AuditIntegrityService` (`audit_integrity/service.py:35-120`, **not** on `_enforce` hot path). **Confirmed in Code & Measured.** | Independent intake log + reconciliation against RAICentral. | Spend logs (`LiteLLM_SpendLogs`) & MCP guardrail evaluations; not a cryptographically-bound action receipt ledger. **Confirmed in Code.** |
| **Enterprise / license boundary** | 100% `Apache-2.0` in repo; paid modules external behind contracts (`LICENSING.md`). | `Apache-2.0` example code. | Core proxy & MCP are `MIT`; SSO/enterprise hooks/UI under `litellm/enterprise/` require BerriAI Enterprise License (`litellm/enterprise/LICENSE.md`). |

---

## 2. Benchmark Results (Measured)

All runs executed on the same Windows 10 host, Python 3.12.10, `workers = 1`, explicit warmup discarded, **3 independent runs** per comparable cell. Raw CSV/JSON files live in [results/](results/).

> **Resource Attribution Note:** `gw_rss` measures the gateway process tree only (for RAICentral: `uvicorn` worker; for LiteLLM basic/MCP: `litellm` process). `stack_rss` in RAICentral includes the active PostgreSQL 18.3 backend tree (required on every request). In LiteLLM stateless YAML S2/S3 runs, the harness initially sampled the idle Postgres daemon into `stack_rss` (`1234–1253 MB` shown in those raw JSONs); `stack_pids` was subsequently fixed in `harness/run_benchmarks.py` so stateless LiteLLM stack RSS equals `gw_rss` (`491.8–538.2 MB`).

### S1 — Direct Baseline (No Gateway)

| Workload | `c` | Samples | RPS | p50 (ms) | p95 (ms) | p99 (ms) | TTFT p50 (ms) | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `mock-fast` (0 ms) | 1 | 360 | 253.28 | 3.60 | 6.99 | 9.09 | — | 0 |
| `mock-fast` (0 ms) | 4 | 360 | 161.67 | 21.63 | 38.03 | 50.26 | — | 0 |
| `mock-fast` (0 ms) | 16 | 360 | 117.92 | 104.26 | 276.48 | 625.75 | — | 0 |
| `mock-fast` (0 ms) | 32 | 360 | 116.47 | 188.50 | 599.23 | 782.66 | — | 0 |
| `mock-fast` (0 ms) | 64 | 360 | 115.49 | 408.91 | 915.65 | 1000.91 | — | 0 |
| `mock-20ms` (20 ms) | 1 | 192 | 29.75 | 32.84 | 42.34 | 48.28 | — | 0 |
| `mock-20ms` (20 ms) | 4 | 192 | 80.54 | 46.69 | 64.37 | 77.84 | — | 0 |
| `mock-20ms` (20 ms) | 16 | 192 | 89.17 | 126.65 | 367.41 | 526.88 | — | 0 |
| `mock-20ms` (20 ms) | 32 | 192 | 86.51 | 254.43 | 630.90 | 739.43 | — | 0 |
| `mock-20ms` (20 ms) | 64 | 192 | 100.45 | 335.47 | 604.59 | 654.81 | — | 0 |
| `mock-stream` (10×20 ms*) | 1 | 48 | 3.17 | 314.90 | 337.59 | 341.05 | 29.84 | 0 |
| `mock-stream` (10×20 ms*) | 4 | 48 | 12.30 | 317.33 | 356.00 | 360.13 | 41.58 | 0 |
| `mock-stream` (10×20 ms*) | 16 | 96 | 41.34 | 317.79 | 426.26 | 433.35 | 58.69 | 0 |
| `mock-stream` (10×20 ms*) | 32 | 192 | 51.05 | 421.20 | 1017.45 | 1267.65 | 213.38 | 0 |

*\*Configured at `20 ms` (above Windows' 15.6 ms timer tick); verified actual inter-chunk spacing ~29 ms (~263–315 ms total).*

### S2 — Basic Proxy (`mock-fast` & `mock-20ms`, Cache Off, 1 Worker)

*Fairness note:* LiteLLM basic YAML has **no DB on the request path**. RAICentral **cannot** run statelessly — its core proxy always performs identity resolution, policy evaluation, eligibility, risk overlay, and durable receipt writes in Postgres.

| Target | Model | `c` | Samples | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Errors | GW CPU % | GW RSS (MB) | Stack RSS (MB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **RAICentral** | `mock-fast` | 1 | 180 | 6.96 | 140.20 | 193.17 | 215.96 | 0 | 87.4 | 217.9 | 430.1 |
| **LiteLLM** | `mock-fast` | 1 | 180 | **38.34** | **24.48** | **37.88** | **42.80** | 0 | 95.2 | 491.8 | 491.8* |
| **RAICentral** | `mock-fast` | 4 | 180 | 8.42 | 459.60 | 601.16 | 632.71 | 0 | 114.0 | 219.9 | 633.5 |
| **LiteLLM** | `mock-fast` | 4 | 180 | **44.20** | **85.06** | **118.71** | **155.96** | 0 | 100.4 | 493.2 | 493.2* |
| **RAICentral** | `mock-fast` | 16 | 180 | 7.85 | 2005.00 | 2512.83 | 3220.06 | 0 | 110.8 | 224.5 | 934.5 |
| **LiteLLM** | `mock-fast` | 16 | 180 | **43.69** | **348.50** | **430.20** | **503.15** | 0 | 99.2 | 496.5 | 496.5* |
| **RAICentral** | `mock-fast` | 32 | 180 | 7.44 | 3904.73 | 5917.22 | 6385.35 | 0 | 111.9 | 229.3 | 954.2 |
| **LiteLLM** | `mock-fast` | 32 | 180 | **33.78** | **826.50** | **1308.70** | **1428.25** | 0 | 96.1 | 501.6 | 501.6* |
| **RAICentral** | `mock-fast` | 64 | 180 | 3.72 | 7997.36 | 8116.31 | 8154.03 | **120** | 42.0 | 242.7 | 1684.2 |
| **LiteLLM** | `mock-fast` | 64 | 180 | **37.35** | **1196.72** | **1581.70** | **1611.45** | **0** | 92.6 | 505.2 | 505.2* |
| **RAICentral** | `mock-20ms` | 1 | 144 | 5.57 | 170.05 | 256.31 | 302.58 | 0 | 68.9 | 246.2 | 1028.7 |
| **LiteLLM** | `mock-20ms` | 1 | 144 | **17.41** | **57.36** | **71.80** | **79.00** | 0 | 44.0 | 505.2 | 505.2* |
| **RAICentral** | `mock-20ms` | 16 | 144 | 7.69 | 1924.93 | 2992.33 | 3239.12 | 0 | 115.0 | 237.3 | 1100.6 |
| **LiteLLM** | `mock-20ms` | 16 | 144 | **43.43** | **347.41** | **450.66** | **542.12** | 0 | 98.8 | 505.2 | 505.2* |
| **RAICentral** | `mock-20ms` | 64 | 144 | 6.99 | 6398.09 | 7302.44 | 7345.25 | 0 | 111.6 | 242.0 | 1015.1 |
| **LiteLLM** | `mock-20ms` | 64 | 144 | **31.19** | **1163.55** | **1570.34** | **1614.26** | 0 | 92.6 | 505.4 | 505.4* |

*\*Stateless LiteLLM has no DB process dependency; adjusted from raw JSON as explained in the Resource Attribution Note above.*  
**Takeaway (Measured):** LiteLLM delivers **5.2–5.5× higher throughput** and **~5.7× lower `c=1` p50 latency** on `mock-fast`, and handles `c=64` with **0 errors** (vs 120 errors on RAICentral). RAICentral uses **~2.2× less gateway RSS** (218–246 MB vs 492–505 MB).

### S3 — Streaming (Paced 10 Chunks × 20 ms)

| Target | `c` | Samples | RPS | TTFT p50 (ms) | TTFT p95 (ms) | Total p50 (ms) | Errors | GW RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Direct baseline | 1 | 48 | 3.17 | 29.84 | 41.96 | 314.90 | 0 | — |
| **LiteLLM** | 1 | 48 | **2.79** | **52.90** (+23.1) | **61.09** | **353.98** (+39.1) | 0 | 538.0 |
| **RAICentral** | 1 | 48 | 2.15 | 135.02 (+105.2) | 159.60 | 457.75 (+142.8) | 0 | 241.4 |
| **LiteLLM** | 4 | 48 | **10.15** | **78.35** | **107.69** | **372.87** | 0 | 538.1 |
| **RAICentral** | 4 | 48 | 5.48 | 318.62 | 409.16 | 721.59 | 0 | 241.5 |
| **LiteLLM** | 16 | 96 | **24.24** | **319.30** | **423.34** | **549.74** | 0 | 538.1 |
| **RAICentral** | 16 | 96 | 7.71 | 1378.79 | 1692.64 | 1950.13 | 0 | 241.9 |
| **LiteLLM** | 32 | 192 | **25.80** | **737.40** | **1252.35** | **1081.40** | 0 | 538.2 |
| **RAICentral** | 32 | 192 | 7.30 | 2897.97 | 3579.05 | 3963.46 | 0 | 240.3 |

### S4 — Governed Model Call (Virtual Key + Budget/RPM + Logging)

| Target | `c` | Samples | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Errors | GW CPU % | GW RSS (MB) | Stack RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **RAICentral** (`rai_vk_...`) | 1 | 144 | 6.55 | 145.90 | 184.82 | 261.12 | 0 | 81.4 | 239.3 | 1148.8 |
| **RAICentral** (`rai_vk_...`) | 4 | 144 | 8.23 | 475.36 | 587.26 | 691.18 | 0 | 114.9 | 239.5 | 1213.3 |
| **RAICentral** (`rai_vk_...`) | 16 | 144 | 8.14 | 1861.97 | 2608.15 | 2741.43 | 0 | 116.1 | 236.5 | 1224.3 |
| **RAICentral** (`rai_vk_...`) | 32 | 144 | 7.58 | 3932.14 | 5310.94 | 5410.66 | 0 | 113.4 | 238.9 | 1059.7 |
| **LiteLLM** (DB-backed VK) | — | — | — | **unmeasured** | — | — | — | — | — | — |

**Transparency note on LiteLLM DB-backed S4:** We installed `prisma 0.15.0` (CLI `5.17.0` + Windows query/schema engines), ran `prisma db push` (synced `litellm_bench` cleanly on PostgreSQL 18.3), ran `prisma generate` (1.37 s), and verified `litellm --config configs\litellm_governed.yaml` started its Rust query engine (`query-engine 393aa359...` on loopback). However, repeated host tool-server restarts (~60–75 s cycle) interrupted `harness/run_litellm_governed.py` before the ~45 s DB startup + S4 benchmark completed. Code-verified behavior (`user_api_key_cache.py`, `db_spend_update_writer.py`) indicates warm-path virtual-key auth runs from cache with batched async spend writes (**Confirmed in Code**), NOT directly benchmarked here (**unmeasured**).

### S5 — Routing & Fallback (5 Sequential Calls, Retry=2, Timeout=1.0 s)

| Fault Case | Target | Returned Statuses | Call Latencies (ms) | Mock Primary Hits | Mock Fallback Hits | Verdict |
|---|---|---|---|---:|---:|---|
| **`primary_429`** | **RAICentral** | `[429, 429, 429, 429, 429]` | 710, 818, 820, 764, 732 | 15 | **0** | **FAIL (0% recovered)** — retries 429 on same URL, never falls back |
| **`primary_429`** | **LiteLLM** | `[200, 200, 200, 200, 200]` | 5437, 4959, 4653, 4628, 5356 | 15 | **5** | **100% recovered** (slow: ignored `Retry-After: 0`) |
| **`primary_503`** | **RAICentral** | `[200, 200, 200, 200, 200]` | 921, 870, **168, 134, 187** | 6 | 5 | **100% recovered**; circuit opened after 2 calls |
| **`primary_503`** | **LiteLLM** | `[200, 200, 200, 200, 200]` | 4662, **61, 45, 32, 39** | **4** | 5 | **100% recovered**; faster cooled-down latency (32–61 ms) |
| **`primary_timeout`** | **RAICentral** | `[200, 200, 200, 200, 200]` | **1234, 1393, 158, 185, 166** | **2** | 5 | **100% recovered**; fastest failover & circuit-breaks timeouts |
| **`primary_timeout`** | **LiteLLM** | `[200, 200, 200, 200, 200]` | 7646, 7807, 8010, 7787, 7685 | 15 | 5 | **100% recovered**, but retried 3× per call (did not trip cooldown on timeout) |

### S6 — Tool Authorization (Allowed & Denied Calls)

*Fairness note:* RAICentral evaluates **parameter-level business policies** (`merchant_id`, `currency`, `amount`), writes durable receipts, updates risk state, and executes the tool via `/invoke`. LiteLLM stateless MCP (`/mcp-rest/tools/call`) checks **tool-name allow/disallow lists only**, with no DB, no parameter policy, and no receipt ledger.

| Target | Case | `c` | Samples | RPS | p50 (ms) | p95 (ms) | OK | Intended Deny | Errors | Statuses |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **RAICentral** | `allow_refund` | 1 | 96 | 7.14 | 133.79 | 199.56 | 96 | 0 | 0 | `200: 96` |
| **LiteLLM MCP** | `allow_refund` | 1 | 48 | **32.20** | **30.12** | **36.67** | 48 | 0 | 0 | `200: 48` (GW RSS: **832 MB**) |
| **RAICentral** | `allow_refund` | 4 | 96 | 10.26 | 358.98 | 559.51 | 96 | 0 | 0 | `200: 96` |
| **LiteLLM MCP** | `allow_refund` | 4 | 48 | **38.69** | **100.65** | **115.41** | 48 | 0 | 0 | `200: 48` |
| **RAICentral** | `allow_refund` | 16 | 96 | 13.86 | 1085.77 | 1328.48 | 96 | 0 | 0 | `200: 96` |
| **LiteLLM MCP** | `allow_refund` | 16 | 48 | **37.89** | **391.49** | **411.25** | 48 | 0 | 0 | `200: 48` |
| **RAICentral** | `deny_merchant` | 1 | 96 | **2.23** | **455.88** | 696.84 | 0 | 96 | 0 | `403: 96` (**3.4× slower than ALLOW!**) |
| **RAICentral** | `deny_merchant` | 4 | 96 | 3.04 | 1247.07 | 1576.19 | 0 | 96 | 0 | `403: 96` |
| **RAICentral** | `deny_merchant` | 16 | 96 | 2.48 | 4526.78 | **10684.06** | 0 | 96 | 0 | `403: 96` |
| **RAICentral** | `deny_payout_tool` | 1 | 96 | 2.84 | 294.13 | 498.11 | 0 | 96 | 0 | `403: 96` (**2.2× slower than ALLOW!**) |
| **RAICentral** | `deny_payout_tool` | 16 | 96 | 2.59 | 4312.83 | 10119.03 | 0 | 96 | 0 | `403: 96` |
| **LiteLLM MCP** | `deny_payout_tool` | 1 | 48 | 21.17 | — | — | 0 | 0 | **48** | **`500: 48`** (`"Tool ... not found"` — unmapped exception!) |

### S7 — Exact-Action Approval Workflow (`ORD-1001`, Balance SAR 1,200.00)

| Step | RAICentral Result | System Time (ms) | Human Wait | Ledger `refunded_minor` | `execute_count` |
|---|---|---:|---:|---:|---:|
| `1_hold` (SAR 750) | `403 REQUIRE_APPROVAL` (`APPROVAL_REQUIRED`) | 478.21 | — | **0** | 0 |
| `2_approve` (admin) | `200 APPROVED` | 106.43 | 0 ms (synthetic) | **0** | 0 |
| `3_tamper_amount_900` (same `apr_id`) | `403 DENY` (`APPROVAL_NOT_FOUND` — digest mismatch) | 656.65 | — | **0** | 0 |
| `4_execute_exact_750` | `200 ALLOW` (`SUCCEEDED`) | 155.27 | — | **75,000** | **1** |
| `5_replay_same_key` | `200 ALLOW` (idempotent replay) | 37.79 | — | **75,000** | **1** |
| `6_replay_new_key_same_apr` | `403 DENY` (`APPROVAL_NOT_FOUND` — already consumed) | 843.39 | — | **75,000** | **1** |
| **Total (`hold + approve + execute`)** | **All invariants PASSED (`invariants_ok = true`)** | **739.91 ms** | separated | **75,000** | **1** |

- **Postgres audit verification (Measured):**
  - `approval_requests`: `id = f4d42040-d52a-4244-8f1e-e6a0e7961d86`, `status = CONSUMED`, `action_digest = 89e4e66b78fdf40cefee43f0af6de8f2b19fc8adf4c4d5212d0e9ef21c785143`, sequential `created_at` → `decided_at` → `consumed_at`.
  - `approval_decisions`: `APPROVED | admin | Approved in S7 benchmark`.
  - `runtime_enforcement_receipts`: 2 rows sharing the **exact same `action_digest`**: `REQUIRE_APPROVAL / NOT_ATTEMPTED / approval_consumed = f` and `ALLOW / SUCCEEDED / approval_consumed = t`.
- **LiteLLM S7:** **Not supported natively** (**Confirmed in Code**). Building equivalent guarantees around LiteLLM would require custom application code owning canonicalization, DB-locked approval consumption, tamper verification, idempotency, and audit receipts — which is precisely what RAICentral already is.

---

## 3. Isolated Profiling & Root-Cause Analysis (Separate from Headline Runs)

### RAICentral SQL & Commit Amplification ([profiles/raicentral_sql_counts.json](profiles/raicentral_sql_counts.json))

| Path (20 measured calls) | SQL / Call | Commits / Call | Top Repeated Tables (per call) |
|---|---:|---:|---|
| `s2_model_agent_key` | **137.45** | **8.15** | `runtime_enforcement_receipts` (15.1), `agent_versions` (10.05), `runtime_trajectories` (12.3 R+W), `evidence_events` (7.15), `agents` (5.0), `ai_systems` (5.0), `risk_signals` (4.2), `risk_states` (4.1), `finops_pricing_catalog` (4.0) |
| `s4_model_virtual_key` | **151.00** | **10.15** | Same + `gateway_virtual_key_usage_windows` (6.0 SELECT + 6.0 UPDATE) |
| `s6_tool_allow` | **186.75** | **5.05** | `risk_states` (28.75 SELECT + 10.5 UPDATE), `agents` (11.7), `tool_resources` (9.75), `agent_versions` (8.9), `risk_signals` (8.55) |
| `s6_tool_deny` | **191.70** | **7.00** | **`risk_states` (41.0 SELECT + 17.0 UPDATE)**, `agents` (12.0), `risk_signals` (11.0), `reassessment_triggers` (7.0) |

### CPU Hotspots (`cProfile`, 20 Calls)

- **RAICentral S2** (`profiles/raicentral_profile_s2_model_agent_key.txt`): **`6.783 s` / 3,281,873 calls**.
  1. `_risk_authorization_overlay` (`service.py:236`) → `get_risk_state` (80×): **`2.975 s` (43.9%, `149 ms/call`)**.
  2. `deferred.py:_run` (`project_execution`): **`1.821 s`** competing for the same GIL.
  3. `eligibility.evaluate` (`registry/eligibility.py:52`, called **2× per request**): **`1.487 s` (21.9%)**.
  4. `policy.evaluate` (`policy/evaluation.py:29`, uncached): **`1.484 s` (21.9%)**.
- **RAICentral S6 DENY** (`profiles/raicentral_profile_s6_tool_deny.txt`): **`22.981 s` / 17,842,384 calls**.
  - **`21.364 s` (94.1%)** inside `_deny` (`service.py:1587`) → `_project_evidence` → `_project_risk` → `process_enforcement_event` → **`_drain_review_bridge` (`risk_engine.py:42`)** → `RiskReviewBridge.process_pending` (`review_bridge.py:117`) → `_on_signal` (`review_bridge.py:225`) loading historical `RiskSignal` rows with `.all()` → **439,760 `json.loads()`** and **1,024,134 `UUID()` allocations** (**~22k `json.loads` and ~51k `UUID` parses per single denied call!**).
  - *Same pattern explains why S7 `403` responses took 478–843 ms while `200` execute took 155 ms!*
- **LiteLLM S2** (`profiles/litellm_profile_s2.txt`): **`0.927 s` / 881,986 calls** (**7.3× faster CPU** than RAICentral). Overhead is spread across ~20 pure-Python ASGI middlewares with **0 DB queries on the warm path**.

---

## 4. Top 5 Engineering Recommendations

Full specs, invariants, license checks, and acceptance tests are in [backlog.md](backlog.md):

1. **P0 — Decouple `RiskReviewBridge` & `_project_risk` from the request path; replace `.all()` signal scan with SQL `COUNT(*)`** (cuts DENY latency **~10×+**, fixes deny-flood self-DoS).
2. **P0 — Wire `shared_policy_cache.get()/put()` with revision invalidation** (eliminates ~70–90 redundant `SELECT`s/call while keeping revocation live & fail-closed).
3. **P1 — Consolidate `_risk_authorization_overlay` & deduplicate `eligibility.evaluate()`** (reclaims **~60–90 ms/call** in S2/S4/S6).
4. **P1 — Fix `429` route-level fallback in `_handle_routed` & honor `Retry-After`** (closes 0% → 100% rate-limit failover gap while keeping RAICentral's faster timeout circuit breaker).
5. **P2 — Coalesce DB commits (`8–10 → 2–3/call`), reuse one session per request, & drop redundant `validate_upstream_url` DNS lookups** (reduces lock contention and `c=64` pool saturation while keeping socket-open `connection_guard` DNS-rebinding protection).

---

## 5. Strategic Deployment Option Evaluation

| Criterion | Option 1: RAICentral owns Model Gateway + Agent Governance | Option 2: LiteLLM for Inference + RAICentral for Tool/Approval Governance | Option 3: Support Both Deployment Modes (**Recommended**) |
|---|---|---|---|
| **Model throughput & tail latency (today)** | **Weak** (7–8 req/s/worker, 140 ms p50, fails `429` fallback) | **Strong** (38–44 req/s/worker, 24 ms p50, `429` fallback, optional Rust forwarder) | **Best fit** — LiteLLM for high-QPS; RAICentral native after P0–P2 fixes for modest loads |
| **Provider ecosystem & SDK compatibility** | 7 adapters (OpenAI, Azure, Anthropic, Gemini, Vertex, Bedrock, Ollama) | 100+ providers, mature streaming/tool-calling/token-counting quirks | Inherits LiteLLM's breadth without forcing every small team to run two stacks |
| **Operational footprint (RAM / moving parts)** | Single product, **218–246 MB** GW RSS + Postgres | Two control planes, two key models, two DBs (Postgres + Prisma + **500–833 MB** LiteLLM RSS) | Teams choose simplicity OR scale based on actual QPS/provider needs |
| **Agent-action governance & exact approvals** | **Native, strongest** (SHA-256 `action_digest`, single-use `with_for_update()`, receipts) | **Same** (RAICentral owns tool & approval plane) | **Same** — RAICentral always remains the single source of truth for agent authority & approvals |
| **Engineering focus / risk** | Risk of permanently chasing LiteLLM on 100+ provider edge cases | Risk of split billing/policy UX across two gateways for single-tenant users | Clean contract: keep RAICentral's built-in gateway *lean & fast* (Top 5 fixes) while publishing a first-class LiteLLM integration recipe (callbacks/OTel/virtual-key mapping) |

**Recommendation:** Adopt **Option 3** — **explicitly support both modes**:
- **Use Mode A (RAICentral alone)** for small/medium teams, regulated single-stack deployments, and low-to-moderate QPS (<50–100 req/s scaled horizontally) once Top 5 fixes land.
- **Use Mode B (LiteLLM for inference + RAICentral for agent-action governance, approvals & audit)** for high-QPS multi-provider model fleets, GPU/vLLM routing, or customers who already standardize on LiteLLM.

---

## 6. Limitations & Unmeasured Cases

- **Single worker, Windows 10 loopback:** Production Linux deployments with `uvloop`, multiple workers, `gunicorn`, and real WAN RTT to LLM APIs will show higher absolute throughput and slightly lower relative overhead — especially once provider latency (500–3,000 ms) dominates `c=1` latency. Still, GIL contention, `137–192` SQL/call, and the `DENY` outbox drain will hurt Linux production even more under concurrency.
- **LiteLLM DB-backed S4 unmeasured:** Prisma schema push and Rust query engine startup succeeded on Windows Postgres 18.3, but host harness restarts (~60–75 s) interrupted `harness/run_litellm_governed.py` before S4 completed.
- **LiteLLM optional Rust-first forwarder (`LITELLM_RUST_FIRST=true`) not benchmarked:** We benchmarked standard Python LiteLLM proxy (`false`) for a fair Python-to-Python comparison.
- **Redis caching disabled on both gateways:** Both ran with cache OFF to measure uncached gateway/policy overhead honestly.
- **No external LLM APIs:** All latency numbers come from deterministic local mocks (0 ms, 20 ms, and 10×20 ms streaming chunks).

---

## Direct Closing Answer

1. **Where does LiteLLM outperform RAICentral?**  
   On the **model data plane**: **5.2–5.5× higher single-worker throughput**, **~5.7× lower `c=1` latency**, **0 errors at `c=64`** (vs 120 errors), **~4.6× lower streaming TTFT overhead** (+23 ms vs +105 ms), **100% `429` fallback recovery** (vs 0%), **0 warm-path DB queries**, and **4.4× faster stateless MCP tool forwarding**. (RAICentral outperforms LiteLLM on **gateway RAM footprint** — 218–246 MB vs 492–833 MB — **fast timeout circuit breaking**, **parameter-level tool policies**, **exact-action cryptographic approvals**, and **structured `403` denial receipts**.)

2. **Which differences matter to customers?**  
   - **To LLM platform teams:** `429` fallback reliability, streaming TTFT under load, tail latency at `c=32/64`, and provider breadth matter immediately — this is where LiteLLM wins today.  
   - **To security, risk, and payments teams:** preventing tampered amounts (`SAR 750 → 900`), single-use approval consumption, replay defense, separation of duties, and auditable receipts bound to `action_digest` matter far more than saving 20 ms on a model call — **and LiteLLM does not provide these natively**.  
   - **To every RAICentral customer:** our **456 ms → 10.7 s `DENY` tail latency** is an operational hazard during agent retry loops or abuse bursts.

3. **What should we change in RAICentral first?**  
   Ship **P1 + P2 + P3** before anything else: (1) pull `RiskReviewBridge.process_pending()` out of `_deny()` and fix the O(N) `RiskSignal` scan, (2) wire up `shared_policy_cache.get()/put()`, and (3) consolidate `_risk_authorization_overlay` + duplicate `eligibility.evaluate()`. Those three targeted changes keep every governance invariant intact while eliminating the overwhelming majority of RAICentral's **137–192 SQL queries/call** and **100% of the DENY self-DoS pathology**.

---

## 7. Optimization Branch (`perf/gateway-hotpath-and-429-fallback`) — Measured Before vs After Results

All Top 5 fixes were implemented on local branch `perf/gateway-hotpath-and-429-fallback` (branched off `6f91b8646c0da5ea1f46dc2111cf2fcb7ce06eb3`; **not pushed**; `litellm` untouched). Raw summary JSON: [before_after_summary.json](before_after_summary.json).

### 7.1 What Changed

1. **P0 — Review Bridge Drain & O(N) Scan** (`core/config.py`, `risk_intelligence/risk_engine.py`, `risk_intelligence/review_bridge.py`): Added `risk_review_bridge_inline_drain: bool = False`, gated `_drain_review_bridge()`, queried only `(RiskState.id, RiskState.current_level)`, and replaced `.all()` Python sum with SQL `func.count(RiskSignal.id)`.
2. **P0 — Policy, Catalog & Empty-Config Caching** (`production/domain.py`, `production/policy_cache.py`, `proxy.py`, `policy/evaluation.py`, `policy/service.py`, `routing/service.py`, `registry/service.py`, `identity/version_resources.py`, `guardrails/configuration.py`, `risk_intelligence/repository.py`): Wired `shared_policy_cache.get()/put()` + write invalidation for `MODEL_CATALOG`, `POLICY_BUNDLE` (tool rules), `ROUTE_PROFILE`, `VERSION_RESOURCES` (using `dataclasses.asdict` / exact fields), plus 30 s empty/absent config caches for `GUARDRAIL_CONFIG` and `CONTENT_CONFIG`.
3. **P1 — Risk Overlay Batching, Digest Reuse & TOCTOU Revalidation** (`risk_intelligence/repository.py`, `risk_state.py`, `risk_engine.py`, `service.py`, `runtime_enforcement/domain.py`, `gateway.py`, `service.py`): Added `get_risk_states_batch()` and `get_active_emergency_stop()`, forwarded `ai_system_status`, passed `skip_assurance=True` in `_revalidate_critical_state()` (keeping all live DB lifecycle/status/delegation TOCTOU checks), and carried `authority_digest` / `policy_bundle_digest` on `EnforcementResult` to skip redundant `get_receipt()` calls.
4. **P1 — `429` Fallback & `Retry-After`** (`provider_gateway/transport.py`, `provider_gateway/proxy.py`): Added `has_connection_guard`, optional per-call `max_retries`, and numeric `Retry-After` handling (honoring `0`, capped at `2.0 s`). `_handle_routed()` now falls back on non-gateway-generated `429`/`502`/`503`/`504`/`>=500` with `max_retries=0` when another eligible candidate exists, while keeping `401`, `409`, `APPROVAL_REQUIRED`, `POLICY_DENIED`, `CONTENT_POLICY_DENIED`, `GUARDRAIL_DENIED`, and `GUARDRAIL_UNAVAILABLE` strictly non-fallbackable.
5. **P2 — Commit Coalescing & Duplicate DNS Removal** (`runtime_enforcement/service.py`, `core/database.py`, `production/upstream_guard.py`, `provider_gateway/proxy.py`): Wrapped `_settle_finops_from_report()` in a `begin_nested()` savepoint and coalesced into one `commit()` in `finalize_gateway_execution()`; committed in `get_db()` only when dirty/new/deleted; added `check_dns: bool = True` to `validate_upstream_url()` and passed `check_dns=not self._transport.has_connection_guard` in `proxy.py` (preserving socket-open DNS-rebinding defense).

### 7.2 SQL, Commit & Isolated CPU Profile (20 Calls, Measured)

| Path | SQL / Call (Before → After) | Commits / Call (Before → After) | 20-Call `cProfile` Time (Before → After) |
|---|---:|---:|---:|
| `s2_model_agent_key` | 137.45 → **111.40** (`-19.0%`) | 8.15 → **7.15** (`-12.3%`) | 6.783 s → **5.234 s** (`-22.8%`) |
| `s4_model_virtual_key` | 151.00 → **125.35** (`-17.0%`) | 10.15 → **9.25** (`-8.9%`) | 7.075 s → **5.664 s** (`-19.9%`) |
| `s6_tool_allow` | 186.75 → **162.85** (`-12.8%`) | 5.05 → **4.00** (`-20.8%`) | 14.962 s → **5.656 s** (`-62.2%`) |
| `s6_tool_deny` | 191.70 → **146.00** (`-23.8%`) | 7.00 → **3.00** (`-57.1%`) | 22.981 s → **5.531 s** (`-75.9%`) |

### 7.3 End-to-End Benchmark Comparison (Measured, 1 Worker, Cache Off)

#### S2 — Basic Proxy & S4 — Governed Model Call

| Scenario | `c` | RPS (Before → After) | p50 ms (Before → After) | p95 ms (Before → After) | Errors (Before → After) |
|---|---:|---:|---:|---:|---:|
| S2 `mock-fast` | 1 | 6.96 → **7.27** (`+4.5%`) | 140.20 → **125.72** (`-10.3%`) | 193.17 → 196.92 | 0 → 0 |
| S2 `mock-fast` | 64 | 3.72 → **7.93** (`+113.2%`) | 7,997.36 → **7,060.36** (`-11.7%`) | 8,116.31 → **7,685.48** | **120 → 0** |
| S2 `mock-20ms` | 1 | 5.57 → **6.38** (`+14.5%`) | 170.05 → **145.04** (`-14.7%`) | 256.31 → **221.40** | 0 → 0 |
| S2 `mock-20ms` | 32 | 7.35 → **7.78** (`+5.9%`) | 4,155.33 → **3,655.10** (`-12.0%`) | 5,433.34 → **4,926.85** | 0 → 0 |
| S2 `mock-20ms` | 64 | 6.99 → **7.83** (`+12.0%`) | 6,398.09 → **5,744.35** (`-10.2%`) | 7,302.44 → **6,285.02** | 0 → 0 |
| S4 `mock-fast` (VK) | 1 | 6.55 → **6.83** (`+4.3%`) | 145.90 → **134.01** (`-8.1%`) | 184.82 → 244.13 | 0 → 0 |
| S4 `mock-fast` (VK) | 32 | 7.58 → 7.13 (`-5.9%`) | 3,932.14 → **3,666.95** (`-6.7%`) | 5,310.94 → **5,284.55** | 0 → 0 |

#### S3 — Streaming (10 × 20 ms Paced Chunks)

| `c` | TTFT p50 ms (Before → After) | Total p50 ms (Before → After) | Notes |
|---:|---:|---:|---|
| 1 | 135.02 → **118.25** (`-12.4%`) | 457.75 → **453.45** | 0 errors |
| 4 | 318.62 → **278.20** (`-12.7%`) | 721.59 → **622.77** | 0 errors |
| 16 | 1,378.79 → **1,097.98** (`-20.4%`) | 1,950.13 → **1,813.91** | 0 errors |
| 32 | 2,897.97 → **2,185.01** (`-24.6%`) | 3,963.46 → **3,401.82** | 63 HTTP `429` stream-concurrency cap responses (0 5xx errors) |

#### S5 — Routing & Fallback (`retry=2`, `timeout=1.0 s`, 5 Calls)

| Fault Case | Statuses (Before → After) | Primary Hits (Before → After) | Calls 1–2 / 4–5 Latency |
|---|---|---|---|
| `primary_429` | **`[429×5]` → `[200×5]`** | **15 → 3** (`-80%`) | 1,175.5 ms / 388.3 ms → **197.7 ms / 151.5 ms** (circuit open after 3) |
| `primary_503` | `[200×5]` → `[200×5]` | **6 → 3** (`-50%`) | Calls 1–2: 920.7/870.2 ms → **241.0/251.6 ms** (`-72%`); Calls 4–5: **140.0/137.1 ms** |
| `primary_timeout` | `[200×5]` → `[200×5]` | 2 → 3 | Calls 1–3: 1,228.8–1,351.6 ms; Calls 4–5: **139.3/140.8 ms** |

#### S6 — Tool Authorization

| Case | `c` | RPS (Before → After) | p50 ms (Before → After) | p95 ms (Before → After) | Errors |
|---|---:|---:|---:|---:|---:|
| `allow_refund` | 1 | 7.14 → 6.31 (`-11.6%`) | 133.79 → 144.38 (`+7.9%`) | 199.56 → 268.40 | 0 → 0 |
| `allow_refund` | 16 | 13.86 → **15.98** (`+15.3%`) | 1,085.77 → **917.18** (`-15.5%`) | 1,328.48 → **1,165.66** (`-12.3%`) | 0 → 0 |
| `deny_merchant` | 1 | 2.23 → **3.66** (`+64.1%`) | 455.88 → **306.75** (`-32.7%`) | 696.84 → **476.14** (`-31.7%`) | 0 → 0 |
| `deny_merchant` | 4 | 3.04 → **6.32** (`+107.9%`) | 1,247.07 → **573.95** (`-54.0%`) | 1,576.19 → **806.73** (`-48.8%`) | 0 → 0 |
| `deny_merchant` | 16 | 2.48 → **5.62** (`+126.6%`) | 4,526.78 → **2,129.70** (`-53.0%`) | 10,684.06 → **4,917.98** (`-54.0%`) | 0 → 0 |
| `deny_payout_tool` | 1 | 2.84 → **5.11** (`+79.9%`) | 294.13 → **175.65** (`-40.3%`) | 498.11 → **341.24** (`-31.5%`) | 0 → 0 |
| `deny_payout_tool` | 4 | 2.94 → **5.94** (`+102.0%`) | 1,328.76 → **596.13** (`-55.1%`) | 1,506.73 → **932.18** (`-38.1%`) | 0 → 0 |
| `deny_payout_tool` | 16 | 2.59 → **5.69** (`+119.7%`) | 4,312.83 → **2,216.13** (`-48.6%`) | 10,119.03 → **4,732.37** (`-53.2%`) | 0 → 0 |

#### S7 — Exact-Action Approval Workflow

- **`ledger_final_invariants_ok`:** `true` → **`true`** (`refund_count=1`, `execute_count=1`, `duplicate_count=0`, `refunded_minor=75000`).
- **Step timings (Before → After):** `1_hold` 478.21 → **334.95 ms**, `2_approve` 106.43 → 201.53 ms, `3_tamper_amount_900` 656.65 → **268.55 ms** (`-59.1%`), `4_execute_exact_750` 155.27 → 490.62 ms (single-shot spike), `5_replay_same_key` 37.79 → 38.56 ms, `6_replay_new_key_same_apr` 843.39 → **280.02 ms** (`-66.8%`).

### 7.4 Automated Verification & Remaining Bottlenecks

- **Pytest (PostgreSQL 18.3, 11 suites):** **135 passed, 3 skipped (Redis unavailable), 0 failed** — including 4 new regression tests (`429` fallback + `Retry-After: 0`, local policy cache hit/invalidation + fail-closed revocation, SQL `COUNT(*)` + `risk_review_bridge_inline_drain`). Re-verified after adding `GUARDRAIL_CONFIG`/`CONTENT_CONFIG` caches: **67 passed, 3 skipped, 0 failed**.

---

## 8. Wave 2 Optimization Pass — Closing the Gap with LiteLLM (`perf/gateway-hotpath-and-429-fallback`)

Wave 2 targeted the remaining `111.4` SQL/call and in-process GIL overhead while preserving durable receipts, live fail-closed revocation, exact-action approvals, and socket-open DNS-rebinding guards. Full data: [before_after_summary.json](before_after_summary.json).

### 8.1 What Changed in Wave 2

1. **Zero-session guardrail & content fast path** (`runtime_enforcement/domain.py`, `gateway_action.py`, `gateway.py`, `service.py`, `provider_gateway/proxy.py`): Carried `ai_system_id` and `content_rule_mode` on `EnforcementResult`/`GatewayDecision`; skipped threadpool hops and `SessionLocal()` opens when `GUARDRAIL_CONFIG`/`CONTENT_CONFIG` caches confirm empty/absent configs.
2. **Authority, eligibility, pricing, clean-risk & empty-budget caching** (`registry/eligibility.py`, `identity/resolver.py`, `identity/service.py`, `registry/service.py`, `finops/service.py`, `risk_intelligence/risk_engine.py`, `risk_intelligence/repository.py`, `risk_intelligence/budgets.py`):
   - Pre-loaded `(system, agent, version)` passed into `EligibilityService.evaluate()`.
   - Non-delegated `AUTHORITY_SNAPSHOT` cache (15 s TTL, plain dicts, mandatory `fail_closed_if_revoked()` + expiry check on hit) with instant invalidation on credential/identity/delegation/registry mutations. Full live DB `_revalidate_critical_state()` remains enforced on **all** tool calls, approvals, and delegated actions.
   - `PRICING_CATALOG` (60 s TTL), clean allow-only `RISK_OVERLAY` (15 s TTL), and empty `BUDGET_RULES` (30 s TTL) caches with immediate write invalidation.
3. **Single-flush canonical receipt persistence & global search-indexer cache** (`runtime_enforcement/repository.py`, `canonical_receipt.py`, `search_integrations/indexer.py`, `search_integrations/service.py`): Added `create_finalized_receipt()` computing identical `decision_digest` in memory and inserting receipt + all control decisions in **1 flush** (no `SELECT` back, no extra `UPDATE`); promoted search-backend absence flag to `SEARCH_INTEGRATION` cache.
4. **Batched `RiskState` rollups, lean trajectory projection & optional `outbox_worker` mode** (`risk_intelligence/risk_state.py`, `risk_intelligence/repository.py`, `evidence/service.py`, `core/config.py`, `provider_gateway/proxy.py`):
   - `RiskStateService.apply_signals()` loads all scopes in 1 batch query, updates in memory passing `existing=row`, and flushes once (`SELECT risk_states` on `s6_tool_deny`: `41.0 → 3.0`).
   - `TrajectoryService._batch_mode` skips redundant idempotency/relation/sequence SELECTs on fresh trajectories and batches trajectory summary updates.
   - Added `provider_gateway_evidence_projection_mode: str = "deferred_thread"` (`"inline" | "deferred_thread" | "outbox_worker"`). Default keeps full in-process projection; `"outbox_worker"` commits authoritative receipts & FinOps settlement inline while offloading derived trajectory graphs out of process.

### 8.2 SQL & Commit Progression (20 Calls, Measured)

| Path | Baseline | Wave 1 | Wave 2 (`deferred_thread`) | Wave 2 (`outbox_worker`) | Total Reduction |
|---|---:|---:|---:|---:|---:|
| `s2_model_agent_key` | 137.45 (8.15 commits) | 111.40 (7.15) | **64.65 (7.30)** | **22.00 (4.00)** | **`-84.0%` SQL** |
| `s4_model_virtual_key` | 151.00 (10.15) | 125.35 (9.25) | **76.25 (9.15)** | **35.40 (6.10)** | **`-76.6%` SQL** |
| `s6_tool_allow` | 186.75 (5.05) | 162.85 (4.00) | **123.30 (4.00)** | **128.05 (4.00)** | **`-34.0%` SQL** |
| `s6_tool_deny` | 191.70 (7.00) | 146.00 (3.00) | **92.50 (3.00)** | **91.00 (3.00)** | **`-52.5%` SQL** |

### 8.3 Full Side-by-Side Comparison vs LiteLLM `v1.116.0` (1 Worker, Cache Off)

| Scenario | `c` | Baseline | Wave 1 | Wave 2 (`deferred_thread`) | Wave 2 (`outbox_worker`) | LiteLLM `v1.116.0` |
|---|---:|---:|---:|---:|---:|---:|
| **S2 `mock-fast`** | 1 | 6.96 req/s · 140.2 ms | 7.27 · 125.7 ms | **11.20 · 80.3 ms** | **24.00 · 40.6 ms** (`+245%`) | 38.34 · 24.5 ms |
| **S2 `mock-fast`** | 4 | 8.42 req/s · 459.6 ms | 7.99 · 474.6 ms | **11.47 · 330.0 ms** | **31.33 · 124.5 ms** (`+272%`) | 44.20 · 85.1 ms |
| **S2 `mock-fast`** | 64 | 3.72 · **120 err** | 7.93 · 0 err | **10.67 · 1 err** | **24.25 · 0 err** (`+552%`) | 37.35 · 0 err |
| **S2 `mock-20ms`** | 1 | 5.57 · 170.1 ms | 6.38 · 145.0 ms | **9.71 · 93.4 ms** | **12.65 · 77.4 ms** (`+127%`) | 17.41 · 57.4 ms |
| **S2 `mock-20ms`** | 4 | 8.98 · 434.4 ms | 8.76 · 432.1 ms | **12.12 · 306.8 ms** | **31.28 · 123.0 ms** (`+248%`) | — |
| **S3 Streaming TTFT** | 1 | 135.0 ms p50 | 118.3 ms | **67.3 ms** (`-50.2%`) | **54.7 ms** (`-59.5%`) | **52.9 ms** |
| **S3 Streaming TTFT** | 4 | 318.6 ms p50 | 278.2 ms | **143.8 ms** (`-54.9%`) | **76.2 ms** (**beats LiteLLM!**) | 78.4 ms |
| **S3 Streaming TTFT / RPS** | 16 | 1,378.8 ms · 7.71 | 1,098.0 · 8.05 | **700.0 ms · 10.84** | **276.5 ms · 25.05** (**beats LiteLLM!**) | 319.3 ms · 24.24 |
| **S3 Streaming TTFT / RPS** | 32 | 2,898.0 ms · 7.30 | 2,185.0 · 9.69* | **1,395.7 ms · 15.09*** | **667.3 ms · 29.35*** (**beats LiteLLM!**) | 737.4 ms · 25.80 |
| **S4 Governed (VK)** | 1 | 6.55 · 145.9 ms | 6.83 · 134.0 ms | **9.67 · 97.7 ms** | **18.68 · 51.7 ms** (`+185%`) | *Unmeasured* |
| **S4 Governed (VK)** | 4 | 8.23 · 475.4 ms | 8.08 · 468.6 ms | **10.75 · 353.6 ms** | **24.66 · 156.0 ms** (`+200%`) | *Unmeasured* |
| **S5 `primary_429`** | — | `0/5` (`429×5`) | `5/5` (152–198 ms) | **`5/5` (90–117 ms)** | — | `5/5` (4,628–5,437 ms) |
| **S5 `primary_timeout`** | — | `5/5` (158–185 ms) | `5/5` (139–141 ms) | **`5/5` (101–106 ms)** | — | `5/5` (7,646–8,010 ms) |
| **S6 `allow_refund`** | 16 | 13.86 · 1,086 ms | 15.98 · 917 ms | **18.08 · 827 ms** | — | 37.89 · 391 ms (no DB/param policy) |
| **S6 `deny_merchant`** | 1 | 2.23 · 455.9 ms | 3.66 · 306.8 ms | **5.08 · 154.8 ms** (`+128%`) | — | Not supported |
| **S6 `deny_merchant`** | 16 | 2.48 · 10,684 ms p95 | 5.62 · 4,918 ms p95 | **8.34 · 3,478 ms p95** (`-67%`) | — | Not supported |
| **S6 `deny_payout_tool`** | 1 | 2.84 · 294.1 ms | 5.11 · 175.7 ms | **6.67 · 134.8 ms** (`+135%`) | — | HTTP `500` error |
| **S7 Exact-Action Approval** | — | `ok=true` (tamper 657, replay 843) | `ok=true` (269 / 280) | **`ok=true` (180 / 177 / 14 ms replay)** | — | Not supported |
| **Gateway RAM (RSS)** | — | 218–246 MB | 214–228 MB | **214–228 MB** | **204–220 MB** | 492–832 MB |

*\*`S3 c=32` recorded intended HTTP `429` stream-concurrency cap responses (`gateway_limits.acquire_stream`) with 0 5xx errors.*

### 8.4 Wave 2 Verification

- **Pytest (PostgreSQL 18.3, 11 suites + 4 new Wave 2 regression tests):** **100% green** (3 Redis-only skips). Confirmed: authority cache instant fail-closed denial on `revoke_credential` & `transition_agent_version`, batched `decision_digest` exact parity, batched `apply_signals()` bit-identical score breakdown, and immediate `RISK_OVERLAY` / `BUDGET_RULES` cache invalidation.
- **Note on `S2`/`S4` remaining gap:** In `outbox_worker` mode, RAICentral is now within **~1.4×** of stateless LiteLLM on non-streaming throughput (**31.33 vs 44.20 req/s**), **ties or beats LiteLLM on streaming TTFT & throughput across `c=1..32`**, uses **2.4× less RAM**, and still writes durable Postgres enforcement receipts & FinOps settlements on every request. The remaining gap (`22.0` SQL/call) is mostly synchronous durable receipt/settlement writes (`INSERT`/`UPDATE` receipts, settlements, metering spans) that are inherent to strict audit durability.

---

## 9. Production Readiness & Durability Tiers (Pre-Merge Hardening)

Before merging `perf/gateway-hotpath-and-429-fallback` into `main` or refactoring the gateway further, all six pre-merge hardening checks were audited, implemented, and tested across the entire repository pytest suite.

### 9.1 Durability Tiers & Outbox Workers

| Setting | Default | Behavior & Operational Requirement |
|---|---|---|
| `PROVIDER_GATEWAY_EVIDENCE_PROJECTION_MODE` | `deferred_thread` | Authoritative receipt + FinOps settlement commit synchronously; derived trajectory/evidence graph projects in-process after response. **`outbox_worker`** skips in-process projection and requires running `rai-worker runtime-events` (`workers/runtime_events.py`), which executes `project_unprojected_receipts()` under PostgreSQL advisory lock `7_204_113_550_917_002` (idempotent; commits per receipt). |
| `RISK_REVIEW_BRIDGE_INLINE_DRAIN` | `false` | Keeps `RiskReviewBridge.process_pending()` off the request/`DENY` path. Already drained by `process_risk_review_outbox()` inside `workers/runtime_events.py::run_once()`. |

Operational lag and stage latencies are exposed via `outbox_lag_metrics()` (`risk_review_outbox_pending`, `event_outbox_pending`, `unprojected_receipts_count`, `oldest_risk_outbox_age_seconds`) and `gateway_metrics.snapshot()` (`auth_ms`, `guardrail_content_ms`, `finalize_ms` p50/p95/p99), both surfaced by `rai gateway doctor` (`src/rai_gateway/cli/gateway_doctor.py`). Per-namespace cache stats are exposed in `shared_policy_cache.stats().snapshot()["by_namespace"]`.

### 9.2 Multi-Tenant Cache Isolation & Invalidation Hardening

- **Session-scoped cache keys:** `SharedPolicyCache._storage_key()` previously relied on the `ContextVar` in `tenancy/context.py`, whereas runtime gateway requests bind tenant scope on the SQLAlchemy session via `db.info["rai_tenant_scope"]`. Added `session_tenant_id(db)` in `src/rai_gateway/core/tenant_scope.py` and threaded `tenant_id` across `ROUTE_PROFILE`, `MODEL_CATALOG`, `POLICY_BUNDLE`, `GUARDRAIL_CONFIG`, `CONTENT_CONFIG`, `RISK_OVERLAY`, `BUDGET_RULES`, and `VERSION_RESOURCES` callers (`PRICING_CATALOG` and `SEARCH_INTEGRATION` are confirmed platform-wide in `INSTALLATION_TABLES`).
- **Mutation-path audit:** Wired missing `MODEL_CATALOG` and `BUDGET_RULES` invalidations in `src/rai_gateway/onboarding/application_adapters.py` and added SQLAlchemy `before_flush` / `after_commit` / `after_rollback` listeners in `src/rai_gateway/identity/service.py` so even direct ORM status/revocation updates invalidate `AUTHORITY_SNAPSHOT` immediately upon commit (0 hot-path SQL overhead; discarded on rollback).
- **Permanent invariant gate:** Added `tests/provider_gateway/test_gateway_hardening_invariants.py` covering multi-tenant cache isolation without a `ContextVar`, 2-replica revocation/epoch-bump fail-closed behavior (in-process fake Redis), `outbox_worker` idempotent projection, `risk_review_outbox` draining, and stage/namespace metrics.

### 9.3 Bugs Caught & Fixed by the Full Repository Pytest Suite

Running all four domain batches caught **4 real bugs** plus 2 missing `.env.production.example` entries:

1. **Cross-tenant `AUTHORITY_SNAPSHOT` cache hit (`src/rai_gateway/identity/resolver.py`):** When a DB session already held an active `TenantScope`, a cache hit previously overwrote it with the credential's tenant instead of denying. Fixed to raise `AuthorityDeniedError` on tenant mismatch and skip cache if `tenant_scope` metadata is absent.
2. **Wave 2 TOCTOU `skip_assurance=True` regression (`src/rai_gateway/runtime_enforcement/service.py`):** `_revalidate_critical_state()` passed `skip_assurance=True`, allowing strict production checks to diverge from resumed approvals (`test_strict_production_does_not_open_test_and_resume_matches_runtime`). Removed `skip_assurance=True` and guarded non-ORM `SimpleNamespace` stubs.
3. **Direct ORM suspension cache staleness (`src/rai_gateway/identity/service.py`):** Caught by `test_formerly_open_endpoints_require_a_caller` (`identity.status = "SUSPENDED"; db_session.commit()` left non-enforcement endpoints returning `200`). Fixed via the `after_commit` ORM listener above.
4. **Fresh-trajectory cache leak (`src/rai_gateway/evidence/service.py`):** `_fresh_trajectory_ids` persisted outside `project_receipt()`, causing a `UniqueViolation` in `test_correlation_merges_corr_stub_into_conversation` when another `TrajectoryService` wrote to the same trajectory. Fixed to populate only when `_batch_mode` is `True` and clear on exit from `project_receipt()`.
5. **Production env template drift (`.env.production.example`):** Added `PROVIDER_GATEWAY_EVIDENCE_PROJECTION_MODE` and `RISK_REVIEW_BRIDGE_INLINE_DRAIN` with defaults and descriptions.

### 9.4 Verification Totals, Skips & Pre-Existing `main` Findings

- **Full pytest suite (PostgreSQL 18.3, clean UTC `raicentral_test` at `f6b2d4e8a1c7`):**
  - Batch 1 (`tenancy`, `authorization`, `workers`, `provider_gateway`, `runtime_enforcement`, `mcp_gateway`): **464 passed, 3 skipped (live Redis), 0 failed**.
  - Batch 2 (`risk_intelligence`, `approval`, `evidence`, `finops`, `guardrails`, `policy`, `identity`, `registry`): **682 passed, 0 failed** (after fixes + clean UTC DB).
  - Batch 3 (`admin`..`evaluations`, incl. re-run of TOCTOU fix): **349 passed, 1 pre-existing `main` failure** (`BUDGET_WINDOWS_V2_ENABLED` missing from `.env.production.example`).
  - Batch 4 (`examples`..`unit` + root `test_reporting*.py`): **891 passed, 6 skipped, 5 pre-existing `main` failures** (all 5 in `tests/onboarding/test_activation_verification.py` from `TypeError: Object of type Decimal is not JSON serializable` in untouched `onboarding/service.py:178`).
  - **Total: 2,386 passed, 9 skipped, 6 pre-existing `main` failures, 0 branch-caused failures.**
- **Lint & migrations:** `ruff check` across all branch-modified Python files exited `0` (0 errors). `alembic heads` reports a single head (`f6b2d4e8a1c7`); branch introduces **0** model/migration changes (`alembic check` shows pre-existing `main` drift on unrelated tables such as `sandbox_profiles` and `report_schedules`).
- **Live Redis:** `tests/provider_gateway/test_policy_cache_redis.py` (3 tests) remains **skipped** because Docker Desktop daemon was not running and `redis-server` is not installed natively. Two-replica revocation and epoch-bump semantics were verified via the in-process fake Redis test in `test_gateway_hardening_invariants.py`.
- **Dependabot triage on `main` (37 open: 1 critical, 1 high, 7 medium, 28 low):**
  - **Critical (#47):** `vite` in `control-plane-ui/pnpm-lock.yaml` (`CVE-2026-140097` / `GHSA-p4f5-76q4-ffq7` — network-exposed dev server RCE; first patched: `8.3.7`).
  - **High (#48):** `pypdf` in `uv.lock` (`CVE-2026-150312` / `GHSA-vxwm-8m4v-3m2w` — excessive memory use via crafted CMap entries; first patched: `7.2.0`).
