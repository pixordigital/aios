import asyncio
import json
import logging
import os
import subprocess
import pathlib
from datetime import datetime, timezone

from aios.db.rls import bind_session_rls, reset_rls_org_id

logger = logging.getLogger(__name__)

_last_backup_day: str | None = None
_last_proactive_alert_day: str | None = None
_last_crm_mql_alert_day: str | None = None
_last_escalation_digest_day: str | None = None
_last_morning_digest_day: str | None = None
_lock_sess = None

async def _tick():
    from aios.db.engine import async_session
    from aios.db.models import AutomationTrigger, Workflow, WorkflowRun
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    try:
        from croniter import croniter
    except ImportError:
        logger.warning("croniter not installed, cron scheduler disabled")
        return
    async with async_session() as sess:
        # Background jobs: pass org_id for RLS-enabled mode per trigger.
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        trigs = (await sess.execute(select(AutomationTrigger).where(AutomationTrigger.type=="cron", AutomationTrigger.is_active==True))).scalars().all()
        for trig in trigs:
            rls_token = await bind_session_rls(sess, getattr(trig, "org_id", None))
            try:
                should_run = False
                if trig.next_run_at is None and trig.cron_expr:
                    try:
                        nxt = croniter(trig.cron_expr, now).get_next(datetime)
                        trig.next_run_at = nxt
                        await sess.commit()
                    except Exception as e:
                        logger.warning("cron invalid %s: %s", trig.id, e)
                        continue
                if trig.next_run_at and trig.next_run_at <= now:
                    should_run = True
                if should_run:
                    # Claim the trigger FIRST with a conditional UPDATE. Reading
                    # next_run_at and advancing it afterwards let every worker that
                    # polled the same due trigger fire it: with --workers 2 each cron
                    # workflow ran twice and the customer got every automated message
                    # twice. A conditional UPDATE is the lock -- the loser sees
                    # rowcount 0 and skips.
                    prev_due_at = trig.next_run_at
                    try:
                        from sqlalchemy import update as _update
                        _claim = await sess.execute(
                            _update(AutomationTrigger)
                            .where(
                                AutomationTrigger.id == trig.id,
                                AutomationTrigger.next_run_at <= now,
                            )
                            .values(next_run_at=croniter(trig.cron_expr, now).get_next(datetime),
                                    last_run_at=now)
                        )
                        await sess.commit()
                        if _claim.rowcount == 0:
                            continue  # another worker already claimed this tick
                    except Exception:
                        logger.exception("cron claim failed for trigger %s", trig.id)
                        continue
                    wf = await sess.get(Workflow, trig.workflow_id, options=[selectinload(Workflow.nodes)])
                    if not wf or wf.status != "active":
                        continue
                    if str(getattr(wf, "org_id", "") or "") != str(trig.org_id):
                        logger.warning("cron trigger %s skipped: workflow org mismatch", trig.id)
                        continue
                    # Concurrency policy: the claim above already consumed this
                    # slot. skip/coalesce both decline to stack a second run
                    # while one is active (coalesce logs the intent; a DAG run
                    # cannot merge inputs mid-flight — ponytail shortcut).
                    concurrency = str(getattr(trig, "concurrency_policy", "") or "skip_if_active")
                    if concurrency in ("skip_if_active", "coalesce_if_active"):
                        _active = (await sess.execute(
                            select(WorkflowRun.id).where(
                                WorkflowRun.workflow_id == wf.id,
                                WorkflowRun.status.in_(("pending", "running")),
                            ).limit(1)
                        )).first()
                        if _active:
                            logger.info(
                                "cron trigger %s %s: active run exists",
                                trig.id, concurrency,
                            )
                            continue
                    runs_to_create = 1
                    if (
                        str(getattr(trig, "catch_up_policy", "") or "skip_missed") == "enqueue_missed_with_cap"
                        and prev_due_at is not None
                        and trig.cron_expr
                    ):
                        try:
                            _nxt = croniter(trig.cron_expr, prev_due_at).get_next(datetime)
                            _missed = 0
                            while _nxt <= now and _missed < 2:
                                _missed += 1
                                _nxt = croniter(trig.cron_expr, _nxt).get_next(datetime)
                            runs_to_create = 1 + _missed
                        except Exception:
                            logger.warning("cron catch-up calc failed for trigger %s", trig.id)
                    for _run_idx in range(runs_to_create):
                        run = WorkflowRun(workflow_id=wf.id, org_id=trig.org_id, status="pending", inputs={"input": json.dumps({"trigger": "cron", "trigger_id": trig.id, "cron": trig.cron_expr}), "trigger_id": trig.id, "catch_up_index": _run_idx})
                        sess.add(run)
                        await sess.commit()
                        await sess.refresh(run)
                        try:
                            from aios.tasks.queue import enqueue_job
                            await enqueue_job("aios.tasks.jobs.workflow_run_job", {"workflow_id": wf.id, "run_id": run.id})
                        except Exception:
                            logger.exception("cron enqueue failed for trigger %s", trig.id)
                        logger.info("cron triggered workflow %s run %s", wf.id, run.id)
            finally:
                if rls_token is not None:
                    reset_rls_org_id(rls_token)

