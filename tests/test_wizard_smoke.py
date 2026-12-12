"""Smoke: POST /dashboard/agents/save 422 validations + f328da5 org_id fix."""

import pytest
from httpx import AsyncClient
import jwt
from datetime import datetime, timedelta, timezone
from aios.config import settings

REF = {"referer": "http://test/dashboard/agents/new"}


def _cookie_for(user):
    tok = jwt.encode(
        {"sub": user.id, "org": user.org_id, "type": "access",
         "iat": datetime.now(timezone.utc),
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    return tok


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_invalid_agent_type_422(async_client: AsyncClient, test_session, test_org, test_user):
    tok = _cookie_for(test_user)
    async_client.cookies.set("aios_token", tok)
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "X", "agent_type": "bad_type", "system_prompt": "hello",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "4096", "tools": ""
    })
    assert r.status_code == 422
    assert "inv" in r.text.lower()


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_invalid_temperature_422(async_client: AsyncClient, test_session, test_org, test_user):
    tok = _cookie_for(test_user)
    async_client.cookies.set("aios_token", tok)
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "X", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o", "temperature": "5", "max_tokens": "4096", "tools": ""
    })
    assert r.status_code == 422


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_invalid_max_tokens_422(async_client: AsyncClient, test_session, test_org, test_user):
    tok = _cookie_for(test_user)
    async_client.cookies.set("aios_token", tok)
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "X", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o", "temperature": "0.7", "max_tokens": "10", "tools": ""
    })
    assert r.status_code == 422


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_invalid_tools_422(async_client: AsyncClient, test_session, test_org, test_user):
    tok = _cookie_for(test_user)
    async_client.cookies.set("aios_token", tok)
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "X", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o", "temperature": "0.7", "max_tokens": "4096", "tools": "tool_inexistente_xyz"
    })
    assert r.status_code == 422
    assert "tool" in r.text.lower()


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_org_id_fix_303(async_client: AsyncClient, test_session, test_org, test_user):
    """f328da5: org_id NameError must not 500 — valid create 303."""
    tok = _cookie_for(test_user)
    async_client.cookies.set("aios_token", tok)
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "Smoke OK", "agent_type": "custom", "system_prompt": "system smoke ok",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024", "tools": ""
    }, follow_redirects=False)
    assert r.status_code == 303
    # persisted
    from sqlalchemy import select
    from aios.db.models import Agent
    rows = (await test_session.execute(select(Agent).where(Agent.org_id == test_org.id))).scalars().all()
    assert any(a.name == "Smoke OK" for a in rows)


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_saves_hitl_discount_threshold(async_client: AsyncClient, test_session, test_org, test_user):
    """agent_save read request.form.get(...) directly, but Starlette's
    request.form is a coroutine -- every valid save raised AttributeError and
    500'd, so the discount threshold never reached governance_config at all."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "Smoke Threshold", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024",
        "tools": "", "hitl_discount_threshold": "25",
    }, follow_redirects=False)
    assert r.status_code == 303
    from sqlalchemy import select
    from aios.db.models import Agent
    agent = (await test_session.execute(
        select(Agent).where(Agent.name == "Smoke Threshold"))).scalars().first()
    assert agent is not None
    assert agent.governance_config["hitl_discount_threshold"] == 25


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_saves_routing_tiers(async_client: AsyncClient, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "Smoke Tiers", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024",
        "tools": "", "min_tier": "openai/gpt-4o-mini", "max_tier": "openai/gpt-4o",
    }, follow_redirects=False)
    assert r.status_code == 303
    from sqlalchemy import select
    from aios.db.models import Agent
    agent = (await test_session.execute(
        select(Agent).where(Agent.name == "Smoke Tiers"))).scalars().first()
    assert agent is not None
    assert agent.llm_config["min_tier"] == "openai/gpt-4o-mini"
    assert agent.llm_config["max_tier"] == "openai/gpt-4o"


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_omits_blank_or_invalid_routing_tiers(async_client: AsyncClient, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "Smoke Tiers Blank", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024",
        "tools": "", "min_tier": "", "max_tier": "evil/model",
    }, follow_redirects=False)
    assert r.status_code == 303
    from sqlalchemy import select
    from aios.db.models import Agent
    agent = (await test_session.execute(
        select(Agent).where(Agent.name == "Smoke Tiers Blank"))).scalars().first()
    assert agent is not None
    assert "min_tier" not in agent.llm_config
    assert "max_tier" not in agent.llm_config


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_clamps_hitl_discount_threshold(async_client: AsyncClient, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    await async_client.post("/dashboard/agents/save", headers=REF, data={
        "name": "Smoke Clamp", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024",
        "tools": "", "hitl_discount_threshold": "999",
    }, follow_redirects=False)
    from sqlalchemy import select
    from aios.db.models import Agent
    agent = (await test_session.execute(
        select(Agent).where(Agent.name == "Smoke Clamp"))).scalars().first()
    assert agent.governance_config["hitl_discount_threshold"] == 100


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_rejects_duplicate_agent_name(async_client: AsyncClient, test_session, test_org, test_user):
    """One name per org: second save with same name -> 422, no duplicate row."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    payload = {
        "name": "Smoke Dup", "agent_type": "custom", "system_prompt": "hi",
        "model": "openai/gpt-4o-mini", "temperature": "0.7", "max_tokens": "1024", "tools": "",
    }
    r1 = await async_client.post("/dashboard/agents/save", headers=REF, data=payload, follow_redirects=False)
    assert r1.status_code == 303
    r2 = await async_client.post("/dashboard/agents/save", headers=REF, data=payload, follow_redirects=False)
    assert r2.status_code == 422
    assert "nome" in r2.text.lower()
    from sqlalchemy import select, func
    from aios.db.models import Agent
    cnt = (await test_session.execute(
        select(func.count(Agent.id)).where(Agent.name == "Smoke Dup"))).scalar()
    assert cnt == 1


