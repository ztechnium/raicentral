"""assessment_current_approval

Adds approval provenance columns to risk_assessments, backfills deterministic
per-scope revision numbers, resolves legacy duplicate APPROVED rows
(older duplicates -> SUPERSEDED, history preserved) and adds partial unique
indexes: one APPROVED record per exact scope, unique revision per scope.
Legacy approval actor/time/expiry are NOT inferred; they stay NULL and the
record resolves as LEGACY_UNVERIFIED until re-reviewed.

Revision ID: c8d9e0f1a2b4
Revises: c7d8e9f0a1b2
Create Date: 2026-12-22 09:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8d9e0f1a2b4"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLS = [
    sa.Column("approved_by", sa.String(), nullable=True),
    sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("approval_reason", sa.Text(), nullable=True),
    sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("superseded_by_id", sa.UUID(), nullable=True),
    sa.Column("configuration_fingerprint", sa.String(), nullable=True),
    sa.Column("methodology_revision", sa.String(), nullable=True),
    sa.Column("evidence_refs", sa.JSON(), nullable=True),
    sa.Column("review_trigger_ids", sa.JSON(), nullable=True),
]


def upgrade() -> None:
    with op.batch_alter_table("risk_assessments") as batch:
        for col in _COLS:
            batch.add_column(col.copy())
        batch.create_foreign_key(
            "fk_risk_assessments_superseded_by",
            "risk_assessments",
            ["superseded_by_id"],
            ["id"],
        )

    bind = op.get_bind()
    ra = sa.table(
        "risk_assessments",
        sa.column("id", sa.UUID()),
        sa.column("ai_system_id", sa.UUID()),
        sa.column("agent_version_id", sa.UUID()),
        sa.column("assessment_version", sa.Integer()),
        sa.column("status", sa.String()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("superseded_by_id", sa.UUID()),
    )
    rows = bind.execute(
        sa.select(
            ra.c.id,
            ra.c.ai_system_id,
            ra.c.agent_version_id,
            ra.c.status,
            ra.c.created_at,
        )
    ).fetchall()
    scopes: dict[tuple, list] = {}
    for r in rows:
        scopes.setdefault((r.ai_system_id, r.agent_version_id), []).append(r)
    for members in scopes.values():
        # Deterministic: oldest first; ties broken by id.
        members.sort(key=lambda r: (str(r.created_at or ""), str(r.id)))
        for rev, r in enumerate(members, start=1):
            bind.execute(
                ra.update().where(ra.c.id == r.id).values(assessment_version=rev)
            )
        approved = [r for r in members if r.status == "APPROVED"]
        if len(approved) > 1:
            keep = approved[-1]
            for r in approved[:-1]:
                bind.execute(
                    ra.update()
                    .where(ra.c.id == r.id)
                    .values(status="SUPERSEDED", superseded_by_id=keep.id)
                )

    op.create_index(
        "uq_risk_assessment_one_approved_version",
        "risk_assessments",
        ["agent_version_id"],
        unique=True,
        sqlite_where=sa.text("status = 'APPROVED' AND agent_version_id IS NOT NULL"),
        postgresql_where=sa.text(
            "status = 'APPROVED' AND agent_version_id IS NOT NULL"
        ),
    )
    op.create_index(
        "uq_risk_assessment_one_approved_system",
        "risk_assessments",
        ["ai_system_id"],
        unique=True,
        sqlite_where=sa.text("status = 'APPROVED' AND agent_version_id IS NULL"),
        postgresql_where=sa.text("status = 'APPROVED' AND agent_version_id IS NULL"),
    )
    op.create_index(
        "uq_risk_assessment_revision_version",
        "risk_assessments",
        ["agent_version_id", "assessment_version"],
        unique=True,
        sqlite_where=sa.text("agent_version_id IS NOT NULL"),
        postgresql_where=sa.text("agent_version_id IS NOT NULL"),
    )
    op.create_index(
        "uq_risk_assessment_revision_system",
        "risk_assessments",
        ["ai_system_id", "assessment_version"],
        unique=True,
        sqlite_where=sa.text("agent_version_id IS NULL"),
        postgresql_where=sa.text("agent_version_id IS NULL"),
    )


def downgrade() -> None:
    # Roll-forward preferred; downgrade drops structure only, never rows.
    for name in (
        "uq_risk_assessment_revision_system",
        "uq_risk_assessment_revision_version",
        "uq_risk_assessment_one_approved_system",
        "uq_risk_assessment_one_approved_version",
    ):
        op.drop_index(name, table_name="risk_assessments")
    with op.batch_alter_table("risk_assessments") as batch:
        batch.drop_constraint("fk_risk_assessments_superseded_by", type_="foreignkey")
        for col in reversed(_COLS):
            batch.drop_column(col.name)
