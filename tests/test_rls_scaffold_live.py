"""Live check for the optional RLS scaffold on a real Postgres.

DSN from AIOS_SUPABASE_DATABASE_URL or AIOS_TEST_PG_DSN (CI test job provides the latter).
Skipped when no DSN is set.
"""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "h5i6j7k8l9m0_rls_scaffold_optional.py"
)


def _dsn():
    for var in ("AIOS_SUPABASE_DATABASE_URL", "AIOS_TEST_PG_DSN"):
        v = os.environ.get(var)
        if v:
            scheme, _, rest = v.partition("://")
            if scheme == "postgresql+asyncpg":
                scheme = "postgresql+psycopg"
            return f"{scheme}://{rest}"
    pytest.skip("no DSN set (AIOS_SUPABASE_DATABASE_URL or AIOS_TEST_PG_DSN)")


def _load_migration():
    spec = importlib.util.spec_from_file_location("rls_scaffold_migration_live", MIGRATION_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_rls_scaffold_policies_exist(monkeypatch):
    monkeypatch.setenv("AIOS_APPLY_RLS_SCAFFOLD", "1")
    dsn = _dsn()
    engine = sa.create_engine(dsn)
    try:
        with engine.connect() as conn:
            exists = conn.execute(sa.text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name='users')"
            )).scalar()
            if not exists:
                conn.execute(sa.text(
                    "CREATE TABLE public.users (id text PRIMARY KEY, org_id text NOT NULL)"
                ))
                conn.commit()
            migration = _load_migration()
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                migration.upgrade()
            n = conn.execute(sa.text(
                "SELECT count(*) FROM pg_policies WHERE policyname = 'users_org_isolation'"
            )).scalar()
            assert n > 0
            n = conn.execute(sa.text(
                "SELECT count(*) FROM pg_class "
                "WHERE relname = 'users' AND relrowsecurity"
            )).scalar()
            assert n > 0
    finally:
        engine.dispose()
