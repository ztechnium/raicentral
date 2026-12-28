"""FinOps budget-pressure alerts (RAI-WP25).

Read-only projection of RuntimeBudgetCheck WARNING/EXCEEDED evidence into a
FinOps-facing alert list. Does not mutate budgets or policies.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.models.risk_intelligence import RuntimeBudget, RuntimeBudgetCheck
from rai_gateway.risk_intelligence.domain import BudgetStatus

ALERT_STATUSES = frozenset({BudgetStatus.WARNING.value, BudgetStatus.EXCEEDED.value})
DEFAULT_LOOKBACK_DAYS = 30
_MAX_LIMIT = 200


def list_finops_alerts(
    db: Session,
    *,
    ai_system_id: UUID | None = None,
    tenant_id: UUID | None = None,
    since: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Return recent budget-pressure alerts for FinOps operators."""
    limit = max(1, min(int(limit), _MAX_LIMIT))
    offset = max(0, int(offset))
    start = since or (
        datetime.now(timezone.utc) - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    )

    query = (
        db.query(RuntimeBudgetCheck, RuntimeBudget)
        .outerjoin(RuntimeBudget, RuntimeBudget.id == RuntimeBudgetCheck.budget_id)
        .filter(
            RuntimeBudgetCheck.status.in_(sorted(ALERT_STATUSES)),
            RuntimeBudgetCheck.created_at >= start,
        )
    )
    if ai_system_id is not None:
        query = query.filter(RuntimeBudgetCheck.ai_system_id == ai_system_id)
    # RuntimeBudgetCheck has no tenant_id column yet. CE is single-tenant by
    # default (WP39). Multi-tenant SaaS should scope via ai_system_id until
    # budget checks carry tenant_id; the parameter is accepted for forward use.
    _ = tenant_id

    total = query.count()
    rows = (
        query.order_by(RuntimeBudgetCheck.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    items: list[dict[str, Any]] = []
    for check, budget in rows:
        severity = (
            "critical" if check.status == BudgetStatus.EXCEEDED.value else "warning"
        )
        items.append(
            {
                "id": str(check.id),
                "alert_type": "BUDGET_PRESSURE",
                "severity": severity,
                "status": check.status,
                "decision": check.decision,
                "effect": check.effect,
                "metric": check.metric,
                "usage_before": float(check.usage_before),
                "attempted_increment": float(check.attempted_increment),
                "projected_usage": float(check.projected_usage),
                "limit_value": float(check.limit_value),
                "budget_id": str(check.budget_id),
                "budget_name": budget.name if budget else None,
                "ai_system_id": str(check.ai_system_id) if check.ai_system_id else None,
                "agent_id": str(check.agent_id) if check.agent_id else None,
                "trajectory_id": str(check.trajectory_id)
                if check.trajectory_id
                else None,
                "metering_span_id": str(check.metering_span_id)
                if check.metering_span_id
                else None,
                "created_at": check.created_at.isoformat()
                if check.created_at
                else None,
            }
        )

    return {
        "period_start": start.isoformat(),
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
        "definition": (
            "Budget-pressure alerts derived from RuntimeBudgetCheck rows in "
            "WARNING or EXCEEDED status. Observational only — FinOps never "
            "auto-changes policies from these alerts."
        ),
    }
