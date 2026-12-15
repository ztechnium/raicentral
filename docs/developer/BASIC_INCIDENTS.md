# Basic incidents (RAI-WP36)

Open, triage, assign, remediate, and resolve AI incidents with append-only
**audit history**. Powered by Ztechnium.

Depends on RAI-WP34 (runtime behavior monitoring) for operational context.
Builds on the WP8 incident data model — no schema migration required.

## Lifecycle

```text
OPEN → TRIAGED → (CONTAINED | INVESTIGATING) → REMEDIATING → RESOLVED → CLOSED
```

Named operator verbs (RAI-WP36):

| Verb | Effect |
|---|---|
| Open | `POST /v1/incidents` |
| Triage | `POST /v1/incidents/{id}/triage` (optional assign) |
| Assign | `POST /v1/incidents/{id}/assign` |
| Remediate | `POST /v1/incidents/{id}/remediate` (+ optional corrective action) |
| Resolve | `POST /v1/incidents/{id}/resolve` |
| History | `GET /v1/incidents/{id}/history` |

Existing `transition` / `contain` / corrective-action APIs remain available.

## Audit history

`GET /v1/incidents/{id}/history` returns `rai.incident_history.v1` with ordered
transition events (actor, reason, metadata). Assignments that do not change
status are still recorded.

Negative: unknown incident → 404; resolve from `OPEN` → 409; empty manager on
assign → 409.

## Console

**Risk → Incidents** (`/risk/incidents`) lists incidents, supports triage /
remediate / resolve actions, and shows audit history for the selection.

## Related

- Behavior monitoring: [RUNTIME_BEHAVIOR_MONITORING.md](RUNTIME_BEHAVIOR_MONITORING.md)
- Rule-based anomalies: [RULE_BASED_ANOMALIES.md](RULE_BASED_ANOMALIES.md)
- Backend: `src/rai_gateway/governance/service.py`
