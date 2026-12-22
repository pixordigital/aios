"""ARQ worker entry point — processes background jobs.

Starts an ARQ worker that picks up queued jobs from Redis.
Registered jobs in aios.tasks.jobs.FUNCTIONS.
Reads Redis URL from settings.redis_url or REDIS_URL env.

Usage:
    python -m aios.tasks.worker
    aios-worker
"""

import logging

logger = logging.getLogger(__name__)
import asyncio
import os
import sys
from arq import cron
from arq.connections import RedisSettings
from arq.worker import Function as _ArqFunction
from aios.config import settings
from .jobs import (
    FUNCTIONS,
    br_archive_job,
    br_receita_import_job,
    br_refresh_crawl_job,
    event_consume_job,
    mission_tick_job,
    monthly_report_job,
    night_shift_job,
    owner_escalation_job,
    stale_shared_task_watchdog_job,
    template_status_reconcile_job,
    weekly_report_job,
    weekly_standup_job,
    workday_job,
)


def _parse_redis(redis_url: str) -> RedisSettings:
    """Parse redis:// into RedisSettings.

    Delegates to the API process's parser rather than re-implementing it. This
    copy dropped `username`, `ssl` and the settings fallback, so a `user:pass`
    URL authenticated as `AUTH pass` (WRONGPASS) and `rediss://` dialled in
    plaintext — and since WorkerSettings read a bare default when
    AIOS_REDIS_URL was unset, the worker silently polled localhost while the API
    worked fine.
    """
    from .queue import _parse_redis as _shared

    return _shared(redis_url)


async def cron_tick_job(ctx):
    try:
        from aios.core.cron_scheduler import run_once

        await run_once()
    except Exception:
        logging.getLogger(__name__).exception("cron tick job failed")


async def telemetry_flush_job(ctx):
    """Flush metrics accumulated in this process; the API loop cannot see them."""
    try:
        from aios.core.audit_sink import mirror_telemetry
        from aios.core.telemetry import telemetry

        mirror_telemetry(telemetry)  # best-effort; independent sink before DB clears buffer
        await telemetry.flush_to_db()
    except Exception:
        logging.getLogger(__name__).exception("telemetry flush job failed")


async def approval_expire_job(ctx):
    try:
        from aios.core.approval import approval_manager

        n = approval_manager.cancel_expired()
        if n:
            logging.getLogger(__name__).info("Expired %d approvals", n)
    except Exception:
        logging.getLogger(__name__).exception('cron job failed')


async def autoscale_job(ctx):
    try:
        from aios.db.engine import async_session
        from aios.db.models import Organization
        from sqlalchemy import select

        from aios.core.autoscaling import check_autoscale, evaluate_team_hire
        from aios.db.models import Team

        async with async_session() as sess:
            orgs = (await sess.execute(select(Organization))).scalars().all()
            # No slicing: silently skipping orgs past 20 would leave them
            # without autoscaling and without any signal. One org today, but
            # the loop is cheap and correctness shouldn't depend on count.
            for org in orgs:
                await check_autoscale(org.id)
                teams = (await sess.execute(
                    select(Team).where(Team.org_id == org.id)
                )).scalars().all()
                for team in teams:
                    await evaluate_team_hire(org.id, team)
    except Exception:
        logging.getLogger(__name__).exception('cron job failed')


