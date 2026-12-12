"""Public web chat: guest session, dispatch, polling isolation, daily cap."""

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from aios.api import public_chat
from aios.db.models import (
    Agent,
    ChannelConnection,
    Conversation,
    CrmDeal,
    Message,
    Organization,
)
from aios.tasks.jobs import (
    PUBLIC_ALLOW,
    _apply_public_allowlist,
    _extract_br_phone,
    _public_wa_text,
)


async def _pixor_conn(session, *, public=True, with_conn=True):
    org = Organization(name="Pixor", slug="pixor", extra_data={"plan": "unlimited"})
    session.add(org)
    await session.flush()
    conn = None
    if with_conn:
        conn = ChannelConnection(
            org_id=org.id, channel_type="web", label="Pixor Chat",
            config={"public_enabled": public} if public else {},
            is_active=True,
        )
        session.add(conn)
        await session.commit()
        await session.refresh(conn)
    return org, conn


def _patch_dispatch(monkeypatch, calls):
    async def _fake_dispatch(**kwargs):
        calls.append(kwargs)

    async def _fake_count(conn_id):
        return 1

    monkeypatch.setattr(public_chat, "dispatch_inbound", _fake_dispatch)
    monkeypatch.setattr(public_chat, "_daily_count", _fake_count)


@pytest.mark.asyncio
async def test_session_404_without_public_conn(async_client, test_db_session):
    resp = await async_client.post("/api/public/chat/session")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "chat indisponível"


@pytest.mark.asyncio
async def test_session_404_when_public_flag_off(async_client, test_db_session):
    await _pixor_conn(test_db_session, public=False)
    resp = await async_client.post("/api/public/chat/session")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_session_200_sets_guest_cookie(async_client, test_db_session):
    await _pixor_conn(test_db_session)
    resp = await async_client.post("/api/public/chat/session")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert uuid.UUID(body["guest_id"])  # valid uuid
    assert body["welcome"]
    assert body["name"] == "Pixor Chat"
    cookie = resp.headers.get("set-cookie", "")
    assert f"aios_guest={body['guest_id']}" in cookie
    assert "HttpOnly" in cookie


@pytest.mark.asyncio
async def test_session_reuses_existing_guest_header(async_client, test_db_session):
    await _pixor_conn(test_db_session)
    gid = str(uuid.uuid4())
    resp = await async_client.post(
        "/api/public/chat/session", headers={"X-Guest-Id": gid})
    assert resp.status_code == 200
    assert resp.json()["guest_id"] == gid


@pytest.mark.asyncio
async def test_post_message_401_without_guest(async_client, test_db_session, monkeypatch):
    await _pixor_conn(test_db_session)
    _patch_dispatch(monkeypatch, [])
    resp = await async_client.post("/api/public/chat/messages", json={
        "text": "oi", "client_msg_id": str(uuid.uuid4())})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "sessão necessária"


@pytest.mark.asyncio
async def test_post_message_202_dispatches_web(async_client, test_db_session, monkeypatch):
    _, conn = await _pixor_conn(test_db_session)
    calls = []
    _patch_dispatch(monkeypatch, calls)
    gid = str(uuid.uuid4())
    client_msg_id = str(uuid.uuid4())
    resp = await async_client.post(
        "/api/public/chat/messages",
        json={"text": "  quero saber preços  ", "src": "home-hero",
              "client_msg_id": client_msg_id},
        cookies={"aios_guest": gid},
    )
    assert resp.status_code == 202
    assert resp.json() == {"ok": True}
    assert len(calls) == 1
    call = calls[0]
    assert call["channel_type"] == "web"
    assert call["channel_connection_id"] == conn.id
    assert call["conversation_id"] == ""
    assert call["text"] == "quero saber preços"
    assert call["user_id"] == gid
    assert call["extra_data"]["source"] == "public_web"
    assert call["extra_data"]["guest_id"] == gid
    assert call["extra_data"]["msg_id"] == f"public:{client_msg_id}"
    assert call["extra_data"]["src"] == "home-hero"


