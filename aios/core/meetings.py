"""Team standups, manager 1:1s and goal reports posted to Slack.

Transport is stdlib urllib (no new deps). Jobs run daily via ARQ cron and
self-skip unless the right day (standup + 1:1 on Monday, monthly on the 1st).

A team reaches the owner through a ChannelConnection whose config carries
``slack_1on1: true`` — that is the DM channel for reports and ``notify_human``.
When a team has no such connection, reports fall back to the team channel so a
report is never silently dropped.
"""

import json
import logging
import urllib.request

from sqlalchemy import select

logger = logging.getLogger(__name__)

SLACK_API = "https://slack.com/api/chat.postMessage"
SLACK_UPDATE_API = "https://slack.com/api/chat.update"


def _resolve_slack_token(bot_token: str) -> str:
    if bot_token and bot_token.startswith("enc:"):
        try:
            from aios.core.secrets import decrypt_channel_config
            return decrypt_channel_config({"t": bot_token})["t"]
        except Exception:
            logger.warning("meetings: cannot decrypt slack token")
            return ""
    return bot_token or ""


def _slack_call(url: str, bot_token: str, payload: dict) -> bool:
    token = _resolve_slack_token(bot_token)
    if not token:
        return False
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode()).get("ok", False)
    except Exception:
        logger.exception("meetings: slack call failed %s", url)
        return False


def post_to_slack(bot_token: str, channel: str, text: str, blocks=None) -> bool:
    """Post a message via Slack Web API. Returns True on ok.

    `blocks` (Block Kit) rides along when given; `text` stays the fallback
    shown in notifications, per chat.postMessage contract.
    """
    if not bot_token or not channel:
        return False
    payload = {"channel": channel, "text": text}
    if blocks:
        payload["blocks"] = blocks
    return _slack_call(SLACK_API, bot_token, payload)


def update_slack_message(bot_token: str, channel: str, ts: str, blocks, text: str) -> bool:
    """chat.update own bot message (e.g. after a Slack button decision)."""
    if not bot_token or not channel or not ts:
        return False
    return _slack_call(SLACK_UPDATE_API, bot_token,
                       {"channel": channel, "ts": ts, "text": text, "blocks": blocks})


async def team_stats(db, org_id: str, team_id: str, days: int = 7,
                     since=None, until=None) -> dict:
    """Conversations/messages/deals-closed in a window for a team.

    `since`/`until` are explicit datetimes for a real calendar window (the
    monthly report covers the previous calendar month, not "last 31 days").
    `days` is the fallback when no window is given.
    """
    from datetime import datetime, timedelta

    from sqlalchemy import func

    from aios.db.models import Conversation, CrmDeal, Message

    if since is None:
        since = datetime.utcnow() - timedelta(days=days)
    # `until` is exclusive so consecutive calendar windows never double-count.
    end = until or datetime.utcnow()

    conv_ids = (await db.execute(select(Conversation.id).where(
        Conversation.org_id == org_id,
        Conversation.team_id == team_id,
        Conversation.created_at >= since,
        Conversation.created_at < end,
    ))).scalars().all()
    msgs = 0
    if conv_ids:
        msgs = (await db.execute(select(func.count(Message.id)).where(
            Message.conversation_id.in_(conv_ids),
            Message.created_at >= since,
            Message.created_at < end,
        ))).scalar() or 0
    won = (await db.execute(select(func.coalesce(func.sum(CrmDeal.value), 0)).where(
        CrmDeal.org_id == org_id,
        CrmDeal.team_id == team_id,
        CrmDeal.stage == "closed_won",
        CrmDeal.updated_at >= since,
        CrmDeal.updated_at < end,
    ))).scalar() or 0
    return {
        "days": days,
        "since": since.isoformat(),
        "until": end.isoformat(),
        "conversations": len(conv_ids),
        "messages": msgs,
        "won_brl": round(won, 2),
        # Kept for the existing standup/1:1 templates, which read won_7d_brl.
        "won_7d_brl": round(won, 2),
    }


async def team_week_stats(db, org_id: str, team_id: str) -> dict:
    return await team_stats(db, org_id, team_id, days=7)


