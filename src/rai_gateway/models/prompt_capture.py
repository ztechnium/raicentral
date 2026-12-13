"""SQLAlchemy models for RAI-WP29 prompt capture and version attribution."""

from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base


class PromptCaptureRecord(Base):
    """Durable attribution + retention metadata for an observed prompt body.

    Content bodies live on evidence events/artifacts; this row links versions and
    tracks when content may be purged while keeping attribution.
    """

    __tablename__ = "prompt_capture_records"
    __table_args__ = (
        UniqueConstraint(
            "evidence_event_id",
            name="uq_prompt_capture_evidence_event",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    evidence_event_id = Column(
        UUID(as_uuid=True),
        ForeignKey("evidence_events.id"),
        nullable=False,
        index=True,
    )
    trajectory_id = Column(
        UUID(as_uuid=True),
        ForeignKey("runtime_trajectories.id"),
        nullable=False,
        index=True,
    )
    agent_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    agent_version_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    prompt_id = Column(String, nullable=True, index=True)
    prompt_version = Column(Integer, nullable=True)
    attribution_method = Column(String, nullable=False, default="NONE", index=True)
    template_fingerprint = Column(String, nullable=True, index=True)
    content_handling_mode = Column(String, nullable=False, default="METADATA_ONLY")
    capture_opted_in = Column(Boolean, nullable=False, default=False)
    redaction_status = Column(String, nullable=False, default="NOT_REQUIRED")
    retention_days = Column(Integer, nullable=True)
    eligible_for_purge_at = Column(DateTime(timezone=True), nullable=True, index=True)
    content_purged_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
