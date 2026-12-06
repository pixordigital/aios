"""platform_settings: operator-tunable runtime knobs.

Revision ID: p1q2r3s4t5u6
Revises: c20f298909c0
Create Date: 2026-12-06

Worker concurrency and DB pool size are startup arguments. The dashboard needs
a durable place to store the operator's choice; the container entrypoint reads
it before app/worker boot. No live mutation is implied.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "p1q2r3s4t5u6"
down_revision: Union[str, None] = "c20f298909c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table("platform_settings"):
        return
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("value", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("updated_by", sa.String(length=36), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    if _has_table("platform_settings"):
        op.drop_table("platform_settings")
