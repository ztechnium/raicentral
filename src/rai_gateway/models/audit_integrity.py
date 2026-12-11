"""Tamper-evident audit trail models (RAI-WP11)."""

from __future__ import annotations

import uuid

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base


class AuditTrailEntry(Base):
    """Hash-chained audit entry. ``entry_hash`` covers prev_hash + canonical payload."""

    __tablename__ = "audit_trail_entries"
    __table_args__ = (UniqueConstraint("seq", name="uq_audit_trail_entries_seq"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    seq = Column(BigInteger, nullable=False, index=True)
    prev_hash = Column(String(64), nullable=False)
    entry_hash = Column(String(64), nullable=False, index=True)
    event_type = Column(String(128), nullable=False, index=True)
    occurred_at = Column(DateTime(timezone=True), nullable=False)
    payload = Column(JSON, nullable=False)
    payload_hash = Column(String(64), nullable=False)
    actor = Column(String(255), nullable=True)
    resource_ref = Column(String(512), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AuditCheckpoint(Base):
    """Signed trusted anchor over a contiguous sequence range."""

    __tablename__ = "audit_checkpoints"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    from_seq = Column(BigInteger, nullable=False)
    to_seq = Column(BigInteger, nullable=False)
    entry_count = Column(Integer, nullable=False)
    chain_root = Column(String(64), nullable=False)
    signature = Column(String(128), nullable=False)
    key_id = Column(String(64), nullable=False)
    algorithm = Column(String(32), nullable=False, default="HMAC-SHA256")
    notes = Column(Text, nullable=True)
    signed_at = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
