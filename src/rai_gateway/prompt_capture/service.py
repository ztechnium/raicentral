"""Prompt capture service: version attribution + retention records (RAI-WP29)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from rai_gateway.finops.tenant_stamp import resolve_tenant_id
from rai_gateway.models.evidence import EvidenceEvent, RuntimeTrajectory
from rai_gateway.models.prompt_capture import PromptCaptureRecord
from rai_gateway.models.registry import AgentVersion
from rai_gateway.prompt_capture.attribution import (
    extract_catalog_ids_from_payload,
    extract_prompt_text_from_payload,
    resolve_version_attribution,
)
from rai_gateway.prompt_capture.domain import AttributionMethod
from rai_gateway.prompt_capture.policy import resolve_prompt_capture_policy
from rai_gateway.prompt_capture.retention import PromptCaptureRetentionService


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PromptCaptureService:
    def __init__(self, db: Session) -> None:
        self._db = db
        self._retention = PromptCaptureRetentionService(db)

    def _agent_policy(self, agent_version_id: UUID | None) -> dict[str, Any]:
        if agent_version_id is None:
            return {}
        version = (
            self._db.query(AgentVersion)
            .filter(AgentVersion.id == agent_version_id)
            .first()
        )
        if version is None:
            return {}
        if isinstance(version.evidence_content_policy, dict):
            return dict(version.evidence_content_policy)
        meta = version.configuration_snapshot or {}
        if isinstance(meta, dict):
            policy = meta.get("evidence_content_policy")
            if isinstance(policy, dict):
                return dict(policy)
        return {}

    def record_from_event(
        self,
        event: EvidenceEvent,
        *,
        trajectory: RuntimeTrajectory | None = None,
        prompt_id: str | None = None,
        prompt_version: int | None = None,
        capture_opted_in: bool | None = None,
    ) -> PromptCaptureRecord | None:
        """Create or refresh a capture record for a PROMPT_OBSERVED evidence event."""
        existing = (
            self._db.query(PromptCaptureRecord)
            .filter(PromptCaptureRecord.evidence_event_id == event.id)
            .first()
        )
        if existing is not None:
            return existing

        traj = trajectory or (
            self._db.query(RuntimeTrajectory)
            .filter(RuntimeTrajectory.id == event.trajectory_id)
            .first()
        )
        policy_raw = self._agent_policy(traj.agent_version_id if traj else None)
        policy = resolve_prompt_capture_policy(policy_raw)
        opted_in = (
            bool(capture_opted_in)
            if capture_opted_in is not None
            else policy.prompt_capture_enabled
        )
        if not opted_in:
            return None

        payload = event.payload if isinstance(event.payload, dict) else {}
        text = extract_prompt_text_from_payload(payload)
        catalog_id, catalog_ver = extract_catalog_ids_from_payload(payload)
        if prompt_id:
            catalog_id = prompt_id
        if prompt_version is not None:
            catalog_ver = prompt_version

        attribution = resolve_version_attribution(
            self._db,
            trajectory=traj,
            prompt_text=text,
            prompt_id=catalog_id,
            prompt_version=catalog_ver,
            link_prompt_catalog=policy.link_prompt_catalog,
        )

        retention_days = policy.retention_days
        eligible = self._retention.compute_eligible_for_purge_at(
            anchor=event.occurred_at or _utcnow(),
            retention_days=retention_days,
        )
        record = PromptCaptureRecord(
            tenant_id=resolve_tenant_id(fallback=None),
            evidence_event_id=event.id,
            trajectory_id=event.trajectory_id,
            agent_id=attribution.agent_id,
            agent_version_id=attribution.agent_version_id,
            prompt_id=attribution.prompt_id,
            prompt_version=attribution.prompt_version,
            attribution_method=attribution.method.value,
            template_fingerprint=attribution.template_fingerprint,
            content_handling_mode=event.content_handling_mode
            or policy.prompt_mode
            or "METADATA_ONLY",
            capture_opted_in=True,
            redaction_status=event.redaction_status or "APPLIED",
            retention_days=retention_days,
            eligible_for_purge_at=eligible,
        )
        self._db.add(record)
        self._db.flush()
        return record

    def get_by_id(self, record_id: UUID) -> PromptCaptureRecord | None:
        return (
            self._db.query(PromptCaptureRecord)
            .filter(PromptCaptureRecord.id == record_id)
            .first()
        )

    def get_by_event_id(self, event_id: UUID) -> PromptCaptureRecord | None:
        return (
            self._db.query(PromptCaptureRecord)
            .filter(PromptCaptureRecord.evidence_event_id == event_id)
            .first()
        )

    def list_records(
        self,
        *,
        trajectory_id: UUID | None = None,
        agent_version_id: UUID | None = None,
        prompt_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PromptCaptureRecord]:
        query = self._db.query(PromptCaptureRecord)
        if trajectory_id is not None:
            query = query.filter(PromptCaptureRecord.trajectory_id == trajectory_id)
        if agent_version_id is not None:
            query = query.filter(
                PromptCaptureRecord.agent_version_id == agent_version_id
            )
        if prompt_id:
            query = query.filter(PromptCaptureRecord.prompt_id == prompt_id)
        return (
            query.order_by(PromptCaptureRecord.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

    def serialize(self, record: PromptCaptureRecord) -> dict[str, Any]:
        return {
            "id": str(record.id),
            "tenant_id": str(record.tenant_id) if record.tenant_id else None,
            "evidence_event_id": str(record.evidence_event_id),
            "trajectory_id": str(record.trajectory_id),
            "agent_id": str(record.agent_id) if record.agent_id else None,
            "agent_version_id": (
                str(record.agent_version_id) if record.agent_version_id else None
            ),
            "prompt_id": record.prompt_id,
            "prompt_version": record.prompt_version,
            "attribution_method": record.attribution_method,
            "template_fingerprint": record.template_fingerprint,
            "content_handling_mode": record.content_handling_mode,
            "capture_opted_in": record.capture_opted_in,
            "redaction_status": record.redaction_status,
            "retention_days": record.retention_days,
            "eligible_for_purge_at": (
                record.eligible_for_purge_at.isoformat()
                if record.eligible_for_purge_at
                else None
            ),
            "content_purged_at": (
                record.content_purged_at.isoformat()
                if record.content_purged_at
                else None
            ),
            "content_purged": record.content_purged_at is not None,
            "created_at": (
                record.created_at.isoformat() if record.created_at else None
            ),
        }

    def attribution_for_event(self, event_id: UUID) -> dict[str, Any] | None:
        record = self.get_by_event_id(event_id)
        if record is None:
            return None
        return {
            "capture_record_id": str(record.id),
            "agent_id": str(record.agent_id) if record.agent_id else None,
            "agent_version_id": (
                str(record.agent_version_id) if record.agent_version_id else None
            ),
            "prompt_id": record.prompt_id,
            "prompt_version": record.prompt_version,
            "attribution_method": record.attribution_method
            or AttributionMethod.NONE.value,
            "template_fingerprint": record.template_fingerprint,
            "content_purged": record.content_purged_at is not None,
            "retention_days": record.retention_days,
        }

    def purge_content(
        self, record_id: UUID, *, actor: str = "system"
    ) -> dict[str, Any]:
        return self._retention.purge_content(record_id, actor=actor)

    def list_purge_eligible(self, *, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._retention.list_eligible_for_purge(limit=limit)
        return [self.serialize(row) for row in rows]
