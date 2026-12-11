"""Extract and validate multimodal content parts before upstream (RAI-WP22)."""

from __future__ import annotations

import json
from typing import Any, Iterable

from rai_gateway.core.config import settings
from rai_gateway.provider_gateway.multimodal.domain import (
    DEFAULT_ALLOWED_MODALITIES,
    ContentPart,
    Modality,
    ModalityValidationResult,
)

_TYPE_MAP = {
    "text": Modality.TEXT,
    "image_url": Modality.IMAGE_URL,
    "image": Modality.IMAGE,
    "input_image": Modality.IMAGE,
    "input_audio": Modality.INPUT_AUDIO,
    "audio": Modality.AUDIO,
    "file": Modality.FILE,
    "input_file": Modality.INPUT_FILE,
    "document": Modality.DOCUMENT,
    "video_url": Modality.VIDEO_URL,
    "input_video": Modality.VIDEO_URL,
}


def allowed_modalities_from_settings() -> frozenset[str]:
    raw = getattr(settings, "provider_gateway_allowed_modalities", "") or ""
    if not str(raw).strip():
        return DEFAULT_ALLOWED_MODALITIES
    parts = {p.strip().lower() for p in str(raw).split(",") if p.strip()}
    return frozenset(parts) if parts else DEFAULT_ALLOWED_MODALITIES


def extract_content_parts(body: bytes | dict[str, Any] | None) -> list[ContentPart]:
    payload = _as_dict(body)
    if not payload:
        return []
    parts: list[ContentPart] = []
    parts.extend(_from_messages(payload.get("messages")))
    parts.extend(_from_input_field(payload.get("input")))
    parts.extend(_from_anthropic_content(payload.get("content")))
    parts.extend(_from_gemini_contents(payload.get("contents")))
    return parts


def validate_modalities(
    body: bytes | dict[str, Any] | None,
    *,
    allowed: Iterable[str] | None = None,
    strict_unknown: bool | None = None,
) -> ModalityValidationResult:
    """Return allow/deny for multimodal parts present in a provider request body."""
    allow = frozenset(
        m.lower()
        for m in (
            allowed if allowed is not None else allowed_modalities_from_settings()
        )
    )
    if strict_unknown is None:
        strict_unknown = bool(
            getattr(settings, "provider_gateway_modality_strict", True)
        )

    parts = extract_content_parts(body)
    if not parts:
        # Pure string prompts / empty body: treat as text-only.
        return ModalityValidationResult(
            allowed=True,
            parts=[ContentPart(modality=Modality.TEXT, raw_type="text")],
            modalities=[Modality.TEXT.value],
        )

    seen: list[str] = []
    rejected: list[str] = []
    for part in parts:
        label = part.modality.value
        if label not in seen:
            seen.append(label)
        if part.modality == Modality.UNKNOWN:
            if strict_unknown or part.raw_type not in allow:
                rejected.append(part.raw_type or "unknown")
            continue
        if label not in allow:
            rejected.append(label)

    if rejected:
        return ModalityValidationResult(
            allowed=False,
            parts=parts,
            modalities=seen,
            rejected=sorted(set(rejected)),
            reason=(
                "Request contains disallowed multimodal content types: "
                + ", ".join(sorted(set(rejected)))
            ),
            code="MODALITY_NOT_ALLOWED",
        )
    return ModalityValidationResult(allowed=True, parts=parts, modalities=seen)


def _as_dict(body: bytes | dict[str, Any] | None) -> dict[str, Any]:
    if body is None:
        return {}
    if isinstance(body, dict):
        return body
    if not body:
        return {}
    try:
        data = json.loads(body)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _map_type(raw: str | None) -> tuple[Modality, str]:
    key = (raw or "text").strip().lower()
    return _TYPE_MAP.get(key, Modality.UNKNOWN), key


def _part_from_block(block: Any) -> ContentPart | None:
    if isinstance(block, str):
        return ContentPart(modality=Modality.TEXT, raw_type="text")
    if not isinstance(block, dict):
        return None
    # OpenAI Responses / chat content parts
    if "type" in block:
        modality, raw = _map_type(str(block.get("type")))
        return ContentPart(modality=modality, raw_type=raw, detail=dict(block))
    if "image_url" in block:
        return ContentPart(
            modality=Modality.IMAGE_URL, raw_type="image_url", detail=dict(block)
        )
    if "input_audio" in block or "audio" in block:
        return ContentPart(
            modality=Modality.INPUT_AUDIO, raw_type="input_audio", detail=dict(block)
        )
    if "text" in block:
        return ContentPart(modality=Modality.TEXT, raw_type="text", detail=dict(block))
    # Gemini-style
    if "inlineData" in block or "inline_data" in block:
        mime = ""
        blob = block.get("inlineData") or block.get("inline_data") or {}
        if isinstance(blob, dict):
            mime = str(blob.get("mimeType") or blob.get("mime_type") or "")
        if mime.startswith("image/"):
            return ContentPart(
                modality=Modality.IMAGE, raw_type="image", detail=dict(block)
            )
        if mime.startswith("audio/"):
            return ContentPart(
                modality=Modality.INPUT_AUDIO,
                raw_type="input_audio",
                detail=dict(block),
            )
        if mime.startswith("video/"):
            return ContentPart(
                modality=Modality.VIDEO_URL, raw_type="video_url", detail=dict(block)
            )
        return ContentPart(modality=Modality.FILE, raw_type="file", detail=dict(block))
    if "fileData" in block or "file_data" in block:
        return ContentPart(modality=Modality.FILE, raw_type="file", detail=dict(block))
    return ContentPart(modality=Modality.UNKNOWN, raw_type="object", detail=dict(block))


def _from_messages(messages: Any) -> list[ContentPart]:
    out: list[ContentPart] = []
    if not isinstance(messages, list):
        return out
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            out.append(ContentPart(modality=Modality.TEXT, raw_type="text"))
        elif isinstance(content, list):
            for block in content:
                part = _part_from_block(block)
                if part is not None:
                    out.append(part)
    return out


def _from_input_field(value: Any) -> list[ContentPart]:
    out: list[ContentPart] = []
    if isinstance(value, str):
        out.append(ContentPart(modality=Modality.TEXT, raw_type="text"))
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                out.append(ContentPart(modality=Modality.TEXT, raw_type="text"))
            elif isinstance(item, dict):
                # Responses API: {type, content: [...]} or direct parts
                if isinstance(item.get("content"), list):
                    for block in item["content"]:
                        part = _part_from_block(block)
                        if part is not None:
                            out.append(part)
                else:
                    part = _part_from_block(item)
                    if part is not None:
                        out.append(part)
    return out


def _from_anthropic_content(content: Any) -> list[ContentPart]:
    out: list[ContentPart] = []
    if isinstance(content, str):
        out.append(ContentPart(modality=Modality.TEXT, raw_type="text"))
    elif isinstance(content, list):
        for block in content:
            part = _part_from_block(block)
            if part is not None:
                out.append(part)
    return out


def _from_gemini_contents(contents: Any) -> list[ContentPart]:
    out: list[ContentPart] = []
    if not isinstance(contents, list):
        return out
    for entry in contents:
        if not isinstance(entry, dict):
            continue
        parts = entry.get("parts")
        if not isinstance(parts, list):
            continue
        for block in parts:
            part = _part_from_block(block)
            if part is not None:
                out.append(part)
    return out
