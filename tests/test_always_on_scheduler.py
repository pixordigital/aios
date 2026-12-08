"""Always-on scheduled execution surface (cron_scheduler + worker cron)."""

def test_cron_tick_job_scheduled_on_worker():
    from aios.tasks.worker import WorkerSettings
    coros = [c.coroutine for c in WorkerSettings.cron_jobs]
    names = {getattr(c, "__name__", "") for c in coros}
    assert "cron_tick_job" in names


def test_cron_scheduler_run_once_is_the_always_on_entrypoint():
    from aios.core.cron_scheduler import run_once
    assert callable(run_once)


def test_fixed_daily_tick_steps_exist():
    import aios.core.cron_scheduler as cs
    for fn in ("_backup_tick", "_proactive_alerts_tick", "_crm_mql_stale_tick", "_expire_pending_tick", "_escalation_digest_tick"):
        assert callable(getattr(cs, fn, None)), fn
