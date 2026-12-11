"""Multimodal content-part types for gateway validation (RAI-WP22)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Modality(StrEnum):
    TEXT = "text"
    IMAGE_URL = "image_url"
    IMAGE = "image"
    INPUT_AUDIO = "input_audio"
    AUDIO = "audio"
    FILE = "file"
    INPUT_FILE = "input_file"
    DOCUMENT = "document"
    VIDEO_URL = "video_url"
    UNKNOWN = "unknown"


# Safe default allowlist for Community Core. Video stays opt-in.
DEFAULT_ALLOWED_MODALITIES: frozenset[str] = frozenset(
    {
        Modality.TEXT.value,
        Modality.IMAGE_URL.value,
        Modality.IMAGE.value,
        Modality.INPUT_AUDIO.value,
        Modality.AUDIO.value,
        Modality.FILE.value,
        Modality.INPUT_FILE.value,
        Modality.DOCUMENT.value,
    }
)


@dataclass(frozen=True)
class ContentPart:
    modality: Modality
    raw_type: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModalityValidationResult:
    allowed: bool
    parts: list[ContentPart] = field(default_factory=list)
    modalities: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    reason: str | None = None
    code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "modalities": list(self.modalities),
            "rejected": list(self.rejected),
            "reason": self.reason,
            "code": self.code,
            "part_count": len(self.parts),
        }
