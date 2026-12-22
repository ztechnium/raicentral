"""Gateway virtual keys and usage windows for RAI-WP20."""

from __future__ import annotations

import uuid

from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from rai_gateway.models.database import Base


class GatewayVirtualKey(Base):
    """Scoped, revocable client credential bound to a runtime identity."""

    __tablename__ = "gateway_virtual_keys"
    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_gateway_virtual_keys_key_hash"),
        UniqueConstraint("key_prefix", name="uq_gateway_virtual_keys_key_prefix"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(128), nullable=False)
    key_prefix = Column(String(64), nullable=False, index=True)
    key_hash = Column(String(64), nullable=False, index=True)
    runtime_identity_id = Column(
        UUID(as_uuid=True),
        ForeignKey("agent_runtime_identities.id"),
        nullable=False,
        index=True,
    )
    tenant_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="ACTIVE", index=True)
    # Empty / null lists mean unrestricted for that dimension.
    allowed_providers = Column(JSON, nullable=False, default=list)
    allowed_models = Column(JSON, nullable=False, default=list)
    allowed_environments = Column(JSON, nullable=False, default=list)
    rpm_limit = Column(Integer, nullable=True)
    tpm_limit = Column(Integer, nullable=True)
    budget_token_limit = Column(Integer, nullable=True)
    budget_window_seconds = Column(Integer, nullable=False, default=3600)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    revocation_reason = Column(Text, nullable=True)
    revoked_by = Column(String, nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    metadata_ = Column("metadata", JSON, nullable=False, default=dict)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    runtime_identity = relationship(
        "AgentRuntimeIdentity", foreign_keys=[runtime_identity_id]
    )
    usage_windows = relationship(
        "GatewayVirtualKeyUsageWindow",
        back_populates="virtual_key",
        cascade="all, delete-orphan",
    )


class GatewayVirtualKeyUsageWindow(Base):
    """Concurrent-safe usage + reservation counters for RPM/TPM/budget windows."""

    __tablename__ = "gateway_virtual_key_usage_windows"
    __table_args__ = (
        UniqueConstraint(
            "virtual_key_id",
            "metric",
            "window_start",
            "window_seconds",
            name="uq_gateway_vk_usage_window",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    virtual_key_id = Column(
        UUID(as_uuid=True),
        ForeignKey("gateway_virtual_keys.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    metric = Column(String(32), nullable=False)
    window_start = Column(DateTime(timezone=True), nullable=False)
    window_seconds = Column(Integer, nullable=False)
    usage_value = Column(Float, nullable=False, default=0.0)
    reserved_value = Column(Float, nullable=False, default=0.0)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    virtual_key = relationship(
        "GatewayVirtualKey",
        back_populates="usage_windows",
        foreign_keys=[virtual_key_id],
    )
