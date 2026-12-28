"""RAI-WP01 enforcement correctness: ALLOW/DENY/APPROVAL/tamper/side effects/TOCTOU."""

from __future__ import annotations

from rai_gateway.approval.authorization import ApproverContext
from rai_gateway.approval.consumption import ApprovalConsumptionService
from rai_gateway.approval.domain import ApprovalStatus
from rai_gateway.approval.service import ApprovalService
from rai_gateway.identity.service import DelegationService, RuntimeIdentityService
from rai_gateway.policy.domain import PolicyEffect
from rai_gateway.policy.service import PolicyCollectionService
from rai_gateway.registry.domain import AgentStatus
from rai_gateway.registry.service import RegistryService
from rai_gateway.runtime_enforcement.adapters.base import RuntimeAdapterRegistry
from rai_gateway.runtime_enforcement.domain import (
    EnforcementDecisionType,
    ExecutionStatus,
    RuntimeActionRequest,
    RuntimeActionTarget,
    RuntimeEnforcementReasonCode,
)
from rai_gateway.runtime_enforcement.service import RuntimeEnforcementService
from runtime_enforcement.fakes import FakeAdapter


def _request(stack, **kwargs) -> RuntimeActionRequest:
    defaults = {
        "integration_type": "mcp",
        "integration_id": stack["mcp"].id,
        "tool_id": stack["submit_tool"].id,
        "target": RuntimeActionTarget(type="PurchaseOrder"),
        "parameters": {"supplier": "SUP-104", "amount": 50000, "currency": "EGP"},
        "delegation_id": stack["delegation"].id,
    }
    defaults.update(kwargs)
    return RuntimeActionRequest(**defaults)


def _svc(db_session, fake_adapter: FakeAdapter) -> RuntimeEnforcementService:
    registry = RuntimeAdapterRegistry([fake_adapter])
    return RuntimeEnforcementService(db_session, adapter_registry=registry)


def _require_approval_rule(db_session, stack) -> None:
    PolicyCollectionService(db_session).create_tool_rule(
        stack["system"].id,
        title="High Value PO",
        tool_id=stack["submit_tool"].id,
        mcp_server_id=stack["mcp"].id,
        effect=PolicyEffect.REQUIRE_APPROVAL.value,
        required_approver_role="business_approver",
        conditions=[
            {
                "parameter_path": "amount",
                "operator": "gte",
                "value_type": "number",
                "value": 100000,
            }
        ],
        actor="tester",
    )


def _approved_high_value(db_session, stack):
    authority = ApprovalConsumptionService(db_session).resolve_authority_for_identity(
        stack["identity"].id,
        stack["delegation"].id,
    )
    approval = ApprovalService(db_session).create_request(
        authority,
        integration_type="mcp",
        integration_id=stack["mcp"].id,
        tool_id=stack["submit_tool"].id,
        target_type="PurchaseOrder",
        parameters={"supplier": "SUP-104", "amount": 150000, "currency": "EGP"},
        created_by="ahmed",
        force=True,
    )
    ApprovalService(db_session).approve(
        approval.id,
        approver=ApproverContext(actor="manager", role="admin"),
    )
    return approval


def _mutate_before_revalidation(svc, mutate) -> None:
    """Change governance state after earlier checks pass, before TOCTOU revalidation."""
    original = svc._revalidate_critical_state

    def _wrapped(authority):
        mutate()
        return original(authority)

    svc._revalidate_critical_state = _wrapped  # type: ignore[method-assign]


def test_wp01_allow_executes_once(db_session, runtime_stack, fake_adapter) -> None:
    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(runtime_stack),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is True
    assert result.effect == EnforcementDecisionType.ALLOW.value
    assert result.execution_status == ExecutionStatus.SUCCEEDED.value
    assert result.execution_attempted is True
    assert fake_adapter.invocation_count == 1


def test_wp01_policy_deny_zero_side_effects(
    db_session, runtime_stack, fake_adapter
) -> None:
    PolicyCollectionService(db_session).create_tool_rule(
        runtime_stack["system"].id,
        title="Deny delete",
        tool_id=runtime_stack["delete_tool"].id,
        mcp_server_id=runtime_stack["mcp"].id,
        effect=PolicyEffect.DENY.value,
        actor="tester",
    )
    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(runtime_stack, tool_id=runtime_stack["delete_tool"].id),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert result.reason_code == RuntimeEnforcementReasonCode.POLICY_DENIED.value
    assert result.execution_attempted is False
    assert fake_adapter.invocation_count == 0


