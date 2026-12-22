"""Agent scheduler — request queue with lifecycle management.

Agents are treated like OS processes: queued → running → blocked → terminated.
Supports FIFO and Round-Robin scheduling policies.

ponytail: in-process asyncio queue. Distributed scheduler (Redis/Celery)
when agents span processes.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum

from aios.core.hooks import HookContext, HookPoint, hooks

logger = logging.getLogger(__name__)


class AgentState(Enum):
    PENDING = "pending"
    QUEUED = "queued"
    READY = "ready"
    RUNNING = "running"
    BLOCKED = "blocked"  # waiting on tool/LLM
    PREEMPTED = "preempted"
    TERMINATED = "terminated"
    FAILED = "failed"

@dataclass
class AgentProcess:
    """Represents an agent's execution within the scheduler."""

    agent_id: str
    agent_name: str = ""
    conversation_id: str = ""
    # Carried on the process so `start()` does not have to be told again.
    # agent_instances.org_id is a non-nullable FK, and it used to be written
    # as "" here (and "default" in enqueue), which is a ForeignKeyViolation on
    # Postgres — swallowed by a bare except, so the row never appeared.
    org_id: str = ""
    state: AgentState = AgentState.QUEUED
    priority: int = 0  # lower = higher priority
    created_at: float = 0.0
    started_at: float = 0.0
    ended_at: float = 0.0
    total_runtime_ms: float = 0.0
    llm_calls: int = 0
    tool_calls: int = 0
    error: str = ""
    preempted_count: int = 0

    @property
    def wait_time_ms(self) -> float:
        if self.started_at and self.created_at:
            return round((self.started_at - self.created_at) * 1000, 1)
        return 0.0


class SchedulerPolicy:
    FIFO = "fifo"
    ROUND_ROBIN = "round_robin"


