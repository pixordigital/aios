"""Sellable multi-agent team presets: install N agents (+ manager) and a team in one go.

Reuse-before-create keeps quota honest: members that already exist in the org
(same template agent_type, non-archived) are claimed instead of duplicated;
only the shortfall is created, and only after the plan quota check passes.
"""

import unicodedata
from datetime import datetime, timedelta, timezone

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
    {"id": "suporte", "name": "Time de Suporte", "strategy": "supervisor", "orchestrator_role": "support", "manager_role": "manager_support",
     "roles": [{"template": "support", "label": "Suporte", "default": 1, "min": 1, "max": 5}, {"template": "manager_support", "label": "Gerente de Suporte", "default": 1, "min": 1, "max": 1}]},
    {"id": "cs", "name": "Time de CS", "strategy": "supervisor", "orchestrator_role": "customer_success", "manager_role": "manager_cs",
     "roles": [{"template": "customer_success", "label": "CS", "default": 1, "min": 1, "max": 5}, {"template": "manager_cs", "label": "Gerente de CS", "default": 1, "min": 1, "max": 1}]},
    {"id": "engenharia", "name": "Time de Engenharia", "strategy": "hierarchical", "orchestrator_role": "frontend", "manager_role": "manager_dev",
     "roles": [{"template": "frontend", "label": "Frontend", "default": 1, "min": 0, "max": 3}, {"template": "backend", "label": "Backend", "default": 1, "min": 0, "max": 3}, {"template": "data_analyst", "label": "Analista de Dados", "default": 1, "min": 0, "max": 3}, {"template": "manager_dev", "label": "Gerente de Dev", "default": 1, "min": 1, "max": 1}]},
    {"id": "produto", "name": "Time de Produto", "strategy": "hierarchical", "orchestrator_role": "technical_product_manager", "manager_role": "manager_product",
     "roles": [{"template": "manager_product", "label": "Gerente de Produto", "default": 1, "min": 1, "max": 1}, {"template": "technical_product_manager", "label": "PM Técnico", "default": 1, "min": 0, "max": 3}, {"template": "product_analyst", "label": "Analista de Produto", "default": 1, "min": 0, "max": 3}, {"template": "product_designer", "label": "Designer de Produto", "default": 1, "min": 0, "max": 3}, {"template": "user_researcher", "label": "Pesquisador de Usuário", "default": 1, "min": 0, "max": 3}]},
    {"id": "dados", "name": "Time de Dados", "strategy": "hierarchical", "orchestrator_role": "data_analyst", "manager_role": "manager_data",
     "roles": [{"template": "data_analyst", "label": "Analista de Dados", "default": 1, "min": 0, "max": 3}, {"template": "data_scientist", "label": "Cientista de Dados", "default": 1, "min": 0, "max": 3}, {"template": "manager_data", "label": "Gerente de Dados", "default": 1, "min": 1, "max": 1}]},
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

FIRST_NAMES_EN = [
    "James", "Mary", "John", "Patricia", "Robert", "Jennifer", "Michael",
    "Linda", "William", "Elizabeth", "David", "Barbara", "Richard", "Susan",
    "Joseph", "Jessica", "Thomas", "Sarah", "Charles", "Karen", "Daniel",
    "Nancy", "Matthew", "Lisa",
]

FIRST_NAMES_ES = [
    "Carlos", "Lucía", "José", "María", "Antonio", "Carmen", "Manuel", "Ana",
    "Francisco", "Laura", "Javier", "Isabel", "Alejandro", "Elena", "Fernando",
    "Marta", "Ricardo", "Beatriz", "Eduardo", "Claudia", "Miguel", "Rosa",
    "Jorge", "Paula",
]

NAME_POOLS = {"pt": FIRST_NAMES, "en": FIRST_NAMES_EN, "es": FIRST_NAMES_ES}

