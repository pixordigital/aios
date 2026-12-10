"""org_goals objective hierarchy: parent_id, metric_key, period, owner_department_id + backfill stable keys.

Revision ID: m1n2o3p4q5r6
Revises: k8l9m0n1o2p3
Create Date: 2026-12-02
"""
from alembic import op
import sqlalchemy as sa

revision = "m1n2o3p4q5r6"
down_revision = "k8l9m0n1o2p3"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _inspector().has_table(name)


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return any(c["name"] == column for c in _inspector().get_columns(table))


def _has_index(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return any(i["name"] == name for i in _inspector().get_indexes(table))


def upgrade():
    if not _has_table("org_goals"):
        return
    if not _has_column("org_goals", "parent_id"):
        op.add_column("org_goals", sa.Column("parent_id", sa.String(36), nullable=True))
        if op.get_bind().dialect.name == "postgresql":
            op.create_foreign_key("fk_org_goals_parent_id", "org_goals", "org_goals", ["parent_id"], ["id"])
    if not _has_index("org_goals", "ix_org_goals_parent_id"):
        op.create_index("ix_org_goals_parent_id", "org_goals", ["parent_id"], unique=False)
    if not _has_column("org_goals", "metric_key"):
        op.add_column("org_goals", sa.Column("metric_key", sa.String(120), nullable=True))
    if not _has_index("org_goals", "ix_org_goals_metric_key"):
        op.create_index("ix_org_goals_metric_key", "org_goals", ["metric_key"], unique=False)
    if not _has_column("org_goals", "period"):
        op.add_column("org_goals", sa.Column("period", sa.String(40), nullable=True))
    if not _has_column("org_goals", "owner_department_id"):
        op.add_column("org_goals", sa.Column("owner_department_id", sa.String(36), nullable=True))
        if op.get_bind().dialect.name == "postgresql":
            op.create_foreign_key(
            "fk_org_goals_owner_department_id",
            "org_goals",
            "departments",
            ["owner_department_id"],
            ["id"],
        )
    # Backfill stable keys: use metric_name if present, else slugify title + id prefix
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT id, metric_name, title FROM org_goals WHERE metric_key IS NULL"))
    for r in rows:
        gid, metric_name, title = r[0], r[1], r[2]
        if metric_name and str(metric_name).strip():
            key = str(metric_name).strip().lower().replace(" ", "_")[:120]
        else:
            base = (title or "goal").strip().lower().replace(" ", "_")
            # keep alnum/_ only
            base = "".join(ch for ch in base if ch.isalnum() or ch == "_")[:80] or "goal"
            key = f"{base}_{str(gid)[:8]}"
        conn.execute(sa.text("UPDATE org_goals SET metric_key = :k WHERE id = :id"), {"k": key, "id": gid})


def downgrade():
    if not _has_table("org_goals"):
        return
    if _has_column("org_goals", "owner_department_id"):
        try:
            op.drop_constraint("fk_org_goals_owner_department_id", "org_goals", type_="foreignkey")
        except Exception:
            pass
        op.drop_column("org_goals", "owner_department_id")
    if _has_column("org_goals", "period"):
        op.drop_column("org_goals", "period")
    if _has_index("org_goals", "ix_org_goals_metric_key"):
        op.drop_index("ix_org_goals_metric_key", table_name="org_goals")
    if _has_column("org_goals", "metric_key"):
        op.drop_column("org_goals", "metric_key")
    if _has_index("org_goals", "ix_org_goals_parent_id"):
        op.drop_index("ix_org_goals_parent_id", table_name="org_goals")
    if _has_column("org_goals", "parent_id"):
        try:
            op.drop_constraint("fk_org_goals_parent_id", "org_goals", type_="foreignkey")
        except Exception:
            pass
        op.drop_column("org_goals", "parent_id")
