"""Sanitized security projections for the Information Security Officer home.

Only counts and identifiers of affected systems are returned. Incident titles,
descriptions, root cause, containment, evidence references, credential keys and
hashes, and raw risk findings are never included. Access needs ``security:read``
and no raw incident/risk permission.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.dashboard import envelope
from rai_gateway.dashboard.assigned import PERIODS
from rai_gateway.models.governance import AIIncident
from rai_gateway.models.registry import AISystem

router = APIRouter(
    prefix="/v1/dashboard/security",
    tags=["dashboard"],
    dependencies=[Depends(envelope.require_role_dashboards_enabled)],
)

# Incident categories with a verified security meaning (governance taxonomy).
SECURITY_INCIDENT_CATEGORIES = (
    "SECURITY",
    "DATA_EXPOSURE",
    "UNAUTHORIZED_ACTION",
    "TOOL_MISUSE",
)
OPEN_STATUSES_EXCLUDED = ("RESOLVED", "CLOSED")
TOP_SYSTEMS = 10


def security_incident_posture(db: Session) -> dict[str, Any]:
    open_q = db.query(AIIncident).filter(
        AIIncident.category.in_(SECURITY_INCIDENT_CATEGORIES),
        AIIncident.status.notin_(OPEN_STATUSES_EXCLUDED),
    )
    # One row per incident: counts are distinct incidents (single category each).
    by_cat = (
        open_q.with_entities(AIIncident.category, func.count(AIIncident.id))
        .group_by(AIIncident.category)
        .all()
    )
    by_sev = (
        open_q.with_entities(AIIncident.severity, func.count(AIIncident.id))
        .group_by(AIIncident.severity)
        .all()
    )
    per_system = (
        open_q.with_entities(AIIncident.ai_system_id, func.count(AIIncident.id))
        .group_by(AIIncident.ai_system_id)
        .order_by(func.count(AIIncident.id).desc())
        .limit(TOP_SYSTEMS)
        .all()
    )
    names = {
        row.id: row.name
        for row in db.query(AISystem.id, AISystem.name)
        .filter(AISystem.id.in_([s for s, _ in per_system]))
        .all()
    }
    total = sum(count for _, count in by_cat)
    return {
        "open_total": total,
        "open_critical_high": sum(
            count for sev, count in by_sev if sev in ("CRITICAL", "HIGH")
        ),
        "by_category": {cat: count for cat, count in by_cat},
        "by_severity": {sev: count for sev, count in by_sev},
        "top_systems": [
            {
                "ai_system_id": str(sid),
                "name": names.get(sid),
                "open_incidents": count,
            }
            for sid, count in per_system
        ],
        "categories_counted": list(SECURITY_INCIDENT_CATEGORIES),
    }


def identity_posture(db: Session) -> dict[str, Any]:
    from rai_gateway.models.identity import RuntimeCredential

    now = datetime.now(timezone.utc)
    rows = (
        db.query(RuntimeCredential.status, func.count(RuntimeCredential.id))
        .group_by(RuntimeCredential.status)
        .all()
    )
    by_status = {status: count for status, count in rows}
    expired_but_active = (
        db.query(func.count(RuntimeCredential.id))
        .filter(
            RuntimeCredential.status == "ACTIVE",
            RuntimeCredential.expires_at.isnot(None),
            RuntimeCredential.expires_at <= now,
        )
        .scalar()
    )
    return {
        "credentials_by_status": by_status,
        "active_past_expiry": int(expired_but_active or 0),
    }


def gateway_traffic(db: Session, period: str) -> dict[str, Any] | None:
    """Gateway share of observed AI egress: aggregate counts only.

    ``None`` when nothing was observed (no collector data is not 0% coverage).
    """
    from rai_gateway.network_enforcement.service import BypassDetectionService

    end = datetime.now(timezone.utc)
    data = BypassDetectionService(db).traffic_share(
        period_start=end - PERIODS[period], period_end=end
    )
    if data["share_pct"] is None:
        return None
    # Counts and timestamps only: no provider, destination or connection rows.
    return {
        "share_pct": data["share_pct"],
        "observed_ai_connections": data["observed_ai_connections"],
        "via_gateway": data["via_gateway"],
        "direct": data["direct"],
        "unclassified_ai_destinations": data["unclassified_ai_destinations"],
        "last_observed_at": data["last_observed_at"],
    }


@router.get("/summary")
def security_summary(
    period: str = Query("30d", pattern="^(24h|7d|30d)$"),
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("security:read")),
) -> dict[str, Any]:
    widgets: dict[str, Any] = {}
    try:
        widgets["incidents"] = envelope.ready(
            security_incident_posture(db), source="governance.incidents"
        )
    except Exception:  # a failed source is never reported as zero
        widgets["incidents"] = envelope.unavailable("Incident source failed to load")
    widgets["findings"] = envelope.unavailable(
        "Risk findings have no verified security category mapping"
    )
    try:
        widgets["identity"] = envelope.ready(
            identity_posture(db), source="identity.runtime_credentials"
        )
    except Exception:
        widgets["identity"] = envelope.unavailable("Identity source failed to load")
    try:
        traffic = gateway_traffic(db, period)
        widgets["gateway_traffic"] = (
            envelope.ready(traffic, source="network_enforcement.observed_connections")
            if traffic is not None
            else envelope.no_data(
                "No network telemetry was observed in this period. Connect a collector "
                "to measure coverage."
            )
        )
    except Exception:
        widgets["gateway_traffic"] = envelope.unavailable(
            "Network telemetry source failed to load"
        )
    return {"profile": "information_security", "widgets": widgets}
