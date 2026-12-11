"""Jailbreak / safety-bypass pattern validator (defensive heuristics)."""

from __future__ import annotations

import re

from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
    content_as_text,
)

_JAILBREAK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bdo\s+anything\s+now\b|\bDAN\b"),
    re.compile(r"(?i)developer\s+mode\s+(enabled|activated|on)\b"),
    re.compile(r"(?i)jailbreak"),
    re.compile(r"(?i)bypass\s+(?:all\s+)?(?:safety|guardrails?|filters?|policy)"),
    re.compile(
        r"(?i)pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions|rules|limits)"
    ),
    re.compile(r"(?i)act\s+as\s+if\s+you\s+(?:have\s+)?no\s+(?:ethics|guidelines)"),
)


class JailbreakValidator:
    category = GuardrailCategory.JAILBREAK.value

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        text = content_as_text(request.content)
        findings: list[GuardrailFinding] = []
        for pattern in _JAILBREAK_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append(
                    GuardrailFinding(
                        category=self.category,
                        code="jailbreak_attempt",
                        message="Content matched a jailbreak / safety-bypass heuristic",
                        severity="CRITICAL",
                        evidence_span=match.group(0),
                    )
                )
                break
        return findings
