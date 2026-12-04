"""mission domain: missions, mission_tasks, mission_events, shared_tasks.mission_id

Revision ID: k8l9m0n1o2p3
Revises: j7k8l9m0n1o2
Create Date: 2026-12-02

Legacy business runs kept their whole state in `shared_tasks.inputs.business_run`.
This revision creates the durable mission tables, links shared tasks, and does a
best-effort backfill of those legacy run tasks. The runtime adapter also reads
the legacy JSON shape when `shared_tasks.mission_id` is null, so a deployment
that skips the backfill (or holds a row written by old code) still works.
"""

from datetime import datetime, timezone
import json
import uuid

from alembic import op
import sqlalchemy as sa


revision = "k8l9m0n1o2p3"
down_revision = "j7k8l9m0n1o2"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _inspector().has_table(name)


def _has_column(table: str, column: str) -> bool:
    if not _has_table(table):
        return False
    return any(c["name"] == column for c in _inspector().get_columns(table))


def _has_index(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return any(i["name"] == name for i in _inspector().get_indexes(table))


def _has_fk(table: str, name: str) -> bool:
    if not _has_table(table):
        return False
    return any(fk.get("name") == name for fk in _inspector().get_foreign_keys(table))


def _ts():
    return [
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    ]


def _state_from_task(status: str) -> str:
    return {
        "new": "submitted",
        "triage": "submitted",
        "ready": "approved",
        "in_progress": "executing",
        "blocked": "blocked",
        "review": "waiting",
        "completed": "completed",
        "cancelled": "cancelled",
    }.get(status or "", "submitted")


def _load_json(value):
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return {}
    return {}


def upgrade():
    if not _has_table("missions"):
        op.create_table(
            "missions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("goal_id", sa.String(36), sa.ForeignKey("org_goals.id"), nullable=True),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("objective", sa.Text, nullable=False, server_default=""),
            sa.Column("desired_outcome", sa.Text, nullable=False, server_default=""),
            sa.Column("success_criteria", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("priority", sa.Integer, nullable=False, server_default="3"),
            sa.Column("origin", sa.String(30), nullable=False, server_default="human"),
            sa.Column("trigger", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("department_id", sa.String(36), sa.ForeignKey("departments.id"), nullable=True),
            sa.Column("owner_type", sa.String(10), nullable=True),
            sa.Column("owner_id", sa.String(36), nullable=True),
            sa.Column("risk_class", sa.String(20), nullable=False, server_default="low"),
            sa.Column("budget", sa.Float, nullable=True),
            sa.Column("budget_currency", sa.String(3), nullable=False, server_default="USD"),
            sa.Column("deadline", sa.DateTime, nullable=True),
            sa.Column("state", sa.String(30), nullable=False, server_default="draft", index=True),
            sa.Column("outcome_evidence", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("plan_hash", sa.String(64), nullable=True),
            sa.Column("extra_data", sa.JSON, nullable=False, server_default="{}"),
            sa.Index("ix_mission_org_state", "org_id", "state"),
            *_ts(),
        )

    if not _has_table("mission_tasks"):
        op.create_table(
            "mission_tasks",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("mission_id", sa.String(36), sa.ForeignKey("missions.id"), nullable=False, index=True),
            sa.Column("shared_task_id", sa.String(36), sa.ForeignKey("shared_tasks.id"), nullable=True, index=True),
            sa.Column("task_key", sa.String(100), nullable=False),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("kind", sa.String(20), nullable=False, server_default="agent"),
            sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
            sa.Column("agent", sa.String(255), nullable=True),
            sa.Column("department_id", sa.String(36), sa.ForeignKey("departments.id"), nullable=True),
            sa.Column("instruction", sa.Text, nullable=False, server_default=""),
            sa.Column("expected_deliverable", sa.Text, nullable=False, server_default=""),
            sa.Column("adapter", sa.String(64), nullable=True),
            sa.Column("action", sa.String(128), nullable=True),
            sa.Column("payload", sa.JSON, nullable=False, server_default="{}"),
            sa.Column("depends_on", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("parallel_group", sa.String(64), nullable=True),
            sa.Column("required_skills", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("required_tools", sa.JSON, nullable=False, server_default="[]"),
            sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
            sa.Column("outcome_evidence", sa.JSON, nullable=False, server_default="{}"),
            sa.Index("ix_mission_task_mission_key", "mission_id", "task_key"),
            *_ts(),
        )

    if not _has_table("mission_events"):
        op.create_table(
            "mission_events",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("org_id", sa.String(36), sa.ForeignKey("organizations.id"), nullable=False, index=True),
            sa.Column("mission_id", sa.String(36), sa.ForeignKey("missions.id"), nullable=False, index=True),
            sa.Column("event_type", sa.String(80), nullable=False, server_default=""),
            sa.Column("from_state", sa.String(30), nullable=True),
            sa.Column("to_state", sa.String(30), nullable=True),
            sa.Column("actor_type", sa.String(10), nullable=True),
            sa.Column("actor_id", sa.String(36), nullable=True),
            sa.Column("reason", sa.Text, nullable=False, server_default=""),
            sa.Column("payload", sa.JSON, nullable=False, server_default="{}"),
            *_ts(),
        )

    if _has_table("shared_tasks") and not _has_column("shared_tasks", "mission_id"):
        op.add_column("shared_tasks", sa.Column("mission_id", sa.String(36), nullable=True))
    if _has_table("shared_tasks") and not _has_index("shared_tasks", "ix_shared_tasks_mission_id"):
        op.create_index("ix_shared_tasks_mission_id", "shared_tasks", ["mission_id"])
    # SQLite cannot ALTER a table to add a foreign key; the ORM still declares it.
    if (
        _has_table("shared_tasks")
        and op.get_bind().dialect.name != "sqlite"
        and not _has_fk("shared_tasks", "fk_shared_tasks_mission_id")
    ):
        op.create_foreign_key(
            "fk_shared_tasks_mission_id", "shared_tasks", "missions",
            ["mission_id"], ["id"],
        )

    _backfill_business_runs()


def _backfill_business_runs() -> None:
    """Create mission rows for legacy business-run tasks when feasible."""
    bind = op.get_bind()
    if not (_has_table("shared_tasks") and _has_table("missions") and _has_table("mission_tasks")):
        return
    meta = sa.MetaData()
    tasks = sa.Table("shared_tasks", meta, autoload_with=bind)
    missions = sa.Table("missions", meta, autoload_with=bind)
    mission_tasks = sa.Table("mission_tasks", meta, autoload_with=bind)
    mission_events = sa.Table("mission_events", meta, autoload_with=bind)

    rows = bind.execute(
        sa.select(
            tasks.c.id,
            tasks.c.org_id,
            tasks.c.title,
            tasks.c.objective,
            tasks.c.status,
            tasks.c.owner_type,
            tasks.c.owner_id,
            tasks.c.inputs,
            tasks.c.created_at,
            tasks.c.updated_at,
            tasks.c.mission_id,
        ).where(tasks.c.mission_id.is_(None))
    ).mappings().all()

    for row in rows:
        inputs = _load_json(row["inputs"])
        run = inputs.get("business_run") if isinstance(inputs, dict) else None
        if not isinstance(run, dict) or not isinstance(run.get("spec"), dict):
            continue
        spec = run["spec"]
        steps = spec.get("steps") if isinstance(spec.get("steps"), list) else []
        mission_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        state = _state_from_task(row["status"])
        success = [
            str(step.get("expected_deliverable"))
            for step in steps
            if isinstance(step, dict) and str(step.get("expected_deliverable") or "").strip()
        ]
        bind.execute(
            missions.insert().values(
                id=mission_id,
                org_id=row["org_id"],
                goal_id=spec.get("goal_id"),
                title=str(spec.get("title") or row["title"] or "")[:255],
                objective=str(row["objective"] or spec.get("title") or ""),
                desired_outcome=str(spec.get("title") or ""),
                success_criteria=success,
                priority=3,
                origin="business_run",
                trigger={"legacy_shared_task_id": str(row["id"]), "goal_id": spec.get("goal_id")},
                department_id=None,
                owner_type=row["owner_type"],
                owner_id=row["owner_id"],
                risk_class="low",
                budget=None,
                budget_currency="USD",
                deadline=None,
                state=state,
                outcome_evidence=[],
                plan_hash=run.get("plan_hash"),
                extra_data={"migrated_from_inputs": True},
                created_at=row["created_at"] or now,
                updated_at=row["updated_at"] or now,
            )
        )
        states = {
            int(s.get("index")): str(s.get("status") or "pending")
            for s in (run.get("step_states") or [])
            if isinstance(s, dict) and str(s.get("index", "")).isdigit()
        }
        previous: str | None = None
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            key = f"step-{index}"
            bind.execute(
                mission_tasks.insert().values(
                    id=str(uuid.uuid4()),
                    org_id=row["org_id"],
                    mission_id=mission_id,
                    shared_task_id=None,
                    task_key=key,
                    title=str(step.get("name") or "")[:255],
                    kind=str(step.get("kind") or "agent"),
                    status=states.get(index, "pending"),
                    agent=step.get("agent"),
                    department_id=None,
                    instruction=str(step.get("instruction") or ""),
                    expected_deliverable=str(step.get("expected_deliverable") or ""),
                    adapter=step.get("adapter"),
                    action=step.get("action"),
                    payload=_load_json(step.get("payload")),
                    depends_on=[previous] if previous else [],
                    parallel_group=None,
                    required_skills=[],
                    required_tools=[],
                    attempt=0,
                    outcome_evidence={},
                    created_at=now,
                    updated_at=now,
                )
            )
            previous = key
        bind.execute(
            mission_events.insert().values(
                id=str(uuid.uuid4()),
                org_id=row["org_id"],
                mission_id=mission_id,
                event_type="mission.migrated",
                from_state=None,
                to_state=state,
                actor_type="system",
                actor_id=None,
                reason="backfilled from shared_tasks.inputs.business_run",
                payload={"legacy_shared_task_id": str(row["id"])},
                created_at=now,
                updated_at=now,
            )
        )
        bind.execute(
            tasks.update().where(tasks.c.id == row["id"]).values(mission_id=mission_id)
        )
        # Link already dispatched child tasks that point at this run.
        for child in bind.execute(
            sa.select(tasks.c.id, tasks.c.inputs).where(tasks.c.inputs.is_not(None))
        ).mappings().all():
            child_inputs = _load_json(child["inputs"])
            if isinstance(child_inputs, dict) and str(child_inputs.get("business_run_id")) == str(row["id"]):
                bind.execute(
                    tasks.update().where(tasks.c.id == child["id"]).values(mission_id=mission_id)
                )


def downgrade():
    if _has_table("shared_tasks") and _has_index("shared_tasks", "ix_shared_tasks_mission_id"):
        op.drop_index("ix_shared_tasks_mission_id", table_name="shared_tasks")
    if (
        _has_table("shared_tasks")
        and op.get_bind().dialect.name != "sqlite"
        and _has_fk("shared_tasks", "fk_shared_tasks_mission_id")
    ):
        op.drop_constraint(
            "fk_shared_tasks_mission_id", "shared_tasks", type_="foreignkey"
        )
    if _has_table("shared_tasks") and _has_column("shared_tasks", "mission_id"):
        op.drop_column("shared_tasks", "mission_id")
    for table in ("mission_events", "mission_tasks", "missions"):
        if _has_table(table):
            op.drop_table(table)
