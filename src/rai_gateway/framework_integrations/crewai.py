"""CrewAI integration (dict-shaped LLM/tool/delegation hooks → ACS)."""

from __future__ import annotations

from typing import Any

from rai_gateway.agent_control.domain import ControlDecision, ControlEffect
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.domain import FrameworkId, NativeFrameworkEvent


class CrewAIIntegration(FrameworkIntegration):
    """Maps CrewAI before-LLM / before-tool / task delegation hooks to ACS."""

    framework_id = FrameworkId.CREWAI.value
    supported_events = frozenset(
        {
            "before_llm_call",
            "after_llm_call",
            "before_tool_call",
            "after_tool_call",
            "before_delegation",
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
        return {
            "framework": self.framework_id,
            "event": event.event_name,
            "blocked": not allowed,
            "allow": allowed,
            "effect": str(decision.effect).upper(),
            "reason_code": decision.reason_code,
            "message": decision.human_explanation,
            "correlation_id": event.correlation_id,
            "receipt_id": str(decision.receipt_id) if decision.receipt_id else None,
        }
