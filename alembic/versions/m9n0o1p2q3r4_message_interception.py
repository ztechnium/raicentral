"""message_interception

Revision ID: m9n0o1p2q3r4
Revises: i5j6k7l8m9n0
Create Date: 2026-12-11 08:40:00.000000

RAI-WP09: message interception receipts and binding-scoped approvals.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "m9n0o1p2q3r4"
down_revision: Union[str, None] = "i5j6k7l8m9n0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "message_interception_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("destination_kind", sa.String(length=64), nullable=False),
        sa.Column("destination_id", sa.String(length=512), nullable=False),
        sa.Column("destination_digest", sa.String(length=64), nullable=False),
        sa.Column("content_digest", sa.String(length=64), nullable=False),
        sa.Column("binding_digest", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason_code", sa.String(length=64), nullable=False),
        sa.Column("human_explanation", sa.Text(), nullable=True),
        sa.Column(
            "matched_rule_ids", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "policy_snapshot", postgresql.JSON(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("approval_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("actor_ref", sa.String(length=255), nullable=True),
        sa.Column("stream_mode", sa.String(length=32), nullable=True),
        sa.Column("content_byte_length", sa.Integer(), nullable=True),
        sa.Column(
            "content_capture_mode",
            sa.String(length=32),
            nullable=False,
            server_default="HASH_ONLY",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_message_interception_receipts_direction",
        "message_interception_receipts",
        ["direction"],
    )
    op.create_index(
        "ix_message_interception_receipts_destination_digest",
        "message_interception_receipts",
        ["destination_digest"],
    )
    op.create_index(
        "ix_message_interception_receipts_content_digest",
        "message_interception_receipts",
        ["content_digest"],
    )
    op.create_index(
        "ix_message_interception_receipts_binding_digest",
        "message_interception_receipts",
        ["binding_digest"],
    )
    op.create_index(
        "ix_message_interception_receipts_decision",
        "message_interception_receipts",
        ["decision"],
    )
    op.create_index(
        "ix_message_interception_receipts_approval_id",
        "message_interception_receipts",
        ["approval_id"],
    )
    op.create_index(
        "ix_message_interception_receipts_correlation_id",
        "message_interception_receipts",
        ["correlation_id"],
    )

    op.create_table(
        "message_interception_approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("binding_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="PENDING"
        ),
        sa.Column("request_receipt_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_message_interception_approvals_binding_digest",
        "message_interception_approvals",
        ["binding_digest"],
    )
    op.create_index(
        "ix_message_interception_approvals_status",
        "message_interception_approvals",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_message_interception_approvals_status",
        table_name="message_interception_approvals",
    )
    op.drop_index(
        "ix_message_interception_approvals_binding_digest",
        table_name="message_interception_approvals",
    )
    op.drop_table("message_interception_approvals")
    op.drop_index(
        "ix_message_interception_receipts_correlation_id",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_approval_id",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_decision",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_binding_digest",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_content_digest",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_destination_digest",
        table_name="message_interception_receipts",
    )
    op.drop_index(
        "ix_message_interception_receipts_direction",
        table_name="message_interception_receipts",
    )
    op.drop_table("message_interception_receipts")
