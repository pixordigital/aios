"""Hire substrate, localized names, locale resolver, Slack name addressing."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from aios.core.team_presets import (
    agent_call_name,
    build_localized_names,
    hire_team_member,
    install_team_preset,
    normalize_name_key,
)
from aios.db.models import Agent, Conversation, OrganizationMembership, PendingAction, Team, User


def test_normalize_and_call_name():
    assert agent_call_name("João Pedro — SDR") == "João Pedro"
    assert agent_call_name("Ana") == "Ana"
    assert normalize_name_key("João") == normalize_name_key("joao")
    assert normalize_name_key("  ANA ") == "ana"


def test_build_localized_names_avoids_team_collisions_per_locale():
    taken = {"pt": {normalize_name_key("Ana")}, "en": {normalize_name_key("James")}, "es": set()}
    names = build_localized_names({"pt": "SDR", "en": "SDR", "es": "SDR"}, taken)
    assert names["pt"]["call"] == "Bruno"
    assert names["en"]["call"] == "Mary"
    assert names["es"]["call"] == "Carlos"
    assert names["pt"]["full"] == "Bruno — SDR"
    # taken sets mutated for the next hire in the same team
    assert normalize_name_key("Bruno") in taken["pt"]


@pytest.mark.asyncio(loop_scope="function")
async def test_install_localizes_names(test_db_session, test_org):
    await install_team_preset(test_org.id, "sdr_team", {"sdr": 2})
    sdrs = [
        a for a in (await test_db_session.execute(
            select(Agent).where(Agent.org_id == test_org.id)
        )).scalars().all()
        if (a.extra_data or {}).get("role") == "sdr"
    ]
    assert [a.name for a in sdrs] == ["Ana — SDR", "Bruno — SDR"]
    assert sdrs[0].extra_data["names"]["en"] == {"call": "James", "full": "James — SDR"}
    assert sdrs[0].extra_data["names"]["es"]["call"] == "Carlos"
    assert sdrs[1].extra_data["names"]["en"]["call"] == "Mary"


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_adds_member_with_unique_localized_names(test_db_session, test_org):
    installed = await install_team_preset(test_org.id, "sdr_team", {})
    result = await hire_team_member(
        test_org.id, installed["team_id"], "sdr",
        requested_by="owner-1", justification="fila crescendo", locale="pt",
    )
    # Install consumed Ana/James/Carlos (SDR) and Bruno/Mary/Lucía (manager);
    # per-locale team uniqueness is across ALL members, manager included.
    assert result["name"] == "Carla — SDR"
    assert result["names"]["en"] == {"call": "John", "full": "John — SDR"}
    agent = await test_db_session.get(Agent, result["agent_id"])
    assert agent.status == "active"
    assert agent.extra_data["hire_justification"] == "fila crescendo"
    team = await test_db_session.get(Team, installed["team_id"])
    assert len(team.agents) == 3


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_rejects_duplicate_call_name_in_team(test_db_session, test_org):
    installed = await install_team_preset(test_org.id, "sdr_team", {})
    with pytest.raises(ValueError, match="name taken"):
        await hire_team_member(
            test_org.id, installed["team_id"], "sdr",
            justification="x", custom_call_name="Ana", locale="pt",
        )


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_custom_name_sets_current_locale(test_db_session, test_org):
    installed = await install_team_preset(test_org.id, "sdr_team", {})
    result = await hire_team_member(
        test_org.id, installed["team_id"], "sdr",
        justification="x", custom_call_name="Zachary", locale="en",
    )
    assert result["names"]["en"]["call"] == "Zachary"
    assert result["name"] == "Carla — SDR"  # canonical pt auto-generated (Ana+manager Bruno taken)


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_role_max_blocks(test_db_session, test_org):
    installed = await install_team_preset(test_org.id, "sdr_team", {})
    with pytest.raises(ValueError, match="max reached"):
        await hire_team_member(
            test_org.id, installed["team_id"], "manager_sales", justification="x",
        )


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_quota_blocks(test_db_session, test_org, monkeypatch):
    from aios.config import settings
    from aios.core.team_presets import create_hire_proposal

    monkeypatch.setattr(settings, "internal_mode", False)
    test_org.extra_data = {"plan": "free"}  # max_agents=2
    await test_db_session.commit()
    installed = await install_team_preset(test_org.id, "sdr_team", {})  # fills quota (2)
    with pytest.raises(ValueError, match="quota"):
        await hire_team_member(
            test_org.id, installed["team_id"], "sdr", justification="x",
        )
    # Proposal creation is evidence-only; execution (hire) is what quota blocks.
    proposal = await create_hire_proposal(
        test_org.id, installed["team_id"], "sdr", justification="precisa de reforço",
    )
    assert proposal["id"]


@pytest.mark.asyncio(loop_scope="function")
async def test_hire_proposal_dedupes_pending(test_db_session, test_org):
    from aios.core.team_presets import create_hire_proposal

    installed = await install_team_preset(test_org.id, "sdr_team", {})
    first = await create_hire_proposal(
        test_org.id, installed["team_id"], "sdr", justification="fila alta",
    )
    second = await create_hire_proposal(
        test_org.id, installed["team_id"], "sdr", justification="fila alta 2",
    )
    assert first["deduped"] is False
    assert second["deduped"] is True
    assert second["id"] == first["id"]
    rows = (await test_db_session.execute(
        select(PendingAction).where(PendingAction.org_id == test_org.id)
    )).scalars().all()
    assert len(rows) == 1
    assert rows[0].tool_name == "hire_team_member"
    assert rows[0].status == "pending"
    assert len(rows[0].context_summary) <= 100


@pytest.mark.asyncio(loop_scope="function")
async def test_resolve_locale_chain(test_db_session, test_org):
    from aios.core.org_settings import resolve_locale

    test_org.extra_data = {"default_locale": "es"}
    await test_db_session.commit()
    user = User(email="loc@example.com", hashed_password="x", org_id=test_org.id, role="admin")
    test_db_session.add(user)
    await test_db_session.flush()
    member = OrganizationMembership(user_id=user.id, org_id=test_org.id, role="admin", locale="en")
    test_db_session.add(member)
    await test_db_session.commit()

    assert await resolve_locale(test_org.id, str(user.id), test_db_session) == "en"
    assert await resolve_locale(test_org.id, "unknown-user", test_db_session) == "es"
    assert await resolve_locale(test_org.id, None, test_db_session) == "es"


def _fake_agent(aid, name, atype="sdr", names=None, status="active"):
    return SimpleNamespace(
        id=aid, name=name, agent_type=atype, status=status,
        extra_data={"names": names} if names else {},
        system_prompt="", org_id="o1",
    )


def _team_orch(agents):
    from aios.core.orchestrator import TeamOrchestrator

    team = SimpleNamespace(
        id="t1", routing_strategy="supervisor", manager_agent_id="mgr",
        orchestrator_agent_id="ana", extra_data={}, org_id="o1",
    )
    return TeamOrchestrator(team, agents)


def _roster():
    mgr = _fake_agent("mgr", "Roberto — Gerente de Vendas", "manager_sales", {
        "en": {"call": "Robert", "full": "Robert — Sales Manager"},
        "es": {"call": "Roberto", "full": "Roberto — Gerente de Ventas"},
    })
    ana = _fake_agent("ana", "Ana — SDR", "sdr", {
        "en": {"call": "Mary", "full": "Mary — SDR"},
        "es": {"call": "Lucía", "full": "Lucía — SDR"},
    })
    bruno = _fake_agent("bruno", "Bruno — SDR", "sdr")
    return mgr, ana, bruno


def test_parse_delegation_pt_and_en():
    orch = _team_orch(list(_roster()))
    parsed = orch._parse_name_address("Roberto, dá pesquisar concorrentes para Ana")
    assert parsed["kind"] == "delegate"
    assert parsed["worker"].id == "ana"
    assert parsed["task"] == "pesquisar concorrentes"

    parsed_en = orch._parse_name_address("Robert give research competitors to Mary")
    assert parsed_en["kind"] == "delegate"
    assert parsed_en["worker"].id == "ana"


def test_parse_manager_generic_and_fallthrough():
    orch = _team_orch(list(_roster()))
    generic = orch._parse_name_address("Roberto, como você está?")
    assert generic["kind"] == "manager"
    # Mid-text mention, no delegation verb: normal routing decides.
    assert orch._parse_name_address("a Ana ligou hoje cedo") is None
    assert orch._parse_name_address("preciso de ajuda com preços") is None


def test_parse_unknown_worker_clarifies():
    orch = _team_orch(list(_roster()))
    parsed = orch._parse_name_address("Roberto dá ligar para Zé")
    assert parsed["kind"] == "clarify"
    assert "Ana" in parsed["text"] and "Bruno" in parsed["text"]


def test_parse_ambiguous_call_name_clarifies():
    mgr, ana, bruno = _roster()
    ana2 = _fake_agent("ana2", "Ana — Closer", "closer")
    orch = _team_orch([mgr, ana, bruno, ana2])
    parsed = orch._parse_name_address("Roberto dá ligar para Ana")
    assert parsed["kind"] == "clarify"


def test_parse_archived_worker_not_addressable():
    mgr, ana, bruno = _roster()
    ana.status = "archived"
    orch = _team_orch([mgr, ana, bruno])
    parsed = orch._parse_name_address("Roberto dá ligar para Ana")
    assert parsed["kind"] == "clarify"


@pytest.mark.asyncio(loop_scope="function")
async def test_claim_pins_conversation_owner(test_db_session, test_org):
    installed = await install_team_preset(test_org.id, "sdr_team", {"sdr": 2})
    team = await test_db_session.get(Team, installed["team_id"])
    conv = Conversation(
        org_id=test_org.id, channel="slack", channel_connection_id="c1", external_id="U1",
    )
    test_db_session.add(conv)
    await test_db_session.commit()

    from aios.core.orchestrator import TeamOrchestrator

    orch = TeamOrchestrator(team, list(team.agents))
    sdrs = [a for a in team.agents if (a.extra_data or {}).get("role") == "sdr"]
    first = await orch._claim_conversation_owner(str(conv.id), sdrs[0], test_db_session)
    assert str(first.id) == str(sdrs[0].id)
    # Pin wins without force; explicit delegation force reassigns.
    again = await orch._claim_conversation_owner(str(conv.id), sdrs[1], test_db_session)
    assert str(again.id) == str(sdrs[0].id)
    forced = await orch._claim_conversation_owner(
        str(conv.id), sdrs[1], test_db_session, force=True,
    )
    assert str(forced.id) == str(sdrs[1].id)


def test_decide_team_scale_hysteresis():
    from aios.core.autoscaling import decide_team_scale

    assert decide_team_scale(False, 2, 1, 5) == ("none", 0)
    assert decide_team_scale(True, 0, 1, 5) == ("sustain", 1)
    assert decide_team_scale(True, 2, 1, 5) == ("propose", 0)
    assert decide_team_scale(True, 5, 5, 5) == ("at_max", 6)
