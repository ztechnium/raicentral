"""WP6 Continuous Risk Intelligence REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import rai_gateway.models.risk_intelligence  # noqa: F401
from rai_gateway.core.authorization import require_permission
from rai_gateway.core.database import get_db
from rai_gateway.core.tenant_context import TenantContext
from rai_gateway.registry import ownership
from rai_gateway.risk_intelligence.service import RiskIntelligenceService

router = APIRouter(
    prefix="/v1",
    tags=["risk"],
)


def _svc(db: Session = Depends(get_db)) -> RiskIntelligenceService:
    return RiskIntelligenceService(db)


# --- Request models -------------------------------------------------------


class EvaluatorConfigUpsert(BaseModel):
    ai_system_id: UUID | None = None
    provider: str = Field(..., min_length=1)
    model: str = Field(..., min_length=1)
    enabled: bool = True
    api_key: str | None = None
    temperature: float = 0.0
    timeout_seconds: int = 30
    max_rules_per_call: int = 20
    confidence_threshold: float = 0.5
    minimum_confidence_to_mark: float = 0.5
    minimum_confidence_to_monitor: float = 0.7
    minimum_confidence_to_intervene: float = 0.9
    fail_closed: bool = False
    fallback_provider: str | None = None
    base_url: str | None = None
    location: str | None = None
    gcp_project_id: str | None = None
    service_account_json: str | None = None


class ContentEvaluateRequest(BaseModel):
    ai_system_id: UUID
    content: str = Field(..., min_length=1)
    content_type: str = "OUTPUT"
    evaluation_mode: str = "OFFLINE_EVALUATED"
    trajectory_id: UUID | None = None
    runtime_identity_id: UUID | None = None
    agent_id: UUID | None = None
    agent_version_id: UUID | None = None
    apply_risk: bool = True


class ContentTestRequest(BaseModel):
    ai_system_id: UUID
    content: str = Field(..., min_length=1)
    content_type: str = "OUTPUT"


class AnomalyEvaluateRequest(BaseModel):
    """Evaluate rule-based behavior anomalies (RAI-WP35)."""

    ai_system_id: UUID
    rule_ids: list[str] | None = None
    emit_recommendations: bool = True
    dry_run: bool = False


class MonitorRuleCreate(BaseModel):
    ai_system_id: UUID
    name: str = Field(..., min_length=1)
    scope: str = "RUNTIME_IDENTITY"
    signal_type: str | None = None
    tool_id: UUID | None = None
    tool_name: str | None = None
    window_seconds: int | None = 600
    window: str | None = None  # preset: 5m, 15m, 1h, 24h
    aggregation: str = "COUNT"
    threshold: float
    amount_parameter_path: str | None = None
    effect: str = "MARK_AND_MONITOR"
    monitor_duration_seconds: int | None = 1800
    enabled: bool = True


class BudgetCreate(BaseModel):
    ai_system_id: UUID | None = None
    name: str = Field(..., min_length=1)
    scope_type: str = "RUNTIME_IDENTITY"
    scope_id: str | None = None
    metric: str = Field(..., min_length=1)
    tool_name: str | None = None
    tool_id: UUID | None = None
    resource_filter: dict[str, Any] | None = None
    limit_value: float
    # FIXED is the default; omit window_seconds for LIFETIME/CALENDAR.
    window_seconds: int | None = None
    window: str | None = None
    window_type: str | None = None  # FIXED | CALENDAR | ROLLING | LIFETIME
    calendar_unit: str | None = None  # DAY | WEEK | MONTH (CALENDAR only)
    timezone: str | None = None  # IANA name (CALENDAR only)
    warning_threshold: float = 0.8
    warning_thresholds: list[float] | None = None  # e.g. [50, 80, 100]
    effect_on_exceed: str = "DENY"
    amount_parameter_path: str | None = None
    currency_code: str | None = None
    currency_parameter_path: str | None = None
    approval_role: str | None = None  # who may approve a REQUIRE_APPROVAL overage
    approval_ttl_seconds: int | None = Field(default=None, gt=0)
    max_allowed_overage: float | None = Field(default=None, ge=0)
    enforcement_mode: str = "BEST_EFFORT"
    enabled: bool = True


class BudgetPatch(BaseModel):
    name: str | None = None
    scope_id: str | None = None
    tool_name: str | None = None
    tool_id: UUID | None = None
    limit_value: float | None = None
    window_seconds: int | None = None
    window: str | None = None
    window_type: str | None = None
    calendar_unit: str | None = None
    timezone: str | None = None
    warning_threshold: float | None = None
    warning_thresholds: list[float] | None = None
    effect_on_exceed: str | None = None
    amount_parameter_path: str | None = None
    currency_code: str | None = None
    currency_parameter_path: str | None = None
    approval_role: str | None = None
    approval_ttl_seconds: int | None = Field(default=None, gt=0)
    max_allowed_overage: float | None = Field(default=None, ge=0)
    enforcement_mode: str | None = None
    enabled: bool | None = None


class EmergencySuspendRequest(BaseModel):
    reason: str = Field(..., min_length=1)
    confirm: bool = False


class EmergencyReactivateRequest(BaseModel):
    reason: str = Field(..., min_length=1)
    confirm: bool = False


# --- Endpoints ------------------------------------------------------------


@router.get("/risk/overview")
def risk_overview(
    ai_system_id: UUID | None = None,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.overview(ai_system_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/behavior/channels")
def behavior_channels(
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Catalog of INPUT/OUTPUT/ACTION monitoring channels (RAI-WP34)."""
    return svc.list_behavior_channels()


