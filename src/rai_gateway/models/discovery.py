"""Persistence for basic AI discovery / shadow AI inventory (RAI-WP38)."""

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


class DiscoveryInventoryItem(TenantOwned, Base):
    __tablename__ = "discovery_inventory_items"
    __table_args__ = (
        Index(
            "uq_discovery_inventory_asset_key",
            "asset_key",
            tenant_key(),
            unique=True,
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_key = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    source = Column(String, nullable=False, index=True)  # MANUAL | SDK | NETWORK
    provider = Column(String, nullable=True, index=True)
    destination_hostname = Column(String, nullable=True, index=True)
    runtime_identity_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    ai_system_id = Column(
        UUID(as_uuid=True), ForeignKey("ai_systems.id"), nullable=True, index=True
    )
    status = Column(String, nullable=False, default="DISCOVERED", index=True)
    metadata_json = Column("metadata", JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DiscoveryFinding(Base):
    __tablename__ = "discovery_findings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    inventory_item_id = Column(
        UUID(as_uuid=True),
        ForeignKey("discovery_inventory_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_type = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    severity = Column(String, nullable=False, default="MEDIUM", index=True)
    status = Column(String, nullable=False, default="OPEN", index=True)
    evidence_refs = Column(JSON, nullable=True)
    observed_event_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
