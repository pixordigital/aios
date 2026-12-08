"""pending_actions.requester: the column c3d4e5f6a7b8 promised but never added

Revision ID: r2s3t4u5v6w7
Revises: q1r2s3t4u5v6
Create Date: 2026-12-08

c3d4e5f6a7b8's docstring makes `requester` part of the canonical approval
contract and aios/db/models.py maps it, but its upgrade() omits the column —
every `SELECT PendingAction` (e.g. GET /dashboard/crm) dies with UndefinedColumn
on databases that ran the chain. c3d4 is already applied in prod, so the fix
must be a new revision on top of the current head.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "r2s3t4u5v6w7"
down_revision: Union[str, None] = "q1r2s3t4u5v6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade() -> None:
    if not _has_column("pending_actions", "requester"):
        with op.batch_alter_table("pending_actions") as batch_op:
            batch_op.add_column(sa.Column("requester", sa.String(length=36), nullable=True))
    op.create_index(
        "ix_pending_actions_requester", "pending_actions", ["requester"], unique=False, if_not_exists=True
    )


def downgrade() -> None:
    if not _has_table("pending_actions"):
        return
    op.drop_index("ix_pending_actions_requester", table_name="pending_actions", if_exists=True)
    if _has_column("pending_actions", "requester"):
        with op.batch_alter_table("pending_actions") as batch_op:
            batch_op.drop_column("requester")
