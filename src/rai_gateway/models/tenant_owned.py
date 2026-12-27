"""Mixin for rows that belong to one tenant (see ``core.tenant_scope``)."""

from __future__ import annotations

from sqlalchemy import Column, ForeignKey, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declared_attr


class TenantOwned:
    """``tenant_id`` is filled in on insert. ``NULL`` means the default tenant."""

    @declared_attr
    def tenant_id(cls):  # noqa: N805
        return Column(
            UUID(as_uuid=True),
            ForeignKey("tenants.id", ondelete="RESTRICT"),
            nullable=True,
            index=True,
        )


def tenant_key():
    """Index expression that keeps a name unique inside each tenant."""
    return func.coalesce(
        text("tenant_id"), text("'00000000-0000-0000-0000-000000000000'::uuid")
    )
