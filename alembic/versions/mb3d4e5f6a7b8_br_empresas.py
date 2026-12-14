"""br empresas: Receita CNPJ base (br_empresas/pessoas/contatos/suppression/import_runs)

All datetimes naive UTC. down_revision = mb2d3e4f5a6b7 (sales coach head).
PG-only: partial index, aios.br_norm_hash, suppression triggers, servable view.
SQLite upgrade: tables + indexes only.
"""

revision = "mb3d4e5f6a7b8"
down_revision = "mb2d3e4f5a6b7"

from alembic import op
import sqlalchemy as sa


def _has_table(name: str) -> bool:
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_index(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _is_pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"))


def upgrade():
    if not _has_table("br_empresas"):
        op.create_table(
            "br_empresas",
            sa.Column("cnpj_raiz", sa.String(8), primary_key=True),
            sa.Column("razao_social", sa.String(255), nullable=False, server_default=""),
            sa.Column("nome_fantasia", sa.String(255), nullable=False, server_default=""),
            sa.Column("natureza_juridica", sa.String(10), nullable=True),
            sa.Column("porte", sa.String(30), nullable=False, server_default=""),
            sa.Column("capital_social_cents", sa.BigInteger, nullable=False, server_default="0"),
            sa.Column("cnae_principal", sa.String(9), nullable=False, server_default="", index=True),
            sa.Column("cnaes_secundarios", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("situacao_codigo", sa.String(2), nullable=False, server_default=""),
            sa.Column("situacao", sa.String(60), nullable=False, server_default=""),
            sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("uf", sa.String(2), nullable=False, server_default=""),
            sa.Column("municipio", sa.String(120), nullable=False, server_default=""),
            sa.Column("email_receita", sa.String(255), nullable=True),
            sa.Column("telefone_receita", sa.String(40), nullable=True),
            sa.Column("website", sa.String(500), nullable=False, server_default=""),
            sa.Column("last_crawled_at", sa.DateTime, nullable=True),
            sa.Column("next_refresh_at", sa.DateTime, nullable=True, index=True),
            sa.Column("claimed_at", sa.DateTime, nullable=True),
            sa.Column("claimed_by", sa.String(64), nullable=False, server_default=""),
            sa.Column("crawl_attempts", sa.Integer, nullable=False, server_default="0"),
            sa.Column("demand_count", sa.Integer, nullable=False, server_default="0"),
            _ts("created_at"), _ts("updated_at"),
        )
    if not _has_index("br_empresas", "ix_br_empresas_uf_municipio"):
        op.create_index("ix_br_empresas_uf_municipio", "br_empresas", ["uf", "municipio"])

    if not _has_table("br_empresa_pessoas"):
        op.create_table(
            "br_empresa_pessoas",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("cnpj_raiz", sa.String(8), sa.ForeignKey("br_empresas.cnpj_raiz", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("nome", sa.String(255), nullable=False, server_default=""),
            sa.Column("nome_norm", sa.String(255), nullable=False, server_default="", index=True),
            sa.Column("qualificacao", sa.String(120), nullable=False, server_default=""),
            sa.Column("qualificacao_codigo", sa.String(10), nullable=False, server_default=""),
            sa.Column("tipo_pessoa", sa.String(20), nullable=False, server_default=""),
            sa.Column("is_admin", sa.Boolean, nullable=False, server_default=sa.false()),
            sa.Column("data_entrada", sa.Date, nullable=True),
            _ts("created_at"), _ts("updated_at"),
            sa.UniqueConstraint("cnpj_raiz", "nome_norm", "qualificacao", name="uq_br_empresa_pessoa"),
        )

    if not _has_table("br_contatos"):
        op.create_table(
            "br_contatos",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("cnpj_raiz", sa.String(8), sa.ForeignKey("br_empresas.cnpj_raiz", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("pessoa_id", sa.String(36), sa.ForeignKey("br_empresa_pessoas.id", ondelete="SET NULL"), nullable=True),
            sa.Column("tipo", sa.String(20), nullable=False, server_default="", index=True),
            sa.Column("valor", sa.String(255), nullable=False, server_default=""),
            sa.Column("person_name", sa.String(255), nullable=True),
            sa.Column("person_role", sa.String(255), nullable=True),
            sa.Column("domain", sa.String(255), nullable=True),
            sa.Column("source", sa.String(30), nullable=False, server_default=""),
            sa.Column("source_url", sa.String(1000), nullable=True),
            sa.Column("confidence", sa.String(30), nullable=False, server_default=""),
            sa.Column("pattern", sa.String(60), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="active", index=True),
            sa.Column("first_seen_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("last_seen_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("archived_at", sa.DateTime, nullable=True),
            _ts("created_at"), _ts("updated_at"),
            sa.UniqueConstraint("cnpj_raiz", "tipo", "valor", name="uq_br_contato"),
        )

    if not _has_table("br_suppression"):
        op.create_table(
            "br_suppression",
            sa.Column("tipo", sa.String(20), primary_key=True),
            sa.Column("valor_hash", sa.String(64), primary_key=True),
            sa.Column("motivo", sa.String(60), nullable=False, server_default="opt_out"),
            sa.Column("source", sa.String(30), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )

    if not _has_table("br_import_runs"):
        op.create_table(
            "br_import_runs",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("started_at", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"), index=True),
            sa.Column("finished_at", sa.DateTime, nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="running", index=True),
            sa.Column("fonte", sa.String(40), nullable=False, server_default="receita_cnpj"),
            sa.Column("referencia", sa.String(10), nullable=False, server_default=""),
            sa.Column("counters", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("erro", sa.Text, nullable=True),
        )

    if _is_pg():
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_br_empresas_next_refresh "
            "ON aios.br_empresas (next_refresh_at) WHERE next_refresh_at IS NOT NULL"
        )
        op.execute("CREATE SCHEMA IF NOT EXISTS extensions")
        op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA extensions")
        op.execute(
            """
            CREATE OR REPLACE FUNCTION aios.br_norm_hash(tipo text, valor text)
            RETURNS text LANGUAGE sql IMMUTABLE AS $fn$
              SELECT encode(extensions.digest(
                convert_to(
                  CASE
                    WHEN lower(btrim(coalesce(tipo, ''))) = 'email'
                      THEN lower(btrim(coalesce(valor, '')))
                    WHEN lower(btrim(coalesce(tipo, ''))) IN ('phone', 'whatsapp') THEN
                      CASE WHEN length(regexp_replace(coalesce(valor, ''), '[^0-9]', '', 'g')) IN (10, 11)
                           THEN '55' || regexp_replace(coalesce(valor, ''), '[^0-9]', '', 'g')
                           ELSE regexp_replace(coalesce(valor, ''), '[^0-9]', '', 'g') END
                    ELSE btrim(coalesce(valor, ''))
                  END, 'UTF8'), 'sha256'), 'hex')
            $fn$
            """
        )
        op.execute(
            """
            CREATE OR REPLACE FUNCTION aios.br_contato_suppress_fn() RETURNS trigger
            LANGUAGE plpgsql AS $fn$
            BEGIN
              IF EXISTS (
                SELECT 1 FROM aios.br_suppression s
                WHERE s.valor_hash = aios.br_norm_hash(NEW.tipo, NEW.valor)
                  AND (s.tipo = NEW.tipo
                       OR (s.tipo IN ('phone', 'whatsapp') AND NEW.tipo IN ('phone', 'whatsapp')))
              ) THEN
                NEW.status := 'suppressed';
              END IF;
              RETURN NEW;
            END
            $fn$
            """
        )
        op.execute("DROP TRIGGER IF EXISTS trg_br_contato_suppress ON aios.br_contatos")
        op.execute(
            "CREATE TRIGGER trg_br_contato_suppress BEFORE INSERT OR UPDATE OF tipo, valor, status "
            "ON aios.br_contatos FOR EACH ROW EXECUTE FUNCTION aios.br_contato_suppress_fn()"
        )
        op.execute(
            """
            CREATE OR REPLACE FUNCTION aios.br_suppression_sweep_fn() RETURNS trigger
            LANGUAGE plpgsql AS $fn$
            BEGIN
              UPDATE aios.br_contatos c SET status = 'suppressed'
              WHERE c.status <> 'suppressed'
                AND aios.br_norm_hash(c.tipo, c.valor) = NEW.valor_hash
                AND (NEW.tipo = c.tipo
                     OR (NEW.tipo IN ('phone', 'whatsapp') AND c.tipo IN ('phone', 'whatsapp')));
              IF NEW.tipo = 'email' THEN
                UPDATE aios.crm_contacts
                SET contact_allowed = false,
                    opt_out_at = COALESCE(opt_out_at, clock_timestamp()::timestamp)
                WHERE email <> '' AND aios.br_norm_hash('email', email) = NEW.valor_hash;
              ELSIF NEW.tipo IN ('phone', 'whatsapp') THEN
                UPDATE aios.crm_contacts
                SET contact_allowed = false,
                    opt_out_at = COALESCE(opt_out_at, clock_timestamp()::timestamp)
                WHERE phone <> '' AND aios.br_norm_hash('phone', phone) = NEW.valor_hash;
              END IF;
              RETURN NEW;
            END
            $fn$
            """
        )
        op.execute("DROP TRIGGER IF EXISTS trg_br_suppression_sweep ON aios.br_suppression")
        op.execute(
            "CREATE TRIGGER trg_br_suppression_sweep AFTER INSERT ON aios.br_suppression "
            "FOR EACH ROW EXECUTE FUNCTION aios.br_suppression_sweep_fn()"
        )
        op.execute(
            """
            CREATE OR REPLACE VIEW aios.br_contatos_servable AS
            SELECT c.* FROM aios.br_contatos c
            WHERE c.status = 'active' AND c.confidence <> 'catchall'
              AND NOT EXISTS (
                SELECT 1 FROM aios.br_suppression s
                WHERE s.valor_hash = aios.br_norm_hash(c.tipo, c.valor)
                  AND (s.tipo = c.tipo
                       OR (s.tipo IN ('phone', 'whatsapp') AND c.tipo IN ('phone', 'whatsapp')))
              )
            """
        )


def downgrade():
    if _is_pg():
        op.execute("DROP VIEW IF EXISTS aios.br_contatos_servable")
        op.execute("DROP TRIGGER IF EXISTS trg_br_contato_suppress ON aios.br_contatos")
        op.execute("DROP TRIGGER IF EXISTS trg_br_suppression_sweep ON aios.br_suppression")
        op.execute("DROP FUNCTION IF EXISTS aios.br_contato_suppress_fn()")
        op.execute("DROP FUNCTION IF EXISTS aios.br_suppression_sweep_fn()")
        op.execute("DROP FUNCTION IF EXISTS aios.br_norm_hash(text, text)")
        op.execute("DROP INDEX IF EXISTS aios.ix_br_empresas_next_refresh")
    if _has_table("br_import_runs"):
        op.drop_table("br_import_runs")
    if _has_table("br_suppression"):
        op.drop_table("br_suppression")
    if _has_table("br_contatos"):
        op.drop_table("br_contatos")
    if _has_table("br_empresa_pessoas"):
        op.drop_table("br_empresa_pessoas")
    if _has_table("br_empresas"):
        op.drop_table("br_empresas")