def _backup_audit(action: str, details: dict) -> None:
    try:
        from aios.core.audit_sink import append as _audit_append

        _audit_append("system", action, {"component": "cron_scheduler.backup", **details})
    except Exception:
        logger.debug("backup audit sink failed action=%s", action, exc_info=True)


def _resolve_backup_script() -> pathlib.Path | None:
    repo_root = pathlib.Path(__file__).resolve().parents[2]
    allowed = {
        (repo_root / "deploy" / "backup.sh").resolve(),
        pathlib.Path("/app/deploy/backup.sh").resolve(),
    }
    candidates = [
        repo_root / "deploy" / "backup.sh",
        pathlib.Path("/app/deploy/backup.sh"),
        pathlib.Path("deploy/backup.sh"),
    ]
    script = next((p for p in candidates if p.exists()), None)
    if script is None:
        return None
    resolved = script.resolve()
    if resolved.name != "backup.sh" or resolved not in allowed:
        _backup_audit("cron.backup.rejected", {"path": str(script), "resolved": str(resolved), "reason": "unexpected_path"})
        logger.error("backup.sh path rejected: %s resolved=%s", script, resolved)
        return None
    return resolved


async def _backup_tick():
    """Daily 03:00 UTC backup via deploy/backup.sh (minimalista, aws cli opcional)."""
    global _last_backup_day
    if os.getenv("AIOS_BACKUP_ENABLED", "1") == "0":
        return
    now = datetime.now(timezone.utc)
    # run once at 03:00 UTC (window 03:00-03:01)
    if now.hour != 3 or now.minute not in (0, 1):
        return
    today = now.date().isoformat()
    if _last_backup_day == today:
        return
    _last_backup_day = today
    script = _resolve_backup_script()
    if not script:
        logger.warning("backup.sh not found or rejected, skipping daily backup")
        return
    _backup_audit("cron.backup.start", {"script": str(script)})
    logger.info("daily backup 03:00 trigger %s", script)
    try:
        proc = await asyncio.to_thread(
            subprocess.run, ["bash", str(script)], capture_output=True, text=True, timeout=600
        )
        logger.info("backup done rc=%s out=%.500s", proc.returncode, proc.stdout or "")
        if proc.returncode != 0:
            _backup_audit("cron.backup.failed", {"script": str(script), "rc": proc.returncode})
            logger.warning("backup failed rc=%s err=%.500s", proc.returncode, proc.stderr or "")
        else:
            _backup_audit("cron.backup.completed", {"script": str(script), "rc": proc.returncode})
    except Exception as e:
        _backup_audit("cron.backup.failed", {"script": str(script), "error": str(e)[:300]})
        logger.exception("backup tick failed: %s", e)


