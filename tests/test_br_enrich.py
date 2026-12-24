"""BR prospecting tools (br_search/br_enrich): pure helpers, crawl extraction,
SMTP labelling matrix, and DB flows against the aios.core.br_empresas contract.

The real module is owned by a parallel workstream; when it is not importable
this file installs a contract-faithful stub (same field names/functions) so
the tool flows run for real against SQLite. No live network: _fetch_receita,
_crawl_site and _smtp_probe are monkeypatched at module level.
"""

import hashlib
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Date, DateTime, JSON, Boolean, String, select

from aios.db.engine import Base, async_session
from aios.db.models import Organization

try:
    import aios.core.br_empresas as br
except Exception:  # contract stub (parallel agent owns the real module)
    from sqlalchemy.orm import Mapped, mapped_column

    def _uuid() -> str:
        import uuid

        return str(uuid.uuid4())

    class _StubEmpresa(Base):
        __tablename__ = "br_empresas"

        cnpj_raiz: Mapped[str] = mapped_column(String(8), primary_key=True)
        razao_social: Mapped[str] = mapped_column(String(255), default="")
        nome_fantasia: Mapped[str] = mapped_column(String(255), default="")
        porte: Mapped[str] = mapped_column(String(60), default="")
        situacao: Mapped[str] = mapped_column(String(60), default="")
        situacao_codigo: Mapped[str] = mapped_column(String(10), default="")
        is_active: Mapped[bool] = mapped_column(Boolean, default=False)
        uf: Mapped[str] = mapped_column(String(2), default="")
        municipio: Mapped[str] = mapped_column(String(120), default="")
        cnae_principal: Mapped[str] = mapped_column(String(20), default="")
        cnaes_secundarios: Mapped[list] = mapped_column(JSON, default=list)
        email_receita: Mapped[str] = mapped_column(String(255), default="")
        telefone_receita: Mapped[str] = mapped_column(String(30), default="")
        website: Mapped[str] = mapped_column(String(255), default="")
        natureza_juridica: Mapped[str] = mapped_column(String(255), default="")
        last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    class _StubPessoa(Base):
        __tablename__ = "br_empresa_pessoas"

        id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
        cnpj_raiz: Mapped[str] = mapped_column(String(8), index=True)
        nome: Mapped[str] = mapped_column(String(255), default="")
        nome_norm: Mapped[str] = mapped_column(String(255), default="")
        qualificacao: Mapped[str] = mapped_column(String(120), default="")
        qualificacao_codigo: Mapped[str] = mapped_column(String(20), default="")
        tipo_pessoa: Mapped[str] = mapped_column(String(20), default="")
        is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
        data_entrada: Mapped[object] = mapped_column(Date, nullable=True)

    class _StubContato(Base):
        __tablename__ = "br_contatos"

        id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
        cnpj_raiz: Mapped[str] = mapped_column(String(8), index=True)
        pessoa_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
        tipo: Mapped[str] = mapped_column(String(20), default="")
        valor: Mapped[str] = mapped_column(String(255), default="")
        person_name: Mapped[str] = mapped_column(String(255), default="")
        person_role: Mapped[str] = mapped_column(String(120), default="")
        domain: Mapped[str] = mapped_column(String(255), default="")
        source: Mapped[str] = mapped_column(String(60), default="")
        source_url: Mapped[str] = mapped_column(String(1024), default="")
        confidence: Mapped[str] = mapped_column(String(30), default="")
        pattern: Mapped[str] = mapped_column(String(60), default="")
        status: Mapped[str] = mapped_column(String(40), default="")
        first_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
        last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    _RANK = {"catchall": 1, "inferred_verified": 2, "public_found": 3}

    async def _stub_canonical(tipo, valor):
        return valor

    def _canonical_contact(tipo, valor):
        v = str(valor or "").strip()
        return v.lower() if tipo == "email" else "".join(ch for ch in v if ch.isdigit())

    def _suppression_hash(v):
        return hashlib.sha256(str(v).encode()).hexdigest()

    async def _org_suppressed_values(db, org_id):
        if not org_id:
            return {"email": set(), "phone": set(), "domain": set(), "cnpj": set()}
        from aios.core.lia import SuppressionEntry

        rows = (await db.execute(
            select(SuppressionEntry).where(SuppressionEntry.org_id == org_id)
        )).scalars().all()
        out = {"email": set(), "phone": set(), "domain": set(), "cnpj": set()}
        for r in rows:
            if r.kind == "cnpj":
                out["cnpj"].add("".join(ch for ch in r.value if ch.isdigit())[:8])
            elif r.kind == "domain":
                out["domain"].add(r.value.lower().removeprefix("@"))
            elif r.kind == "phone":
                out["phone"].add("".join(ch for ch in r.value if ch.isdigit()))
            else:
                out["email"].add(r.value.lower())
        return out

    async def _servable_contacts(db, cnpj_raiz=None, tipo=None, org_id=None, limit=500):
        stmt = select(_StubContato).where(_StubContato.confidence != "catchall")
        if cnpj_raiz:
            stmt = stmt.where(_StubContato.cnpj_raiz == cnpj_raiz)
        if tipo:
            stmt = stmt.where(_StubContato.tipo == tipo)
        rows = (await db.execute(stmt.limit(limit))).scalars().all()
        suppr = await _org_suppressed_values(db, org_id)
        return [r for r in rows if not (
            (r.tipo == "email" and r.valor.lower() in suppr["email"])
            or (r.domain and r.domain in suppr["domain"])
            or (r.tipo in ("phone", "whatsapp") and r.valor in suppr["phone"])
            or (r.cnpj_raiz in suppr["cnpj"])
        )]

    async def _record_crawl_result(db, cnpj_raiz, contatos=None, website=None, ok=False, now=None):
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        empresa = await db.get(_StubEmpresa, cnpj_raiz)
        if empresa is not None:
            if website:
                empresa.website = website
            if ok:
                empresa.last_crawled_at = now
        for c in contatos or []:
            valor = _canonical_contact(c.get("tipo", ""), c.get("valor", ""))
            existing = (await db.execute(select(_StubContato).where(
                _StubContato.cnpj_raiz == cnpj_raiz,
                _StubContato.tipo == c.get("tipo", ""),
                _StubContato.valor == valor,
            ))).scalars().first()
            if existing is None:
                db.add(_StubContato(cnpj_raiz=cnpj_raiz, tipo=c.get("tipo", ""), valor=valor,
                                    first_seen_at=now, last_seen_at=now,
                                    **{k: c.get(k, "") for k in
                                       ("person_name", "person_role", "domain", "source",
                                        "source_url", "confidence", "pattern", "pessoa_id")}))
            else:
                existing.last_seen_at = now
                if _RANK.get(c.get("confidence", ""), 0) > _RANK.get(existing.confidence or "", 0):
                    existing.confidence = c.get("confidence", existing.confidence)
                for k in ("person_name", "person_role", "domain", "source_url", "pattern", "pessoa_id"):
                    if c.get(k) and not getattr(existing, k):
                        setattr(existing, k, c[k])
        await db.flush()

    async def _touch_demand(db, cnpj_raiz):
        await db.flush()

    br = types.ModuleType("aios.core.br_empresas")
    br.BrEmpresa, br.BrEmpresaPessoa, br.BrContato = _StubEmpresa, _StubPessoa, _StubContato
    br.CNAE_PRESETS = {
        "atendimento medico": ("8640-2/",),
        "construcao": ("4120-4/00",),
    }
    br.canonical_contact = _canonical_contact
    br.suppression_hash = _suppression_hash
    br.servable_contacts = _servable_contacts
    br.record_crawl_result = _record_crawl_result
    br.touch_demand = _touch_demand
    sys.modules["aios.core.br_empresas"] = br


import aios.tools.br_enrich as mod  # noqa: E402


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _org(session, name="BR Org"):
    org = Organization(name=name, slug=name.lower().replace(" ", "-"), extra_data={})
    session.add(org)
    await session.flush()
    return org


def _tool(cls, org_id=""):
    t = cls()
    t._org_id = org_id
    return t


