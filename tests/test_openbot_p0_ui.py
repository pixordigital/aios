"""P0 borrowed from OpenBot analysis: chat-first sidebar, Ctrl+K search,
needs-you home panel, marketplace, quiet routines, chat steps."""

import jwt
import pytest

from aios.config import settings
from aios.core.routine_quiet import is_quiet_result, strip_quiet_outputs


def _cookie_for(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": 0,
            "exp": 4102444800,  # 2100-01-01: far-future, tests only
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


async def _seed_org_chats(test_session, test_org):
    from aios.db.models import Agent, Conversation, Message, PendingAction

    agent = Agent(org_id=test_org.id, name="Zeca Vendas", status="active")
    test_session.add(agent)
    await test_session.flush()
    conv = Conversation(
        org_id=test_org.id,
        agent_id=agent.id,
        channel="whatsapp",
        external_id="5511999999999",
        extra_data={"handover": {"status": "human"}},
    )
    test_session.add(conv)
    await test_session.flush()
    test_session.add(
        Message(
            conversation_id=conv.id,
            org_id=test_org.id,
            role="assistant",
            content="Proposta enviada para Empresa XYZ",
            tool_calls=[{"name": "crm_search"}],
        )
    )
    pending = PendingAction(
        org_id=test_org.id,
        agent_id=agent.id,
        conversation_id=conv.id,
        tool_name="crm_move_deal",
        tool_args={"stage": "closed_won"},
        context_summary="Mover deal da Empresa XYZ para ganho",
        status="pending",
    )
    test_session.add(pending)
    await test_session.commit()
    return agent, conv, pending


def test_quiet_result_exact_token_only():
    assert is_quiet_result("[[no-update]]")
    assert is_quiet_result("  [SILENT]  ")
    assert not is_quiet_result("[[no-update]] e mais nada")
    assert not is_quiet_result("Relatório: [[no-update]]")
    assert not is_quiet_result("")
    assert not is_quiet_result(None)


def test_strip_quiet_outputs_keeps_keys():
    out = strip_quiet_outputs({"a": "[[no-update]]", "b": "relatório real", "c": None})
    assert out == {"a": "", "b": "relatório real", "c": None}


def test_render_event_instruction_offers_quiet_exit():
    from aios.tasks.jobs import render_event_instruction

    ev = type(
        "Ev",
        (),
        {"event_type": "crm.deal_created", "ts": "2026-12-12", "event_id": "e1", "payload": {}},
    )()
    text = render_event_instruction(ev)
    assert "[[no-update]]" in text


@pytest.mark.asyncio(loop_scope="function")
async def test_sidebar_chats_needs_you_and_pending_badge(
    async_client, test_session, test_org, test_user
):
    await _seed_org_chats(test_session, test_org)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    resp = await async_client.get("/dashboard/sidebar/chats")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["pending_approvals"] == 1
    assert len(data["chats"]) == 1
    chat = data["chats"][0]
    assert chat["agent_name"] == "Zeca Vendas"
    assert chat["needs_you"] is True
    assert "Empresa XYZ" in chat["preview"]


@pytest.mark.asyncio(loop_scope="function")
async def test_global_search_groups(async_client, test_session, test_org, test_user):
    _agent, _conv, _pending = await _seed_org_chats(test_session, test_org)
    from aios.db.models import Artifact, CrmDeal

    test_session.add(CrmDeal(org_id=test_org.id, lead_name="Empresa XYZ Ltda"))
    test_session.add(
        Artifact(
            org_id=test_org.id,
            filename="tabela-precos-2026.pdf",
            storage_path="/tmp/x",
        )
    )
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    by_agent = (await async_client.get("/dashboard/search?q=Zeca")).json()["results"]
    assert any(
        r["group"] == "Agentes" and "Zeca" in r["title"] for r in by_agent
    )

    by_deal = (await async_client.get("/dashboard/search?q=Empresa")).json()["results"]
    assert any(r["group"] == "CRM" for r in by_deal)

    by_file = (await async_client.get("/dashboard/search?q=tabela")).json()["results"]
    assert any(r["group"] == "Arquivos" for r in by_file)

    by_msg = (await async_client.get("/dashboard/search?q=Proposta")).json()["results"]
    assert any(r["group"] == "Conversas" for r in by_msg)

    short = await async_client.get("/dashboard/search?q=a")
    assert short.json() == {"results": []}


@pytest.mark.asyncio(loop_scope="function")
async def test_marketplace_lists_presets_skills_connectors(
    async_client, test_session, test_org, test_user
):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    resp = await async_client.get("/dashboard/marketplace")
    assert resp.status_code == 200, resp.text
    assert "Time Comercial" in resp.text
    assert "/dashboard/agents/teams/preset-install" in resp.text
    assert "WhatsApp (Evolution)" in resp.text


@pytest.mark.asyncio(loop_scope="function")
async def test_home_needs_you_panel_both_modes(
    async_client, test_session, test_org, test_user
):
    await _seed_org_chats(test_session, test_org)
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    # Default view mode is "pro"; pin "simple" explicitly for the first assert.
    async_client.cookies.set("aios_view_mode", "simple")

    simple = await async_client.get("/dashboard/")
    assert simple.status_code == 200, simple.text
    assert "Precisa da sua aprovação" in simple.text
    assert "crm_move_deal" in simple.text

    async_client.cookies.set("aios_view_mode", "pro")
    pro = await async_client.get("/dashboard/")
    assert pro.status_code == 200, pro.text
    assert "Precisa de você" in pro.text
    assert "crm_move_deal" in pro.text
    assert "/dashboard/approvals/" in pro.text


@pytest.mark.asyncio(loop_scope="function")
async def test_conversation_detail_shows_collapsed_steps(
    async_client, test_session, test_org, test_user
):
    _agent, conv, _pending = await _seed_org_chats(test_session, test_org)
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    resp = await async_client.get(f"/dashboard/conversations/{conv.id}")
    assert resp.status_code == 200, resp.text
    assert "passo(s) do agente" in resp.text
    assert "crm_search" in resp.text
