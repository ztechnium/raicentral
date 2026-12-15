"""wp54 policy revisions

Revision ID: y3z4a5b6c7d8
Revises: x2y3z4a5b6c7
Create Date: 2026-12-15

RAI-WP54: additive policy-as-code revision snapshots for lifecycle,
lint, simulation, import/export, and publish approvals.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "y3z4a5b6c7d8"
down_revision: Union[str, None] = "x2y3z4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "policy_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ai_system_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("bundle", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("lint_report", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("approved_by", sa.String(), nullable=True),
        sa.Column("exception_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(["ai_system_id"], ["ai_systems.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "ai_system_id", "revision", name="uq_policy_revision_system_rev"
        ),
    )
    op.create_index(
        "ix_policy_revisions_ai_system_id", "policy_revisions", ["ai_system_id"]
    )
    op.create_index("ix_policy_revisions_status", "policy_revisions", ["status"])
    op.create_index(
        "ix_policy_revisions_exception_id", "policy_revisions", ["exception_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_policy_revisions_exception_id", table_name="policy_revisions")
    op.drop_index("ix_policy_revisions_status", table_name="policy_revisions")
    op.drop_index("ix_policy_revisions_ai_system_id", table_name="policy_revisions")
    op.drop_table("policy_revisions")
