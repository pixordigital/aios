"""Test configuration and fixtures."""

import logging
import os
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from aios.config import settings

logger = logging.getLogger(__name__)


# Shared file-backed SQLite for tests. Set BEFORE importing engine/main: those
# modules build their engine/limiter from settings at import time, and .env points
# at docker-network services (supabase-db, redis) unreachable in CI/sandbox.
# File (not :memory:) so the global engine used by dashboard db_session() paths
# and the per-test session see the same data.
# One sqlite file per xdist worker: _fresh_db deletes the file before each
# test, so sharing one path makes workers delete each other's tables.
TEST_WORKER = os.getenv("PYTEST_XDIST_WORKER", "main")
TEST_DB_PATH = os.getenv("AIOS_TEST_DB_PATH") or os.path.join(
    os.path.dirname(__file__), f"test.db.{TEST_WORKER}"
)
TEST_DATABASE_URL = f"sqlite+aiosqlite:///{TEST_DB_PATH}"
settings.jwt_secret = "test-secret"
settings.debug = True
settings.https_only = True
settings.database_url = TEST_DATABASE_URL
settings.redis_url = ""
settings.storage_backend = "local"
settings.admin_master_key = "test-admin-key"
settings.registration_enabled = True
settings.internal_mode = False  # SaaS gates enforced in tests; prod .env enables internal tool mode

from aios.db.engine import Base, async_session, get_db, engine
from aios.db.models import Organization, User
from aios.main import app


@pytest.fixture(autouse=True)
def _restore_direct_module_patches():
    """Undo patches that tests assign onto modules instead of monkeypatching.

    Several tests do `meetings.post_to_slack = fake` / `orch._get_runtime = ...`
    rather than monkeypatch.setattr, so the fake stayed installed for every
    later test module. The notify_human tests then ran against a
    human_slack_targets stub that ignores org_id and team_id, and failed only in
    a full-suite run -- order-dependent, invisible in isolation.
    """
    import aios.core.meetings as meetings
    import aios.core.orchestrator as orch

    targets = {
        meetings: ("post_to_slack", "human_slack_targets"),
        orch: ("_get_runtime",),
    }
    saved = {
        mod: {name: getattr(mod, name) for name in names if hasattr(mod, name)}
        for mod, names in targets.items()
    }
    yield
    for mod, values in saved.items():
        for name, value in values.items():
            setattr(mod, name, value)


