"""Gateway response cache policy persistence for RAI-WP21."""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base


class GatewayCachePolicy(Base):
    """Per-tenant defaults for exact/semantic gateway response caching."""

    __tablename__ = "gateway_cache_policies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), nullable=False, unique=True, index=True)
    exact_enabled = Column(Boolean, nullable=False, default=True)
    semantic_enabled = Column(Boolean, nullable=False, default=False)
    ttl_seconds = Column(Integer, nullable=False, default=300)
    semantic_threshold = Column(Float, nullable=False, default=0.92)
    max_entries = Column(Integer, nullable=False, default=1000)
    metadata_ = Column("metadata", JSON, nullable=False, default=dict)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
