"""Team orchestration — route messages to agents by strategy."""

import asyncio
import json
import logging
import re
import unicodedata
from typing import AsyncGenerator

from aios.core.agent import AgentRuntime, is_failed_run


def _get_runtime(agent, db=None):
    """Return AutonomousAgent if autonomous else AgentRuntime."""
    try:
        gov = getattr(agent, "governance_config", None) or {}
        is_auto = gov.get("autonomous", True) or gov.get("autonomy") == "autonomous"
        if is_auto:
            from aios.core.autonomous_agent import AutonomousAgent
            return AutonomousAgent(agent, db)
    except Exception:
        pass
    return AgentRuntime(agent, db)


from aios.core.providers import (
    get_provider,
    STREAM_TOKEN,
    STREAM_DONE,
)
from sqlalchemy import update

from aios.core.scheduler import scheduler
from aios.db.backend import DatabaseBackend
from aios.db.models import Team


def _json_from_text(text: str) -> dict | None:
    """Best-effort JSON object out of a model reply. None when there isn't one.

    `json.loads` on the raw reply was the whole parser: a manager that wrapped
    its JSON in "Aqui está o plano:" failed to parse, and the caller swallowed
    the exception — discarding the orchestrator's plan AND the manager's
    decision, then re-routing the raw message to the supervisor. Prose around
    JSON is the common model output shape, so this happened often and silently.
    """
    import json

    raw = (text or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # Fenced block first, then the first balanced-looking object in the text.
    fence = raw.find("```")
    if fence != -1:
        body = raw[fence + 3:]
        nl = body.find("\n")
        if nl != -1:
            body = body[nl + 1:]
        end = body.find("```")
        if end != -1:
            body = body[:end]
        try:
            parsed = json.loads(body.strip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    start = raw.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(raw)):
        if raw[i] == "{":
            depth += 1
        elif raw[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(raw[start:i + 1])
                except json.JSONDecodeError:
                    return None
                return parsed if isinstance(parsed, dict) else None
    return None

# Ruflo wiring: auto-inject top learnings + post-run reflection (fire-and-forget)
async def _maybe_reflect(team, agents, conv_id: str, user_msg: str, agent_response: str):
    try:
        from aios.core.agent_db import agent_db
        # pick first agent for reflection
        agent = agents[0] if agents else None
        if not agent:
            return
        org_id = getattr(agent, "org_id", "") or getattr(team, "org_id", "")
        # create reflection async, don't block
        await agent_db.create_reflection(
            agent_id=agent.id, org_id=org_id, conversation_id=conv_id,
            task_summary=user_msg[:500], what_went_well=agent_response[:500],
            key_insight=agent_response[:200] if len(agent_response) > 20 else "",
            score=0.7,
        )
    except Exception:
        pass

logger = logging.getLogger(__name__)

# Built with str.replace, not .format(): the JSON example below contains literal
# braces, and .format() treats those as a placeholder. Every supervisor-strategy
# team therefore raised KeyError('"agent_index"') inside the try, swallowed it,
# and returned the "agent 0" fallback — so the LLM never chose an agent at all
# and every message went to the first member regardless of who it was for.
_SUPERVISOR_SYSTEM_PROMPT = """You are a routing supervisor. Analyze the incoming message and pick the best agent from the list below.

Respond with JSON ONLY:
{"agent_index": <int>, "reason": "<why this agent>", "handoff_message": "<rephrase for the agent, include relevant context>"}

Available agents:
__AGENT_LIST__"""


def _supervisor_prompt(agent_list: str) -> str:
    return _SUPERVISOR_SYSTEM_PROMPT.replace("__AGENT_LIST__", agent_list)


def _normalize_chat_text(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^a-z0-9/ ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_GREETING_PHRASES = (
    "bom dia", "boa tarde", "boa noite", "good morning", "good afternoon",
    "good evening", "good night", "buenos dias", "buenas tardes", "buenas noches",
    "como voce esta", "tudo bem", "como vai", "how are you",
    "hello", "hey", "oi", "ola", "opa", "eae", "e ai", "salve", "hi", "hola",
)
_GREETING_FILLER = {
    "tudo", "bem", "como", "vai", "how", "are", "you", "there", "e", "ai",
    "tranquilo", "suave", "pessoal", "equipe", "time", "gente", "amigo",
    "amiga", "everyone", "all", "world", "bom", "dia", "boa", "tarde", "buenas", "buenos", "dias", "tardes", "noches",
    "noite", "morning", "afternoon", "evening", "night", "esta", "voce",
    "senhor", "senhora", "chefe",
}


def _is_greeting_only(text: str) -> bool:
    """Pure greeting (optionally + filler)? Greeting + a task is NOT pure:
    'oi, quero o preço' must route by intent, not bounce off a menu."""
    t = _normalize_chat_text(text)
    if not t:
        return False
    if t == "/start" or t.startswith("/start "):
        return True
    tokens = t.split()
    if len(tokens) > 8:
        return False
    for phrase in _GREETING_PHRASES:
        if t == phrase or t.startswith(phrase + " "):
            rest = tokens[len(phrase.split()):]
            return all(w in _GREETING_FILLER for w in rest)
    return False


# Greeting-menu markers per language: (marker substring, reply language).
# The single-agent (direct binding) menu in AutonomousAgent uses the same
# markers so a choice reply can be detected on the next turn.
MENU_MARKERS = (
    ("responda com o número", "Portuguese"),
    ("reply with the number", "English"),
    ("responde con el número", "Spanish"),
)

MENU_ROLE_LABELS = {
    "sdr": "learn about the solution (sales)",
    "support": "existing customer support",
    "closer": "pricing and a proposal (closing)",
    "cs": "renewal / account (post-sale)",
}


def _menu_choice_role(text: str, roles_in_order: list[str]) -> str | None:
    """Map a menu reply to a role key. Number first (position in the menu),
    then money/support/renewal/sales keywords in pt/en/es. Unknown free
    text returns None (caller decides routing)."""
    t = _normalize_chat_text(text)
    if not t:
        return None
    m = re.match(r"^(?:opcao\s*)?([1-9])\b", t)
    if m:
        idx = int(m.group(1)) - 1
        return roles_in_order[idx] if 0 <= idx < len(roles_in_order) else None
    if any(k in t for k in ("preco", "proposta", "orcamento", "custa", "quero comprar", "fechar",
                            "precio", "propuesta", "presupuesto", "cuesta", "quiero comprar",
                            "price", "pricing", "proposal", "quote", "cost", "want to buy")):
        return "closer"
    if any(k in t for k in ("suporte", "problema", "nao funciona", "nao consigo", "erro", "bug", "ajuda",
                            "soporte", "no funciona", "no puedo", "error", "ayuda",
                            "support", "problem", "not working", "help")):
        return "support"
    if any(k in t for k in ("renovar", "renovacao", "minha conta", "assinatura", "pos-venda", "pos venda",
                            "renovacion", "mi cuenta", "suscripcion",
                            "renewal", "renew", "my account", "subscription")):
        return "cs"
    if any(k in t for k in ("vendas", "conhecer", "solucao", "informac", "saber mais", "demo", "produto", "comprar",
                            "solucion", "informacion", "saber mas", "quiero conocer",
                            "sales", "learn", "solution", "information", "product", "buy")):
        return "sdr"
    return None


class TeamOrchestrator:
    """Route incoming messages to the right agent based on strategy."""

    def __init__(self, team, agents: list, db_session_factory=None):
        self.team = team
        self.agents = agents
        self.strategy = team.routing_strategy
        self._db = db_session_factory

    def _frontdesk_options(self) -> list:
        """(menu label, agent) pairs in fixed order, from members present."""
        by_type = {}
        for a in self.agents:
            by_type.setdefault(getattr(a, "agent_type", ""), a)
        cs = next(
            (a for a in self.agents if "customer success" in (getattr(a, "name", "") or "").lower()),
            None,
        )
        opts = []
        if "sdr" in by_type:
            opts.append(("Quero conhecer a solução", by_type["sdr"]))
        if "support" in by_type:
            opts.append(("Já sou cliente e preciso de ajuda (suporte)", by_type["support"]))
        if "closer" in by_type:
            opts.append(("Quero preços e uma proposta", by_type["closer"]))
        if cs is not None:
            opts.append(("Renovação ou minha conta (pós-venda)", cs))
        return opts

    def _frontdesk_menu(self, options) -> str:
        lines = ["Olá! 👋 Como posso te ajudar hoje?", ""]
        lines += [f"{i}\ufe0f\u20e3 {label}" for i, (label, _a) in enumerate(options, 1)]
        lines += ["", "Responda com o número ou me conte o que você precisa."]
        return "\n".join(lines)

    def _menu_choice_agent(self, text: str, options):
        """Map a menu reply to its agent. Number first, then money/support/
        renewal keywords; unknown free text returns None (supervisor decides)."""
        roles = [
            "cs" if "customer success" in (getattr(a, "name", "") or "").lower() else getattr(a, "agent_type", "")
            for _l, a in options
        ]
        role = _menu_choice_role(text, roles)
        if role is None:
            return None
        for (label, agent), r in zip(options, roles):
            if r == role:
                return agent
        return None

    async def _frontdesk_turn(self, conversation_id: str, message: str, db) -> str | None:
        """Front-desk teams (sdr+support members): pure greeting -> manager
        menu; reply to that menu -> chosen specialist directly. Anything
        else returns None and the supervisor LLM routes as before."""
        options = self._frontdesk_options()
        types = {getattr(a, "agent_type", "") for _l, a in options}
        if not {"sdr", "support"} <= types:
            return None
        if _is_greeting_only(message):
            menu = self._frontdesk_menu(options)
            manager_id = getattr(self.team, "manager_agent_id", None) or getattr(self.team, "orchestrator_agent_id", None)
            if db is not None and manager_id and conversation_id:
                try:
                    from aios.db.models import Message

                    db.add(Message(
                        conversation_id=conversation_id,
                        org_id=getattr(self.team, "org_id", "") or "",
                        role="assistant",
                        content=menu,
                        agent_id=manager_id,
                    ))
                    await db.commit()
                except Exception:
                    pass
            return menu
        if db is None or not conversation_id:
            return None
        try:
            from sqlalchemy import select

            from aios.db.models import Message

            last = (
                await db.execute(
                    select(Message.content)
                    .where(Message.conversation_id == conversation_id, Message.role == "assistant")
                    .order_by(Message.created_at.desc())
                )
            ).scalars().first()
        except Exception:
            return None
        if not last or "responda com o número" not in str(last).lower():
            return None
        agent = self._menu_choice_agent(message, options)
        if agent is None:
            return None
        label = next((l for l, a in options if a is agent), "")
        runtime = _get_runtime(agent, self._db)
        return await runtime.run(
            conversation_id,
            f"[menu inicial] O cliente escolheu: {label}. Mensagem dele: {message}",
            db,
        )

    async def handle_message(
        self, conversation_id: str, message: str, db: DatabaseBackend | None = None
    ) -> str:
        # enqueue agent(s) for scheduling
        for a in self.agents:
            scheduler.enqueue(
                a.id,
                conv_id=conversation_id,
                agent_name=a.name,
                org_id=getattr(a, "org_id", ""),
            )
        match self.strategy:
            case "supervisor":
                handled = await self._frontdesk_turn(conversation_id, message, db)
                result = handled if handled is not None else await self._supervisor_route(conversation_id, message, db)
            case "round_robin":
                result = await self._round_robin(conversation_id, message, db)
            case "broadcast":
                result = await self._broadcast(conversation_id, message, db)
            case "semantic":
                result = await self._semantic_route(conversation_id, message, db)
            case "hierarchical":
                result = await self._hierarchical_route(conversation_id, message, db)
            case _:
                result = await self._round_robin(conversation_id, message, db)
        # Ruflo: fire-and-forget reflection (best-effort)
        try:
            import asyncio as _asyncio
            _asyncio.create_task(_maybe_reflect(self.team, self.agents, conversation_id, message, result))
        except Exception:
            pass
        return result

    async def handle_message_stream(
        self, conversation_id: str, message: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        """Streaming variant — delegates to the same strategy methods."""
        match self.strategy:
            case "supervisor":
                async for ev in self._supervisor_route_stream(
                    conversation_id, message, db
                ):
                    yield ev
            case "round_robin":
                async for ev in self._round_robin_stream(conversation_id, message, db):
                    yield ev
            case "broadcast":
                async for ev in self._broadcast_stream(conversation_id, message, db):
                    yield ev
            case "semantic":
                async for ev in self._semantic_route_stream(
                    conversation_id, message, db
                ):
                    yield ev
            case "hierarchical":
                async for ev in self._hierarchical_route_stream(
                    conversation_id, message, db
                ):
                    yield ev
            case _:
                async for ev in self._round_robin_stream(conversation_id, message, db):
                    yield ev

    async def _shared_context_for(self, conv_id: str) -> str:
        try:
            from aios.db.engine import async_session
            from aios.db.models import Message
            from sqlalchemy import select

            async with async_session() as sess:
                rows = (
                    (
                        await sess.execute(
                            select(Message)
                            .where(Message.conversation_id == conv_id)
                            .order_by(Message.created_at.desc())
                            .limit(12)
                        )
                    )
                    .scalars()
                    .all()
                )
                if rows:
                    base = "\n".join(
                        f"{m.role}: {m.content[:200]}" for m in reversed(rows)
                    )
                    try:
                        if self.agents:
                            from aios.core.memory import MemoryManager

                            mm = MemoryManager(self.agents[0].id)
                            inj = await mm.get_context_injections(
                                rows[-1].content if rows else "", top_k=2
                            )
                            if inj:
                                base += "\n\n[Team Memory] " + inj[0]["content"]
                    except Exception:
                        pass
                    try:
                        from aios.db.models import Team as TeamModel

                        team = await sess.get(TeamModel, self.team.id)
                        if team and team.extra_data.get("_blackboard"):
                            bb = team.extra_data["_blackboard"]
                            if isinstance(bb, dict) and bb:
                                base += (
                                    "\n\n[Blackboard] "
                                    + json.dumps(bb, ensure_ascii=False)[:800]
                                )
                    except Exception:
                        pass
                    return base
        except Exception:
            pass
        return ""

    async def update_blackboard(self, conv_id: str, key: str, value: str):
        try:
            from aios.db.engine import async_session
            from aios.db.models import Team as TeamModel

            async with async_session() as sess:
                team = await sess.get(TeamModel, self.team.id)
                if team:
                    data = dict(team.extra_data or {})
                    bb = dict(data.get("_blackboard") or {})
                    bb[key] = value[:1000]
                    data["_blackboard"] = bb
                    team.extra_data = data
                    await sess.commit()
        except Exception:
            pass

    async def _hierarchical_route(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> str:
        """
        Three-tier hierarchical handoff (non-streaming):
        1. Orchestrator receives task and creates plan
        2. Orchestrator hands off to Manager
        3. Manager hands off to appropriate agent(s)
        """
        if not self.team.orchestrator_agent_id:
            return await self._supervisor_route(conv_id, msg, db)

        orch = next(
            (a for a in self.agents if a.id == self.team.orchestrator_agent_id),
            None,
        )
        if not orch:
            return await self._supervisor_route(conv_id, msg, db)

        # Step 1: Orchestrator creates plan
        rt = _get_runtime(orch, self._db)
        plan = await rt.run(conv_id, f"Analyze this task and create a detailed execution plan. Identify which team member should handle each part. Task: {msg}", db)

        # Step 2: Orchestrator hands off to Manager
        if self.team.manager_agent_id:
            manager = next(
                (a for a in self.agents if a.id == self.team.manager_agent_id),
                None,
            )
            if manager:
                # Manager reviews plan and decides who handles what
                manager_prompt = f"""As Manager, review this plan and decide which team member should handle each part.
                
Plan from Orchestrator:
{plan}

Available team members:
{chr(10).join(f"- {a.name} (type: {a.agent_type})" for a in self.agents if a.id != orch.id and a.id != self.team.manager_agent_id)}

Respond with JSON:
{{
  "assignments": [
    {{"agent_id": "...", "task": "specific task for this agent", "reason": "why this agent"}}
  ],
  "manager_notes": "any coordination notes"
}}"""
                
                rt = _get_runtime(manager, self._db)
                manager_decision = await rt.run(conv_id, manager_prompt, db)
                
                try:
                    decision = _json_from_text(manager_decision)
                    if decision is None:
                        raise ValueError("no JSON object in manager reply")
                    assignments = decision.get("assignments", [])

                    results = []
                    for assignment in assignments:
                        agent_id = assignment.get("agent_id")
                        task = assignment.get("task", "")

                        agent = next((a for a in self.agents if a.id == agent_id), None)
                        if agent and agent.id != self.team.orchestrator_agent_id and agent.id != self.team.manager_agent_id:
                            rt = _get_runtime(agent, self._db)
                            result = await rt.run(conv_id, task, db)
                            results.append(f"[{agent.name}]: {result}")
                    
                    if results:
                        return "\n\n".join(results)
                except Exception:
                    pass
        
        # Fallback: if no manager or manager handoff fails, use supervisor
        return await self._supervisor_route(conv_id, msg, db)

    async def _llm_route(self, msg: str, conv_id: str = "", candidates: list | None = None) -> dict:
        """Use LLM to pick the best agent. Returns dict with agent_index, reason, handoff_message.

        `agent_index` indexes `candidates`, not self.agents. A sharded caller must
        pass its shard: the index used to be resolved against the full team and
        then applied to the shard, so on a team of 8+ the supervisor's choice was
        silently remapped onto the wrong agent.
        """
        pool = candidates if candidates is not None else self.agents
        shared = await self._shared_context_for(conv_id) if conv_id else ""
        agent_lines = "\n".join(
            f"[{i}] {a.name} — type:{a.agent_type} — prompt: {a.system_prompt[:800]}"
            for i, a in enumerate(pool)
        )
        if shared:
            agent_lines += f"\n\nShared team context (last 6 msgs):\n{shared}"
        llm = get_provider("openai/gpt-4o-mini")
        try:
            resp = await llm.chat_retry(
                messages=[
                    {
                        "role": "system",
                        "content": _supervisor_prompt(agent_lines),
                    },
                    {"role": "user", "content": msg},
                ],
                model="openai/gpt-4o-mini",
                temperature=0.3,
                max_tokens=500,
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "_route",
                            "description": "Route to best agent",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "agent_index": {
                                        "type": "integer",
                                        "description": "Index of selected agent",
                                    },
                                    "reason": {"type": "string"},
                                    "handoff_message": {
                                        "type": "string",
                                        "description": "Message rephrased for the agent",
                                    },
                                },
                                "required": [
                                    "agent_index",
                                    "reason",
                                    "handoff_message",
                                ],
                            },
                        },
                    }
                ],
                tool_choice={"type": "function", "function": {"name": "_route"}},
            )
            for tc in resp.get("tool_calls") or []:
                if tc.get("function", {}).get("name") == "_route":
                    return json.loads(tc["function"]["arguments"])
        except Exception:
            logger.exception("LLM routing failed, falling back to agent 0")
        return {"agent_index": 0, "reason": "fallback", "handoff_message": msg}

    async def _supervisor_route(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> str:
        if not self.agents:
            return "No agents in team"
        # sharding para 8+ agentes: hash conversa → shard 4
        agents = self.agents
        if len(agents) >= 8:
            import hashlib

            h = int(hashlib.md5(conv_id.encode()).hexdigest(), 16) % 4
            agents = [a for i, a in enumerate(agents) if i % 4 == h] or agents
        try:
            routed = await self._llm_route(msg, conv_id, candidates=agents)
            idx = min(max(0, routed["agent_index"]), len(agents) - 1)
            agent = _get_runtime(agents[idx], self._db)
            out = await agent.run(conv_id, routed.get("handoff_message", msg), db)
            # Reflection: if routed agent failed (not HITL), try next best
            if out and is_failed_run(out) and len(agents) > 1:
                # Try next best via semantic
                try:
                    from aios.core.memory import _embed
                    q = _embed(msg)
                    # Sort remaining agents by similarity to msg
                    remaining = [a for i, a in enumerate(agents) if i != idx]
                    scored = []
                    for a in remaining:
                        e = _embed((a.system_prompt or "")[:500])
                        dot = sum(x*y for x,y in zip(q, e))
                        scored.append((dot, a))
                    scored.sort(key=lambda x: -x[0])
                    if scored:
                        next_agent = _get_runtime(scored[0][1], self._db)
                        # Reflection for orchestrator
                        refl = f"Roteamento para {agents[idx].name} falhou ({out[:100]}). Tentando {scored[0][1].name}."
                        await self.update_blackboard(conv_id, "orchestrator_reflection", refl)
                        out2 = await next_agent.run(conv_id, msg, db)
                        if not is_failed_run(out2):
                            out = out2 + f"\n\n[Reflexão orquestrador: {refl}]"
                except Exception:
                    pass
            await self.update_blackboard(conv_id, f"last_{agents[idx].name}", out[:1000])
            try:
                from aios.core.telemetry import telemetry

                from aios.core.tokenizer import count_tokens as _ct

                # Was len(out) — a character count in the tokens field, ~4x off.
                telemetry.record(
                    agents[idx].id,
                    getattr(agents[idx], "org_id", ""),
                    tokens=_ct(out or ""),
                )
            except Exception:
                pass
            return out
        except Exception:
            # fallback: semantic → round_robin
            try:
                return await self._semantic_route(conv_id, msg, db)
            except Exception:
                return await self._round_robin(conv_id, msg, db)

    async def _supervisor_route_stream(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        if not self.agents:
            yield {"type": STREAM_TOKEN, "content": "No agents in team"}
            yield {"type": STREAM_DONE}
            return
        # Front-desk greeting menu / menu choice: same deterministic turn
        # as handle_message, yielded as one token for the canvas.
        handled = await self._frontdesk_turn(conv_id, msg, db)
        if handled is not None:
            yield {"type": STREAM_TOKEN, "content": handled}
            yield {"type": STREAM_DONE}
            return
        routed = await self._llm_route(msg, conv_id)
        # Clamp both ends. A negative index from the LLM (`min(-5, n-1)`) indexed
        # from the end of the list and raised IndexError on any team with fewer
        # than 5 agents. The non-stream sibling below already did this.
        idx = max(0, min(routed["agent_index"], len(self.agents) - 1))
        yield {
            "type": STREAM_TOKEN,
            "content": f"[Routing to {self.agents[idx].name}: {routed.get('reason', '')}]\n\n",
        }
        agent = _get_runtime(self.agents[idx], self._db)
        async for ev in agent.run_stream(
            conv_id, routed.get("handoff_message", msg), db
        ):
            yield ev

    async def _round_robin(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> str:
        if not self.agents:
            return "No agents in team"
        extra = dict(self.team.extra_data or {})
        idx = extra.get("_rr_idx", 0)
        extra["_rr_idx"] = (idx + 1) % len(self.agents)
        self.team.extra_data = extra
        if db:
            await db.execute(
                update(Team).where(Team.id == self.team.id).values(extra_data=extra)
            )
            await db.commit()
        agent = _get_runtime(self.agents[idx], self._db)
        return await agent.run(conv_id, msg, db)

    async def _round_robin_stream(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        if not self.agents:
            yield {"type": STREAM_TOKEN, "content": "No agents in team"}
            yield {"type": STREAM_DONE}
            return
        extra = dict(self.team.extra_data or {})
        idx = extra.get("_rr_idx", 0)
        extra["_rr_idx"] = (idx + 1) % len(self.agents)
        self.team.extra_data = extra
        if db:
            await db.execute(
                update(Team).where(Team.id == self.team.id).values(extra_data=extra)
            )
            await db.commit()
        agent = _get_runtime(self.agents[idx], self._db)
        async for ev in agent.run_stream(conv_id, msg, db):
            yield ev

    async def _pick_best_answer(self, valid: list[str]) -> str:
        """Judge picks the best answer; fall back to the longest one.

        Shared by both broadcast paths so a streaming team and a non-streaming
        team get the same answer. The streaming path used to skip the judge
        entirely and always return the longest candidate — usually the least
        concise one — so the same team produced a materially worse answer
        depending on which path the caller used.
        """
        if not valid:
            return ""
        try:
            judge = get_provider("openai/gpt-4o-mini")
            resp = await judge.chat_retry(
                messages=[
                    {
                        "role": "system",
                        "content": "Pick the best answer among candidates. Return index only.",
                    },
                    {
                        "role": "user",
                        "content": "\n\n---\n\n".join(
                            f"[{i}] {v[:600]}" for i, v in enumerate(valid)
                        ),
                    },
                ],
                model="openai/gpt-4o-mini",
                temperature=0.2,
                max_tokens=10,
            )
            idx = int((resp.get("content") or "0").strip().split()[0])
            if 0 <= idx < len(valid):
                return valid[idx]
        except Exception:
            pass
        return max(valid, key=lambda r: len(r))

    async def _broadcast(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> str:
        if not self.agents:
            return "No agents in team"
        sem = asyncio.Semaphore(5)

        async def _run_one(a):
            async with sem:
                return await _get_runtime(a, self._db).run(conv_id, msg, db)

        results = await asyncio.gather(
            *(_run_one(a) for a in self.agents), return_exceptions=True
        )
        valid = [r for r in results if isinstance(r, str) and r.strip()]
        if not valid:
            return "All agents failed"
        return await self._pick_best_answer(valid)

    async def _broadcast_stream(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        if not self.agents:
            yield {"type": STREAM_TOKEN, "content": "No agents in team"}
            yield {"type": STREAM_DONE}
            return
        results = await asyncio.gather(
            *(_get_runtime(a, self._db).run(conv_id, msg, db) for a in self.agents),
            return_exceptions=True,
        )
        valid = [r for r in results if isinstance(r, str) and r.strip()]
        yield {"type": STREAM_TOKEN, "content": await self._pick_best_answer(valid)}
        yield {"type": STREAM_DONE}

    async def _semantic_route(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> str:
        try:
            from aios.core.memory import _embed

            q = _embed(msg)
            best = None
            best_score = -1.0
            for a in self.agents:
                e = _embed((a.system_prompt or "")[:500])
                dot = sum(x * y for x, y in zip(q, e))
                if dot > best_score:
                    best_score = dot
                    best = a
            if best:
                return await _get_runtime(best, self._db).run(conv_id, msg, db)
        except Exception:
            pass
        return await self._supervisor_route(conv_id, msg, db)

    async def _semantic_route_stream(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        try:
            from aios.core.memory import _embed

            q = _embed(msg)
            best = None
            best_score = -1.0
            for a in self.agents:
                e = _embed((a.system_prompt or "")[:500])
                dot = sum(x * y for x, y in zip(q, e))
                if dot > best_score:
                    best_score = dot
                    best = a
            if best:
                async for ev in _get_runtime(best, self._db).run_stream(
                    conv_id, msg, db
                ):
                    yield ev
                return
        except Exception:
            pass
        async for ev in self._supervisor_route_stream(conv_id, msg, db):
            yield ev

    async def _hierarchical_route_stream(
        self, conv_id: str, msg: str, db: DatabaseBackend | None = None
    ) -> AsyncGenerator[dict, None]:
        """
        Three-tier hierarchical handoff:
        1. Orchestrator receives task and creates plan
        2. Orchestrator hands off to Manager
        3. Manager hands off to appropriate agent
        """
        
        if not self.team.orchestrator_agent_id:
            async for ev in self._supervisor_route_stream(conv_id, msg, db):
                yield ev
            return

        orch = next(
            (a for a in self.agents if a.id == self.team.orchestrator_agent_id),
            None,
        )
        if not orch:
            async for ev in self._supervisor_route_stream(conv_id, msg, db):
                yield ev
            return

        # Step 1: Orchestrator creates plan
        yield {
            "type": STREAM_TOKEN,
            "content": f"[Hierarchical: Orchestrator {orch.name} analyzing task]\n\n",
        }
        rt = _get_runtime(orch, self._db)
        plan = await rt.run(conv_id, f"Analyze this task and create a detailed execution plan. Identify which team member should handle each part. Task: {msg}", db)
        
        yield {"type": STREAM_TOKEN, "content": f"[Plan by {orch.name}]\n{plan[:500]}\n\n"}

        # Step 2: Orchestrator hands off to Manager
        if self.team.manager_agent_id:
            manager = next(
                (a for a in self.agents if a.id == self.team.manager_agent_id),
                None,
            )
            if manager:
                yield {
                    "type": STREAM_TOKEN,
                    "content": f"[Handoff: Orchestrator {orch.name} → Manager {manager.name}]\n\n",
                }
                
                # Manager reviews plan and decides who handles what
                manager_prompt = f"""As Manager, review this plan and decide which team member should handle each part.
                
Plan from Orchestrator:
{plan}

Available team members:
{chr(10).join(f"- {a.name} (type: {a.agent_type})" for a in self.agents if a.id != orch.id and a.id != self.team.manager_agent_id)}

Respond with JSON:
{{
  "assignments": [
    {{"agent_id": "...", "task": "specific task for this agent", "reason": "why this agent"}}
  ],
  "manager_notes": "any coordination notes"
}}"""
                
                rt = _get_runtime(manager, self._db)
                manager_decision = await rt.run(conv_id, manager_prompt, db)
                
                yield {"type": STREAM_TOKEN, "content": f"[Manager {manager.name} coordinating]\n{manager_decision[:500]}\n\n"}
                
                try:
                    decision = _json_from_text(manager_decision)
                    if decision is None:
                        raise ValueError("no JSON object in manager reply")
                    assignments = decision.get("assignments", [])

                    for assignment in assignments:
                        agent_id = assignment.get("agent_id")
                        task = assignment.get("task", "")
                        reason = assignment.get("reason", "")
                        
                        agent = next((a for a in self.agents if a.id == agent_id), None)
                        if agent and agent.id != self.team.orchestrator_agent_id and agent.id != self.team.manager_agent_id:
                            yield {
                                "type": STREAM_TOKEN,
                                "content": f"[Handoff: Manager {manager.name} → {agent.name}] {reason}\n\n",
                            }
                            # Structured edge for the agent canvas. The token
                            # above is for humans reading the transcript; this
                            # is what the canvas turns into a line between
                            # nodes. Broadcast directly because it is produced
                            # here, not by the inner runtime, so it never passes
                            # through AgentRuntime's tagging wrapper.
                            handoff = {
                                "type": "handoff",
                                "from_agent_id": manager.id,
                                "from_agent_name": manager.name,
                                "to_agent_id": agent.id,
                                "to_agent_name": agent.name,
                                "task": task,
                                "reason": reason,
                                "org_id": getattr(manager, "org_id", "") or "",
                                "conversation_id": conv_id,
                            }
                            from aios.core.ws_manager import ws_manager

                            ws_manager.broadcast(handoff)
                            yield handoff

                            # Was `agent.run_stream(...)` on the raw ORM model,
                            # which has no such method. The AttributeError was
                            # swallowed by the bare `except` below, so every
                            # hierarchical stream silently fell through to the
                            # supervisor fallback.
                            rt = _get_runtime(agent, self._db)
                            async for ev in rt.run_stream(conv_id, task, db):
                                yield ev
                    
                    yield {"type": STREAM_TOKEN, "content": f"[Manager {manager.name}: All tasks delegated]\n\n"}
                    return
                except Exception:
                    pass
        
        # Fallback: if no manager or manager handoff fails, use supervisor
        async for ev in self._supervisor_route_stream(conv_id, msg, db):
            yield ev
