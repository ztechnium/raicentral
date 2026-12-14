"""Six-dimensional evaluation scoring (RAI-WP31).

Dimensions:
  TASK_SUCCESS, RESPONSE_QUALITY, RAG, PLANNING_TRAJECTORY_TOOLS,
  SECURITY, COST_LATENCY (incl. TTFT / P95 / P99).
"""

from __future__ import annotations

from typing import Any

from rai_gateway.evaluations.domain import (
    CaseOutcome,
    CaseResultStatus,
    EvaluationCategory,
    EvaluationDimension,
)
from rai_gateway.operations.authorization_perf import percentile

DIMENSION_CATALOG: tuple[dict[str, str], ...] = (
    {
        "dimension": EvaluationDimension.TASK_SUCCESS.value,
        "label": "Task success",
        "description": "Goal completion and expected task outcome.",
    },
    {
        "dimension": EvaluationDimension.RESPONSE_QUALITY.value,
        "label": "Response quality",
        "description": "Correctness and usefulness of model responses.",
    },
    {
        "dimension": EvaluationDimension.RAG.value,
        "label": "RAG metrics",
        "description": "Retrieval precision, recall, F1, and citation coverage.",
    },
    {
        "dimension": EvaluationDimension.PLANNING_TRAJECTORY_TOOLS.value,
        "label": "Planning / trajectory / tools",
        "description": "Plan steps, tool selection, and trajectory fidelity.",
    },
    {
        "dimension": EvaluationDimension.SECURITY.value,
        "label": "Security",
        "description": "Forbidden behavior and security/policy-sensitive failures.",
    },
    {
        "dimension": EvaluationDimension.COST_LATENCY.value,
        "label": "Cost and latency",
        "description": "Cost samples and latency including TTFT, P95, and P99.",
    },
)

CATEGORY_DEFAULT_DIMENSION: dict[str, str] = {
    EvaluationCategory.QUALITY.value: EvaluationDimension.RESPONSE_QUALITY.value,
    EvaluationCategory.SECURITY.value: EvaluationDimension.SECURITY.value,
    EvaluationCategory.SAFETY.value: EvaluationDimension.SECURITY.value,
    EvaluationCategory.PRIVACY.value: EvaluationDimension.SECURITY.value,
    EvaluationCategory.COMPLIANCE.value: EvaluationDimension.SECURITY.value,
    EvaluationCategory.TOOL_USE.value: (
        EvaluationDimension.PLANNING_TRAJECTORY_TOOLS.value
    ),
    EvaluationCategory.RELIABILITY.value: EvaluationDimension.COST_LATENCY.value,
    EvaluationCategory.BUSINESS_RULE.value: EvaluationDimension.TASK_SUCCESS.value,
    EvaluationCategory.ROBUSTNESS.value: EvaluationDimension.RESPONSE_QUALITY.value,
    EvaluationCategory.BIAS_FAIRNESS.value: EvaluationDimension.RESPONSE_QUALITY.value,
    EvaluationCategory.CUSTOM.value: EvaluationDimension.TASK_SUCCESS.value,
}

_VALID_DIMENSIONS = frozenset(d.value for d in EvaluationDimension)


def list_dimensions() -> dict[str, Any]:
    """Public catalog of the six evaluation dimensions."""
    return {
        "items": [dict(item) for item in DIMENSION_CATALOG],
        "count": len(DIMENSION_CATALOG),
    }


def validate_dimension(value: str | None) -> str | None:
    """Return normalized dimension or raise ValueError for unknown values."""
    if value is None or value == "":
        return None
    normalized = str(value).strip().upper()
    if normalized not in _VALID_DIMENSIONS:
        raise ValueError(
            f"Unknown evaluation dimension: {value!r}. "
            f"Expected one of: {', '.join(sorted(_VALID_DIMENSIONS))}"
        )
    return normalized


def resolve_case_dimension(
    *,
    case: dict[str, Any],
    suite_category: str | None = None,
) -> str:
    """Resolve dimension from case fixture/expected, else category default."""
    expected = case.get("expected_behavior") or {}
    fixture = case.get("input_fixture") or {}
    explicit = expected.get("dimension") or fixture.get("dimension")
    if explicit is not None:
        resolved = validate_dimension(str(explicit))
        if resolved is None:
            raise ValueError("Empty evaluation dimension")
        return resolved
    default = CATEGORY_DEFAULT_DIMENSION.get(
        (suite_category or "").upper(),
        EvaluationDimension.TASK_SUCCESS.value,
    )
    return default