# Role labels per locale. PT label lives on the preset role dict ("label");
# en/es here. Templates not listed fall back to the PT label in every locale.
ROLE_LABELS_LOCALIZED = {
    "manager_sales": {"en": "Sales Manager", "es": "Gerente de Ventas"},
    "manager": {"en": "Manager", "es": "Gerente"},
    "support": {"en": "Support", "es": "Soporte"},
    "manager_support": {"en": "Support Manager", "es": "Gerente de Soporte"},
    "customer_success": {"en": "Customer Success", "es": "Atención al Cliente"},
    "manager_cs": {"en": "CS Manager", "es": "Gerente de Atención al Cliente"},
    "data_analyst": {"en": "Data Analyst", "es": "Analista de Datos"},
    "manager_dev": {"en": "Dev Manager", "es": "Gerente de Desarrollo"},
    "data_scientist": {"en": "Data Scientist", "es": "Cientista de Datos"},
    "manager_data": {"en": "Data Manager", "es": "Gerente de Datos"},
    "media_manager": {"en": "Media Manager", "es": "Gerente de Medios"},
    "content_strategist": {"en": "Content Strategist", "es": "Estratega de Contenido"},
    "content_producer": {"en": "Content Producer", "es": "Productor de Contenido"},
    "market_intelligence": {"en": "Market Intelligence", "es": "Inteligencia de Mercado"},
}


def role_labels(role: dict) -> dict[str, str]:
    base = role.get("label") or role.get("template") or ""
    loc = ROLE_LABELS_LOCALIZED.get(role.get("template") or "", {})
    return {"pt": base, "en": loc.get("en", base), "es": loc.get("es", base)}