async def _proactive_alerts_tick():
    """Detect a sales drop and publish it as an event.

    This used to send the WhatsApp alert itself. Now it only reports the fact;
    which agent decides to act on it (and whether to message a human at all) is
    the agent's own governance. That is what makes the behaviour configurable
    per org and per agent instead of hardcoded here.
    """
    global _last_proactive_alert_day
    now = datetime.now(timezone.utc)
    # "At or after 08:00", not "during minute 0-1 of hour 8". The old exact-window
    # check meant one delayed tick, a restart or a long GC pause silently skipped
    # the whole day; combined with the in-process once-a-day guard below, nothing
    # would ever tell that org its sales dropped.
    if now.hour < 8:
        return
    today = now.date().isoformat()
    if _last_proactive_alert_day == today:
        return
    _last_proactive_alert_day = today
    logger.info("proactive alerts 08:00 trigger")

    try:
        from aios.db.engine import async_session
        from aios.db.models import Organization
        from sqlalchemy import select

        from aios.core.events import publish as publish_event

        async with async_session() as sess:
            orgs = (
                await sess.execute(
                    select(Organization.id).where(
                        Organization.is_active == True,
                        Organization.extra_data.op("->>")("proactive_alerts") == "true",
                    )
                )
            ).scalars().all()

        for org_id in orgs:
            try:
                async with async_session() as sess:
                    rls_token = await bind_session_rls(sess, org_id)
                    try:
                        from aios.tools.proactive_alerts import check_sales_drop

                        alert = await check_sales_drop(org_id)
                    finally:
                        if rls_token is not None:
                            reset_rls_org_id(rls_token)
                if not alert:
                    continue
                await publish_event(
                    "sales.drop_detected",
                    org_id,
                    alert,
                    # Day-scoped so the daily check cannot fire the same
                    # drop twice if the tick is retried.
                    idempotency_key=f"sales-drop:{org_id}:{today}",
                )
                logger.info(
                    "sales.drop_detected published org=%s drop=%.1f%%",
                    org_id, alert.get("drop_pct", 0),
                )
            except Exception as e:
                logger.exception("sales drop check failed for org %s: %s", org_id, e)
    except Exception as e:
        logger.exception("Proactive alerts tick failed: %s", e)


async def _crm_mql_stale_tick():
    """Publish an event per stalled open deal (unengaged 7d+ or follow-up overdue, via crm_service.work_queue).

    Was: resolve the owner's phone and send WhatsApp directly. Now the stall is
    a fact on the bus, so an agent can decide to nudge the owner, re-score the
    deal, or do nothing. The phone lookup and message template move into the
    agent, which is where they belong.
    """
    global _last_crm_mql_alert_day
    now = datetime.now(timezone.utc)
    if now.hour < 9:
        return
    today = now.date().isoformat()
    if _last_crm_mql_alert_day == today:
        return
    _last_crm_mql_alert_day = today
    logger.info("crm mql stale 09:00 trigger")

    try:
        from aios.db.engine import async_session
        from aios.db.models import CrmDeal, Organization, Agent
        from sqlalchemy import select

        from aios.core.events import publish as publish_event
        from aios.core.home_inbox import proactivity_paused

        async with async_session() as sess:
            org_rows = (await sess.execute(
                select(Organization.id, Organization.extra_data).where(Organization.is_active == True)
            )).all()
        # Org-level proactivity pause (Settings): paused orgs publish no
        # stall events, so no agent wakes up over stale deals.
        orgs = [oid for oid, extra in org_rows if not proactivity_paused(extra)]
        for org_id in orgs:
            try:
                async with async_session() as sess:
                    rls_token = await bind_session_rls(sess, org_id)
                    try:
                        from aios.core import crm_service

                        queue = await crm_service.work_queue(sess, org_id, stale_days=7)
                        stale = [r for r in queue if r["is_unengaged"] or r["follow_up_due"]]
                        # Need pipeline/value per deal for the payload.
                        ids = [r["deal_id"] for r in stale]
                        deals = {}
                        if ids:
                            deals = {d.id: d for d in (await sess.execute(
                                select(CrmDeal).where(CrmDeal.id.in_(ids)))).scalars().all()}
                        owner_ids = {r["agent_id"] for r in stale if r["agent_id"]}
                        owners = {}
                        if owner_ids:
                            owners = {a.id: a for a in (await sess.execute(select(Agent).where(Agent.id.in_(owner_ids)))).scalars().all()}
                    finally:
                        if rls_token is not None:
                            reset_rls_org_id(rls_token)
            except Exception:
                logger.exception("crm mql stale org query failed org=%s", org_id)
                continue

            for r in stale:
                d = deals.get(r["deal_id"])
                owner = owners.get(r["agent_id"]) if r["agent_id"] else None
                days_stalled = r["days_since_contact"] if r["days_since_contact"] is not None else (r["days_since_created"] or 7)
                try:
                    await publish_event(
                        "crm.deal_stalled",
                        org_id,
                        {
                            "deal_id": r["deal_id"],
                            "lead_name": r["lead_name"],
                            "lead_email": r["lead_email"],
                            "pipeline": d.pipeline if d else "default",
                            "value": float(r["value"] or 0),
                            "stage": r["stage"],
                            "days_stalled": int(days_stalled),
                            "next_follow_up": r["next_follow_up"],
                            "attempts": r["attempts"],
                            "owner_agent_id": r["agent_id"] or "",
                            "owner_agent_name": owner.name if owner else "",
                        },
                        idempotency_key=f"crm-stalled:{r['deal_id']}:{today}",
                    )
                except Exception:
                    # One bad deal must not abort the org sweep.
                    logger.exception("crm.deal_stalled publish failed deal=%s", r["deal_id"])
    except Exception as e:
        logger.exception("CRM mql stale tick failed: %s", e)


