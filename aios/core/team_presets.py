"""Sellable multi-agent team presets: install N agents (+ manager) and a team in one go.

Reuse-before-create keeps quota honest: members that already exist in the org
(same template agent_type, non-archived) are claimed instead of duplicated;
only the shortfall is created, and only after the plan quota check passes.
"""

from aios.templates import apply_template

# Defaults start with ONE agent per role; raise the count at install (or add
# a hired agent to the team later) only when demand needs a second pair of hands.
TEAM_PRESETS = [
    {"id": "comercial", "name": "Time Comercial", "strategy": "supervisor", "orchestrator_role": "sdr", "manager_role": "manager_sales",
     "roles": [{"template": "sdr", "label": "SDR", "default": 1, "min": 0, "max": 5}, {"template": "closer", "label": "Closer", "default": 1, "min": 1, "max": 3}, {"template": "manager_sales", "label": "Gerente de Vendas", "default": 1, "min": 1, "max": 1}]},
    {"id": "sdr_team", "name": "Time de SDRs", "strategy": "round_robin", "orchestrator_role": "sdr", "manager_role": "manager_sales",
     "roles": [{"template": "sdr", "label": "SDR", "default": 1, "min": 1, "max": 5}, {"template": "manager_sales", "label": "Gerente de Vendas", "default": 1, "min": 1, "max": 1}]},
    {"id": "closer_team", "name": "Time de Closers", "strategy": "supervisor", "orchestrator_role": "closer", "manager_role": "manager_sales",
     "roles": [{"template": "closer", "label": "Closer", "default": 1, "min": 1, "max": 5}, {"template": "manager_sales", "label": "Gerente de Vendas", "default": 1, "min": 1, "max": 1}]},
    {"id": "suporte", "name": "Time de Suporte", "strategy": "supervisor", "orchestrator_role": "support", "manager_role": "manager",
     "roles": [{"template": "support", "label": "Suporte", "default": 1, "min": 1, "max": 5}, {"template": "manager", "label": "Gerente", "default": 1, "min": 1, "max": 1}]},
    {"id": "cs", "name": "Time de CS", "strategy": "supervisor", "orchestrator_role": "customer_success", "manager_role": "manager_cs",
     "roles": [{"template": "customer_success", "label": "CS", "default": 1, "min": 1, "max": 5}, {"template": "manager_cs", "label": "Gerente de CS", "default": 1, "min": 1, "max": 1}]},
    {"id": "engenharia", "name": "Time de Engenharia", "strategy": "hierarchical", "orchestrator_role": "frontend", "manager_role": "manager_dev",
     "roles": [{"template": "frontend", "label": "Frontend", "default": 1, "min": 0, "max": 3}, {"template": "backend", "label": "Backend", "default": 1, "min": 0, "max": 3}, {"template": "data_analyst", "label": "Analista de Dados", "default": 1, "min": 0, "max": 3}, {"template": "manager_dev", "label": "Gerente de Dev", "default": 1, "min": 1, "max": 1}]},
    {"id": "produto", "name": "Time de Produto", "strategy": "hierarchical", "orchestrator_role": "data_analyst", "manager_role": "manager_data",
     "roles": [{"template": "data_analyst", "label": "Analista de Produto", "default": 1, "min": 0, "max": 3}, {"template": "data_scientist", "label": "Cientista de Dados", "default": 1, "min": 0, "max": 3}, {"template": "manager_data", "label": "Gerente de Dados", "default": 1, "min": 1, "max": 1}]},
    {"id": "media", "name": "Time de Mídia", "strategy": "supervisor", "orchestrator_role": "media_manager", "manager_role": "media_manager",
     "roles": [{"template": "media_manager", "label": "Gerente de Mídia", "default": 1, "min": 1, "max": 1}, {"template": "content_strategist", "label": "Estrategista de Conteúdo", "default": 1, "min": 0, "max": 3}, {"template": "content_producer", "label": "Produtor de Conteúdo", "default": 1, "min": 0, "max": 5}, {"template": "market_intelligence", "label": "Inteligência de Mercado", "default": 1, "min": 0, "max": 3}]},
]

_PRESETS_BY_ID = {p["id"]: p for p in TEAM_PRESETS}

# Human first names for preset-created agents ("Ana — SDR"), like a real team
# roster. Uniqueness is per org on the full name; pool exhaustion falls back
# to the numbered form ("SDR 7"), which still guarantees a free name.
FIRST_NAMES = [
    "Ana", "Bruno", "Carla", "Diego", "Elisa", "Felipe", "Gabriela", "Hugo",
    "Isabela", "João Pedro", "Larissa", "Lucas", "Mariana", "Mateus",
    "Natália", "Pedro", "Rafael", "Renata", "Thiago", "Vanessa", "Yasmin",
    "Caio", "Beatriz", "Rodrigo",
]


def _next_agent_name(label: str, taken_names: set[str]) -> str:
    for first in FIRST_NAMES:
        candidate = f"{first} — {label}"
        if candidate not in taken_names:
            return candidate
    suffix = 1
    while f"{label} {suffix}" in taken_names:
        suffix += 1
    return f"{label} {suffix}"


def get_preset(preset_id) -> dict | None:
    return _PRESETS_BY_ID.get(preset_id)


