"""PII pattern validator (local, deterministic)."""

from __future__ import annotations

import re

from rai_gateway.guardrails.detectors import DETECTORS, find_spans
from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
    content_as_text,
)

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    (
        "credit_card",
        re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"),
    ),
)


class PiiValidator:
    category = GuardrailCategory.PII.value

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        text = content_as_text(request.content)
        findings: list[GuardrailFinding] = []
        for pii_type, pattern in _PII_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append(
                    GuardrailFinding(
                        category=self.category,
                        code=f"pii_{pii_type}",
                        message=f"Detected potential {pii_type} in content",
                        severity="HIGH",
                        evidence_span=match.group(0),
                        metadata={"pii_type": pii_type},
                    )
                )
        for key in ("iban", "eg_national_id", "eg_mobile"):
            spans = find_spans(DETECTORS[key], text)
            if spans:
                start, end = spans[0]
                findings.append(
                    GuardrailFinding(
                        category=self.category,
                        code=f"pii_{key}",
                        message=f"Detected potential {DETECTORS[key].label} in content",
                        severity="HIGH",
                        evidence_span=text[start:end],
                        metadata={"pii_type": key},
                    )
                )
        return findings
