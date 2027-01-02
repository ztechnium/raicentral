# RAICentral Ranked Engineering Backlog

All recommendations are derived from **measured benchmarks and isolated profiling** against RAICentral `main` (`6f91b8646c0da5ea1f46dc2111cf2fcb7ce06eb3`) and LiteLLM `v1.116.0` (`ebddb944097ff8699a4b6c9478b7f08287c2cbcb`).

**License posture:** RAICentral is `Apache-2.0`; LiteLLM core proxy is `MIT` (outside `litellm/enterprise/`). Every recommendation below adopts **architectural patterns** (clean-room implementation in RAICentral) — **no competitor code is copied**.

---

## Top 5 Prioritized Improvements

### 1. Decouple `RiskReviewBridge` & `_project_risk` from the Request Path; Replace O(N) Signal Scan with SQL `COUNT(*)`
- **Priority:** P0 (Critical — DoS & tail-latency risk)
- **Measured Evidence:**
  - `S6 deny_merchant` (`c=1`): p50 **455.88 ms** (2.23 req/s) — **3.4× slower than `allow_refund`** (p50 **133.79 ms**, 7.14 req/s) even though no downstream tool call occurred.
  - `S6 deny_merchant` (`c=16`): p50 **4,526.78 ms**, p95 **10,684.06 ms**, p99 **11,821.16 ms** (2.48 req/s).
  - `S7` `403` responses (`1_hold`, `3_tamper`, `6_replay_new_key`): **478–843 ms** vs `155 ms` on allowed execute and `37.8 ms` on idempotent replay.
  - Isolated `cProfile` (`profiles/raicentral_profile_s6_tool_deny.txt`, 20 calls): **`21.36 s` of `22.69 s` (94.1%)** spent inside `_deny` (`service.py:1587`) → `_project_evidence` (`service.py:108`) → `_project_risk` (`service.py:140`) → `process_enforcement_event` (`risk_engine.py:93`) → `_drain_review_bridge` (`risk_engine.py:42`) → `RiskReviewBridge.process_pending` (`review_bridge.py:117`). Inside `_on_signal` (`review_bridge.py:191-230`), `.all()` loads full historical `RiskSignal`/`RiskState` rows, causing **~22,000 `json.loads()`** and **~51,000 `UUID()` allocations per single denied request**.
  - Even `S6 allow_refund` spent substantial GIL time inside `deferred.py:_run` → `_drain_review_bridge` → `get_risk_state` (**512 calls** for 20 requests, `profiles/raicentral_profile_s6_tool_allow.txt`).
- **Expected Benefit:** Reduce `DENY` p50 from **456 ms → <40 ms** (>10× faster); eliminate the `10.7 s` p95 collapse at `c=16`; cut GIL contention across concurrent `ALLOW` requests by >50%.
- **Implementation Effort:** Small–Medium (2–3 engineer-days).
  - Remove synchronous `_drain_review_bridge()` from `_deny()` and `process_enforcement_event()`; enqueue outbox rows in the same transaction as the authoritative receipt and let the existing `rai-worker` reconciler drain them asynchronously.
  - Replace `.all()` Python counting in `review_bridge.py:225` with indexed SQL `SELECT COUNT(*)` and avoid loading full JSONB history when only scalar level/count is needed.
- **Correctness Risk:** Low–Medium. Outbox rows are durable in Postgres in the same transaction as the receipt, so zero signals are lost. Delayed review-bridge escalation could delay opening a governance reassessment trigger by seconds (acceptable vs blocking enforcement decisions).
- **Invariants Preserved:** Authoritative `DENY`/`REQUIRE_APPROVAL` decision, `runtime_enforcement_receipts` row, `approval_requests` digest binding, and durable `risk_review_outbox` record remain committed synchronously before returning `403`.
- **Acceptance Test:**
  1. Run `harness/run_benchmarks.py --scenarios s6 --targets raicentral` and assert `s6_tool_deny_merchant c=1 p50 <= 50 ms` and `c=16 p95 <= 300 ms` (with `96/96` intended `403` denials, `0` errors).
  2. Run `harness/profile_gateways.py` and assert `s6_tool_deny` executes `<= 15 SQL/call` and `0` calls to `RiskReviewBridge.process_pending` on the request thread.
  3. Confirm outbox rows still transition `PENDING -> DONE` when the background worker runs.

---

