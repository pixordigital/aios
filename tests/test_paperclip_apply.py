"""Paperclip-apply mechanisms: liveness, execution policy, budgets,
reports_to, persistent wakeup coalesce, cron policies, stale watchdog."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from aios.core.run_liveness import classify_run_liveness


# --- run liveness -----------------------------------------------------------

def test_liveness_quiet_and_empty():
    assert classify_run_liveness("[[no-update]]", 0) == "quiet"
    assert classify_run_liveness("", 3) == "empty_response"
    assert classify_run_liveness("   ", 0) == "empty_response"


def test_liveness_plan_only_needs_zero_tools_and_marker():
    assert classify_run_liveness("Vou fazer o plano:\n1. analisar", 0) == "plan_only"
    assert classify_run_liveness("Next steps: I will start tomorrow", 0) == "plan_only"
    # Same text after real tool work is a completed run.
    assert classify_run_liveness("Vou fazer o plano:\n1. analisar", 2) == "completed"
    # Plain answer with no tools and no plan markers completes.
    assert classify_run_liveness("O relatório está pronto: 42 deals.", 0) == "completed"


# --- execution policy -------------------------------------------------------

def _fake_task(**kw):
    base = {
        "id": "t1", "org_id": "o1", "status": "in_progress", "audit_history": [],
        "owner_type": "agent", "owner_id": "exec1", "inputs": {},
        "execution_policy": None, "execution_state": None, "blocked_reason": "",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_normalize_policy_drops_invalid_and_dedupes():
    from aios.core.shared_task_work import normalize_execution_policy

    raw = {"stages": [
        {"type": "review", "agent_id": "qa1"},
        {"type": "bogus", "agent_id": "x"},
        {"type": "approval"},
        {"type": "review", "agent_id": "qa1"},
        {"type": "approval", "user_id": "u1", "agent_id": "boss1"},
        "junk",
    ]}
    assert normalize_execution_policy(raw) == [
        {"type": "review", "agent_id": "qa1", "user_id": None},
        {"type": "approval", "agent_id": "boss1", "user_id": None},
    ]
    assert normalize_execution_policy(None) == []
    assert normalize_execution_policy("nope") == []


def test_parse_review_decision_last_token_wins_fail_closed():
    from aios.core.shared_task_work import parse_review_decision

    assert parse_review_decision("looks good\nDECISION: approved") == "approved"
    assert (
        parse_review_decision("DECISION: approved\nwait — DECISION: changes_requested fix reset")
        == "changes_requested"
    )
    assert parse_review_decision("approved, ship it") == "changes_requested"


def test_policy_routes_executor_to_agent_reviewer_then_completes():
    from aios.core.shared_task_work import _route_after_execute, _route_after_review

    stages = [{"type": "review", "agent_id": "qa1", "user_id": None}]
    task = _fake_task()
    outcome, dispatch = _route_after_execute(task, {}, stages, "exec1")
    assert outcome == "awaiting_agent_review" and dispatch == "review"
    assert task.status == "review" and task.owner_id == "qa1"
    assert task.execution_state["status"] == "pending"

    task.status = "in_progress"  # reviewer claimed
    outcome, dispatch = _route_after_review(
        task, task.execution_state, stages, "qa1", "approved", "ok"
    )
    assert outcome == "completed" and dispatch is None
    assert task.status == "review" and task.owner_type == "human"
    assert task.execution_state["status"] == "completed"
    assert task.execution_state["decisions"][-1]["outcome"] == "approved"


def test_policy_changes_requested_resumes_executor_and_exhausts():
    from aios.core.shared_task_work import MAX_POLICY_CYCLES, _route_after_execute, _route_after_review

    stages = [{"type": "review", "agent_id": "qa1", "user_id": None}]
    task = _fake_task()
    _route_after_execute(task, {}, stages, "exec1")
    outcome = None
    for _ in range(MAX_POLICY_CYCLES + 1):
        task.status = "in_progress"
        outcome, dispatch = _route_after_review(
            task, task.execution_state, stages, "qa1", "changes_requested", "fix x"
        )
        if outcome == "exhausted":
            break
        assert outcome == "changes_requested" and dispatch == "execute"
        assert task.owner_id == "exec1" and task.execution_state["resume_executor"] is True
        task.status = "in_progress"  # executor claimed the resume
        outcome, dispatch = _route_after_execute(task, task.execution_state, stages, "exec1")
        assert outcome == "awaiting_agent_review"
    assert outcome == "exhausted"
    assert task.owner_type == "human" and task.execution_state["status"] == "exhausted"


def test_policy_skips_self_review():
    from aios.core.shared_task_work import _route_after_execute

    stages = [{"type": "review", "agent_id": "exec1", "user_id": None}]
    task = _fake_task()
    outcome, dispatch = _route_after_execute(task, {}, stages, "exec1")
    assert outcome == "completed" and dispatch is None
    assert task.execution_state["decisions"][-1]["outcome"] == "skipped_self_review"


def test_policy_human_stage_awaits_human():
    from aios.core.shared_task_work import _route_after_execute

    stages = [{"type": "approval", "agent_id": None, "user_id": "owner1"}]
    task = _fake_task()
    outcome, dispatch = _route_after_execute(task, {}, stages, "exec1")
    assert outcome == "awaiting_human" and dispatch is None
    assert task.owner_type == "human" and task.owner_id == "owner1"


def test_mission_policy_owns_review_guard():
    from aios.core.mission_orchestrator import _policy_owns_review

    assert _policy_owns_review(SimpleNamespace(execution_state={"status": "pending"}))
    assert _policy_owns_review(SimpleNamespace(execution_state={"status": "changes_requested", "resume_executor": True}))
    assert not _policy_owns_review(SimpleNamespace(execution_state={"status": "awaiting_human"}))
    assert not _policy_owns_review(SimpleNamespace(execution_state={"status": "completed"}))
    assert not _policy_owns_review(SimpleNamespace(execution_state=None))


# --- goal ancestry ----------------------------------------------------------

@pytest.mark.asyncio
async def test_goal_ancestry_walks_mission_and_goal_parents():
    from aios.core.shared_task_work import _goal_ancestry

    mission = SimpleNamespace(
        org_id="o1", title="Leads BR", objective="Pipeline PB",
        desired_outcome="20 deals", goal_id="g1",
    )
    g1 = SimpleNamespace(org_id="o1", title="Vendas Q1", metric_name="deals", current=3, target=20, parent_id="g0")
    g0 = SimpleNamespace(org_id="o1", title=" Receita".strip(), metric_name="brl", current=0, target=1000, parent_id=None)
    by_id = {"m1": mission, "g1": g1, "g0": g0}

    class _FakeDB:
        async def get(self, cls, pk):
            return by_id.get(pk)

    task = SimpleNamespace(org_id="o1", mission_id="m1", id="t1")
    lines = await _goal_ancestry(_FakeDB(), task)
    assert lines[0] == "Mission: Leads BR"
    assert any("Vendas Q1" in line and "3 -> 20" in line for line in lines)
    assert any("Receita" in line for line in lines)

    # Cross-org mission: no ancestry leaks.
    mission.org_id = "other"
    assert await _goal_ancestry(_FakeDB(), task) == []


# --- reports_to validation --------------------------------------------------

@pytest.mark.asyncio
async def test_reports_to_cycle_and_cross_org_rejected():
    from fastapi import HTTPException

    from aios.api.agents import _validate_reports_to

    agents = {
        "a1": SimpleNamespace(id="a1", org_id="o1", reports_to="a2"),
        "a2": SimpleNamespace(id="a2", org_id="o1", reports_to=None),
        "b1": SimpleNamespace(id="b1", org_id="o2", reports_to=None),
    }

    class _FakeDB:
        async def get(self, cls, pk):
            return agents.get(pk)

    # a2 reporting to a1 would cycle a1 -> a2 -> a1.
    with pytest.raises(HTTPException) as ei:
        await _validate_reports_to(_FakeDB(), "o1", "a1", agent_id="a2")
    assert ei.value.status_code == 422
    # Cross-org manager.
    with pytest.raises(HTTPException):
        await _validate_reports_to(_FakeDB(), "o1", "b1", agent_id="a1")
    # Self.
    with pytest.raises(HTTPException):
        await _validate_reports_to(_FakeDB(), "o1", "a1", agent_id="a1")
    # Valid: a2 is root, a1 may report to a2... a1 already does; a2 -> None ok,
    # and a fresh agent reporting to a1 is fine.
    await _validate_reports_to(_FakeDB(), "o1", "a1", agent_id="new-agent")


# --- persistent wakeup coalesce ---------------------------------------------

class _FakeRedis:
    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value
        return True


@pytest.mark.asyncio
async def test_wakeup_coalesce_survives_restart_via_redis(monkeypatch):
    from aios.core import scheduler
    from tests.test_wakeup_agent import _install

    jobs = _install(monkeypatch, {"total_cost_usd": 0.0})
    fake_redis = _FakeRedis()

    import aios.tasks.queue as queue_mod

    async def _pool():
        return fake_redis

    monkeypatch.setattr(queue_mod, "get_redis_pool", _pool, raising=False)
    scheduler._pending_wakeups.clear()

    r1 = await scheduler.wakeup_agent("a1", "org-1", "step one", coalesce_key="rk")
    assert r1["ok"] and len(jobs) == 1

    # Simulate process restart: in-memory pending lost, Redis remains.
    scheduler._pending_wakeups.clear()
    r2 = await scheduler.wakeup_agent("a1", "org-1", "step two", coalesce_key="rk")
    assert r2["ok"] and r2["coalesced"] and r2["count"] == 2
    assert len(jobs) == 1, "coalesced wake must not enqueue a second job"
    assert jobs[0][1].get("_direct_wake") is True
    scheduler._pending_wakeups.clear()


# --- sqlite helpers ---------------------------------------------------------

async def _sqlite_session(*table_names):
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from aios.db.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [Base.metadata.tables[name] for name in table_names]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    return engine, AsyncSession(engine, expire_on_commit=False)


@pytest.fixture()
def _limits_seam(monkeypatch):
    """Route limits' own short session at the test session (see locking tests)."""
    from contextlib import asynccontextmanager

    from aios.core import limits as limits_mod

    state = {"session": None}

    @asynccontextmanager
    async def _factory():
        yield state["session"]

    monkeypatch.setattr(limits_mod, "_usage_session_factory", _factory)

    async def _no_holds(org_id):
        return 0

    monkeypatch.setattr(limits_mod, "_run_reserve_holds", _no_holds)

    recorded = {}

    async def _fake_reserve(org_id, tokens):
        recorded["tokens"] = tokens

    monkeypatch.setattr(limits_mod, "_reserve_run", _fake_reserve)
    state["recorded"] = recorded
    return state