def standup_text(team_name: str, manager_name: str, stats: dict, goal: dict | None) -> str:
    lines = [
        f":bar_chart: *Weekly — {team_name}* (manager: {manager_name})",
        f"Conversas: {stats['conversations']} | Msgs: {stats['messages']} | Ganho 7d: R${stats['won_7d_brl']:.2f}",
    ]
    if goal and goal.get("target_brl"):
        lines.append(
            f"Meta {goal['year_month']}: R${goal['won_brl']:.2f} / R${goal['target_brl']:.2f} "
            f"({goal['pct']}%, esperado R${goal['expected_brl']:.2f}) — {goal['status']}. "
            f"Projecao: R${goal['projected_brl']:.2f}"
        )
    lines += ["Struggles? Ajustes? Responde nesta thread.", "Gerado pelo AIOS."]
    return "\n".join(lines)


# ── Slack target resolution ──────────────────────────────────────────────

def _target_of(conn) -> dict | None:
    cfg = conn.config if isinstance(conn.config, dict) else {}
    channel, token = cfg.get("slack_channel_id", ""), cfg.get("bot_token", "")
    if not channel or not token:
        return None
    return {
        "conn_id": conn.id,
        "token": token,
        "channel": channel,
        "team_id": getattr(conn, "team_id", None),
        "label": getattr(conn, "label", "") or "",
        "is_1on1": bool(cfg.get("slack_1on1")),
    }


def founder_targets(conns) -> list[dict]:
    """Where founder reports go: the `founder-office` connection, else any 1:1.

    The founder-office connection is matched by label so a report never lands
    in a team room just because a team connection happens to exist.
    """
    targets = [t for t in (_target_of(c) for c in conns) if t is not None]
    office = [t for t in targets if (t.get("label") or "").strip().lower() == "founder-office"]
    if office:
        return office[:1]
    return [t for t in targets if t["is_1on1"]]


def summary_targets(conns) -> list[dict]:
    """Where the summary scoreboard goes: the `company-performance` conn.

    No fallback by design — like the founder report, a scoreboard with
    nowhere to go is omitted rather than dumped in a team room.
    """
    targets = [t for t in (_target_of(c) for c in conns) if t is not None]
    perf = [t for t in targets if (t.get("label") or "").strip().lower() == "company-performance"]
    return perf[:1]


def report_targets(conns, team_id: str) -> list[dict]:
    """Where a team reports to the owner: its DM connection, else team channel.

    `conns` are the org's active slack connections. Returning the team channel
    as fallback is deliberate — a report with nowhere to go is worse than one
    in the wrong room.
    """
    mine = [t for t in (_target_of(c) for c in conns if getattr(c, "team_id", None) == team_id) if t is not None]
    dm = [t for t in mine if t["is_1on1"]]
    room = [t for t in mine if not t["is_1on1"]]
    return dm or room


async def human_slack_targets(org_id: str, team_id: str = "") -> list[dict]:
    """Owner DM connections for an org, optionally narrowed to one team.

    DM-only by design: `notify_human` carries things the owner must not miss,
    and a team room is not a delivery channel for those. Scheduled reports use
    `report_targets`, which does fall back to the team channel.
    """
    from sqlalchemy import select

    from aios.db.backend import db_session
    from aios.db.models import ChannelConnection

    async with db_session() as db:
        stmt = select(ChannelConnection).where(
            ChannelConnection.org_id == org_id,
            ChannelConnection.channel_type == "slack",
            ChannelConnection.is_active == True,  # noqa: E712
        )
        if team_id:
            stmt = stmt.where(ChannelConnection.team_id == team_id)
        conns = (await db.execute(stmt)).scalars().all()
        return [t for t in (_target_of(c) for c in conns) if t and t["is_1on1"]]


# ── Reports ──────────────────────────────────────────────────────────────

_REPORT_PROMPT = """Voce e o gerente do time "{team}". Escreva a atualizacao pro dono da empresa.

Numeros (ja apurados, nao recalcule):
{stats}
Meta {month}: {goal}

Responda em ate 120 palavras, texto simples, sem tabela e sem cabecalho markdown. Cubra nesta ordem:
1. como o time foi na janela;
2. o que voce fez de concreto;
3. se a meta esta em risco: o que voce vai mudar, e ate quando.

Se a meta estiver em dia, diga isso e o que voce quer preservar. Nao invente numero que nao esta
acima — se nao tem dado para alguma coisa, escreva "sem dado".
"""