def normalize_name_key(value: str) -> str:
    """Accent/case-insensitive key for call-name matching and uniqueness."""
    decomposed = unicodedata.normalize("NFKD", (value or "").strip().lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def agent_call_name(full_name: str) -> str:
    """Short addressable name: prefix before ' — ' (or the full name)."""
    return (full_name or "").split(" — ")[0].strip()


def names_for(agent, locale: str = "pt") -> dict:
    """Localized {"call", "full"} for an agent; falls back locale -> pt -> canonical."""
    canonical = getattr(agent, "name", "") or ""
    stored = ((getattr(agent, "extra_data", None) or {}).get("names") or {})
    loc = locale if locale in ("pt", "en", "es") else "pt"
    entry = stored.get(loc) or stored.get("pt") or {}
    call = entry.get("call") or agent_call_name(canonical)
    full = entry.get("full") or canonical
    return {"call": call, "full": full, "locale": loc}


def _pick_call(pool: list[str], label: str, taken_norm: set[str]) -> str:
    for first in pool:
        if normalize_name_key(first) not in taken_norm:
            return first
    suffix = 1
    while normalize_name_key(f"{label} {suffix}") in taken_norm:
        suffix += 1
    return f"{label} {suffix}"


def build_localized_names(
    labels: dict[str, str],
    taken_calls: dict[str, set[str]],
    custom: dict[str, str] | None = None,
) -> dict[str, dict[str, str]]:
    """Pick a call name per locale avoiding team collisions in that locale.

    taken_calls maps locale -> normalized call names already used in the team.
    custom maps locale -> caller-provided call name (validated by caller for
    team uniqueness in that locale; here we just honor it).
    """
    custom = custom or {}
    names: dict[str, dict[str, str]] = {}
    for loc in ("pt", "en", "es"):
        label = labels.get(loc) or labels.get("pt") or ""
        taken = set(taken_calls.get(loc) or set())
        call = (custom.get(loc) or "").strip() or _pick_call(NAME_POOLS[loc], label, taken)
        taken_calls.setdefault(loc, set()).add(normalize_name_key(call))
        names[loc] = {"call": call, "full": f"{call} — {label}" if label else call}
    return names


def _next_agent_name(label: str, taken_names: set[str], taken_calls_norm: set[str] | None = None) -> str:
    taken_calls_norm = taken_calls_norm or set()
    for first in FIRST_NAMES:
        candidate = f"{first} — {label}"
        if candidate not in taken_names and normalize_name_key(first) not in taken_calls_norm:
            return candidate
    suffix = 1
    while f"{label} {suffix}" in taken_names:
        suffix += 1
    return f"{label} {suffix}"


def get_preset(preset_id) -> dict | None:
    return _PRESETS_BY_ID.get(preset_id)


def _pick_reuse(candidates: list, claimed: set) :
    """First unclaimed candidate, live (non-archived) before archived.

    Candidates arrive in created_at order, so within a tier the oldest
    roster agent is claimed first."""
    free = [a for a in candidates if a.id not in claimed]
    live = [a for a in free if (a.status or "") != "archived"]
    picked = (live or free or [None])[0]
    return picked


def _prompt_matches(agent_prompt, tpl_prompt) -> bool:
    """Stored prompt is the template prompt, with or without runtime scaffold."""
    a = (agent_prompt or "").strip()
    t = (tpl_prompt or "").strip()
    return len(a) >= 200 and len(t) >= 200 and (a == t or t.startswith(a) or a.startswith(t))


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


async def _check_plan_agent_quota(org_id: str, db, needed: int) -> None:
    """Plan max_agents gate. Single source: install, hire, API create."""
    from sqlalchemy import func, select

    from aios.config import PLANS, settings
    from aios.db.models import Agent, Organization

    org = await db.get(Organization, org_id)
    plan_name = ((org.extra_data or {}).get("plan", "free") if org else "free")
    if settings.internal_mode or plan_name in ("unlimited",):
        return
    limits = PLANS.get(plan_name, PLANS["free"])
    max_agents: int = limits.get("max_agents", 2)
    existing_cnt = (await db.execute(select(func.count(Agent.id)).where(Agent.org_id == org_id))).scalar() or 0
    if existing_cnt + needed > max_agents:
        raise ValueError(f"quota max_agents {max_agents} for {plan_name}")


def _taken_calls_by_locale(agents) -> dict[str, set[str]]:
    taken: dict[str, set[str]] = {"pt": set(), "en": set(), "es": set()}
    for a in agents:
        taken["pt"].add(normalize_name_key(agent_call_name(getattr(a, "name", "") or "")))
        stored = ((getattr(a, "extra_data", None) or {}).get("names") or {})
        for loc in ("en", "es"):
            call = (stored.get(loc) or {}).get("call")
            if call:
                taken[loc].add(normalize_name_key(call))
    return taken


async def install_team_preset(org_id: str, preset_id: str, counts: dict[str, int]) -> dict:
    preset = get_preset(preset_id)
    if preset is None:
        raise ValueError("preset invalido")
    counts = counts or {}

    from sqlalchemy import select

    from aios.db import backend as _backend
    from aios.db.models import Agent, Team, team_agents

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
            # Archived agents stay in the pool: an install claiming one
            # revives it (status -> active). Live agents are still picked
            # first (_pick_reuse); archived are the fallback roster.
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
                candidate = _pick_reuse(reusable.get(want_key, []), claimed)
                if candidate is None and want_type in generic_types:
                    # Legacy generic agents (custom/manager) carry no role
                    # marker, so the pool key can never match them (e.g. the
                    # archived data-manager/product-manager). Their stored
                    # prompt is the template prompt (with or without the
                    # runtime scaffold) — that is their identity.
                    prompt_cands = [
                        a for a in org_agents
                        if a.agent_type in generic_types and a.id not in claimed
                        and not (a.extra_data or {}).get("role")
                        and _prompt_matches(a.system_prompt, tpl.get("system_prompt"))
                    ]
                    candidate = _pick_reuse(prompt_cands, claimed)
                if candidate is not None:
                    claimed.add(candidate.id)
                    plan.append((role, candidate, tpl))
                else:
                    plan.append((role, None, tpl))

        # quota, same source as aios/api/agents.py create_agent
        needed = sum(1 for _, agent, _ in plan if agent is None)
        await _check_plan_agent_quota(org_id, db, needed)

        # ── create phase ──
        members: list[tuple[str, object]] = []  # (role template, agent) in priority order
        created_names: list[str] = []
        reused_names: list[str] = []
        revived_names: list[str] = []
        # Per-locale call names already present in THIS team (reused members);
        # created agents must not collide in any locale.
        taken_calls: dict[str, set[str]] = {"pt": set(), "en": set(), "es": set()}
        for role, agent, tpl in plan:
            if agent is not None:
                reused_names.append(agent.name)
                if (agent.status or "") == "archived":
                    agent.status = "active"
                    revived_names.append(agent.name)
                    # Revival into an active team needs a model (archived = none
                    # by rule); fill from the role template only when missing.
                    if not (agent.llm_config or {}).get("model"):
                        _tpl_model = (tpl.get("llm_config") or {}).get("model")
                        if _tpl_model:
                            agent.llm_config = {**(agent.llm_config or {}), "model": _tpl_model}
                if (agent.extra_data or {}).get("role") != role["template"]:
                    agent.extra_data = {**(agent.extra_data or {}), "role": role["template"]}
                for _loc in ("pt", "en", "es"):
                    taken_calls[_loc].add(normalize_name_key(names_for(agent, _loc)["call"]))
                members.append((role["template"], agent))
                continue
            _labels = role_labels(role)
            _names = build_localized_names(_labels, taken_calls)
            name = _names["pt"]["full"]
            if name in taken_names:  # org full-name constraint backstop
                name = _next_agent_name(role["label"], taken_names, taken_calls["pt"])
                _names["pt"] = {"call": agent_call_name(name), "full": name}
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
                extra_data={"preset": preset_id, "role": role["template"], "names": _names},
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
        "revived_agents": revived_names,
    }


