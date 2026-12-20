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
    ControlRequirement,
    GovernanceException,
    GovernanceReview,
)
from rai_gateway.models.registry import AISystem

router = APIRouter(
    prefix="/v1/dashboard/compliance",
    tags=["dashboard"],
    dependencies=[Depends(envelope.require_role_dashboards_enabled)],
)

HORIZON_DAYS = 14
ROW_CAP = 50_000
TOP_SYSTEMS = 10
GAP_RECORDS = 8
UPCOMING = 8
ASSURANCE_SYSTEMS = 200
GAP_BUCKETS = ("not_satisfied", "partially_satisfied", "expired", "unassessed")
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
    satisfied_rows = [r for r in latest.values() if _bucket(r, now) == "satisfied"]
    with_refs = sum(1 for r in satisfied_rows if r.evidence_refs)
    per_fw: dict[str, list[str]] = {}
    unmapped = 0
    for (_, req_id), row in latest.items():
        fws = frameworks_by_req.get(req_id)
        if not fws:
            unmapped += 1
            continue
        for fw in fws:
            per_fw.setdefault(fw, []).append(_bucket(row, now))
    # Per-system and per-record gaps: identifiers and classification only.
    per_system: dict[Any, list[str]] = {}
    gap_rows: list[tuple[Any, Any, str]] = []
    for (sys_id, req_id), row in latest.items():
        bucket = _bucket(row, now)
        per_system.setdefault(sys_id, []).append(bucket)
        if bucket in GAP_BUCKETS:
            gap_rows.append((sys_id, req_id, bucket))
    system_tallies = sorted(
        ((sid, _tally(b)) for sid, b in per_system.items()),
        key=lambda item: (-item[1]["gaps"], str(item[0])),
    )[:TOP_SYSTEMS]
    gap_rows.sort(key=lambda r: (GAP_BUCKETS.index(r[2]), str(r[0]), str(r[1])))
    gap_rows = gap_rows[:GAP_RECORDS]
    names = {
        r.id: r.name
        for r in db.query(AISystem.id, AISystem.name)
        .filter(
            AISystem.id.in_(
                {sid for sid, _ in system_tallies} | {g[0] for g in gap_rows}
            )
        )
        .all()
    }
    req_keys = {
        r.id: r.requirement_key
        for r in db.query(ControlRequirement.id, ControlRequirement.requirement_key)
        .filter(ControlRequirement.id.in_({g[1] for g in gap_rows}))
        .all()
    }
    by_system = [
        {
            "ai_system_id": str(sid),
            "name": names.get(sid),
            "applicable": t["applicable"],
            "satisfied": t["counts"].get("satisfied", 0),
            "gaps": t["gaps"],
        }
        for sid, t in system_tallies
    ]
    gap_records = [
        {
            "ai_system_id": str(sid),
            "ai_system_name": names.get(sid),
            "requirement_key": req_keys.get(rid),
            "state": bucket,
        }
        for sid, rid, bucket in gap_rows
    ]
    return {
        "grain": "ai_system x control_requirement (latest assessment)",
        "overall": overall,
        "by_system": by_system,
        "gap_records": gap_records,
        "evidence_references": {
            "satisfied_controls": len(satisfied_rows),
            "citing_evidence": with_refs,
            "citing_rate": (with_refs / len(satisfied_rows))
            if satisfied_rows
            else None,
            # References are recorded on the assessment; they are not resolved or
            # judged for sufficiency here.
            "basis": "assessment.evidence_refs recorded",
        },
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
    deadlines: list[tuple[datetime, str, Any, bool]] = []
    for r in reviews:
        due = _aware(r.due_at)
        if due is not None and due <= horizon:
            deadlines.append((due, "review", r.ai_system_id, due < now))
    for e in exceptions:
        until = _aware(e.valid_until)
        if until is None:
            continue
        if until <= now:
            expired_still_approved += 1
        elif until <= horizon:
            expiring += 1
        if until <= horizon:
            deadlines.append((until, "exception_expiry", e.ai_system_id, until <= now))
    deadlines.sort(key=lambda d: d[0])
    deadlines = deadlines[:UPCOMING]
    dl_names = {
        r.id: r.name
        for r in db.query(AISystem.id, AISystem.name)
        .filter(AISystem.id.in_({d[2] for d in deadlines if d[2]}))
        .all()
    }
    upcoming = [
        {
            "kind": kind,
            "due_at": due.isoformat(),
            "overdue": overdue_flag,
            "ai_system_id": str(sid) if sid else None,
            "ai_system_name": dl_names.get(sid),
        }
        for due, kind, sid, overdue_flag in deadlines
    ]
    return {
        "upcoming": upcoming,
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


def assurance_coverage(db: Session) -> dict[str, Any]:
    """Systems whose current assurance is effectively VALID / registered systems.

    The same definition as the Reports assurance view (expired VALID counts as
    expired; systems with no current record are unassessed, not failed).
    """
    from rai_gateway.reporting import queries
    from rai_gateway.reporting.schemas import ReportFilters

    filters = ReportFilters()
    total = queries.count_ai_systems(db, filters)
    effective = queries.get_effective_assurance_by_system(db, filters)
    by_status: dict[str, int] = {}
    for status in effective.values():
        by_status[status] = by_status.get(status, 0) + 1
    valid = by_status.get("VALID", 0)
    systems = (
        db.query(AISystem.id, AISystem.name)
        .order_by(AISystem.name)
        .limit(ASSURANCE_SYSTEMS)
        .all()
    )
    by_system = [
        {
            "ai_system_id": str(sid),
            "name": name,
            "status": effective.get(sid, "UNASSESSED"),
        }
        for sid, name in systems
    ]
    return {
        "by_system": by_system,
        "registered_systems": total,
        "valid": valid,
        "coverage_pct": round(100 * valid / total, 2) if total else None,
        "by_status": by_status,
        "unassessed": max(0, total - len(effective)),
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
    try:
        coverage = assurance_coverage(db)
        widgets["assurance"] = (
            envelope.ready(coverage, source="assurance.records")
            if coverage["registered_systems"]
            else envelope.no_data("No AI systems are registered yet.")
        )
    except Exception:
        widgets["assurance"] = envelope.unavailable("Assurance source failed to load")
    controls = widgets.get("controls", {})
    refs = (controls.get("data") or {}).get("evidence_references")
    if refs and refs["satisfied_controls"]:
        widgets["evidence"] = envelope.ready(
            refs, source="governance.control_assessments"
        )
    elif refs is not None:
        widgets["evidence"] = envelope.no_data(
            "No satisfied controls to cite evidence."
        )
    else:
        widgets["evidence"] = envelope.unavailable(
            "Control assessments could not be loaded"
        )
    return {"profile": "compliance", "asOf": now.isoformat(), "widgets": widgets}