# --- budgets ----------------------------------------------------------------

@pytest.mark.asyncio
async def test_budget_block_on_exceed_org_and_agent_scope(_limits_seam, monkeypatch):
    from aios.core import limits
    from aios.db.models import AgentMetric, Budget, Organization, UsageRecord

    engine, sess = await _sqlite_session(
        "organizations", "usage_records", "budgets", "agent_metrics", "teams", "team_agents", "agents"
    )
    _limits_seam["session"] = sess
    today = datetime.now(timezone.utc).date().isoformat()
    sess.add(Organization(id="o1", name="Org", slug="org-one", extra_data={"plan": "free"}))
    # BRL spend ~7 (USD 1.27 x 5.5): under free-plan cost cap 10, over budget 5.
    sess.add(UsageRecord(id="u1", org_id="o1", date=today, messages=1, llm_tokens=100, llm_calls=1, cost_usd=1.27))
    sess.add(Budget(id="b1", org_id="o1", name="Ops", type="operation", amount_brl=5, period="monthly", scope={}, block_on_exceed=True))
    await sess.commit()

    allowed, reason = await limits.check_org_limits("o1", sess)
    assert allowed is False and "Budget 'Ops'" in reason

    # Same spend with an informational (non-blocking) budget: alerts only.
    b1 = await sess.get(Budget, "b1")
    b1.block_on_exceed = False
    await sess.commit()
    allowed, _ = await limits.check_org_limits("o1", sess)
    assert allowed is True

    # Agent-scoped: blocks only when the run's agent is in scope.
    sess.add(AgentMetric(id="m1", agent_id="a1", org_id="o1", hour=today + "-01", messages=1, tokens=100))
    sess.add(Budget(id="b2", org_id="o1", name="Agente", type="operation", amount_brl=5, period="monthly", scope={"agents": ["a1"]}, block_on_exceed=True))
    await sess.commit()
    allowed, reason = await limits.check_org_limits("o1", sess, agent_id="a1")
    assert allowed is False and "Agente" in reason
    allowed, _ = await limits.check_org_limits("o1", sess, agent_id="someone-else")
    assert allowed is True

    # Reservation: passing run-start gate records a hold estimate.
    allowed, _ = await limits.check_org_limits("o1", sess, agent_id="someone-else", reserve=True)
    assert allowed is True and _limits_seam["recorded"].get("tokens", 0) >= 4000
    await engine.dispose()