def test_wp01_approval_required_zero_side_effects(
    db_session, runtime_stack, fake_adapter
) -> None:
    _require_approval_rule(db_session, runtime_stack)
    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(
            runtime_stack,
            parameters={"supplier": "SUP-104", "amount": 150000, "currency": "EGP"},
        ),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert result.effect == EnforcementDecisionType.REQUIRE_APPROVAL.value
    assert result.reason_code == RuntimeEnforcementReasonCode.APPROVAL_REQUIRED.value
    assert fake_adapter.invocation_count == 0


def test_wp01_action_bound_approval_consumes_and_executes(
    db_session, runtime_stack, fake_adapter
) -> None:
    _require_approval_rule(db_session, runtime_stack)
    approval = _approved_high_value(db_session, runtime_stack)
    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(
            runtime_stack,
            parameters={"supplier": "SUP-104", "amount": 150000, "currency": "EGP"},
            approval_request_id=approval.id,
        ),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is True
    assert result.approval_consumed is True
    assert fake_adapter.invocation_count == 1
    db_session.refresh(approval)
    assert approval.status == ApprovalStatus.CONSUMED.value


def test_wp01_tampered_parameters_deny_zero_side_effects(
    db_session, runtime_stack, fake_adapter
) -> None:
    _require_approval_rule(db_session, runtime_stack)
    approval = _approved_high_value(db_session, runtime_stack)
    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(
            runtime_stack,
            parameters={"supplier": "SUP-104", "amount": 250000, "currency": "EGP"},
            approval_request_id=approval.id,
        ),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert result.reason_code in {
        RuntimeEnforcementReasonCode.APPROVAL_NOT_FOUND.value,
        RuntimeEnforcementReasonCode.APPROVAL_ACTION_MISMATCH.value,
    }
    assert fake_adapter.invocation_count == 0


def test_wp01_toctou_identity_suspended_before_execute(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)

    def mutate() -> None:
        RuntimeIdentityService(db_session).suspend_runtime_identity(
            runtime_stack["identity"].id,
            updated_by="tester",
        )
        db_session.expire_all()

    _mutate_before_revalidation(svc, mutate)
    result = svc.enforce_and_execute(
        _request(runtime_stack),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert (
        result.reason_code == RuntimeEnforcementReasonCode.RUNTIME_STATE_CHANGED.value
    )
    assert result.execution_attempted is False
    assert fake_adapter.invocation_count == 0


def test_wp01_toctou_delegation_revoked_before_execute(
    db_session, runtime_stack, fake_adapter
) -> None:
    svc = _svc(db_session, fake_adapter)

    def mutate() -> None:
        DelegationService(db_session).revoke_delegation(
            runtime_stack["delegation"].id,
            revoked_by="tester",
            reason="wp01-toctou",
        )
        db_session.expire_all()

    _mutate_before_revalidation(svc, mutate)
    result = svc.enforce_and_execute(
        _request(runtime_stack),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert (
        result.reason_code == RuntimeEnforcementReasonCode.RUNTIME_STATE_CHANGED.value
    )
    assert result.execution_attempted is False
    assert fake_adapter.invocation_count == 0


def test_wp01_toctou_agent_suspended_before_execute(
    db_session, runtime_stack, fake_adapter, registry: RegistryService
) -> None:
    svc = _svc(db_session, fake_adapter)

    def mutate() -> None:
        registry.transition_agent(
            runtime_stack["agent"].id,
            AgentStatus.SUSPENDED.value,
            updated_by="tester",
        )
        db_session.expire_all()

    _mutate_before_revalidation(svc, mutate)
    result = svc.enforce_and_execute(
        _request(runtime_stack),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert (
        result.reason_code == RuntimeEnforcementReasonCode.RUNTIME_STATE_CHANGED.value
    )
    assert result.execution_attempted is False
    assert fake_adapter.invocation_count == 0


def test_wp01_toctou_after_approval_consumption_no_side_effects(
    db_session, runtime_stack, fake_adapter
) -> None:
    """Approved action must still fail closed if identity changes before execute."""
    _require_approval_rule(db_session, runtime_stack)
    approval = _approved_high_value(db_session, runtime_stack)
    svc = _svc(db_session, fake_adapter)

    def mutate() -> None:
        RuntimeIdentityService(db_session).suspend_runtime_identity(
            runtime_stack["identity"].id,
            updated_by="tester",
        )
        db_session.expire_all()

    _mutate_before_revalidation(svc, mutate)
    result = svc.enforce_and_execute(
        _request(
            runtime_stack,
            parameters={"supplier": "SUP-104", "amount": 150000, "currency": "EGP"},
            approval_request_id=approval.id,
        ),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is False
    assert (
        result.reason_code == RuntimeEnforcementReasonCode.RUNTIME_STATE_CHANGED.value
    )
    assert fake_adapter.invocation_count == 0
