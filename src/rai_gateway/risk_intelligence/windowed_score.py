"""Recent (event-time windowed) observed risk score for an agent version.

Independent of, and never merged with, either the approved assessment score or the
cumulative ``RiskState`` score. Reuses the published severity weights and
``level_from_score`` over the *unique persisted signals inside the window*.
Deterministic: UTC, event time (``occurred_at``), start inclusive / end exclusive,
duplicates by signal id counted once, late/replayed events yield the same result.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.risk_intelligence import RiskSignal
from rai_gateway.risk_intelligence.domain import SEVERITY_RANK, RiskSeverity
from rai_gateway.risk_intelligence.scoring import level_from_score, points_for_severity

RECENT_FORMULA_REVISION = "wp4.recent.v1"
DEFAULT_WINDOW_DAYS = 30
SOURCE_SCOPE = "AGENT_VERSION"


def _aware(v: datetime) -> datetime:
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def compute_recent_score(
    signals: Iterable[Any], *, window_start: datetime, window_end: datetime
) -> dict[str, Any]:
    start, end = _aware(window_start), _aware(window_end)
    seen: dict[str, Any] = {}
    for s in signals:
        occurred = _aware(s.occurred_at)
        if start <= occurred < end:
            seen.setdefault(str(s.id), s)
    ordered = sorted(seen.values(), key=lambda s: (_aware(s.occurred_at), str(s.id)))
    score = min(100, sum(points_for_severity(s.severity) for s in ordered))
    high = sum(
        1
        for s in ordered
        if SEVERITY_RANK.get(s.severity, 0) >= SEVERITY_RANK[RiskSeverity.HIGH.value]
    )
    drivers: dict[str, int] = {}
    for s in ordered:
        key = f"{s.severity} {s.signal_type}"
        drivers[key] = drivers.get(key, 0) + points_for_severity(s.severity)
    return {
        "score_type": "OBSERVED_RECENT",
        "score": int(score),
        "level": level_from_score(int(score), high),
        "signal_count": len(ordered),
        "high_severity_count": high,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "formula_revision": RECENT_FORMULA_REVISION,
        "top_drivers": [
            {"driver": k, "points": v}
            for k, v in sorted(drivers.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ],
    }


def recent_version_score(
    db: Session,
    *,
    ai_system_id: UUID,
    agent_version_id: UUID,
    now: datetime | None = None,
    window_days: int = DEFAULT_WINDOW_DAYS,
) -> dict[str, Any]:
    """Windowed score + coverage.

    coverage: COMPLETE (telemetry exists at/before the window start), PARTIAL
    (telemetry for the system begins inside the window), UNKNOWN (no telemetry for
    the system at all - cannot distinguish observed zero from integration absent,
    so the score is withheld rather than reported as 0).
    """
    end = _aware(now or datetime.now(timezone.utc))
    start = end - timedelta(days=window_days)
    rows = (
        db.query(RiskSignal)
        .filter(
            RiskSignal.ai_system_id == ai_system_id,
            RiskSignal.agent_version_id == agent_version_id,
            RiskSignal.occurred_at >= start,
            RiskSignal.occurred_at < end,
        )
        .all()
    )
    result = compute_recent_score(rows, window_start=start, window_end=end)
    first = (
        db.query(RiskSignal.occurred_at)
        .filter(RiskSignal.ai_system_id == ai_system_id)
        .order_by(RiskSignal.occurred_at.asc())
        .first()
    )
    if first is None:
        coverage = "UNKNOWN"
    elif _aware(first[0]) <= start:
        coverage = "COMPLETE"
    else:
        coverage = "PARTIAL"
    result.update(
        {
            "source_scope": SOURCE_SCOPE,
            "source_id": str(agent_version_id),
            "coverage": coverage,
            "as_of": end.isoformat(),
            "window_days": window_days,
        }
    )
    if coverage == "UNKNOWN":
        result["score"] = None
        result["level"] = None
    return result
