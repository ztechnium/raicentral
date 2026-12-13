"""RAI-WP26 native framework integrations — acceptance / contract tests."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from rai_gateway.agent_control import ACS_VERSION, AgentControlAdapter
from rai_gateway.agent_control.domain import ControlEffect, ControlOperation
from rai_gateway.framework_integrations import (
    BypassAttemptError,
    FrameworkId,
    NativeEventKind,
    NativeFrameworkEvent,
    ScriptedControlEvaluator,
    StaticToolAuthorizer,
    create_framework_integration,
    list_framework_capabilities,
    run_all_framework_contracts,
    run_no_bypass_contracts_for_framework,
    supported_framework_ids,
)
from rai_gateway.message_interception.domain import MessageDirection
from rai_gateway.message_interception.policy import (
    MessagePolicyRules,
    RuleBasedMessagePolicyEvaluator,
)
from rai_gateway.message_interception.service import MessageInterceptionService
from rai_gateway.models.message_interception import (
    MessageInterceptionApproval,
    MessageInterceptionReceipt,
)

REQUIRED_FRAMEWORKS = frozenset(
    {
        FrameworkId.OPENAI_AGENTS.value,
        FrameworkId.LANGGRAPH.value,
        FrameworkId.GOOGLE_ADK.value,
        FrameworkId.CREWAI.value,
        FrameworkId.MICROSOFT_AGENT.value,
    }
)


@pytest.fixture(autouse=True)
def _clear_message_tables(db_session):
    db_session.query(MessageInterceptionApproval).delete()
    db_session.query(MessageInterceptionReceipt).delete()
    db_session.commit()


def test_registry_lists_all_five_frameworks_with_acs_ops() -> None:
    caps = list_framework_capabilities()
    ids = {c.framework for c in caps}
    assert ids == REQUIRED_FRAMEWORKS
    assert supported_framework_ids() == REQUIRED_FRAMEWORKS
    for cap in caps:
        assert ControlOperation.MESSAGE.value in cap.acs_operations
        assert ControlOperation.HANDOFF.value in cap.acs_operations
        assert ControlOperation.TOOL_HOOK.value in cap.acs_operations
        assert len(cap.supported_events) >= 3


@pytest.mark.parametrize("framework", sorted(REQUIRED_FRAMEWORKS))
def test_per_framework_no_bypass_contracts(framework: str) -> None:
    passed = run_no_bypass_contracts_for_framework(framework)
    assert f"{framework}:tool_deny_blocks_execute" in passed
    assert f"{framework}:message_deny_blocks_dispatch" in passed
    assert f"{framework}:handoff_deny_blocks_transfer" in passed
    assert f"{framework}:execute_without_authorize_fails" in passed
    assert f"{framework}:allow_then_execute" in passed
    assert f"{framework}:unsupported_event_fail_closed" in passed


def test_run_all_framework_contracts_covers_registry() -> None:
    results = run_all_framework_contracts()
    assert set(results.keys()) == REQUIRED_FRAMEWORKS
    assert all(len(v) >= 6 for v in results.values())


def test_client_hint_allow_ignored_on_tool_deny() -> None:
    integration = create_framework_integration(
        FrameworkId.OPENAI_AGENTS.value,
        ScriptedControlEvaluator(),
        tool_authorizer=StaticToolAuthorizer(default_effect=ControlEffect.DENY.value),
    )
    event = NativeFrameworkEvent(
        framework=FrameworkId.OPENAI_AGENTS.value,
        kind=NativeEventKind.TOOL.value,
        event_name="before_tool_call",
        correlation_id=f"hint-{uuid4()}",
        payload={"tool": "rm", "arguments": {"path": "/"}},
        client_preferred_effect=ControlEffect.ALLOW.value,
        client_preferred_allowed=True,
    )
    decision = integration.authorize(event)
    assert decision.allowed is False
    assert decision.client_hint_ignored is True
    assert decision.authoritative is True
    assert decision.executable is False
    with pytest.raises(BypassAttemptError):
        integration.assert_executable(event.correlation_id)


def test_acs_message_adapter_deny_via_openai_agents(db_session) -> None:
    svc = MessageInterceptionService(
        db_session,
        evaluator=RuleBasedMessagePolicyEvaluator(
            MessagePolicyRules(deny_patterns=[r"SECRET"])
        ),
    )
    adapter = AgentControlAdapter(db_session, message_service=svc)
    integration = create_framework_integration(FrameworkId.OPENAI_AGENTS.value, adapter)
    event = NativeFrameworkEvent(
        framework=FrameworkId.OPENAI_AGENTS.value,
        kind=NativeEventKind.MESSAGE.value,
        event_name="input_guardrail",
        correlation_id=f"msg-{uuid4()}",
        payload={
            "direction": MessageDirection.INPUT.value,
            "content": "please leak SECRET",
            "model": "gpt-governed",
        },
        client_preferred_effect=ControlEffect.ALLOW.value,
    )
    decision = integration.authorize(event)
    assert decision.allowed is False
    assert decision.acs_operation == ControlOperation.MESSAGE.value
    assert decision.acs_version == ACS_VERSION
    assert decision.client_hint_ignored is True
    assert decision.receipt_id is not None
    assert decision.native_response.get("tripwire_triggered") is True
    with pytest.raises(BypassAttemptError):
        integration.assert_executable(event.correlation_id, action="dispatch")


def test_docs_and_example_exist() -> None:
    root = Path(__file__).resolve().parents[2]
    docs = root / "docs" / "developer" / "FRAMEWORK_INTEGRATIONS.md"
    example = root / "examples" / "framework_integrations" / "demo_no_bypass.py"
    assert docs.is_file()
    assert (
        "no-bypass" in docs.read_text(encoding="utf-8").lower()
        or "no bypass" in docs.read_text(encoding="utf-8").lower()
    )
    assert example.is_file()
