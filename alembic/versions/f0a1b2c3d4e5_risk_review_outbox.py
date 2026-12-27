"""risk_review_outbox

Transactional outbox for the risk -> reassessment bridge. ``(event_type, source_id)``
is unique so duplicate delivery cannot enqueue/process an event twice. Additive;
no backfill (historic signals/findings are not retro-triggered, so enabling the
bridge never floods reviewers).

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
Create Date: 2026-12-22 16:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f0a1b2c3d4e5"
down_revision: Union[str, None] = "e9f0a1b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "risk_review_outbox",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("event_type", sa.String(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column(
            "ai_system_id", sa.UUID(), sa.ForeignKey("ai_systems.id"), nullable=False
        ),
        sa.Column("agent_version_id", sa.UUID(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "event_type", "source_id", name="uq_risk_review_outbox_event"
        ),
    )
    op.create_index(
        "ix_risk_review_outbox_event_type", "risk_review_outbox", ["event_type"]
    )
    op.create_index(
        "ix_risk_review_outbox_ai_system_id", "risk_review_outbox", ["ai_system_id"]
    )
    op.create_index(
        "ix_risk_review_outbox_agent_version_id",
        "risk_review_outbox",
        ["agent_version_id"],
    )
    op.create_index("ix_risk_review_outbox_status", "risk_review_outbox", ["status"])


def downgrade() -> None:
    op.drop_table("risk_review_outbox")
