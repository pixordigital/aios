"""Migration hygiene tests.

Regression: two migrations created tables/columns unconditionally while
init_db() also runs SQLAlchemy create_all. `alembic upgrade head` therefore
failed on every container boot and alembic_version stayed pinned, so every
later migration was silently blocked (the entrypoint swallowed the error).
"""

import ast
from pathlib import Path

import pytest

VERSIONS = Path(__file__).resolve().parent.parent / "alembic" / "versions"

# Migrations that create tables must tolerate them already existing.
_MUST_GUARD = {
    "s4l3sg0a1s01_sales_goals.py",
    "h4b5c6d7e8f9_blacklist_tamper.py",
}


def _src(name):
    return (VERSIONS / name).read_text()


def test_versions_dir_exists():
    assert VERSIONS.is_dir()


def test_no_duplicate_revision_ids():
    import re

    revs = {}
    for p in VERSIONS.glob("*.py"):
        m = re.search(r'^revision = ["\'](.+?)["\']', p.read_text(), re.M)
        if m:
            revs.setdefault(m.group(1), []).append(p.name)
    dupes = {r: f for r, f in revs.items() if len(f) > 1}
    assert not dupes, f"duplicate revision ids: {dupes}"


def test_create_table_migrations_are_guarded():
    for name in _MUST_GUARD:
        src = _src(name)
        assert "has_table" in src, f"{name}: create_table without a has_table guard"
        assert 'sa.inspect' in src, f"{name}: needs sa.inspect to check the schema"


def test_blacklist_migration_guards_added_columns():
    src = _src("h4b5c6d7e8f9_blacklist_tamper.py")
    assert "get_columns" in src, "must check existing organizations columns before adding"
    assert "missing" in src or "present" in src


def test_usage_records_unique_migration_exists():
    p = VERSIONS / "u1q2r3s4t5u6_usage_records_unique.py"
    assert p.exists()
    src = p.read_text()
    assert "create_unique_constraint" in src
    assert "ROW_NUMBER" in src, "must dedupe existing rows before adding the constraint"