async def _report_conversation(db, org_id: str, team, manager, kind: str) -> str | None:
    """One reused thread per (team, kind) so the manager keeps report history."""
    from aios.core.limits import check_org_limits
    from aios.db.models import Conversation

    key = f"report:{team.id}:{kind}"
    conv = (await db.execute(
        select(Conversation).where(
            Conversation.org_id == org_id,
            Conversation.external_id == key,
        )
    )).scalars().first()
    if conv:
        return conv.id
    allowed, reason = await check_org_limits(org_id, db)
    if not allowed:
        logger.warning(
            "meetings: report conversation not created for org %s: %s", org_id, reason
        )
        return None
    conv = Conversation(
        org_id=org_id,
        channel="internal",
        external_id=key,
        team_id=team.id,
        agent_id=manager.id,
        extra_data={"report": {"kind": kind, "team_id": team.id}},
    )
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return conv.id


async def manager_narrative(manager, team, stats: dict, goal: dict | None,
                            kind: str) -> str:
    """Ask the manager agent to narrate its own numbers. '' if it can't.

    Returns '' rather than a template when the agent is unreachable, so the
    report says the manager didn't answer instead of inventing one.
    """
    if manager is None or team is None:
        return ""
    from aios.core.orchestrator import _get_runtime

    goal_txt = "sem meta cadastrada"
    if goal and goal.get("target_brl"):
        goal_txt = (
            f"R${goal['won_brl']:.2f} de R${goal['target_brl']:.2f} ({goal['pct']}%), "
            f"esperado R${goal['expected_brl']:.2f} no dia {goal['day']}, "
            f"status {goal['status']}, projecao R${goal['projected_brl']:.2f}"
        )
    window = "ultimos 7 dias" if kind == "weekly" else "o mes fechado"
    prompt = _REPORT_PROMPT.format(
        team=team.name,
        stats=(
            f"Janela: {window}. Conversas: {stats['conversations']}, "
            f"mensagens: {stats['messages']}, ganho: R${stats['won_brl']:.2f}"
        ),
        month=(goal or {}).get("year_month", "n/a"),
        goal=goal_txt,
    )

    from aios.db.backend import db_session
    from aios.db.models import Message

    try:
        async with db_session() as db:
            conv_id = await _report_conversation(
                db, manager.org_id, team=team, manager=manager, kind=kind
            )
        if conv_id is None:
            # Org limit denied creation; skip the narrative instead of
            # running against a missing conversation id.
            logger.warning(
                "manager_narrative: report conversation skipped (org limit) for team %s", team.id
            )
            return ""
        reply = await _get_runtime(manager, None).run(conv_id, prompt)
        text = (reply or "").strip()
        # A failed run returns a reflection/HITL string, not an answer. Publishing
        # that as the team's report would be worse than publishing nothing.
        from aios.core.agent import is_failed_run

        if is_failed_run(text):
            return ""
        async with db_session() as db:
            db.add(Message(
                conversation_id=conv_id, org_id=manager.org_id, role="assistant",
                content=text, agent_id=manager.id,
            ))
            await db.commit()
        return text
    except Exception:
        logger.exception("manager_narrative: manager %s failed", manager.id)
        return ""


def _team_meta_text(goal: dict | None) -> str:
    if not goal or not goal.get("target_brl"):
        return "sem meta cadastrada para este periodo."
    return (
        f"Meta {goal['year_month']}: R${goal['won_brl']:.2f} de R${goal['target_brl']:.2f} "
        f"({goal['pct']}%) — {goal.get('status')}"
    )


