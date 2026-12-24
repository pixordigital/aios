"""Lead research pipeline: Prospector saves, manager reviews, SDR receives.

Pins the three properties the sales flow depends on: org isolation, dedupe by
contact/site, and that "sent to SDR" actually moves the lead into the CRM
pipeline (stage mql) instead of leaving it parked in prospection.
"""

import types

from sqlalchemy import select

from aios.db.models import Agent, CrmDeal, Organization


async def _org(session, name="Lead Org"):
    org = Organization(name=name, slug=name.lower().replace(" ", "-"), extra_data={})
    session.add(org)
    await session.flush()
    return org


def _lead_tool(name, org_id):
    from aios.tools.leads import LeadListTool, LeadReviewTool, LeadSaveTool
    tool = {"save": LeadSaveTool, "list": LeadListTool, "review": LeadReviewTool}[name]()
    tool._org_id = org_id
    tool._agent_id = "finder-1"
    return tool


ICP = "Clínicas odontológicas em São Paulo, 11-50 funcionários"


class TestLeadSave:
    async def test_saves_as_prospection_lead(self, test_session):
        org = await _org(test_session)
        await test_session.commit()

        res = await _lead_tool("save", org.id).run(
            name="Odonto Sorriso", email="contato@sorriso.com.br",
            website="https://sorriso.com.br", industry="Odontologia",
            location="São Paulo, SP", company_size="11-50", fit_score=82,
            icp=ICP, source_url="https://sorriso.com.br/contato",
        )
        assert res["ok"] and res["duplicate"] is False
        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == res["lead"]["lead_id"])
        )).scalar_one()
        assert row.org_id == org.id
        assert row.source == "lead_finder"
        assert row.stage == "prospection"
        assert row.score == 82
        assert row.extra_data["lead_status"] == "new"

    async def test_dedupes_same_email(self, test_session):
        org = await _org(test_session)
        await test_session.commit()
        tool = _lead_tool("save", org.id)
        first = await tool.run(name="A", email="a@x.com", icp=ICP, source_url="https://a.example/contato")
        second = await tool.run(name="A clone", email="A@X.com", icp=ICP, source_url="https://a.example/contato")
        assert first["ok"] and second["duplicate"] is True
        assert second["lead"]["lead_id"] == first["lead"]["lead_id"]

    async def test_requires_a_channel(self, test_session):
        org = await _org(test_session)
        await test_session.commit()
        res = await _lead_tool("save", org.id).run(name="No contact", icp=ICP)
        assert res["ok"] is False and "email" in res["error"]

    async def test_requires_public_source_and_valid_contact_format(self, test_session):
        org = await _org(test_session)
        await test_session.commit()
        tool = _lead_tool("save", org.id)
        missing_source = await tool.run(name="L", email="l@x.com", icp=ICP)
        malformed = await tool.run(
            name="L", email="not-an-email", icp=ICP,
            source_url="https://example.com/contact",
        )
        assert missing_source["ok"] is False and "source_url" in missing_source["error"]
        assert malformed["ok"] is False and "email inválido" in malformed["error"]


class TestOrgIsolation:
    async def test_list_never_crosses_org(self, test_session):
        a = await _org(test_session, "Org A")
        b = await _org(test_session, "Org B")
        await test_session.commit()
        await _lead_tool("save", a.id).run(name="Lead A", email="a@a.com", icp=ICP, source_url="https://a.example/contact")
        await _lead_tool("save", b.id).run(name="Lead B", email="b@b.com", icp=ICP, source_url="https://b.example/contact")

        out = await _lead_tool("list", a.id).run()
        assert [lead["name"] for lead in out["leads"]] == ["Lead A"]

    async def test_review_refuses_foreign_lead(self, test_session):
        a = await _org(test_session, "Org A")
        b = await _org(test_session, "Org B")
        await test_session.commit()
        saved = await _lead_tool("save", b.id).run(name="B", email="b@b.com", icp=ICP, source_url="https://b.example/contact")

        res = await _lead_tool("review", a.id).run(
            lead_ids=[saved["lead"]["lead_id"]], status="approved"
        )
        assert res["ok"] is True and res["changed"] == []
        assert res["skipped"] == [saved["lead"]["lead_id"]]


