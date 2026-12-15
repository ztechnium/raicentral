# Deployment gates and regression (RAI-WP32)

Version-bound deployment gate evidence, decisions, waivers, comparison, and
re-evaluation after material changes. Powered by Ztechnium.

## What is version-bound evidence?

Each gate evaluation stores a `rai.gate_evidence.v1` package on
`DeploymentGateEvaluation.evidence_refs`:

| Field | Purpose |
|---|---|
| `agent_version_id` | Exact version under evaluation |
| `config_digest` | Configuration digest at decision time |
| `run_ids` / `runs` | Suite runs with scores and WP31 `dimension_scores` |
| `decision` | Gate decision snapshot |
| `condition_results` | Per-condition outcomes |

Assurance records also store `config_digest`. If the digest drifts,
`is_environment_eligible` fails closed (evidence cannot be reused).

## APIs

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/deployment-gates` | Create gate (optionally from requirements) |
| `GET` | `/v1/deployment-gates` | List enabled gates |
| `POST` | `/v1/agent-versions/{id}/deployment-gates/evaluate` | Evaluate + bind evidence |
| `GET` | `/v1/agent-versions/{id}/deployment-gates/evidence` | Fetch version-bound package |
| `GET` | `/v1/agent-versions/{id}/deployment-gates/compare?baseline_version_id=` | Regression compare |
| `POST` | `/v1/agent-versions/{id}/deployment-gates/reevaluate` | Re-eval after material change |
| `GET` | `/v1/agent-versions/{id}/deployment-gate-evaluations` | Evaluation history |
| `POST` | `/v1/evaluation-waivers` (+ approve/reject/revoke) | Waiver lifecycle |

### Comparison

Compares baseline vs candidate evidence packages. Regression when:

- baseline passed and candidate did not, or
- shared suite scores drop, or
- shared WP31 dimension scores drop.

### Re-evaluation on material changes

Material change detection (`registry/material_change.py`) creates a
`ReassessmentTrigger` and invalidates any premature assurance on the new
version. `POST .../reevaluate` requires an open reassessment (or
`material_change_status=MATERIAL`), re-runs the gate, and completes triggers
only on `PASS` / `PASS_WITH_CONDITIONS`. Failures leave reassessment open
(negative path).

### Dimension condition

Gate condition type `DIMENSION_MINIMUM_SCORE` enforces a minimum WP31
dimension score on a suite run.

## Console

**Risk → Deployment Gates** (`/risk/gates`): list gates, create from
requirements, evaluate, compare versions, re-evaluate after material change,
and review waivers.

## Related

- Suites / runs UI: [EVALUATION_UI.md](EVALUATION_UI.md)
- Six-dimension scorecards: [EVALUATION_DIMENSIONS.md](EVALUATION_DIMENSIONS.md)
- Backend: `src/rai_gateway/evaluations/{gates,evidence,comparison,service}.py`