def org_report_text(kind: str, org_name: str, teams: list[dict]) -> str:
    """One Slack message for all teams of an org (single active agent setup).

    `teams` entries: {"name", "stats", "goal", "narrative"}.
    """
    title = "Resumo Semanal" if kind == "weekly" else "Resumo Mensal"
    icon = ":bar_chart:" if kind == "weekly" else ":calendar:"
    window = "ultimos 7 dias" if kind == "weekly" else "mes fechado"
    lines = [
        f"{icon} *{title} — {org_name}* (janela: {window})",
        "",
        "*Times*",
    ]
    for t in teams:
        s = t["stats"]
        meta = _team_meta_text(t["goal"])
        leitura = t["narrative"] or "o gerente nao respondeu nesta rodada."
        lines.append(
            f"• {t['name']} — Conversas: {s['conversations']} · mensagens: {s['messages']} · "
            f"ganho: R${s['won_brl']:.2f} | Meta: {meta} | Leitura: {leitura}"
        )
    lines += ["", "*Pontos de atencao*"]
    bullets = []
    if teams and all(t["stats"]["conversations"] == 0 and t["stats"]["messages"] == 0
                     and t["stats"]["won_brl"] == 0 for t in teams):
        bullets.append("Todos os times zerados (0 conversas, 0 mensagens, ganho R$0.00).")
    n_no_meta = sum(1 for t in teams if not (t["goal"] and t["goal"].get("target_brl")))
    if n_no_meta:
        bullets.append(f"{n_no_meta} time(s) sem meta cadastrada para o periodo.")
    n_silent = sum(1 for t in teams if not t["narrative"])
    if n_silent:
        bullets.append(f"{n_silent} time(s) sem leitura do gerente (responder nesta thread vira tarefa do time).")
        bullets.append(f"{n_silent} time(s) sem plano de acao reportado; para atingir objetivos e metas, definir plano.")
    if not bullets:
        bullets.append("Nenhum ponto de atencao identificado.")
    lines += [f"• {b}" for b in bullets]
    return "\n".join(lines)


# ── Founder report (weekly/monthly, org-level view) ───────────────────────
# Deterministic numbers only — this layer never invents a figure. Every
# metric below is a direct count/sum over a named window; the manager
# narrative (LLM) stays confined to the per-team lines.


def _delta(cur, prev) -> str:
    """`(antes {prev}, +x%)` style comparison; honest when prev is 0."""
    if prev == 0:
        return "(antes 0)" if cur == 0 else f"(antes 0, +{cur})"
    pct = (cur - prev) / prev * 100
    if abs(pct) >= 1000:
        return f"(antes {prev}, {cur - prev:+d})"
    return f"(antes {prev}, {pct:+.0f}%)"


def _money(value: float) -> str:
    return f"R${value:.2f}"


async def org_window_metrics(db, org_id: str, start, end) -> dict:
    """Org-level counts/sums for one window [start, end) + queue snapshots.

    `pending`/`pipeline_open` are point-in-time snapshots taken at `end`'s
    report moment; the flow counts (won/lost/created/conv/msg/decided) are
    windowed. Won uses the same close_date-or-updated_at predicate as
    sales_goals.month_progress so report and goal can never disagree.
    """
    from datetime import timedelta

    from sqlalchemy import func, or_

    from aios.db.models import Conversation, CrmDeal, Message, PendingAction

    won_in = or_(
        (CrmDeal.close_date != None) & (CrmDeal.close_date >= start) & (CrmDeal.close_date < end),  # noqa: E711
        (CrmDeal.close_date == None) & (CrmDeal.updated_at >= start) & (CrmDeal.updated_at < end),  # noqa: E711
    )
    won_count, won_brl = (await db.execute(select(
        func.count(CrmDeal.id), func.coalesce(func.sum(CrmDeal.value), 0)).where(
        CrmDeal.org_id == org_id, CrmDeal.stage == "closed_won", won_in))).one()
    lost_count = (await db.execute(select(func.count(CrmDeal.id)).where(
        CrmDeal.org_id == org_id, CrmDeal.stage == "closed_lost",
        CrmDeal.updated_at >= start, CrmDeal.updated_at < end))).scalar() or 0
    created_count, created_brl = (await db.execute(select(
        func.count(CrmDeal.id), func.coalesce(func.sum(CrmDeal.value), 0)).where(
        CrmDeal.org_id == org_id,
        CrmDeal.created_at >= start, CrmDeal.created_at < end))).one()
    conv_count = (await db.execute(select(func.count(Conversation.id)).where(
        Conversation.org_id == org_id,
        Conversation.created_at >= start, Conversation.created_at < end))).scalar() or 0
    msg_count = (await db.execute(select(func.count(Message.id)).where(
        Message.org_id == org_id,
        Message.created_at >= start, Message.created_at < end))).scalar() or 0

    async def _hitl(status: str, column) -> int:
        return (await db.execute(select(func.count(PendingAction.id)).where(
            PendingAction.org_id == org_id, PendingAction.status == status,
            column >= start, column < end))).scalar() or 0

    approved_n = await _hitl("approved", PendingAction.decided_at)
    rejected_n = await _hitl("rejected", PendingAction.decided_at)
    # Expiry stamps no decided_at; count by request date (window requested).
    expired_n = await _hitl("expired", PendingAction.created_at)

    pending_total = (await db.execute(select(func.count(PendingAction.id)).where(
        PendingAction.org_id == org_id, PendingAction.status == "pending"))).scalar() or 0
    from datetime import datetime as _dt
    now = end or _dt.utcnow()
    pending_rows = (await db.execute(select(PendingAction).where(
        PendingAction.org_id == org_id, PendingAction.status == "pending")
        .order_by(PendingAction.created_at.asc()).limit(5))).scalars().all()
    pending = [{
        "id": p.id, "tool": p.tool_name, "risk": p.risk or "low",
        "summary": (p.context_summary or "")[:100],
        "age_days": round((now - p.created_at).total_seconds() / 86400, 1) if p.created_at else 0.0,
    } for p in pending_rows]

    open_stages = CrmDeal.stage.notin_(["closed_won", "closed_lost"])
    open_count, open_brl = (await db.execute(select(
        func.count(CrmDeal.id), func.coalesce(func.sum(CrmDeal.value), 0)).where(
        CrmDeal.org_id == org_id, open_stages))).one()
    stalled = (await db.execute(select(func.count(CrmDeal.id)).where(
        CrmDeal.org_id == org_id, open_stages,
        CrmDeal.updated_at < now - timedelta(days=7)))).scalar() or 0
    unattributed = (await db.execute(select(func.count(CrmDeal.id)).where(
        CrmDeal.org_id == org_id, open_stages,
        CrmDeal.agent_id.is_(None)))).scalar() or 0
    stage_rows = (await db.execute(select(CrmDeal.stage, func.count(CrmDeal.id)).where(
        CrmDeal.org_id == org_id).group_by(CrmDeal.stage))).all()

    return {
        "won_count": int(won_count), "won_brl": round(float(won_brl or 0), 2),
        "lost_count": int(lost_count),
        "created_count": int(created_count), "created_brl": round(float(created_brl or 0), 2),
        "conversations": int(conv_count), "messages": int(msg_count),
        "hitl_approved": int(approved_n), "hitl_rejected": int(rejected_n),
        "hitl_expired": int(expired_n),
        "pending_total": int(pending_total), "pending": pending,
        "pipeline_open_count": int(open_count), "pipeline_open_brl": round(float(open_brl or 0), 2),
        "stalled_open": int(stalled), "unattributed_open": int(unattributed),
        "stages": {s: int(n) for s, n in stage_rows},
    }


