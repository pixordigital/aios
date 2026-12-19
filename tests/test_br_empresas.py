"""BR empresas (Receita CNPJ base): canonical, suppression, crawl queue, import."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError

from aios.core import br_empresas as br
from aios.core.br_empresas import BrContato, BrEmpresa, BrSuppression

# SQLite leaves FK enforcement OFF by default, which hid a PG-only flush-order
# bug (contatos inserted before their parent empresas). Enforce FKs in tests.
from sqlalchemy import event as _sa_event

from aios.db.engine import engine as _engine


def _fk_on(dbapi_conn, _rec):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


@pytest.fixture(autouse=True)
def _fk_enforced():
    _sa_event.listen(_engine.sync_engine, "connect", _fk_on)
    yield
    _sa_event.remove(_engine.sync_engine, "connect", _fk_on)

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"
NOW = datetime(2026, 1, 15, 12, 0, 0)


async def _empresa(db, raiz="12345678", **kw):
    e = BrEmpresa(cnpj_raiz=raiz, **kw)
    db.add(e)
    await db.commit()
    await db.refresh(e)
    return e


async def _contato(db, raiz="12345678", tipo="email", valor="a@x.com", **kw):
    c = BrContato(cnpj_raiz=raiz, tipo=tipo, valor=br.canonical_contact(tipo, valor), **kw)
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


def test_canonical_and_hash():
    assert br.canonical_contact("email", "  Foo@Bar.COM ") == "foo@bar.com"
    assert br.canonical_contact("phone", "(11) 98765-4321") == "5511987654321"
    assert br.canonical_contact("phone", "+55 11 98765-4321") == "5511987654321"
    assert br.canonical_contact("whatsapp", "11987654321") == "5511987654321"
    assert br.canonical_contact("phone", "11 3456-7890") == "551134567890"
    assert br.suppression_hash("email", "Foo@Bar.com") == br.suppression_hash("email", " foo@bar.com ")
    assert br.suppression_hash("phone", "(11) 98765-4321") == br.suppression_hash("whatsapp", "5511987654321")
    assert br.suppression_hash("email", "a@b.com") != br.suppression_hash("phone", "5511987654321")


async def test_tables_exist(test_session):
    conn = await test_session.connection()
    names = await conn.run_sync(lambda c: set(sa.inspect(c).get_table_names()))
    assert {"br_empresas", "br_empresa_pessoas", "br_contatos", "br_suppression", "br_import_runs"} <= names


async def test_dup_contato_unique(test_session):
    await _empresa(test_session)
    await _contato(test_session, valor="a@x.com")
    test_session.add(BrContato(cnpj_raiz="12345678", tipo="email", valor="a@x.com"))
    with pytest.raises(IntegrityError):
        await test_session.commit()
    await test_session.rollback()


async def test_suppress_idempotent_sweeps_crm_and_cross_phone(test_session, test_org):
    from aios.core.crm_intelligence import Contact

    await _empresa(test_session)
    email_c = await _contato(test_session, tipo="email", valor="foo@x.com")
    wa_c = await _contato(test_session, tipo="whatsapp", valor="(11) 98765-4321")
    crm = Contact(
        org_id=test_org.id, name="Foo", email="Foo@X.com", phone="(11) 98765-4321", contact_allowed=True
    )
    test_session.add(crm)
    await test_session.commit()
    await test_session.refresh(crm)

    assert await br.suppress(test_session, "email", " FOO@x.com ", "opt_out", "test") is True
    assert await br.suppress(test_session, "email", "foo@x.com", "opt_out", "test") is False
    await test_session.refresh(email_c)
    await test_session.refresh(crm)
    assert email_c.status == "suppressed"
    assert crm.contact_allowed is False
    assert crm.opt_out_at is not None

    # phone suppression cross-matches whatsapp contato
    assert await br.suppress(test_session, "phone", "11987654321", "opt_out", "test") is True
    await test_session.refresh(wa_c)
    assert wa_c.status == "suppressed"

    # sweep keeps earliest opt_out_at (COALESCE) and re-blocks allowed contacts
    old = datetime(2020, 1, 1)
    crm.contact_allowed = True
    crm.opt_out_at = old
    await test_session.commit()
    updated = await br.sweep_crm_suppression(test_session)
    await test_session.refresh(crm)
    assert updated >= 1
    assert crm.contact_allowed is False
    assert crm.opt_out_at == old
    assert (await test_session.execute(sa.select(sa.func.count()).select_from(BrSuppression))).scalar_one() == 2


async def test_servable_excludes_suppressed_catchall_and_org_domain(test_session, test_org):
    from aios.core.lia import SuppressionEntry

    await _empresa(test_session)
    await _contato(test_session, tipo="email", valor="ok@x.com", confidence="public_found")
    await _contato(test_session, tipo="phone", valor="11987654321", confidence="inferred_verified")
    await _contato(test_session, tipo="email", valor="wild@x.com", confidence="catchall")
    await _contato(test_session, tipo="email", valor="gone@x.com", confidence="public_found")
    await _contato(test_session, tipo="email", valor="b@blocked.com", confidence="public_found")  # domain only in email part
    await br.suppress(test_session, "email", "gone@x.com", "opt_out", "test")
    test_session.add(SuppressionEntry(org_id=test_org.id, kind="domain", value="blocked.com"))
    await test_session.commit()

    all_rows = await br.servable_contacts(test_session, "12345678")
    valores = {c.valor for c in all_rows}
    assert "ok@x.com" in valores and "5511987654321" in valores
    assert "wild@x.com" not in valores  # catchall
    assert "gone@x.com" not in valores  # globally suppressed

    org_rows = await br.servable_contacts(test_session, "12345678", org_id=test_org.id)
    org_valores = {c.valor for c in org_rows}
    assert "b@blocked.com" not in org_valores
    assert "ok@x.com" in org_valores

    phone_rows = await br.servable_contacts(test_session, tipo="phone")
    assert [c.tipo for c in phone_rows] == ["phone"]


async def test_claim_ordering_lease_and_parked(test_session):
    base = datetime.now(timezone.utc).replace(tzinfo=None)
    past = base - timedelta(days=1)
    await _empresa(test_session, "11111111", demand_count=5, next_refresh_at=past)
    await _empresa(test_session, "22222222", demand_count=10, next_refresh_at=base - timedelta(hours=2))
    await _empresa(test_session, "33333333", demand_count=10, next_refresh_at=base - timedelta(days=5))
    await _empresa(test_session, "44444444", demand_count=99, next_refresh_at=None)  # parked
    await _empresa(test_session, "55555555", demand_count=99, next_refresh_at=base + timedelta(days=1))

    claimed = await br.claim_due_empresas(test_session, "w1", limit=2)
    assert claimed == ["33333333", "22222222"]  # demand DESC, next_refresh ASC
    e = await test_session.get(BrEmpresa, "22222222")
    assert e.claimed_by == "w1" and e.claimed_at is not None
    assert e.next_refresh_at > base  # leased ~15min

    rest = await br.claim_due_empresas(test_session, "w2", limit=10)
    assert rest == ["11111111"]  # parked + future + leased excluded


async def test_record_crawl_success_upgrade_suppressed_insert(test_session):
    emp = await _empresa(test_session, crawl_attempts=3, claimed_by="w1", claimed_at=NOW)
    ok = await br.record_crawl_result(
        test_session, "12345678", contatos=[
            {"tipo": "email", "valor": "INFERRED@x.com", "source": "site_crawl", "confidence": "inferred_verified"},
            {"tipo": "phone", "valor": "(11) 98765-4321", "source": "site_crawl", "confidence": "catchall"},
        ], website="https://x.com", ok=True, now=NOW,
    )
    assert ok is True
    await test_session.refresh(emp)
    assert emp.last_crawled_at == NOW and emp.crawl_attempts == 0
    assert emp.claimed_at is None and emp.claimed_by == ""
    assert emp.next_refresh_at == NOW + timedelta(days=90)
    assert emp.website == "https://x.com"

    # confidence never downgrades; last_seen bumps
    later = NOW + timedelta(days=1)
    await br.record_crawl_result(
        test_session, "12345678", contatos=[
            {"tipo": "email", "valor": "inferred@x.com", "source": "site_crawl", "confidence": "catchall"},
        ], ok=True, now=later,
    )
    c = (await test_session.execute(sa.select(BrContato).where(BrContato.valor == "inferred@x.com"))).scalar_one()
    assert c.confidence == "inferred_verified" and c.last_seen_at == later
    await br.record_crawl_result(
        test_session, "12345678", contatos=[
            {"tipo": "email", "valor": "inferred@x.com", "source": "receita", "confidence": "public_found"},
        ], ok=True, now=later,
    )
    await test_session.refresh(c)
    assert c.confidence == "public_found"

    # suppressed valor inserted as suppressed (python-side trigger parity)
    await br.suppress(test_session, "email", "no@x.com", "opt_out", "test")
    await br.record_crawl_result(
        test_session, "12345678", contatos=[
            {"tipo": "email", "valor": "no@x.com", "source": "site_crawl", "confidence": "public_found"},
        ], ok=True, now=later,
    )
    c2 = (await test_session.execute(sa.select(BrContato).where(BrContato.valor == "no@x.com"))).scalar_one()
    assert c2.status == "suppressed"


async def test_record_crawl_failure_backoff_then_park(test_session):
    emp = await _empresa(test_session, crawl_attempts=0, claimed_by="w1")
    await br.record_crawl_result(test_session, "12345678", contatos=[], ok=False, now=NOW)
    await test_session.refresh(emp)
    assert emp.crawl_attempts == 1 and emp.next_refresh_at == NOW + timedelta(days=2)
    for _ in range(3):
        await br.record_crawl_result(test_session, "12345678", contatos=[], ok=False, now=NOW)
    await test_session.refresh(emp)
    assert emp.crawl_attempts == 4 and emp.next_refresh_at == NOW + timedelta(days=16)
    await br.record_crawl_result(test_session, "12345678", contatos=[], ok=False, now=NOW)
    await test_session.refresh(emp)
    assert emp.crawl_attempts == 5 and emp.next_refresh_at is None  # parked


async def test_touch_demand(test_session):
    # Demand only reorders the claim queue; touch must never move next_refresh_at
    # (enrich touches at end of every run — moving it would override backoff/success
    # scheduling and loop the refresh job).
    emp = await _empresa(test_session, demand_count=0, next_refresh_at=None)
    assert await br.touch_demand(test_session, "12345678") is True
    await test_session.refresh(emp)
    assert emp.demand_count == 1
    assert emp.next_refresh_at is None

    base = datetime.now(timezone.utc).replace(tzinfo=None)
    emp.next_refresh_at = base + timedelta(days=90)
    await test_session.commit()
    await br.touch_demand(test_session, "12345678")
    await test_session.refresh(emp)
    assert emp.next_refresh_at == base + timedelta(days=90)

    past = base - timedelta(days=2)
    emp.next_refresh_at = past
    await test_session.commit()
    await br.touch_demand(test_session, "12345678")
    await test_session.refresh(emp)
    assert emp.next_refresh_at == past
    assert emp.demand_count == 3


async def test_archive_stale_and_purge(test_session):
    await _empresa(test_session, "11111111", demand_count=0)
    await _empresa(test_session, "22222222", demand_count=3)
    stale = NOW - timedelta(days=400)
    c1 = await _contato(test_session, "11111111", valor="stale@x.com", confidence="public_found", last_seen_at=stale)
    c2 = await _contato(test_session, "22222222", valor="demanded@x.com", confidence="public_found", last_seen_at=stale)
    c3 = await _contato(test_session, "11111111", valor="fresh@x.com", confidence="public_found", last_seen_at=NOW)

    assert await br.archive_stale_contatos(test_session, NOW) == 1
    await test_session.refresh(c1)
    await test_session.refresh(c2)
    await test_session.refresh(c3)
    assert c1.status == "archived" and c1.archived_at == NOW
    assert c2.status == "active" and c3.status == "active"

    c1.archived_at = NOW - timedelta(days=500)
    await test_session.commit()
    assert await br.purge_archived(test_session, NOW) == 1
    assert await test_session.get(BrContato, c1.id) is None
    assert await test_session.get(BrContato, c3.id) is not None


def _write_parquet(tmp_path, name, columns_ddl, rows):
    duckdb = pytest.importorskip("duckdb")
    path = tmp_path / name
    con = duckdb.connect(":memory:")
    try:
        con.execute(f"CREATE TABLE t ({columns_ddl})")
        if rows:
            ph = ",".join("?" * len(rows[0]))
            con.executemany(f"INSERT INTO t VALUES ({ph})", rows)
        con.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")
    finally:
        con.close()
    return path


async def test_load_socios_for(test_session, tmp_path):
    await _empresa(test_session, "12345678")
    socios = _write_parquet(
        tmp_path, "socios.parquet",
        "cnpj_basico VARCHAR, nome_socio VARCHAR, identificador_socio VARCHAR, qualificacao_socio VARCHAR, data_entrada_sociedade VARCHAR",
        [
            ("12345678", "José Ávila", "2", "16", "20200115"),
            ("12345678", "Maria Silva", "2", "49", "20190301"),
            ("87654321", "Fora Lista", "1", "16", "20210101"),
        ],
    )
    quals = _write_parquet(
        tmp_path, "qualificacoes.parquet",
        "codigo_qualificacao VARCHAR, descricao_qualificacao VARCHAR",
        [("16", "Sócio"), ("49", "Sócio-Administrador")],
    )
    n = await br.load_socios_for(test_session, ["12345678"], socios_parquet=socios, qualificacoes_parquet=quals)
    assert n == 2
    rows = (
        await test_session.execute(sa.select(br.BrEmpresaPessoa).order_by(br.BrEmpresaPessoa.nome_norm))
    ).scalars().all()
    assert [r.nome_norm for r in rows] == ["JOSE AVILA", "MARIA SILVA"]
    assert rows[0].qualificacao == "Sócio" and rows[0].is_admin is False
    assert rows[0].data_entrada.isoformat() == "2020-01-15" and rows[0].tipo_pessoa == "2"
    assert rows[1].qualificacao == "Sócio-Administrador" and rows[1].is_admin is True

    # replace-per-raiz
    socios2 = _write_parquet(
        tmp_path, "socios2.parquet",
        "cnpj_basico VARCHAR, nome_socio VARCHAR, identificador_socio VARCHAR, qualificacao_socio VARCHAR, data_entrada_sociedade VARCHAR",
        [("12345678", "Jose Avila", "2", "16", "20200115")],
    )
    assert await br.load_socios_for(test_session, ["12345678"], socios_parquet=socios2, qualificacoes_parquet=quals) == 1
    cnt = (await test_session.execute(sa.select(sa.func.count()).select_from(br.BrEmpresaPessoa))).scalar_one()
    assert cnt == 1


def test_is_spe_shell_and_ei_helpers():
    from types import SimpleNamespace

    from aios.core.br_empresas import is_ei_empresa, is_spe_shell

    assert is_spe_shell("SETAI L JOAO PESSOA SPE LTDA") is True
    assert is_spe_shell("ALIANCA EMPREENDIMENTOS SPE LTDA") is True
    assert is_spe_shell("ESPECIAL CONSTRUCOES LTDA") is False
    assert is_spe_shell("MECOL CONSTRUTORA E INCORPORADORA S/A") is False
    assert is_ei_empresa(SimpleNamespace(natureza_juridica="2135", razao_social="X LTDA")) is True
    assert is_ei_empresa(SimpleNamespace(natureza_juridica="2062", razao_social="12.345.678 FULANO")) is True
    assert is_ei_empresa(SimpleNamespace(natureza_juridica="2062", razao_social="OK LTDA")) is False


async def test_run_receita_import(test_session, tmp_path):
    _write_parquet(
        tmp_path, "empresas.parquet",
        "cnpj_basico VARCHAR, razao_social VARCHAR, natureza_juridica VARCHAR, capital_social VARCHAR, porte_empresa VARCHAR",
        [
            ("11111111", "CONSTRUTORA X LTDA", "206-2", "100000.00", "MICRO EMPRESA"),
            ("22222222", "INATIVA LTDA", "206-2", "5000.00", "DEMAIS"),
            ("33333333", "SECUNDARIA LTDA", "206-2", "1000.00", "EMPRESA DE PEQUENO PORTE"),
            ("44444444", "HOSPITAL Y LTDA", "204-6", "2000.00", "DEMAIS"),
            ("55555555", "FORA LTDA", "206-2", "1000.00", "DEMAIS"),
        ],
    )
    _write_parquet(
        tmp_path, "estabelecimentos.parquet",
        "cnpj_basico VARCHAR, identificador_matriz_filial VARCHAR, nome_fantasia VARCHAR, situacao_cadastral VARCHAR, cnae_fiscal_principal VARCHAR, cnae_fiscal_secundaria VARCHAR, uf VARCHAR, municipio VARCHAR, ddd1 VARCHAR, telefone1 VARCHAR, correio_eletronico VARCHAR",
        [
            # filial first on purpose: matriz must win
            ("11111111", "2", "FILIAL ERRADA", "02", "4120400", "", "RJ", "RIO DE JANEIRO", "21", "111111111", "wrong@x.com"),
            ("11111111", "1", "CONSTRUTORA X", "02", "4120400", "4110700,6201501", "SP", "SAO PAULO", "11", "987654321", "Contato@ConstrutoraX.com.br"),
            ("22222222", "1", "INATIVA", "04", "4120400", "", "SP", "SAO PAULO", "", "", ""),
            ("33333333", "1", "SECUNDARIA", "08", "6201501", "4120400", "MG", "BELO HORIZONTE", "", "0000000000", ""),
            ("44444444", "1", "HOSPITAL Y", "02", "8610101", "", "SP", "SAO PAULO", "", "", ""),
            ("55555555", "1", "FORA", "02", "1234567", "", "SP", "SAO PAULO", "", "", ""),
        ],
    )

    out = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-01", batch_size=2)
    assert out["empresas_upserted"] == 3 and out["empresas_inserted"] == 3

    e1 = await test_session.get(BrEmpresa, "11111111")
    assert e1.razao_social == "CONSTRUTORA X LTDA" and e1.nome_fantasia == "CONSTRUTORA X"
    assert e1.capital_social_cents == 10000000 and e1.porte == "MICRO EMPRESA"
    assert e1.cnae_principal == "4120-4/00" and e1.cnaes_secundarios == ["4110-7/00", "6201-5/01"]
    assert e1.situacao_codigo == "02" and e1.situacao == "ATIVA" and e1.is_active is True
    assert e1.email_receita == "contato@construtorax.com.br"
    assert e1.telefone_receita == "5511987654321"
    assert e1.next_refresh_at is not None

    contatos = (await test_session.execute(sa.select(BrContato).where(BrContato.cnpj_raiz == "11111111"))).scalars().all()
    by_tipo = {c.tipo: c for c in contatos}
    assert by_tipo["email"].valor == "contato@construtorax.com.br"
    assert by_tipo["email"].source == "receita" and by_tipo["email"].confidence == "public_found"
    assert by_tipo["email"].source_url == "receita:estabelecimentos:2026-01"
    assert by_tipo["phone"].valor == "5511987654321"

    # inactive principal-only + non-matching filtered out; secondary-match parked
    assert await test_session.get(BrEmpresa, "22222222") is None
    assert await test_session.get(BrEmpresa, "55555555") is None
    e3 = await test_session.get(BrEmpresa, "33333333")
    assert e3 is not None and e3.is_active is False and e3.next_refresh_at is None and e3.situacao_codigo == "08"
    c3 = (await test_session.execute(sa.select(BrContato).where(BrContato.cnpj_raiz == "33333333"))).scalars().all()
    assert c3 == []  # all-zeros phone dropped, no email

    # idempotent rerun same referencia; force re-runs upserts without dupes
    again = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-01", batch_size=2)
    assert again.get("skipped") is True
    forced = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-01", batch_size=2, force=True)
    assert forced["empresas_upserted"] == 3 and forced["empresas_inserted"] == 0
    total_emp = (await test_session.execute(sa.select(sa.func.count()).select_from(BrEmpresa))).scalar_one()
    total_ct = (await test_session.execute(sa.select(sa.func.count()).select_from(BrContato))).scalar_one()
    assert total_emp == 3 and total_ct == 2
    runs = (await test_session.execute(sa.select(br.BrImportRun).where(br.BrImportRun.status == "done"))).scalars().all()
    assert len(runs) == 2 and runs[0].fonte == "receita_cnpj"


def test_migration_upgrade_downgrade_sqlite(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "_br_migration", VERSIONS / "mb3d4e5f6a7b8_br_empresas.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "mb2d3e4f5a6b7"

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'brmig.db'}")
    tables = {"br_empresas", "br_empresa_pessoas", "br_contatos", "br_suppression", "br_import_runs"}
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn, opts={"render_as_batch": True})
        with Operations.context(ctx):
            migration.upgrade()
            migration.upgrade()  # idempotent
        assert tables <= set(sa.inspect(conn).get_table_names())
        # raw-SQL insert relying on server_defaults for every NOT NULL col
        conn.execute(sa.text("INSERT INTO br_empresas (cnpj_raiz) VALUES ('12345678')"))
        conn.execute(sa.text(
            "INSERT INTO br_contatos (id, cnpj_raiz) VALUES ('c1', '12345678')"
        ))
        row = conn.execute(sa.text("SELECT status, tipo, valor FROM br_contatos WHERE id='c1'")).one()
        assert row.status == "active"
        with Operations.context(ctx):
            migration.downgrade()
        assert not (tables & set(sa.inspect(conn).get_table_names()))
    engine.dispose()


def test_migration_mb4_whatsapp_cols_sqlite(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "_br_migration4", VERSIONS / "mb4d5e6f7a8b9_br_whatsapp.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "mb3d4e5f6a7b8"

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'brmig4.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE br_contatos (id VARCHAR PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn, opts={"render_as_batch": True})
        with Operations.context(ctx):
            migration.upgrade()
            migration.upgrade()  # idempotent
            cols = {c["name"] for c in sa.inspect(conn).get_columns("br_contatos")}
            assert {"whatsapp", "whatsapp_business"} <= cols
            migration.downgrade()
            cols = {c["name"] for c in sa.inspect(conn).get_columns("br_contatos")}
            assert not ({"whatsapp", "whatsapp_business"} & cols)
    engine.dispose()


async def test_run_receita_import_multi_part(test_session, tmp_path):
    est_dir = tmp_path / "estabelecimentos"
    est_dir.mkdir()
    _write_parquet(
        tmp_path, "empresas.parquet",
        "cnpj_basico VARCHAR, razao_social VARCHAR, natureza_juridica VARCHAR, capital_social VARCHAR, porte_empresa VARCHAR",
        [
            ("11111111", "CONSTRUTORA X LTDA", "206-2", "1000.00", "DEMAIS"),
            ("44444444", "HOSPITAL Y LTDA", "204-6", "2000.00", "DEMAIS"),
        ],
    )
    _write_parquet(
        est_dir, "estabelecimentos0.parquet",
        "cnpj_basico VARCHAR, identificador_matriz_filial VARCHAR, nome_fantasia VARCHAR, situacao_cadastral VARCHAR, cnae_fiscal_principal VARCHAR, cnae_fiscal_secundaria VARCHAR, uf VARCHAR, municipio VARCHAR, ddd1 VARCHAR, telefone1 VARCHAR, correio_eletronico VARCHAR",
        [("11111111", "1", "CONSTRUTORA X", "02", "4120400", "", "SP", "SAO PAULO", "", "", "a@construtorax.com.br")],
    )
    _write_parquet(
        est_dir, "estabelecimentos1.parquet",
        "cnpj_basico VARCHAR, identificador_matriz_filial VARCHAR, nome_fantasia VARCHAR, situacao_cadastral VARCHAR, cnae_fiscal_principal VARCHAR, cnae_fiscal_secundaria VARCHAR, uf VARCHAR, municipio VARCHAR, ddd1 VARCHAR, telefone1 VARCHAR, correio_eletronico VARCHAR",
        [("44444444", "1", "HOSPITAL Y", "02", "8610101", "", "SP", "SAO PAULO", "", "", "")],
    )
    out = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-03")
    assert out["empresas_inserted"] == 2
    assert out["est_part"] == 2
    assert await test_session.get(BrEmpresa, "11111111") is not None
    assert await test_session.get(BrEmpresa, "44444444") is not None


def test_migration_mb5_validated_col_sqlite(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "_br_migration5", VERSIONS / "mb5f6a7b8c9d0_br_phone_validated.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "mb4d5e6f7a8b9"

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'brmig5.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE br_contatos (id VARCHAR PRIMARY KEY)"))
        ctx = MigrationContext.configure(conn, opts={"render_as_batch": True})
        with Operations.context(ctx):
            migration.upgrade()
            migration.upgrade()  # idempotent
            cols = {c["name"] for c in sa.inspect(conn).get_columns("br_contatos")}
            assert "validated" in cols
            migration.downgrade()
            cols = {c["name"] for c in sa.inspect(conn).get_columns("br_contatos")}
            assert "validated" not in cols
    engine.dispose()


async def test_run_receita_import_resume_after_partial(test_session, tmp_path):
    _write_parquet(
        tmp_path, "empresas.parquet",
        "cnpj_basico VARCHAR, razao_social VARCHAR, natureza_juridica VARCHAR, capital_social VARCHAR, porte_empresa VARCHAR",
        [
            ("11111111", "CONSTRUTORA X LTDA", "206-2", "1000.00", "DEMAIS"),
            ("44444444", "HOSPITAL Y LTDA", "204-6", "2000.00", "DEMAIS"),
            ("55555555", "FORA LTDA", "206-2", "1000.00", "DEMAIS"),
        ],
    )
    _write_parquet(
        tmp_path, "estabelecimentos.parquet",
        "cnpj_basico VARCHAR, identificador_matriz_filial VARCHAR, nome_fantasia VARCHAR, situacao_cadastral VARCHAR, cnae_fiscal_principal VARCHAR, cnae_fiscal_secundaria VARCHAR, uf VARCHAR, municipio VARCHAR, ddd1 VARCHAR, telefone1 VARCHAR, correio_eletronico VARCHAR",
        [
            ("11111111", "1", "CONSTRUTORA X", "02", "4120400", "", "SP", "SAO PAULO", "", "", ""),
            ("44444444", "1", "HOSPITAL Y", "02", "8610101", "", "SP", "SAO PAULO", "", "", ""),
            ("55555555", "1", "FORA", "02", "1234567", "", "SP", "SAO PAULO", "", "", ""),
        ],
    )
    first = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-02", batch_size=1, max_seconds=0.0001)
    assert first.get("partial") is True and first.get("cursor") == "11111111"
    run_rows = (await test_session.execute(sa.select(br.BrImportRun))).scalars().all()
    assert [r.status for r in run_rows] == ["partial"]

    done = await br.run_receita_import(parquet_dir=tmp_path, referencia="2026-02", batch_size=1)
    assert not done.get("partial") and done["empresas_inserted"] == 2 and done["empresas_upserted"] == 2
    assert await test_session.get(BrEmpresa, "11111111") is not None
    assert await test_session.get(BrEmpresa, "44444444") is not None
    assert await test_session.get(BrEmpresa, "55555555") is None
    test_session.expire_all()
    run_rows = (await test_session.execute(sa.select(br.BrImportRun))).scalars().all()
    assert [r.status for r in run_rows] == ["done"]