async def canary_rollback_job(ctx):
    try:
        from datetime import datetime, timedelta, timezone

        from sqlalchemy import select

        from aios.db.engine import async_session
        from aios.db.models import AgentInstance, AgentMetric

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        async with async_session() as sess:
            rows = (
                await sess.execute(
                    select(AgentInstance).where(AgentInstance.status == "running")
                )
            ).scalars().all()
            for inst in rows:
                extra = inst.extra_data or {}
                if not extra.get("canary"):
                    continue
                deployed_at = extra.get("deployed_at")
                try:
                    if deployed_at:
                        dt = datetime.fromisoformat(deployed_at.replace("Z", "+00:00"))
                        if dt > cutoff:
                            continue
                except Exception:
                    logger.warning(
                        "canary %s has an unparseable deployed_at; skipping rollback check",
                        getattr(inst, "id", "?"),
                    )
                    continue
                metrics = (
                    await sess.execute(
                        select(AgentMetric)
                        .where(AgentMetric.agent_id == inst.agent_id)
                        .order_by(AgentMetric.hour.desc())
                        .limit(3)
                    )
                ).scalars().all()
                if not metrics:
                    continue
                total_m = sum(m.messages for m in metrics) or 1
                total_e = sum(m.errors for m in metrics)
                err_rate = total_e / total_m
                if err_rate > 0.05 or any(m.avg_response_ms > 5000 for m in metrics):
                    inst.status = "stopped"
                    q = await sess.execute(
                        select(AgentInstance).where(
                            AgentInstance.agent_id == inst.agent_id,
                            AgentInstance.status == "stopped",
                        )
                    )
                    prev = q.scalars().first()
                    if prev and prev.id != inst.id:
                        prev.status = "running"
                    await sess.commit()
                    logging.getLogger(__name__).warning(
                        "Canary auto-rollback agent %s err=%.1f%%", inst.agent_id, err_rate * 100
                    )
    except Exception:
        logging.getLogger(__name__).exception('cron job failed')


async def _learning_job_wrapper(ctx, job_fn_name: str):
    try:
        from aios.tasks.learning_worker import (
            pattern_extraction_job, memory_consolidation_job,
            optimization_review_job, eval_review_job,
        )
        mapping = {
            "pattern_extraction": pattern_extraction_job,
            "memory_consolidation": memory_consolidation_job,
            "optimization_review": optimization_review_job,
            "eval_review": eval_review_job,
        }
        fn = mapping.get(job_fn_name)
        if fn is None:
            # An unknown learning job used to return success without doing
            # anything, so a typo in the cron table looked like a healthy run.
            raise ValueError(f"unknown learning job: {job_fn_name!r}")
        await fn(ctx)
    except Exception:
        import logging
        logging.getLogger(__name__).exception("learning job %s failed", job_fn_name)


async def _pattern_extraction_cron(ctx):
    await _learning_job_wrapper(ctx, "pattern_extraction")


async def _memory_consolidation_cron(ctx):
    await _learning_job_wrapper(ctx, "memory_consolidation")


async def _optimization_review_cron(ctx):
    await _learning_job_wrapper(ctx, "optimization_review")


async def _eval_review_cron(ctx):
    await _learning_job_wrapper(ctx, "eval_review")


async def integration_outbox_flush_job(ctx, outbox_id: str | None = None):
    from aios.integrations.arvo.publisher import integration_outbox_flush
    return await integration_outbox_flush(ctx, outbox_id=outbox_id)


async def integration_outbox_cron(ctx):
    from aios.integrations.arvo.publisher import flush_outbox
    await flush_outbox(batch=20)


def _aliased(fn, name: str):
    """Register fn under an alternate name.

    ARQ keys its function registry on ``func.name`` (default: ``__name__``), but
    most enqueue sites here pass the fully-qualified path, e.g.
    ``enqueue_job("aios.tasks.jobs.process_inbound", ...)``. Without this the
    worker logs "function ... not found" and drops the job.
    """
    async def wrapper(ctx, *args, **kwargs):
        return await fn(ctx, *args, **kwargs)

    wrapper.__name__ = name
    wrapper.__qualname__ = name
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _registry(functions, namespace: str | None = None):
    """Every job registered under its bare name and its qualified name.

    Enqueue sites address jobs as "aios.tasks.jobs.<name>" even when the
    function itself is imported from another module (deliver_message lives in
    aios.core.delivery but is dispatched as aios.tasks.jobs.deliver_message),
    so pass ``namespace`` to force the addressable form.
    """
    out = []
    for fn in functions:
        out.append(fn)
        bare = fn.__name__
        for qual in {f"{fn.__module__}.{bare}", f"{namespace}.{bare}" if namespace else None}:
            if qual and qual != bare:
                out.append(_aliased(fn, qual))
    return out


# --- Runtime knob watcher -------------------------------------------------
# The dashboard saves worker_max_jobs in platform_settings, but ARQ builds its
# concurrency semaphore from WorkerSettings.max_jobs at boot — the value cannot
# change in a live process. Instead of forcing a manual redeploy, the worker
# polls the saved value and exec-restarts itself (same PID, same container)
# when it differs. In-flight jobs die with the old image; ARQ retries them
# after job_timeout and process_inbound resumes incomplete attempts.
# shortcut: hard exec, no drain — upgrade to drain-aware restart if agent
# turns routinely outlive the 300s job timeout.

