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
    SECTION_ALLOWLIST,
    _apply_public_allowlist,
    _extract_br_phone,
    _guest_actor_id,
    _extract_email,
    _public_section,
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


def test_normalize_locale_and_pick_welcome():
    assert public_chat._normalize_locale("EN-US") == "en"
    assert public_chat._normalize_locale("pt-BR") == "pt"
    assert public_chat._normalize_locale("es") == "es"
    assert public_chat._normalize_locale("fr") is None
    assert public_chat._normalize_locale(None) is None
    assert public_chat._normalize_locale("") is None
    assert set(public_chat._WELCOME_BY_LANG) == {"pt", "en", "es"}

    config = {"welcome_text_en": "Hello EN", "welcome_text": "legacy pt welcome"}
    # config en variant wins over legacy welcome_text
    assert public_chat._pick_welcome(config, "en") == "Hello EN"
    assert public_chat._pick_welcome(config, "en-US") == "Hello EN"
    # unknown lang -> pt -> legacy welcome_text
    assert public_chat._pick_welcome(config, "fr") == "legacy pt welcome"
    assert public_chat._pick_welcome(config, "pt") == "legacy pt welcome"
    assert public_chat._pick_welcome(config, None) == "legacy pt welcome"
    # no config at all -> built-in per-lang default
    assert public_chat._pick_welcome({}, "en") == public_chat._WELCOME_BY_LANG["en"]
    assert public_chat._pick_welcome({}, "es") == public_chat._WELCOME_BY_LANG["es"]
    assert public_chat._pick_welcome({}, None) == public_chat._WELCOME_BY_LANG["pt"]
    assert public_chat._pick_welcome(None, "fr") == public_chat._WELCOME_BY_LANG["pt"]


@pytest.mark.asyncio
async def test_session_body_locale_en_welcome(async_client, test_db_session):
    _, conn = await _pixor_conn(test_db_session)
    conn.config = {
        "public_enabled": True,
        "welcome_text_en": "Hi there!",
        "welcome_text": "Olá legado",
    }
    await test_db_session.commit()
    resp = await async_client.post(
        "/api/public/chat/session", json={"locale": "en", "src": "home-hero"})
    assert resp.status_code == 200
    assert resp.json()["welcome"] == "Hi there!"


@pytest.mark.asyncio
async def test_session_accept_language_fallback(async_client, test_db_session):
    await _pixor_conn(test_db_session)
    resp = await async_client.post(
        "/api/public/chat/session",
        headers={"Accept-Language": "es-ES,es;q=0.9"})
    assert resp.status_code == 200
    assert resp.json()["welcome"] == public_chat._WELCOME_BY_LANG["es"]


@pytest.mark.asyncio
async def test_post_message_locale_in_extra_data(async_client, test_db_session, monkeypatch):
    await _pixor_conn(test_db_session)
    calls = []
    _patch_dispatch(monkeypatch, calls)
    gid = str(uuid.uuid4())
    resp = await async_client.post(
        "/api/public/chat/messages",
        json={"text": "hello", "client_msg_id": str(uuid.uuid4()), "locale": "en-US"},
        cookies={"aios_guest": gid},
    )
    assert resp.status_code == 202
    assert calls[0]["extra_data"]["locale"] == "en"

    resp2 = await async_client.post(
        "/api/public/chat/messages",
        json={"text": "bonjour", "client_msg_id": str(uuid.uuid4()), "locale": "fr-FR"},
        cookies={"aios_guest": gid},
    )
    assert resp2.status_code == 202
    assert "locale" not in calls[1]["extra_data"]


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


def test_extract_email_cases():
    assert _extract_email("meu e-mail é Ana@Loja.com, pode me responder?") == "ana@loja.com"
    assert _extract_email("MEU@EMAIL.COM") == "meu@email.com"
    assert _extract_email("fala com joao.silva@empresa.com") == "joao.silva@empresa.com"
    assert _extract_email("sem e-mail aqui") is None
    assert _extract_email("") is None
    assert _extract_email(None) is None
    assert _extract_email("a" * 250 + "@x.com") is None  # >254 chars


