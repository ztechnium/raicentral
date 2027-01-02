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


def test_wave2_authority_cache_fail_closed_on_revoke_and_suspend(
    db_session, runtime_stack, registry: RegistryService
) -> None:
    import pytest

    from rai_gateway.identity.errors import AuthorityDeniedError
    from rai_gateway.identity.resolver import RuntimeAuthorityResolver
    from rai_gateway.identity.service import CredentialService
    from rai_gateway.registry.domain import AgentVersionStatus

    resolver = RuntimeAuthorityResolver(db_session)
    secret = runtime_stack["credential_secret"]
    # Warm authority cache.
    ctx1 = resolver.resolve_from_credential(secret)
    ctx2 = resolver.resolve_from_credential(secret)
    assert ctx1.authority_digest == ctx2.authority_digest

    # Revoking the credential must immediately invalidate cache and deny.
    cred_service = CredentialService(db_session)
    active_cred = cred_service.list_credentials(runtime_stack["identity"].id)[0]
    cred_service.revoke_credential(
        runtime_stack["identity"].id,
        active_cred.id,
        revoked_by="tester",
    )
    with pytest.raises(AuthorityDeniedError):
        resolver.resolve_from_credential(secret)

    # Issue fresh credential, warm cache, then suspend agent version.
    issued = CredentialService(db_session).issue_credential(
        runtime_stack["identity"].id, created_by="tester"
    )
    resolver.resolve_from_credential(issued.plaintext_secret)
    registry.transition_agent_version(
        runtime_stack["version"].id,
        AgentVersionStatus.RETIRED.value,
        updated_by="tester",
    )
    with pytest.raises(AuthorityDeniedError):
        resolver.resolve_from_credential(issued.plaintext_secret)


def test_wave2_batched_receipt_digest_matches_recomputed(
    db_session, runtime_stack, fake_adapter
) -> None:
    from rai_gateway.runtime_enforcement.repository import RuntimeEnforcementRepository

    svc = _svc(db_session, fake_adapter)
    result = svc.enforce_and_execute(
        _request(runtime_stack),
        credential_secret=runtime_stack["credential_secret"],
    )
    assert result.allowed is True
    assert result.receipt_id is not None
    repo = RuntimeEnforcementRepository(db_session)
    receipt = repo.get_receipt(result.receipt_id)
    assert receipt is not None
    controls = repo.list_control_decisions(receipt.id)
    assert len(controls) >= 4
    assert receipt.decision_digest == repo.compute_decision_digest(receipt, controls)


def test_wave2_risk_overlay_and_budget_cache_invalidate_immediately(
    db_session, runtime_stack
) -> None:
    from rai_gateway.risk_intelligence.budgets import BudgetService
    from rai_gateway.risk_intelligence.repository import RiskIntelligenceRepository
    from rai_gateway.risk_intelligence.risk_engine import RiskEngine

    sys_id = runtime_stack["system"].id
    rid = runtime_stack["identity"].id
    eng = RiskEngine(db_session)
    # Warm clean RISK_OVERLAY cache.
    overlay1 = eng.get_authorization_overlay(
        ai_system_id=sys_id, runtime_identity_id=rid
    )
    assert overlay1["deny"] is False

    # Executing an emergency stop must immediately invalidate cache and deny.
    RiskIntelligenceRepository(db_session).create_intervention(
        ai_system_id=sys_id,
        scope_type="AI_SYSTEM",
        scope_id=str(sys_id),
        effect="EMERGENCY_STOP",
        status="EXECUTED",
        reason="wave2-test-stop",
    )
    overlay2 = eng.get_authorization_overlay(
        ai_system_id=sys_id, runtime_identity_id=rid
    )
    assert overlay2["deny"] is True

    # Warm empty BUDGET_RULES cache, then create a mandatory budget.
    bsvc = BudgetService(db_session)
    b1 = bsvc.check_and_consume(
        ai_system_id=sys_id,
        agent_id=runtime_stack["agent"].id,
        agent_version_id=runtime_stack["version"].id,
        runtime_identity_id=rid,
        amount=100.0,
        currency="USD",
        operation_kind="TOOL_CALL",
        preview=False,
    )
    assert b1["deny"] is False and b1["checks"] == []

    bsvc.create_budget(
        name="wave2-cap",
        ai_system_id=sys_id,
        scope_type="AI_SYSTEM",
        scope_id=str(sys_id),
        metric="AMOUNT",
        limit_value=50.0,
        currency_code="USD",
        window_seconds=3600,
        enforcement_mode="MANDATORY",
        effect_on_exceed="DENY",
        enabled=True,
    )
    b2 = bsvc.check_and_consume(
        ai_system_id=sys_id,
        agent_id=runtime_stack["agent"].id,
        agent_version_id=runtime_stack["version"].id,
        runtime_identity_id=rid,
        amount=100.0,
        currency="USD",
        operation_kind="TOOL_CALL",
        preview=False,
    )
    assert b2["deny"] is True
