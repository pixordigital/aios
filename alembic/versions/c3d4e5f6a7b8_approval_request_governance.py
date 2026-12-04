"""approval requests: canonical governance columns on pending_actions

Revision ID: c3d4e5f6a7b8
Revises: m1n2o3p4q5r6
Create Date: 2026-12-02

B4.1: the canonical approval contract grows mission/task/action context.
`pending_actions` becomes the approval_requests surface with requester, org,
mission, task, action type, operation, context, risk, action fingerprint,
requested permissions, budget impact, expiry, authority, decision and evidence.

All new columns are nullable so legacy rows and the agent in-memory flow keep
working; the canonical approval service stamps the full set when creating.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "m1n2o3p4q5r6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return any(c["name"] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade() -> None:
    if not _has_table("pending_actions"):
        return
    additions = (
        ("mission_id", sa.String(length=36), True),
        ("task_id", sa.String(length=36), True),
        ("action_type", sa.String(length=50), True),
        ("operation", sa.String(length=255), True),
        ("context", sa.JSON(), True),
        ("risk", sa.String(length=20), True),
        ("action_fingerprint", sa.String(length=64), True),
        ("requested_permissions", sa.JSON(), True),
        ("budget_impact", sa.Float(), True),
        ("expires_at", sa.DateTime(), True),
        ("authority", sa.String(length=64), True),
        ("decision", sa.String(length=20), True),
        ("evidence", sa.JSON(), True),
    )
    for name, col_type, nullable in additions:
        if _has_column("pending_actions", name):
            continue
        with op.batch_alter_table("pending_actions") as batch_op:
            batch_op.add_column(sa.Column(name, col_type, nullable=nullable))

    op.create_index(
        "ix_pending_actions_mission_id", "pending_actions", ["mission_id"], unique=False, if_not_exists=True
    )
    op.create_index(
        "ix_pending_actions_task_id", "pending_actions", ["task_id"], unique=False, if_not_exists=True
    )


def downgrade() -> None:
    if not _has_table("pending_actions"):
        return
    with op.batch_alter_table("pending_actions") as batch_op:
        for idx in ("ix_pending_actions_task_id", "ix_pending_actions_mission_id"):
            if any(i["name"] == idx for i in sa.inspect(op.get_bind()).get_indexes("pending_actions")):
                batch_op.drop_index(idx, table_name="pending_actions")
    removals = (
        ("mission_id", sa.String(length=36)),
        ("task_id", sa.String(length=36)),
        ("action_type", sa.String(length=50)),
        ("operation", sa.String(length=255)),
        ("context", sa.JSON()),
        ("risk", sa.String(length=20)),
        ("action_fingerprint", sa.String(length=64)),
        ("requested_permissions", sa.JSON()),
        ("budget_impact", sa.Float()),
        ("expires_at", sa.DateTime()),
        ("authority", sa.String(length=64)),
        ("decision", sa.String(length=20)),
        ("evidence", sa.JSON()),
    )
    for name, col_type in removals:
        if _has_column("pending_actions", name):
            with op.batch_alter_table("pending_actions") as batch_op:
                batch_op.drop_column(name)
    for idx in ("ix_pending_actions_task_id", "ix_pending_actions_mission_id"):
        if any(i["name"] == idx for i in sa.inspect(op.get_bind()).get_indexes("pending_actions")):
            op.drop_index(idx, table_name="pending_actions")
