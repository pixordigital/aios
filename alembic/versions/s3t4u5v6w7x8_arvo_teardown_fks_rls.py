"""ARVO teardown: recreate cloned-table FKs + org RLS on absorbed tables.

Additive/reversible-in-shape; does not drop `arvo` (prod teardown did).
Conditional checks keep re-runs + partially-migrated DBs safe.
Postgres only; SQLite/dev unaffected.

Revision ID: s3t4u5v6w7x8
Revises: r2s3t4u5v6w7
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "s3t4u5v6w7x8"
down_revision: Union[str, None] = "r2s3t4u5v6w7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORG_COND = "org_id = current_setting('app.current_org_id', true) OR current_setting('request.jwt.claim.role', true) = 'service_role'"
SERVICE = "current_setting('request.jwt.claim.role', true) = 'service_role'"
ORG = "current_setting('app.current_org_id', true)"

# (table, constraint, column, ref_table, ondelete)

# Tables cloned from arvo (empty at teardown); repo-clean reproducibility.
CLONED_TABLES_DDL = [
    'CREATE TABLE IF NOT EXISTS aios."accounts" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    name character varying(255) NOT NULL,\n    domain character varying(255),\n    industry character varying(100),\n    type character varying(50) NOT NULL,\n    owner_id character varying(36),\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."contacts" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    account_id character varying(36) NOT NULL,\n    name character varying(255) NOT NULL,\n    email character varying(255),\n    role character varying(50) NOT NULL,\n    phone character varying(50),\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."opportunities" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    account_id character varying(36) NOT NULL,\n    name character varying(255) NOT NULL,\n    stage character varying(50) NOT NULL,\n    amount character varying(50) NOT NULL,\n    currency character varying(3) NOT NULL,\n    close_date timestamp without time zone,\n    owner_id character varying(36),\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."raw_records" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    source character varying(50) NOT NULL,\n    source_id character varying(255),\n    payload json NOT NULL,\n    status character varying(20) NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."products" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    name character varying(255) NOT NULL,\n    sku character varying(100),\n    unit_price character varying(50) NOT NULL,\n    currency character varying(3) NOT NULL,\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."proposals" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    opportunity_id character varying(36),\n    account_id character varying(36),\n    status character varying(30) NOT NULL,\n    total_amount character varying(50) NOT NULL,\n    currency character varying(3) NOT NULL,\n    discount_pct character varying(10) NOT NULL,\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."proposal_items" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    proposal_id character varying(36) NOT NULL,\n    product_id character varying(36),\n    description character varying(500) NOT NULL,\n    quantity character varying(20) NOT NULL,\n    unit_price character varying(50) NOT NULL,\n    discount_pct character varying(10) NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."invoices" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    account_id character varying(36),\n    proposal_id character varying(36),\n    number character varying(50) NOT NULL,\n    status character varying(20) NOT NULL,\n    total_amount character varying(50) NOT NULL,\n    currency character varying(3) NOT NULL,\n    due_date timestamp without time zone,\n    extra_data json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."recommendations" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    finding_id character varying(36) NOT NULL,\n    title character varying(500) NOT NULL,\n    description text,\n    priority character varying(20) NOT NULL,\n    status character varying(30) NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."ai_decisions" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    kind character varying(50) NOT NULL,\n    input_ref character varying(100) NOT NULL,\n    output json NOT NULL,\n    model character varying(100) NOT NULL,\n    confidence character varying(20) NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."ai_extractions" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    source_type character varying(50) NOT NULL,\n    source_id character varying(36) NOT NULL,\n    model character varying(100) NOT NULL,\n    prompt_version character varying(50) NOT NULL,\n    tokens_in integer NOT NULL,\n    tokens_out integer NOT NULL,\n    cost_usd character varying(20) NOT NULL,\n    latency_ms integer NOT NULL,\n    status character varying(20) NOT NULL,\n    confidence character varying(20) NOT NULL,\n    output json NOT NULL,\n    provenance json NOT NULL,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
    'CREATE TABLE IF NOT EXISTS aios."deal_audit_jobs" (\n    id character varying(36) NOT NULL PRIMARY KEY,\n    opportunity_id character varying(36) NOT NULL,\n    idempotency_key character varying(128) NOT NULL,\n    status character varying(20) NOT NULL,\n    result json NOT NULL,\n    error text,\n    created_at timestamp without time zone NOT NULL,\n    updated_at timestamp without time zone NOT NULL,\n    org_id character varying(36) NOT NULL\n);',
]

INTEGRATION_OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS aios.integration_outbox (
    id character varying(36) NOT NULL PRIMARY KEY,
    peer character varying(20) NOT NULL,
    event_type character varying(64) NOT NULL,
    payload json NOT NULL,
    business_trace_id character varying(64),
    idempotency_key character varying(128) NOT NULL,
    status character varying(20) NOT NULL,
    attempts integer NOT NULL,
    last_error text,
    created_at timestamp without time zone NOT NULL,
    updated_at timestamp without time zone NOT NULL,
    sent_at timestamp without time zone
)
"""

