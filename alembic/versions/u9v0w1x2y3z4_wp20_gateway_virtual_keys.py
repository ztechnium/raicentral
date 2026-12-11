"""wp20_gateway_virtual_keys

Revision ID: u9v0w1x2y3z4
Revises: t8u9v0w1x2y3
Create Date: 2026-12-11

RAI-WP20: additive gateway_virtual_keys and usage windows for scoped keys,
RPM/TPM limits, revocation, and concurrent budget checks. Core only; no
premium gate.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "u9v0w1x2y3z4"
down_revision: Union[str, None] = "t8u9v0w1x2y3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "gateway_virtual_keys",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("key_prefix", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "runtime_identity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("agent_runtime_identities.id"),
            nullable=False,
        ),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default="ACTIVE"
        ),
        sa.Column(
            "allowed_providers",
            postgresql.JSON(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "allowed_models", postgresql.JSON(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "allowed_environments",
            postgresql.JSON(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("rpm_limit", sa.Integer(), nullable=True),
        sa.Column("tpm_limit", sa.Integer(), nullable=True),
        sa.Column("budget_token_limit", sa.Integer(), nullable=True),
        sa.Column(
            "budget_window_seconds",
            sa.Integer(),
            nullable=False,
            server_default="3600",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.Text(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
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
        sa.UniqueConstraint("key_hash", name="uq_gateway_virtual_keys_key_hash"),
        sa.UniqueConstraint("key_prefix", name="uq_gateway_virtual_keys_key_prefix"),
    )
    op.create_index(
        "ix_gateway_virtual_keys_key_prefix", "gateway_virtual_keys", ["key_prefix"]
    )
    op.create_index(
        "ix_gateway_virtual_keys_key_hash", "gateway_virtual_keys", ["key_hash"]
    )
    op.create_index(
        "ix_gateway_virtual_keys_runtime_identity_id",
        "gateway_virtual_keys",
        ["runtime_identity_id"],
    )
    op.create_index(
        "ix_gateway_virtual_keys_status", "gateway_virtual_keys", ["status"]
    )

    op.create_table(
        "gateway_virtual_key_usage_windows",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False
        ),
        sa.Column(
            "virtual_key_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("gateway_virtual_keys.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("usage_value", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reserved_value", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "virtual_key_id",
            "metric",
            "window_start",
            "window_seconds",
            name="uq_gateway_vk_usage_window",
        ),
    )
    op.create_index(
        "ix_gateway_virtual_key_usage_windows_virtual_key_id",
        "gateway_virtual_key_usage_windows",
        ["virtual_key_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_gateway_virtual_key_usage_windows_virtual_key_id",
        table_name="gateway_virtual_key_usage_windows",
    )
    op.drop_table("gateway_virtual_key_usage_windows")
    op.drop_index("ix_gateway_virtual_keys_status", table_name="gateway_virtual_keys")
    op.drop_index(
        "ix_gateway_virtual_keys_runtime_identity_id",
        table_name="gateway_virtual_keys",
    )
    op.drop_index("ix_gateway_virtual_keys_key_hash", table_name="gateway_virtual_keys")
    op.drop_index(
        "ix_gateway_virtual_keys_key_prefix", table_name="gateway_virtual_keys"
    )
    op.drop_table("gateway_virtual_keys")
