"""Tests for the optional Postgres RLS scaffold migration.

The migration is opt-in (AIOS_APPLY_RLS_SCAFFOLD=1) and Postgres-only.
These tests capture the emitted SQL with fakes; they do not run real Postgres.
"""

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import op

MIGRATION_PATH = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "h5i6j7k8l9m0_rls_scaffold_optional.py"
)


def load_migration():
    spec = importlib.util.spec_from_file_location(
        "rls_scaffold_migration", MIGRATION_PATH
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeDialect:
    def __init__(self, name: str):
        self.name = name


class FakeBind:
    def __init__(self, dialect_name: str = "postgresql"):
        self.dialect = FakeDialect(dialect_name)


class FakeInspector:
    def __init__(self, tables):
        self._tables = set(tables)

    def get_table_names(self):
        return list(self._tables)


class SqlRecorder:
    def __init__(self):
        self.statements = []

    def execute(self, stmt, *args, **kwargs):
        self.statements.append(str(stmt))


@pytest.fixture
def rls_env(monkeypatch):
    monkeypatch.setenv("AIOS_APPLY_RLS_SCAFFOLD", "1")


def _install_recorder(monkeypatch, tables, bind_name="postgresql"):
    migration = load_migration()
    recorder = SqlRecorder()

    monkeypatch.setattr(op, "get_bind", lambda: FakeBind(bind_name))
    monkeypatch.setattr(sa, "inspect", lambda bind: FakeInspector(tables))
    monkeypatch.setattr(op, "execute", recorder.execute)

    return migration, recorder


def test_upgrade_applies_rls_for_selected_tables(monkeypatch, rls_env):
    tables = {"users", "agents"}
    migration, recorder = _install_recorder(monkeypatch, tables)

    migration.upgrade()

    sqls = "\n".join(recorder.statements)
    for t in tables:
        assert f'ALTER TABLE "{t}" ENABLE ROW LEVEL SECURITY' in sqls
        assert f'ALTER TABLE "{t}" FORCE ROW LEVEL SECURITY' in sqls
        assert f'DROP POLICY IF EXISTS "{t}_org_isolation" ON "{t}"' in sqls
        assert f'CREATE POLICY "{t}_org_isolation" ON "{t}"' in sqls
        assert "USING (org_id::text = current_setting('app.current_org_id', true))" in sqls
        assert "WITH CHECK (org_id::text = current_setting('app.current_org_id', true))" in sqls
    # only selected tables are touched
    assert len(recorder.statements) == 4 * len(tables)


def test_upgrade_noop_when_disabled(monkeypatch):
    monkeypatch.delenv("AIOS_APPLY_RLS_SCAFFOLD", raising=False)
    migration = load_migration()
    recorder = SqlRecorder()
    monkeypatch.setattr(op, "get_bind", lambda: FakeBind("postgresql"))
    monkeypatch.setattr(sa, "inspect", lambda bind: FakeInspector({"users"}))
    monkeypatch.setattr(op, "execute", recorder.execute)

    migration.upgrade()

    assert recorder.statements == []


def test_upgrade_noop_on_sqlite(monkeypatch, rls_env):
    migration, recorder = _install_recorder(monkeypatch, {"users"}, bind_name="sqlite")

    migration.upgrade()

    assert recorder.statements == []


def test_downgrade_removes_rls_for_selected_tables(monkeypatch, rls_env):
    tables = {"users", "agents"}
    migration, recorder = _install_recorder(monkeypatch, tables)

    migration.downgrade()

    sqls = "\n".join(recorder.statements)
    for t in tables:
        assert f'DROP POLICY IF EXISTS "{t}_org_isolation" ON "{t}"' in sqls
        assert f'ALTER TABLE "{t}" NO FORCE ROW LEVEL SECURITY' in sqls
        assert f'ALTER TABLE "{t}" DISABLE ROW LEVEL SECURITY' in sqls
    assert len(recorder.statements) == 3 * len(tables)


def test_downgrade_noop_when_disabled(monkeypatch):
    monkeypatch.delenv("AIOS_APPLY_RLS_SCAFFOLD", raising=False)
    migration = load_migration()
    recorder = SqlRecorder()
    monkeypatch.setattr(op, "get_bind", lambda: FakeBind("postgresql"))
    monkeypatch.setattr(sa, "inspect", lambda bind: FakeInspector({"users"}))
    monkeypatch.setattr(op, "execute", recorder.execute)

    migration.downgrade()

    assert recorder.statements == []