### 2. Wire Up `shared_policy_cache` (`get`/`put`) with Revision-Based Invalidation for Read-Heavy Governance Metadata
- **Priority:** P0 (High — biggest steady-state model-gateway win)
- **Confirmed in Code & Measured Evidence:**
  - `src/rai_gateway/provider_gateway/production/policy_cache.py:122-474` already implements a thread-safe TTL cache with optional Redis backing and epoch invalidation — **yet grep across all of `src/rai_gateway/` shows zero callers of `.get()` or `.put()`** (it is only used for revocation checks and health stats).
  - Isolated SQL counting (`profiles/raicentral_sql_counts.json`):
    - `S2 model (agent key)`: **137.45 SQL queries/call** (`agent_versions`: **10.05×**, `agents`: **5.0×**, `ai_systems`: **5.0×**, `model_resources`: **3.0×**, `agent_runtime_identities`: **3.0×**, `finops_pricing_catalog`: **4.0×**, `content_evaluator_configs`: **4.0×**).
    - `S4 model (virtual key)`: **151.00 SQL queries/call** (+13.55 queries/call for virtual key auth & usage windows).
  - `proxy.py:100-119` (`resolve_model_id`) fetches all active `ModelResource` rows matching provider on every request.
  - Compare LiteLLM `v1.116.0`: `UserApiKeyCache` (`litellm/proxy/common_utils/user_api_key_cache.py:67-90`) keeps auth/key metadata in-memory (with optional Redis invalidation), keeping warm-path DB reads at **0**.
- **Expected Benefit:** Eliminate **~70–90 redundant `SELECT` statements per model call**; drop `S2` / `S4` `c=1` p50 from **140–146 ms → ~25–45 ms** and raise single-worker throughput from **~7–8 req/s → ~30–45 req/s** (when combined with P3 & P5).
- **Implementation Effort:** Medium (4–6 engineer-days).
  - Cache immutable/rarely-changing records keyed by `(tenant_id, id, revision)` with short TTL (e.g., 30–60s) and immediate epoch bump on admin write endpoints: `ModelResource` catalog, `GatewayRouteProfile`, `Agent`/`AgentVersion` metadata, `PolicyCollection` rules, `FinOpsPricingCatalog`, `ContentEvaluatorConfig`, and `GuardrailConfiguration`.
  - Keep **revocation / suspension / emergency stop** strictly live via the existing `fail_closed_if_revoked()` fast path (already wired in `gateway_revocation.py:35`) — never serve a revoked credential from cache.
- **Correctness Risk:** Medium (stale policy/config window on multi-replica deployments if an admin mutation misses an invalidation hook).
- **Invariants Preserved:** Approval consumption (`with_for_update()`), budget reservations, idempotency checks, and revocation/emergency-stop remain strictly uncached and authoritative in Postgres.
- **Acceptance Test:**
  1. Unit/integration test: mutate a tool policy or revoke a runtime identity while cache is warm; assert the very next request observes the new policy/denial.
  2. Run `harness/profile_gateways.py` and assert `s2_model_agent_key` `SELECT` count drops from `137.45` to `<= 25 SQL/call`.
  3. Run `S2 mock-fast` at `c=1, 4, 16, 32` and assert `c=1 p50 <= 50 ms` and `c=16` throughput `>= 25 req/s` with `0` errors.

---