def _good_bullets(cur: dict, prev: dict, goal: dict | None) -> list[str]:
    out = []
    if cur["won_count"] > 0 and cur["won_count"] > prev["won_count"]:
        out.append(f"Negocios ganhos subiram: {cur['won_count']} {_money(cur['won_brl'])} {_delta(cur['won_count'], prev['won_count'])}.")
    if cur["conversations"] > prev["conversations"] > 0:
        out.append(f"Conversas em alta: {cur['conversations']} {_delta(cur['conversations'], prev['conversations'])}.")
    if cur["created_count"] > 0:
        out.append(f"Pipeline movimentado: {cur['created_count']} negocio(s) criado(s), {_money(cur['created_brl'])}.")
    if cur["hitl_approved"] + cur["hitl_rejected"] > 0:
        out.append(f"HITL decidido no periodo: {cur['hitl_approved']} aprovado(s), {cur['hitl_rejected']} rejeitado(s).")
    if goal and goal.get("target_brl") and goal.get("status") == "ahead":
        out.append(f"Meta do mes a frente do ritmo: {goal['pct']}% ({_money(goal['won_brl'])} de {_money(goal['target_brl'])}).")
    return out


def _attention_bullets(cur: dict, teams: list[dict], goal: dict | None,
                       detail: bool = True) -> list[str]:
    out = []
    if cur["pending_total"]:
        if detail:
            out.append(f"{cur['pending_total']} HITL aguardando sua decisao (secao Decidir).")
        else:
            out.append(f"{cur['pending_total']} HITL aguardando decisao do founder.")
    if cur["hitl_expired"]:
        out.append(f"{cur['hitl_expired']} HITL expiraram sem decisao (solicitados no periodo) — fila de aprovacao nao esta sendo drenada.")
    if cur["stalled_open"]:
        out.append(f"{cur['stalled_open']} negocio(s) aberto(s) sem atualizacao ha 7d+.")
    if cur["unattributed_open"]:
        out.append(f"{cur['unattributed_open']} negocio(s) aberto(s) sem responsavel.")
    if not cur["conversations"] and not cur["messages"] and not cur["created_count"]:
        out.append("Periodo zerado em conversas, mensagens e negocios criados.")
    if goal and goal.get("target_brl"):
        if goal.get("status") == "behind":
            out.append(f"Meta do mes atras do ritmo: {goal['pct']}% ({_money(goal['won_brl'])} de {_money(goal['target_brl'])}, esperado {_money(goal['expected_brl'])}).")
    elif goal is not None:
        out.append("Sem meta mensal cadastrada para o periodo.")
    n_silent = sum(1 for t in teams if not t.get("narrative"))
    if teams and n_silent:
        out.append(f"{n_silent} time(s) sem leitura do gerente nesta rodada.")
    return out



