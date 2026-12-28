"""Prompt-capture content retention: purge bodies, keep attribution metadata."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.evidence.domain import CONTENT_PAYLOAD_FIELDS, ContentHandlingMode
from rai_gateway.models.evidence import (
    EvidenceArtifact,
    EvidenceEvent,
    RuntimeTrajectory,
)
from rai_gateway.models.prompt_capture import PromptCaptureRecord
from rai_gateway.prompt_capture.domain import DEFAULT_PROMPT_RETENTION_DAYS


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PromptCaptureRetentionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


class PromptCaptureRetentionService:
    def __init__(self, db: Session) -> None:
        self._db = db

    def compute_eligible_for_purge_at(
        self,
        *,
        anchor: datetime | None,
        retention_days: int | None,
    ) -> datetime | None:
        days = (
            retention_days
            if retention_days is not None
            else DEFAULT_PROMPT_RETENTION_DAYS
        )
        if days < 0:
            return None
        base = anchor or _utcnow()
        return base + timedelta(days=days)

    def is_purge_eligible(
        self,
        record: PromptCaptureRecord,
        *,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        if record.content_purged_at is not None:
            return False, "ALREADY_PURGED"
        trajectory = (
            self._db.query(RuntimeTrajectory)
            .filter(RuntimeTrajectory.id == record.trajectory_id)
            .first()
        )
        if trajectory is not None and trajectory.legal_hold:
            return False, "LEGAL_HOLD_ACTIVE"
        eligible_at = record.eligible_for_purge_at
        if eligible_at is None:
            return False, "NO_PURGE_DATE"
        current = now or _utcnow()
        if eligible_at.tzinfo is None:
            eligible_at = eligible_at.replace(tzinfo=timezone.utc)
        if eligible_at > current:
            return False, "NOT_EXPIRED"
        return True, "ELIGIBLE"

    def list_eligible_for_purge(
        self, *, limit: int = 100, now: datetime | None = None
    ) -> list[PromptCaptureRecord]:
        current = now or _utcnow()
        rows = (
            self._db.query(PromptCaptureRecord)
            .join(
                RuntimeTrajectory,
                RuntimeTrajectory.id == PromptCaptureRecord.trajectory_id,
            )
            .filter(
                RuntimeTrajectory.legal_hold.is_(False),
                PromptCaptureRecord.content_purged_at.is_(None),
                PromptCaptureRecord.eligible_for_purge_at.isnot(None),
                PromptCaptureRecord.eligible_for_purge_at <= current,
            )
            .order_by(PromptCaptureRecord.eligible_for_purge_at.asc())
            .limit(limit)
            .all()
        )
        out: list[PromptCaptureRecord] = []
        for row in rows:
            ok, _ = self.is_purge_eligible(row, now=current)
            if ok:
                out.append(row)
        return out

    def purge_content(
        self,
        record_id: UUID,
        *,
        actor: str = "system",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Strip stored prompt bodies; keep capture attribution metadata."""
        record = (
            self._db.query(PromptCaptureRecord)
            .filter(PromptCaptureRecord.id == record_id)
            .first()
        )
        if record is None:
            raise PromptCaptureRetentionError("NOT_FOUND", "Capture record not found")
        ok, code = self.is_purge_eligible(record, now=now)
        if not ok:
            raise PromptCaptureRetentionError(code, f"Purge not allowed: {code}")

        event = (
            self._db.query(EvidenceEvent)
            .filter(EvidenceEvent.id == record.evidence_event_id)
            .first()
        )
        if event is not None and isinstance(event.payload, dict):
            payload = dict(event.payload)
            for key in CONTENT_PAYLOAD_FIELDS:
                if key in payload:
                    payload[key] = None
            payload["content_purged"] = True
            payload["content_purged_by"] = actor
            event.payload = payload
            event.content_handling_mode = ContentHandlingMode.METADATA_ONLY.value
            event.redaction_status = "PURGED"

        artifacts = (
            self._db.query(EvidenceArtifact)
            .filter(
                EvidenceArtifact.trajectory_id == record.trajectory_id,
                EvidenceArtifact.event_id == record.evidence_event_id,
            )
            .all()
        )
        for artifact in artifacts:
            artifact.inline_content = None
            artifact.content_handling_mode = ContentHandlingMode.METADATA_ONLY.value

        record.content_purged_at = now or _utcnow()
        record.content_handling_mode = ContentHandlingMode.METADATA_ONLY.value
        record.redaction_status = "PURGED"
        self._db.flush()
        return {
            "id": str(record.id),
            "evidence_event_id": str(record.evidence_event_id),
            "content_purged_at": record.content_purged_at.isoformat(),
            "attribution_retained": True,
            "agent_version_id": (
                str(record.agent_version_id) if record.agent_version_id else None
            ),
            "prompt_id": record.prompt_id,
            "prompt_version": record.prompt_version,
            "attribution_method": record.attribution_method,
        }
