"""Gateway route profiles for RAI-WP19 routing / fallback."""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, Column, DateTime, Index, Integer, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base
from rai_gateway.models.tenant_owned import TenantOwned, tenant_key


class GatewayRouteProfile(TenantOwned, Base):
    """Named routing profile with ordered/weighted provider-model candidates."""

    __tablename__ = "gateway_route_profiles"
    __table_args__ = (
        Index("uq_gateway_route_profiles_name", "name", tenant_key(), unique=True),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(128), nullable=False, index=True)
    strategy = Column(String(32), nullable=False, default="PRIORITY")
    status = Column(String(32), nullable=False, default="ACTIVE", index=True)
    required_residency = Column(String(64), nullable=True)
    # [{provider, model_name, weight, priority, enabled}]
    candidates = Column(JSON, nullable=False, default=list)
    circuit_failure_threshold = Column(Integer, nullable=False, default=3)
    circuit_recovery_seconds = Column(Integer, nullable=False, default=30)
    metadata_ = Column("metadata", JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    created_by = Column(String, nullable=True)
