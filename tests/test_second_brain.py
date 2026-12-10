"""Second brain: curated retrieval query-filtered; conversation memory via curated docs."""
from types import SimpleNamespace

import pytest

from aios.core import second_brain


class _FakeAgentDB:
    def __init__(self):
        self.reflections = [
            SimpleNamespace(key_insight="fix auth first", what_went_well="")
        ]
        self.learnings = [SimpleNamespace(outcome="worked", action_taken="x", success=True)]
        self.decisions = [SimpleNamespace(knowledge_type="decision", value="ship Friday", extra_data={})]
        self.knowledge = []
        self.puts = []
        self.learnings_written = []
        self.qs = []

    async def search_knowledge(self, *, org_id, agent_id="", q="", knowledge_type="", limit=20):
        self.qs.append(q)
        if knowledge_type == "internal_document":
            return self.knowledge
        if knowledge_type == "decision":
            return self.decisions
        return []

    async def list_reflections(self, *, org_id, agent_id="", limit=20):
        return self.reflections

    async def list_learnings(self, *, org_id, agent_id="", limit=20):
        return self.learnings

    async def put_knowledge(self, **kw):
        self.puts.append(kw)

    async def record_learning(self, **kw):
        self.learnings_written.append(kw)


@pytest.mark.asyncio
async def test_retrieval_filters_by_query(monkeypatch):
    fake = _FakeAgentDB()
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("a1", "org-1", "auth")
    assert fake.qs == ["auth"]
    assert out == []


@pytest.mark.asyncio
async def test_retrieval_curated_only_ignores_reflections_decisions_learnings(monkeypatch):
    fake = _FakeAgentDB()
    monkeypatch.setattr(second_brain, "agent_db", fake)
    out = await second_brain.get_second_brain_injections("a1", "org-1", "auth")
    assert out == []
    assert fake.knowledge == []


@pytest.mark.asyncio
async def test_retrieval_returns_empty_without_org_or_curated_docs(monkeypatch):
    fake = _FakeAgentDB()
    monkeypatch.setattr(second_brain, "agent_db", fake)
    assert await second_brain.get_second_brain_injections("a1", "", "q") == []
    assert await second_brain.get_second_brain_injections("a1", "org-1", "q") == []


class _FakeUpsert:
    def __init__(self):
        self.calls = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(id="d1", key="k"), False


@pytest.mark.asyncio
async def test_consolidate_reflection_stores_curated_doc(monkeypatch):
    fake = _FakeUpsert()
    monkeypatch.setattr(second_brain, "upsert_curated_document", fake)
    result = await second_brain.consolidate_reflection(
        "a1", "org-1", "c1", ["insight alpha", "beta"]
    )
    assert result is True
    assert len(fake.calls) == 1
    assert fake.calls[0]["content"] == "insight alpha | beta"
    assert fake.calls[0]["source"] == "reflection"