_RUNTIME_RESTART_POLL_S = 15


def _saved_max_jobs_restart(saved: dict, current: int) -> int | None:
    """New `worker_max_jobs` when the saved value differs from this process."""
    want = saved.get("worker_max_jobs")
    return want if want is not None and want != current else None


def _worker_restart_argv() -> list[str]:
    return [sys.executable, "-m", "aios.tasks.worker"]


async def _runtime_knob_watcher():
    if os.getenv("AIOS_WORKER_AUTORESTART", "1") == "0":
        logger.info("worker: runtime knob watcher disabled (AIOS_WORKER_AUTORESTART=0)")
        return
    while True:
        await asyncio.sleep(_RUNTIME_RESTART_POLL_S)
        try:
            from aios.core.platform_settings import get_saved_knobs
            from aios.db.backend import db_session

            async with db_session() as db:
                saved = await get_saved_knobs(db)
            new_jobs = _saved_max_jobs_restart(saved, settings.worker_max_jobs)
            if new_jobs is None:
                continue
            logger.warning(
                "worker: platform_settings worker_max_jobs=%s != process %s — "
                "restarting worker process to apply",
                new_jobs, settings.worker_max_jobs,
            )
            # Pool knobs ride along: the restarted process re-reads env at boot.
            for key in ("worker_max_jobs", "db_pool_size", "db_max_overflow"):
                if key in saved:
                    os.environ[f"AIOS_{key.upper()}"] = str(saved[key])
            os.execv(sys.executable, _worker_restart_argv())
        except Exception:
            logger.debug("worker: runtime knob watcher poll failed", exc_info=True)


