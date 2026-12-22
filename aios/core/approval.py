"""Approval mode — human-in-the-loop for agent tool calls.

When agent autonomy is "ask_tools" or "ask_all", tool calls block
until a human approves or rejects via API.

ponytail: in-memory event dict. Swap for Redis pub/sub when multi-process.
"""

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Directly-persisted HITL rows (crm.py / team_collaboration.py) name a real
# registry tool. Alert-only Deal Desk rows are deliberately absent.
_REPLAY_TOOLS = frozenset({"crm_update_deal", "crm_create_deal", "crm_delete_deal", "crm_merge_deals", "request_build", "hire_team_member"})


@dataclass
class PendingAction:
    # NOTE: this in-memory dataclass shadows the identically named SQLAlchemy
    # model in aios/db/models.py. Both need org_id: the dataclass is what
    # approve()/reject() gate on, the model is what the approvals API queries.
    id: str
    org_id: str = ""
    agent_id: str = ""
    conversation_id: str = ""
    tool_name: str = ""
    tool_args: dict = field(default_factory=dict)
    context_summary: str = ""
    status: str = "pending"  # pending|approved|rejected|expired
    created_at: float = field(default_factory=time.time)
    _event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)


class ApprovalManager:
    """Approval queue. Blocks the agent until a human decides.

    The decision itself lives in the DB, not in this process. The API process
    serves `/api/approvals/{id}/approve`; the ARQ worker holds the run. They are
    different processes, so the `asyncio.Event` alone could never be set by the
    approver — every approval timed out after the full timeout window, and the
    agent run sat blocked for 5 minutes to be told nothing.
    """

    # How often the waiter re-reads the row. Short enough to feel instant, long
    # enough not to hammer Postgres for every pending approval.
    _POLL_INTERVAL_S = 1.0

    def __init__(self, timeout: float = 300.0):
        self._pending: dict[str, PendingAction] = {}
        self._timeout = timeout

    async def request_approval(
        self,
        action_id: str,
        agent_id: str,
        conversation_id: str,
        tool_name: str,
        tool_args: dict,
        context_summary: str = "",
        org_id: str = "",
    ) -> bool:
        pa = PendingAction(
            id=action_id,
            org_id=org_id,
            agent_id=agent_id,
            conversation_id=conversation_id,
            tool_name=tool_name,
            tool_args=tool_args,
            context_summary=context_summary,
        )
        self._pending[action_id] = pa
        logger.info("Approval requested: %s for tool %s", action_id, tool_name)
        if not org_id:
            logger.warning("Approval %s has no org_id — cannot be decided safely", action_id)
        try:
            from aios.db.engine import async_session
            from aios.db.models import PendingAction as DBAction

            from datetime import datetime, timedelta, timezone

            _expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=float(self._timeout or 300))
            async with async_session() as sess:
                db_pa = DBAction(
                    id=action_id,
                    org_id=org_id,
                    agent_id=agent_id,
                    conversation_id=conversation_id,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    context_summary=context_summary,
                    status="pending",
                    expires_at=_expires_at,
                )
                sess.add(db_pa)
                await sess.commit()
        except Exception:
            logger.debug("DB approval persist failed", exc_info=True)
        try:
            from aios.core.ws_manager import ws_manager

            # broadcast() is sync — it only enqueues. Awaiting it raised
            # TypeError, which the except below swallowed, so this event
            # never reached any dashboard.
            ws_manager.broadcast(
                {
                    "type": "approval_requested",
                    "action_id": action_id,
                    "agent_id": agent_id,
                    "tool_name": tool_name,
                    "org_id": org_id,
                }
            )
        except Exception:
            logger.debug("approval broadcast failed", exc_info=True)

        try:
            await self._wait(pa)
        except (asyncio.TimeoutError, TimeoutError):
            pa.status = "expired"
            logger.warning("Approval timed out: %s", action_id)
            try:
                from aios.db.engine import async_session
                from aios.db.models import PendingAction as DBAction

                async with async_session() as sess:
                    row = await sess.get(DBAction, action_id)
                    if row and row.status == "pending":
                        row.status = "expired"
                        await sess.commit()
            except Exception:
                pass

        self._pending.pop(action_id, None)
        try:
            if pa.status != "expired":
                from aios.db.engine import async_session
                from aios.db.models import PendingAction as DBAction

                async with async_session() as sess:
                    row = await sess.get(DBAction, action_id)
                    if row:
                        row.status = pa.status
                        if pa.status in ("approved", "rejected"):
                            from datetime import datetime, timezone

                            row.decided_at = datetime.now(timezone.utc).replace(tzinfo=None)
                        await sess.commit()
        except Exception:
            pass
        return pa.status == "approved"

    async def _wait(self, pa: PendingAction) -> None:
        """Block until this action is decided, by either path.

        The in-process `Event` is the fast path (same process, e.g. tests and
        single-process dev). The DB poll is what makes the cross-process case
        work: the approver runs in the API process and writes `status` there,
        so the worker has to look at the row, not at its own memory.
        """
        deadline = time.monotonic() + self._timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError()
            if pa.status != "pending":
                return
            try:
                await asyncio.wait_for(
                    pa._event.wait(), timeout=min(self._POLL_INTERVAL_S, remaining)
                )
                return
            except (asyncio.TimeoutError, TimeoutError):
                pass
            status = await self._db_status(pa.id)
            if status and status != "pending":
                pa.status = status
                return

    @staticmethod
    async def _db_status(action_id: str) -> str | None:
        try:
            from aios.db.engine import async_session
            from aios.db.models import PendingAction as DBAction

            async with async_session() as sess:
                row = await sess.get(DBAction, action_id)
                return row.status if row else None
        except Exception:
            return None

    async def approve(self, action_id: str, decided_by: str = "", org_id: str = "") -> bool:
        """Approve a pending action, wherever the run is waiting.

        Both halves matter. The in-process entry wakes a waiter in this process;
        the DB write is what a waiter in the *worker* process polls for. The DB
        write used to be fire-and-forget on a detached task, so the API returned
        404 "already decided" while the write was still in flight — and if the
        process was busy, the write never happened at all.
        """
        had_waiter = action_id in self._pending
        ok = await self._decide(action_id, "approved", decided_by, org_id)
        if ok and not had_waiter and action_id not in self._pending:
            await self._replay_orphan(action_id, decided_by, org_id)
            await self._wake_agent_on_decision(action_id, "approved", decided_by, org_id)
        return ok

    async def reject(self, action_id: str, decided_by: str = "", org_id: str = "") -> bool:
        had_waiter = action_id in self._pending
        ok = await self._decide(action_id, "rejected", decided_by, org_id)
        if ok and not had_waiter and action_id not in self._pending:
            await self._wake_agent_on_decision(action_id, "rejected", decided_by, org_id)
        return ok

    @staticmethod
    async def _wake_agent_on_decision(action_id: str, status: str, decided_by: str, org_id: str) -> None:
        """Wake the requesting agent when nobody was waiting on this decision.

        A live waiter resumes inline; an orphan approval (run already ended,
        e.g. a plan approval parked by request_plan_approval) would otherwise
        decide into the void. Replay tools execute directly instead, and
        routine side-effect approvals dispatch their own job — both skipped.
        """
        try:
            from aios.db.engine import async_session
            from aios.db.models import PendingAction as DBAction
            from aios.tasks.queue import get_redis_pool

            async with async_session() as sess:
                row = await sess.get(DBAction, action_id)
                if not row or row.status != status or not row.agent_id:
                    return
                if org_id and str(row.org_id or "") != str(org_id):
                    return
                if row.tool_name in _REPLAY_TOOLS or row.tool_name == "routine_side_effect_approve":
                    return
                evidence = row.evidence if isinstance(row.evidence, dict) else {}
                plan_hash = str(evidence.get("plan_hash") or "")
                instruction = (
                    f"[approval decided] id={action_id} outcome={status} by={decided_by} "
                    f"tool={row.tool_name} task={row.task_id or '-'} "
                    f"summary={str(row.context_summary or '')[:500]}. "
                    "Act on this decision now: proceed if approved, adjust if rejected. "
                    "If a linked task is resolved by this decision, close it; otherwise "
                    "comment why it stays open."
                )
                if plan_hash:
                    instruction += (
                        f" This approval is bound to plan_hash={plan_hash}: only execute "
                        "that exact plan; if the plan changed, request approval again."
                    )
                pool = await get_redis_pool()
                await pool.enqueue_job(
                    "aios.tasks.jobs.proactive_event_job",
                    {
                        "event": {
                            "event_type": "agent.approval_decided",
                            "event_id": f"approval-{action_id}",
                            "payload": {"instruction": instruction},
                        },
                        "agent_id": row.agent_id,
                        "org_id": row.org_id,
                        "_direct_wake": True,
                    },
                    _job_id=f"approval-wake:{action_id}:{status}",
                )
        except Exception:
            logger.debug("approval wake failed for %s", action_id, exc_info=True)

    async def _decide(
        self, action_id: str, status: str, decided_by: str, org_id: str
    ) -> bool:
        pa = self._pending.get(action_id)
        # Org gate on both paths. Without it the DB write below happily stamped
        # another tenant's row.
        if pa is not None and org_id and getattr(pa, "org_id", "") != org_id:
            logger.warning(
                "%s refused cross-org: action=%s want_org=%s actual_org=%s",
                status, action_id, org_id, getattr(pa, "org_id", ""),
            )
            return False
        wrote = await self._write_db_status(action_id, status, decided_by, org_id)
        if pa is None or pa.status != "pending":
            # No waiter in this process (the normal case: the run is in the
            # worker). The DB write is the decision.
            if not wrote:
                logger.warning(
                    "decide: no pending action %s in DB or memory — %s ignored",
                    action_id, status,
                )
            return wrote
        if not wrote:
            return False
        pa.status = status
        pa._event.set()
        logger.info("%s: %s by %s", status.capitalize(), action_id, decided_by)
        return True

    @staticmethod
    async def _replay_orphan(action_id: str, decided_by: str, org_id: str) -> None:
        """Execute an orphaned approval once, using the approver's context."""
        if not decided_by or not org_id:
            return
        try:
            import aios.tools  # noqa: F401 — populates TOOL_REGISTRY
            from sqlalchemy import select as _sel

            from aios.core.tools import ToolEngine
            from aios.db.engine import async_session as _sess
            from aios.db.models import PendingAction as DBAction
            from aios.tools.registry import TOOL_REGISTRY

            async with _sess() as sess:
                row = (await sess.execute(
                    _sel(DBAction).where(
                        DBAction.id == action_id,
                        DBAction.org_id == org_id,
                        DBAction.status == "approved",
                        DBAction.decided_by == decided_by,
                    )
                )).scalar_one_or_none()
                if not row or row.tool_name not in _REPLAY_TOOLS:
                    return
                if row.tool_name not in TOOL_REGISTRY:
                    return
                raw_args = row.tool_args
                if not isinstance(raw_args, dict):
                    return
                # Caller-supplied marker is untrusted; DB row is authoritative.
                base_args = {
                    k: v for k, v in raw_args.items()
                    if k not in ("_requested_by", "_hitl_approved_action")
                }
                args = dict(base_args)
                args["_hitl_approved_action"] = {
                    "action_id": row.id,
                    "org_id": row.org_id,
                    "decided_by": row.decided_by,
                }
                tool_name = row.tool_name
                agent_id = row.agent_id or ""

                from aios.core.approval_evidence import verify_and_consume_approval

                evidence = await verify_and_consume_approval(
                    sess,
                    org_id=org_id,
                    approval_action_id=action_id,
                    expected_tool_name=tool_name,
                    args_match=lambda stored: (
                        isinstance(stored, dict)
                        and {
                            k: v for k, v in stored.items()
                            if k not in ("_requested_by", "_hitl_approved_action")
                        } == base_args
                    ),
                    proof_args=args,
                )
                if not evidence.ok:
                    logger.warning(
                        "approval replay evidence rejected action=%s reason=%s",
                        action_id, evidence.reason,
                    )
                    return
                await sess.commit()

            engine = ToolEngine(
                [tool_name], org_id=org_id, agent_id=agent_id,
                actor_user_id=decided_by,
            )
            await engine.execute(tool_name, json.dumps(args), approval_proof=evidence.proof)
            logger.info("Replayed approved action %s via %s", action_id, tool_name)
        except Exception:
            logger.exception("approval replay failed for %s", action_id)

    @staticmethod
    async def _write_db_status(
        action_id: str, status: str, decided_by: str, org_id: str
    ) -> bool:
        from datetime import datetime, timezone

        from sqlalchemy import update as _upd

        from aios.db.engine import async_session as _sess
        from aios.db.models import PendingAction as DBAction

        try:
            async with _sess() as sess:
                # Conditional UPDATE is the compare-and-set: concurrent
                # approvers cannot both flip the same pending row.
                stmt = (
                    _upd(DBAction)
                    .where(DBAction.id == action_id, DBAction.status == "pending")
                    .values(
                        status=status,
                        decided_by=decided_by,
                        decided_at=datetime.now(timezone.utc).replace(tzinfo=None),
                    )
                )
                if org_id:
                    stmt = stmt.where(DBAction.org_id == org_id)
                result = await sess.execute(stmt)
                if result.rowcount != 1:
                    return False
                await sess.commit()
                return True
        except Exception:
            logger.exception("decide: could not write %s for %s", status, action_id)
            return False

    def get_pending(self, agent_id: str = "", org_id: str = "") -> list[dict]:
        result = []
        for pa in self._pending.values():
            if pa.status != "pending":
                continue
            if agent_id and pa.agent_id != agent_id:
                continue
            if org_id and getattr(pa, "org_id", "") != org_id:
                continue
            result.append(
                {
                    "id": pa.id,
                    "agent_id": pa.agent_id,
                    "conversation_id": pa.conversation_id,
                    "tool_name": pa.tool_name,
                    "tool_args": pa.tool_args,
                    "context_summary": pa.context_summary,
                    "status": pa.status,
                    "created_at": pa.created_at,
                }
            )
        return result

    def cancel_expired(self) -> int:
        """Mark stale actions as expired."""
        now = time.time()
        expired = 0
        for pa in list(self._pending.values()):
            if pa.status == "pending" and now - pa.created_at > self._timeout:
                pa.status = "expired"
                pa._event.set()
                expired += 1
        return expired


