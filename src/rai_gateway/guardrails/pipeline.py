"""Compose guardrail providers and merge decisions."""

from __future__ import annotations

import logging

from rai_gateway.guardrails.domain import (
    GuardrailDecision,
    GuardrailFinding,
    GuardrailRequest,
    GuardrailResult,
    merge_decisions,
)
from rai_gateway.guardrails.registry import GuardrailProviderRegistry

logger = logging.getLogger(__name__)


class GuardrailPipeline:
    def __init__(self, registry: GuardrailProviderRegistry) -> None:
        self._registry = registry

    def run(self, request: GuardrailRequest) -> GuardrailResult:
        self._registry.ensure_defaults()
        provider_ids = [p.lower() for p in (request.providers or ["local"])]
        if not provider_ids:
            provider_ids = ["local"]

        all_findings: list[GuardrailFinding] = []
        used: list[str] = []
        decisions: list[str] = []
        reason_codes: list[str] = []
        metadata: dict = {"providers_requested": provider_ids}

        for provider_id in provider_ids:
            provider = self._registry.get(provider_id)
            if provider is None:
                if request.fail_closed:
                    return GuardrailResult(
                        decision=GuardrailDecision.DENY.value,
                        findings=[
                            GuardrailFinding(
                                category="SYSTEM",
                                code="guardrail_provider_missing",
                                message=f"Unknown guardrail provider: {provider_id}",
                                severity="CRITICAL",
                            )
                        ],
                        provider_ids=used,
                        surface=request.surface.upper(),
                        reason_codes=["GUARDRAIL_PROVIDER_MISSING"],
                        metadata=metadata,
                    )
                continue
            try:
                result = provider.evaluate(request)
            except Exception as exc:  # noqa: BLE001 — fail closed
                logger.exception("Guardrail provider %s failed", provider_id)
                if request.fail_closed:
                    return GuardrailResult(
                        decision=GuardrailDecision.DENY.value,
                        findings=[
                            GuardrailFinding(
                                category="SYSTEM",
                                code="guardrail_provider_error",
                                message=f"Provider {provider_id} raised: {type(exc).__name__}",
                                severity="CRITICAL",
                            )
                        ],
                        provider_ids=[*used, provider_id],
                        surface=request.surface.upper(),
                        reason_codes=["GUARDRAIL_PROVIDER_ERROR"],
                        metadata={**metadata, "error_type": type(exc).__name__},
                    )
                continue

            used.append(provider_id)
            decisions.append(result.decision)
            all_findings.extend(result.findings)
            reason_codes.extend(result.reason_codes)
            if result.metadata:
                metadata[f"provider:{provider_id}"] = result.metadata

        decision = merge_decisions(decisions)
        if not reason_codes and decision == GuardrailDecision.ALLOW.value:
            reason_codes = ["GUARDRAIL_ALLOWED"]

        return GuardrailResult(
            decision=decision,
            findings=all_findings,
            provider_ids=used,
            surface=request.surface.upper(),
            reason_codes=list(dict.fromkeys(reason_codes)),
            metadata=metadata,
        )