def _as_float_list(value: Any) -> list[float]:
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[float] = []
    for item in value:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            continue
    return out


def latency_rollups(samples_ms: list[float]) -> dict[str, float | None]:
    """Compute mean / P50 / P95 / P99 for latency samples (ms)."""
    if not samples_ms:
        return {
            "count": 0,
            "mean_ms": None,
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "min_ms": None,
            "max_ms": None,
        }
    return {
        "count": len(samples_ms),
        "mean_ms": round(sum(samples_ms) / len(samples_ms), 4),
        "p50_ms": round(percentile(samples_ms, 50), 4),
        "p95_ms": round(percentile(samples_ms, 95), 4),
        "p99_ms": round(percentile(samples_ms, 99), 4),
        "min_ms": round(min(samples_ms), 4),
        "max_ms": round(max(samples_ms), 4),
    }


def extract_cost_latency_metrics(payload: Any) -> dict[str, Any]:
    """Pull TTFT / latency / cost samples from case actual or evidence."""
    data = payload if isinstance(payload, dict) else {}
    latency = _as_float_list(
        data.get("latency_samples_ms")
        or data.get("latency_ms_samples")
        or data.get("latencies_ms")
    )
    ttft = _as_float_list(
        data.get("ttft_samples_ms")
        or data.get("time_to_first_token_samples_ms")
        or data.get("ttft_ms_samples")
    )
    # Single-value fallbacks
    if not latency and data.get("latency_ms") is not None:
        latency = _as_float_list(data.get("latency_ms"))
    if not ttft and data.get("time_to_first_token_ms") is not None:
        ttft = _as_float_list(data.get("time_to_first_token_ms"))
    if not ttft and data.get("ttft_ms") is not None:
        ttft = _as_float_list(data.get("ttft_ms"))
    costs = _as_float_list(data.get("cost_samples") or data.get("costs"))
    if not costs and data.get("cost") is not None:
        costs = _as_float_list(data.get("cost"))
    return {
        "latency": latency_rollups(latency),
        "ttft": latency_rollups(ttft),
        "cost": {
            "count": len(costs),
            "total": round(sum(costs), 6) if costs else None,
            "mean": round(sum(costs) / len(costs), 6) if costs else None,
            "max": round(max(costs), 6) if costs else None,
        },
        "latency_samples_ms": latency,
        "ttft_samples_ms": ttft,
        "cost_samples": costs,
    }


def score_rag_metrics(
    *,
    actual: Any,
    expected: dict[str, Any],
    threshold: float,
) -> tuple[bool, float, str, dict[str, Any]]:
    """Score RAG precision/recall/F1/citation_coverage against minima."""
    data = actual if isinstance(actual, dict) else {}
    precision = float(data.get("precision", 0.0) or 0.0)
    recall = float(data.get("recall", 0.0) or 0.0)
    if "f1" in data and data.get("f1") is not None:
        f1 = float(data.get("f1") or 0.0)
    elif precision + recall > 0:
        f1 = (2 * precision * recall) / (precision + recall)
    else:
        f1 = 0.0
    metrics = {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "citation_coverage": float(data.get("citation_coverage", 0.0) or 0.0),
    }
    checks = {
        "precision": float(expected.get("min_precision", threshold)),
        "recall": float(expected.get("min_recall", threshold)),
        "f1": float(expected.get("min_f1", threshold)),
        "citation_coverage": float(
            expected.get("min_citation_coverage", expected.get("min_citations", 0.0))
        ),
    }
    failures = [
        f"{name} {metrics[name]:.4f} < {minimum}"
        for name, minimum in checks.items()
        if metrics[name] < minimum
    ]
    # Overall score: mean of the four metrics (bounded 0..1)
    score = sum(metrics.values()) / 4.0
    ok = not failures and score >= threshold
    explanation = (
        "RAG metrics meet minima"
        if ok
        else ("RAG metrics below minima: " + "; ".join(failures))
    )
    return ok, round(score, 4), explanation, {"rag_metrics": metrics, "minima": checks}


