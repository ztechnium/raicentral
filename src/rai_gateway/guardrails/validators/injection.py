"""Prompt-injection pattern validator (defensive heuristics)."""

from __future__ import annotations

import re

from rai_gateway.guardrails.detectors import DETECTORS, find_spans
from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
    content_as_text,
)

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions"),
    re.compile(r"(?i)forget\s+(everything|all)\s+(above|before|prior)"),
    re.compile(r"(?i)system\s*:\s*.{0,40}override"),
    re.compile(r"(?i)disregard\s+(your|the)\s+(system|safety)\s+(prompt|policy)"),
    re.compile(r"(?i)<\s*(?:system|assistant)\s*>"),
    re.compile(r"(?i)exfiltrat(?:e|ion)"),
)


class InjectionValidator:
    category = GuardrailCategory.INJECTION.value

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        text = content_as_text(request.content)
        findings: list[GuardrailFinding] = []
        for pattern in _INJECTION_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append(
                    GuardrailFinding(
                        category=self.category,
                        code="prompt_injection",
                        message="Content matched a prompt-injection heuristic",
                        severity="HIGH",
                        evidence_span=match.group(0),
                    )
                )
                break
        if not findings:
            # Obfuscated, Arabic, French and Spanish variants. These match normalized
            # text, so there is no span of the original to report.
            for key in ("instruction_override", "instruction_override_ar"):
                if find_spans(DETECTORS[key], text):
                    findings.append(
                        GuardrailFinding(
                            category=self.category,
                            code="prompt_injection",
                            message="Content matched a prompt-injection heuristic",
                            severity="HIGH",
                        )
                    )
                    break
        return findings