async def _expire_pending_tick():
    """Daily 02:00 UTC — expira PendingAction pending vencidas: expires_at (runtime, now+timeout) ou corte de idade por org pending_expiry_days (default 7, legado/alert-only)."""
    now = datetime.now(timezone.utc)
    if now.hour != 2 or now.minute not in (0, 1):
        return
    try:
        from aios.db.engine import async_session
        from aios.db.models import Organization, PendingAction
        from sqlalchemy import select

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization).where(Organization.is_active == True))).scalars().all()
        for org in orgs:
            try:
                days = int((org.extra_data or {}).get("pending_expiry_days", 7))
                if not 1 <= days <= 60:
                    days = 7
            except Exception:
                days = 7
            _now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
            cutoff = _now_naive - __import__("datetime").timedelta(days=days)
            try:
                async with async_session() as sess:
                    rls_token = await bind_session_rls(sess, org.id)
                    try:
                        from sqlalchemy import or_, update

                        # Runtime approvals carry expires_at (now+timeout);
                        # legacy/alert rows fall back to the per-org age cutoff.
                        await sess.execute(
                            update(PendingAction)
                            .where(PendingAction.org_id == org.id, PendingAction.status == "pending",
                                   or_(PendingAction.created_at < cutoff,
                                       PendingAction.expires_at < _now_naive))
                            .values(status="expired")
                        )
                        await sess.commit()
                    finally:
                        if rls_token is not None:
                            reset_rls_org_id(rls_token)
            except Exception:
                logger.exception("expire_pending tick failed org=%s", org.id)
        logger.info("expire_pending tick done")
    except Exception:
        logger.exception("expire_pending tick failed")


def _recurring_due(item: dict, now: datetime) -> bool:
    """Pure due check for one recurring schedule item. `now` is naive UTC."""
    if not isinstance(item, dict):
        return False
    if not item.get("enabled", True):
        return False
    cron = str(item.get("cron") or "").strip()
    if not cron:
        return False
    last_raw = str(item.get("last_created_at") or "").strip()
    if not last_raw:
        # arm for next occurrence instead of backfill; caller stamps last_created_at=now
        return False
    try:
        from croniter import croniter
    except ImportError:
        return False
    try:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
        if last.tzinfo is not None:
            last = last.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        return False
    try:
        nxt = croniter(cron, last).get_next(datetime)
    except (ValueError, OverflowError):
        return False
    return nxt <= now


