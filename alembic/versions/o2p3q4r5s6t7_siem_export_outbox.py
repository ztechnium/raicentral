"""siem_export_outbox

Revision ID: o2p3q4r5s6t7
Revises: l8m9n0o1p2q3
Create Date: 2026-12-11 08:40:00.000000

RAI-WP12: durable signed SIEM export outbox.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "o2p3q4r5s6t7"
down_revision: Union[str, None] = "l8m9n0o1p2q3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "siem_export_outbox",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_digest", sa.String(length=64), nullable=False),
        sa.Column("signature", sa.String(length=128), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("destination", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_siem_export_outbox_event_id"),
    )
    op.create_index(
        "ix_siem_export_outbox_event_id", "siem_export_outbox", ["event_id"]
    )
    op.create_index(
        "ix_siem_export_outbox_event_type", "siem_export_outbox", ["event_type"]
    )
    op.create_index("ix_siem_export_outbox_status", "siem_export_outbox", ["status"])


def downgrade() -> None:
    op.drop_index("ix_siem_export_outbox_status", table_name="siem_export_outbox")
    op.drop_index("ix_siem_export_outbox_event_type", table_name="siem_export_outbox")
    op.drop_index("ix_siem_export_outbox_event_id", table_name="siem_export_outbox")
    op.drop_table("siem_export_outbox")