@pytest.mark.asyncio
async def test_get_messages_isolation(async_client, test_db_session):
    org, conn = await _pixor_conn(test_db_session)
    gid1, gid2 = str(uuid.uuid4()), str(uuid.uuid4())
    base = datetime(2026, 12, 12, 12, 0, 0)
    for gid, text in ((gid1, "segredo da guest 1"), (gid2, "segredo da guest 2")):
        conv = Conversation(
            org_id=org.id, channel="web", channel_connection_id=conn.id,
            external_id=gid, extra_data={})
        test_db_session.add(conv)
        await test_db_session.flush()
        test_db_session.add(Message(
            conversation_id=conv.id, org_id=org.id, role="user",
            content=text, created_at=base))
        test_db_session.add(Message(
            conversation_id=conv.id, org_id=org.id, role="assistant",
            content=f"resposta: {text}", created_at=base + timedelta(minutes=1)))
    await test_db_session.commit()

    resp1 = await async_client.get(
        "/api/public/chat/messages", cookies={"aios_guest": gid1})
    assert resp1.status_code == 200
    texts1 = [m["content"] for m in resp1.json()]
    assert texts1 == ["segredo da guest 1", "resposta: segredo da guest 1"]

    resp2 = await async_client.get(
        "/api/public/chat/messages", cookies={"aios_guest": gid2})
    assert [m["content"] for m in resp2.json()] == [
        "segredo da guest 2", "resposta: segredo da guest 2"]

    # after_ts cursor: only newer rows for own guest
    resp3 = await async_client.get(
        "/api/public/chat/messages",
        params={"after_ts": (base + timedelta(seconds=30)).isoformat()},
        cookies={"aios_guest": gid1},
    )
    assert [m["content"] for m in resp3.json()] == ["resposta: segredo da guest 1"]

    # unknown guest: no conversation -> []
    resp4 = await async_client.get(
        "/api/public/chat/messages", cookies={"aios_guest": str(uuid.uuid4())})
    assert resp4.status_code == 200
    assert resp4.json() == []


@pytest.mark.asyncio
async def test_daily_cap_429_over_limit(async_client, test_db_session, monkeypatch):
    await _pixor_conn(test_db_session)
    calls = []
    _patch_dispatch(monkeypatch, calls)

    async def _over(conn_id):
        return public_chat.PUBLIC_CHAT_DAILY_CAP + 1

    monkeypatch.setattr(public_chat, "_daily_count", _over)
    resp = await async_client.post(
        "/api/public/chat/messages",
        json={"text": "oi", "client_msg_id": str(uuid.uuid4())},
        cookies={"aios_guest": str(uuid.uuid4())},
    )
    assert resp.status_code == 429
    assert "WhatsApp" in resp.json()["detail"]
    assert calls == []


@pytest.mark.asyncio
async def test_daily_cap_202_under_limit(async_client, test_db_session, monkeypatch):
    await _pixor_conn(test_db_session)
    calls = []
    _patch_dispatch(monkeypatch, calls)

    async def _under(conn_id):
        return public_chat.PUBLIC_CHAT_DAILY_CAP - 1

    monkeypatch.setattr(public_chat, "_daily_count", _under)
    resp = await async_client.post(
        "/api/public/chat/messages",
        json={"text": "oi", "client_msg_id": str(uuid.uuid4())},
        cookies={"aios_guest": str(uuid.uuid4())},
    )
    assert resp.status_code == 202
    assert len(calls) == 1


def test_extract_br_phone_cases():
    assert _extract_br_phone("meu número é (11) 98765-4321") == "5511987654321"
    assert _extract_br_phone("fala comigo no +55 11 98765-4321") == "5511987654321"
    assert _extract_br_phone("11987654321") == "5511987654321"
    assert _extract_br_phone("fixo (11) 3456-7890") == "551134567890"
    assert _extract_br_phone("5511987654321") == "5511987654321"
    assert _extract_br_phone("quero saber o preço, sem número") is None
    assert _extract_br_phone("pedido 12345") is None
    assert _extract_br_phone("") is None


def test_public_allowlist():
    rt = SimpleNamespace(_allowed_tools="__all__")
    _apply_public_allowlist(rt, {"source": "public_web"})
    assert rt._allowed_tools == PUBLIC_ALLOW

    rt2 = SimpleNamespace(_allowed_tools="__all__")
    _apply_public_allowlist(rt2, {"source": "whatsapp"})
    assert rt2._allowed_tools == "__all__"

    rt3 = SimpleNamespace(_allowed_tools={"web_search", "shell_exec"})
    _apply_public_allowlist(rt3, {"source": "public_web"})
    assert rt3._allowed_tools == {"web_search"}

    rt4 = SimpleNamespace(_allowed_tools="__all__")
    _apply_public_allowlist(rt4, None)
    assert rt4._allowed_tools == "__all__"


