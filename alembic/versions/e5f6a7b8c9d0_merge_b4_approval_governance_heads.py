"""merge B4 approval governance head with B6 mission task stage contract

Revision ID: e5f6a7b8c9d0
Revises: b6m9n2p4q7r8, c3d4e5f6a7b8
Create Date: 2026-12-02

Both Batch 4.1 (approval governance) and Batch 6 (mission task stage contract)
branched from the same parent revision (m1n2o3p4q5r6), so the tree carried two
heads. Merge restores the single-head invariant the deployment expects.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, Sequence[str], None] = ("b6m9n2p4q7r8", "c3d4e5f6a7b8")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema (no schema change; merge only)."""
    pass


def downgrade() -> None:
    """Downgrade schema (no schema change; merge only)."""
    pass
