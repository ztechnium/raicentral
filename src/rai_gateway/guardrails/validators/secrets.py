"""Secret / credential pattern validator (local, deterministic)."""

from __future__ import annotations

import re

from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
    content_as_text,
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "aws_secret_key",
        re.compile(r"(?i)aws.?secret.?access.?key\s*[:=]\s*\S{16,}"),
    ),
    (
        "private_key_pem",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    ),
    (
        "api_key_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*['\"]?[\w-]{16,}"
        ),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]+=*"),
    ),
)


class SecretsValidator:
    category = GuardrailCategory.SECRETS.value

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        text = content_as_text(request.content)
        findings: list[GuardrailFinding] = []
        for secret_type, pattern in _SECRET_PATTERNS:
            match = pattern.search(text)
            if match:
                findings.append(
                    GuardrailFinding(
                        category=self.category,
                        code=f"secret_{secret_type}",
                        message=f"Detected potential {secret_type} material",
                        severity="CRITICAL",
                        evidence_span=match.group(0),
                        metadata={"secret_type": secret_type},
                    )
                )
        return findings
