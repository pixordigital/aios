"""br contatos: validated flag for phones (100% belong-to-business evidence)

Nullable boolean: True = phone proven to belong to the business (published on
its verified official site), False = checked and not proven, NULL = unknown
(legacy rows predate validation). Only True numbers may be listed as leads.

down_revision = mb4d5e6f7a8b9 (br whatsapp flags).
"""

revision = "mb5f6a7b8c9d0"
down_revision = "mb4d5e6f7a8b9"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return name in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if _has_table("br_contatos") and not _has_column("br_contatos", "validated"):
        op.add_column("br_contatos", sa.Column("validated", sa.Boolean, nullable=True))


def downgrade():
    if _has_column("br_contatos", "validated"):
        op.drop_column("br_contatos", "validated")