def test_estimate_run_tokens_clamped():
    from aios.core.limits import _estimate_run_tokens

    assert _estimate_run_tokens(0, 0) == 16_000
    assert _estimate_run_tokens(10_000, 10) == 4_000  # avg 1000 -> floor
    assert _estimate_run_tokens(1_000_000, 10) == 50_000  # avg 100k -> cap
    assert _estimate_run_tokens(100_000, 10) == 10_000


# --- cron policies + watchdog (sqlite) --------------------------------------

@pytest.mark.asyncio
async def test_cron_skip_if_active_and_watchdog_blocks_stale(monkeypatch):
    from sqlalchemy import select

    from aios.db.models import AutomationTrigger, Organization, Workflow, WorkflowRun
    from aios.governance.ocp import SharedTask

    # Full schema: cron _tick also probes reminders/digest tables.
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from aios.db.models import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sess = AsyncSession(engine, expire_on_commit=False)

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _factory():
        yield sess

    import aios.db.engine as engine_mod

    monkeypatch.setattr(engine_mod, "async_session", _factory, raising=False)

    enqueued = []

    import aios.tasks.queue as queue_mod

    async def _fake_enqueue(func, payload=None, **kw):
        enqueued.append((func, payload))
        return True

    async def _fake_enqueue_task(name, payload, **kw):
        enqueued.append((name, payload))
        return True

    monkeypatch.setattr(queue_mod, "enqueue_job", _fake_enqueue, raising=False)
    monkeypatch.setattr(queue_mod, "enqueue_task", _fake_enqueue_task, raising=False)

    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=5)
    sess.add(Organization(id="o1", name="Org", slug="org-cron", extra_data={"plan": "free"}))
    await sess.commit()
    sess.add(Workflow(id="w1", org_id="o1", name="WF", status="active"))
    await sess.flush()
    sess.add(AutomationTrigger(
        id="tr1", workflow_id="w1", org_id="o1", type="cron", name="tick",
        cron_expr="* * * * *", is_active=True, next_run_at=past,
        concurrency_policy="skip_if_active", catch_up_policy="skip_missed",
    ))
    sess.add(WorkflowRun(id="run-live", workflow_id="w1", org_id="o1", status="running", inputs={}))
    await sess.commit()

    from aios.core.cron_scheduler import run_once

    await run_once()
    runs = (await sess.execute(select(WorkflowRun))).scalars().all()
    assert [r.id for r in runs] == ["run-live"], "skip_if_active must not stack a run"

    # always_enqueue creates the run.
    trig = await sess.get(AutomationTrigger, "tr1")
    trig.concurrency_policy = "always_enqueue"
    trig.next_run_at = past
    await sess.commit()
    await run_once()
    runs = (await sess.execute(select(WorkflowRun))).scalars().all()
    assert len(runs) == 2

    # Watchdog: stale in_progress -> blocked; fresh one untouched.
    stale_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=2)
    sess.add(SharedTask(id="stale1", org_id="o1", title="Velha", status="in_progress", updated_at=stale_at, audit_history=[]))
    sess.add(SharedTask(id="fresh1", org_id="o1", title="Nova", status="in_progress", audit_history=[]))
    await sess.commit()

    notified = []

    import aios.core.owner_notify as notify_mod

    async def _fake_deliver(org_id, text, **kw):
        notified.append((org_id, text))
        return {"ok": True}

    monkeypatch.setattr(notify_mod, "deliver_owner", _fake_deliver, raising=False)

    from aios.tasks.jobs import stale_shared_task_watchdog_job

    out = await stale_shared_task_watchdog_job({}, {})
    assert out["blocked_stale"] == 1
    assert (await sess.get(SharedTask, "stale1")).status == "blocked"
    assert (await sess.get(SharedTask, "fresh1")).status == "in_progress"
    assert notified and "stale_watchdog" not in notified[0][1]  # owner-facing text
    await engine.dispose()
