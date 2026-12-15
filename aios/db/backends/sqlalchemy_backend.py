"""SQLAlchemy backend — wraps AsyncSession for SQLite + Supabase Postgres.

Each backend instance gets its own session from the global sessionmaker.
Safe for concurrent request handling — no shared state.
"""

import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aios.db.backend import DatabaseBackend
from aios.db.engine import async_session
from aios.db.rls import apply_rls_org_context

logger = logging.getLogger(__name__)


class SQLAlchemyBackend(DatabaseBackend):
    """Delegates all calls to a dedicated AsyncSession.

    Works with SQLite (dev) and PostgreSQL/Supabase (production).
    Each instance creates its own session — never shared across requests.
    """

    def __init__(self, session: AsyncSession | None = None, org_id: str | None = None):
        self._session: AsyncSession | None = session
        self._org_id = org_id
        self._rls_applied = False

    async def _apply_rls_if_needed(self, session: AsyncSession) -> None:
        if self._rls_applied:
            return
        applied = await apply_rls_org_context(session, org_id=self._org_id)
        # Mark attempted to avoid repeating no-op checks on every call in this
        # session lifecycle; org context is task-scoped for the request.
        self._rls_applied = True
        if applied:
            logger.debug("RLS org context applied")

    async def bind_org(self, org_id: str | None) -> bool:
        """Bind org context for RLS-enabled mode. Background jobs: pass org_id."""
        self._org_id = org_id
        self._rls_applied = False
        session = self._session or async_session()
        self._session = session
        applied = await apply_rls_org_context(session, org_id=self._org_id)
        self._rls_applied = True
        if applied:
            logger.debug("RLS org context applied")
        return applied

    async def _sess(self) -> AsyncSession:
        if self._session is None:
            self._session = async_session()
        await self._apply_rls_if_needed(self._session)
        return self._session

    async def get(self, model: type, ident: Any, *args, **kwargs) -> Any | None:
        s = await self._sess()
        return await s.get(model, ident, *args, **kwargs)

    async def execute(self, stmt) -> Any:
        s = await self._sess()
        return await s.execute(stmt)

    def add(self, obj) -> None:
        if self._session is None:
            self._session = async_session()
        self._session.add(obj)

    async def commit(self) -> None:
        s = await self._sess()
        await s.commit()
        # set_config(..., true) is transaction-local; the next statement starts
        # a new transaction, so re-apply the org context on next use.
        self._rls_applied = False

    async def rollback(self) -> None:
        s = await self._sess()
        await s.rollback()
        self._rls_applied = False

    async def delete(self, obj) -> None:
        s = await self._sess()
        await s.delete(obj)

    async def flush(self) -> None:
        s = await self._sess()
        await s.flush()

    async def refresh(self, obj) -> None:
        s = await self._sess()
        await s.refresh(obj)

    async def close(self) -> None:
        if self._session:
            close = getattr(self._session, "close", None)
            if close is not None:
                res = close()
                # support async close
                if hasattr(res, "__await__"):
                    await res
            self._session = None

    async def health(self) -> bool:
        try:
            s = await self._sess()
            await s.execute(text("SELECT 1"))
            return True
        except Exception as e:
            logger.warning("SQLAlchemy health check failed: %s", e)
            # A failed statement leaves this long-lived session in an invalid
            # transaction; without rollback every later health check fails
            # ("Can't reconnect until invalid transaction is rolled back")
            # and readiness stays down even though the DB itself is fine.
            s = self._session
            if s is None:
                return False
            try:
                await s.rollback()
                self._rls_applied = False
            except Exception:
                self._session = None
                return False
            try:
                await s.execute(text("SELECT 1"))
                return True
            except Exception:
                return False
