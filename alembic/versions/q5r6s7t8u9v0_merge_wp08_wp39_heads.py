"""merge WP08 extension entitlements and WP39 tenant isolation heads

Revision ID: q5r6s7t8u9v0
Revises: j6k7l8m9n0o1, k7l8m9n0o1p2
Create Date: 2026-12-11 00:00:00.000000

RAI-WP48 prerequisite: merge parallel Alembic heads from RAI-WP08 and RAI-WP39.
"""

from typing import Sequence, Union

revision: str = "q5r6s7t8u9v0"
down_revision: Union[str, None] = ("j6k7l8m9n0o1", "k7l8m9n0o1p2")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
