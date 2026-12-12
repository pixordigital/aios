import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select

from aios.core.agent import AgentRuntime
from aios.core.limits import check_org_limits, track_usage
from aios.core.orchestrator import TeamOrchestrator, _agent_has_model
from aios.db.backend import get_db_backend, DatabaseBackend
from aios.db.models import Agent, Conversation, Message, Team
from aios.schemas import ConversationCreate, ConversationOut, MessageOut, MessageSend, SendMessageResponse, PageResponse
from .deps import get_current_user, get_org_id, verify_org_access_async

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


async def _get_conversation(
    db: DatabaseBackend,
    org_id: str,
    conversation_id: str,
    *,
    actor_type: str | None = None,
    actor_id: str | None = None,
    source: str = "conversations.api.lookup",
) -> Conversation:
    conv = await db.get(Conversation, conversation_id)
    try:
        await verify_org_access_async(
            org_id,
            conv,
            db=db,
            actor_id=actor_id,
            actor_type=actor_type,
            source=source,
            payload={"conversation_id": str(conversation_id)},
        )
    except HTTPException:
        if conv is not None and conv.org_id != org_id:
            await db.commit()
        raise
    return conv


async def _turn_model(db: DatabaseBackend, conv: Conversation) -> str | None:
    """Model used by this turn's agent (or first team agent), for seat checks."""
    agent_id = conv.agent_id
    if not agent_id and conv.team_id:
        team = await db.get(Team, conv.team_id)
        agent_id = team.agents[0].id if team and team.agents else None
    if agent_id:
        agent = await db.get(Agent, agent_id)
        if agent:
            return str((agent.llm_config or {}).get("model") or "") or None
    return None


