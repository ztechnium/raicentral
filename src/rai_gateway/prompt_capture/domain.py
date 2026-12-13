"""Domain types for prompt capture and version attribution (RAI-WP29)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID


class AttributionMethod(StrEnum):
    EXPLICIT = "EXPLICIT"
    FINGERPRINT = "FINGERPRINT"
    AGENT_VERSION_ONLY = "AGENT_VERSION_ONLY"
    NONE = "NONE"


DEFAULT_PROMPT_RETENTION_DAYS = 90


@dataclass(frozen=True)
class PromptCapturePolicy:
    """Resolved opt-in capture settings for an agent version."""

    prompt_mode: str | None
    model_response_mode: str | None
    retention_days: int
    link_prompt_catalog: bool

    @property
    def prompt_capture_enabled(self) -> bool:
        if not self.prompt_mode:
            return False
        mode = self.prompt_mode.upper()
        return mode not in {"DO_NOT_STORE", "METADATA_ONLY"}


@dataclass(frozen=True)
class VersionAttribution:
    agent_id: UUID | None
    agent_version_id: UUID | None
    prompt_id: str | None
    prompt_version: int | None
    method: AttributionMethod
    template_fingerprint: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": str(self.agent_id) if self.agent_id else None,
            "agent_version_id": (
                str(self.agent_version_id) if self.agent_version_id else None
            ),
            "prompt_id": self.prompt_id,
            "prompt_version": self.prompt_version,
            "attribution_method": self.method.value,
            "template_fingerprint": self.template_fingerprint,
        }
