"""Policy-driven approval routing, role enforcement, and match uniqueness."""

from __future__ import annotations

from uuid import uuid4

import pytest

from rai_gateway.approval.authorization import ApproverContext
from rai_gateway.approval.consumption import ApprovalConsumptionService
from rai_gateway.approval.domain import (
    ApprovalDenialCode,
    ApprovalStatus,
    ProposedAction,
)
from rai_gateway.approval.errors import ApprovalConflictError, ApprovalDeniedError
from rai_gateway.approval.plan import ApprovalPlanService
from rai_gateway.approval.presentation import evaluate_viewer_capabilities
from rai_gateway.approval.service import ApprovalService
from rai_gateway.core.config import settings
from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.service import PolicyCollectionService


def _authority(db_session, stack):
    return ApprovalConsumptionService(db_session).resolve_authority_for_identity(
        stack["identity"].id,
        stack["delegation"].id,
    )


def _create_hold(db_session, stack, *, parameters=None, key=None):
    return ApprovalService(db_session).find_or_create_pending_request(
        _authority(db_session, stack),
        integration_type="mcp",
        integration_id=stack["mcp"].id,
        tool_id=stack["tool"].id,
        target_type="PurchaseOrder",
        parameters=parameters or {"amount": 250000, "currency": "EGP"},
        created_by="runtime",
        runtime_idempotency_key=key,
    )


def test_policy_role_routes_automatic_hold_to_configured_stage(
    db_session, approval_stack
):
    PolicyCollectionService(db_session).create_tool_rule(
        approval_stack["system"].id,
        title="High value requires finance",
        tool_id=approval_stack["tool"].id,
        mcp_server_id=approval_stack["mcp"].id,
        effect=PolicyEffect.REQUIRE_APPROVAL.value,
        required_approver_role="Finance",
        actor="tester",
    )
    request = _create_hold(db_session, approval_stack)
    plan = ApprovalPlanService(db_session).get_plan_for_request(request.id)
    assert request.required_approver_role == "business_approver"
    assert plan is not None
    assert plan.stages[0].required_roles == ["business_approver"]

    with pytest.raises(ApprovalDeniedError) as exc:
        ApprovalService(db_session).approve(
            request.id,
            approver=ApproverContext(actor="officer", role="rai_officer"),
        )
    assert exc.value.reason == ApprovalDenialCode.APPROVAL_STAGE_ROLE_MISMATCH.value

    approved = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="fin", role="business_approver"),
    )
    assert approved.status == ApprovalStatus.APPROVED.value


def test_wrong_role_cannot_approve_even_with_generic_permission(
    db_session, approval_stack
):
    PolicyCollectionService(db_session).create_tool_rule(
        approval_stack["system"].id,
        title="Business approval",
        tool_id=approval_stack["tool"].id,
        mcp_server_id=approval_stack["mcp"].id,
        effect=PolicyEffect.REQUIRE_APPROVAL.value,
        required_approver_role="business_approver",
        actor="tester",
    )
    request = _create_hold(db_session, approval_stack)
    caps = evaluate_viewer_capabilities(
        request,
        db=db_session,
        actor="officer",
        role="rai_officer",
    )
    assert caps["can_approve"] is False
    with pytest.raises(ApprovalDeniedError):
        ApprovalService(db_session).approve(
            request.id,
            approver=ApproverContext(actor="officer", role="rai_officer"),
        )


def test_multiple_policy_roles_require_every_stage(db_session, approval_stack):
    svc = PolicyCollectionService(db_session)
    svc.create_tool_rule(
        approval_stack["system"].id,
        title="Business gate",
        tool_id=approval_stack["tool"].id,
        mcp_server_id=approval_stack["mcp"].id,
        effect=PolicyEffect.REQUIRE_APPROVAL.value,
        required_approver_role="business_approver",
        actor="tester",
    )
    svc.create_tool_rule(
        approval_stack["system"].id,
        title="Finance gate",
        tool_id=approval_stack["tool"].id,
        mcp_server_id=approval_stack["mcp"].id,
        effect=PolicyEffect.REQUIRE_APPROVAL.value,
        required_approver_role="rai_officer",
        actor="tester",
    )
    request = _create_hold(db_session, approval_stack)
    plan = ApprovalPlanService(db_session).get_plan_for_request(request.id)
    roles = [stage.required_roles[0] for stage in plan.stages]
    assert roles == ["business_approver", "rai_officer"]

    first = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="biz", role="business_approver"),
    )
    assert first.status == ApprovalStatus.PENDING.value
    final = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="officer", role="rai_officer"),
    )
    assert final.status == ApprovalStatus.APPROVED.value


def test_missing_fallback_holds_fail_closed(
    db_session, approval_stack, test_organization, monkeypatch
):
    monkeypatch.setattr(settings, "approval_fallback_approver_role", None)
    test_organization.approval_fallback_approver_role = None
    db_session.commit()
    request = _create_hold(db_session, approval_stack)
    assert request.routing_error
    assert ApprovalPlanService(db_session).get_plan_for_request(request.id) is None
    with pytest.raises(ApprovalDeniedError) as exc:
        ApprovalService(db_session).approve(
            request.id,
            approver=ApproverContext(actor="manager", role="business_approver"),
        )
    assert exc.value.reason == ApprovalDenialCode.APPROVAL_ROUTING_UNRESOLVED.value


def test_distinct_idempotency_keys_do_not_reuse_same_digest(db_session, approval_stack):
    first = _create_hold(db_session, approval_stack, key=f"op-{uuid4().hex}")
    second = _create_hold(db_session, approval_stack, key=f"op-{uuid4().hex}")
    assert first.id != second.id
    assert first.action_digest == second.action_digest


def test_digest_only_match_fails_closed_when_ambiguous(db_session, approval_stack):
    first = _create_hold(db_session, approval_stack, key=f"op-{uuid4().hex}")
    second = _create_hold(db_session, approval_stack, key=f"op-{uuid4().hex}")
    svc = ApprovalService(db_session)
    for request in (first, second):
        svc.approve(
            request.id,
            approver=ApproverContext(actor="manager", role="business_approver"),
        )
    with pytest.raises(ApprovalConflictError):
        _create_hold(db_session, approval_stack)

    authority = _authority(db_session, approval_stack)
    action = ProposedAction.from_dict(first.canonical_action_payload)
    result = ApprovalConsumptionService(db_session).consume(authority, action)
    assert result.allowed is False
    assert result.reason == ApprovalDenialCode.APPROVAL_AMBIGUOUS_MATCH


def test_viewer_capabilities_hide_duplicate_vote(db_session, approval_stack):
    request = ApprovalService(db_session).create_request(
        _authority(db_session, approval_stack),
        integration_type="mcp",
        integration_id=approval_stack["mcp"].id,
        tool_id=approval_stack["tool"].id,
        parameters={"amount": 10},
        created_by="ahmed",
        force=True,
        stages=[
            {
                "name": "Board",
                "mode": "QUORUM",
                "required_roles": ["business_approver", "rai_officer"],
                "quorum_count": 2,
            }
        ],
    )
    ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="same", role="business_approver"),
    )
    db_session.refresh(request)
    caps = evaluate_viewer_capabilities(
        request,
        db=db_session,
        actor="same",
        role="rai_officer",
    )
    assert caps["can_approve"] is False
    assert caps["decision_block_reason"] == (
        ApprovalDenialCode.APPROVAL_DUPLICATE_STAGE_APPROVER.value
    )
