"""drop agent packs: remove agent_packs, agent_pack_versions, agent_pack_activations

Revision ID: a9b8c7d6e5f4
Revises: s3t4u5v6w7x8
Create Date: 2026-12-10

The Agent Pack system (dashboard menu removed in 1e7a203) had zero rows in
every organization; the backend API/core/CLI are deleted with this change.
Tables are empty in prod, so the drop is lossless. Downgrade recreates the
schema from b2c3d4e5f6a7 for completeness.
"""

from alembic import op
import sqlalchemy as sa

revision = "a9b8c7d6e5f4"
down_revision = "s3t4u5v6w7x8"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    for t in ("agent_pack_activations", "agent_pack_versions", "agent_packs"):
        if _has_table(t):
            op.drop_table(t)


def downgrade():
    if not _has_table("agent_packs"):
        op.create_table(
            "agent_packs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("pack_key", sa.String(128), nullable=False, index=True),
            sa.Column("name", sa.String(255), nullable=False, server_default=""),
            sa.Column("description", sa.Text, nullable=False, server_default=""),
            sa.Column("agent_type", sa.String(64), nullable=False, server_default=""),
            sa.Column("active_version_id", sa.String(36), nullable=True, index=True),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
            sa.UniqueConstraint("org_id", "pack_key", name="uq_agent_packs_org_pack_key"),
        )

    if not _has_table("agent_pack_versions"):
        op.create_table(
            "agent_pack_versions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("pack_id", sa.String(36), sa.ForeignKey("agent_packs.id"), nullable=False, index=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("version_semver", sa.String(32), nullable=False),
            sa.Column("version_num", sa.Integer, nullable=False, server_default="1"),
            sa.Column("manifest_json", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("checksum_sha256", sa.String(64), nullable=False, server_default="", index=True),
            sa.Column("fingerprint_sha256", sa.String(64), nullable=False, server_default="", index=True),
            sa.Column("capability_loss_json", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("provenance_json", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
            sa.UniqueConstraint("pack_id", "version_semver", name="uq_agent_pack_versions_pack_semver"),
        )

    if not _has_table("agent_pack_activations"):
        op.create_table(
            "agent_pack_activations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("pack_id", sa.String(36), sa.ForeignKey("agent_packs.id"), nullable=False, index=True),
            sa.Column("version_id", sa.String(36), sa.ForeignKey("agent_pack_versions.id"), nullable=False, index=True),
            sa.Column("from_version_id", sa.String(36), sa.ForeignKey("agent_pack_versions.id"), nullable=True),
            sa.Column("to_version_id", sa.String(36), sa.ForeignKey("agent_pack_versions.id"), nullable=True),
            sa.Column("approval_action_id", sa.String(36), nullable=True, index=True),
            sa.Column("action_type", sa.String(30), nullable=False, server_default="activate"),
            sa.Column("status", sa.String(30), nullable=False, server_default="requested", index=True),
            sa.Column("requested_by", sa.String(36), nullable=True),
            sa.Column("decided_by", sa.String(36), nullable=True),
            sa.Column("requested_at", sa.DateTime, nullable=False),
            sa.Column("decided_at", sa.DateTime, nullable=True),
            sa.Column("applied_at", sa.DateTime, nullable=True),
            sa.Column("error", sa.Text, nullable=False, server_default=""),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
        )