class TestReviewAndHandoff:
    async def test_agent_review_cannot_bypass_auditable_sdr_handoff(self, test_session):
        org = await _org(test_session)
        sdr = Agent(org_id=org.id, name="SDR 1", agent_type="sdr", status="active")
        test_session.add(sdr)
        await test_session.commit()
        saved = await _lead_tool("save", org.id).run(
            name="Lead", email="l@x.com", icp=ICP, source_url="https://lead.example/contact"
        )

        res = await _lead_tool("review", org.id).run(
            lead_ids=[saved["lead"]["lead_id"]], status="sent_to_sdr",
            sdr_agent_id=sdr.id, reason="ICP ok",
        )
        assert res["ok"] is False and "dashboard" in res["error"]
        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == saved["lead"]["lead_id"])
        )).scalar_one()
        assert row.stage == "prospection"
        assert row.extra_data["lead_status"] == "new"

    async def test_reject_keeps_stage(self, test_session):
        org = await _org(test_session)
        await test_session.commit()
        saved = await _lead_tool("save", org.id).run(name="L", email="l@x.com", icp=ICP, source_url="https://l.example/contact")
        await _lead_tool("review", org.id).run(
            lead_ids=[saved["lead"]["lead_id"]], status="rejected"
        )
        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == saved["lead"]["lead_id"])
        )).scalar_one()
        assert row.stage == "prospection"
        assert row.extra_data["lead_status"] == "rejected"


