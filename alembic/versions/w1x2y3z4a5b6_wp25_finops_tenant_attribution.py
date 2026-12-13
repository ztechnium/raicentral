"""wp25 finops tenant attribution

Revision ID: w1x2y3z4a5b6
Revises: v0w1x2y3z4a5
Create Date: 2026-12-13

RAI-WP25: additive tenant_id on FinOps metering spans, settlements, and
reservations so cost attribution can roll up by WP39 tenant. Nullable for
legacy rows; new writes stamp from bound tenant context. Core only; no
premium gate.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "w1x2y3z4a5b6"
down_revision: Union[str, None] = "v0w1x2y3z4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "finops_metering_spans",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_finops_span_tenant_started",
        "finops_metering_spans",
        ["tenant_id", "started_at"],
    )
    op.create_index(
        "ix_finops_metering_spans_tenant_id",
        "finops_metering_spans",
        ["tenant_id"],
    )

    op.add_column(
        "finops_usage_settlements",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_finops_usage_settlements_tenant_id",
        "finops_usage_settlements",
        ["tenant_id"],
    )

    op.add_column(
        "finops_usage_reservations",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        "ix_finops_usage_reservations_tenant_id",
        "finops_usage_reservations",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_finops_usage_reservations_tenant_id",
        table_name="finops_usage_reservations",
    )
    op.drop_column("finops_usage_reservations", "tenant_id")

    op.drop_index(
        "ix_finops_usage_settlements_tenant_id",
        table_name="finops_usage_settlements",
    )
    op.drop_column("finops_usage_settlements", "tenant_id")

    op.drop_index(
        "ix_finops_metering_spans_tenant_id",
        table_name="finops_metering_spans",
    )
    op.drop_index(
        "ix_finops_span_tenant_started",
        table_name="finops_metering_spans",
    )
    op.drop_column("finops_metering_spans", "tenant_id")
