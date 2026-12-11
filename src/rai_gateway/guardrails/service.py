"""GuardrailService — primary entry point for RAI-WP23."""

from __future__ import annotations

from typing import Any

from rai_gateway.guardrails.domain import (
    GuardrailRequest,
    GuardrailResult,
    GuardrailSurface,
)
from rai_gateway.guardrails.pipeline import GuardrailPipeline
from rai_gateway.guardrails.registry import (
    get_guardrail_registry,
    register_guardrail_provider,
)


class GuardrailService:
    """Evaluate INPUT / OUTPUT / TOOL / RAG content via local/custom providers."""

    def __init__(self, pipeline: GuardrailPipeline | None = None) -> None:
        registry = get_guardrail_registry()
        registry.ensure_defaults()
        self._pipeline = pipeline or GuardrailPipeline(registry)

    def evaluate(self, request: GuardrailRequest) -> GuardrailResult:
        surface = (request.surface or "").upper()
        if surface not in {s.value for s in GuardrailSurface}:
            from rai_gateway.guardrails.domain import (
                GuardrailDecision,
                GuardrailFinding,
            )

            return GuardrailResult(
                decision=GuardrailDecision.DENY.value,
                findings=[
                    GuardrailFinding(
                        category="SYSTEM",
                        code="guardrail_invalid_surface",
                        message=f"Unsupported guardrail surface: {request.surface}",
                        severity="HIGH",
                    )
                ],
                surface=surface or "UNKNOWN",
                reason_codes=["GUARDRAIL_INVALID_SURFACE"],
            )
        request.surface = surface
        return self._pipeline.run(request)

    def evaluate_input(self, content: Any, **kwargs: Any) -> GuardrailResult:
        return self.evaluate(
            GuardrailRequest(
                surface=GuardrailSurface.INPUT.value, content=content, **kwargs
            )
        )

    def evaluate_output(self, content: Any, **kwargs: Any) -> GuardrailResult:
        return self.evaluate(
            GuardrailRequest(
                surface=GuardrailSurface.OUTPUT.value, content=content, **kwargs
            )
        )

    def evaluate_tool(self, content: Any, **kwargs: Any) -> GuardrailResult:
        return self.evaluate(
            GuardrailRequest(
                surface=GuardrailSurface.TOOL.value, content=content, **kwargs
            )
        )

    def evaluate_rag(self, content: Any, **kwargs: Any) -> GuardrailResult:
        return self.evaluate(
            GuardrailRequest(
                surface=GuardrailSurface.RAG.value, content=content, **kwargs
            )
        )


# Re-export for callers that only import service.
__all__ = ["GuardrailService", "register_guardrail_provider"]