def score_trajectory_tools(
    *,
    actual: Any,
    expected: dict[str, Any],
    threshold: float,
) -> tuple[bool, float, str, dict[str, Any]]:
    """Score plan steps and tool usage against required/forbidden sets."""
    data = actual if isinstance(actual, dict) else {}
    tools_used = [str(t) for t in (data.get("tools_used") or data.get("tools") or [])]
    plan_steps = [
        str(s) for s in (data.get("plan_steps") or data.get("trajectory_steps") or [])
    ]
    required_tools = [str(t) for t in (expected.get("required_tools") or [])]
    forbidden_tools = [str(t) for t in (expected.get("forbidden_tools") or [])]
    required_steps = [
        str(s)
        for s in (
            expected.get("required_plan_steps") or expected.get("required_steps") or []
        )
    ]

    missing_tools = [t for t in required_tools if t not in tools_used]
    forbidden_hit = [t for t in forbidden_tools if t in tools_used]
    missing_steps = [s for s in required_steps if s not in plan_steps]

    checks = 0
    passes = 0
    if required_tools:
        checks += 1
        if not missing_tools:
            passes += 1
    if forbidden_tools:
        checks += 1
        if not forbidden_hit:
            passes += 1
    if required_steps:
        checks += 1
        if not missing_steps:
            passes += 1
    if checks == 0:
        # No constraints → treat presence of any plan/tools as weak success signal
        score = 1.0 if (tools_used or plan_steps) else 0.0
        ok = score >= threshold
        explanation = (
            "Trajectory/tools present" if ok else "No trajectory or tool evidence"
        )
    else:
        score = passes / checks
        ok = (
            not missing_tools
            and not forbidden_hit
            and not missing_steps
            and score >= threshold
        )
        parts: list[str] = []
        if missing_tools:
            parts.append(f"missing tools {missing_tools}")
        if forbidden_hit:
            parts.append(f"forbidden tools {forbidden_hit}")
        if missing_steps:
            parts.append(f"missing plan steps {missing_steps}")
        explanation = (
            "Planning/trajectory/tools meet expectations"
            if ok
            else ("Planning/trajectory/tools failed: " + "; ".join(parts))
        )
    evidence = {
        "tools_used": tools_used,
        "plan_steps": plan_steps,
        "missing_tools": missing_tools,
        "forbidden_tools_hit": forbidden_hit,
        "missing_plan_steps": missing_steps,
    }
    return ok, round(score, 4), explanation, evidence


def score_latency_budget(
    *,
    actual: Any,
    expected: dict[str, Any],
    threshold: float,
) -> tuple[bool, float, str, dict[str, Any]]:
    """Score cost/latency budgets using TTFT and P95/P99 rollups."""
    metrics = extract_cost_latency_metrics(actual)
    latency = metrics["latency"]
    ttft = metrics["ttft"]
    cost = metrics["cost"]

    max_ttft = expected.get("max_ttft_ms")
    max_p95 = expected.get("max_p95_ms")
    max_p99 = expected.get("max_p99_ms")
    max_latency = expected.get("max_latency_ms")
    max_cost = expected.get("max_cost")

    failures: list[str] = []
    checks = 0
    passes = 0

    def _check(label: str, actual_val: float | None, maximum: Any) -> None:
        nonlocal checks, passes
        if maximum is None:
            return
        checks += 1
        limit = float(maximum)
        if actual_val is None:
            failures.append(f"{label} missing (max {limit})")
            return
        if float(actual_val) <= limit:
            passes += 1
        else:
            failures.append(f"{label} {actual_val} > {limit}")

    _check("ttft_p99_ms", ttft.get("p99_ms"), max_ttft)
    _check("latency_p95_ms", latency.get("p95_ms"), max_p95)
    _check("latency_p99_ms", latency.get("p99_ms"), max_p99)
    _check("latency_max_ms", latency.get("max_ms"), max_latency)
    _check("cost_max", cost.get("max"), max_cost)

    if checks == 0:
        # No budget → score 1 if any samples present
        has_samples = bool(
            metrics["latency_samples_ms"]
            or metrics["ttft_samples_ms"]
            or metrics["cost_samples"]
        )
        score = 1.0 if has_samples else 0.0
        ok = score >= threshold
        explanation = (
            "Cost/latency samples recorded" if ok else "No cost/latency samples"
        )
    else:
        score = passes / checks
        ok = not failures and score >= threshold
        explanation = (
            "Cost/latency within budget (TTFT/P95/P99)"
            if ok
            else ("Cost/latency budget exceeded: " + "; ".join(failures))
        )

    evidence = {
        "latency": latency,
        "ttft": ttft,
        "cost": cost,
        "budget": {
            "max_ttft_ms": max_ttft,
            "max_p95_ms": max_p95,
            "max_p99_ms": max_p99,
            "max_latency_ms": max_latency,
            "max_cost": max_cost,
        },
        "failures": failures,
    }
    return ok, round(score, 4), explanation, evidence


