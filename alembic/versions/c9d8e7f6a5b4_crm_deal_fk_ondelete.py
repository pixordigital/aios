"""crm_deals FKs: versions CASCADE, interactions SET NULL on deal delete.

Both were NO ACTION, so deleting any deal with history raised
IntegrityError on Postgres (dashboard delete 500'd live) and every
caller had to purge children by hand (purge_deal_children). The schema
now encodes the same outcome the purge implements: crm_deal_versions
are the deal's audit trail and go with it; crm_interactions are the
append-only timeline and survive, unlinked.

Postgres only (SQLite schema comes from the models, which carry the
same ondelete rules; dev/test DBs are unaffected). Inspector-guarded
so partially-migrated DBs re-run safely.

Revision ID: c9d8e7f6a5b4
Revises: e8f9a0b1c2d3
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c9d8e7f6a5b4"
down_revision: Union[str, None] = "e8f9a0b1c2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, constraint, column, ondelete)
FKS = [
    ("crm_deal_versions", "crm_deal_versions_deal_id_fkey", "deal_id", "CASCADE"),
    ("crm_interactions", "crm_interactions_deal_id_fkey", "deal_id", "SET NULL"),
]


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _constraint_exists(table: str, name: str) -> bool:
    insp = sa.inspect(op.get_bind())
    try:
        fks = insp.get_foreign_keys(table, schema="aios")
    except Exception:
        return False
    return any(fk["name"] == name for fk in fks)


def _alter(table: str, constraint: str, column: str, ondelete: str | None) -> None:
    if not _constraint_exists(table, constraint):
        return
    op.execute(f'ALTER TABLE aios."{table}" DROP CONSTRAINT "{constraint}"')
    suffix = f" ON DELETE {ondelete}" if ondelete else ""
    op.execute(
        f'ALTER TABLE aios."{table}" ADD CONSTRAINT "{constraint}" '
        f'FOREIGN KEY ({column}) REFERENCES aios.crm_deals(id){suffix}'
    )


def upgrade() -> None:
    if not _is_postgres():
        return
    for table, constraint, column, ondelete in FKS:
        _alter(table, constraint, column, ondelete)


def downgrade() -> None:
    if not _is_postgres():
        return
    for table, constraint, column, _ondelete in FKS:
        _alter(table, constraint, column, None)
