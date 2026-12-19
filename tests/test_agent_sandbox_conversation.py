"""Synthetic conversation ids (agent "Testar", promptlab ab, eval, preview)
run with a db session; Message.conversation_id is a FK, so the parent
Conversation row must exist before any message is persisted."""
import inspect

import pytest


class FakeDB:
    def __init__(self, existing=None):
        self.added = []
        self.existing = existing or {}

    async def get(self, model, ident, *args, **kwargs):
        return self.existing.get(ident)

    def add(self, obj):
        self.added.append(obj)


def test_run_stream_inner_ensures_conversation_for_synthetic_ids():
    from aios.core.agent import AgentRuntime

    body = inspect.getsource(AgentRuntime._run_stream_inner)
    assert "_ensure_conversation(" in body, (
        "the run loop must create the synthetic conversation's parent row "
        "before Message rows reference it"
    )


@pytest.mark.asyncio
async def test_ensure_conversation_creates_parent_row():
    from aios.core.agent import _ensure_conversation

    db = FakeDB()
    await _ensure_conversation(db, "test_abcd1234", "org1", "agent1")
    assert len(db.added) == 1
    conv = db.added[0]
    assert conv.id == "test_abcd1234"
    assert conv.org_id == "org1"
    assert conv.agent_id == "agent1"


@pytest.mark.asyncio
async def test_ensure_conversation_noop_without_org():
    from aios.core.agent import _ensure_conversation

    db = FakeDB()
    await _ensure_conversation(db, "cid", None, None)
    assert db.added == []


@pytest.mark.asyncio
async def test_ensure_conversation_keeps_existing_row():
    from aios.core.agent import _ensure_conversation

    existing = type("C", (), {"id": "cid"})()
    db = FakeDB(existing={"cid": existing})
    await _ensure_conversation(db, "cid", "org1", None)
    assert db.added == []
