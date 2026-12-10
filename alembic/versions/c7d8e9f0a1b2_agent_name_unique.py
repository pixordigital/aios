"""agents: unique (org_id, name)

App layer already rejects duplicate agent names per org (dashboard 422,
API 409, preset-install allocates from the org's taken names). This is the
DB backstop so no creation path can slip a second same-named agent in.
Prod verified dup-free before this migration (37 rows / 37 distinct pairs);
on an env that does have duplicates the CREATE UNIQUE INDEX fails loudly
at boot instead of silently renaming rows.
"""

revision = "c7d8e9f0a1b2"
# Merge revision: joins the owner_notifications/folder_index branch (via its
# merge b1c2d3e4f5a6) and the agent-packs-drop branch (a9b8c7d6e5f4) so the
# chain keeps a single head; the constraint itself is branch-independent.
down_revision = ("a9b8c7d6e5f4", "b1c2d3e4f5a6")

from alembic import op
import sqlalchemy as sa

CONSTRAINT = "uq_agents_org_name"


def _has_constraint() -> bool:
    insp = sa.inspect(op.get_bind())
    if CONSTRAINT in {c.get("name") for c in insp.get_unique_constraints("agents")}:
        return True
    return any(CONSTRAINT == ix.get("name") for ix in insp.get_indexes("agents"))


def upgrade():
    if not _has_constraint():
        # batch_alter_table: required on SQLite (no ALTER constraints there),
        # direct ALTER on Postgres.
        with op.batch_alter_table("agents") as batch_op:
            batch_op.create_unique_constraint(CONSTRAINT, ["org_id", "name"])


def downgrade():
    if _has_constraint():
        with op.batch_alter_table("agents") as batch_op:
            batch_op.drop_constraint(CONSTRAINT, type_="unique")
