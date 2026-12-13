"""Assistente pessoal bubble: status/message/messages routes (pixor-only)."""

import contextlib
from datetime import datetime, timedelta, timezone

import jwt

from aios.api.deps import COOKIE_NAME
from aios.db.models import Agent, Message, Organization, User

REFERER = {"referer": "http://test/dashboard"}


@contextlib.asynccontextmanager
async def _cookie(client, user):
    """Dashboard routes authenticate by cookie, not bearer (same as other dashboard tests)."""
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=60),
        },
        "test-secret",
        algorithm="HS256",
    )
    client.cookies.set(COOKIE_NAME, token)
    try:
        yield
    finally:
        client.cookies.clear()


async def _pixor_user(test_db_session, email="pixor-bubble@example.com"):
    org = Organization(name="Pixor", slug="pixor", extra_data={"plan": "unlimited"})
    test_db_session.add(org)
    await test_db_session.commit()
    await test_db_session.refresh(org)
    user = User(email=email, hashed_password="x", org_id=org.id, role="admin")
    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)
    return org, user


async def _second_user(test_db_session, org, email="pixor-bubble-2@example.com"):
    user = User(email=email, hashed_password="x", org_id=org.id, role="admin")
    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)
    return user


async def _assistant_agent(test_db_session, org):
    agent = Agent(
        org_id=org.id,
        name="Assistente pessoal",
        agent_type="personal_assistant",
        status="active",
        llm_config={"model": "openai/gpt-4o"},
    )
    test_db_session.add(agent)
    await test_db_session.commit()
    await test_db_session.refresh(agent)
    return agent


def _capture_enqueue(monkeypatch):
    calls = []

    async def fake_enqueue(task_name, payload, **kwargs):
        calls.append({"name": task_name, "payload": payload, "kwargs": kwargs})
        return object()

    monkeypatch.setattr("aios.tasks.queue.enqueue_task", fake_enqueue)
    return calls


async def test_status_pixor_without_agent(auth_client, test_db_session):
    _org, user = await _pixor_user(test_db_session)
    async with _cookie(auth_client, user):
        r = await auth_client.get("/dashboard/assistant/status")
        assert r.status_code == 200
        assert r.json() == {"enabled": True, "has_agent": False}


async def test_status_non_pixor_disabled(auth_client, test_user):
    async with _cookie(auth_client, test_user):
        r = await auth_client.get("/dashboard/assistant/status")
        assert r.status_code == 200
        assert r.json() == {"enabled": False, "has_agent": False}


async def test_post_without_agent_404(auth_client, test_db_session):
    _org, user = await _pixor_user(test_db_session)
    async with _cookie(auth_client, user):
        r = await auth_client.post(
            "/dashboard/assistant/message", json={"content": "oi"}, headers=REFERER
        )
        assert r.status_code == 404
        assert r.json() == {"enabled": False, "error": "Assistente não criado ainda"}


async def test_post_with_agent_enqueues_and_messages_flow(auth_client, test_db_session, monkeypatch):
    org, user = await _pixor_user(test_db_session)
    await _assistant_agent(test_db_session, org)
    calls = _capture_enqueue(monkeypatch)

    async with _cookie(auth_client, user):
        status = await auth_client.get("/dashboard/assistant/status")
        assert status.json() == {"enabled": True, "has_agent": True}

        r = await auth_client.post(
            "/dashboard/assistant/message", json={"content": "olá assistente"}, headers=REFERER
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["user_message_id"]
        assert body["conversation_id"]

        assert len(calls) == 1
        assert calls[0]["name"] == "aios.tasks.jobs.conversation_turn_job"
        assert calls[0]["payload"] == {
            "message_id": body["user_message_id"],
            "conversation_id": body["conversation_id"],
            "text": "olá assistente",
            "org_id": org.id,
            "user_id": user.id,
        }
        assert calls[0]["kwargs"] == {"_job_id": f"conv-turn:{body['user_message_id']}"}

        # Seed the assistant reply the worker would produce, then poll.
        test_db_session.add(Message(
            conversation_id=body["conversation_id"], role="assistant",
            content="Olá! Como posso ajudar?", org_id=org.id,
        ))
        await test_db_session.commit()

        msgs = await auth_client.get("/dashboard/assistant/messages")
        assert msgs.status_code == 200
        items = msgs.json()["messages"]
        assert [(m["role"], m["content"]) for m in items] == [
            ("user", "olá assistente"),
            ("assistant", "Olá! Como posso ajudar?"),
        ]

        after = await auth_client.get(
            "/dashboard/assistant/messages", params={"after_ts": items[0]["created_at"]}
        )
        assert [m["role"] for m in after.json()["messages"]] == ["assistant"]

    # Another user in the same org sees their own (empty) thread, never this one.
    other = await _second_user(test_db_session, org)
    async with _cookie(auth_client, other):
        msgs = await auth_client.get("/dashboard/assistant/messages")
        assert msgs.status_code == 200
        assert msgs.json() == {"messages": []}


async def test_bubble_markup_only_for_pixor(auth_client, test_db_session, test_user):
    _org, user = await _pixor_user(test_db_session)
    async with _cookie(auth_client, user):
        page = await auth_client.get("/dashboard/calendar")
        assert page.status_code == 200
        assert "assistant-bubble-btn" in page.text
        assert "/static/assistant-bubble.js?v=1" in page.text
    async with _cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/calendar")
        assert page.status_code == 200
        assert "assistant-bubble-btn" not in page.text


async def test_status_finds_custom_coerced_secretary(auth_client, test_db_session):
    """Regression: dashboard form save coerces agent_type to 'custom' when the
    type is missing from AGENT_TYPES. The bubble must still find the
    secretary via its template flags in extra_data."""
    org, user = await _pixor_user(test_db_session, email="pixor-bubble-custom@example.com")
    agent = Agent(
        org_id=org.id,
        name="Assistente pessoal",
        agent_type="custom",
        status="active",
        llm_config={"model": "openai/gpt-4o"},
        extra_data={"auto_rag": True, "owner_only": True, "pixor_only": True},
    )
    test_db_session.add(agent)
    await test_db_session.commit()
    async with _cookie(auth_client, user):
        r = await auth_client.get("/dashboard/assistant/status")
        assert r.status_code == 200
        assert r.json() == {"enabled": True, "has_agent": True}
