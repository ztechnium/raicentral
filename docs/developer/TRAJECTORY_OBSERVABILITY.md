# Trajectory and session observability (RAI-WP28)

**Status:** Core  
**Depends on:** RAI-WP11 (tamper-evident audit), WP5 evidence trajectories

Operators can correlate runtime sessions with OpenTelemetry traces, search audit evidence by those keys, apply secret redaction, and export trajectories safely.

## Correlation keys

| Key | Source |
|---|---|
| `session_key` | Deterministic trajectory session key (`evidence.correlation.build_session_key`) |
| `client_session_id` | Client/SDK external session / turn id |
| `correlation_id` | Runtime enforcement / ACS correlation |
| `otel_trace_id` | OpenTelemetry trace id recorded on evidence events / receipts |
| `trajectory_id` | Direct trajectory UUID |

### Resolve API

`GET /v1/observability/sessions/resolve`

Requires at least one key. Returns matching trajectories with `matched_by` and discovered `otel_trace_ids`. Empty key set → **400**.

## OpenTelemetry

- When `otel_endpoint` is configured, FastAPI/SQLAlchemy instrumentation runs (`core/observability.py`).
- `annotate_session_span(...)` sets `rai.trajectory_id`, `rai.session_key`, `rai.correlation_id`, etc. on the current recording span (no-op when OTEL is off).
- `current_otel_trace_id()` returns the active 32-hex trace id when available.

## Search

- `GET /v1/observability/search` — audit search with `otel_trace_id` / `correlation_id` filters
- `GET /v1/runtime-audit/search?trace_id=...` — same `trace_id` filter on the existing Audit Explorer
- `GET /v1/trajectories?session_key=&correlation_id=&client_session_id=&otel_trace_id=`

`content_search` still requires `evidence:content:read` (negative path: 403).

## Redaction and exports

`POST /v1/observability/trajectories/{id}/export`

1. Always runs `redact_secrets` over the export payload
2. Strips content bodies unless the caller has `evidence:content:export`
3. Emits schema `wp28.observability.v1` with a `redaction` block and `export_digest`

`redaction_mode=METADATA_ONLY` forces content strip even if content export is permitted.

Legacy `POST /v1/trajectories/{id}/export` remains for WP5 clients.

## Permissions

| Action | Permission |
|---|---|
| Resolve / search | `evidence:read` |
| Content text search | `evidence:content:read` |
| Export metadata | `evidence:export` |
| Export content bodies | `evidence:content:export` |

## Related

- Prompt capture version attribution (RAI-WP29) — see [PROMPT_CAPTURE.md](./PROMPT_CAPTURE.md)

## Non-goals

- Premium SIEM connectors (RAI-WP42)
