"""wp21_gateway_response_cache

Revision ID: v0w1x2y3z4a5
Revises: u9v0w1x2y3z4
Create Date: 2026-12-11

RAI-WP21: additive gateway_cache_policies for per-tenant exact/semantic
response cache defaults (TTL, threshold). Response bodies stay in
memory/Redis; Core only; no premium gate.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v0w1x2y3z4a5"
down_revision: Union[str, None] = "u9v0w1x2y3z4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "gateway_cache_policies",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column(
            "tenant_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True
        ),
        sa.Column(
            "exact_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "semantic_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("ttl_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column(
            "semantic_threshold",
            sa.Float(),
            nullable=False,
            server_default="0.92",
        ),
        sa.Column("max_entries", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column(
            "metadata",
            postgresql.JSON(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_gateway_cache_policies_tenant_id",
        "gateway_cache_policies",
        ["tenant_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_gateway_cache_policies_tenant_id", table_name="gateway_cache_policies"
    )
    op.drop_table("gateway_cache_policies")
