"""Assigned-systems aggregate for the Business Owner and AI System Owner homes.

One scoped query set per widget (no per-system fan-out). The system set is
derived server-side from the caller's own active memberships and accountability
rows, and every aggregate filters on it before counting or grouping.

* ``/v1/dashboard/business/summary``: systems whose ``business_owner_membership_id``
  is one of the caller's BUSINESS_OWNER memberships.
* ``/v1/dashboard/owner/summary``: systems whose ``ai_system_owner_membership_id``
  is one of the caller's AI_SYSTEM_OWNER memberships.

Cost reuses ``finops.cost_expr`` (single definition of known cost) and is
grouped per currency; currencies are never summed. Rates are not averaged.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.dashboard import envelope
from rai_gateway.finops import cost_expr
from rai_gateway.governance.domain import GovernanceRole
from rai_gateway.models.evidence import RuntimeTrajectory
from rai_gateway.models.governance import (
    AIIncident,
    AISystemAccountability,
    OrganizationMembership,
)
from rai_gateway.models.metering import RuntimeMeteringSpan as Span
from rai_gateway.models.registry import AISystem
from rai_gateway.models.risk_intelligence import RuntimeRiskFinding

router = APIRouter(
    prefix="/v1/dashboard",
    tags=["dashboard"],
    dependencies=[Depends(envelope.require_role_dashboards_enabled)],
)

PERIODS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
CLOSED_INCIDENT = ("RESOLVED", "CLOSED")
CLOSED_FINDING = ("RESOLVED", "CLOSED", "DISMISSED", "FALSE_POSITIVE", "SUPPRESSED")


def assigned_system_ids(db: Session, tenant: TenantContext, kind: str) -> set[UUID]:
    """Systems assigned to the caller's ``business`` or ``owner`` memberships."""
    if kind == "business":
        role, column = (
            GovernanceRole.BUSINESS_OWNER.value,
            AISystemAccountability.business_owner_membership_id,
        )
    else:
        role, column = (
            GovernanceRole.AI_SYSTEM_OWNER.value,
            AISystemAccountability.ai_system_owner_membership_id,
        )
    if not tenant.membership_ids:
        return set()
    member_ids = [
        r[0]
        for r in db.query(OrganizationMembership.id)
        .filter(
            OrganizationMembership.id.in_(tenant.membership_ids),
            OrganizationMembership.role == role,
        )
        .all()
    ]
    if not member_ids:
        return set()
    return {
        r[0]
        for r in db.query(AISystemAccountability.ai_system_id)
        .filter(column.in_(member_ids))
        .all()
    }


def _period(period: str) -> tuple[datetime, datetime]:
    end = datetime.now(timezone.utc)
    return end - PERIODS[period], end