async def _seed_empresa(session, raiz, **kw):
    fields = {
        "razao_social": f"EMPRESA {raiz} LTDA", "nome_fantasia": "", "porte": "DEMAIS",
        "situacao": "ATIVA", "situacao_codigo": "02", "is_active": True, "uf": "SP",
        "municipio": "São Paulo", "cnae_principal": "4120-4/00", "cnaes_secundarios": [],
        "email_receita": "", "telefone_receita": "", "website": "", "last_crawled_at": None,
    }
    fields.update(kw)
    row = br.BrEmpresa(cnpj_raiz=raiz, **fields)
    session.add(row)
    await session.flush()
    return row


async def _seed_contato(session, raiz, tipo, valor, **kw):
    fields = {"person_name": "", "person_role": "", "domain": "", "source": "site",
              "source_url": "https://empresa.com.br/contato",
              "confidence": "public_found", "pattern": ""}
    fields.update(kw)
    row = br.BrContato(cnpj_raiz=raiz, tipo=tipo, valor=valor, **fields)
    session.add(row)
    await session.flush()
    return row


def _socio(nome, qual="Sócio"):
    return {"nome": nome, "nome_norm": mod._norm_name(nome), "qualificacao": qual,
            "qualificacao_codigo": "22", "tipo_pessoa": "PF", "is_admin": False,
            "data_entrada": None}


def _norm_receita(socios, **over):
    base = {
        "razao_social": "EMPRESA TESTE LTDA", "nome_fantasia": "Teste",
        "porte": "MICRO EMPRESA", "situacao": "ATIVA", "situacao_codigo": "02",
        "is_active": True, "uf": "SP", "municipio": "São Paulo",
        "cnae_principal": "4120-4/00", "cnaes_secundarios": [],
        "email_receita": "", "telefone_receita": "", "natureza_juridica": "206-2",
        "_phones": [], "_cnpj14": "11222333000181", "socios": socios,
    }
    base.update(over)
    return base


_PAGE_HTML = """
<html><body>
<div><h3>João Silva</h3><p>Sócio-fundador</p>
<a href="mailto:joao.silva@empresa.com.br">joao.silva@empresa.com.br</a></div>
<div><h3>Maria Souza</h3><p>Sócia</p><span>maria.souza [at] empresa.com.br</span></div>
<p>contato@empresa.com.br</p>
<a href="https://wa.me/5511987654321?text=oi">WhatsApp</a>
<a href="https://www.linkedin.com/company/empresa-teste">Empresa</a>
<a href="https://www.linkedin.com/feed/">Feed</a>
<script type="application/ld+json">
{"@graph": [{"@type": "Person", "name": "Paula Dias", "jobTitle": "Diretora",
 "email": "paula.dias@empresa.com.br"}]}
</script>
</body></html>
"""


# --- pure helpers ---------------------------------------------------------------

class TestPureHelpers:
    def test_digits_and_norm_cnae(self):
        assert mod._digits("11.222.333/0001-81") == "11222333000181"
        assert mod._norm_cnae("4120-4/00") == "4120400"
        assert mod._norm_cnae("86400") == "86400"
        assert mod._norm_cnae("86") == "86"
        assert mod._norm_cnae("412040") is None  # 6 digits invalid
        assert mod._norm_cnae("abc") is None

    def test_fmt_cnae(self):
        assert mod._fmt_cnae("4120400") == "4120-4/00"
        assert mod._fmt_cnae("8640201") == "8640-2/01"

    def test_name_score(self):
        assert mod._name_score("João Silva", "joao silva") == 1.0
        assert mod._name_score("João Silva", "SILVA, Joao") >= 0.8
        assert mod._name_score("João Silva", "Maria Souza") < 0.8
        assert mod._name_score("", "João") == 0.0

    def test_apply_pattern_accents_and_suffix(self):
        assert mod._apply_pattern("João Ávila", "first.last") == "joao.avila"
        assert mod._apply_pattern("Carlos Silva Junior", "first.last") == "carlos.silva"
        assert mod._apply_pattern("Carlos Silva Junior", "flast") == "csilva"
        assert mod._apply_pattern("Carlos Silva Neto", "last.first") == "silva.carlos"
        assert mod._apply_pattern("Madonna", "first.last") is None

    def test_learn_two_persons(self):
        learned = mod._learn_patterns([
            {"person_name": "João Silva", "email": "joao.silva@empresa.com.br"},
            {"person_name": "Maria Souza", "email": "maria.souza@empresa.com.br"},
        ])
        assert learned == {"empresa.com.br": [{"pattern": "first.last", "count": 2}]}

    def test_learn_tie_none(self):
        learned = mod._learn_patterns([
            {"person_name": "João Silva", "email": "joao@empresa.com.br"},
            {"person_name": "Maria Souza", "email": "maria@empresa.com.br"},
            {"person_name": "Ana Lima", "email": "alima@empresa.com.br"},
            {"person_name": "Bruno Reis", "email": "breis@empresa.com.br"},
        ])
        # 'first' and 'flast' each explain 2 distinctly -> tie learns nothing for first/flast,
        # but a 2-count pattern exists ('flast'); tie rule: top count shared -> none.
        assert learned.get("empresa.com.br") is None

    def test_learn_single_pair(self):
        learned = mod._learn_patterns([
            {"person_name": "João Silva", "email": "jsilva@empresa.com.br"},
        ])
        assert learned["empresa.com.br"][0]["pattern"] == "flast"

    def test_smtp_labels_matrix(self):
        assert mod._smtp_labels(250, {"a@x.com": 250}) == {"a@x.com": "catchall"}
        assert mod._smtp_labels(550, {"a@x.com": 250}) == {"a@x.com": "verified"}
        assert mod._smtp_labels(550, {"a@x.com": 550}) == {"a@x.com": "dropped"}
        assert mod._smtp_labels(None, {"a@x.com": 250}) == {"a@x.com": "inconclusive"}
        assert mod._smtp_labels(450, {"a@x.com": 250}) == {"a@x.com": "inconclusive"}
        assert mod._smtp_labels(550, {"a@x.com": None}) == {"a@x.com": "inconclusive"}

    def test_normalize_receita(self):
        norm = mod._normalize_receita({
            "razao_social": "CONSTRUTORA TESTE LTDA", "nome_fantasia": "Teste",
            "porte": "DEMAIS", "descricao_situacao_cadastral": "ATIVA",
            "codigo_situacao_cadastral": 2, "uf": "sp", "municipio": "Campinas",
            "cnae_fiscal": 4120400,
            "cnaes_secundarios": [{"codigo": 4399901, "descricao": "x"}],
            "email": "Contato@Teste.COM ", "ddd_telefone_1": "1932211000",
            "ddd_telefone_2": "0000000000", "ddd_fax": "1932219999",
            "natureza_juridica": "206-2",
            "qsa": [{"nome_socio": "JOAO SILVA", "qualificacao_socio": "Sócio-Administrador",
                     "codigo_qualificacao_socio": 49, "data_entrada_sociedade": "2020-01-15",
                     "identificador_de_socio": "PF", "cnpj_cpf_do_socio": "***123456**"}],
        }, "11222333000181")
        assert norm["cnae_principal"] == "4120-4/00"
        assert norm["cnaes_secundarios"] == ["4399-9/01"]
        assert norm["situacao_codigo"] == "02" and norm["is_active"] is True
        assert norm["telefone_receita"] == "551932211000"
        assert norm["email_receita"] == "contato@teste.com"
        socio = norm["socios"][0]
        assert socio["nome"] == "JOAO SILVA" and socio["is_admin"] is True
        assert "cnpj_cpf_do_socio" not in socio

    def test_normalize_ei_pseudo_socio(self):
        norm = mod._normalize_receita({
            "razao_social": "MARIA TESTE ***123456**", "cnae_fiscal": 8299799,
            "descricao_situacao_cadastral": "ATIVA",
            "natureza_juridica": "213-5 Empresário Individual", "qsa": [],
        }, "11222333000181")
        assert norm["socios"][0]["nome"] == "MARIA TESTE"
        assert norm["socios"][0]["qualificacao"] == "Empresário (Individual)"


# --- extraction -------------------------------------------------------------------

