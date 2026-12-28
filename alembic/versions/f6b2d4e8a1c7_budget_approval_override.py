"""budget approval override routing and envelope

Revision ID: f6b2d4e8a1c7
Revises: e5a1c3b7d9f2
Create Date: 2026-12-29 12:00:00.000000

Additive: budget approver role / TTL / overage cap, and the override envelope
stored on the approval request that an over-limit action opens.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f6b2d4e8a1c7"
down_revision: Union[str, None] = "e5a1c3b7d9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("runtime_budgets", sa.Column("approval_role", sa.String(), nullable=True))
    op.add_column(
        "runtime_budgets", sa.Column("approval_ttl_seconds", sa.Integer(), nullable=True)
    )
    op.add_column(
        "runtime_budgets",
        sa.Column("max_allowed_overage", sa.Numeric(38, 12), nullable=True),
    )
    op.add_column(
        "approval_requests", sa.Column("budget_override_envelope", sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("approval_requests", "budget_override_envelope")
    op.drop_column("runtime_budgets", "max_allowed_overage")
    op.drop_column("runtime_budgets", "approval_ttl_seconds")
    op.drop_column("runtime_budgets", "approval_role")
