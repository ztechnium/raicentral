# Runtime reliability (RAI-WP03)

How RaiCentral keeps governance decisions safe when clients **retry**, **time out**,
or accidentally **replay** the same action.

## Guarantees

| Guarantee | Behavior |
|-----------|----------|
| **Replay rejection** | Reusing an idempotency key with a **different** action digest is denied (`DUPLICATE_RUNTIME_ACTION`). Downstream is not invoked. |
| **Idempotency** | Same key + same digest returns the prior receipt/decision. Downstream is invoked at most once for that key. |
| **Timeout / retry safety** | Stuck `STARTED` or `PENDING_CLIENT_REPORT` ages to `UNKNOWN` (not `FAILED`, not auto-retry). Conflicting terminal execution reports are rejected (`EXECUTION_REPORT_CONFLICT`). |
| **Downstream duplicate prevention** | Adapter/tool execution is skipped on idempotent replay and on in-flight (`STARTED`) retries. Concurrent key races resolve to a single winner via unique constraint + SAVEPOINT recovery. |

## Operator notes

- Always send a stable **idempotency key** for side-effecting tool calls.
- On client timeout, **retry with the same key and same parameters**; do not mint a new key for the same logical action.
- Treat `UNKNOWN` as “outcome not confirmed” — investigate; do not assume success.
- Run `RuntimeEnforcementService.mark_stale_pending_reports(older_than_seconds=…)` on a schedule (for example hourly) so abandoned in-flight receipts do not linger as `STARTED` / `PENDING_CLIENT_REPORT`.
- MCP adapter HTTP calls use a fixed request timeout (see `adapters/mcp.py`); a transport timeout must not bypass governance — retry through RaiCentral with the same idempotency key.

## Reproduce / verify

```bash
export DATABASE_URL=postgresql://rai_user:rai_password@127.0.0.1:5434/rai_gateway
export TEST_DATABASE_URL="$DATABASE_URL"
uv run pytest tests/runtime_enforcement/test_runtime_reliability_wp03.py -q
```

## Related

- Enforcement correctness: RAI-WP01
- Authorization performance: RAI-WP02 / `docs/operations/AUTHORIZATION_PERFORMANCE.md`