_REPORT_L10N = {
    "pt": {
        "title_w": "Resumo Semanal", "title_m": "Resumo Mensal",
        "prev_w": "semana anterior", "prev_m": "mes anterior",
        "no_data": "sem dado (0 ganhos)",
        "conversations": "Conversas", "messages": "Mensagens",
        "won": "Negocios ganhos", "lost": "perdidos",
        "created": "Criados no periodo", "pipeline": "pipeline aberto agora",
        "avg_ticket": "Ticket medio ganho", "stages": "Etapa dos negocios",
        "good_h": "O que foi bem", "good_none": "Sem destaque positivo mensuravel no periodo.",
        "attn_h": "Precisa de atencao", "attn_none": "Nenhum ponto de atencao identificado.",
        "decide_h": "Decidir — HITL pendentes",
        "age_recent": "ha menos de 1 dia", "age_days": "ha {n} dia(s)",
        "ytd_h": "Ano ate agora (YTD vs mesmo periodo do ano anterior)",
        "ytd_gain": "Ganho YTD", "ytd_conv": "Conversas YTD",
        "goal_h": "Meta", "goal_none": "sem meta mensal cadastrada.",
        "goal_line": "*Meta {ym}*: {won} de {target} ({pct}%) — {status}.",
        "teams_h": "Times", "no_manager_read": "o gerente nao respondeu nesta rodada.",
        "no_teams": "Nenhum time com leitura neste periodo.",
        "generated": "Gerado pelo AIOS.",
        "result_h": "Resultado (vs {cmp})",
        "team_detail": "• {name} — Conversas: {conv} · mensagens: {msgs} · ganho: {won} | Meta: {meta} | Leitura: {leitura}",
        "team_summary": "• {name} — Conversas: {conv} · mensagens: {msgs} · ganho: {won}",
    },
    "en": {
        "title_w": "Weekly Summary", "title_m": "Monthly Summary",
        "prev_w": "previous week", "prev_m": "previous month",
        "no_data": "no data (0 wins)",
        "conversations": "Conversations", "messages": "Messages",
        "won": "Deals won", "lost": "lost",
        "created": "Created in period", "pipeline": "open pipeline now",
        "avg_ticket": "Avg won ticket", "stages": "Deal stages",
        "good_h": "What went well", "good_none": "No measurable positive highlight in the period.",
        "attn_h": "Needs attention", "attn_none": "No attention items identified.",
        "decide_h": "Decide — pending HITL",
        "age_recent": "less than 1 day ago", "age_days": "{n} day(s) ago",
        "ytd_h": "Year to date (YTD vs same period last year)",
        "ytd_gain": "YTD revenue", "ytd_conv": "YTD conversations",
        "goal_h": "Goal", "goal_none": "no monthly goal registered.",
        "goal_line": "*Goal {ym}*: {won} of {target} ({pct}%) — {status}.",
        "teams_h": "Teams", "no_manager_read": "the manager did not reply this round.",
        "no_teams": "No team reading this period.",
        "generated": "Generated by AIOS.",
        "result_h": "Result (vs {cmp})",
        "team_detail": "• {name} — Conversations: {conv} · messages: {msgs} · revenue: {won} | Goal: {meta} | Reading: {leitura}",
        "team_summary": "• {name} — Conversations: {conv} · messages: {msgs} · revenue: {won}",
    },
    "es": {
        "title_w": "Resumen semanal", "title_m": "Resumen mensual",
        "prev_w": "semana anterior", "prev_m": "mes anterior",
        "no_data": "sin datos (0 ganancias)",
        "conversations": "Conversaciones", "messages": "Mensajes",
        "won": "Negocios ganados", "lost": "perdidos",
        "created": "Creados en el periodo", "pipeline": "pipeline abierto ahora",
        "avg_ticket": "Ticket medio ganado", "stages": "Etapas de negocios",
        "good_h": "Lo que fue bien", "good_none": "Sin destaque positivo medible en el periodo.",
        "attn_h": "Necesita atención", "attn_none": "Ningún punto de atención identificado.",
        "decide_h": "Decidir — HITL pendientes",
        "age_recent": "hace menos de 1 día", "age_days": "hace {n} día(s)",
        "ytd_h": "Año hasta ahora (YTD vs mismo periodo año anterior)",
        "ytd_gain": "Ganancia YTD", "ytd_conv": "Conversaciones YTD",
        "goal_h": "Meta", "goal_none": "sin meta mensual registrada.",
        "goal_line": "*Meta {ym}*: {won} de {target} ({pct}%) — {status}.",
        "teams_h": "Equipos", "no_manager_read": "el gerente no respondió en esta ronda.",
        "no_teams": "Ningún equipo con lectura en este periodo.",
        "generated": "Generado por AIOS.",
        "result_h": "Resultado (vs {cmp})",
        "team_detail": "• {name} — Conversaciones: {conv} · mensajes: {msgs} · ganancia: {won} | Meta: {meta} | Lectura: {leitura}",
        "team_summary": "• {name} — Conversaciones: {conv} · mensajes: {msgs} · ganancia: {won}",
    },
}


