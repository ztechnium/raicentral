"""budget window types, thresholds and threshold events

Revision ID: e5a1c3b7d9f2
Revises: d4b7e1c0a9f3
Create Date: 2026-12-29 10:00:00.000000

Additive. Every existing rule is stamped FIXED, keeping its epoch-aligned
semantics and its window ids/history untouched. ``warning_thresholds`` stays
NULL for existing rules (derived from the legacy single threshold).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e5a1c3b7d9f2"
down_revision: Union[str, None] = "d4b7e1c0a9f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_QTY = sa.Numeric(38, 12)


def upgrade() -> None:
    op.add_column(
        "runtime_budgets",
        sa.Column("window_type", sa.String(), nullable=False, server_default="FIXED"),
    )
    op.add_column("runtime_budgets", sa.Column("calendar_unit", sa.String(), nullable=True))
    op.add_column("runtime_budgets", sa.Column("timezone", sa.String(), nullable=True))
    op.add_column(
        "runtime_budgets", sa.Column("warning_thresholds", sa.JSON(), nullable=True)
    )

    op.create_table(
        "runtime_budget_threshold_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "budget_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("runtime_budgets.id"),
            nullable=False,
        ),
        sa.Column(
            "budget_window_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("runtime_budget_windows.id"),
            nullable=False,
        ),
        sa.Column("scope_id", sa.String(), nullable=False),
        sa.Column("window_key", sa.String(), nullable=False),
        sa.Column("event_kind", sa.String(), nullable=False, server_default="THRESHOLD"),
        sa.Column("threshold_pct", sa.Float(), nullable=False),
        sa.Column("pressure_pct", sa.Float(), nullable=False),
        sa.Column("used", _QTY, nullable=False),
        sa.Column("reserved", _QTY, nullable=False),
        sa.Column("limit_value", _QTY, nullable=False),
        sa.Column("metric", sa.String(), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=True),
        sa.Column("delivery_status", sa.String(), nullable=False, server_default="PENDING"),
        sa.Column("delivery_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("delivery_error", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rearmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_runtime_budget_threshold_events_budget_id",
        "runtime_budget_threshold_events",
        ["budget_id"],
    )
    op.create_index(
        "ix_runtime_budget_threshold_events_delivery_status",
        "runtime_budget_threshold_events",
        ["delivery_status"],
    )
    op.create_index(
        "uq_budget_threshold_active",
        "runtime_budget_threshold_events",
        ["budget_id", "scope_id", "window_key", "threshold_pct", "event_kind"],
        unique=True,
        postgresql_where=sa.text("rearmed_at IS NULL"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    blocked = bind.execute(
        sa.text("SELECT count(*) FROM runtime_budgets WHERE window_type <> 'FIXED'")
    ).scalar()
    if blocked:
        # Rolling/lifetime/calendar rules have no FIXED equivalent; collapsing them
        # would silently change enforcement (or divide by a zero duration).
        raise RuntimeError(
            f"Cannot downgrade: {blocked} budget(s) use CALENDAR/ROLLING/LIFETIME "
            "windows. Disable and delete them first."
        )
    op.drop_table("runtime_budget_threshold_events")
    for col in ("warning_thresholds", "timezone", "calendar_unit", "window_type"):
        op.drop_column("runtime_budgets", col)