class AgentScheduler:
    """Schedule agent execution with configurable policy."""

    def __init__(self, policy: str = SchedulerPolicy.FIFO):
        self.policy = policy
        self._queue: asyncio.Queue[AgentProcess] = asyncio.Queue()
        self._processes: dict[str, AgentProcess] = {}
        self._running: dict[str, AgentProcess] = {}
        self._rr_idx: int = 0
        self._max_concurrent = 10
        self._running_count = 0

    # ─── Agent lifecycle ───

    def enqueue(self, agent_id: str, conv_id: str = "", agent_name: str = "",
                priority: int = 0, org_id: str = "") -> AgentProcess:
        """Add agent to request queue + persist AgentInstance.

        This is bookkeeping only — it records that a run was requested. It must
        not dispatch one: it used to enqueue an `agent_run` ARQ job with no
        `text`, so the job ran the agent against an empty user message. Since
        TeamOrchestrator.enqueues every agent of the team on every inbound team
        message, that was N extra full LLM calls per message, each writing its
        own assistant row into the conversation.
        """
        proc = AgentProcess(
            agent_id=agent_id,
            agent_name=agent_name,
            conversation_id=conv_id,
            org_id=org_id or "",
            state=AgentState.QUEUED,
            created_at=time.time(),
            priority=priority,
        )
        self._processes[agent_id] = proc
        self._queue.put_nowait(proc)
        try:
            import asyncio as _aio
            _aio.create_task(self._persist_instance(agent_id, org_id, conv_id, "queued"))
        except Exception:
            pass

        hctx = HookContext()
        hctx.agent_id = agent_id
        hctx.data["conversation_id"] = conv_id
        hooks.fire(HookPoint.AGENT_QUEUED, hctx)

        return proc

    async def _persist_instance(self, agent_id: str, org_id: str, conv_id: str, status: str):
        if not org_id:
            # agent_instances.org_id is a non-nullable FK. Writing "default" (or
            # "") made every insert fail on Postgres, and the bare except hid
            # it, so the run history was empty in production while dev (SQLite,
            # FK enforcement off) looked fine.
            logger.warning(
                "scheduler: no org_id for agent %s, skipping AgentInstance(%s)",
                agent_id, status,
            )
            return
        try:
            from aios.db.engine import async_session
            from aios.db.models import AgentInstance
            async with async_session() as sess:
                inst = AgentInstance(agent_id=agent_id, org_id=org_id, status=status, extra_data={"conversation_id": conv_id})
                sess.add(inst)
                await sess.commit()
        except Exception:
            logger.debug("persist instance failed", exc_info=True)

    def start(self, agent_id: str) -> AgentProcess | None:
        """Mark agent as running."""
        proc = self._processes.get(agent_id)
        if not proc:
            # The common case: `run()` is called directly and was never
            # enqueued, so there is no process to transition. Not an error.
            return None
        if self._running_count >= self._max_concurrent:
            # At capacity the run must not proceed, so say so. Returning None
            # with the process left in QUEUED while the caller ran anyway made
            # max_concurrent advisory — it was never enforced.
            logger.warning(
                "Scheduler at capacity %d/%d, refusing to start %s",
                self._running_count, self._max_concurrent, agent_id,
            )
            return None
        proc.state = AgentState.RUNNING
        proc.started_at = time.time()
        self._running[agent_id] = proc
        self._running_count += 1
        try:
            import asyncio as _aio
            _aio.create_task(
                self._persist_instance(
                    agent_id, proc.org_id, proc.conversation_id, "running"
                )
            )
        except Exception:
            pass
        return proc

    async def pop(self) -> AgentProcess | None:
        """Pop next agent from queue based on policy."""
        try:
            proc = await asyncio.wait_for(self._queue.get(), timeout=0.5)
        except asyncio.TimeoutError:
            return None

        proc.state = AgentState.READY
        hctx = HookContext()
        hctx.agent_id = proc.agent_id
        hooks.fire(HookPoint.AGENT_DEQUEUED, hctx)
        return proc

    def block(self, agent_id: str) -> None:
        """Agent is waiting on tool/LLM."""
        proc = self._processes.get(agent_id)
        if proc:
            proc.state = AgentState.BLOCKED

    def unblock(self, agent_id: str) -> None:
        """Agent resumed from blocked state."""
        proc = self._processes.get(agent_id)
        if proc and proc.state == AgentState.BLOCKED:
            proc.state = AgentState.RUNNING

    def terminate(self, agent_id: str, error: str = "") -> None:
        """Mark agent as terminated."""
        proc = self._processes.get(agent_id)
        if not proc:
            return
        proc.state = AgentState.TERMINATED if not error else AgentState.FAILED
        proc.ended_at = time.time()
        proc.total_runtime_ms = round((proc.ended_at - proc.started_at) * 1000, 1) if proc.started_at else 0
        proc.error = error
        # Only release a slot that was actually taken. `start()` leaves the
        # process QUEUED when it refuses at capacity, and the run then aborts —
        # decrementing anyway drove the counter below the real concurrency and
        # the ceiling stopped meaning anything.
        # Release exactly one slot, and only if this process still holds any.
        # `_running` is keyed by agent_id, so two overlapping runs of the SAME
        # agent (orchestrator broadcast, two ARQ jobs for one number) collapse
        # into one entry. The second terminate() then popped nothing and skipped
        # the decrement, leaking a slot per overlap until the ceiling was hit
        # and every later run was refused with "scheduler at capacity".
        # ponytail: still agent-keyed; a full run-id key would be exact but this
        # is the smallest change that stops the permanent leak.
        if self._running.pop(agent_id, None) is not None or self._running_count > len(self._running):
            self._running_count = max(0, self._running_count - 1)

        hctx = HookContext()
        hctx.agent_id = agent_id
        hctx.data["error"] = error
        hooks.fire(HookPoint.AGENT_END if not error else HookPoint.AGENT_ERROR, hctx)

    def preempt(self, agent_id: str) -> bool:
        """Preempt a running agent. Returns True if preempted."""
        proc = self._running.get(agent_id)
        if not proc:
            return False
        proc.state = AgentState.PREEMPTED
        proc.preempted_count += 1
        proc.ended_at = time.time()
        self._running.pop(agent_id, None)
        self._running_count = max(0, self._running_count - 1)

        hctx = HookContext()
        hctx.agent_id = agent_id
        hooks.fire(HookPoint.AGENT_PREEMPTED, hctx)
        return True

    # ─── Stats ───

    def get_process(self, agent_id: str) -> AgentProcess | None:
        return self._processes.get(agent_id)

    def queue_size(self) -> int:
        return self._queue.qsize()

    def running_count(self) -> int:
        return self._running_count

    def summary(self) -> dict:
        return {
            "policy": self.policy,
            "queued": self._queue.qsize(),
            "running": self._running_count,
            "total_processes": len(self._processes),
            "processes": [
                {
                    "agent_id": p.agent_id,
                    "agent_name": p.agent_name,
                    "state": p.state.value,
                    "wait_time_ms": p.wait_time_ms,
                    "runtime_ms": p.total_runtime_ms,
                    "llm_calls": p.llm_calls,
                    "tool_calls": p.tool_calls,
                    "preempted": p.preempted_count,
                    "error": p.error,
                }
                for p in self._processes.values()
            ],
        }


# Global scheduler
scheduler = AgentScheduler()


_DEFAULT_COALESCE_WINDOW_S = 30.0
_pending_wakeups: dict = {}


def _wakeup_redis_key(coalesce_key: str) -> str:
    return f"aios:wakeup:{coalesce_key}"


def _normalize_pending(ent) -> dict | None:
    """Pending entry as {deadline_wall, org_id, count, latest} or None.

    Accepts the legacy in-process tuple (deadline_monotonic, org, count,
    latest) still seeded by tests/older code, and the dict form stored by
    current code and Redis.
    """
    import time as _time

    if ent is None:
        return None
    if isinstance(ent, dict):
        return {
            "deadline_wall": float(ent.get("deadline_wall") or 0),
            "org_id": ent.get("org_id") or "",
            "count": int(ent.get("count") or 0),
            "latest": ent.get("latest") or "",
        }
    try:
        deadline_mono, org_id, count, latest = ent
    except (TypeError, ValueError):
        return None
    remaining = max(0.0, float(deadline_mono) - _time.monotonic())
    return {
        "deadline_wall": (_time.time() + remaining) if remaining else 0.0,
        "org_id": org_id or "",
        "count": int(count or 0),
        "latest": latest or "",
    }


