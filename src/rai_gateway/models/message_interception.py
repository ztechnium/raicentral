"""SQLAlchemy models for RAI-WP09 message interception receipts and approvals."""

from __future__ import annotations

import uuid

from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base
from rai_gateway.models.tenant_owned import TenantOwned


class MessageInterceptionReceipt(TenantOwned, Base):
    """Durable evidence for a mandatory INPUT/OUTPUT interception decision."""

    __tablename__ = "message_interception_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    direction = Column(String(16), nullable=False, index=True)
    destination_kind = Column(String(64), nullable=False)
    destination_id = Column(String(512), nullable=False)
    destination_digest = Column(String(64), nullable=False, index=True)
    content_digest = Column(String(64), nullable=False, index=True)
    binding_digest = Column(String(64), nullable=False, index=True)
    decision = Column(String(32), nullable=False, index=True)
    reason_code = Column(String(64), nullable=False)
    human_explanation = Column(Text, nullable=True)
    matched_rule_ids = Column(JSON, nullable=True)
    policy_snapshot = Column(JSON, nullable=True)
    approval_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    correlation_id = Column(String(128), nullable=True, index=True)
    actor_ref = Column(String(255), nullable=True)
    stream_mode = Column(String(32), nullable=True)
    content_byte_length = Column(Integer, nullable=True)
    content_capture_mode = Column(String(32), nullable=False, default="HASH_ONLY")
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class MessageInterceptionApproval(TenantOwned, Base):
    """Approval bound to an exact destination+content binding digest."""

    __tablename__ = "message_interception_approvals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    binding_digest = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=False, default="PENDING", index=True)
    request_receipt_id = Column(UUID(as_uuid=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
