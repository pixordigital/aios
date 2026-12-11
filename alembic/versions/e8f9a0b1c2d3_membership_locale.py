"""organization_memberships: per-user server locale

Nullable on purpose: NULL inherits the org default_locale (extra_data),
then 'pt'. No backfill needed; existing rows keep current behavior.
"""

revision: str = "e8f9a0b1c2d3"
down_revision: str = "c7d8e9f0a1b2"

from alembic import op
import sqlalchemy as sa


def upgrade():
    with op.batch_alter_table("organization_memberships") as batch_op:
        batch_op.add_column(sa.Column("locale", sa.String(8), nullable=True))


def downgrade():
    with op.batch_alter_table("organization_memberships") as batch_op:
        batch_op.drop_column("locale")
