"""mission task stage contract binding

Revision ID: b6m9n2p4q7r8
Revises: m1n2o3p4q5r6
Create Date: 2026-12-02

Adds the ICM stage contract reference (stage id + manifest fingerprint) to
mission task rows so mission stages can point at ICM-X stage contracts and
checkpoints can tie back to mission tasks.
"""

from alembic import op
import sqlalchemy as sa


revision = "b6m9n2p4q7r8"
down_revision = "m1n2o3p4q5r6"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(table):
        return False
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    if _has_column("mission_tasks", "stage_contract"):
        return
    op.add_column("mission_tasks", sa.Column("stage_contract", sa.String(length=128), nullable=True))
    op.add_column("mission_tasks", sa.Column("stage_fingerprint", sa.String(length=64), nullable=True))


def downgrade() -> None:
    if not _has_column("mission_tasks", "stage_contract"):
        return
    op.drop_column("mission_tasks", "stage_contract")
    if _has_column("mission_tasks", "stage_fingerprint"):
        op.drop_column("mission_tasks", "stage_fingerprint")