# Global instance
approval_manager = ApprovalManager()


async def discard_standing_preapproval(db, *, action_id: str, org_id: str) -> None:
    """Remove a minted standing pre-approval that was not consumed (fail-closed)."""
    if not action_id or not org_id:
        return
    from sqlalchemy import delete as _delete

    from aios.db.models import PendingAction as DBPendingAction

    async def _delete_row(sess) -> None:
        await sess.execute(
            _delete(DBPendingAction)
            .where(DBPendingAction.id == action_id)
            .where(DBPendingAction.org_id == str(org_id))
            .where(DBPendingAction.consumed_at.is_(None))
        )
        await sess.flush()

    if db is not None:
        await _delete_row(db)
        return
    from aios.db.engine import async_session as _sess

    async with _sess() as sess:
        await _delete_row(sess)
        await sess.commit()


async def apply_standing_preapproval(
    db,
    *,
    org_id: str,
    agent_id: str,
    conversation_id: str,
    tool_name: str,
    args: dict,
    requested_by: str = "",
) -> str:
    """Return per-call approval id when stored scoped standing approval matches.

    Source: Organization.extra_data.security_policy. Founder-managed
    `preapproved_actions` (name scope) or `approvals` records
    `{action, approved, id|ticket, match?|scope?}`. `match` (dict subset of
    call args) narrows scope when present. Any match *mints* a per-call
    approved PendingAction verified by verify_and_consume_approval; no
    approval check is skipped. `created_by`/updated_by human provenance
    (security_policy.updated_by or org.founder_user_id) required.
    """
    org_id = str(org_id or "").strip()
    tool_name = str(tool_name or "").strip()
    if not org_id or not tool_name or not isinstance(args, dict):
        return ""

    async def _apply(sess, *, commit: bool = False) -> str:
        from aios.db.models import Organization, PendingAction as DBPendingAction

        org = await sess.get(Organization, org_id)
        if org is None:
            return ""
        extra = org.extra_data if isinstance(org.extra_data, dict) else {}
        sec = dict(extra.get("security_policy")) if isinstance(extra.get("security_policy"), dict) else {}

        matched_source: str | None = None
        match_scope: dict | None = None

        preapproved = sec.get("preapproved_actions")
        if isinstance(preapproved, list) and tool_name in preapproved:
            matched_source = "security_policy.preapproved_actions"
        else:
            approvals = sec.get("approvals")
            if isinstance(approvals, list):
                for rec in approvals:
                    if not isinstance(rec, dict):
                        continue
                    if rec.get("action") != tool_name or rec.get("approved") is not True:
                        continue
                    # expiry (optional, ISO; naive UTC assumed when no offset)
                    exp_raw = str(rec.get("expires_at") or rec.get("expires") or "").strip()
                    if exp_raw:
                        try:
                            from datetime import datetime as _dt, timezone as _tz

                            exp = _dt.fromisoformat(exp_raw.replace("Z", "+00:00"))
                            exp_naive = (
                                exp.astimezone(_tz.utc).replace(tzinfo=None)
                                if exp.tzinfo
                                else exp
                            )
                            if _dt.now(_tz.utc).replace(tzinfo=None) > exp_naive:
                                continue
                        except (ValueError, OverflowError):
                            continue
                    scope = rec.get("match", rec.get("scope"))
                    if scope is not None:
                        if not isinstance(scope, dict):
                            continue
                        if not all(args.get(k) == v for k, v in scope.items()):
                            continue
                        match_scope = dict(scope)
                    ref = str(rec.get("id") or rec.get("ticket") or "security_policy.approvals").strip()
                    matched_source = ref or "security_policy.approvals"
                    break

        if not matched_source:
            return ""

        decided_by = str(
            sec.get("updated_by")
            or extra.get("founder_user_id")
            or ""
        ).strip()
        if not decided_by:
            return ""

        action_id = str(uuid.uuid4())
        approval_args = dict(args)
        if requested_by:
            approval_args["_requested_by"] = requested_by
        import datetime as _datetime_mod

        row = DBPendingAction(
            id=action_id,
            org_id=org_id,
            agent_id=str(agent_id or "") or None,
            conversation_id=str(conversation_id or "") or None,
            tool_name=tool_name,
            tool_args=approval_args,
            context_summary=f"standing scoped pre-approval ({matched_source})",
            status="approved",
            decided_by=decided_by,
            decided_at=_datetime_mod.datetime.now(_datetime_mod.timezone.utc).replace(tzinfo=None),
            consumed_at=None,
            action_type="standing_preapproval",
            evidence={
                "standing_preapproval": matched_source,
                "match": match_scope or {},
                "human_provenance": "security_policy.updated_by",
            },
        )
        sess.add(row)
        await sess.flush()
        try:
            from aios.core.audit import log_audit

            await log_audit(
                sess, org_id, "approval.standing_preapproval", "pending_action",
                user_id=decided_by, resource_id=action_id,
                details={"tool_name": tool_name, "source": matched_source},
            )
            await sess.flush()
        except Exception:
            logger.debug("standing pre-approval audit failed", exc_info=True)
        if commit:
            await sess.commit()
        return action_id

    if db is not None:
        return await _apply(db, commit=False)
    from aios.db.engine import async_session as _sess

    async with _sess() as sess:
        return await _apply(sess, commit=True)
