"""Shared non-mutating approval decision checks for UI and mutations."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from rai_gateway.approval.authorization import (
    ApproverAuthorizationService,
    ApproverContext,
)
from rai_gateway.approval.domain import ApprovalDenialCode, ApprovalStatus
from rai_gateway.approval.errors import ApprovalDeniedError
from rai_gateway.approval.plan import ApprovalPlanService
from rai_gateway.approval.routing import normalize_approver_role
from rai_gateway.models.approval import ApprovalRequest, ApprovalStageDecision


@dataclass
class DecisionCapability:
    can_approve: bool
    can_reject: bool
    reason: str | None = None


def evaluate_approver_decision(
    db: Session,
    request: ApprovalRequest,
    approver: ApproverContext,
    *,
    for_reject: bool = False,
) -> None:
    """Raise ApprovalDeniedError when the actor cannot decide this request."""

    if request.status != ApprovalStatus.PENDING.value:
        raise ApprovalDeniedError(
            ApprovalDenialCode.INVALID_TRANSITION,
            f"Approval request is {request.status}",
        )
    if getattr(request, "routing_error", None):
        raise ApprovalDeniedError(
            ApprovalDenialCode.APPROVAL_ROUTING_UNRESOLVED,
            request.routing_error,
        )

    auth = ApproverAuthorizationService(db)
    if for_reject:
        auth.authorize_reject(request, approver)
    else:
        auth.authorize_approve(request, approver)

    plans = ApprovalPlanService(db)
    plan = plans.get_plan_for_request(request.id)
    if plan is not None:
        stage = plans.active_stage(plan)
        plans.authorize_stage_role(stage, approver)
        if not for_reject:
            plans.check_cross_stage_sod(plan, approver.actor, current_stage_id=stage.id)
            existing = (
                db.query(ApprovalStageDecision)
                .filter(
                    ApprovalStageDecision.stage_id == stage.id,
                    ApprovalStageDecision.decided_by == approver.actor,
                )
                .first()
            )
            if existing:
                raise ApprovalDeniedError(
                    ApprovalDenialCode.APPROVAL_DUPLICATE_STAGE_APPROVER,
                    "Approver already recorded a decision on this stage",
                )
            if str(stage.mode).upper() == "SEQUENTIAL":
                plans.check_sequential_order(stage, approver.role)
        return

    required = normalize_approver_role(getattr(request, "required_approver_role", None))
    if required:
        actor_role = normalize_approver_role(approver.role)
        if actor_role != required:
            raise ApprovalDeniedError(
                ApprovalDenialCode.APPROVAL_STAGE_ROLE_MISMATCH,
                f"Approval requires role '{required}'",
            )


def probe_decision_capability(
    db: Session,
    request: ApprovalRequest,
    approver: ApproverContext | None,
) -> DecisionCapability:
    if request.status != ApprovalStatus.PENDING.value:
        reason = (
            "APPROVED_AWAITING_EXECUTION"
            if request.status == ApprovalStatus.APPROVED.value
            else f"TERMINAL_{request.status}"
        )
        return DecisionCapability(False, False, reason)
    if approver is None:
        return DecisionCapability(False, False, "VIEWER_NOT_AUTHENTICATED")

    can_approve = False
    can_reject = False
    reason: str | None = None
    try:
        evaluate_approver_decision(db, request, approver, for_reject=False)
        can_approve = True
        can_reject = True
    except ApprovalDeniedError as exc:
        reason = exc.reason
        try:
            evaluate_approver_decision(db, request, approver, for_reject=True)
            can_reject = True
        except ApprovalDeniedError:
            pass
    return DecisionCapability(can_approve, can_reject, None if can_approve else reason)
