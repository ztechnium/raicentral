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
from rai_gateway.core.config import settings
from rai_gateway.models.governance import (
    AIIncident,
    ControlAssessment,
    ControlObjective,
    ControlRequirement,
)
from rai_gateway.models.risk_intelligence import RuntimeRiskFinding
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


INVESTIGATION_LIMIT = 8
SEVERITY_ORDER = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


def security_incident_posture(
    db: Session, period: str = "30d"
) -> dict[str, Any]:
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

    # Incidents raised in the period (any status), by day and severity. Counts only.
    since = datetime.now(timezone.utc) - PERIODS[period]
    created = (
        db.query(AIIncident.created_at, AIIncident.severity)
        .filter(
            AIIncident.category.in_(SECURITY_INCIDENT_CATEGORIES),
            AIIncident.created_at >= since,
        )
        .all()
    )
    days: dict[str, dict[str, int]] = {}
    for created_at, severity in created:
        if created_at is None:
            continue
        bucket = days.setdefault(created_at.date().isoformat(), {})
        bucket[severity] = bucket.get(severity, 0) + 1
    trend = [{"date": d, "by_severity": days[d]} for d in sorted(days)]

    # Sanitized rows for triage: identifiers, classification and age only. No title,
    # description, root cause, containment or evidence references.
    candidates = (
        open_q.filter(AIIncident.severity.in_(("CRITICAL", "HIGH")))
        .with_entities(
            AIIncident.id,
            AIIncident.severity,
            AIIncident.category,
            AIIncident.status,
            AIIncident.ai_system_id,
            AIIncident.created_at,
        )
        .all()
    )
    candidates.sort(
        key=lambda r: (
            SEVERITY_ORDER.get(r.severity, 9),
            r.created_at or datetime.max.replace(tzinfo=timezone.utc),
        )
    )
    candidates = candidates[:INVESTIGATION_LIMIT]
    cand_names = {
        row.id: row.name
        for row in db.query(AISystem.id, AISystem.name)
        .filter(AISystem.id.in_([c.ai_system_id for c in candidates]))
        .all()
    }
    needs_investigation = [
        {
            "incident_id": str(c.id),
            "severity": c.severity,
            "category": c.category,
            "status": c.status,
            "ai_system_id": str(c.ai_system_id) if c.ai_system_id else None,
            "ai_system_name": cand_names.get(c.ai_system_id),
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in candidates
    ]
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
        "trend": trend,
        "needs_investigation": needs_investigation,
    }


RESOLVED_FINDING_STATUSES = ("RESOLVED", "CLOSED", "DISMISSED", "FALSE_POSITIVE")
CONTROL_GAP_RECORDS = 8


def _upper_set(values: list[str]) -> set[str]:
    return {v.strip().upper() for v in values if v and v.strip()}


def security_findings_posture(db: Session, period: str = "30d") -> dict[str, Any]:
    """Open runtime risk findings whose category is configured as security.

    Counts only: no titles, descriptions, evidence or signals.
    """
    categories = _upper_set(settings.security_finding_categories)
    open_q = db.query(RuntimeRiskFinding).filter(
        func.upper(RuntimeRiskFinding.category).in_(categories),
        func.upper(RuntimeRiskFinding.status).notin_(RESOLVED_FINDING_STATUSES),
    )
    by_sev = (
        open_q.with_entities(
            func.upper(RuntimeRiskFinding.severity), func.count(RuntimeRiskFinding.id)
        )
        .group_by(func.upper(RuntimeRiskFinding.severity))
        .all()
    )
    by_cat = (
        open_q.with_entities(
            func.upper(RuntimeRiskFinding.category), func.count(RuntimeRiskFinding.id)
        )
        .group_by(func.upper(RuntimeRiskFinding.category))
        .all()
    )
    since = datetime.now(timezone.utc) - PERIODS[period]
    new_in_period = (
        db.query(func.count(RuntimeRiskFinding.id))
        .filter(
            func.upper(RuntimeRiskFinding.category).in_(categories),
            RuntimeRiskFinding.created_at >= since,
        )
        .scalar()
    )
    return {
        "open_total": sum(c for _, c in by_sev),
        "open_critical_high": sum(c for s, c in by_sev if s in ("CRITICAL", "HIGH")),
        "new_in_period": int(new_in_period or 0),
        "by_severity": {s: c for s, c in by_sev},
        "by_category": {k: c for k, c in by_cat},
        "categories_counted": sorted(categories),
    }


