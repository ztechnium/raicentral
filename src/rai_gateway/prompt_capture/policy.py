"""Resolve opt-in prompt capture policy from agent version settings."""

from __future__ import annotations

from typing import Any, Mapping

from rai_gateway.evidence.domain import ContentHandlingMode
from rai_gateway.prompt_capture.domain import (
    DEFAULT_PROMPT_RETENTION_DAYS,
    PromptCapturePolicy,
)

_MODE_VALUES = {m.value for m in ContentHandlingMode}


def _parse_mode(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    return text if text in _MODE_VALUES else None


def _parse_retention_days(value: Any) -> int:
    if value is None:
        return DEFAULT_PROMPT_RETENTION_DAYS
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_PROMPT_RETENTION_DAYS
    if days < 0:
        return DEFAULT_PROMPT_RETENTION_DAYS
    return days


def resolve_prompt_capture_policy(
    raw: Mapping[str, Any] | None,
) -> PromptCapturePolicy:
    """Parse agent version `evidence_content_policy` into a capture policy.

    Opt-in: a prompt mode must be present. Modes METADATA_ONLY / DO_NOT_STORE
    mean "no body capture" for WP29 retention records.
    """
    policy = dict(raw or {})
    return PromptCapturePolicy(
        prompt_mode=_parse_mode(policy.get("prompt")),
        model_response_mode=_parse_mode(policy.get("model_response")),
        retention_days=_parse_retention_days(policy.get("retention_days")),
        link_prompt_catalog=bool(policy.get("link_prompt_catalog", True)),
    )


def is_prompt_body_opted_in(raw: Mapping[str, Any] | None) -> bool:
    return resolve_prompt_capture_policy(raw).prompt_capture_enabled