def build_summary(db: Session, system_ids: set[UUID], period: str) -> dict[str, Any]:
    start, end = _period(period)
    scope = {
        "mode": "assigned",
        "periodStart": start.isoformat(),
        "periodEnd": end.isoformat(),
        "interval": "[start,end)",
        "systemCount": len(system_ids),
    }
    if not system_ids:
        return {
            "scope": scope,
            "widgets": {
                "systems": envelope.no_data("No AI systems are assigned to you."),
            },
            "systems": [],
        }
    ids = list(system_ids)

    systems = (
        db.query(AISystem).filter(AISystem.id.in_(ids)).order_by(AISystem.name).all()
    )
    by_status: dict[str, int] = {}
    for s in systems:
        by_status[s.status] = by_status.get(s.status, 0) + 1

    runs = dict(
        db.query(RuntimeTrajectory.ai_system_id, func.count(RuntimeTrajectory.id))
        .filter(
            RuntimeTrajectory.ai_system_id.in_(ids),
            RuntimeTrajectory.started_at >= start,
            RuntimeTrajectory.started_at < end,
        )
        .group_by(RuntimeTrajectory.ai_system_id)
        .all()
    )
    incidents = {
        (sid, sev): n
        for sid, sev, n in db.query(
            AIIncident.ai_system_id, AIIncident.severity, func.count(AIIncident.id)
        )
        .filter(
            AIIncident.ai_system_id.in_(ids),
            AIIncident.status.notin_(CLOSED_INCIDENT),
        )
        .group_by(AIIncident.ai_system_id, AIIncident.severity)
        .all()
    }
    findings = {
        (sid, sev): n
        for sid, sev, n in db.query(
            RuntimeRiskFinding.ai_system_id,
            RuntimeRiskFinding.severity,
            func.count(RuntimeRiskFinding.id),
        )
        .filter(
            RuntimeRiskFinding.ai_system_id.in_(ids),
            RuntimeRiskFinding.status.notin_(CLOSED_FINDING),
        )
        .group_by(RuntimeRiskFinding.ai_system_id, RuntimeRiskFinding.severity)
        .all()
    }

    billed_n = cost_expr.state_count(Span, cost_expr.BILLED_STATES)
    metered_n = cost_expr.state_count(Span, cost_expr.METERED_STATES)
    est_n = cost_expr.state_count(Span, cost_expr.ESTIMATED_STATES)
    total_n = func.count(Span.id)
    cost_rows = (
        db.query(
            Span.ai_system_id,
            Span.currency,
            total_n,
            cost_expr.sum_or_none(cost_expr.billed_cost(Span), billed_n),
            cost_expr.sum_or_none(cost_expr.metered_cost(Span), metered_n),
            cost_expr.sum_or_none(cost_expr.estimated_cost(Span), est_n),
            billed_n,
            metered_n,
            est_n,
        )
        .filter(
            Span.ai_system_id.in_(ids),
            Span.started_at >= start,
            Span.started_at < end,
        )
        .group_by(Span.ai_system_id, Span.currency)
        .all()
    )
    cost_by_system: dict[UUID, list[dict[str, Any]]] = {}
    totals: dict[str, dict[str, Any]] = {}
    for sid, cur, n, billed, metered, est, b_n, m_n, e_n in cost_rows:
        # Measured spend = billed + metered, each only when it has contributing rows.
        parts = [v for v in (billed, metered) if v is not None]
        measured_amt = sum(parts) if parts else None
        unpriced = int(n) - int(b_n) - int(m_n) - int(e_n)
        entry = {
            "currency": cur,
            "measured": measured_amt,
            "estimated": est,
            "spans": int(n),
            "unpriced_spans": unpriced,
        }
        cost_by_system.setdefault(sid, []).append(entry)
        t = totals.setdefault(
            cur,
            {
                "currency": cur,
                "measured": None,
                "estimated": None,
                "spans": 0,
                "unpriced_spans": 0,
            },
        )
        if measured_amt is not None:
            t["measured"] = (t["measured"] or 0.0) + measured_amt
        if est is not None:
            t["estimated"] = (t["estimated"] or 0.0) + est
        t["spans"] += int(n)
        t["unpriced_spans"] += unpriced

    rows = []
    for s in systems:
        rows.append(
            {
                "ai_system_id": str(s.id),
                "name": s.name,
                "status": s.status,
                "executions": int(runs.get(s.id, 0)),
                "open_incidents": sum(
                    n for (sid, _), n in incidents.items() if sid == s.id
                ),
                "open_critical_high_findings": sum(
                    n
                    for (sid, sev), n in findings.items()
                    if sid == s.id and sev in ("CRITICAL", "HIGH")
                ),
                "open_findings": sum(
                    n for (sid, _), n in findings.items() if sid == s.id
                ),
                "cost": cost_by_system.get(s.id, []),
            }
        )

    sev_inc: dict[str, int] = {}
    for (_, sev), n in incidents.items():
        sev_inc[sev] = sev_inc.get(sev, 0) + n
    sev_find: dict[str, int] = {}
    for (_, sev), n in findings.items():
        sev_find[sev] = sev_find.get(sev, 0) + n

    return {
        "scope": scope,
        "widgets": {
            "systems": envelope.ready(
                {"total": len(systems), "by_status": by_status},
                source="registry.ai_systems",
            ),
            "executions": envelope.ready(
                {"trajectories_started": sum(int(v) for v in runs.values())},
                source="evidence.runtime_trajectories",
            ),
            "cost": envelope.ready(
                {"by_currency": list(totals.values())},
                source="finops.runtime_metering_spans",
            )
            if totals
            else envelope.no_data("No metered usage in this period."),
            "incidents": envelope.ready(
                {"open_total": sum(sev_inc.values()), "by_severity": sev_inc},
                source="governance.incidents",
            ),
            "findings": envelope.ready(
                {
                    "open_total": sum(sev_find.values()),
                    "open_critical_high": sev_find.get("CRITICAL", 0)
                    + sev_find.get("HIGH", 0),
                    "by_severity": sev_find,
                },
                source="risk_intelligence.runtime_findings",
            ),
        },
        "systems": rows,
    }


def _summary(
    kind: str, period: str, db: Session, tenant: TenantContext
) -> dict[str, Any]:
    if period not in PERIODS:
        raise HTTPException(status_code=422, detail="period must be 24h, 7d or 30d")
    system_ids = assigned_system_ids(db, tenant, kind)
    out = build_summary(db, system_ids, period)
    out["profile"] = "business_owner" if kind == "business" else "ai_system_owner"
    return out


@router.get("/business/summary")
def business_summary(
    period: str = Query(default="30d"),
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("dashboard:business:read")),
) -> dict[str, Any]:
    return _summary("business", period, db, tenant)


@router.get("/owner/summary")
def owner_summary(
    period: str = Query(default="30d"),
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("dashboard:owner:read")),
) -> dict[str, Any]:
    return _summary("owner", period, db, tenant)
