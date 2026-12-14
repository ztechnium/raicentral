# Explainable risk scoring (RAI-WP33)

Transparent risk scores with **agent / model / tool / data** attribution and
severity. Powered by Ztechnium.

## Formula

Each risk signal adds points from published severity weights (capped at 100):

| Severity | Points |
|---|---:|
| INFO | 2 |
| LOW | 8 |
| MEDIUM | 18 |
| HIGH | 30 |
| CRITICAL | 45 |

Levels: NONE below 8, LOW at/above 8, MEDIUM at/above 25, HIGH at/above 45,
CRITICAL at/above 70 (or at least 3 high signals, or at least 1 high with
score at/above 45).

Catalog: `GET /v1/risk/scoring/formula`.

## Attribution facets

Signals may carry:

| Facet | Sources |
|---|---|
| `agent` | `signal.agent_id`, `dimensions.agent_name` |
| `model` | `dimensions.model_id` / `model_name`, payload equivalents |
| `tool` | `payload.tool_id` / `tool_name`, dimensions equivalents |
| `data` | `dimensions.data_source_id` / `data_source_name` |

Applying a signal updates AI_SYSTEM / AGENT / … scopes and also **MODEL**,
**TOOL**, and **DATA** scopes when those refs are present.

Structured `score_breakdown` includes:

- `drivers` — human-readable contribution lines
- `contributions` — per-signal points + attribution
- `attribution` — rollups per facet with points, max severity, signal counts

## APIs

| Endpoint | Purpose |
|---|---|
| `GET /v1/risk/scoring/formula` | Weights and level thresholds |
| `GET /v1/risk/attribution` | Top attribution rollup |
| `GET /v1/risk/states/{id}/explanation` | Full transparent explanation |
| `GET /v1/risk/overview` | Includes `scoring_formula` + `top_attribution` |

## Console

Risk overview shows the formula weights and top attribution table.

## Related

- Backend: `src/rai_gateway/risk_intelligence/scoring.py`
- Risk states: `risk_state.py`
