"""Explainable risk scoring and attribution (RAI-WP33).

Transparent severity weights, level thresholds, and agent/model/tool/data
attribution for risk states.
"""

from __future__ import annotations

from typing import Any

from rai_gateway.risk_intelligence.domain import (
    SEVERITY_RANK,
    RiskLevel,
    RiskScopeType,
    RiskSeverity,
)

SCHEMA_VERSION = "wp33.v1"

# Published severity → points contribution (capped cumulative score 0..100).
SEVERITY_WEIGHTS: dict[str, int] = {
    RiskSeverity.INFO.value: 2,
    RiskSeverity.LOW.value: 8,
    RiskSeverity.MEDIUM.value: 18,
    RiskSeverity.HIGH.value: 30,
    RiskSeverity.CRITICAL.value: 45,
}

# Level thresholds documented for operators (must match level_from_score).
LEVEL_THRESHOLDS: dict[str, dict[str, Any]] = {
    RiskLevel.NONE.value: {"max_score": 7, "max_high_count": 0},
    RiskLevel.LOW.value: {"min_score": 8, "max_score": 24},
    RiskLevel.MEDIUM.value: {"min_score": 25, "max_score": 44},
    RiskLevel.HIGH.value: {"min_score": 45, "max_score": 69},
    RiskLevel.CRITICAL.value: {
        "min_score": 70,
        "or_high_count": 3,
        "or_high_and_score": {"high_count": 1, "min_score": 45},
    },
}

ATTRIBUTION_FACETS = frozenset({"agent", "model", "tool", "data"})


def scoring_formula() -> dict[str, Any]:
    """Public transparent scoring formula catalog."""
    return {
        "schema_version": SCHEMA_VERSION,
        "score_cap": 100,
        "severity_weights": dict(SEVERITY_WEIGHTS),
        "level_thresholds": dict(LEVEL_THRESHOLDS),
        "attribution_facets": sorted(ATTRIBUTION_FACETS),
        "notes": [
            "Each signal adds severity_weights[severity] to cumulative_score (capped at 100).",
            "Level CRITICAL also triggers when high_severity_count>=3 or "
            "(high_severity_count>=1 and score>=45).",
            "Attribution facets are agent, model, tool, and data; each contribution "
            "records severity and points for that signal.",
        ],
    }


def points_for_severity(severity: str | None) -> int:
    if not severity:
        return 5
    return int(SEVERITY_WEIGHTS.get(str(severity).upper(), 5))


def level_from_score(score: int, high_count: int) -> str:
    """Map cumulative score + high-severity count to RiskLevel."""
    if high_count >= 1 and score >= 45:
        return RiskLevel.CRITICAL.value
    if score >= 70 or high_count >= 3:
        return RiskLevel.CRITICAL.value
    if score >= 45:
        return RiskLevel.HIGH.value
    if score >= 25:
        return RiskLevel.MEDIUM.value
    if score >= 8:
        return RiskLevel.LOW.value
    return RiskLevel.NONE.value


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def extract_attribution(signal: Any) -> dict[str, dict[str, str]]:
    """Extract agent/model/tool/data attribution keys from a signal-like object.

    Returns mapping facet → {id?, label?} (only facets with at least one field).
    """
    dims = getattr(signal, "dimensions", None) or {}
    payload = getattr(signal, "payload", None) or {}
    if not isinstance(dims, dict):
        dims = {}
    if not isinstance(payload, dict):
        payload = {}

    agent_id = _as_str(getattr(signal, "agent_id", None) or dims.get("agent_id"))
    agent_label = _as_str(
        dims.get("agent_name") or dims.get("agent_key") or payload.get("agent_name")
    )

    model_id = _as_str(
        dims.get("model_id")
        or dims.get("model_resource_id")
        or payload.get("model_id")
        or payload.get("model_resource_id")
    )
    model_label = _as_str(
        dims.get("model")
        or dims.get("model_name")
        or payload.get("model")
        or payload.get("model_name")
    )

    tool_id = _as_str(dims.get("tool_id") or payload.get("tool_id"))
    tool_label = _as_str(
        dims.get("tool_name") or payload.get("tool_name") or dims.get("tool")
    )

    data_id = _as_str(
        dims.get("data_source_id")
        or dims.get("data_id")
        or payload.get("data_source_id")
        or payload.get("data_id")
    )
    data_label = _as_str(
        dims.get("data_source")
        or dims.get("data_source_name")
        or payload.get("data_source")
        or payload.get("data_source_name")
    )

    out: dict[str, dict[str, str]] = {}
    if agent_id or agent_label:
        entry: dict[str, str] = {}
        if agent_id:
            entry["id"] = agent_id
        if agent_label:
            entry["label"] = agent_label
        out["agent"] = entry
    if model_id or model_label:
        entry = {}
        if model_id:
            entry["id"] = model_id
        if model_label:
            entry["label"] = model_label
        out["model"] = entry
    if tool_id or tool_label:
        entry = {}
        if tool_id:
            entry["id"] = tool_id
        if tool_label:
            entry["label"] = tool_label
        out["tool"] = entry
    if data_id or data_label:
        entry = {}
        if data_id:
            entry["id"] = data_id
        if data_label:
            entry["label"] = data_label
        out["data"] = entry
    return out