def security_control_posture(db: Session) -> dict[str, Any]:
    """Gaps among controls whose objective category is configured as security.

    Same grain and bucket rules as the Compliance projection (latest assessment per
    system and requirement). Identifiers and classification only: no notes,
    justifications or evidence.
    """
    from rai_gateway.dashboard.compliance import (
        GAP_BUCKETS,
        _aware,
        _bucket,
        _tally,
    )

    categories = _upper_set(settings.security_control_categories)
    rows = (
        db.query(ControlAssessment)
        .join(
            ControlRequirement,
            ControlAssessment.control_requirement_id == ControlRequirement.id,
        )
        .join(ControlObjective, ControlRequirement.objective_id == ControlObjective.id)
        .filter(func.upper(ControlObjective.category).in_(categories))
        .all()
    )
    now = datetime.now(timezone.utc)
    floor = datetime.min.replace(tzinfo=timezone.utc)
    latest: dict[tuple, ControlAssessment] = {}
    for row in rows:
        key = (row.ai_system_id, row.control_requirement_id)
        held = latest.get(key)
        if held is None or (_aware(row.assessed_at) or floor) > (
            _aware(held.assessed_at) or floor
        ):
            latest[key] = row
    buckets = {k: _bucket(r, now) for k, r in latest.items()}
    overall = _tally(list(buckets.values()))
    gap_rows = sorted(
        (
            (sys_id, req_id, b)
            for (sys_id, req_id), b in buckets.items()
            if b in GAP_BUCKETS
        ),
        key=lambda g: (GAP_BUCKETS.index(g[2]), str(g[0]), str(g[1])),
    )[:CONTROL_GAP_RECORDS]
    names = {
        r.id: r.name
        for r in db.query(AISystem.id, AISystem.name)
        .filter(AISystem.id.in_({g[0] for g in gap_rows}))
        .all()
    }
    keys = {
        r.id: r.requirement_key
        for r in db.query(ControlRequirement.id, ControlRequirement.requirement_key)
        .filter(ControlRequirement.id.in_({g[1] for g in gap_rows}))
        .all()
    }
    return {
        "applicable": overall["applicable"],
        "gaps": overall["gaps"],
        "satisfaction_rate": overall["satisfaction_rate"],
        "counts": overall["counts"],
        "gap_records": [
            {
                "ai_system_id": str(sid),
                "ai_system_name": names.get(sid),
                "requirement_key": keys.get(rid),
                "state": b,
            }
            for sid, rid, b in gap_rows
        ],
        "categories_counted": sorted(categories),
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
            security_incident_posture(db, period), source="governance.incidents"
        )
    except Exception:  # a failed source is never reported as zero
        widgets["incidents"] = envelope.unavailable("Incident source failed to load")
    try:
        findings = security_findings_posture(db, period)
        widgets["findings"] = (
            envelope.ready(findings, source="risk.runtime_findings")
            if settings.security_finding_categories
            else envelope.unavailable("No security finding categories are configured")
        )
    except Exception:
        widgets["findings"] = envelope.unavailable("Finding source failed to load")
    try:
        if not settings.security_control_categories:
            widgets["control_gaps"] = envelope.unavailable(
                "No security control categories are configured"
            )
        else:
            posture = security_control_posture(db)
            widgets["control_gaps"] = (
                envelope.ready(posture, source="governance.control_assessments")
                if posture["applicable"]
                else envelope.no_data(
                    "No security-category control assessments exist yet."
                )
            )
    except Exception:
        widgets["control_gaps"] = envelope.unavailable("Control source failed to load")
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
