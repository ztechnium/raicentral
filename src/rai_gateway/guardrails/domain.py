"""Domain types for programmable guardrails (RAI-WP23)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class GuardrailSurface(StrEnum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    TOOL = "TOOL"
    RAG = "RAG"


class GuardrailCategory(StrEnum):
    PII = "PII"
    INJECTION = "INJECTION"
    JAILBREAK = "JAILBREAK"
    SECRETS = "SECRETS"
    JSON_SCHEMA = "JSON_SCHEMA"
    GROUNDING = "GROUNDING"


class GuardrailDecision(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    FLAG = "FLAG"


# Most restrictive first.
DECISION_PRECEDENCE = (
    GuardrailDecision.DENY.value,
    GuardrailDecision.FLAG.value,
    GuardrailDecision.ALLOW.value,
)

DEFAULT_CATEGORIES_BY_SURFACE: dict[str, tuple[str, ...]] = {
    GuardrailSurface.INPUT.value: (
        GuardrailCategory.PII.value,
        GuardrailCategory.INJECTION.value,
        GuardrailCategory.JAILBREAK.value,
        GuardrailCategory.SECRETS.value,
    ),
    GuardrailSurface.OUTPUT.value: (
        GuardrailCategory.PII.value,
        GuardrailCategory.JAILBREAK.value,
        GuardrailCategory.SECRETS.value,
        GuardrailCategory.GROUNDING.value,
    ),
    GuardrailSurface.TOOL.value: (
        GuardrailCategory.JSON_SCHEMA.value,
        GuardrailCategory.SECRETS.value,
        GuardrailCategory.INJECTION.value,
    ),
    GuardrailSurface.RAG.value: (
        GuardrailCategory.GROUNDING.value,
        GuardrailCategory.INJECTION.value,
        GuardrailCategory.SECRETS.value,
        GuardrailCategory.PII.value,
    ),
}


@dataclass(frozen=True)
class GuardrailFinding:
    category: str
    code: str
    message: str
    severity: str = "HIGH"
    evidence_span: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            # Never return raw secret/PII match text by default — length only.
            "evidence_span_length": len(self.evidence_span or ""),
            "metadata": self.metadata,
        }


@dataclass
class GuardrailRequest:
    surface: str
    content: str | bytes | dict[str, Any] | list[Any] | None = None
    categories: list[str] | None = None
    providers: list[str] | None = None
    json_schema: dict[str, Any] | None = None
    rag_context: str | list[str] | None = None
    fail_closed: bool = True
    flag_as_approval: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def resolved_categories(self) -> list[str]:
        # None → surface defaults; explicit [] → run no built-in category validators.
        if self.categories is not None:
            return [c.upper() for c in self.categories]
        return list(DEFAULT_CATEGORIES_BY_SURFACE.get(self.surface.upper(), ()))


@dataclass
class GuardrailResult:
    decision: str
    findings: list[GuardrailFinding] = field(default_factory=list)
    provider_ids: list[str] = field(default_factory=list)
    surface: str = GuardrailSurface.INPUT.value
    reason_codes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "surface": self.surface,
            "findings": [f.to_dict() for f in self.findings],
            "provider_ids": list(self.provider_ids),
            "reason_codes": list(self.reason_codes),
            "metadata": self.metadata,
        }


def merge_decisions(decisions: list[str]) -> str:
    if not decisions:
        return GuardrailDecision.ALLOW.value
    best = GuardrailDecision.ALLOW.value
    for decision in decisions:
        d = (decision or GuardrailDecision.ALLOW.value).upper()
        if DECISION_PRECEDENCE.index(d) < DECISION_PRECEDENCE.index(best):
            best = d
    return best


def content_as_text(content: str | bytes | dict[str, Any] | list[Any] | None) -> str:
    if content is None:
        return ""
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="replace")
    if isinstance(content, str):
        return content
    import json

    return json.dumps(content, sort_keys=True, default=str)
