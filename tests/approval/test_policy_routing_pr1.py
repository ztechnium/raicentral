"""PR1: policy-driven approval routing, shared capabilities, and matching."""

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
from rai_gateway.models.policy_engine import PolicyCollection, ToolRule


def _authority(db_session, stack):
    return ApprovalConsumptionService(db_session).resolve_authority_for_identity(
        stack["identity"].id,
        stack["delegation"].id,
    )


def _add_approval_rule(db_session, stack, *, role: str, title: str) -> ToolRule:
    collection = (
        db_session.query(PolicyCollection)
        .filter(PolicyCollection.ai_system_id == stack["system"].id)
        .first()
    )
    if collection is None:
        collection = PolicyCollection(
            ai_system_id=stack["system"].id,
            name="Routing policies",
        )
        db_session.add(collection)
        db_session.flush()
    rule = ToolRule(
        policy_collection_id=collection.id,
        title=title,
        tool_id=stack["tool"].id,
        effect="REQUIRE_APPROVAL",
        enabled=True,
        required_approver_role=role,
    )
    db_session.add(rule)
    db_session.commit()
    return rule


def _create_runtime_hold(
    db_session, stack, *, key: str | None = None, amount: int = 100
):
    svc = ApprovalService(db_session)
    return svc.find_or_create_pending_request(
        _authority(db_session, stack),
        integration_type="mcp",
        integration_id=stack["mcp"].id,
        tool_id=stack["tool"].id,
        target_type="Customer",
        target_identifier="CUST-1",
        parameters={"amount": amount},
        created_by="runtime",
        runtime_idempotency_key=key,
    )


def test_policy_role_attaches_stage_and_blocks_wrong_role(db_session, approval_stack):
    _add_approval_rule(
        db_session, approval_stack, role="business_approver", title="Finance hold"
    )
    request = _create_runtime_hold(db_session, stack=approval_stack)
    plan = ApprovalPlanService(db_session).get_plan_for_request(request.id)
    assert plan is not None
    assert plan.stages[0].required_roles == ["business_approver"]
    assert request.required_approver_role == "business_approver"

    with pytest.raises(ApprovalDeniedError) as exc:
        ApprovalService(db_session).approve(
            request.id,
            approver=ApproverContext(actor="officer", role="rai_officer"),
        )
    assert exc.value.reason == ApprovalDenialCode.APPROVAL_STAGE_ROLE_MISMATCH.value

    approved = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="biz", role="business_approver"),
    )
    assert approved.status == ApprovalStatus.APPROVED.value


def test_multiple_require_approval_rules_need_every_role(db_session, approval_stack):
    _add_approval_rule(
        db_session, approval_stack, role="business_approver", title="Business hold"
    )
    _add_approval_rule(db_session, approval_stack, role="rai_officer", title="RAI hold")
    request = _create_runtime_hold(db_session, stack=approval_stack)
    plan = ApprovalPlanService(db_session).get_plan_for_request(request.id)
    assert plan is not None
    roles = [stage.required_roles[0] for stage in plan.stages]
    assert roles == ["business_approver", "rai_officer"]

    mid = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="biz", role="business_approver"),
    )
    assert mid.status == ApprovalStatus.PENDING.value
    done = ApprovalService(db_session).approve(
        request.id,
        approver=ApproverContext(actor="officer", role="rai_officer"),
    )
    assert done.status == ApprovalStatus.APPROVED.value


def test_viewer_capabilities_match_duplicate_and_sequence_rules(
    db_session, approval_stack
):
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


def test_new_idempotency_key_does_not_reuse_digest_match(db_session, approval_stack):
    first = _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=50
    )
    second = _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=50
    )
    assert first.id != second.id
    assert first.action_digest == second.action_digest


def test_independent_digest_change_does_not_cancel_unrelated_plan(
    db_session, approval_stack
):
    first = ApprovalService(db_session).create_request(
        _authority(db_session, approval_stack),
        integration_type="mcp",
        integration_id=approval_stack["mcp"].id,
        tool_id=approval_stack["tool"].id,
        parameters={"amount": 100},
        created_by="ahmed",
        force=True,
        stages=[
            {
                "name": "Owner",
                "mode": "QUORUM",
                "required_roles": ["business_approver"],
                "quorum_count": 1,
            }
        ],
    )
    second = ApprovalService(db_session).create_request(
        _authority(db_session, approval_stack),
        integration_type="mcp",
        integration_id=approval_stack["mcp"].id,
        tool_id=approval_stack["tool"].id,
        parameters={"amount": 999},
        created_by="ahmed",
        force=True,
        stages=[
            {
                "name": "Owner",
                "mode": "QUORUM",
                "required_roles": ["business_approver"],
                "quorum_count": 1,
            }
        ],
    )
    db_session.refresh(first)
    plan = ApprovalPlanService(db_session).get_plan_for_request(first.id)
    assert first.action_digest != second.action_digest
    assert first.status == ApprovalStatus.PENDING.value
    assert plan.status == "IN_PROGRESS"


def test_manual_stages_cannot_drop_policy_role(db_session, approval_stack):
    _add_approval_rule(
        db_session, approval_stack, role="rai_officer", title="Officer required"
    )
    with pytest.raises(ApprovalDeniedError) as exc:
        ApprovalService(db_session).create_request(
            _authority(db_session, approval_stack),
            integration_type="mcp",
            integration_id=approval_stack["mcp"].id,
            tool_id=approval_stack["tool"].id,
            parameters={"amount": 12},
            created_by="ahmed",
            force=True,
            stages=[
                {
                    "name": "Business only",
                    "mode": "QUORUM",
                    "required_roles": ["business_approver"],
                    "quorum_count": 1,
                }
            ],
        )
    assert "APPROVAL_PLAN_WEAKENS_POLICY" in str(exc.value.reason) or (
        exc.value.reason == "APPROVAL_PLAN_WEAKENS_POLICY"
    )


def test_ambiguous_digest_consume_fails_closed(db_session, approval_stack):
    first = _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=77
    )
    second = _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=77
    )
    svc = ApprovalService(db_session)
    svc.approve(
        first.id, approver=ApproverContext(actor="biz-a", role="business_approver")
    )
    svc.approve(
        second.id, approver=ApproverContext(actor="biz-b", role="business_approver")
    )
    authority = _authority(db_session, approval_stack)
    action = ProposedAction.from_dict(first.canonical_action_payload)
    result = ApprovalConsumptionService(db_session).consume(authority, action)
    assert result.allowed is False
    assert result.reason == ApprovalDenialCode.APPROVAL_AMBIGUOUS_MATCH


def test_digest_only_hold_without_key_conflicts_when_ambiguous(
    db_session, approval_stack
):
    _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=33
    )
    _create_runtime_hold(
        db_session, approval_stack, key=f"idem-{uuid4().hex}", amount=33
    )
    with pytest.raises(ApprovalConflictError):
        _create_runtime_hold(db_session, approval_stack, amount=33)