async def _coalesce_load(coalesce_key: str) -> dict | None:
    """Latest known pending entry: in-process dict first, then Redis.

    Redis is what makes coalescing survive a restart and agree across
    workers; the dict stays as same-process fast path and fallback when
    Redis is unreachable.
    """
    ent = _normalize_pending(_pending_wakeups.get(coalesce_key))
    if ent is not None:
        return ent
    try:
        import json as _json

        from aios.tasks.queue import get_redis_pool

        pool = await get_redis_pool()
        raw = await pool.get(_wakeup_redis_key(coalesce_key))
        if raw:
            if isinstance(raw, bytes):
                raw = raw.decode()
            return _normalize_pending(_json.loads(raw))
    except Exception:
        pass
    return None


async def _coalesce_store(coalesce_key: str, entry: dict, window_seconds: float) -> None:
    _pending_wakeups[coalesce_key] = entry
    try:
        import json as _json

        from aios.tasks.queue import get_redis_pool

        pool = await get_redis_pool()
        await pool.set(
            _wakeup_redis_key(coalesce_key),
            _json.dumps(entry),
            ex=max(1, int(window_seconds)),
        )
    except Exception:
        pass


async def wakeup_agent(agent_id, org_id, instruction, *, event_id=None, priority="normal",
                       coalesce_key=None, window_seconds=_DEFAULT_COALESCE_WINDOW_S):
    """Wake an agent (AIOS business OS): enqueue a proactive event job.

    Budget-first: refuses to enqueue while the org is over its monthly limit.
    Coalesce: within `window_seconds`, repeated calls with the same
    `coalesce_key` update the instruction and return without enqueueing —
    one LLM run per window instead of per event. The pending entry lives
    in Redis (dict fallback), so a deploy mid-window no longer loses the
    merged wakeups nor fires them twice from two workers.
    """
    import time as _time
    import uuid as _uuid

    from aios.tasks.queue import enqueue_job

    now_wall = _time.time()
    pending = await _coalesce_load(coalesce_key) if coalesce_key else None
    if coalesce_key and pending and pending["deadline_wall"] > now_wall:
        merged = f"{pending['latest']}\n---\n{instruction}" if pending["latest"] else instruction
        await _coalesce_store(
            coalesce_key,
            {
                "deadline_wall": pending["deadline_wall"],
                "org_id": org_id or pending["org_id"],
                "count": pending["count"] + 1,
                "latest": merged,
            },
            window_seconds,
        )
        return {"ok": True, "coalesced": True, "count": pending["count"] + 1, "agent_id": agent_id}

    try:
        from aios.core.limits import get_monthly_usage
        from aios.db.backend import db_session

        async with db_session() as db:
            usage = await get_monthly_usage(org_id, db)
        if isinstance(usage, dict):
            exceeded = bool(
                usage.get("over_limit") or usage.get("over_budget")
            )
            if exceeded:
                logger.info("wakeup_agent: org over budget org=%s agent=%s", org_id, agent_id)
                return {"ok": False, "skipped": "over_budget", "agent_id": agent_id}
    except Exception:
        logger.debug("wakeup_agent: budget check failed (enqueue anyway)", exc_info=True)

    count = 0
    if coalesce_key and pending:
        # Expired window: flush the coalesced instruction(s) into this run
        # instead of dropping them (the old in-memory path lost `latest`
        # when it popped the entry twice).
        count = pending["count"]
        org_id = org_id or pending["org_id"]
        if pending["latest"]:
            instruction = f"{pending['latest']}\n---\n{instruction}"
        if count > 1:
            instruction = f"[{count} wakeups coalesced within {window_seconds:g}s]\n{instruction}"

    eid = event_id or f"wakeup-{_uuid.uuid4().hex[:12]}"
    await enqueue_job(
        "aios.tasks.jobs.proactive_event_job",
        {
            "event": {
                "event_type": "agent.wakeup",
                "event_id": eid,
                "payload": {"instruction": instruction},
            },
            "agent_id": agent_id,
            "org_id": org_id,
            "_direct_wake": True,
        },
        priority=priority,
    )
    if coalesce_key:
        # Store the pending entry so subsequent calls within the window coalesce.
        await _coalesce_store(
            coalesce_key,
            {
                "deadline_wall": now_wall + window_seconds,
                "org_id": org_id or "",
                "count": (count + 1) if pending else 1,
                "latest": instruction,
            },
            window_seconds,
        )
    return {"ok": True, "coalesced": bool(coalesce_key and count > 1),
            "agent_id": agent_id, "event_id": eid, "count": count or 0}