@pytest_asyncio.fixture(loop_scope="function", autouse=True)
async def _fresh_db():
    # A leftover file from an aborted run, or a session leaked by an earlier
    # test, leaves SQLite locked or half-migrated: drop_all used to fail and be
    # swallowed, then create_all hit "table already exists" and later tests saw
    # "no such table". Start each test on a file nobody has open.
    await engine.dispose()
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(TEST_DB_PATH + suffix).unlink(missing_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest_asyncio.fixture(loop_scope="function")
async def test_engine():
    """Global engine — same DB as dashboard db_session() paths."""
    yield engine
    # no dispose: module-level engine owned by app


@pytest_asyncio.fixture(loop_scope="function")
async def test_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create test database session on the shared engine."""
    session = async_session()
    try:
        yield session
    finally:
        try:
            if session.in_transaction():
                await session.rollback()
        except Exception:
            logger.warning("test session rollback failed; ignoring", exc_info=True)
        try:
            await session.close()
        except Exception:
            logger.warning("test session close failed; ignoring", exc_info=True)


@pytest_asyncio.fixture(loop_scope="function")
async def test_db_session(test_session: AsyncSession) -> AsyncGenerator[AsyncSession, None]:
    """Override get_db and get_db_backend dependencies for tests."""
    from contextlib import asynccontextmanager

    import aios.db.backend as backend_mod
    from aios.db.backend import get_db_backend, registry
    from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend

    test_backend = SQLAlchemyBackend(test_session)
    registry.init(test_backend, None)

    async def _get_db():
        yield test_session

    async def _get_db_backend():
        yield test_backend

    @asynccontextmanager
    async def _test_db_session(org_id: str | None = None):
        # Share test session so commits are visible to fixtures; don't close.
        if org_id is not None and hasattr(test_backend, "_org_id"):
            test_backend._org_id = org_id  # type: ignore[attr-defined]
        yield test_backend

    orig_db_session = backend_mod.db_session
    backend_mod.db_session = _test_db_session
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_db_backend] = _get_db_backend
    # Auth overrides removed; using real authentication flow
    try:
        yield test_session
    finally:
        backend_mod.db_session = orig_db_session
        app.dependency_overrides.clear()



@pytest_asyncio.fixture(loop_scope="function")
async def test_org(test_session: AsyncSession) -> Organization:
    """Create test organization."""
    org = Organization(
        name="Test Org",
        slug="test-org",
        extra_data={"plan": "pro"}
    )
    test_session.add(org)
    await test_session.commit()
    await test_session.refresh(org)
    return org


@pytest_asyncio.fixture(loop_scope="function")
async def second_org(test_session: AsyncSession) -> Organization:
    """Create second organization for tenant-scope tests."""
    org = Organization(name="Second Org", slug="second-org", extra_data={"plan": "pro"})
    test_session.add(org)
    await test_session.commit()
    await test_session.refresh(org)
    return org


@pytest_asyncio.fixture(loop_scope="function")
async def test_user(test_session: AsyncSession, test_org: Organization) -> User:
    """Create test user."""
    from aios.api.auth import _hash_password
    user = User(
        email="test@example.com",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="admin"
    )
    test_session.add(user)
    await test_session.commit()
    await test_session.refresh(user)
    return user


@pytest.fixture
def stub_crm_adapter(monkeypatch):
    """Register a test-only crm_internal stand-in in the business registry.

    The real crm_internal adapter is retired from the registry (CRM writes
    go through crm_service); business-run tests only need an example
    business adapter that records an InteractionEvent.
    """
    import aios.core.business_execution_service as svc_mod
    from aios.core.business_execution import ExecutionResult
    from aios.core.crm_intelligence import InteractionEvent

    class _StubCrmAdapter:
        name = "crm_internal"
        approved = True

        def __init__(self, db):
            self._db = db

        def execute(self, *, action, payload, idempotency_key):
            if action == "add_activity" and self._db is not None:
                self._db.add(InteractionEvent(
                    org_id=str((payload or {}).get("org_id") or ""),
                    deal_id=(payload or {}).get("deal_id") or None,
                    channel="crm", direction="outbound", event_type="activity",
                    summary=str((payload or {}).get("summary") or "")[:1000],
                    source="aios_internal",
                    provenance={"idempotency_key": idempotency_key},
                ))
            return ExecutionResult(
                ok=True, adapter=self.name, action=action,
                idempotency_key=idempotency_key, status="ok",
                detail="activity recorded", data=dict(payload or {}),
            )

    orig = svc_mod.build_business_execution_registry

    def _builder(*args, **kwargs):
        registry = orig(*args, **kwargs)
        if registry.get("crm_internal") is None:
            registry.register(_StubCrmAdapter(kwargs.get("db")))
        return registry

    monkeypatch.setattr(svc_mod, "build_business_execution_registry", _builder)
    return _StubCrmAdapter


@pytest_asyncio.fixture(loop_scope="function")
async def auth_headers(test_user: User) -> dict[str, str]:
    """Generate auth headers for test user."""
    import jwt
    from datetime import datetime, timedelta, timezone

    token = jwt.encode(
        {
            "sub": test_user.id,
            "org": test_user.org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=60)
        },
        "test-secret",  # matches test JWT secret
        algorithm="HS256"
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(loop_scope="function")
async def async_client(test_db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create async HTTP client for testing."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest_asyncio.fixture(loop_scope="function")
async def auth_client(async_client: AsyncClient, auth_headers: dict) -> AsyncClient:
    """Async client with auth headers."""
    async_client.headers.update(auth_headers)
    return async_client


@pytest.fixture(autouse=True)
def _reset_tool_registry():
    """Ensure TOOL_REGISTRY is clean for each test."""
    from aios.tools.dynamic import TOOL_REGISTRY
    original = dict(TOOL_REGISTRY)
    yield
    TOOL_REGISTRY.clear()
    TOOL_REGISTRY.update(original)


@pytest.fixture(autouse=True)
def _stub_deploy_probe(monkeypatch):
    """Deploy now spends a real provider call; tests must never hit a paid API.

    Deliberate seam: `tests/test_deployment.py` overrides this to prove the
    failure path, and calls the real `probe_agent` with the provider patched.
    """
    import aios.core.deployment as deployment

    async def _ok(agent, timeout=None):
        return {
            "model": (agent.llm_config or {}).get("model", "test/model"),
            "latency_ms": 1,
            "reply": "OK",
        }

    monkeypatch.setattr(deployment, "probe_agent", _ok)