### 3. Optimize `_risk_authorization_overlay` and Deduplicate Per-Request `eligibility.evaluate()`
- **Priority:** P1 (High — #1 CPU hotspot in S2)
- **Measured Evidence:**
  - `profiles/raicentral_profile_s2_model_agent_key.txt` (20 calls, `6.783 s` total):
    - `runtime_enforcement/service.py:236` (`_risk_authorization_overlay`) consumed **`2.975 s` (43.9% of total runtime, `149 ms/call`)** calling `risk_intelligence/repository.py:210` (`get_risk_state`) **4 times per request** (`80` calls / 20 requests).
    - `registry/eligibility.py:52` (`evaluate` + `_check_assurance` + `evaluate_readiness`) was called **twice per request** (`40` calls / 20 requests), consuming **`1.487 s` (21.9%)**.
    - `runtime_enforcement_receipts` was queried **`15.1` times per single request**!
- **Expected Benefit:** Reclaim **~60–90 ms/call** of pure CPU + ORM overhead on both model and tool paths even before Redis/policy caching is enabled.
- **Implementation Effort:** Small (2 engineer-days).
  - Pass a per-request memoized `RequestContext` object through `_enforce()` so `eligibility.evaluate()`, `AgentVersion`, `Agent`, `AISystem`, and `runtime_enforcement_receipt` are loaded at most **once** per request.
  - Consolidate the 4 `get_risk_state` lookups in `get_authorization_overlay` into a single `WHERE (scope_type, scope_id) IN (...)` query (and cache effective non-critical risk overlay with explicit invalidation on intervention/risk-level change).
- **Correctness Risk:** Low. Within a single authorization decision, identity/eligibility/risk state should be consistent anyway (request-scoped memoization actually eliminates TOCTOU skew between repeated reads!).
- **Invariants Preserved:** Fail-closed on `fail_closed_on_rai_unavailable`; emergency stop and active monitor interventions still block immediately.
- **Acceptance Test:**
  1. `harness/profile_gateways.py`: assert `get_risk_state` drops from `4.0/call` to `<= 1.0/call` (or `0` when cached), `eligibility.evaluate` drops from `2.0/call` to `1.0/call`, and `SELECT:runtime_enforcement_receipts` drops from `15.1/call` to `<= 3/call`.
  2. Existing runtime enforcement & risk intervention test suites pass unchanged.

---

### 4. Support Cross-Provider Fallback on `429` in `_handle_routed` and Honor `Retry-After`
- **Priority:** P1 (High — production reliability gap)
- **Measured Evidence:**
  - `S5 primary_429` (`results/s5_routing__raicentral.json` vs `results/s5_routing__litellm.json`):
    - **RAICentral:** returned **`[429, 429, 429, 429, 429]`** (**0% recovered**, 15 primary attempts, **0 fallback attempts**). Confirmed in code: `UpstreamTransport._open` (`transport.py:24, 96-112`) retries `429`/`503` on the same URL before returning, and `_handle_routed` (`proxy.py:258-276`) only triggers fallback when `response.status_code >= 500`, NOT `429`.
    - **LiteLLM `v1.116.0`:** returned **`[200, 200, 200, 200, 200]`** (**100% recovered**, 15 primary attempts + 5 fallback attempts). Note: LiteLLM took `4.6–5.4 s` because its retry backoff ignored `Retry-After: 0`, and on `primary_timeout` LiteLLM took `7.6–8.0 s` retrying 3× per call (whereas RAICentral **beat** LiteLLM on timeout failover: `1.2–1.4 s` → `158–185 ms` after circuit opened!).
- **Expected Benefit:** 100% recovery from single-provider rate-limit (`429`) exhaustion via healthy fallback candidates, while keeping RAICentral's superior fast timeout circuit breaking.
- **Implementation Effort:** Small (1–2 engineer-days).
  - Add a `routed: bool` flag (or route-level retry budget) so `_handle_routed` owns fallback decisions: on `429`/`503` from an upstream candidate, immediately fail over to the next policy-allowed candidate (respecting residency/allowlist/guardrails!) and record circuit failure on `429`/`503` per route profile policy.
  - Honor numeric `Retry-After` (bounded by a max cap) when retrying a single-candidate call.
  - Ensure fallback re-runs scope/virtual-key model-access checks (as LiteLLM's `fallback_access_check` / `fallback_budget_check` do in `litellm/router.py:34-36`).
- **Correctness Risk:** Low–Medium (must never fall back on `401`, `POLICY_DENIED`, `APPROVAL_REQUIRED`, `CONTENT_POLICY_DENIED`, or `GUARDRAIL_DENIED` — preserve existing checks at `proxy.py:244-255`).
- **Invariants Preserved:** Policy, residency, content rules, and guardrail denials are never bypassed by fallback; all fallback attempts remain metered against the same receipt chain.
- **Acceptance Test:**
  1. Run `S5 primary_429` (`harness/run_benchmarks.py --scenarios s5 --targets raicentral`) and assert statuses `[200, 200, 200, 200, 200]` with `fallback:ok == 5` and latency `<500 ms` once circuit opens (and `<= 250 ms` on call 1 when failing over immediately without blind same-URL retries).
  2. Assert `primary_timeout` stays circuit-broken (`<= 200 ms` on calls 3–5) and `POLICY_DENIED` / `GUARDRAIL_DENIED` still never fall back.

---

### 5. Coalesce DB Commits, Reuse One Session per Request, and Skip Redundant Pre-Request DNS Lookups
- **Priority:** P2 (Medium-High — reduces write amplification & lock contention)
- **Measured Evidence:**
  - `profiles/raicentral_sql_counts.json`:
    - `S2 model (agent key)`: **`8.15` DB commits/call**
    - `S4 model (virtual key)`: **`10.15` DB commits/call**
    - `S6 tool allow`: **`5.05` DB commits/call**
    - `S6 tool deny`: **`7.00` DB commits/call**
  - `S2 mock-fast c=64`: **120 / 180 requests failed with timeouts/errors** (`p50 = 7,997 ms`) as synchronous threadpool sessions contended on `QueuePool(20+30)` and the Python GIL.
  - Confirmed in code:
    - `core/database.py:13-65`: `get_db()` calls `db.commit()` on every request teardown even when no mutations occurred.
    - `runtime_enforcement/service.py:514-517`: `finalize_gateway_execution` performs two back-to-back `self._db.commit()` calls (receipt update, then FinOps settlement).
    - `proxy.py:766-768` + `upstream_guard.py:102-151`: runs `socket.getaddrinfo()` in a threadpool on **every request**, even though `connection_guard.py:1-120` already validates every resolved IP at socket-open time (and reused keep-alive sockets were already checked).
    - `proxy.py:1029-1096, 1184-1195`: opens multiple separate `SessionLocal()` connections per request for guardrails, content mode, and finalization.
- **Expected Benefit:** Cut commits from **`8–10` → `2–3` per governed model call** (1 pre-upstream durable `STARTED`/reservation commit, 1 post-upstream durable `FINALIZED`/settlement commit); eliminate redundant DNS syscalls on pooled keep-alive requests; reduce `psycopg2` round-trips and pool pressure under concurrency (`c=32/64`).
- **Implementation Effort:** Medium (3–5 engineer-days).
  - Merge `finalize_gateway_execution` receipt update + FinOps settlement into a single transaction/commit.
  - Only commit in `get_db()` if `session.new or session.dirty or session.deleted` (or explicitly mutated).
  - Reuse cached config flags so guardrails/content-rules skip opening a DB session when none are configured for the `ai_system_id`.
  - Keep hostname allowlist/scheme checks in `validate_upstream_url`, and delegate DNS resolution + IP blocking exclusively to `connection_guard` at socket-open time (preserving 100% SSRF & DNS-rebinding defense!).
- **Correctness Risk:** Medium (must keep `db.commit()` **before** the upstream HTTP call so the receipt & budget reservation are durable and the DB connection is released to the pool while waiting on the LLM!).
- **Invariants Preserved:** Authoritative `STARTED` receipt and budget reservation remain committed before any upstream call; DNS rebinding protection stays enforced at socket-connect time via `connection_guard`.
- **Acceptance Test:**
  1. `harness/profile_gateways.py`: assert `commits_per_call <= 3.0` on `s2_model_agent_key` and `<= 4.0` on `s4_model_virtual_key`.
  2. Run existing SSRF/DNS-rebinding security tests (`tests/` covering `connection_guard` and `upstream_guard`) and verify all private/metadata IP blocks still pass.
  3. Run `S2 mock-fast c=64` and assert `0` errors.

---

## Secondary Backlog (Post-Top-5)

6. **Evaluate async SQLAlchemy (`psycopg3` async) or batched non-authoritative telemetry writes:** After P1–P5 cut SQL count from ~140 → ~15 and commits from ~8–10 → ~2–3, benchmark whether moving from `psycopg2` + `run_in_threadpool` to native async removes the remaining ~110% GIL ceiling (matching LiteLLM's off-path `DBSpendUpdateWriter` pattern in `litellm/proxy/db/db_spend_update_writer.py:896-990`, MIT — learn design only). Keep authoritative receipts/budget reservations/approvals synchronous!
7. **De-noise `default` `ALLOW` posture documentation & lint warning:** As documented in `examples/payments_demo/README.md`, RAICentral currently allows tool calls when no rule matches. Provide a strict "default-deny for consequential tools" policy preset/toggle so customers don't accidentally miss a parameter rule (like missing `amount`).
8. **Forward `idempotency_key` / `approval_request_id` headers to MCP tool runtimes (optional opt-in):** Currently `examples/payments_demo/README.md` notes RAICentral does not forward these, forcing apps to embed `request_id` inside `parameters`. Passing `X-RAI-Idempotency-Key` and `X-RAI-Approval-Request-Id` simplifies downstream tool integration while keeping `parameters.request_id` bound into `action_digest`.