def founder_report_text(kind: str, org_name: str, window_label: str,
                        cur: dict, prev: dict, teams: list[dict],
                        goal: dict | None, *, ytd: dict | None = None,
                        prev_ytd: dict | None = None, detail: bool = True,
                        locale: str = "pt") -> str:
    """Founder report: result vs previous window, good news, attention, HITL.

    `detail=False` renders the company-performance summary: same numbers,
    but no HITL item details, no manager narratives, no per-team goals.
    """
    L = _REPORT_L10N.get(locale, _REPORT_L10N["pt"])
    weekly = kind == "weekly"
    title = L["title_w"] if weekly else L["title_m"]
    icon = ":bar_chart:" if weekly else ":calendar:"
    cmp_label = L["prev_w"] if weekly else L["prev_m"]
    avg_ticket = (
        _money(cur["won_brl"] / cur["won_count"]) if cur["won_count"] else L["no_data"]
    )
    lines = [
        f"{icon} *{title} — {org_name}* ({window_label})",
        "",
        f"*{L['result_h'].format(cmp=cmp_label)}*",
        f"• {L['conversations']}: {cur['conversations']} {_delta(cur['conversations'], prev['conversations'])}"
        f" · {L['messages']}: {cur['messages']} {_delta(cur['messages'], prev['messages'])}",
        f"• {L['won']}: {cur['won_count']} · {_money(cur['won_brl'])} {_delta(cur['won_count'], prev['won_count'])}"
        f" · {L['lost']}: {cur['lost_count']} {_delta(cur['lost_count'], prev['lost_count'])}",
        f"• {L['created']}: {cur['created_count']} · {_money(cur['created_brl'])}"
        f" · {L['pipeline']}: {cur['pipeline_open_count']} · {_money(cur['pipeline_open_brl'])}",
        f"• {L['avg_ticket']}: {avg_ticket}",
    ]
    if cur.get("stages"):
        lines.append(f"• {L['stages']}: " + ", ".join(
            f"{s}: {n}" for s, n in sorted(cur["stages"].items())))

    lines += ["", f"*{L['good_h']}*"]
    good = _good_bullets(cur, prev, goal)
    lines += [f"• {b}" for b in good] or [f"• {L['good_none']}"]

    lines += ["", f"*{L['attn_h']}*"]
    attention = _attention_bullets(cur, teams, goal, detail=detail)
    lines += [f"• {b}" for b in attention] or [f"• {L['attn_none']}"]

    if detail and cur["pending"]:
        lines += ["", f"*{L['decide_h']} ({cur['pending_total']})*"]
        for p in cur["pending"]:
            age = L["age_recent"] if p["age_days"] < 1 else L["age_days"].format(n=f"{p['age_days']:.0f}")
            summary = f" — {p['summary']}" if p["summary"] else ""
            lines.append(f"• [{p['risk']}] {p['tool']}{summary} ({age})")

    if ytd is not None and prev_ytd is not None:
        lines += ["", f"*{L['ytd_h']}*"]
        lines.append(
            f"• {L['ytd_gain']}: {_money(ytd['won_brl'])} em {ytd['won_count']} negocio(s) "
            f"{_delta(ytd['won_count'], prev_ytd['won_count'])}"
        )
        lines.append(
            f"• {L['ytd_conv']}: {ytd['conversations']} {_delta(ytd['conversations'], prev_ytd['conversations'])}"
            f" · Mensagens YTD: {ytd['messages']} {_delta(ytd['messages'], prev_ytd['messages'])}"
        )

    if goal and goal.get("target_brl"):
        lines += ["", L["goal_line"].format(
            ym=goal['year_month'], won=_money(goal['won_brl']),
            target=_money(goal['target_brl']), pct=goal['pct'], status=goal.get('status'))]
    elif goal is not None:
        lines += ["", f"*{L['goal_h']}*: {L['goal_none']}"]

    if teams or detail:
        lines += ["", f"*{L['teams_h']}*"]
    if teams:
        for t in teams:
            s = t["stats"]
            if detail:
                meta = _team_meta_text(t["goal"])
                leitura = t["narrative"] or L["no_manager_read"]
                lines.append(L["team_detail"].format(
                    name=t['name'], conv=s['conversations'], msgs=s['messages'],
                    won=_money(s['won_brl']), meta=meta, leitura=leitura))
            else:
                lines.append(L["team_summary"].format(
                    name=t['name'], conv=s['conversations'], msgs=s['messages'],
                    won=_money(s['won_brl'])))
    elif detail:
        lines.append(f"• {L['no_teams']}")
    lines.append(L["generated"])
    return "\n".join(lines)


