"""LangGraph integration (dict-shaped node/tool/handoff events → ACS)."""

from __future__ import annotations

from typing import Any

from rai_gateway.agent_control.domain import ControlDecision, ControlEffect
from rai_gateway.framework_integrations.base import FrameworkIntegration
from rai_gateway.framework_integrations.domain import FrameworkId, NativeFrameworkEvent


class LangGraphIntegration(FrameworkIntegration):
    """Maps LangGraph model/tool/Send handoff checkpoints to ACS operations."""

    framework_id = FrameworkId.LANGGRAPH.value
    supported_events = frozenset(
        {
            "before_model",
            "after_model",
            "before_tool",
            "after_tool",
            "before_send",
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
            "interrupt": not allowed,
            "goto": None if allowed else "__end__",
            "allow": allowed,
            "effect": str(decision.effect).upper(),
            "reason_code": decision.reason_code,
            "message": decision.human_explanation,
            "correlation_id": event.correlation_id,
            "receipt_id": str(decision.receipt_id) if decision.receipt_id else None,
        }