def _clamped_count(role: dict, counts: dict, *, force_min_one: bool = False) -> int:
    raw = (counts or {}).get(role["template"], role["default"])
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = int(role["default"])
    n = max(int(role["min"]), min(int(role["max"]), n))
    if force_min_one:
        n = max(1, n)
    return n


async def install_team_preset(org_id: str, preset_id: str, counts: dict[str, int]) -> dict:
    preset = get_preset(preset_id)
    if preset is None:
        raise ValueError("preset invalido")
    counts = counts or {}

    from sqlalchemy import func, select

    from aios.db import backend as _backend
    from aios.db.models import Agent, Organization, Team, team_agents

    async with _backend.db_session() as db:
        # ── validation phase: nothing is created before every check passes ──
        existing_team = (
            await db.execute(select(Team).where(Team.org_id == org_id, Team.name == preset["name"]))
        ).scalars().first()
        if existing_team is not None:
            raise ValueError("team exists")

        org_agents = (
            await db.execute(select(Agent).where(Agent.org_id == org_id).order_by(Agent.created_at.asc(), Agent.name.asc()))
        ).scalars().all()
        taken_names = {a.name for a in org_agents}
        # Pool by reuse key: specific agent_types match by type; generic types
        # (custom/manager/orchestrator) match ONLY preset-created agents carrying
        # extra_data.role == template key. Without this a CS install would claim
        # any unrelated custom agent, a sales manager any dev manager.
        generic_types = {"custom", "manager", "orchestrator"}
        reusable: dict[str, list] = {}
        for a in org_agents:
            if (a.status or "") == "archived":
                continue
            marker_role = (a.extra_data or {}).get("role")
            key = marker_role or (
                f"unmarked:{a.agent_type}" if a.agent_type in generic_types else a.agent_type
            )
            reusable.setdefault(key, []).append(a)

        # plan members in role order: reuse key match, else create
        plan: list[tuple[dict, object | None, dict]] = []  # (role, agent|None, tpl)
        claimed: set[str] = set()
        for role in preset["roles"]:
            tpl = apply_template(role["template"])
            want_type = tpl.get("agent_type", role["template"])
            want_key = role["template"] if want_type in generic_types else want_type
            n = _clamped_count(role, counts, force_min_one=(role["template"] == preset["manager_role"]))
            for _ in range(n):
                candidate = next((a for a in reusable.get(want_key, []) if a.id not in claimed), None)
                if candidate is not None:
                    claimed.add(candidate.id)
                    plan.append((role, candidate, tpl))
                else:
                    plan.append((role, None, tpl))

        # quota, same source as aios/api/agents.py create_agent
        from aios.config import PLANS, settings

        needed = sum(1 for _, agent, _ in plan if agent is None)
        org = await db.get(Organization, org_id)
        plan_name = ((org.extra_data or {}).get("plan", "free") if org else "free")
        if not settings.internal_mode and plan_name not in ("unlimited",):
            limits = PLANS.get(plan_name, PLANS["free"])
            max_agents: int = limits.get("max_agents", 2)
            existing_cnt = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
            if existing_cnt + needed > max_agents:
                raise ValueError(f"quota max_agents {max_agents} for {plan_name}")

        # ── create phase ──
        members: list[tuple[str, object]] = []  # (role template, agent) in priority order
        created_names: list[str] = []
        reused_names: list[str] = []
        for role, agent, tpl in plan:
            if agent is not None:
                reused_names.append(agent.name)
                members.append((role["template"], agent))
                continue
            name = _next_agent_name(role["label"], taken_names)
            taken_names.add(name)
            agent = Agent(
                org_id=org_id,
                name=name,
                agent_type=tpl.get("agent_type", role["template"]),
                system_prompt=tpl.get("system_prompt", ""),
                llm_config=dict(tpl.get("llm_config") or {}),
                tools=list(tpl.get("tools") or []),
                memory_config=dict(tpl.get("memory_config") or {}),
                governance_config={**(tpl.get("governance_config") or {}), "hitl_enabled": True, "autonomous": True},
                status="active",
                extra_data={"preset": preset_id, "role": role["template"]},
            )
            db.add(agent)
            created_names.append(name)
            members.append((role["template"], agent))
        if created_names:
            await db.flush()

        def _first(role_template: str):
            return next((a for t, a in members if t == role_template), None)

        orchestrator = _first(preset["orchestrator_role"]) or (members[0][1] if members else None)
        manager = _first(preset["manager_role"])
        team = Team(
            org_id=org_id,
            name=preset["name"],
            routing_strategy=preset["strategy"],
            orchestrator_agent_id=orchestrator.id if orchestrator else None,
            manager_agent_id=manager.id if manager else None,
            handoff_config={
                "enabled": True,
                "manager_handles": ["coordination", "escalation", "quality_review"],
                "auto_escalate": True,
                "handoff_chain": "orchestrator->manager->agent",
            },
            extra_data={"preset": preset_id, "sellable": True},
        )
        db.add(team)
        await db.flush()
        team_id = str(team.id)
        for priority, (_, agent) in enumerate(members):
            await db.execute(team_agents.insert().values(team_id=team.id, agent_id=agent.id, priority=priority))
        await db.commit()

    return {
        "team_id": team_id,
        "team_name": preset["name"],
        "members": len(members),
        "created_agents": created_names,
        "reused_agents": reused_names,
    }
