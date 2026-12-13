"""sales coach core: coach_reports + coach_drills (call analysis + objection drills)

All datetimes naive UTC. down_revision = mb1c2d3e4f5a (AIOS Meet head).
"""

revision = "mb2d3e4f5a6b7"
down_revision = "mb1c2d3e4f5a"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table("coach_reports"):
        op.create_table(
            "coach_reports",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("source_type", sa.String(20), nullable=False, server_default="text"),
            sa.Column("source_ref", sa.String(120), nullable=False, server_default=""),
            sa.Column("score", sa.Float, nullable=True),
            sa.Column("analysis", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_by", sa.String(36), nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
    if not _has_table("coach_drills"):
        op.create_table(
            "coach_drills",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("objection_type", sa.String(30), nullable=False, server_default="preco"),
            sa.Column("persona_name", sa.String(120), nullable=False, server_default=""),
            sa.Column("status", sa.String(20), nullable=False, server_default="active", index=True),
            sa.Column("messages", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("score", sa.Float, nullable=True),
            sa.Column("feedback", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_by", sa.String(36), nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )


def downgrade():
    if _has_table("coach_drills"):
        op.drop_table("coach_drills")
    if _has_table("coach_reports"):
        op.drop_table("coach_reports")
