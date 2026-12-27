"""readiness_policy_and_assurance_binding

* readiness_policies: append-only revisioned STRICT/COMPATIBILITY policy.
  No rows are seeded, so every existing scope keeps COMPATIBILITY (current
  behaviour) until a policy is explicitly written (staged rollout, R3).
* assurance_records: assessment / fingerprint / policy-revision binding and an
  immutable decision package. Legacy records keep NULLs (never inferred).
* reassessment_triggers: review-workflow context + dedupe key. Existing rows
  become blocking=true (they always blocked eligibility). A partial unique index
  guarantees at most one open trigger per dedupe key.

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-12-22 14:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "d8e9f0a1b2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ASSURANCE = [
    sa.Column("assessment_id", sa.UUID(), nullable=True),
    sa.Column("governance_fingerprint", sa.String(), nullable=True),
    sa.Column("policy_revision", sa.Integer(), nullable=True),
    sa.Column("decision_package", sa.JSON(), nullable=True),
]
_TRIGGER = [
    sa.Column("blocking", sa.Boolean(), nullable=False, server_default=sa.true()),
    sa.Column("source_type", sa.String(), nullable=True),
    sa.Column("dedupe_key", sa.String(), nullable=True),
    sa.Column("assessment_id", sa.UUID(), nullable=True),
    sa.Column("severity", sa.String(), nullable=True),
    sa.Column("evidence_refs", sa.JSON(), nullable=True),
    sa.Column("policy_revision", sa.Integer(), nullable=True),
    sa.Column("source_time", sa.DateTime(timezone=True), nullable=True),
]
_OPEN = "status IN ('REQUIRED','IN_PROGRESS') AND dedupe_key IS NOT NULL"


def upgrade() -> None:
    op.create_table(
        "readiness_policies",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("ai_system_id", sa.UUID(), sa.ForeignKey("ai_systems.id")),
        sa.Column("environment", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
    )
    op.create_index(
        "ix_readiness_policies_ai_system_id", "readiness_policies", ["ai_system_id"]
    )
    op.create_index(
        "uq_readiness_policy_rev_system",
        "readiness_policies",
        ["ai_system_id", "environment", "revision"],
        unique=True,
        sqlite_where=sa.text("ai_system_id IS NOT NULL"),
        postgresql_where=sa.text("ai_system_id IS NOT NULL"),
    )
    op.create_index(
        "uq_readiness_policy_rev_default",
        "readiness_policies",
        ["environment", "revision"],
        unique=True,
        sqlite_where=sa.text("ai_system_id IS NULL"),
        postgresql_where=sa.text("ai_system_id IS NULL"),
    )
    with op.batch_alter_table("assurance_records") as batch:
        for c in _ASSURANCE:
            batch.add_column(c.copy())
    with op.batch_alter_table("reassessment_triggers") as batch:
        for c in _TRIGGER:
            batch.add_column(c.copy())
    op.create_index(
        "ix_reassessment_triggers_dedupe_key", "reassessment_triggers", ["dedupe_key"]
    )
    op.create_index(
        "uq_reassessment_open_dedupe",
        "reassessment_triggers",
        ["dedupe_key"],
        unique=True,
        sqlite_where=sa.text(_OPEN),
        postgresql_where=sa.text(_OPEN),
    )


def downgrade() -> None:
    op.drop_index("uq_reassessment_open_dedupe", table_name="reassessment_triggers")
    op.drop_index(
        "ix_reassessment_triggers_dedupe_key", table_name="reassessment_triggers"
    )
    with op.batch_alter_table("reassessment_triggers") as batch:
        for c in reversed(_TRIGGER):
            batch.drop_column(c.name)
    with op.batch_alter_table("assurance_records") as batch:
        for c in reversed(_ASSURANCE):
            batch.drop_column(c.name)
    op.drop_index("uq_readiness_policy_rev_default", table_name="readiness_policies")
    op.drop_index("uq_readiness_policy_rev_system", table_name="readiness_policies")
    op.drop_index("ix_readiness_policies_ai_system_id", table_name="readiness_policies")
    op.drop_table("readiness_policies")
