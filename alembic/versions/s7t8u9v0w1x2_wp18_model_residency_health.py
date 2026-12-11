"""wp18_model_residency_health

Revision ID: s7t8u9v0w1x2
Revises: r6s7t8u9v0w1
Create Date: 2026-12-11

RAI-WP18: additive residency and health columns on model_resources for
cross-provider model management. Core catalog only; no premium gate.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "s7t8u9v0w1x2"
down_revision: Union[str, None] = "r6s7t8u9v0w1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "model_resources", sa.Column("region", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "model_resources",
        sa.Column("data_residency", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "model_resources",
        sa.Column(
            "health_status",
            sa.String(length=32),
            nullable=False,
            server_default="UNKNOWN",
        ),
    )
    op.add_column(
        "model_resources",
        sa.Column("last_health_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("model_resources", "last_health_at")
    op.drop_column("model_resources", "health_status")
    op.drop_column("model_resources", "data_residency")
    op.drop_column("model_resources", "region")
