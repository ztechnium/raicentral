"""wp19_gateway_route_profiles

Revision ID: t8u9v0w1x2y3
Revises: s7t8u9v0w1x2
Create Date: 2026-12-11

RAI-WP19: additive gateway_route_profiles table for routing, load balancing,
circuit thresholds, and policy-checked fallback. Core only; no premium gate.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "t8u9v0w1x2y3"
down_revision: Union[str, None] = "s7t8u9v0w1x2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "gateway_route_profiles",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column(
            "strategy", sa.String(length=32), nullable=False, server_default="PRIORITY"
        ),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="ACTIVE"
        ),
        sa.Column("required_residency", sa.String(length=64), nullable=True),
        sa.Column("candidates", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "circuit_failure_threshold",
            sa.Integer(),
            nullable=False,
            server_default="3",
        ),
        sa.Column(
            "circuit_recovery_seconds",
            sa.Integer(),
            nullable=False,
            server_default="30",
        ),
        sa.Column("metadata", postgresql.JSON(astext_type=sa.Text()), nullable=False),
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
        sa.Column("created_by", sa.String(), nullable=True),
        sa.UniqueConstraint("name", name="uq_gateway_route_profiles_name"),
    )
    op.create_index(
        "ix_gateway_route_profiles_name", "gateway_route_profiles", ["name"]
    )
    op.create_index(
        "ix_gateway_route_profiles_status", "gateway_route_profiles", ["status"]
    )


def downgrade() -> None:
    op.drop_index(
        "ix_gateway_route_profiles_status", table_name="gateway_route_profiles"
    )
    op.drop_index("ix_gateway_route_profiles_name", table_name="gateway_route_profiles")
    op.drop_table("gateway_route_profiles")
