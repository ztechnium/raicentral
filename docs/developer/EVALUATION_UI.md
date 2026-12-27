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

### External scanner

An `EXTERNAL_SCANNER` suite sends each case to your scanner. `runner_config`:

| Key | Meaning |
|---|---|
| `endpoint_url` | Where to POST. Required. |
| `allowed_hosts` | Hosts the runner may call. |
| `fail_on_severity` | `INFO`, `LOW`, `MEDIUM` (default), `HIGH` or `CRITICAL`. |
| `scanner_config` | Passed to the scanner unchanged. |
| `headers`, `timeout_seconds` | Request headers; time limit, default 120. |

The request has `case_key`, `input`, `agent_version_id`, `agent_config_digest` and
`scanner_config`. The scanner answers
`{"findings": [{"id": "...", "title": "...", "severity": "HIGH"}]}`. A finding at or
above `fail_on_severity`, or with an unknown severity, fails the case. A reply without a
`findings` list is an error, never a pass. RAI does not include a scanner.

`CUSTOM_RUNNER` is a reserved name with no runner, so new suites cannot use it.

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