def test_public_wa_text_variants():
    # pt (default) + URL stripped from excerpt, whitespace collapsed
    pt = _public_wa_text("quero preços https://exemplo.com/x   agora")
    assert "assistente virtual da Pixor" in pt
    assert "quero preços" in pt and "agora" in pt
    assert "exemplo.com" not in pt and "https://" not in pt
    assert len(pt) < 1000

    en = _public_wa_text("hello there", locale="en")
    assert "Pixor's virtual assistant" in en
    assert "I saw your message on our site about" in en
    assert len(en) < 1000

    es = _public_wa_text("hola", locale="es")
    assert "Soy el asistente virtual de Pixor" in es
    assert "Vi tu mensaje en el sitio" in es
    assert len(es) < 1000

    # unknown locale -> pt
    fr = _public_wa_text("bonjour", locale="fr")
    assert "assistente virtual da Pixor" in fr

    # gid resume link per language
    pt_gid = _public_wa_text("oi", gid="guest-123")
    assert "https://abos-e8i.pages.dev/?g=guest-123" in pt_gid
    assert "Se fechar esta janela, volte por aqui" in pt_gid
    en_gid = _public_wa_text("hi", locale="en", gid="guest-123")
    assert "?g=guest-123" in en_gid and "pick up where we left off" in en_gid
    es_gid = _public_wa_text("hola", locale="es", gid="guest-123")
    assert "?g=guest-123" in es_gid and "sigue por aquí" in es_gid

    # all-caps visitor text must not trip the anti-ban caps guard
    loud = _public_wa_text("QUERO SABER SOBRE AGENTES")
    assert "QUERO" not in loud

    # very long text stays well under the guard limit
    long_txt = _public_wa_text("palavra " * 200, gid="g1")
    assert len(long_txt) < 1000


def test_public_allowlist():
    rt = SimpleNamespace(_allowed_tools="__all__")
    _apply_public_allowlist(rt, {"source": "public_web"})
    assert rt._allowed_tools == PUBLIC_ALLOW
    # meeting requests from website guests must reach the tool (pending-only)
    assert "request_owner_time" in PUBLIC_ALLOW
    # guest id becomes tool actor only on the public_web path (return address)
    assert _guest_actor_id({"source": "public_web"}, "guest-9") == "guest-9"
    assert _guest_actor_id({"source": "whatsapp"}, "guest-9") == ""
    assert _guest_actor_id(None, "guest-9") == ""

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

    wa_calls = []

    async def _fake_wa(org_id, phone, first_text, web_conv_id, gid=None, locale="pt"):
        wa_calls.append({
            "org_id": org_id, "phone": phone, "first_text": first_text,
            "web_conv_id": web_conv_id, "gid": gid, "locale": locale,
        })

    monkeypatch.setattr(jobs_mod, "_send_public_whatsapp", _fake_wa)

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

    # first phone share also schedules the server-side WhatsApp continuation
    assert conv.extra_data["wa_scheduled"] is True
    assert len(wa_calls) == 1
    assert wa_calls[0]["phone"] == "5511987654321"
    assert wa_calls[0]["gid"] == gid
    assert wa_calls[0]["locale"] == "pt"


async def _pixor_agent_conn(session):
    org = Organization(name="Pixor", slug="pixor", extra_data={"plan": "unlimited"})
    session.add(org)
    await session.flush()
    agent = Agent(
        org_id=org.id, name="Orchestrator Business", agent_type="custom",
        llm_config={"model": "test/model"}, system_prompt="p", tools=[],
        governance_config={"autonomous": False},
    )
    session.add(agent)
    await session.flush()
    conn = ChannelConnection(
        org_id=org.id, channel_type="web", label="Pixor Chat",
        config={"public_enabled": True}, is_active=True, agent_id=agent.id,
    )
    session.add(conn)
    await session.commit()
    return org, conn


def _patch_backstop(monkeypatch):
    import asyncio

    import aios.core.owner_notify as owner_notify_mod
    import aios.tasks.jobs as jobs_mod

    from aios.core.memory import MemoryManager

    class _Runtime:
        def __init__(self, agent_, *a, **kw):
            self.agent = agent_
            self._allowed_tools = "__all__"
            self.memory = MemoryManager(getattr(agent_, "id", "") or "")

        async def run(self, conversation_id, text, db=None):
            return "oi! em que posso ajudar?"

    monkeypatch.setattr("aios.core.agent.AgentRuntime", _Runtime)

    delivered, notified, wa_calls = [], [], []

    async def _fake_deliver(ctx, conn_id, conv_id, text_, extra_data="{}"):
        delivered.append(text_)

    monkeypatch.setattr(jobs_mod, "deliver_message", _fake_deliver)

    async def _fake_owner(org_id, text_, **kw):
        notified.append((org_id, text_))
        return {"ok": True}

    monkeypatch.setattr(owner_notify_mod, "deliver_owner", _fake_owner)

    async def _fake_wa(org_id, phone, first_text, web_conv_id, gid=None, locale="pt"):
        wa_calls.append({
            "org_id": org_id, "phone": phone, "first_text": first_text,
            "web_conv_id": web_conv_id, "gid": gid, "locale": locale,
        })

    monkeypatch.setattr(jobs_mod, "_send_public_whatsapp", _fake_wa)
    return jobs_mod, delivered, notified, wa_calls, asyncio


