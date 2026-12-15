# Runtime behavior monitoring (RAI-WP34)

Monitor **inputs**, **outputs**, and **actions** from evidence events, link
**findings**, and chart **risk trends**. Powered by Ztechnium.

Depends on RAI-WP28 (trajectories/evidence) and RAI-WP33 (explainable scoring).

## Behavior channels

| Channel | Examples |
|---|---|
| `INPUT` | `PROMPT_OBSERVED`, `MODEL_REQUEST_OBSERVED`, data intake |
| `OUTPUT` | `MODEL_RESPONSE_OBSERVED`, `AGENT_OUTPUT_OBSERVED`, tool results |
| `ACTION` | Tool attempts, `ACTION_ALLOWED` / `ACTION_DENIED`, approvals |

Unmapped event types (for example `SESSION_STARTED`) are not monitored.

## APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/risk/behavior/channels` | Channel catalog |
| `GET` | `/v1/risk/behavior/observations` | Recent channel observations (+ findings) |
| `GET` | `/v1/risk/behavior/trends` | Bucketed trends (`window`, `bucket` presets) |

Trend totals include inputs/outputs/actions, findings (incl. high/critical),
signals, and denies.

Negative: unknown `channel` → 400; `bucket` > `window` → 400.

## Console

**Risk → Monitoring** (`/risk/monitoring`) shows:

- 24h channel totals
- Channel catalog
- Recent observations
- Active MARK_AND_MONITOR scopes

## Related

- Trajectory observability: [TRAJECTORY_OBSERVABILITY.md](TRAJECTORY_OBSERVABILITY.md)
- Explainable scoring: [EXPLAINABLE_RISK_SCORING.md](EXPLAINABLE_RISK_SCORING.md)
- Rule-based anomalies: [RULE_BASED_ANOMALIES.md](RULE_BASED_ANOMALIES.md)
- Backend: `src/rai_gateway/risk_intelligence/behavior_monitoring.py`
