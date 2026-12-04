"""EventRules: tenant-scoped revenue event rules (Batch 5.2).

Trigger = dotted event_type, condition = JSON guard, department, template,
priority, dedupe_window_seconds, policy (dispatch|ignore). Fail-closed consumer
side: policy `ignore` suppresses dispatch for the (org, event).
"""

revision = "e5f7a8b9c0d1"
down_revision = "e5f6a7b8c9d0"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table("event_rules"):
        op.create_table(
            "event_rules",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("event_type", sa.String(120), nullable=False, index=True),
            sa.Column("department", sa.String(120), nullable=True),
            sa.Column("policy", sa.String(20), nullable=False, server_default="dispatch"),
            sa.Column("condition", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("priority", sa.Integer, nullable=False, server_default="0"),
            sa.Column("dedupe_window_seconds", sa.Integer, nullable=True),
            sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )


def downgrade():
    if _has_table("event_rules"):
        op.drop_table("event_rules")
