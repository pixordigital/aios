"""Event -> task materialization (autonomous task start).

Every real bus event with a known producer gets one MissionTaskSpec derived
only from the event payload (never invented business facts). The task exists
first; dispatched agents then reason on it via their normal autonomy/action
policy paths.

Idempotency: the event's idempotency key is claimed (same primitive as event
dispatch) so a redelivered event cannot create a second task.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

from aios.core.events import EventEnvelope, claim_idempotency, ev_type_matches
from aios.governance.mission import MissionSpec, MissionTaskSpec

logger = logging.getLogger(__name__)

# Event type pattern -> builder returning the task specs for that event.
# Patterns use the same wildcard rules as agent subscriptions (ev_type_matches).
EVENT_TASK_BUILDERS: dict[str, Callable[[EventEnvelope], list[MissionTaskSpec]]] = {}


def _task_spec(ev: EventEnvelope) -> MissionTaskSpec:
    payload = json.dumps(ev.payload or {}, ensure_ascii=False, default=str)
    return MissionTaskSpec(
        key=(str(ev.idempotency_key or ev.event_id)[:100]),
        kind="agent",
        name=ev.event_type[:120],
        instruction=(
            f"React to event {ev.event_type} (event_id={ev.event_id}). "
            f"Event payload: {payload}. "
            "The event is real system data; act only on what it shows, "
            "using your tools; tool execution follows the autonomy policy "
            "(HITL for risk classes)."
        ),
        payload={"event_id": ev.event_id, "event_type": ev.event_type},
    )


def _builder(ev: EventEnvelope) -> list[MissionTaskSpec]:
    return [_task_spec(ev)]


# No builders registered. Event-materialized missions were lifecycle-dead
# (created in `planned`, no approval path, owner human — never dispatched),
# and prod history confirms zero executions. Real event execution is
# dispatch_event -> proactive_event_job to subscribed agents. Register a
# builder here only alongside a working approval/execution path.
_ = _builder


def task_specs_for_event(ev: EventEnvelope) -> list[MissionTaskSpec]:
    """Task specs for one event, from the hand-curated builder registry."""
    out: list[MissionTaskSpec] = []
    for pattern, builder in EVENT_TASK_BUILDERS.items():
        if ev_type_matches(ev.event_type, pattern):
            out.extend(builder(ev))
    return out


async def materialize_event_tasks(ev: EventEnvelope, db=None) -> list[MissionTaskSpec]:
    """Create (once per event) a mission with the event's task specs.

    Best-effort: on any failure the claim is released and the exception is
    swallowed (logged) so event dispatch is not blocked.

    ``db`` lets a caller own the session/commit (tests); without it a session
    is opened and committed here.
    """
    specs = task_specs_for_event(ev)
    if not specs:
        return []
    if not await claim_idempotency(ev):
        return []

    try:
        if db is not None:
            await _create_for_event(ev, specs, db)
        else:
            from aios.db.engine import async_session

            async with async_session() as sess:
                await _create_for_event(ev, specs, sess)
                await sess.commit()
    except Exception:
        try:
            from aios.core.events import release_idempotency

            await release_idempotency(ev)
        except Exception:
            logger.warning("could not release task materialization claim", exc_info=True)
        logger.exception("event task materialization failed event=%s org=%s", ev.event_type, ev.org_id)
        return []
    return specs


async def _create_for_event(ev: EventEnvelope, specs: list[MissionTaskSpec], sess) -> None:
    from aios.db.models import Organization
    from aios.governance.mission import create_mission

    org = await sess.get(Organization, ev.org_id)
    if org is None:
        raise ValueError(f"unknown organization {ev.org_id}")
    spec = MissionSpec(
        org_slug=org.slug,
        objective=f"Event task for event {ev.event_type}",
        tasks=specs,
    )
    await create_mission(
        sess,
        spec,
        actor_id=ev.actor_id or "event-bus",
        org_id=ev.org_id,
        actor_type="system",
    )
