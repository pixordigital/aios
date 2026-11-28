"""Curated second brain: internal documents, scope, dedupe, retrieval."""
from types import SimpleNamespace

import pytest

from aios.core import second_brain
from aios.db.backend import db_session
from aios.db.models import Agent, AgentKnowledge


class _FakeAgentDB:
    def __init__(self, knowledge=None, reflections=None, learnings=None):
        self.knowledge = knowledge or []
        self.reflections = reflections or []
        self.learnings = learnings or []

    async def search_knowledge(self, *, org_id, agent_id="", q="", knowledge_type="", limit=20):
        rows = list(self.knowledge)
        if knowledge_type:
            rows = [r for r in rows if r.knowledge_type == knowledge_type]
        if agent_id:
            rows = [r for r in rows if r.agent_id == agent_id]
        return rows[:limit]

    async def list_reflections(self, *, org_id, agent_id="", limit=20):
        return self.reflections[:limit]

    async def list_learnings(self, *, org_id, agent_id="", limit=20):
        return self.learnings[:limit]


def _doc(*, key, value, scope, org="org-1", agent="a1", target=None, allowed=None, title="T", version="1", owner="ops", source="internal_doc", chash=None):
    chash = chash or second_brain.curated_content_hash(value)
    return SimpleNamespace(
        id=key,
        key=key,
        value=value,
        source=source,
        knowledge_type="internal_document",
        org_id=org,
        agent_id=agent,
        extra_data={
            "kind": "internal_document",
            "scope": scope,
            "target_agent_id": target,
            "owner": owner,
            "version": version,
            "source": source,
            "content_hash": chash,
            "allowed_agents": allowed or [],
            "title": title,
        },
    )


@pytest.mark.asyncio
async def test_org_scope_read_by_any_agent(monkeypatch):
    doc = _doc(key="k1", value="Playbook A", scope="org", target=None, title="Playbook")
    fake = _FakeAgentDB(knowledge=[doc])
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("agent-x", "org-1", "q", top_k=3)
    assert out
    msg = out[0]["content"]
    assert "Documento interno: Playbook v1 (ops; internal_doc): Playbook A" in msg


@pytest.mark.asyncio
async def test_agent_scope_read_only_by_target_agent(monkeypatch):
    doc = _doc(key="k2", value="Segredo", scope="agent", target="a1", title="Secret")
    fake = _FakeAgentDB(knowledge=[doc])
    monkeypatch.setattr(second_brain, "agent_db", fake)
    ok = await second_brain.get_second_brain_injections("a1", "org-1", "q")
    denied = await second_brain.get_second_brain_injections("a2", "org-1", "q")
    assert "Segredo" in ok[0]["content"]
    assert denied == []


@pytest.mark.asyncio
async def test_agent_specific_priority_over_org(monkeypatch):
    org_doc = _doc(key="k-org", value="Org rule", scope="org", target=None, title="Org")
    agent_doc = _doc(key="k-agent", value="Agent rule", scope="agent", target="a1", title="Agent")
    fake = _FakeAgentDB(knowledge=[org_doc, agent_doc])
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("a1", "org-1", "q", top_k=2)
    msg = out[0]["content"]
    assert msg.index("Agent rule") < msg.index("Org rule")


@pytest.mark.asyncio
async def test_agent_specific_priority_when_org_same_hash(monkeypatch):
    chash = second_brain.curated_content_hash("same")
    org_doc = _doc(key="k-org", value="same", scope="org", target=None, chash=chash, title="Org")
    agent_doc = _doc(key="k-agent", value="same", scope="agent", target="a1", chash=chash, title="Agent")
    fake = _FakeAgentDB(knowledge=[org_doc, agent_doc])
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("a1", "org-1", "q", top_k=2)
    msg = out[0]["content"]
    assert "Documento interno: Agent v1" in msg
    assert msg.count("Documento interno:") == 1


@pytest.mark.asyncio
async def test_dedupe_by_content_hash(monkeypatch):
    chash = second_brain.curated_content_hash("same")
    d1 = _doc(key="k1", value="same", scope="org", target=None, chash=chash, title="A")
    d2 = _doc(key="k2", value="same", scope="org", target=None, chash=chash, title="B")
    fake = _FakeAgentDB(knowledge=[d1, d2])
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("a1", "org-1", "q", top_k=5)
    msg = out[0]["content"]
    assert msg.count("Documento interno:") == 1