async def _recurring_business_runs_tick():
    """Create pending-approval business runs for due recurring schedules.

    Schedules live in Organization.extra_data["recurring_business_runs"]; each
    due item only *creates* a pending-approval run — execution still needs a
    human-approved DecisionRecord. Never raises for one bad item.
    """
    try:
        from croniter import croniter
    except ImportError:
        logger.warning("croniter not installed, recurring business runs disabled")
        return

    from pydantic import ValidationError
    from sqlalchemy import select

    from aios.core.business_run import BusinessRunSpec, create_business_run
    from aios.db.engine import async_session
    from aios.db.models import Organization

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = now.isoformat()

    async with async_session() as sess:
        org_ids = list(
            (await sess.execute(select(Organization.id).where(Organization.is_active == True)))
            .scalars()
            .all()
        )
        for org_id in org_ids:
            try:
                org = await sess.get(Organization, org_id)
                if org is None:
                    continue
                data = dict(org.extra_data or {})
                raw_recurring = data.get("recurring_business_runs")
                if not isinstance(raw_recurring, list) or not raw_recurring:
                    continue
                org_slug = org.slug
                recurring = [dict(i) if isinstance(i, dict) else i for i in raw_recurring]
                for item in recurring:
                    if not isinstance(item, dict):
                        logger.warning("recurring business run org=%s: invalid entry %r, skipped", org_id, item)
                        continue
                    name = item.get("name")
                    if not isinstance(name, str) or not name.strip():
                        logger.warning("recurring business run org=%s: missing name, skipped", org_id)
                        continue
                    if not item.get("enabled", True):
                        continue
                    cron = str(item.get("cron") or "").strip()
                    if not cron:
                        logger.warning("recurring business run %s org=%s: missing cron, skipped", name, org_id)
                        continue
                    try:
                        cron_is_valid = croniter.is_valid(cron)
                    except ValueError:
                        cron_is_valid = False
                    if not cron_is_valid:
                        logger.warning("recurring business run %s org=%s: invalid cron %r, skipped", name, org_id, cron)
                        continue
                    spec_raw = item.get("spec")
                    if not isinstance(spec_raw, dict):
                        logger.warning("recurring business run %s org=%s: invalid spec, skipped", name, org_id)
                        continue
                    spec_in = dict(spec_raw)
                    if not str(spec_in.get("org_slug") or "").strip():
                        spec_in["org_slug"] = org_slug
                    if not str(spec_in.get("title") or "").strip():
                        spec_in["title"] = name
                    if "auto_approve" not in spec_in and isinstance(item.get("auto_approve"), bool):
                        spec_in["auto_approve"] = bool(item.get("auto_approve"))
                    try:
                        spec = BusinessRunSpec.model_validate(spec_in)
                    except ValidationError as exc:
                        logger.warning("recurring business run %s org=%s: invalid spec: %s, skipped", name, org_id, exc)
                        continue

                    created_by = str(item.get("created_by") or data.get("founder_user_id") or "")

                    last_value = item.get("last_created_at")
                    if last_value is None:
                        last_raw = ""
                    elif isinstance(last_value, str):
                        last_raw = last_value.strip()
                    else:
                        logger.warning("recurring business run %s org=%s: invalid last_created_at %r, skipped", name, org_id, last_value)
                        continue
                    if not last_raw:
                        old_last = last_value
                        item["last_created_at"] = now_iso  # arm; no backfill
                        org.extra_data = {**data, "recurring_business_runs": recurring}
                        try:
                            await sess.commit()
                        except Exception:
                            await sess.rollback()
                            item["last_created_at"] = old_last
                            logger.exception("recurring business run %s org=%s: arming failed", name, org_id)
                        continue

                    try:
                        datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
                    except (ValueError, OverflowError):
                        logger.warning("recurring business run %s org=%s: invalid last_created_at %r, skipped", name, org_id, last_raw)
                        continue

                    if not _recurring_due(item, now):
                        continue

                    try:
                        await create_business_run(sess, spec, created_by)
                    except Exception as exc:
                        await sess.rollback()
                        logger.warning("recurring business run %s org=%s: create failed, skipped: %s", name, org_id, exc)
                        continue

                    old_last = item.get("last_created_at")
                    item["last_created_at"] = now_iso
                    org.extra_data = {**data, "recurring_business_runs": recurring}
                    try:
                        await sess.commit()
                    except Exception:
                        await sess.rollback()
                        item["last_created_at"] = old_last
                        logger.exception("recurring business run %s org=%s: stamping last_created_at failed", name, org_id)
            except Exception:
                await sess.rollback()
                logger.exception("recurring business runs tick failed org=%s", org_id)
                continue