@pytest.mark.asyncio
async def test_inbound_backstop_creates_deal_and_allowlists(
    test_db_session, monkeypatch
):
    """_process_inbound_once with a public_web turn carrying a phone:
    deal created + noted + conv stamped BEFORE the (faked) agent runs,
    and the runtime the agent ran on carries only PUBLIC_ALLOW."""
    import json

    import aios.core.owner_notify as owner_notify_mod
    import aios.tasks.jobs as jobs_mod
    from sqlalchemy import select

    org = Organization(name="Pixor", slug="pixor", extra_data={"plan": "unlimited"})
    test_db_session.add(org)
    await test_db_session.flush()
    agent = Agent(
        org_id=org.id, name="Orchestrator Business", agent_type="custom",
        llm_config={"model": "test/model"}, system_prompt="p", tools=[],
        governance_config={"autonomous": False},
    )
    test_db_session.add(agent)
    await test_db_session.flush()
    conn = ChannelConnection(
        org_id=org.id, channel_type="web", label="Pixor Chat",
        config={"public_enabled": True}, is_active=True, agent_id=agent.id,
    )
    test_db_session.add(conn)
    await test_db_session.commit()

    class _Runtime:
        instances = []

        def __init__(self, agent_, *a, **kw):
            self.agent = agent_
            self._allowed_tools = "__all__"
            self.__class__.instances.append(self)

        async def run(self, conversation_id, text, db=None):
            return "oi! em que posso ajudar?"

    monkeypatch.setattr("aios.core.agent.AgentRuntime", _Runtime)

    delivered = []

    async def _fake_deliver(ctx, conn_id, conv_id, text_, extra_data="{}"):
        delivered.append(text_)

    monkeypatch.setattr(jobs_mod, "deliver_message", _fake_deliver)

    notified = []

    async def _fake_owner(org_id, text_, **kw):
        notified.append((org_id, text_))
        return {"ok": True}

    monkeypatch.setattr(owner_notify_mod, "deliver_owner", _fake_owner)

    gid = str(uuid.uuid4())
    extra = {
        "source": "public_web", "guest_id": gid,
        "msg_id": f"public:{uuid.uuid4()}", "src": "home",
    }
    await jobs_mod._process_inbound_once(
        None, "web", conn.id, "",
        "oi, meu whatsapp é (11) 98765-4321, quero saber preços",
        gid, json.dumps(extra),
    )

    # allowlist applied to the direct runtime
    assert _Runtime.instances
    assert _Runtime.instances[0]._allowed_tools == PUBLIC_ALLOW

    # backstop deal: phone normalized, excerpt noted, conv stamped
    deals = (await test_db_session.execute(
        select(CrmDeal).where(CrmDeal.org_id == org.id))).scalars().all()
    assert len(deals) == 1
    deal = deals[0]
    assert deal.lead_phone.replace("+", "").replace(" ", "") == "5511987654321"
    assert "[webchat]" in (deal.extra_data or {}).get("notes", "")
    assert "98765-4321" in (deal.extra_data or {}).get("notes", "")

    conv = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid)
    )).scalars().first()
    assert conv.extra_data["deal_id"] == deal.id
    assert conv.extra_data["crm_phone"] == "5511987654321"

    # owner notified about the new lead; reply still delivered
    assert notified and "5511987654321" in notified[0][1]
    assert delivered == ["oi! em que posso ajudar?"]


def test_public_wa_text_shape():
    txt = _public_wa_text("Oi, quero saber sobre agentes de IA para vendas")
    assert "site" in txt and "agentes de IA" in txt
    assert len(txt) < 1000 and "http" not in txt
    # all-caps visitor text must not trip the anti-ban caps guard
    loud = _public_wa_text("QUERO SABER SOBRE AGENTES")
    assert loud == loud.lower() or loud.upper() != loud


def test_public_allow_excludes_send_whatsapp():
    # Immediate WhatsApp continuation is server-sent by the backstop;
    # as a tool it would HITL-block, so guests must never reach it.
    assert "send_whatsapp" not in PUBLIC_ALLOW
    assert "crm_create_deal" not in PUBLIC_ALLOW
    assert "notify_human" not in PUBLIC_ALLOW
