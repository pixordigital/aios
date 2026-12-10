"""Skill import from video CEvIs9y1uog .md drafts (id-preserving, agents archived).

Revision ID: c20f298909c0
Revises: e5f7a8b9c0d1
Create Date: 2026-12-04

Why: value-preservation proof showed all 37 .md drafts match their agent
records (name/type/model equal; "Expertise / procedure" body == system_prompt
verbatim). Video "Don't Build Agents, Build Skills Instead" (Barry Zhang &
Mahesh Murag): domain expertise ships as skill folders, not per-domain agent
scaffolding.

- skills.agent_id becomes nullable (skill rows may exist without owner).
- One skill row per agent, id-preserving: skill.id = agent.id.
  name/skill_type from the agent; content = system_prompt.
- Draft agents archived (expertise moved into the skill rows).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c20f298909c0"
down_revision: Union[str, None] = "e5f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    if _has_table("skills") and op.get_bind().dialect.name == "postgresql":
        # skills.agent_id was NOT NULL; imported skill rows have no owner.
        op.alter_column(
            "skills",
            "agent_id",
            existing_type=sa.String(length=36),
            nullable=True,
        )
    if not (_has_table("skills") and _has_table("agents")):
        return
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        sa.text(
            "INSERT INTO skills (id, agent_id, name, description, skill_type, "
            "content, input_schema, tags, usage_count, success_rate, status, "
            "org_id, created_at, updated_at) "
            "SELECT a.id, NULL, a.name, '', a.agent_type, a.system_prompt, "
            "'{}', '[]', 0, 1.0, 'draft', a.org_id, now(), now() "
            "FROM agents a "
            "WHERE NOT EXISTS (SELECT 1 FROM skills s WHERE s.id = a.id)"
        )
    )
    # Draft agents are superseded by their skill rows (id-preserving).
    op.execute(sa.text("UPDATE agents SET status = 'archived' WHERE status = 'draft'"))


def downgrade() -> None:
    if not (_has_table("skills") and _has_table("agents")):
        return
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        sa.text("UPDATE agents SET status = 'draft' WHERE status = 'archived' AND id IN (SELECT id FROM skills)")
    )
    op.execute(sa.text("DELETE FROM skills WHERE id IN (SELECT id FROM agents)"))
