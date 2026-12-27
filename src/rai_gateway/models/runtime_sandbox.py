"""Persistence for runtime sandbox profiles, sessions, and peer trust (RAI-WP64)."""

from __future__ import annotations

import uuid

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base
from rai_gateway.models.tenant_owned import TenantOwned, tenant_key


class SandboxProfile(TenantOwned, Base):
    __tablename__ = "sandbox_profiles"
    __table_args__ = (
        Index("uq_sandbox_profile_key", "profile_key", tenant_key(), unique=True),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_key = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    constraints = Column(JSON, nullable=False, default=dict)
    status = Column(String, nullable=False, default="ACTIVE", index=True)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class SandboxSession(TenantOwned, Base):
    __tablename__ = "sandbox_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    profile_id = Column(
        UUID(as_uuid=True),
        ForeignKey("sandbox_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    runtime_identity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    peer_runtime_identity_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    ai_system_id = Column(
        UUID(as_uuid=True), ForeignKey("ai_systems.id"), nullable=True, index=True
    )
    status = Column(String, nullable=False, default="ACTIVE", index=True)
    metadata_json = Column("metadata", JSON, nullable=True)
    created_by = Column(String, nullable=False)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PeerTrustReceipt(TenantOwned, Base):
    __tablename__ = "peer_trust_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    left_runtime_identity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    right_runtime_identity_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    result = Column(String, nullable=False, index=True)  # TRUSTED | DENIED
    reason_code = Column(String, nullable=False)
    evidence = Column(JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
