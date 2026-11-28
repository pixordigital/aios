"""Org pack: one config creates agents, OCP roles and injected company context."""

import uuid

import pytest
from sqlalchemy import select

from aios.core.org_pack import OrgPackSpec, apply_org_pack
from aios.core.shared_task_work import render_instruction
from aios.db.models import Agent, AgentKnowledge, User
from aios.governance.ocp import AuthorityGrant, Department, DepartmentMember, SharedTask


async def _user(db, org_id: str) -> User:
    user = User(
        email=f"owner-{uuid.uuid4().hex[:10]}@example.test",
        hashed_password="x", org_id=org_id, role="admin",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


def _spec(org_slug: str, user_id: str) -> OrgPackSpec:
    return OrgPackSpec.model_validate({
        "org_slug": org_slug,
        "coordinator_user_id": user_id,
        "departments": [
            {"slug": "executive-secretary", "name": "Executive secretary"},
            {"slug": "commercial", "name": "Commercial"},
        ],
        "agents": [{
            "name": "sales-sdr", "department": "commercial",
            "title": "SDR", "system_prompt": "Qualify leads.",
        }],
        "documents": [
            {"scope": "org", "title": "Company rules", "content": "No external sends without approval."},
            {"scope": "agent", "agent": "sales-sdr", "title": "Lead SOP", "content": "Qualify fit and budget."},
        ],
    })


@pytest.mark.asyncio
async def test_apply_creates_org_structure_and_context(test_session, test_org):
    user = await _user(test_session, test_org.id)
    report = await apply_org_pack(test_session, _spec(test_org.slug, user.id))
    await test_session.commit()

    assert report["agents"]["created"] == ["sales-sdr"]
    assert report["documents"] == {"created": 2, "updated": 0}
    assert report["grants_created"] == 2

    agent = (await test_session.execute(
        select(Agent).where(Agent.name == "sales-sdr")
    )).scalars().one()
    assert agent.status == "active"
    assert "notify_human" in agent.tools
    assert agent.governance_config["hitl_enabled"] is True

    members = (await test_session.execute(
        select(DepartmentMember).where(DepartmentMember.org_id == test_org.id)
    )).scalars().all()
    assert len(members) == 2
    grants = (await test_session.execute(
        select(AuthorityGrant).where(AuthorityGrant.org_id == test_org.id)
    )).scalars().all()
    assert {g.role for g in grants} == {"coordinator", "employee"}
    assert test_org.extra_data["ocp"]["strict_default_deny"] is True

    docs = (await test_session.execute(
        select(AgentKnowledge).where(AgentKnowledge.org_id == test_org.id)
    )).scalars().all()
    assert len(docs) == 2


@pytest.mark.asyncio
async def test_apply_is_idempotent(test_session, test_org):
    user = await _user(test_session, test_org.id)
    spec = _spec(test_org.slug, user.id)
    first = await apply_org_pack(test_session, spec)
    await test_session.commit()
    second = await apply_org_pack(test_session, spec)
    await test_session.commit()

    assert first["agents"]["created"] == ["sales-sdr"]
    assert second["agents"]["created"] == []
    assert second["agents"]["existing"] == ["sales-sdr"]
    assert second["documents"] == {"created": 0, "updated": 2}
    assert second["grants_created"] == 0

    assert len((await test_session.execute(select(Agent))).scalars().all()) == 1
    assert len((await test_session.execute(select(Department))).scalars().all()) == 2
    assert len((await test_session.execute(select(AgentKnowledge))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_context_injected_into_task_instruction(test_session, test_org):
    user = await _user(test_session, test_org.id)
    await apply_org_pack(test_session, _spec(test_org.slug, user.id))
    agent = (await test_session.execute(select(Agent))).scalars().one()
    task = SharedTask(org_id=test_org.id, title="Qualify lead", status="ready",
                      owner_type="agent", owner_id=agent.id)
    test_session.add(task)
    await test_session.commit()

    instruction = await render_instruction(test_session, task, agent)
    assert "Company rules v1" in instruction
    assert "Lead SOP v1" in instruction
    assert "notify_human" in instruction


@pytest.mark.asyncio
async def test_dry_run_rolls_back(test_session, test_org):
    user = await _user(test_session, test_org.id)
    await apply_org_pack(test_session, _spec(test_org.slug, user.id))
    await test_session.rollback()

    assert (await test_session.execute(select(Agent))).scalars().first() is None
    assert (await test_session.execute(select(Department))).scalars().first() is None


def test_spec_rejects_agent_without_transition_action():
    with pytest.raises(ValueError, match="task:transition"):
        OrgPackSpec.model_validate({
            "org_slug": "x",
            "departments": [{"slug": "ops", "name": "Ops"}],
            "agents": [{"name": "a1", "department": "ops", "actions": ["task:read"]}],
        })
