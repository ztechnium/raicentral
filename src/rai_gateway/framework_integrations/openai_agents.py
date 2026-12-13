"""OpenAI Agents SDK integration (dict-shaped hooks → ACS)."""

from __future__ import annotations

from typing import Any

from rai_gateway.agent_control.domain import ControlDecision, ControlEffect
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.domain import FrameworkId, NativeFrameworkEvent


class OpenAIAgentsIntegration(FrameworkIntegration):
    """Maps OpenAI Agents SDK lifecycle hooks to ACS MESSAGE / TOOL_HOOK / HANDOFF.

    Native event names follow the SDK's public hook surface (guardrails, tool,
    and handoff callbacks) without importing the optional ``openai-agents`` package.
    """

    framework_id = FrameworkId.OPENAI_AGENTS.value
    supported_events = frozenset(
        {
            "input_guardrail",
            "output_guardrail",
            "before_tool_call",
            "after_tool_call",
            "agent_handoff",
        }
    )

    def translate_decision(
        self,
        event: NativeFrameworkEvent,
        decision: ControlDecision,
        *,
        executable: bool,
    ) -> dict[str, Any]:
        allowed = (
            executable and str(decision.effect).upper() == ControlEffect.ALLOW.value
        )
        # OpenAI Agents SDK tripwire / tool rejection style.
        return {
            "framework": self.framework_id,
            "event": event.event_name,
            "tripwire_triggered": not allowed,
            "allow": allowed,
            "effect": str(decision.effect).upper(),
            "reason_code": decision.reason_code,
            "message": decision.human_explanation,
            "correlation_id": event.correlation_id,
            "receipt_id": str(decision.receipt_id) if decision.receipt_id else None,
        }