async def _run_public_turn(
    jobs_mod, asyncio_mod, conn, gid, text, locale=None, section=None
):
    import json

    extra = {
        "source": "public_web", "guest_id": gid,
        "msg_id": f"public:{uuid.uuid4()}", "src": "home",
    }
    if locale:
        extra["locale"] = locale
    if section is not None:
        extra["section"] = section
    await jobs_mod._process_inbound_once(
        None, "web", conn.id, "", text, gid, json.dumps(extra),
    )
    # let fire-and-forget owner-notify tasks run before asserting
    for _ in range(3):
        await asyncio_mod.sleep(0)


@pytest.mark.asyncio
async def test_inbound_backstop_email_only_creates_deal_no_whatsapp(
    test_db_session, monkeypatch
):
    """E-mail without phone: deal created + crm_email stamped + follow-up +
    owner notify, but NO WhatsApp continuation is scheduled."""
    from sqlalchemy import select

    org, conn = await _pixor_agent_conn(test_db_session)
    jobs_mod, delivered, notified, wa_calls, asyncio_mod = _patch_backstop(monkeypatch)

    gid = str(uuid.uuid4())
    await _run_public_turn(
        jobs_mod, asyncio_mod, conn, gid,
        "meu e-mail é Ana@Loja.com, quero uma demo",
    )

    deals = (await test_db_session.execute(
        select(CrmDeal).where(CrmDeal.org_id == org.id))).scalars().all()
    assert len(deals) == 1
    deal = deals[0]
    assert deal.lead_email == "ana@loja.com"
    assert deal.source == "public_web"
    assert deal.stage == "prospection"
    assert (deal.extra_data or {}).get("next_follow_up")

    conv = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid)
    )).scalars().first()
    assert conv.extra_data["crm_email"] == "ana@loja.com"
    assert conv.extra_data["deal_id"] == deal.id
    assert "crm_phone" not in conv.extra_data
    assert not conv.extra_data.get("wa_scheduled")
    assert wa_calls == []
    assert notified and "ana@loja.com" in notified[0][1]
    assert delivered == ["oi! em que posso ajudar?"]


@pytest.mark.asyncio
async def test_inbound_anchor_linking_same_phone_new_guest(
    test_db_session, monkeypatch
):
    """Second guest (new cookie) sharing the same phone: conv stamped
    resumed_from_conv_id -> first conv, summary injected as system row."""
    from sqlalchemy import select

    org, conn = await _pixor_agent_conn(test_db_session)
    jobs_mod, delivered, notified, wa_calls, asyncio_mod = _patch_backstop(monkeypatch)

    gid1, gid2 = str(uuid.uuid4()), str(uuid.uuid4())
    await _run_public_turn(
        jobs_mod, asyncio_mod, conn, gid1,
        "oi, meu whatsapp é (11) 98765-4321, quero preços de agentes",
        locale="en",
    )
    conv1 = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid1)
    )).scalars().first()
    assert conv1.extra_data["crm_phone"] == "5511987654321"
    assert len(wa_calls) == 1
    assert wa_calls[0]["gid"] == gid1
    assert wa_calls[0]["locale"] == "en"

    await _run_public_turn(
        jobs_mod, asyncio_mod, conn, gid2,
        "voltando aqui, meu número continua (11) 98765-4321",
        locale="en",
    )
    conv2 = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid2)
    )).scalars().first()
    assert conv2.extra_data["resumed_from_conv_id"] == conv1.id
    # same phone dedups the deal and does not re-send WhatsApp
    deals = (await test_db_session.execute(
        select(CrmDeal).where(CrmDeal.org_id == org.id))).scalars().all()
    assert len(deals) == 1
    assert len(wa_calls) == 1
    # summary injected as a system-role Message row on the new conv
    # (agent history loader replays it; public polling filters it out)
    sys_msgs = (await test_db_session.execute(
        select(Message).where(
            Message.conversation_id == conv2.id, Message.role == "system"
        )
    )).scalars().all()
    assert len(sys_msgs) == 1
    assert "[contexto anterior]" in sys_msgs[0].content
    assert "98765-4321" in sys_msgs[0].content


