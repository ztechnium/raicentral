"""Custom in-process guardrail provider wrapper."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rai_gateway.guardrails.domain import (
    GuardrailDecision,
    GuardrailFinding,
    GuardrailRequest,
    GuardrailResult,
)

CustomEvaluateFn = Callable[[GuardrailRequest], GuardrailResult | dict[str, Any]]


class CustomGuardrailProvider:
    """Wrap a trusted callable as a named provider (no remote code loading)."""

    def __init__(self, provider_id: str, evaluate_fn: CustomEvaluateFn) -> None:
        if not provider_id.strip():
            raise ValueError("provider_id is required")
        self.provider_id = provider_id.strip()
        self._evaluate_fn = evaluate_fn

    def evaluate(self, request: GuardrailRequest) -> GuardrailResult:
        raw = self._evaluate_fn(request)
        if isinstance(raw, GuardrailResult):
            if self.provider_id not in raw.provider_ids:
                raw.provider_ids = [*raw.provider_ids, self.provider_id]
            return raw
        if not isinstance(raw, dict):
            raise TypeError("custom provider must return GuardrailResult or dict")

        findings_raw = raw.get("findings") or []
        findings: list[GuardrailFinding] = []
        for item in findings_raw:
            if isinstance(item, GuardrailFinding):
                findings.append(item)
            elif isinstance(item, dict):
                findings.append(
                    GuardrailFinding(
                        category=str(item.get("category") or "CUSTOM"),
                        code=str(item.get("code") or "custom_finding"),
                        message=str(item.get("message") or "Custom finding"),
                        severity=str(item.get("severity") or "HIGH"),
                        evidence_span=item.get("evidence_span"),
                        metadata=dict(item.get("metadata") or {}),
                    )
                )

        decision = str(raw.get("decision") or GuardrailDecision.ALLOW.value).upper()
        return GuardrailResult(
            decision=decision,
            findings=findings,
            provider_ids=[self.provider_id],
            surface=request.surface.upper(),
            reason_codes=list(raw.get("reason_codes") or [f.code for f in findings]),
            metadata=dict(raw.get("metadata") or {}),
        )