@router.post("", response_model=ConversationOut)
async def create_conversation(
    body: ConversationCreate,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    allowed, reason = await check_org_limits(org_id, db)
    if not allowed:
        logger.warning("conversation creation blocked: %s", reason)
        raise HTTPException(status_code=403, detail=reason)
    conv = Conversation(
        org_id=org_id,
        channel=body.channel or "web",
        agent_id=body.agent_id or None,
        team_id=body.team_id or None,
        external_id=body.external_id or None,
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv


@router.get("", response_model=PageResponse[ConversationOut])
async def list_conversations(
    channel: str | None = None,
    agent_id: str | None = None,
    team_id: str | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    query = select(Conversation).where(Conversation.org_id == org_id)
    if channel:
        query = query.where(Conversation.channel == channel)
    if agent_id:
        query = query.where(Conversation.agent_id == agent_id)
    if team_id:
        query = query.where(Conversation.team_id == team_id)
    items = (await db.execute(query.order_by(Conversation.created_at.desc()).limit(limit + 1).offset(offset))).scalars().all()
    has_more = len(items) > limit
    if has_more:
        items = items[:limit]
    next_cursor = str(offset + limit) if has_more else None
    total = (await db.execute(
        select(__import__('sqlalchemy').func.count(Conversation.id)).where(Conversation.org_id == org_id)
    )).scalar()
    return PageResponse(items=items, next_cursor=next_cursor, has_more=has_more, total=total)


@router.get("/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: str,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    return await _get_conversation(
        db, org_id, conversation_id, source="conversations.api.get_conversation"
    )


@router.get("/search/semantic")
async def semantic_search(q: str = "", top_k: int = 10, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    if not q:
        return {"results": []}
    from sqlalchemy import select as _sel
    from aios.db.models import Conversation, Message
    from aios.core.memory import _embed
    try:
        qvec = _embed(q)
    except Exception:
        qvec = None
    convs = (await db.execute(_sel(Conversation).where(Conversation.org_id == org_id).order_by(Conversation.created_at.desc()).limit(30))).scalars().all()
    scored = []
    for c in convs:
        # last message content
        last = (await db.execute(_sel(Message).where(Message.conversation_id == c.id).order_by(Message.created_at.desc()).limit(1))).scalars().first()
        text = (last.content if last else "") + " " + (c.external_id or "") + " " + c.channel
        if qvec:
            try:
                tvec = _embed(text[:500])
                dot = sum(a*b for a,b in zip(qvec, tvec))
                scored.append((dot, c))
            except Exception:
                if q.lower() in text.lower():
                    scored.append((0.5, c))
        else:
            if q.lower() in text.lower():
                scored.append((1, c))
    scored.sort(key=lambda x: -x[0])
    return {"results": [{"id": c.id, "channel": c.channel, "external_id": c.external_id, "score": round(s,3)} for s,_ in scored[:top_k]]}

@router.get("/{conversation_id}/handover")
async def get_handover(conversation_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    conv = await _get_conversation(db, org_id, conversation_id, source="conversations.api.get_handover")
    h = (conv.extra_data or {}).get("handover", {"status": "bot"})
    pending = []
    try:
        from sqlalchemy import select as _sel

        from aios.db.models import PendingAction

        pending = (await db.execute(_sel(PendingAction).where(PendingAction.conversation_id == conversation_id, PendingAction.status == "pending"))).scalars().all()
        pending = [{"id": p.id, "tool_name": p.tool_name, "tool_args": p.tool_args, "context_summary": p.context_summary} for p in pending]
    except Exception:
        pass
    return {"handover": h, "pending": pending}


@router.post("/{conversation_id}/handover")
async def post_handover(conversation_id: str, body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    conv = await _get_conversation(db, org_id, conversation_id, actor_id=user.id, actor_type="human", source="conversations.api.post_handover")
    action = body.get("action", "take")
    extra = dict(conv.extra_data or {})
    h = dict(extra.get("handover", {}))
    if action == "take":
        h.update({"status": "human", "human_id": user.id, "at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()})
    else:
        h.update({"status": "bot", "human_id": None, "at": None})
    extra["handover"] = h
    conv.extra_data = extra
    await db.commit()
    return {"handover": h}


@router.get("/{conversation_id}/autonomous-trace")
async def get_autonomous_trace(conversation_id: str, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id)):
    conv = await _get_conversation(db, org_id, conversation_id, source="conversations.api.get_autonomous_trace")
    trace = (conv.extra_data or {}).get("autonomous_trace", [])
    # also fetch recent skills for this conversation's agent/team
    skills = []
    try:
        from aios.db.models import Skill
        from sqlalchemy import select as _sel2
        # try to get agent_id from conv
        agent_id = conv.agent_id
        if agent_id:
            result = await db.execute(_sel2(Skill).where(or_(Skill.agent_id == agent_id, Skill.id == agent_id)).order_by(Skill.created_at.desc()).limit(3))
            skills = [{"name": s.name, "description": s.description, "skill_type": s.skill_type} for s in result.scalars().all()]
        elif conv.team_id:
            from aios.db.models import Team
            from sqlalchemy.orm import selectinload
            team = await db.get(Team, conv.team_id, options=[selectinload(Team.agents)])
            if team and team.agents:
                for ag in team.agents[:1]:
                    result = await db.execute(_sel2(Skill).where(or_(Skill.agent_id == ag.id, Skill.id == ag.id)).order_by(Skill.created_at.desc()).limit(3))
                    skills = [{"name": s.name, "description": s.description, "skill_type": s.skill_type} for s in result.scalars().all()]
                    break
    except Exception:
        pass
    return {"trials": trace, "skills": skills}


@router.post("/{conversation_id}/human-reply")
async def human_reply(conversation_id: str, body: dict, db: DatabaseBackend = Depends(get_db_backend), org_id: str = Depends(get_org_id), user=Depends(get_current_user)):
    conv = await _get_conversation(db, org_id, conversation_id, actor_id=user.id, actor_type="human", source="conversations.api.human_reply")
    text = (body.get("content") or body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "content required")
    msg = Message(conversation_id=conversation_id, role="assistant", content=text, org_id=org_id, extra_data={"human": True, "human_id": user.id})
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    # deliver via channel if exists. This used to call a dispatch_outbound
    # that does not exist, so the except-pass below swallowed the AttributeError
    # and every human reply saved fine while never reaching the customer.
    if conv.channel_connection_id:
        try:
            from aios.core.delivery import deliver_message

            # The dedupe key is sha256(conversation | text | inbound id | hour).
            # A bare "{}" leaves the inbound id empty, so an agent repeating the
            # same text twice in an hour had its second reply dropped as a
            # duplicate. This Message row's id is stable across retries of this
            # send and unique per reply.
            await deliver_message(
                None,
                conv.channel_connection_id,
                conv.id,
                text,
                json.dumps({"message_id": msg.id}),
            )
        except Exception:
            logger.exception("human reply delivery failed conv=%s", conv.id)
    return msg


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def get_messages(
    conversation_id: str,
    limit: int = Query(50, le=200),
    before: str | None = None,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
):
    await _get_conversation(db, org_id, conversation_id, source="conversations.api.get_messages")

    query = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    if before:
        query = query.where(Message.id < before)
    result = await db.execute(query)
    return list(reversed(result.scalars().all()))


@router.post("/{conversation_id}/messages", response_model=SendMessageResponse)
async def send_message(
    conversation_id: str,
    body: MessageSend,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    # TODO(Batch2.4): wire record_reading to real outbound "message sent" event when canonical send hook exists (no fake behavior).
    conv = await _get_conversation(db, org_id, conversation_id, actor_id=user.id, actor_type="human", source="conversations.api.send_message")

    msg = Message(
        conversation_id=conversation_id,
        role="user",
        content=body.content,
        org_id=org_id,
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)
    reply_msg: Message | None = None

    # check org limits before routing
    allowed, reason = await check_org_limits(org_id, db, user_id=user.id, model=await _turn_model(db, conv))
    if not allowed:
        reply_msg = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=f"⚠️ {reason}",
            org_id=org_id,
        )
        db.add(reply_msg)
        await db.commit()
        await db.refresh(reply_msg)
        return SendMessageResponse(user_message=MessageOut.model_validate(msg), reply=MessageOut.model_validate(reply_msg) if reply_msg else None)

    if (conv.extra_data or {}).get("handover", {}).get("status") == "human":
        return SendMessageResponse(user_message=MessageOut.model_validate(msg), reply=None)

    # The turn runs in the worker, the same way every channel message does.
    # Running it here pinned the reply to this replica, with no retry and no DLQ.
    from aios.core.dead_letter import write_dlq
    from aios.tasks.queue import enqueue_task

    turn = {
        "message_id": msg.id,
        "conversation_id": conversation_id,
        "text": body.content,
        "org_id": org_id,
        "user_id": user.id,
    }
    job = await enqueue_task(
        "aios.tasks.jobs.conversation_turn_job", turn, _job_id=f"conv-turn:{msg.id}",
    )
    if job is None:
        await write_dlq(
            direction="outbound",
            channel_type="api",
            job_name="aios.tasks.jobs.conversation_turn_job",
            payload={"args": [turn], "kwargs": {}},
            error="enqueue failed: redis unavailable",
            org_id=org_id,
            conversation_id=conversation_id,
        )

    return SendMessageResponse(user_message=MessageOut.model_validate(msg), reply=None)


@router.post("/{conversation_id}/messages/stream")
async def send_message_stream(
    conversation_id: str,
    body: MessageSend,
    request: Request,
    db: DatabaseBackend = Depends(get_db_backend),
    org_id: str = Depends(get_org_id),
    user=Depends(get_current_user),
):
    """SSE streaming endpoint. Yields token/tool_call/done events as JSON."""
    conv = await _get_conversation(db, org_id, conversation_id, actor_id=user.id, actor_type="human", source="conversations.api.send_message_stream")

    msg = Message(conversation_id=conversation_id, role="user", content=body.content, org_id=org_id, extra_data={"handover": (conv.extra_data or {}).get("handover")})
    db.add(msg)
    await db.commit()

    if (conv.extra_data or {}).get("handover", {}).get("status") == "human":
        async def handover_stream():
            yield f"data: {json.dumps({'type': 'token', 'content': '👤 Atendimento humano ativo — agente pausado'})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"
        return StreamingResponse(handover_stream(), media_type="text/event-stream")

    allowed, reason = await check_org_limits(org_id, db, user_id=user.id, model=await _turn_model(db, conv))
    if not allowed:
        async def err_stream():
            yield f"data: {json.dumps({'type': 'token', 'content': f'⚠️ {reason}'})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"
        return StreamingResponse(err_stream(), media_type="text/event-stream")

    async def event_stream():
        try:
            # Direct agent wins in single mode (default), mirroring
            # process_inbound (webhook path) and conversation_turn_job: a
            # both-bound conversation must run the same agent on every
            # entrypoint. Org mode 'multi' flips all three to the team.
            _conv_agent_id = conv.agent_id
            from aios.core.dispatch import org_agent_mode

            _org_multi = await org_agent_mode(db, org_id) == "multi"
            if _conv_agent_id and conv.team_id and _org_multi:
                _conv_agent_id = None
            if _conv_agent_id:
                agent_model = await db.get(Agent, conv.agent_id)
                if agent_model:
                    gov = agent_model.governance_config or {}
                    if gov.get("autonomous", True) or gov.get("autonomy") == "autonomous":
                        from aios.core.autonomous_agent import AutonomousAgent

                        runtime = AutonomousAgent(agent_model)
                        if user.id:
                            runtime.runtime.tool_engine.set_actor_context(actor_user_id=user.id)
                    else:
                        runtime = AgentRuntime(agent_model, actor_user_id=user.id)
                    toks = 0
                    async for ev in runtime.run_stream(conversation_id, body.content, db):
                        if ev.get("tokens"):
                            toks = ev["tokens"]
                        yield f"data: {json.dumps(ev)}\n\n"
                        if ev["type"] == "done":
                            break
                    await track_usage(org_id, db, messages=1, tokens=toks, llm_calls=1)
                    return
            elif conv.team_id:
                team = await db.get(Team, conv.team_id)
                if team and team.agents:
                    pool = [a for a in team.agents if (_org_multi or getattr(a, "status", None) != "archived") and _agent_has_model(a)]
                    if _org_multi:
                        specialists = [a for a in pool if (a.extra_data or {}).get("business_setup") != "business_orchestrator"]
                        if specialists:
                            pool = specialists
                    orch = TeamOrchestrator(team, pool, include_archived=_org_multi)
                    toks = 0
                    async for ev in orch.handle_message_stream(conversation_id, body.content, db):
                        if ev.get("tokens"):
                            toks = ev["tokens"]
                        yield f"data: {json.dumps(ev)}\n\n"
                        if ev["type"] == "done":
                            break
                    await track_usage(org_id, db, messages=1, tokens=toks, llm_calls=1)
                    return
        except Exception:
            logger.exception("Stream failed for conversation %s", conversation_id)
            yield f"data: {json.dumps({'type': 'error', 'error': 'Agent error'})}\n\n"
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")