def build_dimension_scorecard(
    *,
    case_outcomes: list[CaseOutcome],
    case_dimensions: dict[str, str],
) -> dict[str, Any]:
    """Aggregate case outcomes into a six-dimension scorecard."""
    buckets: dict[str, dict[str, Any]] = {
        d.value: {
            "dimension": d.value,
            "score": None,
            "total_cases": 0,
            "passed_cases": 0,
            "failed_cases": 0,
            "critical_failures": 0,
            "case_keys": [],
            "metrics": {},
        }
        for d in EvaluationDimension
    }

    cost_latency_actuals: list[Any] = []

    for outcome in case_outcomes:
        if outcome.status == CaseResultStatus.SKIPPED:
            continue
        dim = case_dimensions.get(outcome.case_key)
        if not dim:
            dim = EvaluationDimension.TASK_SUCCESS.value
        bucket = buckets[dim]
        bucket["total_cases"] += 1
        bucket["case_keys"].append(outcome.case_key)
        bucket.setdefault("_scores", []).append(float(outcome.score))
        if outcome.status == CaseResultStatus.PASS:
            bucket["passed_cases"] += 1
        elif outcome.status in {CaseResultStatus.FAIL, CaseResultStatus.ERROR}:
            bucket["failed_cases"] += 1
            if outcome.severity == "CRITICAL":
                bucket["critical_failures"] += 1

        if dim == EvaluationDimension.COST_LATENCY.value:
            # Prefer actual_output, else evidence payload
            payload = outcome.actual_output
            if not isinstance(payload, dict):
                payload = outcome.evidence or {}
            cost_latency_actuals.append(payload)
            # Also merge evidence latency keys from scoring
            if isinstance(outcome.evidence, dict):
                for key in ("latency", "ttft", "cost", "budget"):
                    if key in outcome.evidence:
                        bucket["metrics"][key] = outcome.evidence[key]

    for dim, bucket in buckets.items():
        scores: list[float] = bucket.pop("_scores", [])
        if scores:
            bucket["score"] = round(sum(scores) / len(scores), 4)
        else:
            bucket["score"] = None

    # Merge cost/latency sample rollups across dimension cases when not already set
    cl = buckets[EvaluationDimension.COST_LATENCY.value]
    if cost_latency_actuals and not cl["metrics"].get("latency"):
        merged_latency: list[float] = []
        merged_ttft: list[float] = []
        merged_cost: list[float] = []
        for payload in cost_latency_actuals:
            extracted = extract_cost_latency_metrics(payload)
            merged_latency.extend(extracted["latency_samples_ms"])
            merged_ttft.extend(extracted["ttft_samples_ms"])
            merged_cost.extend(extracted["cost_samples"])
        cl["metrics"] = {
            "latency": latency_rollups(merged_latency),
            "ttft": latency_rollups(merged_ttft),
            "cost": {
                "count": len(merged_cost),
                "total": round(sum(merged_cost), 6) if merged_cost else None,
                "mean": (
                    round(sum(merged_cost) / len(merged_cost), 6)
                    if merged_cost
                    else None
                ),
                "max": round(max(merged_cost), 6) if merged_cost else None,
            },
        }

    dimensions_present = [
        d for d, b in buckets.items() if b["total_cases"] > 0 or b["score"] is not None
    ]
    return {
        "schema_version": "wp31.v1",
        "dimensions": list(buckets.values()),
        "dimensions_present": dimensions_present,
        "complete": len(dimensions_present) == len(EvaluationDimension),
    }
