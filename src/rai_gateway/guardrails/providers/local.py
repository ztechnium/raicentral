"""Local deterministic guardrail provider (built-in validators)."""

from __future__ import annotations

from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailDecision,
    GuardrailFinding,
    GuardrailRequest,
    GuardrailResult,
)
from rai_gateway.guardrails.validators.base import GuardrailValidator
from rai_gateway.guardrails.validators.grounding import GroundingValidator
from rai_gateway.guardrails.validators.injection import InjectionValidator
from rai_gateway.guardrails.validators.jailbreak import JailbreakValidator
from rai_gateway.guardrails.validators.json_schema import JsonSchemaValidator
from rai_gateway.guardrails.validators.pii import PiiValidator
from rai_gateway.guardrails.validators.secrets import SecretsValidator

# Categories that always DENY when findings exist (FLAG reserved for softer rules).
_DENY_CATEGORIES = {
    GuardrailCategory.PII.value,
    GuardrailCategory.INJECTION.value,
    GuardrailCategory.JAILBREAK.value,
    GuardrailCategory.SECRETS.value,
    GuardrailCategory.JSON_SCHEMA.value,
    GuardrailCategory.GROUNDING.value,
}


class LocalGuardrailProvider:
    """Compose built-in local validators. No external network calls."""

    provider_id = "local"

    def __init__(self, validators: list[GuardrailValidator] | None = None) -> None:
        self._validators: dict[str, GuardrailValidator] = {}
        for validator in validators or [
            PiiValidator(),
            InjectionValidator(),
            JailbreakValidator(),
            SecretsValidator(),
            JsonSchemaValidator(),
            GroundingValidator(),
        ]:
            self._validators[validator.category.upper()] = validator

    def evaluate(self, request: GuardrailRequest) -> GuardrailResult:
        findings: list[GuardrailFinding] = []
        for category in request.resolved_categories():
            validator = self._validators.get(category.upper())
            if validator is None:
                continue
            findings.extend(validator.validate(request))

        if not findings:
            return GuardrailResult(
                decision=GuardrailDecision.ALLOW.value,
                findings=[],
                provider_ids=[self.provider_id],
                surface=request.surface.upper(),
                reason_codes=["GUARDRAIL_ALLOWED"],
            )

        deny = any(f.category.upper() in _DENY_CATEGORIES for f in findings)
        decision = (
            GuardrailDecision.DENY.value if deny else GuardrailDecision.FLAG.value
        )
        return GuardrailResult(
            decision=decision,
            findings=findings,
            provider_ids=[self.provider_id],
            surface=request.surface.upper(),
            reason_codes=[f.code for f in findings],
        )
