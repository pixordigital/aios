"""br contatos: whatsapp / whatsapp_business flags (Evolution verification)

Nullable booleans on aios.br_contatos: whatsapp (True=active on WhatsApp,
False=checked not found, NULL=unknown), whatsapp_business (True=Business
account per Evolution whatsappNumbers, False=personal, NULL=unknown).

down_revision = mb3d4e5f6a7b8 (br empresas base).
"""

revision = "mb4d5e6f7a8b9"
down_revision = "mb3d4e5f6a7b8"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return name in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if _has_table("br_contatos") and not _has_column("br_contatos", "whatsapp"):
        op.add_column("br_contatos", sa.Column("whatsapp", sa.Boolean, nullable=True))
    if _has_table("br_contatos") and not _has_column("br_contatos", "whatsapp_business"):
        op.add_column("br_contatos", sa.Column("whatsapp_business", sa.Boolean, nullable=True))


def downgrade():
    if _has_column("br_contatos", "whatsapp_business"):
        op.drop_column("br_contatos", "whatsapp_business")
    if _has_column("br_contatos", "whatsapp"):
        op.drop_column("br_contatos", "whatsapp")