class TestExtract:
    def test_extract_page(self):
        socios = [_socio("João Silva"), _socio("Maria Souza")]
        ext = mod._extract_page("https://empresa.com.br/contato", _PAGE_HTML, socios)
        emails = {e["email"]: e for e in ext["emails"]}
        assert "joao.silva@empresa.com.br" in emails
        assert "maria.souza@empresa.com.br" in emails  # [at] deobfuscated
        assert "contato@empresa.com.br" not in emails  # role localpart rejected
        assert emails["joao.silva@empresa.com.br"]["person_name"] == "João Silva"
        assert "paula.dias@empresa.com.br" in emails  # JSON-LD @graph
        assert ext["phones"] == [{"tipo": "whatsapp", "valor": "5511987654321",
                                   "source_url": "https://empresa.com.br/contato"}]
        urls = [li["url"] for li in ext["linkedin"]]
        assert urls == ["https://www.linkedin.com/company/empresa-teste"]  # feed excluded
        assert {"name": "Paula Dias", "role": "Diretora"} in ext["jsonld_persons"]

    async def test_robots_skip_count(self, monkeypatch):
        monkeypatch.setattr(mod, "check_url", lambda url: None)
        fetched: list[str] = []

        async def fake_get(client, url):
            fetched.append(url)
            if url.endswith("/robots.txt"):
                return {"status": 200, "body": "User-agent: *\nDisallow: /contato\n",
                        "url": url, "content_type": "text/plain"}
            if url.endswith("/sitemap.xml"):
                return {"status": 404, "body": "", "url": url, "content_type": ""}
            body = '<html><a href="/contato">Contato</a><a href="/sobre">Sobre</a></html>'
            return {"status": 200, "body": body, "url": url, "content_type": "text/html"}

        monkeypatch.setattr(mod, "_get", fake_get)
        res = await mod._crawl_site("https://empresa.com.br", deadline=None)
        assert res["status"] == "ok" and res["pages_fetched"] >= 1
        assert res["pages_skipped_robots"] >= 1
        assert not any(u.rstrip("/").endswith("/contato") for u in fetched)


# --- br_search ----------------------------------------------------------------------

@pytest.fixture
def preset_cnae():
    label, codes = next(iter(br.CNAE_PRESETS.items()))
    code = codes[0]
    principal = code + "01" if code.endswith("/") else code
    return label, code, principal


