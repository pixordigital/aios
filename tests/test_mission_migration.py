"""Mission domain migration: upgrade, legacy business-run backfill, downgrade."""

import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

PATH = (
    Path(__file__).resolve().parent.parent
    / "alembic"
    / "versions"
    / "k8l9m0n1o2p3_mission_domain.py"
)


def _migration():
    spec = importlib.util.spec_from_file_location("mission_domain_migration", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _legacy_schema(conn):
    conn.execute(sa.text("CREATE TABLE organizations (id VARCHAR(36) PRIMARY KEY)"))
    conn.execute(sa.text("CREATE TABLE org_goals (id VARCHAR(36) PRIMARY KEY)"))
    conn.execute(sa.text("CREATE TABLE departments (id VARCHAR(36) PRIMARY KEY)"))
    conn.execute(sa.text(
        "CREATE TABLE shared_tasks ("
        "id VARCHAR(36) PRIMARY KEY, org_id VARCHAR(36), title VARCHAR(255), "
        "objective TEXT, status VARCHAR(20), owner_type VARCHAR(10), "
        "owner_id VARCHAR(36), inputs JSON, created_at DATETIME, updated_at DATETIME)"
    ))
    conn.execute(sa.text("INSERT INTO organizations (id) VALUES ('org-1')"))
    run = {
        "spec": {
            "org_slug": "test-org",
            "title": "Legacy run",
            "steps": [
                {
                    "kind": "agent",
                    "name": "Draft",
                    "agent": "sales-sdr",
                    "expected_deliverable": "draft",
                }
            ],
        },
        "plan_hash": "a" * 64,
        "step_states": [{"index": 0, "status": "done"}],
    }
    conn.execute(
        sa.text(
            "INSERT INTO shared_tasks "
            "(id, org_id, title, objective, status, inputs, created_at, updated_at) "
            "VALUES ('task-1', 'org-1', 'Legacy run', 'objective', 'in_progress', "
            ":inputs, '2026-01-01', '2026-01-02')"
        ),
        {"inputs": json.dumps({"business_run": run})},
    )
    conn.commit()


def test_mission_migration_upgrade_backfills_and_downgrades():
    migration = _migration()
    engine = sa.create_engine("sqlite://")
    with engine.connect() as conn:
        _legacy_schema(conn)

        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
        conn.commit()

        tables = {
            row[0]
            for row in conn.execute(
                sa.text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert {"missions", "mission_tasks", "mission_events"} <= tables
        columns = {row[1] for row in conn.execute(sa.text("PRAGMA table_info(shared_tasks)"))}
        assert "mission_id" in columns

        mission = conn.execute(sa.text(
            "SELECT id, state, origin, plan_hash FROM missions"
        )).one()
        assert mission.state == "executing"
        assert mission.origin == "business_run"
        assert mission.plan_hash == "a" * 64
        linked = conn.execute(sa.text(
            "SELECT mission_id FROM shared_tasks WHERE id='task-1'"
        )).scalar_one()
        assert linked == mission.id
        assert conn.execute(sa.text("SELECT count(*) FROM mission_tasks")).scalar_one() == 1
        assert conn.execute(sa.text("SELECT count(*) FROM mission_events")).scalar_one() == 1

        with Operations.context(MigrationContext.configure(conn)):
            migration.downgrade()
        conn.commit()

        tables = {
            row[0]
            for row in conn.execute(
                sa.text("SELECT name FROM sqlite_master WHERE type='table'")
            )
        }
        assert not ({"missions", "mission_tasks", "mission_events"} & tables)
        columns = {row[1] for row in conn.execute(sa.text("PRAGMA table_info(shared_tasks)"))}
        assert "mission_id" not in columns