class TestTemplate:
    def test_lead_finder_is_registered_with_save_tool(self):
        from aios.templates import TEMPLATES
        t = TEMPLATES["lead_finder"]
        assert t["agent_type"] == "lead_finder"
        assert "lead_save" in t["tools"] and "web_search" in t["tools"]
        assert "lead_review" in TEMPLATES["manager_sales"]["tools"]

    async def test_dashboard_renders_leads(self, test_session):
        import aios.dashboard.app as app_mod

        org = Organization(name="Dash Org", slug="dash-org", extra_data={})
        test_session.add(org)
        await test_session.flush()
        test_session.add(CrmDeal(
            org_id=org.id, lead_name="Visible Lead", lead_email="v@x.com",
            stage="prospection", score=77, source="lead_finder",
            extra_data={"lead_status": "new", "batch": ICP, "industry": "Odontologia"},
        ))
        await test_session.commit()

        req = types.SimpleNamespace(
            state=types.SimpleNamespace(org_id=org.id),
            url=types.SimpleNamespace(path="/dashboard/leads", query=""),
        )
        html = await app_mod.leads_page(req)
        assert "Visible Lead" in html and "Odontologia" in html
        assert "Enviar ao SDR" in html

    async def test_dashboard_send_moves_selected_to_sdr(self, test_session):
        import aios.dashboard.app as app_mod

        org = await _org(test_session, "Send Org")
        sdr = Agent(org_id=org.id, name="SDR", agent_type="sdr", status="active", llm_config={"model": "test-model"})
        test_session.add(sdr)
        await test_session.commit()
        saved = await _lead_tool("save", org.id).run(name="L", email="l@x.com", icp=ICP, source_url="https://l.example/contact")
        await _lead_tool("review", org.id).run(lead_ids=[saved["lead"]["lead_id"]], status="approved")

        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id))
        await app_mod.leads_send(req, ids=saved["lead"]["lead_id"], sdr_agent_id=sdr.id)

        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == saved["lead"]["lead_id"])
        )).scalar_one()
        assert row.stage == "mql" and row.agent_id == sdr.id

    async def test_dashboard_handoff_requires_explicit_approval(self, test_session):
        import aios.dashboard.app as app_mod

        org = await _org(test_session, "Unapproved Send Org")
        sdr = Agent(org_id=org.id, name="SDR", agent_type="sdr", status="active", llm_config={"model": "test-model"})
        test_session.add(sdr)
        await test_session.commit()
        saved = await _lead_tool("save", org.id).run(
            name="L", email="l@x.com", icp=ICP, source_url="https://l.example/contact"
        )
        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id))
        response = await app_mod.leads_send(req, ids=saved["lead"]["lead_id"], sdr_agent_id=sdr.id)
        assert "needs-approval" in response.headers["location"]
        row = await test_session.get(CrmDeal, saved["lead"]["lead_id"])
        assert row.stage == "prospection" and row.extra_data["lead_status"] == "new"

    async def test_seed_prospect_deals_from_base(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Seed Org")
        await test_session.commit()
        test_session.add(BrEmpresa(
            cnpj_raiz="11111111", razao_social="CONSTRUTORA SEED LTDA", porte="DEMAIS",
            situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
            municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
            website="https://seed.example.com",
        ))
        test_session.add(BrContato(
            cnpj_raiz="11111111", tipo="email", valor=".seed@x.com".lstrip("."),
            source="receita", confidence="public_found", status="active",
        ))
        await test_session.commit()

        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="seedtest1",
        )
        await test_session.commit()
        assert len(seeded) == 1 and seeded[0]["cnpj_raiz"] == "11111111"
        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == seeded[0]["lead_id"])
        )).scalar_one()
        assert row.stage == "prospection" and row.lead_email == "seed@x.com"
        assert (row.extra_data or {}).get("seed") is True

        again = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="seedtest2",
        )
        assert again == []

    async def test_seed_prospect_deals_multiple_areas(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Multi Area Org")
        await test_session.commit()

        def _emp(raiz, razao, cnae):
            return BrEmpresa(
                cnpj_raiz=raiz, razao_social=razao, porte="DEMAIS",
                situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
                municipio="JOAO PESSOA", cnae_principal=cnae, cnaes_secundarios=[],
                website="", capital_social_cents=1000, natureza_juridica="2062")

        def _ct(raiz, email):
            return BrContato(cnpj_raiz=raiz, tipo="email", valor=email,
                              source="receita", confidence="public_found", status="active")

        test_session.add_all([
            _emp("10000001", "MULTI CONSTRUTORA LTDA", "4120-4/00"),
            _emp("20000002", "MULTI HOSPITAL LTDA", "8610-1/01"),
        ])
        test_session.add_all([
            _ct("10000001", "multi1@x.com"),
            _ct("20000002", "multi2@x.com"),
        ])
        await test_session.commit()

        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area=["construtoras", "hospitais"], uf="PB",
            municipio="João Pessoa", qty=5, batch="multiarea1",
        )
        await test_session.commit()
        assert {x["cnpj_raiz"] for x in seeded} == {"10000001", "20000002"}

    async def test_seed_email_requires_site_verified_or_cadastral(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Site Email Org")
        await test_session.commit()
        test_session.add(BrEmpresa(
            cnpj_raiz="30000003", razao_social="SITE EMAIL LTDA", porte="DEMAIS",
            situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
            municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
            website="https://siteemail.example.com",
        ))
        test_session.add(BrContato(
            cnpj_raiz="30000003", tipo="email", valor="sitemail@example.com",
            source="site", confidence="public_found", status="active",
        ))
        await test_session.commit()

        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="siteemail1",
        )
        assert seeded == []  # site-sourced email without verified site: hidden

    async def test_revalidate_seed_leads(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.db.models import CrmDeal
        from aios.tools.leads import LEAD_SOURCE
        from aios.core.br_empresas import BrContato

        org = await _org(test_session, "Revalidate Email Org")
        await test_session.commit()
        d1 = CrmDeal(org_id=org.id, lead_name="CAD AST", stage="prospection", source=LEAD_SOURCE,
                      agent_id=None, extra_data={"batch": "reval1", "cnpj_raiz": "1",
                                                  "website": "https://cadast.example.com"})
        d1.lead_email = "cadastral@x.com"
        d1.lead_phone = "5583999990000"
        d2 = CrmDeal(org_id=org.id, lead_name="SITE ONLY", stage="prospection", source=LEAD_SOURCE,
                      agent_id=None, extra_data={"batch": "reval2", "cnpj_raiz": "2",
                                                  "website": "https://sitemail.example.com"})
        d2.lead_email = "sitemail@example.com"
        d2.lead_phone = "5583888887777"
        test_session.add_all([d1, d2])
        test_session.add_all([
            BrContato(cnpj_raiz="1", tipo="email", valor="cadastral@x.com",
                      source="receita", confidence="public_found", status="active"),
            BrContato(cnpj_raiz="1", tipo="phone", valor="5583999990000",
                      source="site", confidence="public_found", status="active", validated=True),
            BrContato(cnpj_raiz="2", tipo="email", valor="sitemail@example.com",
                      source="site", confidence="public_found", status="active"),
        ])
        await test_session.commit()

        summary = await app_mod._revalidate_seed_leads(test_session)
        await test_session.commit()
        assert summary["checked"] == 2
        assert summary["emails_cleared"] == 1 and summary["phones_cleared"] == 1
        assert summary["websites_cleared"] == 1
        d1 = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == d1.id))).scalar_one()
        d2 = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == d2.id))).scalar_one()
        assert d1.lead_email == "cadastral@x.com" and d1.lead_phone == "5583999990000"
        assert (d1.extra_data or {}).get("website") == "https://cadast.example.com"
        assert d2.lead_email == "" and d2.lead_phone == ""
        assert (d2.extra_data or {}).get("website") in ("", None)

    async def test_seed_discovers_website_for_record_without_site(self, test_session, monkeypatch):
        import aios.dashboard.app as app_mod
        import aios.tools.br_enrich as br_enrich_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Discover Site Org")
        await test_session.commit()
        test_session.add(BrEmpresa(
            cnpj_raiz="40000004", razao_social="DISCOVER SITE LTDA", porte="DEMAIS",
            situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
            municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
            website="", capital_social_cents=1000, natureza_juridica="2062"))
        test_session.add(BrContato(
            cnpj_raiz="40000004", tipo="phone", valor="5583999990000",
            source="receita", confidence="public_found", status="active"))
        await test_session.commit()

        razao = "DISCOVER SITE LTDA"
        cnpj = "40000004"
        muni = "JOAO PESSOA"
        phone = "5583999990000"
        html = f"<html><title>{razao}</title> CNPJ {cnpj} {muni} telefone {phone}</html>"

        async def _fake_page(razao, cnpj14="", email="", deadline=None, municipio="", phones=None, **_kw):
            return {"url": "https://discover-site.example.com/", "html": html}

        monkeypatch.setattr(br_enrich_mod, "_discover_website_page", _fake_page)

        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="discov1",
        )
        await test_session.commit()
        assert len(seeded) == 1
        row = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == seeded[0]["lead_id"])
        )).scalar_one()
        assert row.lead_phone == "5583999990000"
        assert row.lead_email == ""

    async def test_crm_gate_prospect_contacts(self, test_session):
        """Gate: prospect deals accept only validated-base contacts via
        crm_update_deal (Receita email / verified-site email / validated
        phone) — LLM-invented contacts are dropped, llm_confidence persists."""
        from aios.core.br_empresas import BrContato
        from aios.core.tools import ToolEngine

        org = await _org(test_session, "Gate Org")
        await test_session.commit()
        d1 = CrmDeal(org_id=org.id, lead_name="GATED", stage="prospection",
                     source="lead_finder", extra_data={"cnpj_raiz": "50000005"})
        d2 = CrmDeal(org_id=org.id, lead_name="SITE ONLY", stage="prospection",
                     source="lead_finder", extra_data={"cnpj_raiz": "60000006"})
        test_session.add_all([d1, d2])
        test_session.add_all([
            BrContato(cnpj_raiz="50000005", tipo="email", valor="ok@x.com",
                      source="receita", confidence="public_found", status="active"),
            BrContato(cnpj_raiz="50000005", tipo="email", valor="site@x.com",
                      source="site", confidence="public_found", status="active"),
            BrContato(cnpj_raiz="50000005", tipo="phone", valor="5583999990000",
                      source="site", confidence="public_found", status="active", validated=True),
            BrContato(cnpj_raiz="50000005", tipo="phone", valor="5583888887777",
                      source="receita", confidence="public_found", status="active"),
            BrContato(cnpj_raiz="60000006", tipo="email", valor="onlysite@x.com",
                      source="site", confidence="public_found", status="active"),
        ])
        await test_session.commit()
        d1_id, d2_id = d1.id, d2.id

        eng = ToolEngine(["crm_update_deal"], org_id=org.id)
        tool = eng.tools["crm_update_deal"]
        tool._org_id = org.id

        # Receita email + validated phone (national format) accepted; llm_confidence persists.
        r1 = await tool.run(deal_id=d1_id, lead_email="ok@x.com",
                            lead_phone="(83) 99999-0000", llm_confidence=7)
        assert r1["ok"] is True and "ignored_fields" not in r1
        # Invented email + unvalidated phone dropped.
        r2 = await tool.run(deal_id=d1_id, lead_email="invented@x.com",
                            lead_phone="5583888887777")
        assert r2["ignored_fields"] == ["lead_email", "lead_phone"]
        # Site email accepted when the site is verified (validated contato exists).
        r3 = await tool.run(deal_id=d1_id, lead_email="site@x.com")
        assert r3["ok"] is True and "ignored_fields" not in r3
        # Site email on a raiz with no verified site: dropped.
        r4 = await tool.run(deal_id=d2_id, lead_email="onlysite@x.com")
        assert r4["ignored_fields"] == ["lead_email"]

        test_session.expire_all()
        f1 = await test_session.get(CrmDeal, d1_id)
        f2 = await test_session.get(CrmDeal, d2_id)
        assert f1.lead_email == "site@x.com" and f1.lead_phone == "(83) 99999-0000"
        assert (f1.extra_data or {}).get("llm_confidence") == 7
        assert f2.lead_email in ("", None)

    async def test_crm_gate_passthrough_non_prospect(self, test_session):
        from aios.core.tools import ToolEngine

        org = await _org(test_session, "Gate Pass Org")
        await test_session.commit()
        d = CrmDeal(org_id=org.id, lead_name="NORMAL", stage="mql", source="manual",
                    extra_data={})
        test_session.add(d)
        await test_session.commit()
        did = d.id
        eng = ToolEngine(["crm_update_deal"], org_id=org.id)
        tool = eng.tools["crm_update_deal"]
        tool._org_id = org.id
        r = await tool.run(deal_id=did, lead_email="anyone@x.com")
        assert r["ok"] is True and "ignored_fields" not in r
        test_session.expire_all()
        f = await test_session.get(CrmDeal, did)
        assert f.lead_email == "anyone@x.com"

    async def test_seed_hides_unvalidated_phone(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Seed Phone Org")
        await test_session.commit()
        test_session.add(BrEmpresa(
            cnpj_raiz="22222222", razao_social="PHONE ONLY LTDA", porte="DEMAIS",
            situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
            municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
            website="https://phoneonly.example.com",
        ))
        test_session.add(BrContato(
            cnpj_raiz="22222222", tipo="phone", valor="5583999990000",
            source="receita", confidence="public_found", status="active", validated=None,
        ))
        # seedable via cadastral email; website stays hidden (no validated proof)
        test_session.add(BrContato(
            cnpj_raiz="22222222", tipo="email", valor="phoneonly@x.com",
            source="receita", confidence="public_found", status="active",
        ))
        await test_session.commit()
        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="seedphone1",
        )
        await test_session.commit()
        assert len(seeded) == 1

    async def test_seed_ranking_dedupe_and_ei_exclusion(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Seed Rank Org")
        await test_session.commit()

        def _emp(raiz, razao, capital, natureza="2062"):
            return BrEmpresa(
                cnpj_raiz=raiz, razao_social=razao, porte="DEMAIS", situacao="ATIVA",
                situacao_codigo="02", is_active=True, uf="PB", municipio="JOAO PESSOA",
                cnae_principal="4120-4/00", cnaes_secundarios=[], website="",
                capital_social_cents=capital, natureza_juridica=natureza,
            )

        test_session.add_all([
            _emp("33333333", "AAA MICRO LTDA", 0),
            _emp("44444444", "ZZZ GRANDE LTDA", 999_999_999),
            _emp("55555555", "99999999 MARIA PESSOA", 999_999_999_999, natureza="2135"),
            _emp("66666666", "12.345.678 FULANO SILVA", 888_888_888, natureza="2062"),
        ])
        for raiz, em in (("33333333", "aaa@x.com"), ("44444444", "zzz@x.com"),
                         ("55555555", "maria@x.com"), ("66666666", "fulano@x.com")):
            test_session.add(BrContato(cnpj_raiz=raiz, tipo="email", valor=em, source="receita",
                                       confidence="public_found", status="active"))
        await test_session.commit()

        first = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=1, batch="rank1")
        await test_session.commit()
        # capital desc beats alphabetical (AAA would win alphabetically)
        assert [x["cnpj_raiz"] for x in first] == ["44444444"]

        second = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="rank2")
        await test_session.commit()
        # 44444444 deduped globally by raiz; EI empresas (5555 natureza, 6666 razao) excluded
        assert [x["cnpj_raiz"] for x in second] == ["33333333"]

    async def test_prospect_status_phases(self, test_session):
        import json as _json

        import aios.dashboard.app as app_mod
        from aios.db.models import Conversation, Message
        from aios.tools.leads import LEAD_SOURCE

        org = await _org(test_session, "Status Org")
        agent = Agent(org_id=org.id, name="Orch", agent_type="orchestrator", status="active")
        test_session.add(agent)
        await test_session.commit()
        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id))

        r0 = _json.loads((await app_mod.leads_prospect_status(req, batch="nope-batch")).body)
        assert r0["phase"] == "searching" and r0["total"] == 0 and r0["pct"] == 10

        d1 = CrmDeal(org_id=org.id, lead_name="L1", stage="prospection", source=LEAD_SOURCE,
                     agent_id=agent.id, extra_data={"batch": "statustest", "cnpj_raiz": "11111111",
                                                     "enriched_at": "2026-12-19T00:00:00"})
        d2 = CrmDeal(org_id=org.id, lead_name="L2", stage="prospection", source=LEAD_SOURCE,
                     agent_id=agent.id, extra_data={"batch": "statustest", "cnpj_raiz": "22222222"})
        other = CrmDeal(org_id=org.id, lead_name="OTHER", stage="prospection", source=LEAD_SOURCE,
                        agent_id=agent.id, extra_data={"batch": "otherbatch"})
        test_session.add_all([d1, d2, other])
        await test_session.commit()

        r1 = _json.loads((await app_mod.leads_prospect_status(req, batch="statustest")).body)
        assert r1["phase"] == "enriching" and r1["total"] == 2 and r1["enriched"] == 1 and r1["pct"] == 50

        d2.extra_data = {"batch": "statustest", "cnpj_raiz": "22222222", "enriched_at": "2026-12-19T00:01:00"}
        conv = Conversation(org_id=org.id, agent_id=agent.id, channel="web",
                            external_id="leads-decode:statustest")
        test_session.add(conv)
        await test_session.flush()
        test_session.add(Message(conversation_id=conv.id, role="assistant",
                                 content="lote pronto para revisão", org_id=org.id))
        await test_session.commit()

        r2 = _json.loads((await app_mod.leads_prospect_status(req, batch="statustest")).body)
        assert r2["phase"] == "done" and r2["pct"] == 100 and r2["eta_seconds"] == 0

    async def test_seed_city_exact_and_spe_deprioritized(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Geo Org")
        await test_session.commit()

        def _emp(raiz, razao, mun, capital):
            return BrEmpresa(cnpj_raiz=raiz, razao_social=razao, porte="DEMAIS", situacao="ATIVA",
                             situacao_codigo="02", is_active=True, uf="PB", municipio=mun,
                             cnae_principal="4120-4/00", cnaes_secundarios=[], website="",
                             capital_social_cents=capital, natureza_juridica="2062")

        test_session.add_all([
            _emp("10101010", "BIG JP OPERANTE LTDA", "JOAO PESSOA", 5000),
            _emp("20202020", "MEGA PROJETO JP SPE LTDA", "JOAO PESSOA", 999_999_999),
            _emp("30303030", "PEQUENA SOUSA LTDA", "SOUSA", 100),
        ])
        for raiz, em in (("10101010", "big@x.com"), ("20202020", "spe@x.com"), ("30303030", "sousa@x.com")):
            test_session.add(BrContato(cnpj_raiz=raiz, tipo="email", valor=em, source="receita",
                                       confidence="public_found", status="active"))
        await test_session.commit()

        # geographic accuracy: Sousa query never returns JP companies
        sousa = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="Sousa", qty=5, batch="geotest-sousa")
        await test_session.commit()
        assert {x["cnpj_raiz"] for x in sousa} == {"30303030"}

        # similar names: operating JP company ranks before the SPE vehicle
        jp1 = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=1, batch="geotest-jp1")
        await test_session.commit()
        assert [x["cnpj_raiz"] for x in jp1] == ["10101010"]
        jp2 = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="geotest-jp2")
        await test_session.commit()
        assert {x["cnpj_raiz"] for x in jp2} == {"20202020"}  # SPE still seedable, just last

    async def test_seed_hides_website_without_validated_proof(self, test_session):
        import aios.dashboard.app as app_mod
        from aios.core.br_empresas import BrContato, BrEmpresa

        org = await _org(test_session, "Web Gate Org")
        await test_session.commit()
        test_session.add_all([
            BrEmpresa(cnpj_raiz="15151515", razao_social="SEM PROVA LTDA", porte="DEMAIS",
                      situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
                      municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
                      website="https://homonym.example.com", capital_social_cents=100,
                      natureza_juridica="2062"),
            BrEmpresa(cnpj_raiz="16161616", razao_social="COM PROVA LTDA", porte="DEMAIS",
                      situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
                      municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
                      website="https://real.example.com", capital_social_cents=100,
                      natureza_juridica="2062"),
        ])
        test_session.add_all([
            BrContato(cnpj_raiz="15151515", tipo="email", valor="a@x.com", source="receita",
                      confidence="public_found", status="active"),
            BrContato(cnpj_raiz="16161616", tipo="whatsapp", valor="5583999998888", source="site",
                      confidence="public_found", status="active", validated=True),
            BrContato(cnpj_raiz="16161616", tipo="email", valor="b@x.com", source="receita",
                      confidence="public_found", status="active"),
        ])
        await test_session.commit()
        seeded = await app_mod._seed_prospect_deals(
            test_session, org.id, "agent-1", area="construtoras", uf="PB",
            municipio="João Pessoa", qty=5, batch="webgate1")
        await test_session.commit()
        by_raiz = {x["cnpj_raiz"]: x for x in seeded}
        assert set(by_raiz) == {"15151515", "16161616"}
        rows = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.org_id == org.id))).scalars().all()
        webs = {(d.extra_data or {}).get("cnpj_raiz"): (d.extra_data or {}).get("website") for d in rows}
        assert webs["15151515"] == ""  # stored domain without validated proof: never displayed
        assert webs["16161616"] == "https://real.example.com"

    async def test_prospect_route_persists_seeded_deals(self, test_session, monkeypatch):
        """Regression 2026-12-19: seeded path never committed -> deals rolled
        back on session close, batch stuck in 'searching' forever."""
        from contextlib import asynccontextmanager

        import aios.dashboard.app as app_mod
        import aios.tasks.queue as queue_mod
        from aios.core.br_empresas import BrContato, BrEmpresa
        from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend

        org = await _org(test_session, "Route Org")
        agent = Agent(org_id=org.id, name="Orch", agent_type="orchestrator", status="active", llm_config={"model": "test-model"})
        test_session.add(agent)
        test_session.add(BrEmpresa(
            cnpj_raiz="12121212", razao_social="ROUTE SEED LTDA", porte="DEMAIS",
            situacao="ATIVA", situacao_codigo="02", is_active=True, uf="PB",
            municipio="JOAO PESSOA", cnae_principal="4120-4/00", cnaes_secundarios=[],
            website="", capital_social_cents=5000, natureza_juridica="2062"))
        test_session.add(BrContato(cnpj_raiz="12121212", tipo="email", valor="route@x.com",
                                   source="receita", confidence="public_found", status="active"))
        await test_session.commit()

        @asynccontextmanager
        async def _fake_db_session(org_id=None):
            yield SQLAlchemyBackend(test_session)

        async def _fake_enqueue_job(name, payload=None, **kw):
            return None

        monkeypatch.setattr(app_mod, "db_session", _fake_db_session)
        monkeypatch.setattr(queue_mod, "enqueue_job", _fake_enqueue_job)
        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id, user_id=""))
        resp = await app_mod.leads_prospect(
            req, area=["construtoras"], cnae="", uf="PB", municipio_preset="",
            municipio="João Pessoa", porte="", qty=2, notes="")
        assert resp.status_code == 303
        await test_session.rollback()
        rows = (await test_session.execute(
            select(CrmDeal).where(CrmDeal.org_id == org.id))).scalars().all()
        mine = [d for d in rows if (d.extra_data or {}).get("cnpj_raiz") == "12121212"]
        assert len(mine) == 1 and mine[0].extra_data.get("seed") is True

    async def test_prospect_status_searching_eta_from_history(self, test_session):
        import json as _json
        from datetime import datetime, timedelta, timezone

        import aios.dashboard.app as app_mod
        from aios.db.models import Conversation, Message

        org = await _org(test_session, "ETA Org")
        agent = Agent(org_id=org.id, name="Orch", agent_type="orchestrator", status="active")
        test_session.add(agent)
        await test_session.commit()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        old_c = Conversation(org_id=org.id, agent_id=agent.id, channel="web",
                             external_id="leads-prospect:oldbatch")
        test_session.add(old_c)
        await test_session.flush()
        test_session.add_all([
            Message(conversation_id=old_c.id, role="user", content="go", org_id=org.id,
                    created_at=now - timedelta(minutes=30)),
            Message(conversation_id=old_c.id, role="assistant", content="done", org_id=org.id,
                    created_at=now - timedelta(minutes=26)),
        ])
        cur = Conversation(org_id=org.id, agent_id=agent.id, channel="web",
                           external_id="leads-prospect:curbatch")
        test_session.add(cur)
        await test_session.flush()
        test_session.add(Message(conversation_id=cur.id, role="user", content="go", org_id=org.id,
                                 created_at=now - timedelta(minutes=2)))
        await test_session.commit()

        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id))
        data = _json.loads((await app_mod.leads_prospect_status(req, batch="curbatch")).body)
        assert data["phase"] == "searching"
        assert 100 <= data["elapsed_seconds"] <= 160
        assert data["eta_seconds"] is not None and 60 <= data["eta_seconds"] <= 160

    def test_leads_template_has_prospect_progress_polling(self):
        from pathlib import Path

        html = Path("aios/dashboard/templates/leads.html").read_text(encoding="utf-8")
        assert "prospect-progress-bar" in html
        assert "/dashboard/leads/prospect-status?batch=" in html
        assert "setInterval(tick, 3000)" in html
        assert "prospect-done:" in html

    def test_leads_template_prospect_area_multiselect(self):
        from pathlib import Path

        html = Path("aios/dashboard/templates/leads.html").read_text(encoding="utf-8")
        assert 'type="checkbox" name="area"' in html
        assert "Escolha uma ou mais áreas" in html
        assert "llm_confidence" in html

    async def test_dashboard_delete_selected_only_own_org(self, test_session):
        import aios.dashboard.app as app_mod

        org = await _org(test_session, "Delete Org")
        other = await _org(test_session, "Other Org")
        await test_session.commit()
        a = await _lead_tool("save", org.id).run(name="A", email="a@x.com", icp=ICP, source_url="https://a.example/contact")
        b = await _lead_tool("save", org.id).run(name="B", email="b@x.com", icp=ICP, source_url="https://b.example/contact")
        foreign = await _lead_tool("save", other.id).run(name="F", email="f@x.com", icp=ICP, source_url="https://f.example/contact")

        req = types.SimpleNamespace(state=types.SimpleNamespace(org_id=org.id))
        await app_mod.leads_delete(
            req, ids=f"{a['lead']['lead_id']},{foreign['lead']['lead_id']}"
        )
        assert (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == a["lead"]["lead_id"])
        )).scalar_one_or_none() is None
        assert (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == b["lead"]["lead_id"])
        )).scalar_one() is not None
        assert (await test_session.execute(
            select(CrmDeal).where(CrmDeal.id == foreign["lead"]["lead_id"])
        )).scalar_one() is not None