class WorkerSettings:
    functions = _registry(FUNCTIONS, namespace="aios.tasks.jobs") + _registry([
        approval_expire_job, autoscale_job, canary_rollback_job,
        cron_tick_job,
        mission_tick_job,
        telemetry_flush_job,
        _learning_job_wrapper,
        integration_outbox_flush_job,
        template_status_reconcile_job,
    ])
    # Monthly BR import exceeds the global 300s job timeout (full-scan DuckDB
    # query); re-register it alone with an 1800s budget. Self-chunking still
    # bounds each invocation's DB work via max_seconds in the job itself.
    functions = [
        f for f in functions
        if getattr(f, "__name__", getattr(f, "name", "")) not in ("br_receita_import_job", "aios.tasks.jobs.br_receita_import_job")
    ] + [
        _ArqFunction("br_receita_import_job", br_receita_import_job, timeout_s=1800, keep_result_s=None, keep_result_forever=False, max_tries=1),
        _ArqFunction("aios.tasks.jobs.br_receita_import_job", br_receita_import_job, timeout_s=1800, keep_result_s=None, keep_result_forever=False, max_tries=1),
    ]
    cron_jobs = [
        cron(cron_tick_job, second=0),
        # Mission driver. Every tick re-derives from persisted state and claims
        # each mission with a CAS lease, so overlap is harmless.
        cron(mission_tick_job, second={10, 40}),
        cron(telemetry_flush_job, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}),
        cron(approval_expire_job, minute=5),
        cron(autoscale_job, minute=0),
        cron(canary_rollback_job, minute=10),
        cron(_pattern_extraction_cron, minute=30),
        cron(_memory_consolidation_cron, minute=0),
        cron(_optimization_review_cron, minute=15),
        cron(_eval_review_cron, minute=25),
        # Meta review runs up to 24h and drops webhooks; re-poll stale PENDING rows.
        cron(template_status_reconcile_job, minute=23),
        cron(integration_outbox_cron, second=30),
        # Event-driven proactive agents. This timer only wakes the consumer to
        # read the stream — it never decides what an agent does, so no agent
        # work happens unless an event was actually published.
        cron(event_consume_job, second={0, 20, 40}),
        # 07:00, before the 08:00 sales sweep, so a rep works today's board on
        # freshly-staged data rather than yesterday's.
        cron(workday_job, hour=7, minute=0),
        # 03:00 UTC nightly maintenance/reporting. Read-only; no customer mutation.
        cron(night_shift_job, hour=3, minute=0),
        cron(owner_escalation_job, minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55}),
        cron(stale_shared_task_watchdog_job, minute={2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57}),
        cron(weekly_standup_job, hour=9, minute=0),  # daily trigger, self-skips unless Monday
        cron(weekly_report_job, hour=10, minute=0),  # founder report, Mondays 07:00 BRT (10:00 UTC)
        cron(monthly_report_job, hour=10, minute=0),  # founder report, 1st of month 07:00 BRT (10:00 UTC)
        # BR empresas base: Receita import day 5 03:00 UTC (chunked, self-continuing);
        # archive daily 04:00 UTC, job self-skips unless Sunday.
        cron(br_receita_import_job, day=5, hour=3, minute=0),
        cron(br_archive_job, hour=4, minute=0),
        cron(br_refresh_crawl_job, minute={0, 10, 20, 30, 40, 50}),
    ]
    redis_settings = _parse_redis(settings.redis_url or os.getenv("REDIS_URL", ""))
    max_jobs = settings.worker_max_jobs
    # 600, not 300: a turn that hits a HITL tool gate waits up to 300s for the
    # approval (approval.ApprovalManager timeout) on top of the time already
    # spent generating. At 300 the job was always killed before the approval
    # expired, so the run died silently and the customer got no reply
    # (2026-12-19: inbound job 300.01s TimeoutError while waiting on sql_query
    # approval). Keep jobs._INBOUND_LOCK_TTL_S above this value.
    job_timeout = 600
    poll_delay = 0.2
    health_check_interval = 60
    log_results = True
    keep_result = 3600
    retry_jobs = True

    @staticmethod
    async def on_startup(ctx):
        from aios.db.engine import init_db
        try:
            await init_db()
            from aios.db.engine import check_connection_budget

            await check_connection_budget()
        except Exception:
            logging.getLogger(__name__).exception(
                "worker startup: init_db failed; refusing to boot a worker "
                "whose every job would fail"
            )
            raise
        # Same registration the API process does in its lifespan. Without it
        # every syscall dispatched from a worker hit "No handler" and silently
        # fell back to the direct provider, losing per-org secret resolution —
        # so an org's own LLM key was ignored on every background run.
        try:
            from aios.main import _register_syscall_handlers

            await _register_syscall_handlers()
        except Exception:
            logging.getLogger(__name__).exception(
                "worker: syscall handlers not registered — LLM calls will use "
                "the instance key instead of the org's"
            )

        # Delivery runs in this process, so the guard must be hydrated here,
        # not only in the API lifespan: an empty guard re-sends to contacts who
        # opted out.
        try:
            from aios.core.whatsapp_guard import restore_all_orgs

            await restore_all_orgs()
        except Exception:
            logging.getLogger(__name__).exception(
                "worker: WhatsApp guard state not restored — opt-outs and "
                "cooldowns are unknown in this process"
            )

        # Runtime opt-outs recorded by another replica are only in the DB. A
        # full rehydrate every 5 minutes closes that window; it is cheap enough
        # at current contact counts.
        # shortcut: full rehydrate, switch to an updated_at delta if the
        # whatsapp_contacts table grows past ~100k rows.
        async def _guard_resync():
            while True:
                await asyncio.sleep(300)
                try:
                    from aios.core.whatsapp_guard import restore_all_orgs

                    await restore_all_orgs()
                except Exception:
                    logging.getLogger(__name__).debug(
                        "worker: WhatsApp guard resync failed", exc_info=True
                    )

        asyncio.create_task(_guard_resync())
        asyncio.create_task(_runtime_knob_watcher())

    @staticmethod
    async def on_shutdown(ctx):
        from aios.tasks.queue import close_pool
        try:
            await close_pool()
        except Exception:
            pass


def run():
    """Alias for console scripts generated before the entry point moved to main.

    The old metadata pointed here at an ``async def``; setuptools called it
    without awaiting, so the worker exited immediately.
    """
    main()


def main():
    """CLI entry point — uses arq's built-in worker loop."""
    from arq.cli import run_worker
    run_worker(WorkerSettings)


if __name__ == "__main__":
    main()
