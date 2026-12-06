"""OCP shared-task work loop — claim once, review on success, block on escalation."""

import uuid

import pytest
from sqlalchemy import select

from aios.core.shared_task_work import resolve_agent, run_shared_task
from aios.db.models import Agent, Conversation, Message, Organization
from aios.governance.ocp import AuthorityGrant, SharedTask
from aios.tasks.jobs import FUNCTIONS, run_shared_task_job


async def _seed(db, *, owner_type="agent", grant=True):
    slug = f"work-{uuid.uuid4().hex[:10]}"
    org = Organization(name=slug, slug=slug, is_active=True)
    db.add(org)
    await db.flush()
    agent = Agent(org_id=org.id, name="sales-sdr", status="active",
                  governance_config={"autonomous": True})
    db.add(agent)
    await db.flush()
    if grant:
        db.add(AuthorityGrant(
            org_id=org.id, subject_type="agent", subject_id=agent.id,
            role="employee", actions=["task:transition"],
        ))
    task = SharedTask(
        org_id=org.id, title="Qualify lead", status="ready",
        owner_type=owner_type, owner_id=agent.id if owner_type == "agent" else None,
        objective="Qualify the inbound lead", expected_deliverable="qualification note",
    )
    db.add(task)
    await db.commit()
    return org, agent, task


@pytest.mark.asyncio
async def test_ready_task_runs_and_goes_to_review(test_session, monkeypatch):
    org, agent, task = await _seed(test_session)
    seen = []

    async def _run(db, agent_obj, conv_id, instruction, attribution=None):
        seen.append((agent_obj.id, conv_id, instruction))
        return "Qualified: fit, budget ok."

    monkeypatch.setattr("aios.core.shared_task_work._run_agent", _run)

    res = await run_shared_task(test_session, task.id)
    assert res == {"ok": True, "status": "review", "task_id": task.id}
    await test_session.refresh(task)
    assert task.status == "review"
    assert "ocp_last_run" in (task.inputs or {})
    assert [h["to"] for h in task.audit_history] == ["in_progress", "review"]
    assert seen and "Qualify lead" in seen[0][2]

    conv = (await test_session.execute(
        select(Conversation).where(Conversation.external_id == f"task:{task.id}")
    )).scalars().first()
    assert conv and conv.agent_id == agent.id
    msgs = (await test_session.execute(
        select(Message).where(Message.conversation_id == conv.id)
    )).scalars().all()
    assert len(msgs) == 2

    # Retry / duplicate dispatch must not run the agent again.
    again = await run_shared_task(test_session, task.id)
    assert again["skipped"] == "status:review"
    assert len(seen) == 1


@pytest.mark.asyncio
async def test_no_agent_blocks_notifies_owner(test_session, monkeypatch):
    org, agent, task = await _seed(test_session, owner_type="human")
    sent = []

    async def _deliver(org_id, text, urgency="info", requires_ack=False, team_id=""):
        sent.append((org_id, urgency, text))

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _deliver)
    assert await resolve_agent(test_session, task) is None

    res = await run_shared_task(test_session, task.id)
    assert res["blocked"] == "no_agent"
    assert sent and sent[0][1] == "blocker"
    await test_session.refresh(task)
    assert task.status == "ready"  # never claimed — human keeps it


@pytest.mark.asyncio
async def test_no_grant_blocks_notifies_owner(test_session, monkeypatch):
    org, agent, task = await _seed(test_session, grant=False)
    sent = []

    async def _deliver(org_id, text, urgency="info", requires_ack=False, team_id=""):
        sent.append((org_id, urgency, text))

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _deliver)

    res = await run_shared_task(test_session, task.id)
    assert res["blocked"] == "no_grant"
    assert sent
    await test_session.refresh(task)
    assert task.status == "ready"


@pytest.mark.asyncio
async def test_hitl_output_blocks_for_coordinator(test_session, monkeypatch):
    org, agent, task = await _seed(test_session)
    monkeypatch.setattr("aios.core.shared_task_work._run_agent",
                        lambda *a, **k: _hitl())
    sent = []

    async def _deliver(org_id, text, urgency="info", requires_ack=False, team_id=""):
        sent.append((org_id, urgency, text))

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", _deliver)

    res = await run_shared_task(test_session, task.id)
    assert res["status"] == "blocked"
    await test_session.refresh(task)
    assert task.status == "blocked"
    assert sent


async def _hitl():
    return "⏸️ [HITL] need approval to send the email"


async def test_run_endpoint_queues_agent_task(auth_client, test_db_session, test_org, monkeypatch):
    task = SharedTask(
        org_id=test_org.id, title="T", status="ready",
        owner_type="agent", owner_id="a1",
    )
    test_db_session.add(task)
    await test_db_session.commit()

    queued = []

    async def _enqueue(name, payload, **kwargs):
        queued.append((name, payload))

    monkeypatch.setattr("aios.tasks.queue.enqueue_task", _enqueue)

    resp = await auth_client.post(f"/api/ocp/tasks/{task.id}/run")
    assert resp.status_code == 200, resp.text
    assert queued == [(
        "aios.tasks.jobs.run_shared_task_job",
        {"task_id": task.id, "org_id": test_org.id},
    )]

    task.owner_type = "human"
    await test_db_session.commit()
    resp = await auth_client.post(f"/api/ocp/tasks/{task.id}/run")
    assert resp.status_code == 400


def test_job_registered():
    from aios.tasks.worker import WorkerSettings, _registry

    names = {getattr(f, "name", f.__name__) for f in WorkerSettings.functions}
    assert "aios.tasks.jobs.run_shared_task_job" in names
    assert run_shared_task_job in FUNCTIONS


@pytest.mark.asyncio
async def test_run_attributes_cost_to_mission_task(test_session, monkeypatch):
    org, agent, task = await _seed(test_session)
    seen = {}

    async def _run(db, agent_obj, conv_id, instruction, attribution=None):
        seen.update(attribution or {})
        return "Qualified: fit, budget ok."

    monkeypatch.setattr("aios.core.shared_task_work._run_agent", _run)

    await run_shared_task(test_session, task.id)

    assert seen == {"mission_id": task.mission_id, "task_id": task.id}