FKS = [
    ("accounts", "accounts_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("accounts", "accounts_owner_id_fkey", "owner_id", "users", None),
    ("contacts", "contacts_account_id_fkey", "account_id", "accounts", "CASCADE"),
    ("contacts", "contacts_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("opportunities", "opportunities_account_id_fkey", "account_id", "accounts", "SET NULL"),
    ("opportunities", "opportunities_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("opportunities", "opportunities_owner_id_fkey", "owner_id", "users", None),
    ("products", "products_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("proposals", "proposals_account_id_fkey", "account_id", "accounts", "SET NULL"),
    ("proposals", "proposals_opportunity_id_fkey", "opportunity_id", "opportunities", "SET NULL"),
    ("proposals", "proposals_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("proposal_items", "proposal_items_product_id_fkey", "product_id", "products", "SET NULL"),
    ("proposal_items", "proposal_items_proposal_id_fkey", "proposal_id", "proposals", "CASCADE"),
    ("invoices", "invoices_account_id_fkey", "account_id", "accounts", "SET NULL"),
    ("invoices", "invoices_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("invoices", "invoices_proposal_id_fkey", "proposal_id", "proposals", "SET NULL"),
    ("raw_records", "raw_records_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("recommendations", "recommendations_finding_id_fkey", "finding_id", "findings", "CASCADE"),
    ("recommendations", "recommendations_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("ai_decisions", "ai_decisions_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("ai_extractions", "ai_extractions_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("deal_audit_jobs", "deal_audit_jobs_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("deal_audit_jobs", "deal_audit_jobs_opportunity_id_fkey", "opportunity_id", "opportunities", "CASCADE"),
    ("findings", "findings_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("actions", "actions_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("actions", "actions_finding_id_fkey", "finding_id", "findings", "CASCADE"),
    ("financial_events", "financial_events_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("financial_ledger", "financial_ledger_org_id_fkey", "org_id", "organizations", "CASCADE"),
    ("financial_ledger", "financial_ledger_event_id_fkey", "event_id", "financial_events", "SET NULL"),
]

ORG_TABLES = [
    "accounts", "actions", "contacts", "deal_audit_jobs", "ai_decisions",
    "financial_events", "ai_extractions", "findings", "financial_ledger",
    "invoices", "opportunities", "products", "proposals", "raw_records",
    "recommendations",
]


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _has_table(table: str) -> bool:
    insp = __import__("sqlalchemy").inspect(op.get_bind())
    return insp.has_table(table, schema="aios")


def _has_column(table: str, column: str) -> bool:
    insp = __import__("sqlalchemy").inspect(op.get_bind())
    try:
        cols = insp.get_columns(table, schema="aios")
    except Exception:
        return False
    return any(c["name"] == column for c in cols)


def _constraint_exists(table: str, name: str) -> bool:
    insp = __import__("sqlalchemy").inspect(op.get_bind())
    try:
        fks = insp.get_foreign_keys(table, schema="aios")
    except Exception:
        return False
    return any(fk.get("name") == name for fk in fks)


def upgrade():
    if not _is_postgres():
        return

    for ddl in CLONED_TABLES_DDL:
        op.execute(ddl)
    op.execute(INTEGRATION_OUTBOX_DDL)

    for table, name, column, ref_table, ondelete in FKS:
        if not (_has_table(table) and _has_column(table, column) and _has_table(ref_table)):
            continue
        if _constraint_exists(table, name):
            continue
        od = f" ON DELETE {ondelete}" if ondelete else ""
        op.execute(
            f'ALTER TABLE aios."{table}" ADD CONSTRAINT "{name}" '
            f'FOREIGN KEY ("{column}") REFERENCES aios."{ref_table}" (id){od}'
        )

    for table in ORG_TABLES:
        if not (_has_table(table) and _has_column(table, "org_id")):
            continue
        name = f"{table}_org_isolation"
        op.execute(f'ALTER TABLE aios."{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS "{name}" ON aios."{table}"')
        op.execute(
            f'CREATE POLICY "{name}" ON aios."{table}" '
            f"USING ({ORG_COND}) WITH CHECK ({ORG_COND})"
        )

    if _has_table("finding_evidences") and _has_column("finding_evidences", "finding_id") and _has_table("findings"):
        op.execute('ALTER TABLE aios."finding_evidences" ENABLE ROW LEVEL SECURITY')
        op.execute('DROP POLICY IF EXISTS "finding_evidences_org_isolation" ON aios."finding_evidences"')
        exists = (
            "EXISTS (SELECT 1 FROM aios.findings f "
            f"WHERE f.id = finding_evidences.finding_id AND f.org_id = {ORG})"
        )
        op.execute(
            'CREATE POLICY "finding_evidences_org_isolation" ON aios."finding_evidences" '
            f"USING ({SERVICE} OR {exists}) WITH CHECK ({SERVICE} OR {exists})"
        )

    if _has_table("proposal_items") and _has_column("proposal_items", "proposal_id") and _has_table("proposals"):
        op.execute('ALTER TABLE aios."proposal_items" ENABLE ROW LEVEL SECURITY')
        op.execute('DROP POLICY IF EXISTS "proposal_items_org_isolation" ON aios."proposal_items"')
        exists = (
            "EXISTS (SELECT 1 FROM aios.proposals p "
            f"WHERE p.id = proposal_items.proposal_id AND p.org_id = {ORG})"
        )
        op.execute(
            'CREATE POLICY "proposal_items_org_isolation" ON aios."proposal_items" '
            f"USING ({SERVICE} OR {exists}) WITH CHECK ({SERVICE} OR {exists})"
        )


def downgrade():
    if not _is_postgres():
        return
    for table, name, _column, _ref_table, _ondelete in FKS:
        if _has_table(table):
            op.execute(f'ALTER TABLE aios."{table}" DROP CONSTRAINT IF EXISTS "{name}"')
    for table in ORG_TABLES:
        if _has_table(table):
            op.execute(f'DROP POLICY IF EXISTS "{table}_org_isolation" ON aios."{table}"')
    if _has_table("finding_evidences"):
        op.execute('DROP POLICY IF EXISTS "finding_evidences_org_isolation" ON aios."finding_evidences"')
    if _has_table("proposal_items"):
        op.execute('DROP POLICY IF EXISTS "proposal_items_org_isolation" ON aios."proposal_items"')