@pytest.mark.asyncio(loop_scope="function")
async def test_clone_twice_numbers_copies_instead_of_colliding(async_client: AsyncClient, test_session, test_org, test_user):
    """Legacy path: clone named 'X (copy)' twice would hit uq_agents_org_name;
    second clone must become '(copy 2)' instead of 500."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from sqlalchemy import select
    from aios.db.models import Agent

    src = Agent(org_id=test_org.id, name="Clone Source", agent_type="custom",
                llm_config={}, system_prompt="p", tools=[], status="active")
    test_session.add(src)
    await test_session.flush()
    src_id = str(src.id)
    await test_session.commit()

    for _ in range(2):
        r = await async_client.get(f"/dashboard/agents/{src_id}/clone", headers=REF, follow_redirects=False)
        assert r.status_code == 303

    names = (await test_session.execute(
        select(Agent.name).where(Agent.org_id == test_org.id, Agent.name.like("Clone Source%"))
    )).scalars().all()
    assert set(names) == {"Clone Source", "Clone Source (copy)", "Clone Source (copy 2)"}


@pytest.mark.asyncio(loop_scope="function")
async def test_voice_create_blocked_for_non_pixor_org(async_client: AsyncClient, test_session, test_org, test_user):
    # Voice agents are pixor-org only; test-org fixture must not create one.
    # (Duplicate-name 422 for pixor is covered in tests/test_voice_pixor_gate.py.)
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    payload = {"name": "Voice Dup", "agent_type": "sdr", "model": "openai/gpt-4o-mini",
               "voice": "pm_alex", "tts_model": "kokoro", "extra_prompt": "", "team_id": ""}
    r1 = await async_client.post("/dashboard/voice/create", headers=REF, data=payload, follow_redirects=False)
    assert r1.status_code == 404


@pytest.mark.asyncio(loop_scope="function")
async def test_agent_edit_shows_mode_shortcut_card(async_client: AsyncClient, test_session, test_org, test_user):
    """Agent page links its bound channels/teams; mode switch stays per-channel."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from aios.db.models import Agent, ChannelConnection, Team

    agent = Agent(org_id=test_org.id, name="Mode Shortcut Agent", agent_type="custom",
                  llm_config={}, system_prompt="p", tools=[], status="active")
    test_session.add(agent)
    await test_session.flush()
    agent_id = str(agent.id)
    team = Team(org_id=test_org.id, name="Shortcut Team", agents=[agent])
    ch = ChannelConnection(org_id=test_org.id, label="Shortcut Channel",
                           channel_type="web", agent_id=agent.id, is_active=True)
    test_session.add_all([team, ch])
    await test_session.commit()
    ch_id = str(ch.id)
    team_id = str(team.id)

    r = await async_client.get(f"/dashboard/agents/{agent_id}/edit")
    assert r.status_code == 200
    assert "Modo de uso" in r.text
    assert "Shortcut Channel" in r.text and f"/dashboard/channels/{ch_id}/edit" in r.text
    assert "Shortcut Team" in r.text and f"/dashboard/agents/teams/{team_id}/edit" in r.text
    assert "troca entre agente único e equipe é por canal" in r.text