def _preset_role(team, role_template: str) -> dict | None:
    preset_id = ((getattr(team, "extra_data", None) or {}).get("preset"))
    preset = get_preset(preset_id) if preset_id else None
    if preset is None:
        return None
    return next((r for r in preset["roles"] if r["template"] == role_template), None)


async def hire_team_member(
    org_id: str,
    team_id: str,
    role_template: str,
    *,
    requested_by: str = "",
    justification: str = "",
    custom_call_name: str = "",
    locale: str = "pt",
) -> dict:
    """Add one agent of role_template to an existing team. Substrate only:
    validates preset max + plan quota + per-locale team name uniqueness and
    creates atomically. Approval policy lives in callers (HITL tool/modal)."""
    from sqlalchemy import func, select

    from aios.db import backend as _backend
    from aios.db.models import Agent, Team, team_agents

    loc = locale if locale in ("pt", "en", "es") else "pt"
    tpl = apply_template(role_template)  # raises ValueError on unknown role
    async with _backend.db_session() as db:
        # Row-lock the team where supported so concurrent hires serialize on
        # the count/name checks (SQLite tests/local: plain select, single
        # writer in practice).
        try:
            sess = await db._sess() if hasattr(db, "_sess") else db
            bind = sess.get_bind() if hasattr(sess, "get_bind") else None
            is_sqlite = bool(bind and bind.dialect.name == "sqlite")
        except Exception:
            is_sqlite = False
        stmt = select(Team).where(Team.id == team_id, Team.org_id == org_id)
        if not is_sqlite:
            stmt = stmt.with_for_update()
        team = (await db.execute(stmt)).scalars().first()
        if team is None:
            raise ValueError("team not found")
        role = _preset_role(team, role_template)
        labels = role_labels(role) if role else {
            "pt": role_template, "en": role_template, "es": role_template,
        }
        members = list(team.agents or [])
        current = sum(
            1 for a in members
            if ((getattr(a, "extra_data", None) or {}).get("role") == role_template
                or (role is None and (a.agent_type or "") == tpl.get("agent_type", role_template)))
        )
        if role is not None and current >= int(role["max"]):
            raise ValueError(f"role max reached ({current}/{role['max']})")
        await _check_plan_agent_quota(org_id, db, 1)

        taken_calls = _taken_calls_by_locale(members)
        custom: dict[str, str] = {}
        clean_custom = (custom_call_name or "").strip()
        if clean_custom:
            key = normalize_name_key(agent_call_name(clean_custom))
            if key in taken_calls.get(loc, set()):
                raise ValueError("name taken in team")
            custom[loc] = agent_call_name(clean_custom)
        names = build_localized_names(labels, taken_calls, custom)
        name = names["pt"]["full"]
        org_taken = {
            n for (n,) in (await db.execute(
                select(Agent.name).where(Agent.org_id == org_id)
            )).all()
        }
        if name in org_taken:
            name = _next_agent_name(labels["pt"], org_taken, taken_calls["pt"])
            names["pt"] = {"call": agent_call_name(name), "full": name}

        agent = Agent(
            org_id=org_id,
            name=name,
            agent_type=tpl.get("agent_type", role_template),
            system_prompt=tpl.get("system_prompt", ""),
            llm_config=dict(tpl.get("llm_config") or {}),
            tools=list(tpl.get("tools") or []),
            memory_config=dict(tpl.get("memory_config") or {}),
            governance_config={**(tpl.get("governance_config") or {}), "hitl_enabled": True, "autonomous": True},
            status="active",
            extra_data={
                "preset": (team.extra_data or {}).get("preset"),
                "role": role_template,
                "names": names,
                "hired_by": requested_by or None,
                "hire_justification": (justification or "")[:2000] or None,
            },
        )
        db.add(agent)
        await db.flush()
        priority = (await db.execute(
            select(func.count()).select_from(team_agents).where(team_agents.c.team_id == team.id)
        )).scalar() or 0
        await db.execute(team_agents.insert().values(
            team_id=team.id, agent_id=agent.id, priority=int(priority),
        ))
        await db.commit()
        agent_id = str(agent.id)
    return {"agent_id": agent_id, "name": name, "names": names, "team_id": team_id, "role": role_template}


