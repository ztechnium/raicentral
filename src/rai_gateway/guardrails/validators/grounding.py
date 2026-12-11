"""RAG grounding validator — claims must be supported by provided context."""

from __future__ import annotations

import re

from rai_gateway.guardrails.domain import (
    GuardrailCategory,
    GuardrailFinding,
    GuardrailRequest,
    GuardrailSurface,
    content_as_text,
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "with",
        "this",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "you",
        "your",
        "our",
        "their",
        "they",
        "them",
        "will",
        "can",
        "may",
        "about",
        "into",
        "than",
        "then",
        "when",
        "what",
        "which",
        "who",
        "how",
        "why",
        "all",
        "any",
        "been",
        "being",
        "also",
        "just",
        "like",
        "over",
        "such",
        "only",
        "other",
        "some",
        "more",
        "most",
        "very",
    }
)


def _normalize_context(rag_context: str | list[str] | None) -> str:
    if rag_context is None:
        return ""
    if isinstance(rag_context, list):
        return "\n".join(str(part) for part in rag_context)
    return str(rag_context)


def _significant_tokens(text: str) -> set[str]:
    tokens = {t.lower() for t in _TOKEN_RE.findall(text)}
    return {t for t in tokens if t not in _STOPWORDS and not t.isdigit()}


class GroundingValidator:
    """Require output claim tokens to overlap with RAG context.

    Fail closed when surface is RAG (or OUTPUT with grounding enabled) and
    context is empty while content is non-empty.
    """

    category = GuardrailCategory.GROUNDING.value
    min_overlap_ratio: float = 0.25
    min_claim_tokens: int = 3

    def validate(self, request: GuardrailRequest) -> list[GuardrailFinding]:
        surface = (request.surface or "").upper()
        # Only enforce grounding on RAG / OUTPUT surfaces.
        if surface not in {
            GuardrailSurface.RAG.value,
            GuardrailSurface.OUTPUT.value,
        }:
            return []

        content = content_as_text(request.content).strip()
        if not content:
            return []

        context = _normalize_context(request.rag_context).strip()
        require = bool(request.metadata.get("require_grounding", surface == "RAG"))
        if not context:
            if require:
                return [
                    GuardrailFinding(
                        category=self.category,
                        code="grounding_context_missing",
                        message="Grounding required but RAG context is empty",
                        severity="HIGH",
                    )
                ]
            return []

        claim_tokens = _significant_tokens(content)
        if len(claim_tokens) < self.min_claim_tokens:
            # Short / generic replies — do not force grounding false positives.
            return []

        context_tokens = _significant_tokens(context)
        if not context_tokens:
            if require:
                return [
                    GuardrailFinding(
                        category=self.category,
                        code="grounding_context_empty_tokens",
                        message="RAG context has no significant tokens for grounding",
                        severity="HIGH",
                    )
                ]
            return []

        overlap = claim_tokens & context_tokens
        ratio = len(overlap) / max(len(claim_tokens), 1)
        threshold = float(
            request.metadata.get("grounding_min_overlap", self.min_overlap_ratio)
        )
        if ratio < threshold:
            return [
                GuardrailFinding(
                    category=self.category,
                    code="grounding_insufficient_overlap",
                    message=(
                        "Response claims are insufficiently grounded in RAG context"
                    ),
                    severity="HIGH",
                    metadata={
                        "overlap_ratio": round(ratio, 4),
                        "threshold": threshold,
                        "claim_token_count": len(claim_tokens),
                        "overlap_token_count": len(overlap),
                    },
                )
            ]
        return []
