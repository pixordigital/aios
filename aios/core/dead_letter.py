"""Dead-letter queue — persistent failed jobs, DB-backed.

Both inbound (webhook dispatch, process_inbound) and outbound
(deliver_message) directions land here after exhausting retries.
Admin re-enqueues entries via ARQ for manual recovery.
"""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from aios.db.backend import db_session
from aios.db.models import DeadLetter, _now

logger = logging.getLogger(__name__)


def _entry_to_dict(entry: DeadLetter) -> dict:
    return {
        "id": entry.id,
        "org_id": entry.org_id,
        "channel_type": entry.channel_type,
        "channel_connection_id": entry.channel_connection_id,
        "conversation_id": entry.conversation_id,
        "direction": entry.direction,
        "job_name": entry.job_name,
        "payload": entry.payload,
        "error": entry.error,
        "attempts": entry.attempts,
        "status": entry.status,
        "retried_at": entry.retried_at.isoformat() if entry.retried_at else None,
        "created_at": entry.created_at.isoformat(),
    }


async def write_dlq(
    direction: str,
    channel_type: str,
    job_name: str,
    payload: dict,
    error: str,
    org_id: str | None = None,
    channel_connection_id: str | None = None,
    conversation_id: str | None = None,
) -> str | None:
    """Persist a failed message to the dead-letter queue. Returns entry id."""
    entry_id = str(uuid.uuid4())
    async with db_session(org_id=org_id) as db:
        entry = DeadLetter(
            id=entry_id,
            org_id=org_id,
            channel_type=channel_type,
            channel_connection_id=channel_connection_id,
            conversation_id=conversation_id,
            direction=direction,
            job_name=job_name,
            payload=payload,
            error=error[:2000],
        )
        db.add(entry)
        try:
            await db.commit()
        except Exception:
            logger.exception("DLQ insert failed")
            try:
                await db.rollback()
            except Exception:
                pass
            # Shared test sessions can be left readonly/stale by unrelated failures;
            # retry once on a fresh org-bound session so DLQ write does not
            # silently vanish or bypass RLS/backend abstraction.
            try:
                async with db_session(org_id=org_id) as fresh:
                    retry_entry = DeadLetter(
                        id=entry_id,
                        org_id=org_id,
                        channel_type=channel_type,
                        channel_connection_id=channel_connection_id,
                        conversation_id=conversation_id,
                        direction=direction,
                        job_name=job_name,
                        payload=payload,
                        error=error[:2000],
                    )
                    fresh.add(retry_entry)
                    try:
                        await fresh.commit()
                    except IntegrityError:
                        await fresh.rollback()
                        existing = await fresh.get(DeadLetter, entry_id)
                        if existing:
                            return existing.id
                        raise
                    return retry_entry.id
            except Exception:
                logger.exception("DLQ insert retry failed")
            return None
        return entry.id


async def list_dlq(limit: int = 50) -> list[dict]:
    async with db_session() as db:
        rows = (await db.execute(
            select(DeadLetter).order_by(DeadLetter.created_at.desc()).limit(limit)
        )).scalars().all()
        return [_entry_to_dict(e) for e in rows]


async def list_dlq_for_org(org_id: str | None, limit: int = 5) -> list[dict]:
    """Read-only org-scoped failures still needing human attention (P2 escalation).

    Retried entries are excluded; unlike list_dlq this never crosses orgs.
    """
    if not org_id:
        return []
    async with db_session() as db:
        rows = (await db.execute(
            select(DeadLetter).where(
                DeadLetter.org_id == org_id,
                DeadLetter.status != "retried",
            ).order_by(DeadLetter.created_at.desc()).limit(limit)
        )).scalars().all()
        return [_entry_to_dict(e) for e in rows]


async def retry_dlq(entry_id: str) -> dict:
    """Re-enqueue a DLQ'd job via ARQ. Payload carries the original job args.

    The stored shape is {"args": [...], "kwargs": {...}}, but this passed it as
    **payload — so arq received zero positional arguments and pushed "args" and
    "kwargs" in as job keyword arguments. Every replayed job died on a
    TypeError, while the status had already been flipped to "retried" and
    committed, so the UI reported it as recovered.
    """
    async with db_session() as db:
        entry = await db.get(DeadLetter, entry_id)
        if not entry:
            return {"ok": False, "error": "not found"}

    from aios.tasks.queue import get_redis_pool

    payload = entry.payload or {}
    args = list(payload.get("args") or [])
    kwargs = dict(payload.get("kwargs") or {})

    pool = await get_redis_pool()
    await pool.enqueue_job(entry.job_name, *args, **kwargs)

    # Only now that the job is really queued.
    async with db_session() as db:
        row = await db.get(DeadLetter, entry_id)
        if row:
            row.retried_at = _now()
            row.status = "retried"
            await db.commit()
    return {"ok": True}


async def clear_dlq() -> int:
    async with db_session() as db:
        rows = (await db.execute(select(DeadLetter))).scalars().all()
        for r in rows:
            await db.delete(r)
        await db.commit()
        return len(rows)