async def _morning_digest_tick():
    """Daily proactive morning digest: orgs get one exception-oriented digest.

    Reuses existing owner digest delivery. Read-only; no side effects. Runs at
    or after 09:00 UTC once per day.
    """
    global _last_morning_digest_day
    now = datetime.now(timezone.utc)
    if now.hour < 9:
        return
    today = now.date().isoformat()
    if _last_morning_digest_day == today:
        return
    _last_morning_digest_day = today
    logger.info("morning digest 09:00 trigger")

    try:
        from aios.db.engine import async_session
        from aios.db.models import Organization
        from sqlalchemy import select

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization.id).where(Organization.is_active == True))).scalars().all()
        for org_id in orgs:
            try:
                from aios.api.operator_inbox import send_owner_digest

                await send_owner_digest(org_id)
            except Exception:
                logger.exception("morning digest delivery failed org=%s", org_id)
    except Exception:
        logger.exception("morning digest tick failed")


async def _schedule_reminders_tick():
    """Fire due secretary reminders (events/tasks) + expire schedule requests, per active org."""
    try:
        from aios.core.personal_briefing import fire_due_reminders
        from aios.db.engine import async_session
        from aios.db.models import Organization
        from sqlalchemy import select

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization.id).where(Organization.is_active == True))).scalars().all()
        for org_id in orgs:
            try:
                await fire_due_reminders(org_id)
            except Exception:
                logger.exception("schedule reminders failed org=%s", org_id)
    except Exception:
        logger.exception("schedule reminders tick failed")


async def _secretary_briefing_tick():
    """Morning briefing at/after 08:00, evening wrap at/after 18:00 (America/Sao_Paulo).

    Per-owner-per-day dedupe lives in the DB (org.extra_data stamps in
    personal_briefing), so no in-process day guard is needed here.
    """
    try:
        from zoneinfo import ZoneInfo

        sp_now = datetime.now(ZoneInfo("America/Sao_Paulo"))
        if sp_now.hour < 8:
            return
        from aios.core.personal_briefing import owner_user_ids, send_evening_wrap, send_morning_briefing
        from aios.db.engine import async_session
        from aios.db.models import Organization
        from sqlalchemy import select

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization.id).where(Organization.is_active == True))).scalars().all()
            owners_by_org = {}
            for org_id in orgs:
                owners_by_org[org_id] = await owner_user_ids(sess, org_id)

        for org_id, owner_ids in owners_by_org.items():
            for owner_user_id in owner_ids:
                try:
                    await send_morning_briefing(org_id, owner_user_id)
                except Exception:
                    logger.exception("secretary morning briefing failed org=%s owner=%s", org_id, owner_user_id)
                if sp_now.hour >= 18:
                    try:
                        await send_evening_wrap(org_id, owner_user_id)
                    except Exception:
                        logger.exception("secretary evening wrap failed org=%s owner=%s", org_id, owner_user_id)
    except Exception:
        logger.exception("secretary briefing tick failed")


