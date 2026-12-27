"""risk_review_rule_sets

Append-only, revisioned, per-system / instance-default overrides for the risk
review rules (previously a code constant). Additive; no backfill - absent rows mean
the built-in defaults, so behaviour is unchanged until an authorized actor sets rules.

Revision ID: a1b2c3d4e5f7
Revises: f0a1b2c3d4e5
Create Date: 2026-12-22 18:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f7"
down_revision: Union[str, None] = "f0a1b2c3d4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "risk_review_rule_sets",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("ai_system_id", sa.UUID(), sa.ForeignKey("ai_systems.id")),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("rules", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_risk_review_rule_sets_ai_system_id",
        "risk_review_rule_sets",
        ["ai_system_id"],
    )
    op.create_index(
        "uq_risk_review_rules_system_rev",
        "risk_review_rule_sets",
        ["ai_system_id", "revision"],
        unique=True,
        sqlite_where=sa.text("ai_system_id IS NOT NULL"),
        postgresql_where=sa.text("ai_system_id IS NOT NULL"),
    )
    op.create_index(
        "uq_risk_review_rules_default_rev",
        "risk_review_rule_sets",
        ["revision"],
        unique=True,
        sqlite_where=sa.text("ai_system_id IS NULL"),
        postgresql_where=sa.text("ai_system_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_table("risk_review_rule_sets")
