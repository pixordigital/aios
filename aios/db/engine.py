from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy import event, inspect, text

from aios.config import settings


def _is_postgres() -> bool:
    return "postgresql" in settings.database_url


def _is_sqlite() -> bool:
    return "sqlite" in settings.database_url


# postgres gets a real pool; sqlite doesn't accept pool_size/max_overflow kwargs,
# so only pass them for postgres.
_pool_kwargs = (
    {"pool_size": settings.db_pool_size, "max_overflow": settings.db_max_overflow}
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

if _is_postgres():

    @event.listens_for(engine.sync_engine, "begin")
    def _set_search_path(conn):
        conn.exec_driver_sql("SET LOCAL search_path TO aios, public, extensions")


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