_HIRE_HEADLINES = {
    "pt": "Contratar {role} — {team} ({cur}/{mx}): custo ~R${cost}/mês, ganho ~{gain} msgs/dia",
    "en": "Hire {role} — {team} ({cur}/{mx}): cost ~R${cost}/mo, gain ~{gain} msgs/day",
    "es": "Contratar {role} — {team} ({cur}/{mx}): costo ~R${cost}/mes, ganancia ~{gain} msgs/día",
}


async def hire_evidence(org_id: str, team_id: str, role_template: str) -> dict:
    """Substrate-computed evidence for a hire proposal. No invented numbers:
    absent history yields None fields with the reason recorded."""
    from sqlalchemy import select

    from aios.db import backend as _backend
    from aios.db.models import AgentMetric, Conversation, CrmDeal, Team

    since_2h = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%d-%H")
    since_90d = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d")
    async with _backend.db_session() as db:
        team = await db.get(Team, team_id)
        if team is None or team.org_id != org_id:
            raise ValueError("team not found")
        members = list(team.agents or [])
        role_agents = [
            a for a in members
            if ((getattr(a, "extra_data", None) or {}).get("role") == role_template)
        ] or members
        role_ids = [str(a.id) for a in role_agents]
        msgs = tokens = errors = samples = lat_weighted = 0
        if role_ids:
            rows = (await db.execute(
                select(AgentMetric).where(
                    AgentMetric.org_id == org_id,
                    AgentMetric.agent_id.in_(role_ids),
                    AgentMetric.hour >= since_2h,
                )
            )).scalars().all()
            msgs = sum(int(r.messages or 0) for r in rows)
            tokens = sum(int(r.tokens or 0) for r in rows)
            errors = sum(int(r.errors or 0) for r in rows)
            samples = sum(int(getattr(r, "samples", 0) or 0) for r in rows)
            lat_weighted = sum(int(r.avg_response_ms or 0) * int(getattr(r, "samples", 0) or 0) for r in rows)
        n_agents = max(1, len(role_ids))
        per_agent_msgs_day = round(msgs / n_agents * 12, 1) if msgs else 0.0
        cost_brl_month = None
        if tokens:
            try:
                from aios.core.limits import _fx
                from aios.core.tracing import estimate_cost

                per_agent_tokens_month = tokens / n_agents * 12 * 30
                cost_brl_month = round(
                    estimate_cost("openai/gpt-4o-mini", int(per_agent_tokens_month)) * _fx(), 2,
                )
            except Exception:
                cost_brl_month = None
        revenue_brl_month = None
        revenue_reason = "sem histórico suficiente"
        deals = (await db.execute(
            select(CrmDeal).where(CrmDeal.org_id == org_id, CrmDeal.created_at >= since_90d)
        )).scalars().all()
        from sqlalchemy import func as _func

        conv_count = (await db.execute(
            select(_func.count(Conversation.id)).where(
                Conversation.org_id == org_id, Conversation.created_at >= since_90d,
            )
        )).scalar() or 0
        won = [d for d in deals if (d.stage or "") == "closed_won"]
        if deals and conv_count and won and per_agent_msgs_day:
            conv_per_msg = conv_count / max(1, msgs * 45)  # 2h window in 90d ≈ 1080 windows; msgs is 2h sample
            extra_convs_month = per_agent_msgs_day * 30 * conv_per_msg
            deal_rate = len(deals) / conv_count
            avg_ticket = sum(float(d.value or 0) for d in won) / len(won)
            revenue_brl_month = round(extra_convs_month * deal_rate * avg_ticket, 2)
            revenue_reason = "estimativa: ganho msgs/dia × conv/msg (90d) × deals/conv (90d) × ticket médio ganho"
        role = _preset_role(team, role_template)
        return {
            "team_id": team_id,
            "team_name": team.name,
            "role_template": role_template,
            "role_agents": len(role_agents),
            "role_max": int(role["max"]) if role else None,
            "msgs_2h": msgs,
            "tokens_2h": tokens,
            "errors_2h": errors,
            "error_rate": round(errors / msgs, 4) if msgs else 0.0,
            "avg_response_ms": round(lat_weighted / samples) if samples else None,
            "throughput_per_agent_msg_day": per_agent_msgs_day,
            "capacity_gain_msg_day": per_agent_msgs_day,
            "cost_estimate_brl_month": cost_brl_month,
            "revenue_estimate_brl_month": revenue_brl_month,
            "revenue_basis": revenue_reason,
            "assumptions": [
                "throughput = msgs dos agentes do papel nas últimas 2h ÷ agentes × 12 (estimativa, janela curta)",
                "custo = tokens estimados/mês × estimate_cost(openai/gpt-4o-mini) × câmbio configurado (~estimativa)",
                "receita só com histórico de deals 90d; sem histórico = não estimável",
            ],
        }