class TestBrSearch:
    async def test_default_active_and_filters(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, _code, principal = preset_cnae
        await _seed_empresa(test_session, "11111111", cnae_principal=principal, uf="SP")
        await _seed_empresa(test_session, "22222222", cnae_principal=principal, uf="SP",
                            is_active=False, situacao="BAIXADA")
        await _seed_empresa(test_session, "33333333", cnae_principal=principal, uf="RJ")
        await test_session.commit()
        tool = _tool(mod.BrSearchTool, org.id)

        res = await tool.run(area=label, uf="SP")
        assert res["ok"] and res["count"] == 1
        assert res["companies"][0]["cnpj_raiz"] == "11111111"

        res_all = await tool.run(area=label, uf="SP", situacao="todas")
        assert {c["cnpj_raiz"] for c in res_all["companies"]} == {"11111111", "22222222"}

    async def test_municipio_accent_insensitive(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, _code, principal = preset_cnae
        await _seed_empresa(test_session, "11111111", cnae_principal=principal, uf="PB", municipio="JOAO PESSOA")
        await _seed_empresa(test_session, "22222222", cnae_principal=principal, uf="PB", municipio="CABEDELO")
        await test_session.commit()
        tool = _tool(mod.BrSearchTool, org.id)
        res = await tool.run(area=label, uf="PB", municipio="João Pessoa")
        assert res["ok"] and res["count"] == 1
        assert res["companies"][0]["cnpj_raiz"] == "11111111"

    async def test_unknown_area_lists_presets(self, test_session, preset_cnae):
        org = await _org(test_session)
        await test_session.commit()
        res = await _tool(mod.BrSearchTool, org.id).run(area="setor inexistente xyz")
        assert res["ok"] is False and "área desconhecida" in res["error"]
        assert preset_cnae[0] in res["error"]

    async def test_secondary_cnae_on_off(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, code, principal = preset_cnae
        await _seed_empresa(test_session, "44444444", cnae_principal="9999-9/99",
                            cnaes_secundarios=[principal])
        await test_session.commit()
        tool = _tool(mod.BrSearchTool, org.id)
        digits = mod._digits(principal)
        off = await tool.run(cnae=[digits[:5]])
        assert "44444444" not in {c["cnpj_raiz"] for c in off["companies"]}
        on = await tool.run(cnae=[digits[:5]], include_secondary_cnae=True)
        assert "44444444" in {c["cnpj_raiz"] for c in on["companies"]}

    async def test_truncation_and_bad_inputs(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, _code, principal = preset_cnae
        for raiz in ("55555555", "66666666", "77777777"):
            await _seed_empresa(test_session, raiz, cnae_principal=principal)
        await test_session.commit()
        tool = _tool(mod.BrSearchTool, org.id)
        res = await tool.run(area=label, limit=2)
        assert res["count"] == 2 and res["truncated"] is True
        assert (await tool.run())["ok"] is False  # neither area nor cnae
        bad_cnae = await tool.run(cnae=["123456"])
        assert bad_cnae["ok"] is False and "cnae inválido" in bad_cnae["error"]
        bad_uf = await tool.run(area=label, uf="SPX")
        assert bad_uf["ok"] is False and "uf inválida" in bad_uf["error"]

    async def test_ei_excluded_and_capital_order(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, _code, principal = preset_cnae
        await _seed_empresa(test_session, "12121212", cnae_principal=principal, uf="PB",
                            razao_social="AAA PEQUENA LTDA", capital_social_cents=100)
        await _seed_empresa(test_session, "34343434", cnae_principal=principal, uf="PB",
                            razao_social="ZZZ GRANDE LTDA", capital_social_cents=999999)
        await _seed_empresa(test_session, "56565656", cnae_principal=principal, uf="PB",
                            razao_social="EI PESSOA SOZINHA", natureza_juridica="2135",
                            capital_social_cents=999999999)
        await _seed_empresa(test_session, "78787878", cnae_principal=principal, uf="PB",
                            razao_social="98.765.432 ALGUEM TAL", capital_social_cents=999998)
        await test_session.commit()
        res = await _tool(mod.BrSearchTool, org.id).run(area=label, uf="PB")
        raizs = [c["cnpj_raiz"] for c in res["companies"]]
        assert "56565656" not in raizs and "78787878" not in raizs

    async def test_spe_deprioritized_not_excluded(self, test_session, preset_cnae):
        org = await _org(test_session)
        label, _code, principal = preset_cnae
        await _seed_empresa(test_session, "13131313", cnae_principal=principal, uf="PB",
                            razao_social="MEGA PROJETO SPE LTDA", capital_social_cents=999999999)
        await _seed_empresa(test_session, "14141414", cnae_principal=principal, uf="PB",
                            razao_social="OPERANTE CONSTRUTORA LTDA", capital_social_cents=100)
        await test_session.commit()
        res = await _tool(mod.BrSearchTool, org.id).run(area=label, uf="PB")
        raizs = [c["cnpj_raiz"] for c in res["companies"]]
        assert raizs[0] == "14141414" and "13131313" in raizs

    async def test_org_cnpj_suppression_excluded(self, test_session, preset_cnae):
        from aios.core.lia import SuppressionEntry

        org = await _org(test_session)
        other = await _org(test_session, "Outra Org")
        label, _code, principal = preset_cnae
        await _seed_empresa(test_session, "88888888", cnae_principal=principal)
        test_session.add(SuppressionEntry(org_id=org.id, kind="cnpj", value="88888888000199"))
        await test_session.commit()
        res = await _tool(mod.BrSearchTool, org.id).run(area=label)
        assert "88888888" not in {c["cnpj_raiz"] for c in res["companies"]}
        res_other = await _tool(mod.BrSearchTool, other.id).run(area=label)
        assert "88888888" in {c["cnpj_raiz"] for c in res_other["companies"]}


# --- br_enrich ------------------------------------------------------------------------

def _patch_fetch(monkeypatch, norm):
    async def fake_fetch(cnpj14):
        return norm
    monkeypatch.setattr(mod, "_fetch_receita", fake_fetch)


def _patch_crawl(monkeypatch, html=_PAGE_HTML, status="ok"):
    async def fake_crawl(website, deadline=None, max_pages=8):
        return {"status": status, "website": "https://empresa.com.br",
                "pages": [{"url": "https://empresa.com.br/contato", "html": html}] if status == "ok" else [],
                "pages_fetched": 1 if status == "ok" else 0, "pages_skipped_robots": 0}
    monkeypatch.setattr(mod, "_crawl_site", fake_crawl)


def _patch_smtp(monkeypatch, labels, calls=None):
    async def fake_smtp(domain, emails):
        if calls is not None:
            calls.append((domain, list(emails)))
        return {"labels": labels, "mx_missing": False}
    monkeypatch.setattr(mod, "_smtp_probe", fake_smtp)


class TestBrEnrich:
    async def test_no_org_refusal(self):
        assert (await _tool(mod.BrEnrichTool).run(cnpj="11222333000181"))["error"].startswith("sem org")
        assert (await _tool(mod.BrSearchTool).run(area="x"))["error"].startswith("sem org")

    async def test_invalid_cnpj(self, test_session):
        org = await _org(test_session)
        await test_session.commit()
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="123")
        assert res["ok"] is False and "cnpj inválido" in res["error"]

    async def test_raiz_only_derives_matriz_cnpj(self, test_session, monkeypatch):
        org = await _org(test_session)
        await test_session.commit()
        seen: list = []

        async def fake_fetch(cnpj14):
            seen.append(cnpj14)
            return _norm_receita([_socio("João Silva")])

        monkeypatch.setattr(mod, "_fetch_receita", fake_fetch)
        _patch_crawl(monkeypatch, status="no_site")
        _patch_smtp(monkeypatch, {})
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333")
        assert res["ok"] is True
        assert seen == ["11222333000181"]

    async def test_website_param_crawls_and_persists(self, test_session, monkeypatch):
        org = await _org(test_session)
        await test_session.commit()
        seen: list = []

        async def fake_crawl(website, deadline=None, max_pages=8):
            seen.append(website)
            return {"status": "ok", "website": website,
                    "pages": [{"url": website + "/contato", "html": _PAGE_HTML}],
                    "pages_fetched": 1, "pages_skipped_robots": 0}

        _patch_fetch(monkeypatch, _norm_receita([_socio("João Silva")]))
        monkeypatch.setattr(mod, "_crawl_site", fake_crawl)
        _patch_smtp(monkeypatch, {})
        res = await _tool(mod.BrEnrichTool, org.id).run(
            cnpj="11222333", website="https://descoberto.example.com.br"
        )
        assert res["ok"] and seen == ["https://descoberto.example.com.br"]
        row = await test_session.get(br.BrEmpresa, "11222333")
        assert row is not None and row.website == "https://descoberto.example.com.br"

    async def test_homonym_site_flagged_unverified(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(
            test_session, "11222333", razao_social="ALIANCA EMPREENDIMENTOS SPE LTDA",
            uf="PB", municipio="JOAO PESSOA", website="https://www.alianca.com.br")
        await test_session.commit()
        _patch_fetch(monkeypatch, _norm_receita(
            [_socio("João Silva")], razao_social="ALIANCA EMPREENDIMENTOS SPE LTDA",
            uf="PB", municipio="JOAO PESSOA", _cnpj14="11222333000181"))
        # homonym homepage: logistics content, no CNPJ, no João Pessoa
        _patch_crawl(monkeypatch, html="<title>Aliança Logística</title> transporte de cargas e logística integrada")
        _patch_smtp(monkeypatch, {})
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333", force=True)
        assert res["ok"] is True
        # strict matcher rejects the namesake homepage: flagged unverified so
        # seed/job never display it (stored website itself is kept in base)
        assert res.get("site_verified") is False

    async def test_cache_hit_zero_network(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333", last_crawled_at=_now())
        await _seed_contato(test_session, "11222333", "email", "dono@empresa.com.br",
                            person_name="João Silva", domain="empresa.com.br")
        p = br.BrEmpresaPessoa(cnpj_raiz="11222333", nome="JOÃO SILVA",
                               nome_norm="joao silva", qualificacao="Sócio")
        test_session.add(p)
        await test_session.commit()

        async def boom(*a, **k):
            raise AssertionError("rede não deveria ser chamada em cache hit")

        monkeypatch.setattr(mod, "_fetch_receita", boom)
        monkeypatch.setattr(mod, "_crawl_site", boom)
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11.222.333")
        assert res["ok"] and res["cached"] is True
        assert res["socios"][0]["nome"] == "JOÃO SILVA"
        assert any(c["value"] == "dono@empresa.com.br" for c in res["contacts"])

    async def test_404_error(self, test_session, monkeypatch):
        org = await _org(test_session)
        await test_session.commit()

        async def not_found(cnpj14):
            raise mod.ReceitaNotFound(cnpj14)

        monkeypatch.setattr(mod, "_fetch_receita", not_found)
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"] is False and "não encontrado" in res["error"]

    async def test_stale_cache_on_upstream_fail(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333",
                            last_crawled_at=_now() - timedelta(days=200))
        await test_session.commit()

        async def down(cnpj14):
            raise mod.ReceitaUnavailable(503)

        monkeypatch.setattr(mod, "_fetch_receita", down)
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"] and res["cached"] is True
        assert "receita_stale_cache" in res["warnings"]

    async def test_full_flow_smtp_matrix(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333", website="https://empresa.com.br")
        await test_session.commit()
        socios = [_socio("João Silva"), _socio("Maria Souza"), _socio("Carlos Pereira"),
                  _socio("Ana Lima"), _socio("Bruno Reis"), _socio("Paula Dias")]
        _patch_fetch(monkeypatch, _norm_receita(socios))
        _patch_crawl(monkeypatch)
        calls: list = []
        _patch_smtp(monkeypatch, {
            "carlos.pereira@empresa.com.br": "verified",
            "ana.lima@empresa.com.br": "catchall",
            "bruno.reis@empresa.com.br": "dropped",
        }, calls)
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"] and res["cached"] is False
        by_value = {c["value"]: c for c in res["contacts"]}
        assert by_value["joao.silva@empresa.com.br"]["confidence"] == "public_found"
        assert by_value["carlos.pereira@empresa.com.br"]["confidence"] == "inferred_verified"
        assert by_value["ana.lima@empresa.com.br"]["confidence"] == "catchall_risk"
        assert "bruno.reis@empresa.com.br" not in by_value  # dropped
        assert res["domain_patterns"]["empresa.com.br"][0]["pattern"] == "first.last"
        # Paula Dias matched via JSON-LD identity -> not a probe candidate
        probed = calls[0][1] if calls else []
        assert "paula.dias@empresa.com.br" not in probed
        assert len(res["socios"]) == 6

    async def test_robots_blocked_socios_only(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333", website="https://empresa.com.br")
        await test_session.commit()
        _patch_fetch(monkeypatch, _norm_receita([_socio("João Silva")],
                                                email_receita="contato@empresa.com.br"))
        _patch_crawl(monkeypatch, status="robots_blocked")
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"] and res["socios"][0]["nome"] == "João Silva"
        assert "robots_blocked" in res["warnings"]
        assert any(c["value"] == "contato@empresa.com.br" for c in res["contacts"])

    async def test_suppression_org_isolation(self, test_session, monkeypatch):
        from aios.core.lia import SuppressionEntry

        org_a = await _org(test_session, "Org A")
        org_b = await _org(test_session, "Org B")
        await _seed_empresa(test_session, "11222333", website="https://empresa.com.br")
        test_session.add(SuppressionEntry(org_id=org_a.id, kind="domain", value="empresa.com.br"))
        await test_session.commit()
        socios = [_socio("João Silva"), _socio("Maria Souza"), _socio("Carlos Pereira")]
        _patch_fetch(monkeypatch, _norm_receita(socios))
        _patch_crawl(monkeypatch)
        calls: list = []
        _patch_smtp(monkeypatch, {"carlos.pereira@empresa.com.br": "verified"}, calls)

        res_a = await _tool(mod.BrEnrichTool, org_a.id).run(cnpj="11222333000181")
        assert res_a["ok"]
        assert not any(c["value"].endswith("@empresa.com.br") for c in res_a["contacts"])
        assert all("carlos.pereira@empresa.com.br" not in c[1] for c in calls)  # (a) pre-probe filter

        res_b = await _tool(mod.BrEnrichTool, org_b.id).run(cnpj="11222333")  # cache hit p/ B
        assert res_b["cached"] is True
        assert any(c["value"] == "joao.silva@empresa.com.br" for c in res_b["contacts"])

    async def test_confidence_upgrade_across_runs(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333", website="https://empresa.com.br")
        await test_session.commit()
        socios = [_socio("João Silva"), _socio("Maria Souza"), _socio("Carlos Pereira")]
        _patch_fetch(monkeypatch, _norm_receita(socios))
        _patch_crawl(monkeypatch)
        _patch_smtp(monkeypatch, {"carlos.pereira@empresa.com.br": "verified"})
        tool = _tool(mod.BrEnrichTool, org.id)
        first = await tool.run(cnpj="11222333000181")
        conf = {c["value"]: c["confidence"] for c in first["contacts"]}
        assert conf["carlos.pereira@empresa.com.br"] == "inferred_verified"

        html2 = _PAGE_HTML.replace(
            "</body>", "<div><h3>Carlos Pereira</h3>"
            '<a href="mailto:carlos.pereira@empresa.com.br">carlos.pereira@empresa.com.br</a></div></body>')
        _patch_crawl(monkeypatch, html=html2)

        async def no_probe(domain, emails):
            raise AssertionError("probe não deveria rodar com todos pareados")

        monkeypatch.setattr(mod, "_smtp_probe", no_probe)
        second = await tool.run(cnpj="11222333000181", force=True)
        conf2 = {c["value"]: c["confidence"] for c in second["contacts"]}
        assert conf2["carlos.pereira@empresa.com.br"] == "public_found"

    async def test_idempotent_two_runs(self, test_session, monkeypatch):
        org = await _org(test_session)
        await _seed_empresa(test_session, "11222333", website="https://empresa.com.br")
        await test_session.commit()
        socios = [_socio("João Silva"), _socio("Maria Souza"), _socio("Carlos Pereira")]
        _patch_fetch(monkeypatch, _norm_receita(socios))
        _patch_crawl(monkeypatch)
        _patch_smtp(monkeypatch, {"carlos.pereira@empresa.com.br": "verified"})
        tool = _tool(mod.BrEnrichTool, org.id)
        first = await tool.run(cnpj="11222333000181")
        assert first["ok"]

        async with async_session() as s:
            c1 = (await s.execute(select(br.BrContato).where(
                br.BrContato.cnpj_raiz == "11222333"))).scalars().all()
            p1 = (await s.execute(select(br.BrEmpresaPessoa).where(
                br.BrEmpresaPessoa.cnpj_raiz == "11222333"))).scalars().all()

        async def boom(*a, **k):
            raise AssertionError("segunda run deveria ser cache hit")

        monkeypatch.setattr(mod, "_fetch_receita", boom)
        monkeypatch.setattr(mod, "_crawl_site", boom)
        second = await tool.run(cnpj="11222333000181")
        assert second["cached"] is True

        async with async_session() as s:
            c2 = (await s.execute(select(br.BrContato).where(
                br.BrContato.cnpj_raiz == "11222333"))).scalars().all()
            p2 = (await s.execute(select(br.BrEmpresaPessoa).where(
                br.BrEmpresaPessoa.cnpj_raiz == "11222333"))).scalars().all()
        assert len(c2) == len(c1) and len(p2) == len(p1) == 3


class TestTemplatePin:
    def test_lead_finder_has_br_tools_and_guardrail(self):
        from aios.templates import TEMPLATES

        t = TEMPLATES["lead_finder"]
        assert "br_search" in t["tools"] and "br_enrich" in t["tools"]
        prompt = t["system_prompt"]
        fluxo = prompt.rindex("Fluxo BR")
        tail = prompt[fluxo:]
        assert tail.index("br_search") < tail.index("br_enrich") < tail.index("lead_save")
        assert "inferred_verified" in prompt
        assert "NUNCA apresente" in prompt


class TestWhatsAppParse:
    def test_parse_list_exists_business(self):
        from aios.tools.br_enrich import _parse_wa_response

        payload = [
            {"number": "5511999998888", "exists": True, "isBusiness": True},
            {"number": "5511888887777", "exists": True, "isBusiness": False},
            {"number": "5511777776666", "exists": False},
        ]
        wanted = {"5511999998888": "5511999998888", "5511888887777": "5511888887777", "5511777776666": "5511777776666"}
        out = _parse_wa_response(payload, wanted)
        assert out["5511999998888"] == (True, True)
        assert out["5511888887777"] == (True, False)
        assert out["5511777776666"] == (False, None)

    def test_parse_wrapped_and_suffix_and_junk(self):
        from aios.tools.br_enrich import _parse_wa_response

        payload = {"response": [{"remoteJid": "11999998888@s.whatsapp.net", "exists": True, "isBusiness": True}, "junk", {"number": "5511000000000", "exists": "yes"}]}
        out = _parse_wa_response(payload, {"5511999998888": "x", "5511000000000": "y"})
        assert out == {"5511999998888": (True, True)}

    def test_contato_out_whatsapp_labels(self):
        from types import SimpleNamespace

        from aios.tools.br_enrich import _contato_out

        base = dict(tipo="phone", valor="5511999998888", person_name="", person_role="", confidence="public_found", source_url="https://x", pattern=None)
        assert _contato_out(SimpleNamespace(**base, whatsapp=True, whatsapp_business=True))["whatsapp_label"] == "business"
        assert _contato_out(SimpleNamespace(**base, whatsapp=True, whatsapp_business=False))["whatsapp_label"] == "active"
        assert _contato_out(SimpleNamespace(**base, whatsapp=False, whatsapp_business=None))["whatsapp_label"] == "not_found"
        assert "whatsapp_label" not in _contato_out(SimpleNamespace(**base, whatsapp=None, whatsapp_business=None))

    def test_unvalidated_phone_masked_in_output(self):
        from types import SimpleNamespace

        from aios.tools.br_enrich import _contato_out

        base = dict(tipo="phone", valor="5511999998888", person_name="", person_role="", confidence="public_found", source_url="https://x", pattern=None)
        hidden = _contato_out(SimpleNamespace(**base, whatsapp=None, whatsapp_business=None, validated=False))
        assert hidden["value"] == "" and hidden.get("hidden_unvalidated") is True
        unknown = _contato_out(SimpleNamespace(**base, whatsapp=None, whatsapp_business=None, validated=None))
        assert unknown["value"] == "" and unknown.get("hidden_unvalidated") is True
        ok = _contato_out(SimpleNamespace(**base, whatsapp=True, whatsapp_business=False, validated=True))
        assert ok["value"] == "5511999998888" and "hidden_unvalidated" not in ok


class TestWaValidation:
    # Owner rule 2026-12-23: WhatsApp exists+business alone validates a phone
    # (contato already bound to the raiz) — no verified site required.

    def test_wa_business_stamps_validated_without_site(self):
        from aios.tools.br_enrich import _apply_wa_validation

        c = {"tipo": "phone", "valor": "5583999990000"}
        _apply_wa_validation([c], {"5583999990000": (True, True)})
        assert c["validated"] is True
        assert c["whatsapp"] is True and c["whatsapp_business"] is True

    def test_wa_exists_not_business_stays_unvalidated(self):
        from aios.tools.br_enrich import _apply_wa_validation

        c = {"tipo": "phone", "valor": "5583999990000"}
        _apply_wa_validation([c], {"5583999990000": (True, False)})
        assert c.get("validated") is not True
        _apply_wa_validation([c], {"5583999990000": (False, None)})
        assert c.get("validated") is not True

    def test_wa_unknown_keeps_existing_validated(self):
        from aios.tools.br_enrich import _apply_wa_validation

        c = {"tipo": "whatsapp", "valor": "5583999990001", "validated": True}
        _apply_wa_validation([c], {})
        assert c["validated"] is True
        d = {"tipo": "whatsapp", "valor": "5583999990002", "validated": False}
        _apply_wa_validation([d], {})
        assert d["validated"] is False


class TestCrawlerRetry:
    async def test_get_retries_with_browser_headers_on_403(self):
        from aios.tools.br_enrich import _get

        class _Resp:
            def __init__(self, code):
                self.status_code = code
                self.headers = {}

            async def aiter_bytes(self):
                yield b"<html>ok</html>"

        class _CM:
            def __init__(self, resp):
                self._r = resp

            async def __aenter__(self):
                return self._r

            async def __aexit__(self, *a):
                return False

        class _FakeClient:
            def __init__(self, codes):
                self.codes = list(codes)
                self.seen = []

            def stream(self, method, url, follow_redirects=None, timeout=None, headers=None):
                self.seen.append(headers)
                return _CM(_Resp(self.codes.pop(0)))

        client = _FakeClient([403, 200])
        res = await _get(client, "https://www.alvo.com.br/")
        assert res["status"] == 200
        assert client.seen[0] is None
        assert client.seen[1]["User-Agent"].startswith("Mozilla/5.0")

    async def test_get_browser_disabled_by_env(self, monkeypatch):
        from aios.tools.br_enrich import _get_browser

        monkeypatch.setenv("AIOS_CRAWLER_BROWSER", "0")
        assert await _get_browser("https://www.alvo.com.br/") is None


class TestCrawlHelpers:
    def test_async_fetcher_not_shadowed_by_accessor(self):
        # Regression: a sync `_get` accessor once shadowed the async `_get`
        # fetcher (same module namespace), breaking every live crawl with
        # "'str' object can't be awaited".
        import asyncio
        from types import SimpleNamespace

        from aios.tools import br_enrich as m

        assert asyncio.iscoroutinefunction(m._get)
        assert m._field({"a": 1}, "a") == 1
        assert m._field(SimpleNamespace(a=2), "a") == 2
        assert m._field({}, "missing", "dflt") == "dflt"


class TestHfHelpers:
    def test_repo_candidates(self):
        from aios.tasks.jobs import _hf_repo_candidates

        assert _hf_repo_candidates("2026-11") == [
            "cnpjaberto/cnpj-dados-receita-brasil-2026-11",
            "cnpjaberto/cnpj-dados-receita-brasil-2026-10",
        ]
        assert _hf_repo_candidates("2027-01")[1].endswith("2026-12")
        assert _hf_repo_candidates("bogus") == []

    def test_parquet_files_filter(self):
        from aios.tasks.jobs import _hf_parquet_files

        tree = [
            {"type": "file", "path": "empresas/empresas0.parquet", "size": 10},
            {"type": "file", "path": "estabelecimentos/estabelecimentos0.parquet", "size": 20},
            {"type": "file", "path": "socios/socios0.parquet", "size": 30},
            {"type": "directory", "path": "empresas"},
            {"type": "file", "path": "README.md", "size": 1},
        ]
        assert [f["path"] for f in _hf_parquet_files(tree)] == [
            "empresas/empresas0.parquet", "estabelecimentos/estabelecimentos0.parquet",
        ]


class TestHfDownload:
    async def test_resumable_download_deadline_then_resume(self, tmp_path):
        import time as _time

        import httpx

        from aios.tasks.jobs import _hf_download_resumable

        data = b"x" * 5000

        def handler(request):
            rng = request.headers.get("range", "")
            if rng.startswith("bytes="):
                start = int(rng.removeprefix("bytes=").rstrip("-"))
                return httpx.Response(206, content=data[start:])
            return httpx.Response(200, content=data)

        dest = tmp_path / "empresas0.parquet"
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            done = await _hf_download_resumable(client, "https://hf.test/f", dest, len(data), _time.monotonic() - 1)
            assert done is False and not dest.exists()
            done = await _hf_download_resumable(client, "https://hf.test/f", dest, len(data), _time.monotonic() + 60)
            assert done is True and dest.read_bytes() == data
        # dest already complete (concurrent download finished it): no network needed
        assert await _hf_download_resumable(object(), "https://hf.test/f", dest, len(data), 0) is True


class TestSiteDiscovery:
    def test_candidates_order_and_suffixes(self):
        from aios.tools.br_enrich import _discover_candidates

        c = _discover_candidates("VEGUS CONSTRUTORA E INCORPORADORA LTDA", "contato@vegus.com.br")
        assert c[0] == "vegus.com.br"
        # landing-page/www subdomains of the cadastral domain follow immediately
        assert c[1] == "lp.vegus.com.br"
        assert "vegusconstrutora.com.br" in c
        # accountant e-mail domain is not a candidate
        c2 = _discover_candidates("ACME LTDA", "contato@contabexemplo.com.br")
        assert "contabexemplo.com.br" not in c2
        assert c2[0] == "acme.com.br"
        # freemail domain is not a candidate (no site lives at gmail.com)
        c3 = _discover_candidates("TERRAVIVA EMPREENDIMENTOS LTDA", "fabiano1707@gmail.com")
        assert "gmail.com" not in c3
        assert c3[0] == "terravivaempreendimentos.com.br"
        # multi-email raiz: picker skips freemail/accountant, takes corporate
        from aios.tools.br_enrich import _pick_disc_email

        picked = _pick_disc_email([
            "embracoconstrutora@gmail.com",
            "contadora.karina@gmail.com",
            "contatojp@construtoraembraco.com.br",
        ])
        assert picked == "contatojp@construtoraembraco.com.br"
        assert _pick_disc_email(["a@gmail.com"]) == "a@gmail.com"
        assert _pick_disc_email([]) == ""

    def test_site_matches_by_cnpj_and_tokens(self):
        from aios.tools.br_enrich import _site_matches

        assert _site_matches("<p>CNPJ 20.052.620/0001-81</p>", "OUTRA COISA LTDA", "20052620000181") is True
        assert _site_matches("<title>Vegus Construtora</title>", "VEGUS CONSTRUTORA E INCORPORADORA LTDA", "") is True
        assert _site_matches("<title>1001 Spiele Spiele Spiele</title>", "VEGUS CONSTRUTORA LTDA", "20052620000181") is False
        assert _site_matches("", "VEGUS LTDA", "20052620000181") is False

    def test_homonym_site_rejected_without_city_or_cnpj(self):
        # Live case 2026-12-16: alianca.com.br (Aliança logistics) passed the
        # old token-only check for ALIANCA EMPREENDIMENTOS SPE LTDA (JP/PB).
        from aios.tools.br_enrich import _site_matches

        logistics = "<title>Aliança: Sua Empresa de Logística Integrada</title> empreendimentos especiais spe"
        assert _site_matches(logistics, "ALIANCA EMPREENDIMENTOS SPE LTDA", "", "JOAO PESSOA") is False
        # same page, no city given (legacy caller) — token rule only
        assert _site_matches(logistics, "ALIANCA EMPREENDIMENTOS SPE LTDA", "") is True
        # own site: tokens + city present
        own = "<title>Aliança Empreendimentos</title> Incorporadora em João Pessoa PB"
        assert _site_matches(own, "ALIANCA EMPREENDIMENTOS SPE LTDA", "", "JOAO PESSOA") is True
        # CNPJ on page beats missing city
        assert _site_matches("<p>CNPJ 68.798.566/0001-44</p>", "ALIANCA EMPREENDIMENTOS SPE LTDA", "68798566000144", "JOAO PESSOA") is True
        # single-token razão still needs the city guard to pass
        assert _site_matches("<title>3A Construtora em Nova Mutum</title>", "3A CONSTRUTORA LTDA", "", "CAMPINA GRANDE") is False

    async def test_enrich_discovers_site_when_missing(self, test_session, monkeypatch):
        org = await _org(test_session)
        await test_session.commit()

        async def fake_discover(razao, cnpj14="", email="", deadline=None, municipio="", phones=None, **_kw):
            return {"url": "https://descoberto.example.com", "html": _PAGE_HTML}

        seen: list = []

        async def fake_crawl(website, deadline=None, max_pages=8):
            seen.append(website)
            return {"status": "ok", "website": website,
                    "pages": [{"url": website + "/contato", "html": _PAGE_HTML}],
                    "pages_fetched": 1, "pages_skipped_robots": 0}

        _patch_fetch(monkeypatch, _norm_receita([_socio("João Silva")]))
        monkeypatch.setattr(mod, "_discover_website_page", fake_discover)
        monkeypatch.setattr(mod, "_crawl_site", fake_crawl)
        _patch_smtp(monkeypatch, {})
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"] and seen == ["https://descoberto.example.com"]
        row = await test_session.get(br.BrEmpresa, "11222333")
        assert row.website == "https://descoberto.example.com"

    async def test_discovery_falls_back_to_cached_cadastral_email(self, test_session, monkeypatch):
        # BrasilAPI frequently returns email="" while the cadastral email is
        # already in our base (BrContato/empresa). Discovery must still try
        # that domain — parent-brand sites for SPEs live there (2026-12-23).
        org = await _org(test_session)
        await test_session.commit()
        test_session.add(br.BrContato(
            cnpj_raiz="11222333", tipo="email", valor="contato@pai.example.com",
            source="receita", confidence="public_found", status="active",
        ))
        await test_session.commit()

        captured: dict = {}

        async def fake_discover(razao, cnpj14="", email="", deadline=None, municipio="", phones=None, **_kw):
            captured["email"] = email
            return None

        _patch_fetch(monkeypatch, _norm_receita([_socio("João Silva")]))  # email_receita=""
        monkeypatch.setattr(mod, "_discover_website_page", fake_discover)
        _patch_smtp(monkeypatch, {})
        res = await _tool(mod.BrEnrichTool, org.id).run(cnpj="11222333000181")
        assert res["ok"]
        assert captured.get("email") == "contato@pai.example.com"


class TestEnrichLeadsJob:
    async def test_job_updates_deal_with_contacts_socios_whatsapp(self, test_session, monkeypatch):
        import aios.tools.br_enrich as br_mod

        class FakeTool:
            def __init__(self):
                self._org_id = ""

            async def run(self, cnpj=None, force=False, website=""):
                return {
                    "ok": True, "cached": False,
                    "company": {"website": "https://x.example.com"},
                    "socios": [{"nome": "João Silva", "qualificacao": "Sócio-Administrador"}],
                    "contacts": [
                        {"kind": "email", "value": "joao@x.com", "confidence": "public_found",
                         "source_url": "https://x.example.com", "whatsapp": None, "whatsapp_business": None},
                        {"kind": "whatsapp", "value": "5583988887777", "confidence": "public_found",
                         "source_url": "https://x.example.com", "whatsapp": True, "whatsapp_business": True, "validated": True},
                    ],
                    "warnings": [],
                }

        monkeypatch.setattr(br_mod, "BrEnrichTool", FakeTool)
        org = await _org(test_session)
        await test_session.commit()
        from aios.db.models import CrmDeal

        deal = CrmDeal(
            org_id=org.id, lead_name="EMPRESA X LTDA", stage="prospection", score=50,
            source="lead_finder",
            extra_data={"lead_status": "new", "batch": "jobtest1", "cnpj_raiz": "11222333", "seed": True},
        )
        test_session.add(deal)
        await test_session.commit()
        await test_session.refresh(deal)
        deal_id = deal.id

        from aios.db.models import Agent
        from aios.tasks.jobs import br_enrich_leads_job

        orch = Agent(org_id=org.id, name="Orch", agent_type="orchestrator", status="active")
        test_session.add(orch)
        await test_session.commit()
        captured: dict = {}

        async def fake_enqueue_task(name, turn, _job_id=None):
            captured["name"] = name
            captured["turn"] = turn
            return object()

        import aios.tasks.queue as _queue

        monkeypatch.setattr(_queue, "enqueue_task", fake_enqueue_task)

        out = await br_enrich_leads_job(
            {}, {"org_id": org.id, "batch": "jobtest1", "agent_id": orch.id, "user_id": "u1"}
        )
        assert captured["name"] == "aios.tasks.jobs.conversation_turn_job"
        assert "Deep-dive" in captured["turn"]["text"] and "jobtest1" in captured["turn"]["text"]
        # deal had no website/phone at enrich time: deep-dive flags it as a research target
        assert "SEM SITE" in captured["turn"]["text"] and "SEM FONE VALIDADO" in captured["turn"]["text"]
        assert "br_enrich(website=" in captured["turn"]["text"] and "llm_confidence" in captured["turn"]["text"]
        assert out["processed"] == 1 and out["total"] == 1
        test_session.expire_all()
        row = await test_session.get(CrmDeal, deal_id)
        assert row.lead_email == "joao@x.com" and row.lead_phone == "5583988887777"
        assert row.extra_data["socios"][0]["nome"] == "João Silva"
        assert row.extra_data["website"] == "https://x.example.com"
        assert "WhatsApp ativo (Business)" in row.extra_data["notes"]
        assert row.score == 50  # ICP fit score is not overwritten by enrichment
        assert row.extra_data["research_completeness_score"] == 100


class TestPhoneValidation:
    def test_site_phone_validated_only_on_verified_site(self):
        from aios.tools.br_enrich import _apply_phone_validation

        page = {"url": "https://vegus.com.br/", "html": "<title>Vegus Construtora</title> CNPJ 20.052.620/0001-81 tel (11) 5908-7444"}
        contatos = [
            {"tipo": "whatsapp", "valor": "551159087420", "source": "site"},
            {"tipo": "phone", "valor": "551159087444", "source": "site"},
            {"tipo": "phone", "valor": "551159087444", "source": "receita"},
            {"tipo": "phone", "valor": "5511999990000", "source": "receita"},
            {"tipo": "email", "valor": "a@b.com", "source": "receita"},
        ]
        ok = _apply_phone_validation(contatos, [page], "VEGUS CONSTRUTORA E INCORPORADORA LTDA", "20052620000181")
        assert ok is True
        # site-sourced on verified site -> validated (even if digits not in body excerpt)
        assert contatos[0]["validated"] is True
        assert contatos[1]["validated"] is True
        # receita number whose DDD+subscriber appears on the verified site -> validated
        assert contatos[2]["validated"] is True
        # receita number nowhere on site -> NOT validated (hidden)
        assert contatos[3]["validated"] is False
        assert "validated" not in contatos[4]

    def test_unverified_site_validates_nothing(self):
        from aios.tools.br_enrich import _apply_phone_validation

        page = {"url": "https://random.example/", "html": "<title>Games 1001</title> (11) 5908-7444"}
        contatos = [
            {"tipo": "whatsapp", "valor": "551159087420", "source": "site"},
            {"tipo": "phone", "valor": "551159087444", "source": "receita"},
        ]
        ok = _apply_phone_validation(contatos, [page], "VEGUS CONSTRUTORA LTDA", "20052620000181")
        assert ok is False
        assert contatos[0]["validated"] is False and contatos[1]["validated"] is False

    def test_no_site_validates_nothing(self):
        from aios.tools.br_enrich import _apply_phone_validation

        contatos = [{"tipo": "phone", "valor": "551159087444", "source": "receita"}]
        assert _apply_phone_validation(contatos, [], "VEGUS LTDA", "20052620000181") is False
        assert contatos[0]["validated"] is False

    def test_extra_verified_parent_domain_validates_receita_phone_on_page(self):
        # Owner rule 2026-12-23: cadastral-email domain = business's own
        # domain; a Receita phone published there belongs to the business
        # even when razao tokens do not match the parent brand (SPEs).
        from aios.tools.br_enrich import _apply_phone_validation

        page = {"url": "https://pai.example.com/", "html": "<title>Pai Construtora</title> fone (83) 3241-2743"}
        contatos = [
            {"tipo": "phone", "valor": "558332412743", "source": "receita"},
            {"tipo": "phone", "valor": "5583000000000", "source": "receita"},
        ]
        ok = _apply_phone_validation(contatos, [page], "EMBRACO EMPRESA BRASILEIRA LTDA", "04782286000100",
                                     "JOAO PESSOA", extra_verified=True)
        assert ok is True
        assert contatos[0]["validated"] is True   # digits on parent page
        assert contatos[1]["validated"] is False  # nowhere on page


class TestParentDiscovery:
    async def test_email_domain_phone_on_page_accepted_despite_razao_mismatch(self, monkeypatch):
        import aios.tools.br_enrich as mod

        async def fake_get(client, url):
            return {"status": 200, "url": url, "body": "<title>Pai</title> tel (83) 3241-2743", "content_type": "text/html"}

        monkeypatch.setattr(mod, "_get", fake_get)
        page = await mod._discover_website_page(
            "EMBRACO EMPRESA BRASILEIRA DE CONSTRUCAO LTDA", "04782286000100",
            "contatojp@construtoraembraco.com.br", None, "JOAO PESSOA",
            phones=["558332412743"])
        assert page is not None
        assert page["url"].startswith("https://construtoraembraco.com.br")
        assert page.get("phone_match") is True

    async def test_lp_subdomain_domain_match_accepted(self, monkeypatch):
        # Campaign landing page on lp.{cadastral domain}: razao tokens do
        # not match (brand-only page), but domain family + brand + city tie
        # it to this CNPJ (TECHNE case, 2026-12-23).
        import aios.tools.br_enrich as mod

        async def fake_get(client, url):
            if "lp.construtoratechne.example" in url:
                return {"status": 200, "url": url,
                        "body": "<title>Construtora Techne</title><p>22 anos em João Pessoa</p>",
                        "content_type": "text/html"}
            return {"status": 404, "url": url, "body": "", "content_type": "text/html"}

        monkeypatch.setattr(mod, "_get", fake_get)
        # email domain itself must be the lp parent used by candidates:
        # use a domain whose lp subdomain the fake serves
        page = await mod._discover_website_page(
            "TECHNE ARQUITETURA CONSTRUCAO E INCORPORACAO LTDA", "07035844000117",
            "financeiro@construtoratechne.example", None, "JOAO PESSOA",
            phones=["558335663606"])
        assert page is not None
        assert page.get("domain_match") is True
        assert "lp.construtoratechne" in page["url"]

    async def test_no_phone_on_email_domain_still_rejected(self, monkeypatch):
        import aios.tools.br_enrich as mod

        async def fake_get(client, url):
            return {"status": 404, "url": url, "body": "", "content_type": "text/html"}

        monkeypatch.setattr(mod, "_get", fake_get)
        page = await mod._discover_website_page(
            "EMBRACO EMPRESA BRASILEIRA DE CONSTRUCAO LTDA", "04782286000100",
            "contatojp@construtoraembraco.com.br", None, "JOAO PESSOA",
            phones=["558332412743"])
        assert page is None


class TestProspectMessage:
    def test_pb_default_presets(self):
        from aios.dashboard.app import _prospect_message

        batch, text = _prospect_message(area="construtoras", uf="PB", municipio="João Pessoa", qty=10)
        assert batch.startswith("construtoras-pb-")
        assert "4120-4/00" in text and "João Pessoa" in text and "lote pronto para revisão" in text
        assert "br_search" in text and "web_search" in text and "br_enrich(website=" in text and "http_get" in text
        assert "limit=10" in text and "IMEDIATAMENTE" in text

    def test_cnae_override_and_clamp(self):
        from aios.dashboard.app import _prospect_message

        batch, text = _prospect_message(cnae="8610-1/01", uf="rn", municipio="Natal", qty=99)
        assert batch.startswith("8610101-rn-")
        assert "até 20 leads" in text

    def test_invalid(self):
        from aios.dashboard.app import _prospect_message

        assert _prospect_message(area="nope", uf="PB") == ("", "")
        assert _prospect_message(area="hospitais", uf="XX") == ("", "")

    def test_multiple_areas(self):
        from aios.dashboard.app import _prospect_message

        batch, text = _prospect_message(area=["construtoras", "incorporadoras"], uf="PB")
        assert "Construtoras, Incorporadoras" in text
        from aios.core.br_empresas import CNAE_PRESETS
        codes = ", ".join(", ".join(CNAE_PRESETS[a]) for a in ("construtoras", "incorporadoras"))
        assert f"(CNAE {codes})" in text
        assert batch.startswith("construtoras-pb-")
        assert _prospect_message(area=[], uf="PB") == ("", "")


class TestPageText:
    def test_strips_boilerplate_keeps_content(self):
        from aios.tools.br_enrich import _page_text

        html = ("<html><head><title>Empresa</title><style>.x{}</style></head><body>"
                "<nav>menu contato sobre</nav><header>topo barra</header>"
                "<main><h1>Empresa XYZ</h1><p>Fale conosco: contato@xyz.com.br</p></main>"
                "<footer>rodapé legal</footer><script>evil()</script></body></html>")
        text = _page_text(html)
        assert "Empresa XYZ" in text and "contato@xyz.com.br" in text
        assert "menu contato" not in text and "rodapé" not in text and "evil" not in text


class TestMapSite:
    async def test_sitemap_enumeration_filters(self, monkeypatch):
        import aios.tools.br_enrich as br_mod

        async def fake_get(client, url):
            if url.endswith("robots.txt"):
                return {"status": 200, "body": "Sitemap: https://mapx.com/sitemap.xml\n",
                        "url": url, "content_type": "text/plain"}
            if url.endswith("sitemap.xml"):
                body = ("<urlset>"
                        "<url><loc>https://mapx.com/</loc></url>"
                        "<url><loc>https://mapx.com/contato</loc></url>"
                        "<url><loc>https://other.com/x</loc></url>"
                        "<url><loc>https://mapx.com/logo.png</loc></url>"
                        "</urlset>")
                return {"status": 200, "body": body, "url": url, "content_type": "text/xml"}
            return {"status": 404, "body": "", "url": url, "content_type": ""}

        monkeypatch.setattr(br_mod, "_get", fake_get)
        out = await br_mod.map_site("https://mapx.com/")
        assert out["source"] == "sitemap"
        assert out["urls"] == ["https://mapx.com/", "https://mapx.com/contato"]


class TestCrawlMaxPages:
    async def test_max_pages_and_text(self, monkeypatch):
        import aios.tools.br_enrich as br_mod

        async def fake_get(client, url):
            if url.endswith("robots.txt"):
                return {"status": 200, "body": "", "url": url, "content_type": "text/plain"}
            body = "<html><body><main>Empresa contato@x.com <a href='/contato'>c</a></main></body></html>"
            return {"status": 200, "body": body, "url": url, "content_type": "text/html"}

        monkeypatch.setattr(br_mod, "_get", fake_get)
        res = await br_mod._crawl_site("https://crawlx.com/", max_pages=2)
        assert res["pages_fetched"] == 2
        assert all(p.get("text") for p in res["pages"])


class TestLlmExtract:
    async def test_filters_and_normalizes(self, monkeypatch):
        import json as _json

        import aios.tools.br_enrich as br_mod

        payload = {"contatos": [
            {"tipo": "email", "valor": "JOAO@X.COM", "person_name": "João Silva",
             "person_role": "Sócio", "source_url": "https://x.com/contato"},
            {"tipo": "email", "valor": "not-an-email", "person_name": "",
             "person_role": "", "source_url": "https://x.com/contato"},
            {"tipo": "phone", "valor": "(83) 99999-0000", "person_name": "",
             "person_role": "", "source_url": "https://x.com/contato"},
            {"tipo": "whatsapp", "valor": "5583888887777", "person_name": "",
             "person_role": "", "source_url": "https://evil.example.com/"},
        ]}

        async def fake_chat(messages, model="openai/gpt-4o-mini"):
            return "prefixo " + _json.dumps(payload) + " sufixo"

        monkeypatch.setattr(br_mod, "_llm_chat", fake_chat)
        pages = [{"url": "https://x.com/contato", "html": "", "text": "texto da página"}]
        facts = await br_mod._llm_extract_contacts(pages, "EMPRESA X LTDA")
        assert [f["tipo"] for f in facts] == ["email", "phone"]
        assert facts[0]["valor"] == "joao@x.com" and facts[0]["person_name"] == "João Silva"
        assert facts[1]["valor"] == "5583999990000"

    async def test_non_json_returns_empty(self, monkeypatch):
        import aios.tools.br_enrich as br_mod

        async def fake_chat(messages, model="openai/gpt-4o-mini"):
            return "não sei"

        monkeypatch.setattr(br_mod, "_llm_chat", fake_chat)
        pages = [{"url": "https://x.com/", "html": "", "text": "algo"}]
        assert await br_mod._llm_extract_contacts(pages, "X") == []


class TestWebExtractTool:
    async def test_run_returns_facts(self, monkeypatch):
        import json as _json

        import aios.tools.br_enrich as br_mod

        async def fake_get(client, url):
            body = "<html><body><main>Contato: joao@x.com</main></body></html>"
            return {"status": 200, "body": body, "url": url, "content_type": "text/html"}

        async def fake_chat(messages, model="openai/gpt-4o-mini"):
            return _json.dumps({"contatos": [
                {"tipo": "email", "valor": "joao@x.com", "person_name": "João",
                 "person_role": "", "source_url": "https://x.com/contato"}]})

        monkeypatch.setattr(br_mod, "_get", fake_get)
        monkeypatch.setattr(br_mod, "_llm_chat", fake_chat)
        tool = br_mod.WebExtractTool()
        out = await tool.run(urls=["https://x.com/contato"], razao="EMPRESA X LTDA")
        assert out["ok"] is True
        assert out["facts"][0]["valor"] == "joao@x.com"
        assert out["pages"][0]["chars"] > 0
