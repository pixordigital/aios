"""paperclip-apply: reports_to, execution policy, routine policies, skill versions

- agents.reports_to: per-agent escalation chain (NULL = root).
- shared_tasks.execution_policy / execution_state: runtime review stages.
- automation_triggers.concurrency_policy / catch_up_policy: routine firing.
- skill_versions: immutable publish snapshots for restore.

down_revision = mb5f6a7b8c9d0 (br phone validated).
"""

revision = "mb6a7b8c9d0e1"
down_revision = "mb5f6a7b8c9d0"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_column(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return name in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    if _has_table("agents") and not _has_column("agents", "reports_to"):
        # SQLite cannot ALTER TABLE with inline FK constraints. Use batch mode
        # so the column is added via copy-and-move on SQLite while still creating
        # the FK on Postgres.
        with op.batch_alter_table("agents") as batch_op:
            batch_op.add_column(
                sa.Column("reports_to", sa.String(36), nullable=True),
            )
        # FK added separately so batch mode handles SQLite (no-op for inline).
        if op.get_bind().dialect.name != "sqlite":
            op.create_foreign_key(
                "fk_agents_reports_to", "agents", "agents", ["reports_to"], ["id"]
            )
        op.create_index("ix_agents_reports_to", "agents", ["reports_to"])

    if _has_table("shared_tasks"):
        if not _has_column("shared_tasks", "execution_policy"):
            op.add_column("shared_tasks", sa.Column("execution_policy", sa.JSON, nullable=True))
        if not _has_column("shared_tasks", "execution_state"):
            op.add_column("shared_tasks", sa.Column("execution_state", sa.JSON, nullable=True))

    if _has_table("automation_triggers"):
        if not _has_column("automation_triggers", "concurrency_policy"):
            op.add_column(
                "automation_triggers",
                sa.Column("concurrency_policy", sa.String(30), nullable=True, server_default="skip_if_active"),
            )
        if not _has_column("automation_triggers", "catch_up_policy"):
            op.add_column(
                "automation_triggers",
                sa.Column("catch_up_policy", sa.String(30), nullable=True, server_default="skip_missed"),
            )

    if not _has_table("skill_versions"):
        op.create_table(
            "skill_versions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("skill_id", sa.String(36), sa.ForeignKey("skills.id"), nullable=False),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False),
            sa.Column("version", sa.Integer, nullable=False, server_default="1"),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text, nullable=False, server_default=""),
            sa.Column("content", sa.Text, nullable=False, server_default=""),
            sa.Column("skill_type", sa.String(50), nullable=False, server_default="tool_pattern"),
            sa.Column("input_schema", sa.JSON, nullable=True),
            sa.Column("tags", sa.JSON, nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="published"),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
            sa.Column("updated_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_skill_versions_skill_id", "skill_versions", ["skill_id"])
        op.create_index("ix_skill_versions_org_id", "skill_versions", ["org_id"])


def downgrade():
    if _has_table("skill_versions"):
        op.drop_table("skill_versions")
    if _has_table("automation_triggers"):
        for col in ("catch_up_policy", "concurrency_policy"):
            if _has_column("automation_triggers", col):
                op.drop_column("automation_triggers", col)
    if _has_table("shared_tasks"):
        for col in ("execution_state", "execution_policy"):
            if _has_column("shared_tasks", col):
                op.drop_column("shared_tasks", col)
    if _has_table("agents") and _has_column("agents", "reports_to"):
        op.drop_index("ix_agents_reports_to", table_name="agents")
        if op.get_bind().dialect.name != "sqlite":
            op.drop_constraint("fk_agents_reports_to", "agents", type_="foreignkey")
        with op.batch_alter_table("agents") as batch_op:
            batch_op.drop_column("reports_to")