def test_model_declares_the_constraint():
    from sqlalchemy import UniqueConstraint

    from aios.db.models import UsageRecord

    names = {c.name for c in UsageRecord.__table__.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_usage_records_org_date" in names


def test_every_migration_parses():
    for p in VERSIONS.glob("*.py"):
        ast.parse(p.read_text())  # raises on syntax error


def test_messages_dedup_migration_exists():
    p = VERSIONS / "x4y5z6a7b8c9_messages_dedup.py"
    assert p.exists()
    src = p.read_text()
    assert "uq_messages_org_provider_msg" in src
    assert "create_unique_constraint" in src


def test_message_model_declares_dedup_constraint():
    from sqlalchemy import UniqueConstraint

    from aios.db.models import Message

    names = {c.name for c in Message.__table__.constraints if isinstance(c, UniqueConstraint)}
    assert "uq_messages_org_provider_msg" in names


def test_inbound_populates_provider_message_id():
    """Redeliveries duplicated Message rows because channel_message_id stayed NULL.

    The worker must derive it from provider data (Evolution msg_id, Slack ts).
    """
    from pathlib import Path

    src = Path("aios/tasks/jobs.py").read_text()
    assert 'extra.get("msg_id")' in src
    assert "channel_message_id=provider_msg_id" in src
    assert "duplicate" in src


def test_org_membership_timestamps_backfill_without_bound_sql_expression():
    import importlib.util

    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    path = VERSIONS / "e2f3a4b5c6d7_org_memberships_timestamps_not_null.py"
    spec = importlib.util.spec_from_file_location("org_membership_backfill", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = sa.create_engine("sqlite:///:memory:")
    with engine.connect() as conn:
        conn.execute(sa.text(
            "CREATE TABLE organization_memberships ("
            "id INTEGER PRIMARY KEY, created_at DATETIME, updated_at DATETIME)"
        ))
        conn.execute(sa.text("INSERT INTO organization_memberships (id) VALUES (1)"))
        conn.commit()
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        conn.commit()
        created_at, updated_at = conn.execute(sa.text(
            "SELECT created_at, updated_at FROM organization_memberships"
        )).one()
        assert created_at is not None
        assert updated_at is not None


def test_agent_packs_migration_makes_pending_actions_nullable():
    p = VERSIONS / "b2c3d4e5f6a7_agent_packs.py"
    assert p.exists()
    src = p.read_text()
    # A3: PendingAction.agent_id/conversation_id became nullable; migration must
    # upgrade existing DBs safely (SQLite batch alter, idempotent when absent/already nullable).
    assert "batch_alter_table" in src
    assert 'pending_actions' in src
    assert '"agent_id"' in src or "'agent_id'" in src
    assert '"conversation_id"' in src or "'conversation_id'" in src
    assert "nullable=True" in src
    assert "has_table" in src
    assert "nullable_updates" in src or 'get("nullable")' in src


def test_migration_lock_only_applies_to_postgres():
    """app and worker both run the entrypoint; the advisory lock must engage on
    Postgres and be skipped cleanly on SQLite, where it does not exist."""
    from aios.db.migration_lock import LOCK_SQL, uses_advisory_lock

    assert uses_advisory_lock("postgresql+asyncpg://u:p@db:5432/aios")
    assert not uses_advisory_lock("sqlite+aiosqlite:////tmp/test.db")
    assert "pg_try_advisory_xact_lock" in LOCK_SQL


@pytest.mark.asyncio
async def test_acquire_lock_retries_then_succeeds(monkeypatch):
    """Orphaned lock holders from killed deploys must not hang the wrapper
    forever: bounded try-lock loop, then a clear TimeoutError."""
    from aios.db.migration_lock import _acquire_lock

    class _Result:
        def __init__(self, v):
            self._v = v

        def scalar(self):
            return self._v

    class _Conn:
        def __init__(self, seq):
            self.seq = list(seq)
            self.calls = 0

        async def execute(self, stmt, params=None):
            self.calls += 1
            return _Result(self.seq.pop(0) if self.seq else True)

    sleeps = []

    async def _fake_sleep(s):
        sleeps.append(s)

    import aios.db.migration_lock as ml

    monkeypatch.setattr(ml.asyncio, "sleep", _fake_sleep)

    conn = _Conn([False, False, True])
    await _acquire_lock(conn, deadline_s=10, poll_s=2.0)
    assert conn.calls == 3 and sleeps == [2.0, 2.0]

    conn2 = _Conn([False] * 10)
    try:
        await _acquire_lock(conn2, deadline_s=4, poll_s=2.0)
        raise AssertionError("expected TimeoutError")
    except TimeoutError as e:
        assert "orphaned backend" in str(e)
    assert ml.LOCK_WAIT_DEADLINE_S > 0


def test_lock_timeout_has_distinct_rc_for_entrypoint_retry():
    """rc=75 distinguishes 'sibling still migrating' (retry) from a real
    migration failure (entrypoint failure paths); LockTimeoutError stays a
    TimeoutError so generic handlers keep working."""
    import aios.db.migration_lock as ml

    assert ml.LOCK_TIMEOUT_RC == 75
    assert issubclass(ml.LockTimeoutError, TimeoutError)
    src = (
        Path(__file__).resolve().parent.parent / "deploy" / "entrypoint.sh"
    ).read_text()
    assert '"75"' in src and "migration lock held by another container" in src


@pytest.mark.asyncio
async def test_lock_holder_info_formats_holder_row():
    """Timeout diagnostics name the holder pid instead of sending the
    operator hunting pg_locks by hand."""
    from aios.db.migration_lock import _lock_holder_info

    class _Result:
        def mappings(self):
            return self

        def all(self):
            return [{
                "pid": 4242, "backend_start": "2026-12-10 17:00:00+00:00",
                "state": "idle", "application_name": "", "q": "ROLLBACK;",
            }]

    class _Conn:
        async def execute(self, stmt, params=None):
            assert params["lo"] == 0x41494F54  # LOCK_KEY low word
            return _Result()

    info = await _lock_holder_info(_Conn())
    assert "pid=4242" in info and "ROLLBACK;" in info


def test_run_alembic_bounds_subprocess_hang(monkeypatch):
    """An unbounded alembic hang holds the advisory lock until the deploy
    healthcheck kills the container (orphan factory). The subprocess gets a
    timeout and a hang surfaces as TimeoutError, not a silent freeze."""
    import subprocess

    import aios.db.migration_lock as ml

    seen = {}

    def _timeout(cmd, timeout=None):
        seen["timeout"] = timeout
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(ml.subprocess, "run", _timeout)
    try:
        ml._run_alembic(["upgrade", "head"])
        raise AssertionError("expected TimeoutError")
    except TimeoutError as e:
        assert "exceeded" in str(e)
    assert seen["timeout"] == ml.MIGRATION_TIMEOUT_S > 0


def test_create_all_only_runs_on_an_unmanaged_database():
    """create_all must not run once alembic owns the schema: it cannot ALTER and
    only hides missing migrations behind an apparently complete schema."""
    import sqlalchemy as sa

    from aios.db.engine import _has_alembic_version

    engine = sa.create_engine("sqlite://")
    with engine.connect() as conn:
        assert not _has_alembic_version(conn), "fresh DB must stay unmanaged"
        conn.execute(sa.text(
            "CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
        ))
        assert _has_alembic_version(conn), "version table means alembic owns the schema"


def test_alembic_env_bounds_lock_waits():
    """DDL must fail in bounded time, not hang until the deploy healthcheck
    kills the container mid-migration (orphan-lock cascade, 2026-12-10)."""
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "alembic" / "env.py").read_text()
    assert '"lock_timeout": "30s"' in src


def test_migration_lock_key_differs_from_cron_leader_key():
    """Migration and cron-leader election shared 0x41494F53: the cron tick
    holds it as a session lock on a pooled backend (surviving pool checkin),
    so deploys hung acquiring it. Keys must differ, and the cron winner must
    explicitly unlock before returning its session to the pool."""
    from aios.db.migration_lock import LOCK_KEY

    cron_src = (Path(__file__).resolve().parent.parent / "aios" / "core" / "cron_scheduler.py").read_text()
    assert "0x41494F53" in cron_src  # cron leader key stays
    assert LOCK_KEY != 0x41494F53
    assert "pg_advisory_unlock(:k)" in cron_src
