"""Second brain: conversation ingest persists as curated internal docs."""
from types import SimpleNamespace

import pytest

from aios.core import second_brain


class _FakeUpsert:
    def __init__(self):
        self.calls = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(id="d1", key="k"), False


@pytest.fixture
def fake_upsert(monkeypatch):
    fake = _FakeUpsert()
    monkeypatch.setattr(second_brain, "upsert_curated_document", fake)
    return fake


@pytest.mark.asyncio
async def test_ingest_conversation_stores_curated_doc(fake_upsert):
    ok = await second_brain.ingest_conversation(
        "a1", "org-1", "c1", "Conteudo do video.", source="youtube"
    )
    assert ok is True
    assert len(fake_upsert.calls) == 1
    kw = fake_upsert.calls[0]
    assert kw["content"] == "Conteudo do video."
    assert kw["source"] == "youtube"
    assert kw["scope"] == "agent"
    assert kw["target_agent_id"] == "a1"
    assert kw["title"] == "Conversa (youtube)"


@pytest.mark.asyncio
async def test_ingest_conversation_empty_text_is_noop(fake_upsert):
    ok = await second_brain.ingest_conversation("a1", "org-1", "c1", "   ", source="youtube")
    assert ok is False
    assert fake_upsert.calls == []


@pytest.mark.asyncio
async def test_consolidate_reflection_joins_and_stores(fake_upsert):
    ok = await second_brain.consolidate_reflection(
        "a1", "org-1", "c1", ["insight alpha", "beta"]
    )
    assert ok is True
    assert len(fake_upsert.calls) == 1
    kw = fake_upsert.calls[0]
    assert kw["content"] == "insight alpha | beta"
    assert kw["source"] == "reflection"
    assert kw["title"] == "Conversa (reflection)"


@pytest.mark.asyncio
async def test_consolidate_reflection_empty_is_noop(fake_upsert):
    ok = await second_brain.consolidate_reflection("a1", "org-1", "c1", [])
    assert ok is False
    assert fake_upsert.calls == []
