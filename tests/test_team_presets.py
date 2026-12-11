"""Team presets: one-click install of multi-agent teams (N of same type)."""

import pytest
from sqlalchemy import func, select

from aios.core.team_presets import get_preset, install_team_preset
from aios.dashboard.app import _tool_conflicts
from aios.db.models import Agent, Team, team_agents


def test_preset_defaults_start_with_one_per_role():
    """Start with one agent per role; hire more only on demand (counts stay
    adjustable at install, maxes unchanged)."""
    from aios.core.team_presets import TEAM_PRESETS

    for preset in TEAM_PRESETS:
        for role in preset["roles"]:
            assert role["default"] == 1, (preset["id"], role["template"])


@pytest.mark.asyncio(loop_scope="function")
async def test_install_sdr_team_creates_n_same_type_agents(test_db_session, test_org):
    result = await install_team_preset(test_org.id, "sdr_team", {"sdr": 3})

    assert result["team_name"] == "Time de SDRs"
    assert result["members"] == 4
    assert len(result["created_agents"]) == 4
    # Real-world roster names, unique per org (never "SDR 1/2/3").
    assert result["created_agents"][:3] == ["Ana — SDR", "Bruno — SDR", "Carla — SDR"]
    assert len(set(result["created_agents"])) == 4
    assert result["reused_agents"] == []

    team = (
        await test_db_session.execute(select(Team).where(Team.org_id == test_org.id))
    ).scalars().one()
    assert team.id == result["team_id"]
    assert team.routing_strategy == "round_robin"
    assert (team.extra_data or {}).get("preset") == "sdr_team"

    member_count = (
        await test_db_session.execute(
            select(func.count()).select_from(team_agents).where(team_agents.c.team_id == team.id)
        )
    ).scalar()
    assert member_count == 4

    agents = (
        await test_db_session.execute(select(Agent).where(Agent.org_id == test_org.id))
    ).scalars().all()
    assert len(agents) == 4
    sdr_type = get_preset("sdr_team")["roles"][0]
    from aios.templates import apply_template

    sdr_agent_type = apply_template(sdr_type["template"])["agent_type"]
    sdrs = [a for a in agents if a.agent_type == sdr_agent_type]
    assert len(sdrs) == 3
    assert len({a.id for a in sdrs}) == 3
    assert len({a.name for a in sdrs}) == 3
    assert all(a.status == "active" for a in agents)
    assert team.manager_agent_id is not None
    assert team.orchestrator_agent_id in {a.id for a in sdrs}


@pytest.mark.asyncio(loop_scope="function")
async def test_install_same_preset_twice_raises_exists(test_db_session, test_org):
    await install_team_preset(test_org.id, "sdr_team", {"sdr": 2})
    with pytest.raises(ValueError, match="team exists"):
        await install_team_preset(test_org.id, "sdr_team", {"sdr": 2})


@pytest.mark.asyncio(loop_scope="function")
async def test_install_unknown_preset_raises(test_db_session, test_org):
    with pytest.raises(ValueError, match="preset invalido"):
        await install_team_preset(test_org.id, "nope", {})


@pytest.mark.asyncio(loop_scope="function")
async def test_install_quota_creates_nothing(test_db_session, test_org, monkeypatch):
    from aios.config import settings

    monkeypatch.setattr(settings, "internal_mode", False)
    test_org.extra_data = {"plan": "free"}  # max_agents=2, preset needs 4
    await test_db_session.commit()

    with pytest.raises(ValueError, match="quota"):
        await install_team_preset(test_org.id, "sdr_team", {"sdr": 3})

    teams = (
        await test_db_session.execute(select(Team).where(Team.org_id == test_org.id))
    ).scalars().all()
    assert teams == []
    agents = (
        await test_db_session.execute(select(Agent).where(Agent.org_id == test_org.id))
    ).scalars().all()
    assert agents == []


@pytest.mark.asyncio(loop_scope="function")
async def test_install_cs_does_not_claim_unrelated_custom_agent(test_db_session, test_org):
    """customer_success template agent_type is generic 'custom': a pre-existing
    unmarked custom agent must NOT be reused as CS (wrong prompt/tools)."""
    stray = Agent(
        org_id=test_org.id, name="Random Custom", agent_type="custom",
        llm_config={"model": "test/model"}, system_prompt="unrelated", tools=[], status="active",
    )
    test_db_session.add(stray)
    await test_db_session.commit()

    result = await install_team_preset(test_org.id, "cs", {"customer_success": 2})

    assert result["members"] == 3  # 2 CS + manager_cs
    assert "Random Custom" not in result["reused_agents"]
    assert len(result["created_agents"]) == 3
    agents = (
        await test_db_session.execute(select(Agent).where(Agent.org_id == test_org.id))
    ).scalars().all()
    cs_agents = [
        a for a in agents
        if (a.extra_data or {}).get("role") == "customer_success"
    ]
    assert len(cs_agents) == 2 and stray not in cs_agents