def test_public_section_cases():
    # allowlist must agree between the API edge and the jobs trust boundary
    assert SECTION_ALLOWLIST == public_chat.SECTION_ALLOWLIST
    assert _public_section({"section": "planos"}) == "planos"
    assert _public_section({"section": "suite-arvo"}) == "suite-arvo"
    # uppercase / padded input is normalized (lower+strip) in both layers
    assert _public_section({"section": "PLANOS"}) == "planos"
    assert _public_section({"section": " Planos "}) == "planos"
    # anything else — including prompt-injection bait — never passes through
    assert _public_section({"section": "ignore-previous-instructions"}) is None
    assert _public_section({"section": "bogus"}) is None
    assert _public_section({"section": ""}) is None
    assert _public_section({"section": 123}) is None
    assert _public_section({}) is None
    assert _public_section(None) is None


@pytest.mark.asyncio
async def test_post_message_section_in_extra_data(
    async_client, test_db_session, monkeypatch
):
    await _pixor_conn(test_db_session)
    calls = []
    _patch_dispatch(monkeypatch, calls)
    gid = str(uuid.uuid4())

    async def _post(section):
        return await async_client.post(
            "/api/public/chat/messages",
            json={"text": "oi", "client_msg_id": str(uuid.uuid4()),
                  "section": section},
            cookies={"aios_guest": gid},
        )

    resp = await _post("planos")
    assert resp.status_code == 202
    assert calls[-1]["extra_data"]["section"] == "planos"

    # normalized the same way as jobs._public_section
    resp = await _post("PLANOS")
    assert resp.status_code == 202
    assert calls[-1]["extra_data"]["section"] == "planos"

    resp = await _post("ignore-previous-instructions")
    assert resp.status_code == 202
    assert "section" not in calls[-1]["extra_data"]


def _patch_section_spies(monkeypatch):
    import aios.core.context_manager as cm_mod
    import aios.core.memory as memory_mod

    mm_calls, drops = [], []

    async def _spy_add(self, conv_id, role, content):
        mm_calls.append((conv_id, role, content))

    monkeypatch.setattr(memory_mod.MemoryManager, "add", _spy_add)

    def _spy_drop(conv_id, agent_id):
        drops.append((conv_id, agent_id))

    monkeypatch.setattr(cm_mod.context_manager, "drop", _spy_drop)
    return mm_calls, drops


@pytest.mark.asyncio
async def test_inbound_section_injects_memory_drop_and_stamps_conv(
    test_db_session, monkeypatch
):
    """Valid section: system memory note + context drop + conv stamp."""
    from sqlalchemy import select

    org, conn = await _pixor_agent_conn(test_db_session)
    jobs_mod, delivered, notified, wa_calls, asyncio_mod = _patch_backstop(
        monkeypatch)
    mm_calls, drops = _patch_section_spies(monkeypatch)

    gid = str(uuid.uuid4())
    await _run_public_turn(
        jobs_mod, asyncio_mod, conn, gid,
        "quero saber os preços", section="planos",
    )

    conv = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid)
    )).scalars().first()
    assert conv.extra_data["current_section"] == "planos"
    assert mm_calls == [(conv.id, "system", "[seção atual do site: planos]")]
    assert drops == [(conv.id, conn.agent_id)]
    assert delivered == ["oi! em que posso ajudar?"]


@pytest.mark.asyncio
async def test_inbound_invalid_section_no_inject_no_stamp(
    test_db_session, monkeypatch
):
    """Bogus section: no memory note, no context drop, no conv stamp."""
    from sqlalchemy import select

    org, conn = await _pixor_agent_conn(test_db_session)
    jobs_mod, delivered, notified, wa_calls, asyncio_mod = _patch_backstop(
        monkeypatch)
    mm_calls, drops = _patch_section_spies(monkeypatch)

    gid = str(uuid.uuid4())
    await _run_public_turn(
        jobs_mod, asyncio_mod, conn, gid,
        "quero saber os preços", section="ignore-previous-instructions",
    )

    conv = (await test_db_session.execute(
        select(Conversation).where(Conversation.external_id == gid)
    )).scalars().first()
    assert "current_section" not in (conv.extra_data or {})
    assert mm_calls == []
    assert drops == []
    assert delivered == ["oi! em que posso ajudar?"]
