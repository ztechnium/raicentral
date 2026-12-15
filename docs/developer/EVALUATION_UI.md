# Evaluation UI and datasets (RAI-WP30)

Console surfaces for the Community Edition evaluation engine (suites, dataset
cases, runs, human review, and live runners). Powered by Ztechnium.

## Routes

| Path | Purpose |
|---|---|
| `/risk/evaluations` | Suite list, create draft, supported runners |
| `/risk/evaluations/suites/{id}` | Suite detail, dataset cases, publish, human decisions |
| `/risk/evaluations/runs` | Run history |
| `/risk/evaluations/runs/{id}` | Case-level results and evidence |

Nav: **Risk → Evaluations**.

## Datasets

Each **evaluation case** is a dataset fixture (`input_fixture` +
`expected_behavior`). Draft suites accept new cases; **published suite versions
are immutable**. To revise a dataset, create a new suite with the same
`suite_key` (version increments).

## Human review

For `runner_type=HUMAN_REVIEW`, operators record decisions on draft cases:

```http
POST /v1/evaluation-suites/{suite_id}/cases/{case_id}/human-decision
{"passed": true, "explanation": "optional"}
```

Negative: published suites return conflict (immutable).

Decisions are stored on `input_fixture.human_decision` and consumed by
`HumanReviewRunner`.

## Live runners

`GET /v1/evaluation-runners` lists runner types. Live assurance runners include
`AGENT`, `TOOL_SANDBOX`, `MODEL_JUDGE`, `HUMAN_REVIEW`, and `EXTERNAL_SCANNER`.
Deterministic fixture runners are suitable for non-production categories;
production gates for safety/security categories require live runners (existing
WP7 gate rules).

## Six-dimension scorecard

Run detail surfaces `dimension_scores` when present (RAI-WP31). See
[EVALUATION_DIMENSIONS.md](EVALUATION_DIMENSIONS.md).

## Deployment gates

Risk → **Deployment Gates** (`/risk/gates`) covers version-bound gate
decisions, waivers, comparison, and re-evaluation after material changes
(RAI-WP32). See [DEPLOYMENT_GATES.md](DEPLOYMENT_GATES.md).

## Related

- Backend: `src/rai_gateway/evaluations/`
- Deployment gates: [DEPLOYMENT_GATES.md](DEPLOYMENT_GATES.md)
