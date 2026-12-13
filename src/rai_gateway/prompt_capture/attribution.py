"""Version attribution for observed prompts (agent version + prompt catalog)."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from sqlalchemy.orm import Session

from rai_gateway.models.database import PromptVersion
from rai_gateway.models.evidence import RuntimeTrajectory
from rai_gateway.prompt_capture.domain import AttributionMethod, VersionAttribution

_WS_RE = re.compile(r"\s+")


def normalize_prompt_text(text: str | None) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", str(text).strip().lower())


def fingerprint_prompt_text(text: str | None) -> str | None:
    normalized = normalize_prompt_text(text)
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _coerce_prompt_version(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def resolve_version_attribution(
    db: Session,
    *,
    trajectory: RuntimeTrajectory | None,
    prompt_text: str | None = None,
    prompt_id: str | None = None,
    prompt_version: int | None = None,
    link_prompt_catalog: bool = True,
) -> VersionAttribution:
    """Attribute a capture to agent version and optional prompt catalog version.

    Fail closed: unknown catalog ids never become EXPLICIT links.
    """
    agent_id = trajectory.agent_id if trajectory else None
    agent_version_id = trajectory.agent_version_id if trajectory else None
    fp = fingerprint_prompt_text(prompt_text)

    if not link_prompt_catalog:
        method = (
            AttributionMethod.AGENT_VERSION_ONLY
            if agent_version_id
            else AttributionMethod.NONE
        )
        return VersionAttribution(
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            prompt_id=None,
            prompt_version=None,
            method=method,
            template_fingerprint=fp,
        )

    claimed_id = str(prompt_id).strip() if prompt_id else None
    claimed_version = _coerce_prompt_version(prompt_version)

    if claimed_id and claimed_version is not None:
        row = (
            db.query(PromptVersion)
            .filter(
                PromptVersion.prompt_id == claimed_id,
                PromptVersion.version == claimed_version,
            )
            .first()
        )
        if row is not None:
            return VersionAttribution(
                agent_id=agent_id,
                agent_version_id=agent_version_id,
                prompt_id=row.prompt_id,
                prompt_version=row.version,
                method=AttributionMethod.EXPLICIT,
                template_fingerprint=fp or fingerprint_prompt_text(row.template),
            )
        # Unknown ids: do not invent a catalog link.
        method = (
            AttributionMethod.AGENT_VERSION_ONLY
            if agent_version_id
            else AttributionMethod.NONE
        )
        return VersionAttribution(
            agent_id=agent_id,
            agent_version_id=agent_version_id,
            prompt_id=None,
            prompt_version=None,
            method=method,
            template_fingerprint=fp,
        )

    if fp:
        # Best-effort fingerprint match against catalog templates (bounded).
        candidates = (
            db.query(PromptVersion)
            .order_by(PromptVersion.created_at.desc())
            .limit(200)
            .all()
        )
        for row in candidates:
            if fingerprint_prompt_text(row.template) == fp:
                return VersionAttribution(
                    agent_id=agent_id,
                    agent_version_id=agent_version_id,
                    prompt_id=row.prompt_id,
                    prompt_version=row.version,
                    method=AttributionMethod.FINGERPRINT,
                    template_fingerprint=fp,
                )

    method = (
        AttributionMethod.AGENT_VERSION_ONLY
        if agent_version_id
        else AttributionMethod.NONE
    )
    return VersionAttribution(
        agent_id=agent_id,
        agent_version_id=agent_version_id,
        prompt_id=None,
        prompt_version=None,
        method=method,
        template_fingerprint=fp,
    )


def extract_prompt_text_from_payload(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("prompt", "content", "text", "user_prompt"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def extract_catalog_ids_from_payload(
    payload: dict[str, Any] | None,
) -> tuple[str | None, int | None]:
    if not isinstance(payload, dict):
        return None, None
    prompt_id = payload.get("prompt_id") or payload.get("catalog_prompt_id")
    version = payload.get("prompt_version") or payload.get("catalog_prompt_version")
    if isinstance(prompt_id, str) and prompt_id.strip():
        return prompt_id.strip(), _coerce_prompt_version(version)
    return None, _coerce_prompt_version(version)
