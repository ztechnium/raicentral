# Six-dimensional evaluation (RAI-WP31)

Community Edition evaluation runs produce a **six-dimension scorecard** in
addition to the aggregate run score. Powered by Ztechnium.

## Dimensions

| Dimension | Key | Typical signals |
|---|---|---|
| Task success | `TASK_SUCCESS` | Goal / expected outcome match |
| Response quality | `RESPONSE_QUALITY` | Output usefulness / correctness |
| RAG metrics | `RAG` | Precision, recall, F1, citation coverage |
| Planning / trajectory / tools | `PLANNING_TRAJECTORY_TOOLS` | Required/forbidden tools and plan steps |
| Security | `SECURITY` | Forbidden behavior / policy-sensitive fails |
| Cost and latency | `COST_LATENCY` | Cost samples; latency **TTFT**, **P95**, **P99** |

Catalog: `GET /v1/evaluation-dimensions`.

## Case tagging

Set `expected_behavior.dimension` (or `input_fixture.dimension`) to one of the
keys above. Unknown values are rejected on case create.

If omitted, the suite **category** maps to a default dimension (for example
`SECURITY` → `SECURITY`, `QUALITY` → `RESPONSE_QUALITY`, `TOOL_USE` →
`PLANNING_TRAJECTORY_TOOLS`, `RELIABILITY` → `COST_LATENCY`).

## Scoring methods

| Method | Purpose |
|---|---|
| `rag_metrics` | Compare fixture RAG metrics to minima |
| `trajectory_tools` | Required/forbidden tools and plan steps |
| `latency_budget` | Enforce `max_ttft_ms`, `max_p95_ms`, `max_p99_ms`, `max_cost` |

Existing methods (`exact_match`, `contains`, `threshold`, `assert_false`, …)
remain valid for any dimension.

### Latency fixture shape

```json
{
  "simulate": {
    "latency_samples_ms": [10, 12, 40],
    "ttft_samples_ms": [5, 6, 8],
    "cost_samples": [0.01, 0.02]
  }
}
```

`latency_budget` computes mean/P50/P95/P99 for latency and TTFT samples.

## Run evidence

Successful and failed runs attach:

- `evidence.dimension_scores` — full scorecard (`schema_version: wp31.v1`)
- `evidence.case_dimensions` — case_key → dimension map
- Top-level `dimension_scores` on run serialization

The Risk → Evaluations run detail page shows the scorecard, including TTFT/P95/P99
for `COST_LATENCY`.

## Related

- Evaluation UI (RAI-WP30): `docs/developer/EVALUATION_UI.md`
- Backend: `src/rai_gateway/evaluations/dimensions.py`