@router.get("/risk/behavior/observations")
def behavior_observations(
    ai_system_id: UUID | None = None,
    channel: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Recent monitored input/output/action observations."""
    try:
        return svc.list_behavior_observations(
            ai_system_id=ai_system_id,
            channel=channel,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/behavior/trends")
def behavior_risk_trends(
    ai_system_id: UUID | None = None,
    window: str = "24h",
    bucket: str = "1h",
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Bucketed risk trends across behavior channels, findings, and signals."""
    try:
        return svc.risk_trends(
            ai_system_id=ai_system_id,
            window=window,
            bucket=bucket,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _scope_findings_query(
    svc: RiskIntelligenceService, tenant: TenantContext, ai_system_id: UUID | None
) -> None:
    """Scoped callers must name one of their own systems (no org-wide listing)."""
    allowed = ownership.scoped_system_ids(svc._db, tenant)
    if allowed is None:
        return
    if ai_system_id is None:
        raise HTTPException(
            status_code=403,
            detail="Select one of your AI systems: organization-wide risk findings are not available.",
        )
    if ai_system_id not in allowed:
        raise HTTPException(status_code=404, detail="AI system not found")


@router.get("/risk/findings")
def list_findings(
    ai_system_id: UUID | None = None,
    trajectory_id: UUID | None = None,
    severity: str | None = None,
    status: str | None = None,
    finding_type: str | None = None,
    agent_id: UUID | None = None,
    model_id: UUID | None = None,
    runtime_identity_id: UUID | None = None,
    department_id: UUID | None = None,
    member_id: UUID | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    _scope_findings_query(svc, tenant, ai_system_id)
    scope = {
        "agent_id": agent_id,
        "model_id": model_id,
        "runtime_identity_id": runtime_identity_id,
        "department_id": department_id,
        "member_id": member_id,
        "date_from": date_from,
        "date_to": date_to,
    }
    items = svc.list_findings(
        ai_system_id=ai_system_id,
        trajectory_id=trajectory_id,
        severity=severity,
        status=status,
        finding_type=finding_type,
        limit=limit,
        offset=offset,
        include_evidence=True,
        **scope,
    )
    total = svc.count_findings(
        ai_system_id=ai_system_id,
        trajectory_id=trajectory_id,
        severity=severity,
        status=status,
        finding_type=finding_type,
        include_evidence=True,
        **scope,
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/risk/findings/{finding_id}")
def get_finding(
    finding_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    row = svc.get_finding(finding_id)
    if not row:
        raise HTTPException(status_code=404, detail="Finding not found")
    allowed = ownership.scoped_system_ids(svc._db, tenant)
    if allowed is not None:
        system_id = row.get("ai_system_id")
        if system_id is None or UUID(str(system_id)) not in allowed:
            raise HTTPException(status_code=404, detail="Finding not found")
    return row


@router.get("/risk/signals")
def list_signals(
    ai_system_id: UUID | None = None,
    trajectory_id: UUID | None = None,
    runtime_identity_id: UUID | None = None,
    signal_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_signals(
        ai_system_id=ai_system_id,
        trajectory_id=trajectory_id,
        runtime_identity_id=runtime_identity_id,
        signal_type=signal_type,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/risk/states")
def list_risk_states(
    ai_system_id: UUID | None = None,
    monitoring_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_risk_states(
        ai_system_id=ai_system_id,
        monitoring_only=monitoring_only,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/risk/scoring/formula")
def risk_scoring_formula(
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Transparent severity weights and level thresholds (RAI-WP33)."""
    return svc.scoring_formula()


@router.get("/risk/attribution")
def risk_attribution(
    ai_system_id: UUID | None = None,
    limit: int = 20,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Agent/model/tool/data risk attribution rollup (RAI-WP33)."""
    return {
        "items": svc.top_risk_attribution(ai_system_id=ai_system_id, limit=limit),
        "limit": limit,
    }


@router.get("/risk/states/{state_id}/explanation")
def explain_risk_state(
    state_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Explainable score breakdown for a risk state (RAI-WP33)."""
    try:
        return svc.explain_risk_state(state_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/monitors")
def list_monitors(
    ai_system_id: UUID | None = None,
    status: str | None = "ACTIVE",
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_monitors(
        ai_system_id=ai_system_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/risk/monitor-rules")
def list_monitor_rules(
    ai_system_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return {"items": svc.list_monitor_rules(ai_system_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/risk/monitor-rules")
def create_monitor_rule(
    payload: MonitorRuleCreate,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.create_monitor_rule(
            **payload.model_dump(exclude_none=True),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/budgets")
def list_budgets(
    ai_system_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_budgets(
        ai_system_id=ai_system_id,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/risk/budgets/effective")
def list_effective_budgets(
    ai_system_id: UUID | None = None,
    agent_id: UUID | None = None,
    agent_version_id: UUID | None = None,
    runtime_identity_id: UUID | None = None,
    delegation_id: UUID | None = None,
    model: str | None = None,
    tool_id: UUID | None = None,
    tool_name: str | None = None,
    provider: str | None = None,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Return all budgets that would apply to the given governance context."""
    from rai_gateway.risk_intelligence.budget_scope import BudgetEvaluationContext

    ctx = BudgetEvaluationContext(
        ai_system_id=ai_system_id,
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        runtime_identity_id=runtime_identity_id,
        delegation_id=delegation_id,
        model=model,
        tool_id=tool_id,
        tool_name=tool_name,
        provider=provider,
    )
    return {"items": svc._budgets.effective_budgets(ctx)}


@router.get("/risk/budgets/scope-options")
def budget_scope_options(
    scope_type: str,
    ai_system_id: UUID | None = None,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    db: Session = Depends(get_db),
):
    """Records a budget can be scoped to (agents, models, tools...), per AI system."""
    from rai_gateway.risk_intelligence.budget_scope_options import list_scope_options

    return {
        "scope_type": scope_type.upper(),
        "ai_system_id": str(ai_system_id) if ai_system_id else None,
        "items": list_scope_options(
            db, scope_type=scope_type, ai_system_id=ai_system_id
        ),
    }


class BudgetPreviewRequest(BaseModel):
    ai_system_id: UUID | None = None
    runtime_identity_id: UUID | None = None
    agent_id: UUID | None = None
    agent_version_id: UUID | None = None
    delegation_id: UUID | None = None
    model_resource_id: UUID | None = None
    tool_id: UUID | None = None
    tool_name: str | None = None
    provider: str | None = None
    model: str | None = None
    environment: str | None = None
    parameters: dict[str, Any] | None = None
    amount: float | None = Field(default=None, ge=0)
    token_usage: float | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0)
    currency: str | None = None
    operation_kind: str | None = None


@router.post("/risk/budgets/preview")
def preview_budgets(
    payload: BudgetPreviewRequest,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Read-only dry run of the budget controls for one prospective operation."""
    return svc.preview_budgets(**payload.model_dump(exclude_none=True))


@router.post("/risk/budgets")
def create_budget(
    payload: BudgetCreate,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.create_budget(
            **payload.model_dump(exclude_none=True),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/risk/budgets/{budget_id}")
def get_budget(
    budget_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    row = svc.get_budget(budget_id)
    if not row:
        raise HTTPException(status_code=404, detail="Budget not found")
    return row


@router.get("/risk/budgets/{budget_id}/checks")
def list_budget_checks(
    budget_id: UUID,
    status: str | None = None,
    triggers_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.list_budget_checks(
            budget_id,
            status=status,
            triggers_only=triggers_only,
            limit=min(limit, 200),
            offset=offset,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/risk/budgets/{budget_id}")
def patch_budget(
    budget_id: UUID,
    payload: BudgetPatch,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.update_budget(
            budget_id,
            **payload.model_dump(exclude_none=True),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


class ReservationCorrection(BaseModel):
    actual_value: float = Field(..., ge=0, allow_inf_nan=False)
    reason: str = Field(..., min_length=3)


def _budget_service(db: Session):
    from rai_gateway.risk_intelligence.budgets import BudgetService

    return BudgetService(db)


@router.get("/risk/budgets/{budget_id}/ledger")
def list_budget_ledger(
    budget_id: UUID,
    limit: int = 100,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    db: Session = Depends(get_db),
):
    """Append-only ledger of every counter change for one budget."""
    svc = _budget_service(db)
    if not svc.get_budget(budget_id):
        raise HTTPException(status_code=404, detail="Budget not found")
    items, total = svc.list_ledger(
        budget_id, limit=max(1, min(limit, 500)), offset=max(0, offset)
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.get("/risk/budgets/{budget_id}/ledger/verify")
def verify_budget_ledger(
    budget_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    db: Session = Depends(get_db),
):
    """Re-derive every window from the ledger and report any mismatch."""
    from rai_gateway.models.risk_intelligence import RuntimeBudgetWindow

    svc = _budget_service(db)
    if not svc.get_budget(budget_id):
        raise HTTPException(status_code=404, detail="Budget not found")
    windows = (
        db.query(RuntimeBudgetWindow.id)
        .filter(RuntimeBudgetWindow.budget_id == budget_id)
        .all()
    )
    reports = [svc.verify_window(w.id) for w in windows]
    return {
        "budget_id": str(budget_id),
        "consistent": all(r["consistent"] for r in reports),
        "windows": reports,
    }


@router.get("/risk/budgets/{budget_id}/threshold-events")
def list_budget_threshold_events(
    budget_id: UUID,
    delivery_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    db: Session = Depends(get_db),
):
    """Deduplicated threshold/exceeded notifications with their delivery state."""
    svc = _budget_service(db)
    if not svc.get_budget(budget_id):
        raise HTTPException(status_code=404, detail="Budget not found")
    items, total = svc.list_threshold_events(
        budget_id,
        delivery_status=delivery_status,
        limit=max(1, min(limit, 500)),
        offset=max(0, offset),
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.post("/risk/budget-threshold-events/retry")
def retry_budget_threshold_events(
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    db: Session = Depends(get_db),
):
    """Retry undelivered threshold notifications (bounded attempts, idempotent)."""
    from rai_gateway.risk_intelligence.service import RiskIntelligenceService

    result = RiskIntelligenceService(db).deliver_threshold_events()
    db.commit()
    return result


@router.get("/risk/budget-reservations")
def list_budget_reservations(
    status: str | None = None,
    budget_id: UUID | None = None,
    limit: int = 100,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    db: Session = Depends(get_db),
):
    items, total = _budget_service(db).list_reservations(
        status=status,
        budget_id=budget_id,
        limit=max(1, min(limit, 500)),
        offset=max(0, offset),
    )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


@router.post("/risk/budget-reservations/{reservation_id}/correct")
def correct_budget_reservation(
    reservation_id: UUID,
    payload: ReservationCorrection,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    db: Session = Depends(get_db),
):
    """Audited resolution of a PENDING_RECONCILIATION hold.

    The actor is the authenticated principal, never a request field.
    """
    from rai_gateway.core.observability import generate_trace_id, log_admin_audit

    try:
        result = _budget_service(db).correct_pending_reservation(
            reservation_id,
            actual_value=payload.actual_value,
            actor=tenant.user_id,
            reason=payload.reason,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=tenant.user_id,
        actor_role="rai_officer",
        action="budget.reservation_corrected",
        target={
            "reservation_id": str(reservation_id),
            "actual_value": payload.actual_value,
            "reason": payload.reason,
        },
    )
    db.commit()
    return result


@router.post("/risk/budget-reservations/expire")
def expire_budget_reservations(
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    db: Session = Depends(get_db),
):
    """Run the expiry sweep: stale holds become PENDING_RECONCILIATION."""
    expired = _budget_service(db).expire_stale_reservations()
    db.commit()
    return {"expired": len(expired), "items": expired}


@router.get("/risk/anomalies")
def list_anomalies(
    ai_system_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_anomalies(
        ai_system_id=ai_system_id,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.get("/risk/anomaly-rules")
def anomaly_rules_catalog(
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Catalog of deterministic threshold/frequency anomaly rules (RAI-WP35)."""
    return svc.list_anomaly_rules()


@router.post("/risk/anomaly-rules/evaluate")
def evaluate_anomaly_rules(
    payload: AnomalyEvaluateRequest,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    """Evaluate behavior-channel threshold rules; recommendations stay draft-only."""
    try:
        return svc.evaluate_anomaly_rules(
            ai_system_id=payload.ai_system_id,
            rule_ids=payload.rule_ids,
            emit_recommendations=payload.emit_recommendations,
            dry_run=payload.dry_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/risk/emergency/ai-systems/{system_id}/stop")
def emergency_stop_ai_system(
    system_id: UUID,
    payload: EmergencySuspendRequest,
    tenant: TenantContext = Depends(require_permission("risk:emergency")),
    db: Session = Depends(get_db),
):
    """Authoritative emergency stop: STOPPED system + suspend identities + deny overlay."""
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Confirmation required: set confirm=true with a reason",
        )
    from rai_gateway.core.observability import generate_trace_id, log_admin_audit
    from rai_gateway.models.registry import AISystem
    from rai_gateway.risk_intelligence.domain import (
        InterventionAuthorizationMode,
        InterventionEffect,
        InterventionStatus,
        RiskScopeType,
        RiskSeverity,
    )
    from rai_gateway.risk_intelligence.intervention import InterventionService
    from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository

    actor = tenant.user_id
    system = (
        db.query(AISystem)
        .filter(
            AISystem.id == system_id,
        )
        .first()
    )
    if not system:
        raise HTTPException(status_code=404, detail="AI system not found")

    repo = RiskIntelligenceRepository(db)
    intervention = repo.create_intervention(
        trajectory_id=None,
        ai_system_id=system_id,
        scope_type=RiskScopeType.AI_SYSTEM.value,
        scope_id=str(system_id),
        effect=InterventionEffect.EMERGENCY_STOP.value,
        reason=payload.reason,
        risk_level=RiskSeverity.CRITICAL.value,
        confidence=1.0,
        triggering_signal_ids=[],
        policy_rule_ids=[],
        finding_id=None,
        status=InterventionStatus.PENDING_CONFIRMATION.value,
        authorization_mode=InterventionAuthorizationMode.HUMAN_CONFIRM_HIGH_CRITICAL.value,
        automatic=False,
        explanation={"source": "emergency_api", "actor": actor},
    )
    executed = InterventionService(db).confirm_intervention(
        intervention.id, executed_by=actor
    )
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=actor,
        actor_role="rai_officer",
        action="ai_system.emergency_stopped",
        target={
            "ai_system_id": str(system_id),
            "intervention_id": str(executed.id),
            "reason": payload.reason,
        },
    )
    db.commit()
    db.refresh(system)
    return {
        "ai_system_id": str(system_id),
        "status": system.status,
        "intervention_id": str(executed.id),
        "intervention_status": executed.status,
        "reason": payload.reason,
    }


@router.post("/risk/emergency/runtime-identities/{identity_id}/suspend")
def emergency_suspend_runtime_identity(
    identity_id: UUID,
    payload: EmergencySuspendRequest,
    tenant: TenantContext = Depends(require_permission("risk:emergency")),
    db: Session = Depends(get_db),
):
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Confirmation required: set confirm=true with a reason",
        )
    from rai_gateway.core.observability import generate_trace_id, log_admin_audit
    from rai_gateway.evidence.domain import EvidenceEventType, EvidenceSourceType
    from rai_gateway.identity.errors import IdentityError
    from rai_gateway.identity.service import RuntimeIdentityService
    from rai_gateway.risk_intelligence.evidence_projection import (
        project_operational_event,
    )

    actor = tenant.user_id
    try:
        identity = RuntimeIdentityService(db).suspend_runtime_identity(
            identity_id,
            updated_by=actor,
            reason=payload.reason,
        )
    except IdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    project_operational_event(
        db,
        event_type=EvidenceEventType.RUNTIME_IDENTITY_SUSPENDED.value,
        source_type=EvidenceSourceType.RAI_AUTHORITATIVE.value,
        payload={
            "runtime_identity_id": str(identity_id),
            "reason": payload.reason,
            "actor": actor,
            "previous_status": "ACTIVE",
            "new_status": "SUSPENDED",
        },
        runtime_identity_id=identity_id,
    )
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=actor,
        actor_role="rai_officer",
        action="runtime_identity.emergency_suspended",
        target={
            "runtime_identity_id": str(identity_id),
            "reason": payload.reason,
        },
    )
    db.commit()
    return {
        "id": str(identity.id),
        "status": identity.status,
        "reason": payload.reason,
    }


@router.post("/risk/emergency/runtime-identities/{identity_id}/reactivate")
def emergency_reactivate_runtime_identity(
    identity_id: UUID,
    payload: EmergencyReactivateRequest,
    tenant: TenantContext = Depends(require_permission("risk:emergency")),
    db: Session = Depends(get_db),
):
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Confirmation required: set confirm=true with a reason",
        )
    from rai_gateway.core.observability import generate_trace_id, log_admin_audit
    from rai_gateway.evidence.domain import EvidenceEventType, EvidenceSourceType
    from rai_gateway.identity.errors import IdentityError
    from rai_gateway.identity.service import RuntimeIdentityService
    from rai_gateway.risk_intelligence.evidence_projection import (
        project_operational_event,
    )

    actor = tenant.user_id
    try:
        identity = RuntimeIdentityService(db).activate_runtime_identity(
            identity_id,
            updated_by=actor,
            reason=payload.reason,
        )
    except IdentityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    project_operational_event(
        db,
        event_type=EvidenceEventType.RUNTIME_IDENTITY_REACTIVATED.value,
        source_type=EvidenceSourceType.RAI_AUTHORITATIVE.value,
        payload={
            "runtime_identity_id": str(identity_id),
            "reason": payload.reason,
            "actor": actor,
            "previous_status": "SUSPENDED",
            "new_status": "ACTIVE",
        },
        runtime_identity_id=identity_id,
    )
    log_admin_audit(
        trace_id=generate_trace_id(),
        actor_user_id=actor,
        actor_role="rai_officer",
        action="runtime_identity.emergency_reactivated",
        target={
            "runtime_identity_id": str(identity_id),
            "reason": payload.reason,
        },
    )
    db.commit()
    return {
        "id": str(identity.id),
        "status": identity.status,
        "reason": payload.reason,
    }


@router.get("/risk/interventions")
def list_interventions(
    ai_system_id: UUID | None = None,
    trajectory_id: UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_interventions(
        ai_system_id=ai_system_id,
        trajectory_id=trajectory_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/risk/interventions/{intervention_id}/confirm")
def confirm_intervention(
    intervention_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:intervene")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.confirm_intervention(
            intervention_id,
            actor=tenant.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/risk/interventions/{intervention_id}/cancel")
def cancel_intervention(
    intervention_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:intervene")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.cancel_intervention(
            intervention_id,
            actor=tenant.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/recommendations")
def list_recommendations(
    ai_system_id: UUID | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    tenant: TenantContext = Depends(require_permission("risk:recommendations")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    items = svc.list_recommendations(
        ai_system_id=ai_system_id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "limit": limit, "offset": offset}


@router.post("/risk/recommendations/scan")
def scan_recommendations(
    ai_system_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return {"items": svc.scan_recommendations(ai_system_id)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/risk/recommendations/{recommendation_id}/accept")
def accept_recommendation(
    recommendation_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:recommendations")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.accept_recommendation(
            recommendation_id,
            actor=tenant.user_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/risk/recommendations/{recommendation_id}/dismiss")
def dismiss_recommendation(
    recommendation_id: UUID,
    reject: bool = False,
    tenant: TenantContext = Depends(require_permission("risk:recommendations")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.dismiss_recommendation(
            recommendation_id,
            reject=reject,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/risk/trajectories/{trajectory_id}")
def trajectory_risk(
    trajectory_id: UUID,
    tenant: TenantContext = Depends(require_permission("risk:read")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    return svc.trajectory_risk(trajectory_id)


@router.get("/content-evaluator/config")
def get_evaluator_config(
    ai_system_id: UUID | None = None,
    tenant: TenantContext = Depends(require_permission("content_evaluator:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.get_evaluator_config(ai_system_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/content-evaluator/config")
def upsert_evaluator_config(
    payload: EvaluatorConfigUpsert,
    tenant: TenantContext = Depends(require_permission("content_evaluator:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.upsert_evaluator_config(
            **payload.model_dump(),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/content-evaluator/evaluate")
def evaluate_content(
    payload: ContentEvaluateRequest,
    tenant: TenantContext = Depends(require_permission("risk:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.evaluate_content(
            **payload.model_dump(),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/content-evaluator/test")
def test_evaluate_content(
    payload: ContentTestRequest,
    tenant: TenantContext = Depends(require_permission("content_evaluator:manage")),
    svc: RiskIntelligenceService = Depends(_svc),
):
    try:
        return svc.test_evaluate_content(
            **payload.model_dump(),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/agent-versions/{version_id}/risk-governance")
def version_risk_governance(
    version_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("risk:read")),
):
    """Approved-assessment baseline beside observed (cumulative + recent) risk."""
    from rai_gateway.models.registry import Agent, AgentVersion
    from rai_gateway.risk_intelligence.review_bridge import version_risk_summary

    version = db.query(AgentVersion).filter(AgentVersion.id == version_id).first()
    agent = (
        db.query(Agent).filter(Agent.id == version.agent_id).first()
        if version
        else None
    )
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent version not found")
    _scope(db, tenant, agent.ai_system_id)
    return version_risk_summary(
        db, ai_system_id=agent.ai_system_id, agent_version_id=version_id
    )


def _scope(db: Session, tenant: TenantContext, system_id: UUID) -> None:
    """Owner scope as an HTTP 404 (never a 500, never disclosing other systems)."""
    from rai_gateway.registry.errors import NotFoundError

    try:
        ownership.assert_system_access(db, tenant, system_id)
    except NotFoundError as exc:
        raise HTTPException(
            status_code=404, detail={"error": exc.error_code, "message": exc.message}
        ) from exc


class ReviewRulesBody(BaseModel):
    rules: dict[str, Any]
    reason: str


def _rules_view(db: Session, system_id: UUID | None) -> dict[str, Any]:
    from rai_gateway.risk_intelligence.review_bridge import RULES_REVISION
    from rai_gateway.risk_intelligence.review_rules import effective_rules

    rules, revision = effective_rules(db, system_id)
    return {
        "ai_system_id": str(system_id) if system_id else None,
        "defaults_revision": RULES_REVISION,
        "override_revision": revision,
        "rules": {
            "level_crossing": list(rules.level_crossing),
            "finding_min_severity": rules.finding_min_severity,
            "repeat_min_severity": rules.repeat_min_severity,
            "repeat_threshold": rules.repeat_threshold,
            "repeat_window_days": rules.repeat_window_days,
            "intervention_effects": sorted(rules.intervention_effects),
        },
    }


def _put_rules(db, tenant, system_id, body):
    from rai_gateway.risk_intelligence.review_rules import InvalidRulesError, set_rules

    try:
        set_rules(
            db,
            ai_system_id=system_id,
            overrides=body.rules,
            reason=body.reason,
            actor=tenant.principal.user_id or tenant.principal.email,
        )
    except InvalidRulesError as exc:
        raise HTTPException(
            status_code=422,
            detail={"error": "INVALID_REVIEW_RULES", "message": str(exc)},
        ) from exc
    return _rules_view(db, system_id)


@router.get("/ai-systems/{system_id}/risk-review-rules")
def get_system_review_rules(
    system_id: UUID,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("risk:read")),
):
    _scope(db, tenant, system_id)
    return _rules_view(db, system_id)


@router.put("/ai-systems/{system_id}/risk-review-rules")
def put_system_review_rules(
    system_id: UUID,
    body: ReviewRulesBody,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("risk:manage")),
):
    """Append an audited rules revision for one system (never edits history)."""
    _scope(db, tenant, system_id)
    return _put_rules(db, tenant, system_id, body)


@router.get("/risk-review-rules")
def get_default_review_rules(
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("risk:read")),
):
    return _rules_view(db, None)


@router.put("/risk-review-rules")
def put_default_review_rules(
    body: ReviewRulesBody,
    db: Session = Depends(get_db),
    tenant: TenantContext = Depends(require_permission("risk:manage")),
):
    """Organization-wide default; owner-scoped callers may not change it."""
    if ownership.is_owner_scoped(tenant):
        raise HTTPException(
            status_code=404, detail={"error": "NOT_FOUND", "message": "Not found"}
        )
    return _put_rules(db, tenant, None, body)
