"""Usage tracking and plan limit enforcement per org.

The per-run gate reads the usage counters under a short row lock, then the
authoritative increment happens in `track_usage` at the end of the turn.
Holding that lock across a model call used to serialize every concurrent
turn of one org, so instead the run-start gate (reserve=True) also records
a short-lived Redis reservation — an estimate of this run's tokens — and
later gates count in-flight reservations beside recorded spend. The
reservation is an estimate with a TTL, not a settlement: when the real
usage lands in `track_usage` the recorded counters take over.
"""

import logging
import uuid as _uuid
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from sqlalchemy import func, select, text

from aios.config import PLANS, DEFAULT_PLAN
from aios.db.models import Agent, Organization, OrganizationMembership, UsageRecord

logger = logging.getLogger(__name__)

# Test seam: replace with an async context manager yielding the caller's fake
# session. Production always uses a separate, short-lived session below.
_usage_session_factory = None


@asynccontextmanager
async def _usage_session(db):
    """Short session for the usage read + row lock.

    The lock must not ride on the caller's session: callers hold it across a
    whole agent turn (inbound turns take it before the first LLM call and only
    commit after the model answers), so every concurrent turn of the same org
    queued on that row. The check is advisory — the authoritative increment is
    track_usage — so a small separate transaction is enough to keep the
    read-then-act race bounded.
    """
    if _usage_session_factory is not None:
        async with _usage_session_factory() as session:
            yield session
        return

    from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend
    from aios.db.engine import async_session
    from aios.db.rls import apply_rls_org_context

    session = async_session()
    try:
        # None falls back to the task-scoped RLS org in the helper.
        await apply_rls_org_context(session, org_id=getattr(db, "_org_id", None))
        yield SQLAlchemyBackend(session=session)
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


def _get_plan(org: Organization) -> str:
    return (org.extra_data or {}).get("plan", DEFAULT_PLAN)


def _plan_limit(org: Organization, key: str):
    plan_name = _get_plan(org)
    limits = PLANS.get(plan_name, PLANS[DEFAULT_PLAN])
    return limits.get(key)


def _fx() -> float:
    """USD -> BRL from settings, so one env var moves every cost figure."""
    try:
        from aios.config import settings as _s
        return float(_s.usd_brl_rate)
    except Exception:
        return 5.5


async def _is_sqlite(db) -> bool:
    """True when the backend is SQLite (tests, local dev). Postgres is the target."""
    try:
        # Accept backend wrapper (db._sess) or raw AsyncSession (tests call core
        # helpers directly with the session).
        sess = await db._sess() if hasattr(db, "_sess") else db  # noqa: SLF001 - internal but the only handle we have
        bind = sess.get_bind() if hasattr(sess, "get_bind") else None
        return bool(bind and bind.dialect.name == "sqlite")
    except Exception:
        return False


MAX_ALLOWED_MODELS = 32
MAX_ALLOWED_MODEL_LEN = 200


