from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event, inspect, text

from aios.config import settings

import logging

logger = logging.getLogger(__name__)


def _is_postgres() -> bool:
    return "postgresql" in settings.database_url


def _is_sqlite() -> bool:
    return "sqlite" in settings.database_url


# postgres gets a real pool; sqlite doesn't accept pool_size/max_overflow kwargs,
# so only pass them for postgres. pool_recycle bounds how long any session
# state (advisory locks, prepared statements) can survive on one backend.
_pool_kwargs = (
    {
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_recycle": 1800,
    }
    if _is_postgres()
    else {}
)
# statement_timeout caps server-side. Without it a runaway query (pg_sleep, a
# cartesian join, a missing index on a growing table) holds a pooled connection
# indefinitely; an application-side timeout only cancels the client, it does not
# release the backend. 15s is well above any legitimate query here.
_connect_kwargs = (
    {"server_settings": {"search_path": "aios, public, extensions", "statement_timeout": "15s"}}
    if _is_postgres()
    else {}
)
# Supavisor transaction pooling (:6543) rejects asyncpg's prepared statements.
if _is_postgres() and ":6543" in settings.database_url:
    _connect_kwargs["statement_cache_size"] = 0
engine = create_async_engine(
    settings.database_url,
    echo=settings.debug,
    pool_pre_ping=True,
    connect_args=_connect_kwargs,
    **_pool_kwargs,
)

def _release_session_locks(dbapi_conn, *_args) -> None:
    """pg_advisory_unlock_all() on a DBAPI connection returning to the pool.

    Session-level advisory locks survive COMMIT and pool return (only an
    explicit unlock or session end releases them). The cron leader lock
    (cron_scheduler) leaked this way whenever its unlock failed or the
    process was killed mid-tick: an idle pooled backend kept the lock,
    silently disabling cron election in that process and leaving an orphan
    holder for the next deploy to terminate (3x on 2026-12-10). Releasing on
    every pool reset makes the leak impossible regardless of caller path.
    """
    try:
        cur = dbapi_conn.cursor()
        try:
            cur.execute("SELECT pg_advisory_unlock_all()")
        finally:
            cur.close()
    except Exception:
        pass  # rollback already ran; never break the return path


if _is_postgres():

    @event.listens_for(engine.sync_engine, "begin")
    def _set_search_path(conn):
        conn.exec_driver_sql("SET LOCAL search_path TO aios, public, extensions")

    event.listens_for(engine.sync_engine.pool, "reset")(_release_session_locks)


class Base(DeclarativeBase):
    pass


async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


def _has_alembic_version(sync_conn) -> bool:
    """A version table means alembic owns this schema."""
    insp = inspect(sync_conn)
    if sync_conn.dialect.name == "sqlite":
        return insp.has_table("alembic_version")
    return insp.has_table("alembic_version_aios", schema="aios")


async def check_connection_budget(log: bool = True) -> dict[str, int | None]:
    """Per-process pool budget vs the server's max_connections.

    `pool_size + max_overflow` is the most one process can open. With N app
    workers plus worker replicas the server sees N x budget; past
    max_connections the extra processes fail to connect under load, which
    looks like random timeouts rather than a configuration error.
    """
    budget = settings.db_pool_size + settings.db_max_overflow
    info: dict[str, int | None] = {"per_process": budget, "server_max": None}
    if not _is_postgres():
        return info
    try:
        async with engine.connect() as conn:
            info["server_max"] = int(
                (await conn.execute(text("SHOW max_connections"))).scalar_one()
            )
    except Exception:
        logger.debug("could not read max_connections", exc_info=True)
        return info
    cap = info["server_max"]
    if not log or not cap:
        return info
    if budget > cap:
        logger.error(
            "DB pool budget %d (pool %d + overflow %d) exceeds server "
            "max_connections %d: each extra process past the first will fail "
            "to connect under load",
            budget,
            settings.db_pool_size,
            settings.db_max_overflow,
            cap,
        )
    elif budget * 2 > cap:
        logger.warning(
            "DB pool budget %d per process leaves room for fewer than two "
            "processes under max_connections %d",
            budget,
            cap,
        )
    return info


async def init_db():
    async with engine.begin() as conn:
        from aios.db import models  # noqa: F401
        # Ensure schema exists if using PostgreSQL with a specific schema
        if _is_postgres():
            await conn.execute(text("CREATE SCHEMA IF NOT EXISTS aios"))
        # create_all only bootstraps an UNMANAGED database (dev, fresh SQLite).
        # It never ALTERs, so on a migrated database it can only hide drift by
        # creating objects the migrations did not -- that is how column drift
        # shipped (alembic/versions/a0deb8aa39f7).
        if not await conn.run_sync(_has_alembic_version):
            await conn.run_sync(Base.metadata.create_all)
