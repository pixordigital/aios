"""Second brain: conversation ingest disabled - curated docs only."""
import pytest

from aios.core import second_brain


class _FakeAgentDB:
    def __init__(self):
        self.knowledge = []
        self.puts = 0

    async def put_knowledge(self, **kw):
        self.puts += 1
        self.knowledge.append(kw)

    async def search_knowledge(self, *, org_id, agent_id="", knowledge_type="", q="", limit=20):
        return list(self.knowledge)

    async def list_reflections(self, *, org_id, agent_id="", limit=20):
        return []

    async def list_learnings(self, *, org_id, agent_id="", limit=20):
        return []


@pytest.mark.asyncio
async def test_ingest_conversation_writes_nothing(monkeypatch):
    fake = _FakeAgentDB()
    monkeypatch.setattr(second_brain, "agent_db", fake)
    result = await second_brain.ingest_conversation(
        "a1", "org-1", "yt-28lKPCja5jk", "Conteudo do video do Alan Nicolas.", source="youtube"
    )
    assert result is False
    assert fake.knowledge == []
    assert fake.puts == 0


@pytest.mark.asyncio
async def test_ingest_conversation_empty_text_noop(monkeypatch):
    fake = _FakeAgentDB()
    monkeypatch.setattr(second_brain, "agent_db", fake)
    result = await second_brain.ingest_conversation("a1", "org-1", "c1", "  ")
    assert result is False
    assert fake.knowledge == []