@pytest.mark.asyncio
async def test_upsert_dedupes_same_hash(test_db_session, test_org, test_user):
    agent = Agent(org_id=test_org.id, name="Anchor", agent_type="custom", status="active")
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)

    row, updated = await second_brain.upsert_curated_document(
        org_id=test_org.id,
        title="Doc",
        content="Conteudo X",
        scope="org",
        target_agent_id=None,
        owner="ops",
        version="1",
        source="internal_doc",
        curator_id=test_user.id,
        created_by_role="admin",
        allowed_agents=["a1"],
    )
    assert updated is False
    row2, updated2 = await second_brain.upsert_curated_document(
        org_id=test_org.id,
        title="Doc Renamed",
        content="Conteudo X",
        scope="org",
        target_agent_id=None,
        owner="ops2",
        version="2",
        source="internal_doc",
        curator_id=test_user.id,
        created_by_role="admin",
        allowed_agents=None,  # preserve
    )
    assert updated2 is True
    assert row2.id == row.id
    async with db_session() as db:
        rows = (await db.execute(AgentKnowledge.__table__.select().where(AgentKnowledge.org_id == test_org.id))).all()
        curated = [r for r in rows if r.knowledge_type == "internal_document"]
        agent_ids = {a.id for a in (await db.execute(Agent.__table__.select().where(Agent.org_id == test_org.id))).all()}
    assert len(curated) == 1
    assert curated[0].extra_data["owner"] == "ops2"
    assert curated[0].extra_data["version"] == "2"
    assert curated[0].extra_data["allowed_agents"] == ["a1"]
    assert curated[0].agent_id in agent_ids
    assert curated[0].agent_id != test_user.id
    assert curated[0].extra_data["curator_id"] == test_user.id

    row3, updated3 = await second_brain.upsert_curated_document(
        org_id=test_org.id, title="Doc Renamed", content="Conteudo X", scope="org", target_agent_id=None,
        owner="ops2", version="3", source="internal_doc", curator_id=test_user.id, created_by_role="admin",
        allowed_agents=[],  # explicit open
    )
    assert updated3 is True and row3.id == row.id
    async with db_session() as db:
        row_db = await db.get(AgentKnowledge, row.id)
    assert (row_db.extra_data or {}).get("allowed_agents") == []


@pytest.mark.asyncio
async def test_delete_removes_only_internal_doc(test_db_session, test_org, test_user):
    agent = Agent(org_id=test_org.id, name="Anchor", agent_type="custom", status="active")
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)

    row, _ = await second_brain.upsert_curated_document(
        org_id=test_org.id, title="D", content="X", scope="org", target_agent_id=None,
        owner="o", version="1", source="internal_doc", curator_id=test_user.id,
        created_by_role="admin", allowed_agents=[],
    )
    other = AgentKnowledge(
        agent_id=agent.id, org_id=test_org.id, knowledge_type="decision", key="d1", value="keep", source="test"
    )
    async with db_session() as db:
        db.add(other)
        await db.commit()
        await db.refresh(other)
        other_id = other.id

    assert await second_brain.delete_curated_document(org_id=test_org.id, doc_id=row.id) is True
    assert await second_brain.delete_curated_document(org_id=test_org.id, doc_id=other_id) is False
    async with db_session() as db:
        assert await db.get(AgentKnowledge, row.id) is None
        kept = await db.get(AgentKnowledge, other_id)
        assert kept is not None and kept.knowledge_type == "decision"


@pytest.mark.asyncio
async def test_org_scope_requires_real_agent_anchor(test_db_session, test_org, test_user):
    with pytest.raises(ValueError, match="no agents"):
        await second_brain.upsert_curated_document(
            org_id=test_org.id, title="Nope", content="X", scope="org", target_agent_id=None,
            owner="o", version="1", source="internal_doc", curator_id=test_user.id,
            created_by_role="admin", allowed_agents=[],
        )
    async with db_session() as db:
        rows = (await db.execute(AgentKnowledge.__table__.select().where(AgentKnowledge.org_id == test_org.id))).all()
    assert all(r.knowledge_type != "internal_document" for r in rows)


@pytest.mark.asyncio
async def test_agent_scope_validates_target_agent_in_org(test_db_session, test_org, test_user, second_org):
    foreign = Agent(org_id=second_org.id, name="Foreign", agent_type="custom", status="active")
    test_db_session.add(foreign)
    await test_db_session.commit()
    await test_db_session.refresh(foreign)
    with pytest.raises(ValueError, match="not found in org"):
        await second_brain.upsert_curated_document(
            org_id=test_org.id, title="Nope", content="X", scope="agent", target_agent_id=foreign.id,
            owner="o", version="1", source="internal_doc", curator_id=test_user.id,
            created_by_role="admin", allowed_agents=[],
        )