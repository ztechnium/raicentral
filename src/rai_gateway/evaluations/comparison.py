"""Version-to-version deployment gate comparison / regression (RAI-WP32)."""

from __future__ import annotations

from typing import Any


def _suite_key(run: dict[str, Any]) -> str:
    return str(run.get("requirement_id") or run.get("suite_id") or run.get("id") or "")


def _dimension_map(run: dict[str, Any]) -> dict[str, float]:
    card = run.get("dimension_scores")
    if not isinstance(card, dict):
        return {}
    dims = card.get("dimensions")
    if not isinstance(dims, list):
        return {}
    out: dict[str, float] = {}
    for row in dims:
        if not isinstance(row, dict):
            continue
        name = row.get("dimension")
        score = row.get("score")
        if name is None or score is None:
            continue
        try:
            out[str(name)] = float(score)
        except (TypeError, ValueError):
            continue
    return out


def compare_gate_evidence(
    *,
    baseline: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    score_tolerance: float = 0.0,
) -> dict[str, Any]:
    """Compare two version-bound evidence packages for regression.

    A regression is detected when:
    - baseline passed (PASS / PASS_WITH_CONDITIONS) and candidate failed /
      requires waiver, or
    - any shared suite score drops by more than ``score_tolerance``, or
    - any shared evaluation dimension score drops by more than ``score_tolerance``.
    """
    baseline = baseline or {}
    candidate = candidate or {}
    baseline_decision = baseline.get("decision")
    candidate_decision = candidate.get("decision")
    passing = {"PASS", "PASS_WITH_CONDITIONS"}

    decision_regression = bool(
        baseline_decision in passing and candidate_decision not in passing
    )

    baseline_runs = {
        _suite_key(r): r for r in (baseline.get("runs") or []) if _suite_key(r)
    }
    candidate_runs = {
        _suite_key(r): r for r in (candidate.get("runs") or []) if _suite_key(r)
    }
    shared = sorted(set(baseline_runs) & set(candidate_runs))

    suite_deltas: list[dict[str, Any]] = []
    suite_regressions: list[dict[str, Any]] = []
    for key in shared:
        b = baseline_runs[key]
        c = candidate_runs[key]
        try:
            b_score = float(b.get("score") if b.get("score") is not None else 0.0)
            c_score = float(c.get("score") if c.get("score") is not None else 0.0)
        except (TypeError, ValueError):
            b_score, c_score = 0.0, 0.0
        delta = c_score - b_score
        row = {
            "key": key,
            "baseline_score": b_score,
            "candidate_score": c_score,
            "delta": delta,
            "baseline_status": b.get("status"),
            "candidate_status": c.get("status"),
        }
        suite_deltas.append(row)
        if delta < -abs(score_tolerance):
            suite_regressions.append(row)

    dimension_deltas: list[dict[str, Any]] = []
    dimension_regressions: list[dict[str, Any]] = []
    # Aggregate dimensions across runs (mean of present scores per dimension)
    b_dims: dict[str, list[float]] = {}
    c_dims: dict[str, list[float]] = {}
    for r in baseline.get("runs") or []:
        for dim, score in _dimension_map(r).items():
            b_dims.setdefault(dim, []).append(score)
    for r in candidate.get("runs") or []:
        for dim, score in _dimension_map(r).items():
            c_dims.setdefault(dim, []).append(score)
    for dim in sorted(set(b_dims) & set(c_dims)):
        b_avg = sum(b_dims[dim]) / len(b_dims[dim])
        c_avg = sum(c_dims[dim]) / len(c_dims[dim])
        delta = c_avg - b_avg
        row = {
            "dimension": dim,
            "baseline_score": b_avg,
            "candidate_score": c_avg,
            "delta": delta,
        }
        dimension_deltas.append(row)
        if delta < -abs(score_tolerance):
            dimension_regressions.append(row)

    regression_detected = bool(
        decision_regression or suite_regressions or dimension_regressions
    )
    return {
        "schema": "rai.gate_comparison.v1",
        "baseline_version_id": baseline.get("agent_version_id"),
        "candidate_version_id": candidate.get("agent_version_id"),
        "baseline_decision": baseline_decision,
        "candidate_decision": candidate_decision,
        "baseline_config_digest": baseline.get("config_digest"),
        "candidate_config_digest": candidate.get("config_digest"),
        "decision_regression": decision_regression,
        "suite_deltas": suite_deltas,
        "suite_regressions": suite_regressions,
        "dimension_deltas": dimension_deltas,
        "dimension_regressions": dimension_regressions,
        "regression_detected": regression_detected,
        "comparable": bool(baseline and candidate),
    }
