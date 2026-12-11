"""Provider protocol for programmable guardrails."""

from __future__ import annotations

from typing import Protocol

from rai_gateway.guardrails.domain import GuardrailRequest, GuardrailResult


class GuardrailProvider(Protocol):
    provider_id: str

    def evaluate(self, request: GuardrailRequest) -> GuardrailResult:
        """Evaluate content for the requested surface/categories."""
        ...