@pytest.mark.asyncio(loop_scope="function")
async def test_preset_install_endpoint_redirects_and_creates_team(
    async_client, test_db_session, test_org, test_user
):
    """E2E: POST form -> 303 ?preset=1 and team+agents in DB."""
    import jwt as _jwt
    from datetime import datetime, timedelta, timezone

    from aios.config import settings

    tok = _jwt.encode(
        {"sub": test_user.id, "org": test_user.org_id, "type": "access",
         "iat": datetime.now(timezone.utc),
         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        settings.jwt_secret, algorithm=settings.jwt_algorithm,
    )
    async_client.cookies.set("aios_token", tok)

    r = await async_client.post(
        "/dashboard/agents/teams/preset-install",
        headers={"referer": "http://test/dashboard/agents/teams"},
        data={"preset_id": "sdr_team", "count__sdr": "2"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers.get("location", "").endswith("/dashboard/agents/teams?preset=1")

    team = (
        await test_db_session.execute(select(Team).where(Team.org_id == test_org.id))
    ).scalars().one()
    assert (team.extra_data or {}).get("preset") == "sdr_team"


def test_produto_preset_is_product_roles_not_data():
    """Regression: produto preset used data templates (data_analyst labeled
    'Analista de Produto' + data_scientist + manager_data) because product
    templates did not exist. Product and data are separate presets now."""
    produto = get_preset("produto")
    templates = [r["template"] for r in produto["roles"]]
    assert "data_scientist" not in templates
    assert "data_analyst" not in templates
    assert "manager_data" not in templates
    assert produto["manager_role"] == "manager_product"
    assert templates == [
        "manager_product", "technical_product_manager", "product_analyst",
        "product_designer", "user_researcher",
    ]

    dados = get_preset("dados")
    assert dados["name"] == "Time de Dados"
    assert dados["manager_role"] == "manager_data"
    assert [r["template"] for r in dados["roles"]] == [
        "data_analyst", "data_scientist", "manager_data",
    ]


@pytest.mark.asyncio(loop_scope="function")
async def test_install_produto_and_dados_creates_managed_teams(test_db_session, test_org):
    from aios.templates import apply_template

    prod = await install_team_preset(test_org.id, "produto", {})
    assert prod["team_name"] == "Time de Produto"
    assert prod["members"] == 5
    assert len(prod["created_agents"]) == 5

    dados = await install_team_preset(test_org.id, "dados", {})
    assert dados["team_name"] == "Time de Dados"
    assert dados["members"] == 3
    assert len(dados["created_agents"]) == 3

    teams = {
        t.name: t for t in (
            await test_db_session.execute(select(Team).where(Team.org_id == test_org.id))
        ).scalars().all()
    }
    for name, preset_id in (("Time de Produto", "produto"), ("Time de Dados", "dados")):
        preset = get_preset(preset_id)
        team = teams[name]
        members = (
            await test_db_session.execute(
                select(Agent).where(Agent.id.in_(
                    select(team_agents.c.agent_id).where(team_agents.c.team_id == team.id)
                ))
            )
        ).scalars().all()
        assert len(members) == len(preset["roles"])
        assert all(a.status == "active" for a in members)
        manager = next(a for a in members if a.id == team.manager_agent_id)
        assert manager.agent_type == apply_template(preset["manager_role"])["agent_type"]
        assert (manager.extra_data or {}).get("role") == preset["manager_role"]
        assert team.orchestrator_agent_id in {a.id for a in members}


def test_tool_conflicts_same_type_duplicate_is_allowed():
    tools = [["crm_create_deal"], ["crm_create_deal"]]
    assert _tool_conflicts(tools, ["sdr", "sdr"]) == []


def test_tool_conflicts_different_type_duplicate_conflicts():
    tools = [["crm_create_deal"], ["crm_create_deal"]]
    assert _tool_conflicts(tools, ["sdr", "closer"])
    # 1-arg back-compat (template global): any second holder conflicts.
    assert _tool_conflicts(tools)