def normalize_allowed_models(raw: Any) -> list[str] | None:
    """Normalize per-user model allowlist. Empty/None -> None (plan governs).

    Accepts list or comma-separated string. Dedupes preserving order, strips,
    drops empties, caps count+length. No silent shadowing semantics here.
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        items = raw.split(",")
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return None
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        model = str(item or "").strip()
        if not model:
            continue
        if len(model) > MAX_ALLOWED_MODEL_LEN:
            model = model[:MAX_ALLOWED_MODEL_LEN]
        if model in seen:
            continue
        seen.add(model)
        out.append(model)
        if len(out) >= MAX_ALLOWED_MODELS:
            break
    return out or None


def org_has_legacy_seats(org: Any | None) -> bool:
    seats = (org.extra_data or {}).get("seats") if org else None
    return isinstance(seats, dict) and bool(seats)


def seat_allows_model(
    org: Any | None,
    user_id: str | None,
    model: str | None,
    membership_allowed_models: list | None = None,
) -> bool:
    """Per-seat allowed models. org.extra_data.seats wins; else membership row.

    Gate needs both user and model; unset -> allowed (org plan governs).
    Explicit list -> exact match, deny otherwise.
    """
    if not org or not user_id or not model:
        return True
    seats = (org.extra_data or {}).get("seats") or {}
    if isinstance(seats, dict) and seats:
        allowed = seats.get(user_id) or []
    else:
        allowed = membership_allowed_models or []
    if not allowed:
        return True
    return any(str(m) == str(model) for m in allowed)


# --- Per-run reservations (Redis sorted set, TTL window) -------------------
# Estimate, not settlement: tokens are guessed from the org's own average
# run this month (clamped), holds expire after the window, and recorded
# UsageRecord counters remain authoritative once track_usage lands.
RUN_RESERVE_DEFAULT_TOKENS = 16_000
RUN_RESERVE_MIN_TOKENS = 4_000
RUN_RESERVE_MAX_TOKENS = 50_000
RUN_RESERVE_WINDOW_S = 600


def _reserve_key(org_id: str) -> str:
    return f"aios:reserve:{org_id}:{date.today().strftime('%Y%m')}"


def _estimate_run_tokens(monthly_tokens: int, monthly_calls: int) -> int:
    if monthly_calls and monthly_tokens:
        avg = monthly_tokens // max(1, monthly_calls)
        return int(min(RUN_RESERVE_MAX_TOKENS, max(RUN_RESERVE_MIN_TOKENS, avg)))
    return RUN_RESERVE_DEFAULT_TOKENS


async def _run_reserve_holds(org_id: str) -> int:
    """Tokens held by in-flight runs inside the reservation window."""
    try:
        import time as _time

        from aios.tasks.queue import get_redis_pool

        pool = await get_redis_pool()
        now = _time.time()
        key = _reserve_key(org_id)
        await pool.zremrangebyscore(key, "-inf", now - RUN_RESERVE_WINDOW_S)
        rows = await pool.zrangebyscore(key, now - RUN_RESERVE_WINDOW_S, "+inf", withscores=True)
        total = 0
        for row in rows or []:
            member = row[0] if isinstance(row, (list, tuple)) else row
            if isinstance(member, bytes):
                member = member.decode()
            total += int(str(member).split(":", 1)[0] or 0)
        return total
    except Exception:
        return 0


async def _reserve_run(org_id: str, tokens: int) -> None:
    try:
        import time as _time

        from aios.tasks.queue import get_redis_pool

        pool = await get_redis_pool()
        key = _reserve_key(org_id)
        await pool.zadd(key, {f"{int(tokens)}:{_uuid.uuid4().hex}": _time.time()})
        await pool.expire(key, RUN_RESERVE_WINDOW_S + 60)
    except Exception:
        pass


async def _agent_monthly_spend_brl(usage_db, org_id: str, agent_ids: list[str], start_month: str, cost_per_token_usd: float) -> float:
    """Agent-scoped spend estimate: AgentMetric tokens x org avg cost/token."""
    if not agent_ids:
        return 0.0
    from aios.db.models import AgentMetric

    tokens = (await usage_db.execute(
        select(func.coalesce(func.sum(AgentMetric.tokens), 0)).where(
            AgentMetric.org_id == org_id,
            AgentMetric.agent_id.in_(agent_ids),
            AgentMetric.hour >= start_month,
        )
    )).scalar() or 0
    return float(tokens) * float(cost_per_token_usd or 0.0) * _fx()


async def check_org_limits(org_id: str, db, user_id: str | None = None, model: str | None = None, agent_id: str | None = None, reserve: bool = False) -> tuple[bool, str]:
    """Check if org can execute another agent run. Returns (allowed, reason).

    Best-effort SELECT FOR UPDATE on today's UsageRecord row reduces
    double-spending on concurrent runs. The lock lives in its own short
    transaction (`_usage_session`), not on the caller's turn session, so it is
    released before the model call instead of after the first response.
    `track_usage` remains authoritative for recorded spend. With
    reserve=True (the per-run gate in AgentRuntime) a passing check also
    records a Redis reservation estimated from this org's average run, so
    parallel runs started together cannot all pass against the same
    remaining headroom. `agent_id` enables agent/team-scoped Budget gates.

    user_id + model plumb the per-seat allowlist gate; unset -> org plan governs.
    """
    org = await db.get(Organization, org_id)
    if not org:
        return False, "Organization not found"

    if not org.is_active:
        return False, "Organization is suspended"

    # license_status was written by the anti-tamper control (aios/api/license.py
    # sets "suspended"/"banned") but never read anywhere, so a banned org kept
    # running on a full plan. Honour it here, next to the is_active gate.
    status = (getattr(org, "license_status", None) or "active").lower()
    if status not in ("active", "", "trial"):
        return False, f"Organization is {status}"

    if user_id and model:
        membership_models = None
        try:
            membership_models = (
                await db.execute(
                    select(OrganizationMembership.allowed_models).where(
                        OrganizationMembership.org_id == org_id,
                        OrganizationMembership.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
        except Exception:
            # Legacy DB before the allowed_models column: org seats still govern.
            logger.warning("seat membership lookup failed; falling back to org seats", exc_info=True)
        if not seat_allows_model(org, user_id, model, membership_models):
            return False, f"Seat {user_id} not allowed for model {model}"

    from aios.config import settings as _settings
    if _settings.internal_mode:
        return True, ""  # ferramenta interna: quotas SaaS desligadas, tracking continua

    if (org.extra_data or {}).get("unlimited"):
        return True, ""

    plan_name = _get_plan(org)
    limits = PLANS.get(plan_name, PLANS[DEFAULT_PLAN])

    # NOTE: max_agents / max_teams are *resource count* quotas, checked where
    # the resource is created (POST /api/agents, POST /api/teams). They used to
    # be checked here too, on the assumption that this function only runs at
    # create time — but it is the run gate: once an org reached its agent
    # quota, every run of its own already-deployed agents was denied with
    # "Plan limit: max N active agents". One org, zero replies. Only spend
    # belongs in a per-run gate.
    #
    # bounded daily/monthly budget check: short row lock, then release
    today = date.today().isoformat()
    start_month = date.today().replace(day=1).isoformat()

    max_msgs = limits.get("max_messages_per_day", 99999)
    max_tokens: int = limits.get("max_tokens_per_month", 999999999)
    _mc = limits.get("max_cost_brl")
    max_cost_brl: float | None = float(_mc) if isinstance(_mc, (int, float)) else None
    monthly_tokens_val: int | None = None
    monthly_spend_usd = 0.0
    est_run_tokens = RUN_RESERVE_DEFAULT_TOKENS
    cost_per_token_usd = 0.0

    if max_msgs != 99999 or max_tokens != 999999999 or (max_cost_brl and max_cost_brl != 999999):
        # Lock the current day's usage row (creates if missing) to prevent races.
        # Params must be bound into the statement: DatabaseBackend.execute(stmt)
        # takes a single argument and rejects a positional params dict.
        async with _usage_session(db) as usage_db:
            # SQLite: a second connection cannot write while the caller
            # holds an open transaction (e.g. the task claim in
            # run_shared_task), so skip the create-if-missing; the row is
            # created by track_usage on the authoritative path.
            if not await _is_sqlite(usage_db):
                await usage_db.execute(
                    text("""
                        INSERT INTO usage_records
                            (id, org_id, date, messages, llm_tokens, llm_calls, cost_usd,
                             whatsapp_messages, whatsapp_cost_usd)
                        VALUES (:id, :org_id, :date, 0, 0, 0, 0, 0, 0)
                        ON CONFLICT (org_id, date) DO NOTHING
                    """).bindparams(id=_uuid.uuid4().hex, org_id=org_id, date=today),
                )

            # Now lock the row for update. FOR UPDATE is Postgres/MySQL only —
            # SQLite rejects it outright, and it serialises writers anyway.
            for_update = "" if await _is_sqlite(usage_db) else " FOR UPDATE"
            usage_row = (await usage_db.execute(
                text(
                    "SELECT * FROM usage_records WHERE org_id = :org_id AND date = :date"
                    + for_update
                ).bindparams(org_id=org_id, date=today),
            )).mappings().first()

            if usage_row:
                msgs_used = usage_row["messages"]
            else:
                msgs_used = 0

            # Check daily message limit
            if max_msgs != 99999 and msgs_used >= max_msgs:
                return False, f"Daily message limit reached ({max_msgs}/{plan_name} plan)"

            # One org-scoped monthly aggregate feeds token, cost, budget and soft
            # warning gates — the old four call sites issued three duplicate SUMs.
            agg = (await usage_db.execute(
                select(
                    func.coalesce(func.sum(UsageRecord.llm_tokens), 0),
                    func.coalesce(func.sum(UsageRecord.cost_usd), 0),
                    func.coalesce(func.sum(UsageRecord.whatsapp_cost_usd), 0),
                    func.coalesce(func.sum(UsageRecord.llm_calls), 0),
                ).where(UsageRecord.org_id == org_id, UsageRecord.date >= start_month)
            )).one()
            monthly_tokens_val = int(agg[0])
            monthly_spend_usd = float(agg[1]) + float(agg[2])
            from aios.config import MODEL_COST_UNKNOWN_PER_1K

            cost_per_token_usd = (
                monthly_spend_usd / monthly_tokens_val
                if monthly_tokens_val
                else float(MODEL_COST_UNKNOWN_PER_1K) / 1000.0
            )
            est_run_tokens = _estimate_run_tokens(
                monthly_tokens_val, int(agg[3] or 0) if len(agg) > 3 else 0
            )
            holds_tokens = await _run_reserve_holds(org_id)

            # Check monthly token limit (sum from start of month), counting
            # in-flight run reservations so parallel starts share one headroom.
            if max_tokens != 999999999:
                if monthly_tokens_val + holds_tokens >= max_tokens:
                    return False, f"Monthly token limit reached ({max_tokens}/{plan_name} plan)"

            # Check monthly cost guardrail (BRL estimate: USD * 5.5)
            if max_cost_brl and max_cost_brl != 999999:
                total_brl = (monthly_spend_usd + holds_tokens * cost_per_token_usd) * _fx()
                if total_brl >= max_cost_brl:
                    return False, f"Teto custo estimado R${max_cost_brl:.0f} atingido (uso R${total_brl:.2f} no mês) — plano {plan_name}. Upgrade em /dashboard/billing"

            # Budget check: alerts at 80%+ always; blocks only when the owner
            # set block_on_exceed (default True on create). creation budgets
            # stay forecast-only. Agent/team-scoped budgets need agent_id and
            # spend via AgentMetric tokens x org avg cost/token (estimate).
            try:
                from aios.db.models import Budget, team_agents

                budgets = (await usage_db.execute(select(Budget).where(Budget.org_id == org_id))).scalars().all()
                operational = [b for b in budgets if b.type != "creation"]
                org_spent_brl = monthly_spend_usd * _fx()
                for b in operational:
                    scope = b.scope or {}
                    scoped_agents = [str(a) for a in (scope.get("agents") or [])]
                    scoped_teams = [str(t) for t in (scope.get("teams") or [])]
                    if scoped_agents:
                        if not agent_id or agent_id not in scoped_agents:
                            continue
                        spent_brl = await _agent_monthly_spend_brl(
                            usage_db, org_id, scoped_agents, start_month, cost_per_token_usd
                        )
                    elif scoped_teams:
                        member_ids = [
                            str(r) for r in (await usage_db.execute(
                                select(team_agents.c.agent_id).where(
                                    team_agents.c.team_id.in_(scoped_teams)
                                )
                            )).scalars().all()
                        ]
                        if not agent_id or agent_id not in member_ids:
                            continue
                        spent_brl = await _agent_monthly_spend_brl(
                            usage_db, org_id, member_ids, start_month, cost_per_token_usd
                        )
                    else:
                        spent_brl = org_spent_brl
                    if not b.amount_brl:
                        continue
                    pct = spent_brl / b.amount_brl * 100
                    if getattr(b, "block_on_exceed", True) and spent_brl >= b.amount_brl:
                        return False, f"Budget '{b.name}' atingido (R${spent_brl:.2f}/R${b.amount_brl:.0f}) — ajuste em /dashboard/billing"
                    if pct >= 80:
                        logger.warning("Budget %s %s%% org %s (R$%.2f/R$%.0f)", b.name, round(pct), org_id, spent_brl, b.amount_brl)
                        try:
                            from aios.tasks.queue import enqueue_job

                            await enqueue_job("aios.tasks.jobs.budget_alert_job", {"org_id": org_id, "budget_id": b.id, "pct": round(pct), "spent_brl": spent_brl})
                        except Exception:
                            pass
            except Exception:
                logger.debug("budget check failed (plan gate still applies)", exc_info=True)

    # soft limit warnings (80/90) without blocking
    try:
        pct = 0
        if max_tokens != 999999999 and monthly_tokens_val is not None:
            pct = round(monthly_tokens_val / max_tokens * 100, 1) if max_tokens else 0
        if 80 <= pct < 100:
            logger.warning("Quota soft limit %s%% for org %s (plan %s)", pct, org_id, plan_name)
            try:
                from aios.tasks.queue import enqueue_job
                await enqueue_job("aios.tasks.jobs.quota_alert_job", {"org_id": org_id, "pct": pct, "plan": plan_name})
            except Exception:
                import asyncio as _aio
                _aio.create_task(_send_quota_alert(org_id, pct, plan_name))
    except Exception:
        pass
    if reserve and monthly_tokens_val is not None:
        await _reserve_run(org_id, est_run_tokens)
    return True, ""


_QUOTA_EMAIL = {
    "pt": ("AIOS uso {pct}% do limite ({plan})", "Seu uso atingiu {pct}% dos tokens do plano {plan}. Projeção pode estourar. Considere upgrade em /dashboard/billing"),
    "en": ("AIOS usage at {pct}% of the limit ({plan})", "Your usage reached {pct}% of plan {plan} tokens. Projected to exceed. Consider upgrading at /dashboard/billing"),
    "es": ("AIOS uso al {pct}% del límite ({plan})", "Tu uso llegó al {pct}% de tokens del plan {plan}. Proyección desuperación. Considera mejorar en /dashboard/billing"),
}
_BUDGET_EMAIL = {
    "pt": ("AIOS orçamento '{name}' em {pct}%", "O orçamento '{name}' atingiu {pct}% (R${spent:.2f} de R${amount:.0f})."),
    "en": ("AIOS budget '{name}' at {pct}%", "Budget '{name}' reached {pct}% (R${spent:.2f} of R${amount:.0f})."),
    "es": ("AIOS presupuesto '{name}' al {pct}%", "El presupuesto '{name}' llegó al {pct}% (R${spent:.2f} de R${amount:.0f})."),
}


async def _send_quota_alert(org_id: str, pct: float, plan: str):
    try:
        from aios.db.backend import db_session
        from aios.db.models import Organization

        async with db_session() as db:
            org = await db.get(Organization, org_id)
            if not org:
                return
            # avoid spam: only once per day per threshold
            extra = dict(org.extra_data or {})
            last = extra.get("_quota_alert", {})
            import datetime as _dt

            today = _dt.date.today().isoformat()
            if last.get("date") == today and last.get("pct") == pct:
                return
            extra["_quota_alert"] = {"pct": pct, "date": today}
            org.extra_data = extra
            await db.commit()
            # email if SMTP configured
            from aios.config import settings

            if settings.smtp_host and org:
                try:
                    from aios.tools.send_email import SendEmailTool

                    tool = SendEmailTool()
                    # find owner email
                    from sqlalchemy import select as _sel
                    from aios.db.models import User

                    owner = (await db.execute(_sel(User).where(User.org_id == org_id).order_by(User.created_at))).scalars().first()
                    if owner and owner.email:
                        from aios.core.org_settings import resolve_locale

                        _loc = await resolve_locale(org_id, str(owner.id), db)
                        _subj, _body = _QUOTA_EMAIL.get(_loc, _QUOTA_EMAIL["pt"])
                        await tool.run(to=owner.email, subject=_subj.format(pct=pct, plan=plan), body=_body.format(pct=pct, plan=plan))
                except Exception:
                    pass
    except Exception:
        pass


async def _send_budget_alert(org_id: str, budget_id: str, pct: float, spent_brl: float):
    """Mirror of _send_quota_alert for monetary budgets.

    Dedups once per day per threshold in org.extra_data; emails the owner
    when SMTP is configured. Never raises — telemetry must not break billing.
    """
    try:
        from aios.db.backend import db_session
        from aios.db.models import Budget, Organization

        async with db_session() as db:
            org = await db.get(Organization, org_id)
            budget = await db.get(Budget, budget_id)
            if not org or not budget:
                return
            extra = dict(org.extra_data or {})
            last = extra.get("_budget_alert", {})
            import datetime as _dt

            today = _dt.date.today().isoformat()
            if last.get("date") == today and last.get("pct") == pct and last.get("budget_id") == budget_id:
                return
            extra["_budget_alert"] = {"pct": pct, "date": today, "budget_id": budget_id}
            org.extra_data = extra
            await db.commit()
            from aios.config import settings

            if settings.smtp_host:
                try:
                    from aios.tools.send_email import SendEmailTool

                    from sqlalchemy import select as _sel
                    from aios.db.models import User

                    owner = (await db.execute(_sel(User).where(User.org_id == org_id).order_by(User.created_at))).scalars().first()
                    if owner and owner.email:
                        from aios.core.org_settings import resolve_locale

                        _loc = await resolve_locale(org_id, str(owner.id), db)
                        _subj, _body = _BUDGET_EMAIL.get(_loc, _BUDGET_EMAIL["pt"])
                        tool = SendEmailTool()
                        await tool.run(
                            to=owner.email,
                            subject=_subj.format(name=budget.name, pct=pct),
                            body=_body.format(name=budget.name, pct=pct, spent=spent_brl, amount=budget.amount_brl or 0),
                        )
                except Exception:
                    pass
    except Exception:
        pass


async def track_usage(
    org_id: str,
    db,
    messages: int = 1,
    tokens: int = 0,
    llm_calls: int = 1,
    cost_usd: float = 0.0,
    *,
    model: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    provider: str | None = None,
    cost_kind: str = "internal",
    attribution: dict | None = None,
):
    """Atomically increment usage counters — prevents double-counting on concurrent runs.

    UsageRecord holds aggregates; detail also persisted in usage_attributions.
    cost_kind: internal|customer|shared — explicit separation flag for downstream billing.
    """
    today = date.today().isoformat()

    # Atomic upsert with increment (PostgreSQL/SQLite compatible)
    await db.execute(
        text("""
            INSERT INTO usage_records
                (id, org_id, date, messages, llm_tokens, llm_calls, cost_usd,
                 whatsapp_messages, whatsapp_cost_usd)
            VALUES (:id, :org_id, :date, :messages, :tokens, :calls, :cost, 0, 0)
            ON CONFLICT (org_id, date) DO UPDATE SET
                messages = usage_records.messages + :messages,
                llm_tokens = usage_records.llm_tokens + :tokens,
                llm_calls = usage_records.llm_calls + :calls,
                cost_usd = usage_records.cost_usd + :cost
        """).bindparams(
            id=_uuid.uuid4().hex,
            org_id=org_id, date=today, messages=messages,
            tokens=tokens, calls=llm_calls, cost=cost_usd,
        ),
    )
    if model or provider or attribution or cost_usd or input_tokens is not None or output_tokens is not None:
        try:
            from aios.db.models import UsageAttribution

            db.add(UsageAttribution(
                org_id=org_id,
                date=today,
                model=model,
                provider=provider,
                cost_kind=cost_kind,
                input_tokens=input_tokens or 0,
                output_tokens=output_tokens or 0,
                total_tokens=tokens,
                cost_usd=cost_usd,
                attribution=attribution or {},
            ))
        except Exception:
            logger.warning("usage attribution row failed for org %s", org_id, exc_info=True)
    await db.commit()

    try:
        logger.info(
            "usage_attribution org=%s model=%s provider=%s cost_usd=%.6f kind=%s input=%s output=%s total=%s attr=%s",
            org_id,
            model,
            provider,
            float(cost_usd or 0),
            cost_kind,
            input_tokens,
            output_tokens,
            tokens,
            attribution or {},
        )
    except Exception:
        pass

    try:
        if cost_usd:
            from prometheus_client import Counter as _PC

            c = _PC("aios_cost_usd_total", "cost", ["kind"])
            try:
                c.labels(kind=cost_kind).inc(cost_usd)
            except Exception:
                c.inc(cost_usd)
    except Exception:
        pass


async def get_usage_summary(org_id: str, db) -> dict:
    today = date.today().isoformat()
    record = (
        await db.execute(select(UsageRecord).where(UsageRecord.org_id == org_id, UsageRecord.date == today))
    ).scalar_one_or_none()
    return {
        "messages_today": record.messages if record else 0,
        "llm_calls_today": record.llm_calls if record else 0,
        "tokens_today": record.llm_tokens if record else 0,
        "cost_today": round(record.cost_usd if record and record.cost_usd else 0, 4),
    }


async def detect_cost_anomalies(org_id: str, db, window_days: int = 7, multiplier: float = 2.0) -> list[dict]:
    """Flag days whose LLM spend exceeds `multiplier` × trailing median.

    Tier-0: SQL read + Python median; no LLM, no writes, no side effects.
    """
    import statistics
    from datetime import timedelta

    if window_days < 3:
        return []
    today = date.today()
    start = today - timedelta(days=window_days * 2)
    rows = (await db.execute(
        select(UsageRecord).where(
            UsageRecord.org_id == org_id,
            UsageRecord.date >= start.isoformat(),
            UsageRecord.date <= today.isoformat(),
        )
    )).scalars().all()
    by_day = {r.date: float(r.cost_usd or 0) for r in rows}
    anomalies = []
    for offset in range(window_days):
        day = today - timedelta(days=offset)
        baseline = [
            by_day[(day - timedelta(days=lag)).isoformat()]
            for lag in range(1, window_days + 1)
            if (day - timedelta(days=lag)).isoformat() in by_day
        ]
        if len(baseline) < 3:
            continue
        median = statistics.median(baseline)
        cost = by_day.get(day.isoformat(), 0.0)
        if median <= 0 or cost <= median * multiplier:
            continue
        anomalies.append({
            "date": day.isoformat(),
            "cost_usd": round(cost, 4),
            "baseline_usd": round(median, 4),
            "ratio": round(cost / median, 2),
        })
    return anomalies


async def get_monthly_usage(org_id: str, db) -> dict:
    import datetime as _dt
    from datetime import timedelta

    today = _dt.date.today()
    start_month = today.replace(day=1).isoformat()
    import calendar

    days_in_month_num = calendar.monthrange(today.year, today.month)[1]
    day_of_month = today.day

    records = (await db.execute(select(UsageRecord).where(UsageRecord.org_id == org_id, UsageRecord.date >= start_month))).scalars().all()
    total_tokens = sum(r.llm_tokens for r in records)
    total_messages = sum(r.messages for r in records)
    total_calls = sum(r.llm_calls for r in records)
    total_cost = sum(r.cost_usd or 0 for r in records)
    # WhatsApp conversation charges are tracked separately. Leaving them out made
    # the billing page's "Custo AIOS" show only the LLM share, so for a WhatsApp
    # product the headline cost was understated.
    whatsapp_messages = sum(getattr(r, "whatsapp_messages", 0) or 0 for r in records)
    whatsapp_cost = sum(getattr(r, "whatsapp_cost_usd", 0) or 0 for r in records)
    avg_daily_cost = total_cost / max(day_of_month, 1)
    forecast_cost = avg_daily_cost * days_in_month_num
    forecast_tokens = (total_tokens / max(day_of_month, 1)) * days_in_month_num if day_of_month else 0

    org = await db.get(Organization, org_id)
    plan_name = (org.extra_data or {}).get("plan", DEFAULT_PLAN) if org else DEFAULT_PLAN
    limits = PLANS.get(plan_name, PLANS[DEFAULT_PLAN])
    max_tokens: int = limits.get("max_tokens_per_month", 999999999)
    max_msgs_day = limits.get("max_messages_per_day", 99999)
    pct_tokens = round(total_tokens / max_tokens * 100, 1) if max_tokens and max_tokens != 999999999 else 0
    pct_cost_vs_plan = pct_tokens

    # billing cycle info
    remaining_days = days_in_month_num - day_of_month
    next_billing = (today.replace(day=1) + timedelta(days=days_in_month_num)).isoformat()

    # build daily series for chart
    daily_series = [{"date": r.date, "tokens": r.llm_tokens, "cost": round(r.cost_usd or 0, 4), "messages": r.messages} for r in sorted(records, key=lambda x: x.date)]

    # status
    status = "ok"
    if pct_tokens >= 90:
        status = "critical"
    elif pct_tokens >= 75:
        status = "warning"
    elif pct_tokens >= 50:
        status = "attention"

    return {
        "period": f"{start_month} → {today.isoformat()}",
        "next_billing": next_billing,
        "remaining_days": remaining_days,
        "days_in_month": days_in_month_num,
        "day_of_month": day_of_month,
        "plan": plan_name,
        "max_tokens": max_tokens,
        "max_msgs_day": max_msgs_day,
        "total_tokens": total_tokens,
        "total_messages": total_messages,
        "total_calls": total_calls,
        "total_cost": round(total_cost, 4),
        "whatsapp_messages": whatsapp_messages,
        "whatsapp_cost_usd": round(whatsapp_cost, 4),
        # what the platform actually bills: LLM + WhatsApp. Both are already USD,
        # so callers must apply FX exactly once.
        "total_cost_all": round(total_cost + whatsapp_cost, 4),
        "avg_daily_cost": round(avg_daily_cost, 4),
        "avg_daily_tokens": int(total_tokens / max(day_of_month, 1)) if day_of_month else 0,
        "forecast_cost": round(forecast_cost, 4),
        "forecast_tokens": int(forecast_tokens),
        "pct_tokens": pct_tokens,
        "pct_cost_vs_plan": pct_cost_vs_plan,
        "status": status,
        "daily_series": daily_series,
        "will_exceed": forecast_tokens > max_tokens if max_tokens != 999999999 else False,
        "days_until_pay": remaining_days,
        "cost_today": round(records[-1].cost_usd if records and records[-1].date == today.isoformat() else 0, 4) if records else 0,
    }


async def get_agent_usage_breakdown(org_id: str, db) -> list[dict]:
    from aios.db.models import AgentMetric
    import datetime as _dt

    today = _dt.date.today()
    start_month = today.replace(day=1).isoformat().replace("-", "-")[:7]  # YYYY-MM
    # fetch metrics for current month prefix match on hour (YYYY-MM-DD-HH)
    q = select(AgentMetric).where(AgentMetric.org_id == org_id, AgentMetric.hour >= start_month)
    rows = (await db.execute(q)).scalars().all()
    agg: dict[str, dict] = {}
    for r in rows:
        agg.setdefault(r.agent_id, {"agent_id": r.agent_id, "tokens": 0, "messages": 0, "cost": 0, "calls": 0})
        agg[r.agent_id]["tokens"] += r.tokens
        agg[r.agent_id]["messages"] += r.messages
        # cost estimate per agent: use tracing default
        from aios.core.tracing import estimate_cost

        agg[r.agent_id]["cost"] += estimate_cost("openai/gpt-4o-mini", r.tokens)
        agg[r.agent_id]["calls"] += r.messages
    # enrich names
    if agg:
        agent_ids = list(agg.keys())
        agents = (await db.execute(select(Agent).where(Agent.id.in_(agent_ids)))).scalars().all()
        name_map = {a.id: a.name for a in agents}
        for aid, v in agg.items():
            v["name"] = name_map.get(aid, aid[:8])
            v["cost"] = round(v["cost"], 4)
    return sorted(agg.values(), key=lambda x: x["tokens"], reverse=True)


async def get_team_usage_breakdown(org_id: str, db) -> dict:
    """Estimated team cost rollup from agent metrics + team membership.

    TRUTHFUL ESTIMATE ONLY: values come from agent_metrics token counts priced
    via estimate_cost (same heuristic as per-agent breakdown), allocated by
    team_agents membership. A shared agent is counted in each team that includes
    it; callers must not sum teams as invoice/real spend.
    """
    from aios.db.models import AgentMetric, Team, team_agents
    from aios.core.tracing import estimate_cost
    import datetime as _dt

    today = _dt.date.today()
    start_month = today.replace(day=1).isoformat().replace("-", "-")[:7]

    # Current-month agent metric estimate, org-scoped.
    metric_rows = (
        await db.execute(
            select(AgentMetric).where(
                AgentMetric.org_id == org_id, AgentMetric.hour >= start_month
            )
        )
    ).scalars().all()
    agent_totals: dict[str, dict] = {}
    for r in metric_rows:
        a = agent_totals.setdefault(
            r.agent_id,
            {"agent_id": r.agent_id, "tokens": 0, "messages": 0, "cost": 0.0},
        )
        a["tokens"] += r.tokens
        a["messages"] += r.messages
        a["cost"] += estimate_cost("openai/gpt-4o-mini", r.tokens)

    # Agent names, org-scoped.
    agent_name_map: dict[str, str] = {}
    if agent_totals:
        aid_list = list(agent_totals.keys())
        agents = (
            await db.execute(
                select(Agent).where(Agent.org_id == org_id, Agent.id.in_(aid_list))
            )
        ).scalars().all()
        agent_name_map = {a.id: a.name for a in agents}

    # Team membership, org-scoped on both Team and Agent.
    teams = (
        await db.execute(select(Team).where(Team.org_id == org_id).order_by(Team.name))
    ).scalars().all()
    team_rows: list[dict] = []
    assigned: set[str] = set()
    for team in teams:
        member_rows = (
            await db.execute(
                select(Agent.id, Agent.name)
                .select_from(team_agents.join(Agent, team_agents.c.agent_id == Agent.id))
                .where(team_agents.c.team_id == team.id, Agent.org_id == org_id)
            )
        ).all()
        members = []
        totals = {"tokens": 0, "messages": 0, "cost": 0.0}
        for aid, aname in member_rows:
            assigned.add(str(aid))
            m = agent_totals.get(str(aid), {"tokens": 0, "messages": 0, "cost": 0.0})
            members.append(
                {
                    "agent_id": str(aid),
                    "name": aname or str(aid)[:8],
                    "tokens": int(m["tokens"]),
                    "messages": int(m["messages"]),
                    "cost": round(float(m["cost"]), 4),
                }
            )
            totals["tokens"] += int(m["tokens"])
            totals["messages"] += int(m["messages"])
            totals["cost"] += float(m["cost"])
        team_rows.append(
            {
                "team_id": team.id,
                "name": team.name,
                "tokens": totals["tokens"],
                "messages": totals["messages"],
                "cost": round(totals["cost"], 4),
                "agent_count": len(members),
                "agents": members,
            }
        )

    # Unassigned: org agents with usage not in any org team membership.
    unassigned_agents = []
    unassigned_totals = {"tokens": 0, "messages": 0, "cost": 0.0}
    for aid, m in agent_totals.items():
        if aid in assigned:
            continue
        name = agent_name_map.get(aid)
        if name is None:
            # Agent may have metrics but be outside org filter/name map; keep org-safe label.
            name = aid[:8]
        unassigned_agents.append(
            {
                "agent_id": aid,
                "name": name,
                "tokens": int(m["tokens"]),
                "messages": int(m["messages"]),
                "cost": round(float(m["cost"]), 4),
            }
        )
        unassigned_totals["tokens"] += int(m["tokens"])
        unassigned_totals["messages"] += int(m["messages"])
        unassigned_totals["cost"] += float(m["cost"])

    team_rows.append(
        {
            "team_id": None,
            "name": "unassigned",
            "tokens": unassigned_totals["tokens"],
            "messages": unassigned_totals["messages"],
            "cost": round(unassigned_totals["cost"], 4),
            "agent_count": len(unassigned_agents),
            "agents": unassigned_agents,
            "unassigned": True,
        }
    )

    return {
        "items": team_rows,
        "estimated": True,
        "source": "agent_metrics.estimate_cost+team_agents",
        "shared_agent_double_counted": True,
        "notes": (
            "Estimate only; not invoice/real spend. Shared agents are counted in "
            "each team that includes them; do not sum team costs as total."
        ),
    }
