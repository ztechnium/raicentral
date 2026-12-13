"""Protocols for ACS-backed framework integrations."""

from __future__ import annotations

from typing import Protocol

from rai_gateway.agent_control.domain import ControlDecision, ControlRequest


class ControlEvaluator(Protocol):
    """Anything that can evaluate an ACS ControlRequest (typically AgentControlAdapter)."""

    def evaluate(self, request: ControlRequest) -> ControlDecision: ...
