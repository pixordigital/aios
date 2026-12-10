"""Run alembic under a Postgres advisory lock.

Both the `app` and `worker` services inherit deploy/entrypoint.sh, so both ran
`alembic upgrade head` on startup with nothing serializing them. This wrapper
takes a transaction-level advisory lock before invoking alembic, so concurrent
containers queue instead of migrating the same schema at once.

Transaction-level (`pg_advisory_xact_lock`) rather than session-level: it is
released automatically when the transaction ends, which also makes it safe
behind a transaction pooler such as Supavisor (:6543) where a session-level
lock could be acquired and released on different server backends.

SQLite has no advisory locks (and no concurrent containers), so commands run
directly, unchanged.
"""

import asyncio
import os
import subprocess
import sys
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from aios.config import settings

# Arbitrary but fixed: every container must use the same key.
# MUST differ from cron_scheduler's leader-election key (0x41494F53): that
# one is a session-level lock held on a pooled connection between ticks, and
# sharing the key made every deploy's migration wait on the cron leader
# (2026-12-10: repeated deploy hangs). 0x41494F54 = "AIOM".
LOCK_KEY = 0x41494F54

LOCK_SQL = "SELECT pg_try_advisory_xact_lock(:key)"

# Bounded wait for the lock. A blocking pg_advisory_xact_lock hangs forever
# when a previous deploy was killed mid-migration and its backend survived
# as an orphan through the socat DB bridge (aios-supabase-db-8778): every
# following deploy then timed out in healthcheck and orphaned another
# holder. Fail fast instead so the entrypoint exits cleanly (no new orphan)
# and the operator gets a actionable error. Override via env for slow boots.
LOCK_WAIT_DEADLINE_S = float(os.getenv("AIOS_MIGRATION_LOCK_TIMEOUT_S", "60"))
_LOCK_POLL_S = 2.0


async def _acquire_lock(conn, deadline_s: float = LOCK_WAIT_DEADLINE_S, poll_s: float = _LOCK_POLL_S) -> None:
    """Poll pg_try_advisory_xact_lock until acquired or deadline passes."""
    waited = 0.0
    while True:
        got = (await conn.execute(text(LOCK_SQL), {"key": LOCK_KEY})).scalar()
        if got:
            return
        if waited >= deadline_s:
            raise TimeoutError(
                f"migration advisory lock still held after {deadline_s:.0f}s — "
                "likely an orphaned backend from a killed deploy container "
                "(check pg_locks/pg_stat_activity for locktype='advisory' and "
                "pg_terminate_backend the idle holder)"
            )
        await asyncio.sleep(poll_s)
        waited += poll_s


def uses_advisory_lock(database_url: str) -> bool:
    return "postgresql" in database_url


async def _run_locked(url: str, argv: list[str]) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            # The open transaction pins the server backend and holds the lock
            # until the block exits, even under a transaction pooler.
            async with conn.begin():
                await _acquire_lock(conn)
                return subprocess.call(["alembic", *argv])
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    url = settings.database_url
    if not uses_advisory_lock(url):
        os.execvp("alembic", ["alembic", *argv])
    raise SystemExit(asyncio.run(_run_locked(url, argv)))


if __name__ == "__main__":
    main()
