"""ARVO absorbed models in `aios` schema: findings, finding_evidences, actions, financial_events, financial_ledger."""

revision = "q1r2s3t4u5v6"
down_revision = "p1q2r3s4t5u6"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def upgrade():
    if not _has_table("findings"):
        op.create_table(
            "findings",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), nullable=False, index=True),
            sa.Column("kind", sa.String(100), nullable=False, index=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="DETECTED"),
            sa.Column("severity", sa.String(20), nullable=False, server_default="MEDIUM"),
            sa.Column("title", sa.String(500), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("exposure_amount", sa.String(50), nullable=False, server_default="0"),
            sa.Column("currency", sa.String(3), nullable=False, server_default="BRL"),
            sa.Column("confidence", sa.String(20), nullable=False, server_default="MEDIUM"),
            sa.Column("evidence_pack", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("provenance", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("idempotency_key", sa.String(100), nullable=True, index=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Index("ix_findings_org_severity", "org_id", "severity"),
        )
    if not _has_table("finding_evidences"):
        op.create_table(
            "finding_evidences",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("kind", sa.String(50), nullable=False),
            sa.Column("content", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
    if not _has_table("actions"):
        op.create_table(
            "actions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), nullable=False, index=True),
            sa.Column("finding_id", sa.String(36), sa.ForeignKey("findings.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("title", sa.String(500), nullable=False),
            sa.Column("status", sa.String(30), nullable=False, server_default="PROPOSED"),
            sa.Column("approved_by", sa.String(36), nullable=True),
            sa.Column("executed_at", sa.DateTime(), nullable=True),
            sa.Column("verified_amount", sa.String(50), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
    if not _has_table("financial_events"):
        op.create_table(
            "financial_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), nullable=False, index=True),
            sa.Column("kind", sa.String(50), nullable=False),
            sa.Column("amount", sa.String(50), nullable=False, server_default="0"),
            sa.Column("currency", sa.String(3), nullable=False, server_default="BRL"),
            sa.Column("idempotency_key", sa.String(100), nullable=False, index=True),
            sa.Column("attribution_level", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("confidence", sa.String(20), nullable=True),
            sa.Column("provenance", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Index("ix_financial_events_org_idem", "org_id", "idempotency_key", unique=True),
        )
    if not _has_table("financial_ledger"):
        op.create_table(
            "financial_ledger",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), nullable=False, index=True),
            sa.Column("event_id", sa.String(36), sa.ForeignKey("financial_events.id", ondelete="SET NULL"), nullable=True),
            sa.Column("entry_type", sa.String(30), nullable=False),
            sa.Column("amount", sa.String(50), nullable=False, server_default="0"),
            sa.Column("currency", sa.String(3), nullable=False, server_default="BRL"),
            sa.Column("description", sa.String(500), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.Index("ix_financial_ledger_event_id", "event_id"),
            sa.Index("ix_financial_ledger_org_entry_type", "org_id", "entry_type"),
        )


def downgrade():
    op.drop_table("financial_ledger", checkfirst=True)
    op.drop_table("financial_events", checkfirst=True)
    op.drop_table("actions", checkfirst=True)
    op.drop_table("finding_evidences", checkfirst=True)
    op.drop_table("findings", checkfirst=True)