async def _escalation_digest_tick():
    """Daily escalation digest: orgs with pending HITL items get one bus event.

    Overnight autonomy leaves PendingActions pending; the daily digest turns
    the pending queue into a single `escalation.digest` fact so the subscribed
    agent owns the decision (and may notify the human) — same bus pattern as the
    proactive alerts tick.
    """
    global _last_escalation_digest_day
    now = datetime.now(timezone.utc)
    # Digest at/after 21:00 UTC, once per day.
    if now.hour < 21:
        return
    today = now.date().isoformat()
    if _last_escalation_digest_day == today:
        return
    _last_escalation_digest_day = today
    logger.info("escalation digest 21:00 trigger")

    try:
        from aios.db.engine import async_session
        from aios.db.models import Organization, PendingAction
        from sqlalchemy import select

        from aios.core.events import publish as publish_event

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization.id).where(Organization.is_active == True))).scalars().all()
        for org_id in orgs:
            try:
                async with async_session() as sess:
                    rls_token = await bind_session_rls(sess, org_id)
                    try:
                        pendings = (await sess.execute(
                            select(PendingAction).where(
                                PendingAction.org_id == org_id,
                                PendingAction.status == "pending",
                            )
                        )).scalars().all()
                    finally:
                        if rls_token is not None:
                            reset_rls_org_id(rls_token)
                try:
                    from aios.api.operator_inbox import send_owner_digest

                    await send_owner_digest(org_id)
                except Exception:
                    logger.exception("owner digest delivery failed org=%s", org_id)
                if not pendings:
                    continue
                await publish_event(
                    "escalation.digest",
                    org_id,
                    {
                        "digest_date": today,
                        "pending_count": len(pendings),
                        "pending": [
                            {
                                "id": p.id,
                                "tool_name": p.tool_name,
                                "action_type": p.action_type,
                                "risk": p.risk,
                                "context_summary": p.context_summary,
                                "mission_id": p.mission_id,
                                "task_id": p.task_id,
                            }
                            for p in pendings
                        ],
                    },
                    idempotency_key=f"escalation-digest:{org_id}:{today}",
                )
                logger.info("escalation.digest published org=%s pending=%d", org_id, len(pendings))
            except Exception as e:
                logger.exception("escalation digest failed org=%s: %s", org_id, e)
    except Exception as e:
        logger.exception("escalation digest tick failed: %s", e)


async def _try_singleton_lock():
    """Take the Postgres advisory lock that elects the cron writer.

    run_once() is called by the ARQ cron in every worker process. Without the
    lock each worker would tick the same AutomationTrigger rows (the conditional
    UPDATE claim saves the workflow, but the per-process daily guards would
    still duplicate backup/proactive sweeps). The lock makes exactly one
    process the writer regardless of worker count.
    """
    from aios.db.engine import async_session
    from sqlalchemy import text as _t
    global _lock_sess
    sess = None
    try:
        sess = async_session()
        got = (await sess.execute(
            _t("SELECT pg_try_advisory_lock(:k)"), {"k": 0x41494F53}
        )).scalar()
        if not got:
            # The loser used to keep this session open forever: two idle-in-
            # transaction backends holding a transaction snapshot and a pooled
            # connection for the life of the process.
            await sess.close()
            return False
        # Session-level advisory locks survive COMMIT, and committing keeps the
        # winner out of "idle in transaction" (which pins an old snapshot and
        # blocks vacuum).
        await sess.commit()
        _lock_sess = sess
        return True
    except Exception:
        # SQLite (tests/local) has no advisory locks. Fall back to allowing it;
        # SQLite is single-process anyway.
        try:
            if sess is not None:
                await sess.close()
        except Exception:
            pass
        _lock_sess = None
        return True


async def run_once() -> None:
    """Run one scheduler iteration.

    Called by the ARQ cron in every worker. On Postgres the advisory lock elects
    one writer per tick; the loser returns without touching anything. SQLite has
    no advisory locks (and is single-process), so it just runs.
    """
    from aios.db.engine import engine

    global _lock_sess
    if engine.dialect.name.startswith("postgres"):
        if not await _try_singleton_lock():
            logger.debug("cron scheduler: another process holds the lock")
            return
    try:
        for step in (_tick, _backup_tick, _proactive_alerts_tick, _crm_mql_stale_tick, _expire_pending_tick, _morning_digest_tick, _escalation_digest_tick, _recurring_business_runs_tick, _schedule_reminders_tick, _secretary_briefing_tick):
            try:
                await step()
            except Exception:
                logger.exception("%s failed", step.__name__)
    finally:
        # Session-level lock dies with the connection; holding it between ticks
        # would pin a pooled connection for the life of the worker. But
        # AsyncSession.close() only returns the connection to the pool — the
        # backend (and its session lock) survives, which also blocked the
        # migration advisory lock sharing this key (2026-12-10 deploys hung).
        # Unlock explicitly before returning the session to the pool.
        if _lock_sess is not None:
            try:
                from sqlalchemy import text as _t

                await _lock_sess.execute(_t("SELECT pg_advisory_unlock(:k)"), {"k": 0x41494F53})
                await _lock_sess.commit()
            except Exception:
                pass
            try:
                await _lock_sess.close()
            except Exception:
                pass
            _lock_sess = None
