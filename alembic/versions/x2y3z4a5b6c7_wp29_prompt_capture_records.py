"""wp29 prompt capture records

Revision ID: x2y3z4a5b6c7
Revises: w1x2y3z4a5b6
Create Date: 2026-12-13

RAI-WP29: durable prompt capture attribution and retention metadata.
Additive only; content bodies remain on evidence events/artifacts.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "x2y3z4a5b6c7"
down_revision: Union[str, None] = "w1x2y3z4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "prompt_capture_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("evidence_event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("trajectory_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("agent_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("prompt_id", sa.String(), nullable=True),
        sa.Column("prompt_version", sa.Integer(), nullable=True),
        sa.Column("attribution_method", sa.String(), nullable=False),
        sa.Column("template_fingerprint", sa.String(), nullable=True),
        sa.Column("content_handling_mode", sa.String(), nullable=False),
        sa.Column("capture_opted_in", sa.Boolean(), nullable=False),
        sa.Column("redaction_status", sa.String(), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=True),
        sa.Column("eligible_for_purge_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_purged_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["evidence_event_id"],
            ["evidence_events.id"],
        ),
        sa.ForeignKeyConstraint(
            ["trajectory_id"],
            ["runtime_trajectories.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "evidence_event_id", name="uq_prompt_capture_evidence_event"
        ),
    )
    op.create_index(
        "ix_prompt_capture_records_tenant_id",
        "prompt_capture_records",
        ["tenant_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_evidence_event_id",
        "prompt_capture_records",
        ["evidence_event_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_trajectory_id",
        "prompt_capture_records",
        ["trajectory_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_agent_id",
        "prompt_capture_records",
        ["agent_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_agent_version_id",
        "prompt_capture_records",
        ["agent_version_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_prompt_id",
        "prompt_capture_records",
        ["prompt_id"],
    )
    op.create_index(
        "ix_prompt_capture_records_attribution_method",
        "prompt_capture_records",
        ["attribution_method"],
    )
    op.create_index(
        "ix_prompt_capture_records_template_fingerprint",
        "prompt_capture_records",
        ["template_fingerprint"],
    )
    op.create_index(
        "ix_prompt_capture_records_eligible_for_purge_at",
        "prompt_capture_records",
        ["eligible_for_purge_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_prompt_capture_records_eligible_for_purge_at",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_template_fingerprint",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_attribution_method",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_prompt_id",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_agent_version_id",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_agent_id",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_trajectory_id",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_evidence_event_id",
        table_name="prompt_capture_records",
    )
    op.drop_index(
        "ix_prompt_capture_records_tenant_id",
        table_name="prompt_capture_records",
    )
    op.drop_table("prompt_capture_records")
