"""The context cache was write-only, which is what lost the tool-call chain.

`context_manager.save()` ran at the end of every agent run and nothing ever
called `load()`. The DB replay that stands in for it carries user/assistant
text only — `role="tool"` rows are filtered because a bare tool message with no
`tool_call_id` is rejected by every chat-completions API — so the assistant's
`tool_calls` were dropped between turns and the model had to re-derive state it
had already computed.
"""


import pytest

from aios.core.context_manager import context_manager


class _Msg:
    def __init__(self, role, content):
        self.role = role
        self.content = content


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _DB:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, *_a, **_k):
        return _Result(self._rows)


@pytest.mark.asyncio
async def test_cache_round_trips_what_save_stored():
    context_manager.drop("c-cache", "a-cache")
    block = [
        {"role": "user", "content": "oi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "function": {"name": "sql_query", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "3 rows"},
        {"role": "assistant", "content": "tres linhas"},
    ]
    context_manager.save("c-cache", "a-cache", [{"role": "system", "content": "P"}, *block])

    loaded = context_manager.load("c-cache", "a-cache")
    assert loaded is not None, "save() wrote nothing load() could return"
    # the tool chain survives the round trip; the system prompt is not duplicated
    assert loaded.message_block == block
    assert all(m.get("role") != "system" for m in loaded.message_block)


@pytest.mark.asyncio
async def test_cache_preserves_tool_calls_that_the_db_replay_drops():
    """The DB path cannot reconstruct tool_calls: a role='tool' row has no
    tool_call_id and providers reject it. The cache holds the real block."""
    from aios.core.memory import MemoryManager

    m = MemoryManager("agent-cache")
    # _load_from_db queries newest-first (desc+limit), so the fake returns
    # rows in that order; the loader reverses them back to chronological.
    await m._load_from_db(
        "c-tc", _DB([_Msg("assistant", "tres linhas"), _Msg("tool", "3 rows"), _Msg("user", "oi")])
    )
    replay = m._buffers["c-tc"]
    assert all(x["role"] != "tool" for x in replay)

    context_manager.drop("c-tc", "agent-cache")
    with_chain = [
        {"role": "user", "content": "oi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "t1", "function": {"name": "sql_query", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "3 rows"},
        {"role": "assistant", "content": "tres linhas"},
    ]
    context_manager.save("c-tc", "agent-cache", with_chain)
    loaded = context_manager.load("c-tc", "agent-cache")
    assert any("tool_calls" in x for x in loaded.message_block), (
        "the cached context lost the assistant's tool_calls — same as the DB replay"
    )


@pytest.mark.asyncio
async def test_agent_reads_the_cache_when_it_is_not_stale(monkeypatch, tmp_path):
    """_build_context must consult load(); that is what makes save() live."""
    import inspect
    import linecache

    import aios.core.agent as agent_mod

    linecache.checkcache(agent_mod.__file__)
    src = inspect.getsource(agent_mod.AgentRuntime._build_context)
    assert "context_manager.load(" in src, (
        "the context cache is still write-only: nothing reads what save() stored"
    )


def test_cache_is_bounded_and_drops_cleanly():
    context_manager.drop("c-drop", "a-drop")
    context_manager.save("c-drop", "a-drop", [{"role": "user", "content": "x"}])
    assert context_manager.load("c-drop", "a-drop") is not None
    context_manager.drop("c-drop", "a-drop")
    assert context_manager.load("c-drop", "a-drop") is None


@pytest.mark.asyncio(loop_scope="function")
async def test_history_loads_newest_messages_not_first_ever(
    test_db_session, test_org
):
    """Regression (2026-12-20 Telegram repeat-question): asc+limit(50) froze
    history at the first 50 rows of a 431-message conversation, so the agent
    re-asked what the customer had answered two turns earlier."""
    from datetime import datetime, timedelta

    from aios.core.memory import MemoryManager
    from aios.db.models import Conversation, Message

    conv = Conversation(org_id=test_org.id, channel="telegram")
    test_db_session.add(conv)
    await test_db_session.commit()
    await test_db_session.refresh(conv)

    base = datetime(2026, 12, 20, 12, 0, 0)
    for i in range(60):
        test_db_session.add(Message(
            conversation_id=conv.id, org_id=test_org.id,
            role="user" if i % 2 == 0 else "assistant",
            content=f"msg-{i}", created_at=base + timedelta(minutes=i),
        ))
    await test_db_session.commit()

    m = MemoryManager("agent-hist")
    await m._load_from_db(conv.id, test_db_session)
    contents = [x["content"] for x in m._buffers[conv.id]]
    assert contents[-1] == "msg-59", "newest turn missing from history"
    assert "msg-59" in contents and contents == sorted(contents, key=lambda c: int(c.split("-")[1]))
    assert "msg-0" not in contents, "history is still the first-ever messages"