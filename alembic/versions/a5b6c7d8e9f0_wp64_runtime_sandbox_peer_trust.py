"""wp64 runtime sandbox peer trust

Revision ID: a5b6c7d8e9f0
Revises: z4a5b6c7d8e9
Create Date: 2026-12-15

RAI-WP64: sandbox profiles, sessions, and peer trust receipts.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a5b6c7d8e9f0"
down_revision: Union[str, None] = "z4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sandbox_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "constraints", postgresql.JSON(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("profile_key", name="uq_sandbox_profile_key"),
    )
    op.create_index(
        "ix_sandbox_profiles_profile_key", "sandbox_profiles", ["profile_key"]
    )
    op.create_index("ix_sandbox_profiles_status", "sandbox_profiles", ["status"])

    op.create_table(
        "sandbox_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("runtime_identity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "peer_runtime_identity_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("ai_system_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("metadata", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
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
            ["profile_id"], ["sandbox_profiles.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["ai_system_id"], ["ai_systems.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_sandbox_sessions_profile_id", "sandbox_sessions", ["profile_id"]
    )
    op.create_index(
        "ix_sandbox_sessions_runtime_identity_id",
        "sandbox_sessions",
        ["runtime_identity_id"],
    )
    op.create_index(
        "ix_sandbox_sessions_peer_runtime_identity_id",
        "sandbox_sessions",
        ["peer_runtime_identity_id"],
    )
    op.create_index(
        "ix_sandbox_sessions_ai_system_id", "sandbox_sessions", ["ai_system_id"]
    )
    op.create_index("ix_sandbox_sessions_status", "sandbox_sessions", ["status"])

    op.create_table(
        "peer_trust_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "left_runtime_identity_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column(
            "right_runtime_identity_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("result", sa.String(), nullable=False),
        sa.Column("reason_code", sa.String(), nullable=False),
        sa.Column("evidence", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_peer_trust_receipts_left_runtime_identity_id",
        "peer_trust_receipts",
        ["left_runtime_identity_id"],
    )
    op.create_index(
        "ix_peer_trust_receipts_right_runtime_identity_id",
        "peer_trust_receipts",
        ["right_runtime_identity_id"],
    )
    op.create_index("ix_peer_trust_receipts_result", "peer_trust_receipts", ["result"])


def downgrade() -> None:
    op.drop_index("ix_peer_trust_receipts_result", table_name="peer_trust_receipts")
    op.drop_index(
        "ix_peer_trust_receipts_right_runtime_identity_id",
        table_name="peer_trust_receipts",
    )
    op.drop_index(
        "ix_peer_trust_receipts_left_runtime_identity_id",
        table_name="peer_trust_receipts",
    )
    op.drop_table("peer_trust_receipts")

    op.drop_index("ix_sandbox_sessions_status", table_name="sandbox_sessions")
    op.drop_index("ix_sandbox_sessions_ai_system_id", table_name="sandbox_sessions")
    op.drop_index(
        "ix_sandbox_sessions_peer_runtime_identity_id", table_name="sandbox_sessions"
    )
    op.drop_index(
        "ix_sandbox_sessions_runtime_identity_id", table_name="sandbox_sessions"
    )
    op.drop_index("ix_sandbox_sessions_profile_id", table_name="sandbox_sessions")
    op.drop_table("sandbox_sessions")

    op.drop_index("ix_sandbox_profiles_status", table_name="sandbox_profiles")
    op.drop_index("ix_sandbox_profiles_profile_key", table_name="sandbox_profiles")
    op.drop_table("sandbox_profiles")
