"""Validator protocol for programmable guardrails."""

from __future__ import annotations

from typing import Protocol

from rai_gateway.guardrails.domain import GuardrailFinding, GuardrailRequest


class GuardrailValidator(Protocol):
    category: str

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        """Return findings (empty means pass for this validator)."""
        ...
