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

# Distinct exit code for "sibling container still migrating" vs a real
# migration failure: the entrypoint retries rc=75 a few times instead of
# falling through to its failure paths (heads/stamp dance) and exit-looping.
LOCK_TIMEOUT_RC = 75

# Bound the alembic subprocess itself. An unbounded hang holds the xact
# advisory lock (parent txn) until the deploy healthcheck kills the
# container — the orphan-holder factory this module exists to prevent.
MIGRATION_TIMEOUT_S = float(os.getenv("AIOS_MIGRATION_TIMEOUT_S", "600"))

_HOLDER_SQL = """
SELECT p.pid, p.backend_start, p.state, p.application_name, left(p.query, 60) AS q
FROM pg_locks l JOIN pg_stat_activity p ON p.pid = l.pid
WHERE l.locktype = 'advisory' AND l.classid = :hi AND l.objid = :lo
"""


class LockTimeoutError(TimeoutError):
    """Lock still held at deadline. Subclasses TimeoutError (callers/tests
    that catch the generic builtin keep working); main() maps it to
    LOCK_TIMEOUT_RC."""


async def _lock_holder_info(conn) -> str:
    """Best-effort identification of who holds LOCK_KEY, for the error text."""
    try:
        rows = (
            await conn.execute(
                text(_HOLDER_SQL),
                {"hi": LOCK_KEY >> 32, "lo": LOCK_KEY & 0xFFFFFFFF},
            )
        ).mappings().all()
    except Exception:
        return ""
    parts = [
        f"pid={r['pid']} since={r['backend_start']} state={r['state']} "
        f"app={r['application_name']!r} query={r['q']!r}"
        for r in rows
    ]
    return "; ".join(parts)


def _run_alembic(argv: list[str]) -> int:
    try:
        return subprocess.run(
            ["alembic", *argv], timeout=MIGRATION_TIMEOUT_S
        ).returncode
    except subprocess.TimeoutExpired as e:
        raise TimeoutError(
            f"alembic {' '.join(argv)} exceeded {MIGRATION_TIMEOUT_S:.0f}s "
            "timeout; subprocess killed, advisory lock released on exit"
        ) from e


async def _acquire_lock(conn, deadline_s: float = LOCK_WAIT_DEADLINE_S, poll_s: float = _LOCK_POLL_S) -> None:
    """Poll pg_try_advisory_xact_lock until acquired or deadline passes."""
    waited = 0.0
    while True:
        got = (await conn.execute(text(LOCK_SQL), {"key": LOCK_KEY})).scalar()
        if got:
            return
        if waited >= deadline_s:
            holder = await _lock_holder_info(conn)
            raise LockTimeoutError(
                f"migration advisory lock still held after {deadline_s:.0f}s — "
                "likely an orphaned backend from a killed deploy container "
                "(pg_terminate_backend the idle holder). "
                f"Holder: {holder or 'unknown (holder query failed)'}"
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
                return _run_alembic(argv)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    url = settings.database_url
    if not uses_advisory_lock(url):
        os.execvp("alembic", ["alembic", *argv])
    try:
        rc = asyncio.run(_run_locked(url, argv))
    except LockTimeoutError:
        raise SystemExit(LOCK_TIMEOUT_RC)
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
