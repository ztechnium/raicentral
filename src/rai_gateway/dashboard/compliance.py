"""Compliance Officer projection: control posture and due governance work.

Grain: one record per (AI system, control requirement). When several assessment
rows exist for the grain (for example per agent version) the most recently
assessed one is used. Frameworks are reported separately and are never summed;
the organization-level figure counts each grain record once.

Denominator rules (documented in docs/role-dashboard-metrics.md):

* applicable = applicability REQUIRED. CONDITIONAL rows that were not resolved to
  REQUIRED are reported as ``conditional_unresolved`` and excluded.
  OPTIONAL and NOT_APPLICABLE are excluded and reported separately.
* satisfied = status SATISFIED and not past ``valid_until``.
* an approved exception is its own bucket and is never counted as satisfied.
* no applicable records -> the rate is unavailable, never 0% or 100%.

Mapping to NIST AI RMF, ISO/IEC 42001 etc. reflects configured mappings only. It
is not a statement of legal or regulatory compliance. Metadata only: no evidence
content, notes or justifications are returned.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.dashboard import envelope
from rai_gateway.models.governance import (
    ControlAssessment,
    ControlMapping,
    GovernanceException,
    GovernanceReview,
)

router = APIRouter(
    prefix="/v1/dashboard/compliance",
    tags=["dashboard"],
    dependencies=[Depends(envelope.require_role_dashboards_enabled)],
)

HORIZON_DAYS = 14
ROW_CAP = 50_000
OPEN_REVIEW_STATUSES = ("DRAFT", "REQUESTED", "IN_REVIEW")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _bucket(row: ControlAssessment, now: datetime) -> str:
    if row.applicability != "REQUIRED":
        return {
            "OPTIONAL": "excluded_optional",
            "NOT_APPLICABLE": "excluded_not_applicable",
            "CONDITIONAL": "conditional_unresolved",
        }.get(row.applicability, "excluded_other")
    status = row.status
    if status == "EXCEPTION_APPROVED":
        return "exception_approved"
    if status == "SATISFIED":
        valid_until = _aware(row.valid_until)
        return (
            "expired" if valid_until is not None and valid_until <= now else "satisfied"
        )
    if status == "PARTIALLY_SATISFIED":
        return "partially_satisfied"
    if status == "NOT_SATISFIED":
        return "not_satisfied"
    if status == "NOT_APPLICABLE":
        return "excluded_not_applicable"
    return "unassessed"


APPLICABLE_BUCKETS = (
    "satisfied",
    "partially_satisfied",
    "not_satisfied",
    "unassessed",
    "expired",
    "exception_approved",
)


def _tally(buckets: list[str]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for b in buckets:
        counts[b] = counts.get(b, 0) + 1
    applicable = sum(counts.get(b, 0) for b in APPLICABLE_BUCKETS)
    rate = counts.get("satisfied", 0) / applicable if applicable else None
    return {
        "applicable": applicable,
        "satisfaction_rate": rate,  # null = no applicable records (unavailable)
        "counts": counts,
        "gaps": applicable
        - counts.get("satisfied", 0)
        - counts.get("exception_approved", 0),
    }


def control_posture(db: Session, now: datetime) -> dict[str, Any]:
    rows = db.query(ControlAssessment).limit(ROW_CAP + 1).all()
    truncated = len(rows) > ROW_CAP
    rows = rows[:ROW_CAP]
    latest: dict[tuple, ControlAssessment] = {}
    for row in rows:
        key = (row.ai_system_id, row.control_requirement_id)
        cur = latest.get(key)
        mark = _aware(row.assessed_at) or datetime.min.replace(tzinfo=timezone.utc)
        cur_mark = (
            (_aware(cur.assessed_at) or datetime.min.replace(tzinfo=timezone.utc))
            if cur
            else None
        )
        if cur is None or mark > cur_mark:
            latest[key] = row

    frameworks_by_req: dict[Any, set[str]] = {}
    for req_id, fw in db.query(
        ControlMapping.internal_requirement_id, ControlMapping.external_framework
    ).all():
        frameworks_by_req.setdefault(req_id, set()).add(fw)

    overall = _tally([_bucket(r, now) for r in latest.values()])
    per_fw: dict[str, list[str]] = {}
    unmapped = 0
    for (_, req_id), row in latest.items():
        fws = frameworks_by_req.get(req_id)
        if not fws:
            unmapped += 1
            continue
        for fw in fws:
            per_fw.setdefault(fw, []).append(_bucket(row, now))
    return {
        "grain": "ai_system x control_requirement (latest assessment)",
        "overall": overall,
        "by_framework": {fw: _tally(b) for fw, b in sorted(per_fw.items())},
        "records_without_framework_mapping": unmapped,
        "truncated": truncated,
        "note": "Framework figures reflect configured mappings only; they are not a "
        "statement of legal or regulatory compliance and are not summed.",
    }


def governance_work(db: Session, now: datetime) -> dict[str, Any]:
    horizon = now + timedelta(days=HORIZON_DAYS)
    reviews = (
        db.query(GovernanceReview)
        .filter(GovernanceReview.status.in_(OPEN_REVIEW_STATUSES))
        .all()
    )
    overdue = due_soon = no_due = 0
    for r in reviews:
        due = _aware(r.due_at)
        if due is None:
            no_due += 1
        elif due < now:
            overdue += 1
        elif due <= horizon:
            due_soon += 1
    exceptions = (
        db.query(GovernanceException)
        .filter(GovernanceException.status == "APPROVED")
        .all()
    )
    expiring = expired_still_approved = 0
    for e in exceptions:
        until = _aware(e.valid_until)
        if until is None:
            continue
        if until <= now:
            expired_still_approved += 1
        elif until <= horizon:
            expiring += 1
    return {
        "horizon_days": HORIZON_DAYS,
        "reviews": {
            "open": len(reviews),
            "overdue": overdue,
            "due_within_horizon": due_soon,
            "open_without_due_date": no_due,
        },
        "exceptions": {
            "approved_expiring_within_horizon": expiring,
            "approved_past_valid_until": expired_still_approved,
        },
        "schedules": "not counted: periodic schedules are excluded to avoid "
        "double counting the reviews they create",
    }


@router.get("/summary")
def compliance_summary(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("compliance:read")),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    widgets: dict[str, Any] = {}
    try:
        posture = control_posture(db, now)
        if posture["overall"]["applicable"] == 0:
            widgets["controls"] = envelope.no_data(
                "No applicable control assessments exist yet."
            )
        elif posture["truncated"]:
            widgets["controls"] = envelope.partial(
                posture,
                reason="Assessment set exceeded the query cap",
                source="governance.control_assessments",
            )
        else:
            widgets["controls"] = envelope.ready(
                posture, source="governance.control_assessments"
            )
    except Exception:
        widgets["controls"] = envelope.unavailable("Control source failed to load")
    try:
        widgets["governance_work"] = envelope.ready(
            governance_work(db, now), source="governance.reviews_exceptions"
        )
    except Exception:
        widgets["governance_work"] = envelope.unavailable(
            "Review source failed to load"
        )
    widgets["assurance"] = envelope.unavailable(
        "Valid-assurance coverage needs a scoped assurance projection (not yet available "
        "to this role)"
    )
    widgets["evidence"] = envelope.unavailable(
        "Requirement-to-evidence linkage is not modelled; evidence is not inferred"
    )
    return {"profile": "compliance", "asOf": now.isoformat(), "widgets": widgets}
