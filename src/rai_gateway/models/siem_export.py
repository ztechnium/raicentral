"""Durable SIEM export outbox models (RAI-WP12)."""

from __future__ import annotations

import uuid

from sqlalchemy import Column, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base


class SiemExportOutbox(Base):
    """Durable outbox row for a signed, redacted SIEM export event."""

    __tablename__ = "siem_export_outbox"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_siem_export_outbox_event_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id = Column(String(128), nullable=False, index=True)
    schema_version = Column(String(32), nullable=False)
    event_type = Column(String(128), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    payload_digest = Column(String(64), nullable=False)
    signature = Column(String(128), nullable=False)
    key_id = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, default="pending", index=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime(timezone=True), nullable=False)
    processed_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    destination = Column(String(512), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