async def create_hire_proposal(
    org_id: str,
    team_id: str,
    role_template: str,
    *,
    justification: str,
    requested_by_agent_id: str = "",
    locale: str = "pt",
) -> dict:
    """Persist a pending hire PendingAction (HITL). Dedupes against an existing
    pending proposal for same org/team/role. Returns the proposal row dict."""
    from aios.core.approval_evidence import approval_fingerprint
    from aios.db import backend as _backend
    from aios.db.models import PendingAction

    if not (justification or "").strip():
        raise ValueError("justification required")
    loc = locale if locale in ("pt", "en", "es") else "pt"
    evidence = await hire_evidence(org_id, team_id, role_template)
    role = next(
        (r for p in TEAM_PRESETS for r in p["roles"] if r["template"] == role_template), None,
    )
    labels = role_labels(role) if role else {"pt": role_template, "en": role_template, "es": role_template}
    tool_args = {"team_id": team_id, "role_template": role_template, "locale": loc}
    async with _backend.db_session() as db:
        from sqlalchemy import select as _select

        pendings = (await db.execute(_select(PendingAction).where(
            PendingAction.org_id == org_id,
            PendingAction.tool_name == "hire_team_member",
            PendingAction.status == "pending",
        ))).scalars().all()
        for row in pendings:
            args = row.tool_args or {}
            if args.get("team_id") == team_id and args.get("role_template") == role_template:
                return {"id": str(row.id), "deduped": True, "evidence": evidence}
        headline = _HIRE_HEADLINES[loc].format(
            role=labels[loc], team=evidence["team_name"],
            cur=evidence["role_agents"], mx=evidence["role_max"] or "?",
            cost=evidence["cost_estimate_brl_month"] if evidence["cost_estimate_brl_month"] is not None else "?",
            gain=int(evidence["capacity_gain_msg_day"] or 0),
        )[:100]
        evidence["justification"] = justification.strip()[:2000]
        evidence["alternatives_considered"] = [
            "rebalanceamento least-loaded entre agentes existentes",
            "aguardar/monitorar sem contratar",
        ]
        row = PendingAction(
            org_id=org_id,
            agent_id=requested_by_agent_id or None,
            tool_name="hire_team_member",
            tool_args=tool_args,
            context_summary=headline,
            context={"team_id": team_id, "role_template": role_template},
            evidence=evidence,
            budget_impact=evidence["cost_estimate_brl_month"] or 0.0,
            risk="low",
            action_type="hire",
            operation=f"hire {role_template} -> {team_id}",
            action_fingerprint=approval_fingerprint(tool_args),
            expires_at=(datetime.now(timezone.utc) + timedelta(hours=72)).replace(tzinfo=None),
            status="pending",
        )
        db.add(row)
        await db.commit()
        return {"id": str(row.id), "deduped": False, "evidence": evidence}
