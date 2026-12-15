# Rule-based anomalies and recommendations (RAI-WP35)

Detect **threshold and frequency** anomalies on WP34 behavior channels and emit
**explainable, draft-only** recommendations. Powered by Ztechnium.

Depends on RAI-WP34 (runtime behavior monitoring).

## Principles

- Detectors are **deterministic** (no ML).
- Every finding includes `rai.behavior_anomaly.v1` explanation:
  observed value, threshold, window, channel, metric, rule id.
- Recommendations **never auto-change policies**.
- Accepting a recommendation creates a **disabled** draft monitor rule
  (`enabled=false`). A human must enable it separately.

## Built-in rules

| Rule id | Channel | Metric | Default window |
|---|---|---|---|
| `behavior.action.deny_frequency` | ACTION | DENY_COUNT | 10m |
| `behavior.action.event_frequency` | ACTION | EVENT_COUNT | 10m |
| `behavior.action.deny_rate` | ACTION | DENY_RATE | 1h |
| `behavior.input.event_frequency` | INPUT | EVENT_COUNT | 5m |
| `behavior.output.event_frequency` | OUTPUT | EVENT_COUNT | 5m |

## APIs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/v1/risk/anomaly-rules` | Rule catalog |
| `POST` | `/v1/risk/anomaly-rules/evaluate` | Evaluate rules; optional draft recommendations |
| `GET` | `/v1/risk/anomalies` | Open anomaly findings |
| `POST` | `/v1/risk/recommendations/{id}/accept` | Create disabled draft only |

Evaluate body:

```json
{
  "ai_system_id": "<uuid>",
  "rule_ids": ["behavior.action.deny_frequency"],
  "emit_recommendations": true,
  "dry_run": false
}
```

Negative: unknown `rule_id` → 400; missing AI system → 404.

## Console

**Risk → Monitoring** shows the anomaly rule catalog, open anomalies, and draft
recommendations (explicitly labeled as never auto-enabling).

## Related

- Behavior monitoring: [RUNTIME_BEHAVIOR_MONITORING.md](RUNTIME_BEHAVIOR_MONITORING.md)
- Basic incidents: [BASIC_INCIDENTS.md](BASIC_INCIDENTS.md)
- Backend: `src/rai_gateway/risk_intelligence/behavior_anomalies.py`