def _section_blocks(text: str, limit: int = 2900) -> list[dict]:
    """Chunk report text into mrkdwn section blocks (Slack cap 3000 chars)."""
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:  # single over-long line: hard-split
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return [{"type": "section", "text": {"type": "mrkdwn", "text": c}} for c in chunks]


def founder_report_blocks(text: str, base_url: str, pending: list[dict]) -> list[dict] | None:
    """Full founder report as blocks: text sections + per-item HITL buttons.

    Native Approve/Deny buttons carry `approve:<pending_id>` /
    `reject:<pending_id>` values; the webhook decides via the same API
    path as the dashboard. URL buttons stay as fallback (works even
    before the Slack app Interactivity URL is configured). When blocks
    are present Slack renders blocks, not `text` — so the report body
    must live in section blocks.
    """
    if not text:
        return None
    base = (base_url or "").rstrip("/")
    blocks = _section_blocks(text)

    def _url_btn(label: str, path: str, action_id: str, style: str | None = None) -> dict:
        b = {"type": "button",
             "text": {"type": "plain_text", "text": label},
             "url": f"{base}{path}", "action_id": action_id}
        if style:
            b["style"] = style
        return b

    for p in (pending or [])[:5]:
        blocks.append({"type": "actions", "elements": [
            {"type": "button",
             "text": {"type": "plain_text", "text": "Aprovar"},
             "style": "primary", "action_id": "hitl_approve",
             "value": f"approve:{p['id']}"},
            {"type": "button",
             "text": {"type": "plain_text", "text": "Negar"},
             "style": "danger", "action_id": "hitl_reject",
             "value": f"reject:{p['id']}"},
        ]})
    if base:
        elements = []
        if pending:
            elements.append(_url_btn("Pendencias no painel", "/dashboard/approvals?status=pending",
                                     "open_approvals", "primary"))
        elements.append(_url_btn("Abrir CRM", "/dashboard/crm", "open_crm"))
        elements.append(_url_btn("Painel", "/dashboard", "open_dashboard"))
        blocks.append({"type": "actions", "elements": elements})
    return blocks


def decided_message_blocks(blocks, action_id: str, label: str) -> list[dict]:
    """Remove the decided item's buttons from a message; append the outcome."""
    out = []
    for b in blocks or []:
        if b.get("type") == "actions":
            elements = b.get("elements") or []
            if any(str(e.get("value") or "").endswith(f":{action_id}") for e in elements):
                continue
        out.append(b)
    out.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*{label}*"}})
    return out
