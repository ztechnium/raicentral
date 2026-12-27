"""Saved guardrail configuration (templates themselves are code)."""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.sql import func

from rai_gateway.models.database import Base
from rai_gateway.models.tenant_owned import TenantOwned, tenant_key


class GuardrailConfiguration(TenantOwned, Base):
    """One template's settings for the organization or for one AI system.

    ``ai_system_id`` NULL is the organization setting. A row for an AI system replaces
    it for that system. No row means the template is OFF.
    """

    __tablename__ = "guardrail_configurations"
    __table_args__ = (
        Index(
            "uq_guardrail_config_org",
            "template_key",
            tenant_key(),
            unique=True,
            postgresql_where=text("ai_system_id IS NULL"),
        ),
        Index(
            "uq_guardrail_config_system",
            "template_key",
            "ai_system_id",
            unique=True,
            postgresql_where=text("ai_system_id IS NOT NULL"),
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_key = Column(String(64), nullable=False)
    ai_system_id = Column(
        UUID(as_uuid=True), ForeignKey("ai_systems.id"), nullable=True, index=True
    )
    mode = Column(String(16), nullable=False, default="OFF")
    # action, surfaces, detectors, mask_style, terms, allow_terms, max_chars
    settings = Column(JSON, nullable=False, default=dict)
    revision = Column(Integer, nullable=False, default=1)
    updated_by = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
