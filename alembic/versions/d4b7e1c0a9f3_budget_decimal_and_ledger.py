"""budget decimal quantities + append-only ledger

Revision ID: d4b7e1c0a9f3
Revises: b9c0d1e2f3a4
Create Date: 2026-12-23 12:00:00.000000

* Converts every budget quantity from float to NUMERIC(38,12) (exact; existing
  values rounded to 12 fractional digits, which is lossless for float inputs
  that were ever meaningful).
* Adds ``runtime_budget_ledger_entries`` (append-only) and logical-operation
  addressing on reservations.
* Backfills one OPENING_BALANCE entry per non-empty window so the ledger sums
  to the existing counters. Nothing is fabricated: history before this
  migration is a single, explicitly-labelled opening balance.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4b7e1c0a9f3"
down_revision: Union[str, None] = "b9c0d1e2f3a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_QTY = sa.Numeric(38, 12)
_COLUMNS = {
    "runtime_budgets": ["limit_value"],
    "runtime_budget_windows": ["usage_value", "reserved_value"],
    "runtime_budget_checks": [
        "usage_before",
        "attempted_increment",
        "projected_usage",
        "limit_value",
    ],
    "runtime_budget_reservations": ["reserved_value", "settled_value", "delta_value"],
}


def upgrade() -> None:
    for table, cols in _COLUMNS.items():
        for col in cols:
            op.alter_column(
                table,
                col,
                type_=_QTY,
                existing_type=sa.Float(),
                postgresql_using=f"round({col}::numeric, 12)",
            )

    op.add_column(
        "runtime_budget_reservations",
        sa.Column("logical_operation_id", sa.String(), nullable=True),
    )
    op.add_column(
        "runtime_budget_reservations", sa.Column("attempt_id", sa.String(), nullable=True)
    )
    op.add_column(
        "runtime_budget_reservations",
        sa.Column("request_digest", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_runtime_budget_reservations_logical_operation_id",
        "runtime_budget_reservations",
        ["logical_operation_id"],
    )
    # Legacy reservations were addressed by their idempotency key.
    op.execute(
        "UPDATE runtime_budget_reservations SET logical_operation_id = idempotency_key, "
        "attempt_id = '1' WHERE logical_operation_id IS NULL"
    )

    op.create_table(
        "runtime_budget_ledger_entries",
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
        sa.Column("reservation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entry_type", sa.String(), nullable=False),
        sa.Column("metric", sa.String(), nullable=False),
        sa.Column("currency_code", sa.String(3), nullable=True),
        sa.Column("usage_delta", _QTY, nullable=False, server_default="0"),
        sa.Column("reserved_delta", _QTY, nullable=False, server_default="0"),
        sa.Column("logical_operation_id", sa.String(), nullable=True),
        sa.Column("attempt_id", sa.String(), nullable=True),
        sa.Column("request_digest", sa.String(), nullable=True),
        sa.Column(
            "terminal_for_reservation_id", postgresql.UUID(as_uuid=True), nullable=True
        ),
        sa.Column("trajectory_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("enforcement_receipt_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("metering_span_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approval_request_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "terminal_for_reservation_id", name="uq_budget_ledger_terminal_once"
        ),
        sa.UniqueConstraint(
            "budget_id",
            "logical_operation_id",
            "attempt_id",
            "entry_type",
            name="uq_budget_ledger_operation_entry",
        ),
    )
    op.create_index(
        "ix_runtime_budget_ledger_entries_budget_id",
        "runtime_budget_ledger_entries",
        ["budget_id"],
    )
    op.create_index(
        "ix_runtime_budget_ledger_entries_reservation_id",
        "runtime_budget_ledger_entries",
        ["reservation_id"],
    )
    op.create_index(
        "ix_runtime_budget_ledger_entries_entry_type",
        "runtime_budget_ledger_entries",
        ["entry_type"],
    )
    op.create_index(
        "ix_runtime_budget_ledger_entries_logical_operation_id",
        "runtime_budget_ledger_entries",
        ["logical_operation_id"],
    )
    op.create_index(
        "ix_runtime_budget_ledger_entries_trajectory_id",
        "runtime_budget_ledger_entries",
        ["trajectory_id"],
    )
    op.create_index(
        "ix_budget_ledger_window_time",
        "runtime_budget_ledger_entries",
        ["budget_window_id", "occurred_at"],
    )
    op.create_index(
        "ix_budget_ledger_budget_scope_time",
        "runtime_budget_ledger_entries",
        ["budget_id", "scope_id", "occurred_at"],
    )

    op.execute(
        """
        INSERT INTO runtime_budget_ledger_entries
            (id, budget_id, budget_window_id, scope_id, entry_type, metric,
             currency_code, usage_delta, reserved_delta, reason, occurred_at)
        SELECT gen_random_uuid(), w.budget_id, w.id, w.scope_id, 'OPENING_BALANCE',
               b.metric, b.currency_code, w.usage_value, w.reserved_value,
               'pre-ledger balance carried over by migration d4b7e1c0a9f3', now()
        FROM runtime_budget_windows w
        JOIN runtime_budgets b ON b.id = w.budget_id
        WHERE w.usage_value <> 0 OR w.reserved_value <> 0
        """
    )


def downgrade() -> None:
    op.drop_table("runtime_budget_ledger_entries")
    op.drop_index(
        "ix_runtime_budget_reservations_logical_operation_id",
        table_name="runtime_budget_reservations",
    )
    for col in ("request_digest", "attempt_id", "logical_operation_id"):
        op.drop_column("runtime_budget_reservations", col)
    for table, cols in _COLUMNS.items():
        for col in cols:
            op.alter_column(
                table,
                col,
                type_=sa.Float(),
                existing_type=_QTY,
                postgresql_using=f"{col}::double precision",
            )
