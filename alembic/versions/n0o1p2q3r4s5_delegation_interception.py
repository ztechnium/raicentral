"""delegation_interception

Revision ID: n0o1p2q3r4s5
Revises: m9n0o1p2q3r4
Create Date: 2026-12-11 08:45:00.000000

RAI-WP10: agent-to-agent handoff interception receipts.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "n0o1p2q3r4s5"
down_revision: Union[str, None] = "m9n0o1p2q3r4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "delegation_handoff_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sender_identity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "receiver_identity_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column(
            "parent_delegation_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("human_explanation", sa.Text(), nullable=True),
        sa.Column(
            "requested_scope", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "effective_scope", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("chain_depth", sa.Integer(), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_delegation_handoff_receipts_sender_identity_id",
        "delegation_handoff_receipts",
        ["sender_identity_id"],
    )
    op.create_index(
        "ix_delegation_handoff_receipts_receiver_identity_id",
        "delegation_handoff_receipts",
        ["receiver_identity_id"],
    )
    op.create_index(
        "ix_delegation_handoff_receipts_parent_delegation_id",
        "delegation_handoff_receipts",
        ["parent_delegation_id"],
    )
    op.create_index(
        "ix_delegation_handoff_receipts_decision",
        "delegation_handoff_receipts",
        ["decision"],
    )
    op.create_index(
        "ix_delegation_handoff_receipts_correlation_id",
        "delegation_handoff_receipts",
        ["correlation_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_delegation_handoff_receipts_correlation_id",
        table_name="delegation_handoff_receipts",
    )
    op.drop_index(
        "ix_delegation_handoff_receipts_decision",
        table_name="delegation_handoff_receipts",
    )
    op.drop_index(
        "ix_delegation_handoff_receipts_parent_delegation_id",
        table_name="delegation_handoff_receipts",
    )
    op.drop_index(
        "ix_delegation_handoff_receipts_receiver_identity_id",
        table_name="delegation_handoff_receipts",
    )
    op.drop_index(
        "ix_delegation_handoff_receipts_sender_identity_id",
        table_name="delegation_handoff_receipts",
    )
    op.drop_table("delegation_handoff_receipts")