@pytest.mark.asyncio(loop_scope="function")
async def test_agents_list_shows_mode_badges(async_client: AsyncClient, test_session, test_org, test_user):
    """List row shows Direto/Equipe badges so mode is visible without opening
    the agent (edit page keeps the detailed shortcut card)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from aios.db.models import Agent, ChannelConnection, Team

    agent = Agent(org_id=test_org.id, name="Badge Agent", agent_type="custom",
                  llm_config={}, system_prompt="p", tools=[], status="active")
    test_session.add(agent)
    await test_session.flush()
    team = Team(org_id=test_org.id, name="Badge Team", agents=[agent])
    ch = ChannelConnection(org_id=test_org.id, label="Badge Channel",
                           channel_type="web", agent_id=agent.id, is_active=True)
    test_session.add_all([team, ch])
    await test_session.commit()

    r = await async_client.get("/dashboard/agents")
    assert r.status_code == 200
    assert "Direto" in r.text
    assert "Equipe Badge Team" in r.text


@pytest.mark.asyncio(loop_scope="function")
async def test_agents_mode_endpoint_sets_org_setup(async_client: AsyncClient, test_session, test_org, test_user):
    """POST /dashboard/agents/mode flips org.extra_data.agent_mode."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/mode", headers=REF,
                                data={"mode": "multi"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers.get("location", "").endswith("/dashboard/agents/teams")
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("agent_mode") == "multi"
    # Bare GET (refresh after submit) redirects to the list, never 404.
    bare = await async_client.get("/dashboard/agents/mode", follow_redirects=False)
    assert bare.status_code == 303
    assert bare.headers.get("location", "").endswith("/dashboard/agents")
    # Page reflects active setup on the toggle.
    page = await async_client.get("/dashboard/agents")
    assert page.status_code == 200 and "Setup ativo" in page.text


@pytest.mark.asyncio(loop_scope="function")
async def test_agents_toggle_links_set_mode_via_get(async_client: AsyncClient, test_session, test_org, test_user):
    """Toggle is now plain GET links (no POST through the pages.dev proxy):
    Equipes -> /agents/teams?set_mode=multi lands on teams page in multi;
    Um agente -> /agents?set_mode=single flips back."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.get("/dashboard/agents/teams?set_mode=multi")
    assert r.status_code == 200
    # Teams page carries the same switch back to single-agent setup.
    assert "/dashboard/agents?set_mode=single" in r.text
    assert "/dashboard/agents/teams?set_mode=multi" in r.text
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("agent_mode") == "multi"
    r = await async_client.get("/dashboard/agents?set_mode=single")
    assert r.status_code == 200
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("agent_mode") == "single"
    assert "/dashboard/agents/teams?set_mode=multi" in r.text


@pytest.mark.asyncio(loop_scope="function")
async def test_channel_save_stores_both_bindings(async_client: AsyncClient, test_session, test_org, test_user):
    """Both setups coexist on one channel: agent_id + team_id both persist."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from sqlalchemy import select
    from aios.db.models import Agent, ChannelConnection, Team

    agent = Agent(org_id=test_org.id, name="Both Bind Agent", agent_type="custom",
                  llm_config={}, system_prompt="p", tools=[], status="active")
    test_session.add(agent)
    await test_session.flush()
    agent_id = str(agent.id)
    team = Team(org_id=test_org.id, name="Both Bind Team", agents=[agent])
    test_session.add(team)
    await test_session.flush()
    team_id = str(team.id)
    await test_session.commit()

    r = await async_client.post("/dashboard/channels/save", headers=REF, data={
        "label": "Both Bind Channel", "channel_type": "web",
        "agent_id": agent_id, "team_id": team_id,
    }, follow_redirects=False)
    assert r.status_code == 303
    ch = (await test_session.execute(
        select(ChannelConnection).where(ChannelConnection.label == "Both Bind Channel")
    )).scalars().one()
    assert ch.agent_id == agent_id and ch.team_id == team_id


@pytest.mark.asyncio(loop_scope="function")
async def test_teams_page_at_agents_teams_and_legacy_redirects(async_client: AsyncClient, test_session, test_org, test_user):
    """Canonical teams URL is /dashboard/agents/teams; old /dashboard/teams
    307-redirects there (was the 404 users hit from the agents menu)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.get("/dashboard/agents/teams")
    assert r.status_code == 200
    assert "Equipes especializadas" in r.text
    old = await async_client.get("/dashboard/teams", follow_redirects=False)
    assert old.status_code == 307
    assert old.headers.get("location", "").endswith("/dashboard/agents/teams")


@pytest.mark.asyncio(loop_scope="function")
async def test_switch_org_bare_redirects_to_org_path(async_client: AsyncClient, test_session, test_org, test_user):
    """Org-switcher form submits bare /switch-org?org_id= (was 404)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.get(f"/dashboard/switch-org?org_id={test_org.id}", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers.get("location", "").endswith(f"/dashboard/switch-org/{test_org.id}")


@pytest.mark.asyncio(loop_scope="function")
async def test_automation_run_detail_renders(async_client: AsyncClient, test_session, test_org, test_user):
    """Runs list 'Detalhe' link /automations/{wf}/run/{run} had no route (404)
    despite automation_run.html existing."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from aios.db.models import Workflow, WorkflowRun

    wf = Workflow(org_id=test_org.id, name="W", description="", timeout_seconds=120, status="active")
    test_session.add(wf)
    await test_session.flush()
    wf_id = str(wf.id)
    run = WorkflowRun(org_id=test_org.id, workflow_id=wf.id, status="done",
                      inputs={}, outputs={"ok": True}, node_status={})
    test_session.add(run)
    await test_session.flush()
    run_id = str(run.id)
    await test_session.commit()

    r = await async_client.get(f"/dashboard/automations/{wf_id}/run/{run_id}")
    assert r.status_code == 200
    assert run_id[:8] in r.text


@pytest.mark.asyncio(loop_scope="function")
async def test_simple_inbox_send_persists_attendant_message(async_client: AsyncClient, test_session, test_org, test_user):
    """Simple-inbox send form POSTed to /dashboard/conversations/{id}/message
    which had no route (404)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from sqlalchemy import select
    from aios.db.models import Conversation, Message

    conv = Conversation(org_id=test_org.id, channel="web")
    test_session.add(conv)
    await test_session.flush()
    conv_id = str(conv.id)
    await test_session.commit()

    r = await async_client.post(f"/dashboard/conversations/{conv_id}/message", headers=REF,
                                data={"content": "hello from human"}, follow_redirects=False)
    assert r.status_code == 303
    msgs = (await test_session.execute(
        select(Message).where(Message.conversation_id == conv_id)
    )).scalars().all()
    assert [m.content for m in msgs] == ["hello from human"]


@pytest.mark.asyncio(loop_scope="function")
async def test_automation_credential_create_persists_encrypted(async_client: AsyncClient, test_session, test_org, test_user):
    """Modal POST /dashboard/automations/credentials had no route (404)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    from sqlalchemy import select
    from aios.db.models import Credential

    r = await async_client.post("/dashboard/automations/credentials", headers=REF, data={
        "name": "Slack Hook", "cred_type": "bearer", "value": "secret-token-123",
    }, follow_redirects=False)
    assert r.status_code == 303
    cred = (await test_session.execute(
        select(Credential).where(Credential.org_id == test_org.id, Credential.name == "Slack Hook")
    )).scalars().one()
    assert cred.cred_type == "bearer"
    assert "secret-token-123" not in (cred.data_enc or "")


@pytest.mark.asyncio(loop_scope="function")
async def test_dashboard_responses_are_never_cached(async_client: AsyncClient, test_session, test_org, test_user):
    """Cache-Control: no-store on dashboard HTML and errors, so a transient
    deploy-window 404 cannot stick in a mobile browser (heuristic caching)."""
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    ok = await async_client.get("/dashboard/agents/teams")
    assert ok.status_code == 200
    assert ok.headers.get("cache-control") == "no-store"
    missing = await async_client.get("/dashboard/agents/teams-bogus-404test")
    assert missing.status_code == 404
    assert missing.headers.get("cache-control") == "no-store"


@pytest.mark.asyncio(loop_scope="function")
async def test_save_active_agent_without_model_422(async_client: AsyncClient, test_session, test_org, test_user):
    """Invariant: active requires a model. Editing an active agent with an
    empty picker pick is 422 and leaves the stored model untouched
    (archived/draft may stay modelless; owner assigns on unarchive)."""
    from aios.db.models import Agent
    agent = Agent(org_id=test_org.id, name="Active Guard", agent_type="custom",
                  system_prompt="x", llm_config={"model": "openai/gpt-4o"},
                  status="active")
    test_session.add(agent)
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "agent_id": agent.id, "name": "Active Guard", "agent_type": "custom",
        "system_prompt": "x", "model": "", "temperature": "0.7",
        "max_tokens": "4096", "tools": "",
    }, follow_redirects=False)
    await test_session.refresh(agent)
    assert r.status_code == 422, f"text={r.text[:300]} llm={agent.llm_config} status={agent.status}"
    assert agent.llm_config["model"] == "openai/gpt-4o"


@pytest.mark.asyncio(loop_scope="function")
async def test_save_archived_agent_without_model_stays_modelless(async_client: AsyncClient, test_session, test_org, test_user):
    """Archived edit with empty pick: saves fine, still archived, still no
    model key (no silent gpt-4o assignment from form defaults)."""
    from aios.db.models import Agent
    agent = Agent(org_id=test_org.id, name="Archived Guard", agent_type="custom",
                  system_prompt="old prompt", llm_config={"temperature": 0.7},
                  status="archived")
    test_session.add(agent)
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    r = await async_client.post("/dashboard/agents/save", headers=REF, data={
        "agent_id": agent.id, "name": "Archived Guard", "agent_type": "custom",
        "system_prompt": "new prompt", "model": "", "temperature": "0.7",
        "max_tokens": "4096", "tools": "",
    }, follow_redirects=False)
    assert r.status_code == 303
    await test_session.refresh(agent)
    assert agent.status == "archived"
    assert not (agent.llm_config or {}).get("model")
    assert agent.system_prompt == "new prompt"


@pytest.mark.asyncio(loop_scope="function")
async def test_wizard_create_duplicate_name_friendly_error(async_client: AsyncClient, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    payload = {"phone": "5511999999999", "vertical": "support"}
    r1 = await async_client.post("/dashboard/wizard/create", headers=REF, data=payload, follow_redirects=False)
    assert r1.status_code == 303
    r2 = await async_client.post("/dashboard/wizard/create", headers=REF, data=payload, follow_redirects=False)
    assert r2.status_code == 200
    assert "já existe" in r2.text.lower()