def attribution_scope_pairs(
    attribution: dict[str, dict[str, str]],
) -> list[tuple[str, str]]:
    """Map attribution facets to risk state scopes (MODEL/TOOL/DATA).

    Agent scopes are already handled via signal.agent_id in apply_signal.
    """
    scopes: list[tuple[str, str]] = []
    model = attribution.get("model") or {}
    tool = attribution.get("tool") or {}
    data = attribution.get("data") or {}
    if model.get("id"):
        scopes.append((RiskScopeType.MODEL.value, model["id"]))
    elif model.get("label"):
        scopes.append((RiskScopeType.MODEL.value, f"name:{model['label']}"))
    if tool.get("id"):
        scopes.append((RiskScopeType.TOOL.value, tool["id"]))
    elif tool.get("label"):
        scopes.append((RiskScopeType.TOOL.value, f"name:{tool['label']}"))
    if data.get("id"):
        scopes.append((RiskScopeType.DATA.value, data["id"]))
    elif data.get("label"):
        scopes.append((RiskScopeType.DATA.value, f"name:{data['label']}"))
    return scopes


def merge_attribution(
    existing: dict[str, Any] | None,
    *,
    attribution: dict[str, dict[str, str]],
    severity: str,
    points: int,
    signal_type: str,
) -> dict[str, Any]:
    """Merge a signal's attribution into the structured score_breakdown.attribution."""
    base = dict(existing or {})
    for facet in ATTRIBUTION_FACETS:
        base.setdefault(facet, {})
    for facet, meta in attribution.items():
        if facet not in ATTRIBUTION_FACETS:
            continue
        key = meta.get("id") or meta.get("label")
        if not key:
            continue
        bucket = dict(base.get(facet) or {})
        prior = dict(bucket.get(key) or {})
        prior["id"] = meta.get("id") or prior.get("id")
        prior["label"] = meta.get("label") or prior.get("label")
        prior["points"] = int(prior.get("points") or 0) + int(points)
        prior["signal_count"] = int(prior.get("signal_count") or 0) + 1
        prior_sev = prior.get("max_severity") or RiskSeverity.INFO.value
        if SEVERITY_RANK.get(severity, 0) >= SEVERITY_RANK.get(str(prior_sev), 0):
            prior["max_severity"] = severity
        prior.setdefault("recent_signal_types", [])
        recent = list(prior.get("recent_signal_types") or [])
        recent.append(signal_type)
        prior["recent_signal_types"] = recent[-8:]
        bucket[key] = prior
        base[facet] = bucket
    return base


def build_score_breakdown(
    *,
    score: int,
    drivers: list[str],
    contributions: list[dict[str, Any]],
    attribution: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "score": int(score),
        "drivers": list(drivers),
        "contributions": list(contributions)[-20:],
        "attribution": attribution,
        "formula_ref": "GET /v1/risk/scoring/formula",
    }


def explain_score(
    *,
    state: Any,
    score_breakdown: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a transparent explanation payload for a risk state."""
    breakdown = score_breakdown
    if breakdown is None and state is not None:
        breakdown = getattr(state, "score_breakdown", None) or {}
    breakdown = breakdown if isinstance(breakdown, dict) else {}
    attribution = breakdown.get("attribution") or {}
    # Flatten attribution for UI tables
    facets: list[dict[str, Any]] = []
    for facet in ("agent", "model", "tool", "data"):
        entries = attribution.get(facet) or {}
        if not isinstance(entries, dict):
            continue
        for key, meta in entries.items():
            if not isinstance(meta, dict):
                continue
            facets.append(
                {
                    "facet": facet,
                    "key": key,
                    "id": meta.get("id"),
                    "label": meta.get("label"),
                    "points": meta.get("points", 0),
                    "max_severity": meta.get("max_severity"),
                    "signal_count": meta.get("signal_count", 0),
                    "recent_signal_types": meta.get("recent_signal_types") or [],
                }
            )
    facets.sort(key=lambda row: (-int(row.get("points") or 0), row["facet"]))
    score = int(
        breakdown.get("score")
        if breakdown.get("score") is not None
        else (getattr(state, "cumulative_score", 0) if state is not None else 0)
    )
    level = getattr(state, "current_level", None) if state is not None else None
    return {
        "schema_version": SCHEMA_VERSION,
        "score": score,
        "current_level": level,
        "signal_count": getattr(state, "signal_count", None) if state else None,
        "high_severity_count": (
            getattr(state, "high_severity_count", None) if state else None
        ),
        "drivers": list(breakdown.get("drivers") or []),
        "contributions": list(breakdown.get("contributions") or []),
        "attribution_facets": facets,
        "formula": scoring_formula(),
        "transparent": True,
    }
