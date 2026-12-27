"""SQLAlchemy models for RAI-WP10 delegation handoff receipts."""

from __future__ import annotations

import uuid

from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base
from rai_gateway.models.tenant_owned import TenantOwned


class DelegationHandoffReceipt(TenantOwned, Base):
    """Evidence that an A2A handoff was authorized or denied before grant creation."""

    __tablename__ = "delegation_handoff_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sender_identity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    receiver_identity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    parent_delegation_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    decision = Column(String(16), nullable=False, index=True)
    reason_code = Column(String(64), nullable=False)
    human_explanation = Column(Text, nullable=True)
    requested_scope = Column(JSON, nullable=True)
    effective_scope = Column(JSON, nullable=True)
    chain_depth = Column(Integer, nullable=True)
    correlation_id = Column(String(128), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
