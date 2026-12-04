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

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from aios.config import settings

# Arbitrary but fixed: every container must use the same key. 0x41494F53 = "AIOS".
LOCK_KEY = 0x41494F53

LOCK_SQL = "SELECT pg_advisory_xact_lock(:key)"


def uses_advisory_lock(database_url: str) -> bool:
    return "postgresql" in database_url


async def _run_locked(url: str, argv: list[str]) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            # The open transaction pins the server backend and holds the lock
            # until the block exits, even under a transaction pooler.
            async with conn.begin():
                await conn.execute(text(LOCK_SQL), {"key": LOCK_KEY})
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
