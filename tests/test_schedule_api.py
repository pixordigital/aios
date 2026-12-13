import pytest

START = "2030-06-03T14:00:00Z"
END = "2030-06-03T15:00:00Z"


@pytest.mark.asyncio
async def test_create_and_list_events(auth_client):
    resp = await auth_client.post("/api/schedule/events", json={
        "title": "Reunião cliente", "start": START, "end": END,
    })
    assert resp.status_code == 200, resp.text
    ev = resp.json()
    assert (ev.get("event_id") or ev.get("id"))
    assert ev["title"] == "Reunião cliente"
    assert ev["start"].endswith("Z")

    resp = await auth_client.get(
        "/api/schedule/events?from=2030-06-01T00:00:00Z&to=2030-06-10T00:00:00Z"
    )
    assert resp.status_code == 200, resp.text
    titles = [e["title"] for e in resp.json()["events"]]
    assert "Reunião cliente" in titles


@pytest.mark.asyncio
async def test_meeting_conflict_409_with_alternatives(auth_client):
    r1 = await auth_client.post("/api/schedule/events", json={
        "title": "Original", "start": START, "end": END,
    })
    assert r1.status_code == 200, r1.text

    r2 = await auth_client.post("/api/schedule/events", json={
        "title": "Sobreposta", "start": "2030-06-03T14:30:00Z", "end": "2030-06-03T15:30:00Z",
    })
    assert r2.status_code == 409, r2.text
    detail = r2.json()["detail"]
    assert detail["conflicts"]
    assert detail["conflicts"][0]["title"] == "Original"
    assert isinstance(detail["alternatives"], list)

    # non-meeting kinds may overlap
    r3 = await auth_client.post("/api/schedule/events", json={
        "title": "Bloqueio", "start": START, "end": END, "kind": "unavailable",
    })
    assert r3.status_code == 200, r3.text


@pytest.mark.asyncio
async def test_agenda_contains_task_and_task_complete_roundtrip(auth_client):
    r = await auth_client.post("/api/schedule/tasks", json={
        "title": "Ligar para cliente", "due_at": "2030-06-03T15:00:00Z",
    })
    assert r.status_code == 200, r.text
    task_id = r.json().get("task_id") or r.json().get("id")
    assert task_id

    resp = await auth_client.get("/api/schedule/agenda?date=2030-06-03")
    assert resp.status_code == 200, resp.text
    due_titles = [t["title"] for t in resp.json().get("tasks_due", [])]
    assert "Ligar para cliente" in due_titles

    r2 = await auth_client.post(f"/api/schedule/tasks/{task_id}/complete", json={})
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "done"

    resp = await auth_client.get("/api/schedule/tasks?status=all")
    assert resp.status_code == 200, resp.text
    done = [t for t in resp.json()["tasks"] if (t.get("task_id") or t.get("id")) == task_id]
    assert done and done[0]["status"] == "done"


@pytest.mark.asyncio
async def test_event_types(auth_client):
    resp = await auth_client.post("/api/schedule/event-types", json={
        "title": "Intro 30min", "duration_min": 30,
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("slug") == "intro-30min"
    assert body.get("duration_min") == 30


@pytest.mark.asyncio
async def test_unauthenticated(async_client):
    resp = await async_client.get("/api/schedule/events")
    assert resp.status_code == 401, resp.text


@pytest.mark.asyncio
async def test_other_org_isolation(auth_client, test_db_session, second_org):
    from datetime import datetime, timedelta, timezone

    import jwt
    from httpx import ASGITransport, AsyncClient

    from aios.api.auth import _hash_password
    from aios.db.models import User
    from aios.main import app

    r = await auth_client.post("/api/schedule/events", json={
        "title": "Privado org1", "start": START, "end": END,
    })
    assert r.status_code == 200, r.text
    event_id = r.json().get("event_id") or r.json()["id"]

    other = User(
        email="other-org@example.com",
        hashed_password=_hash_password("testpass123"),
        org_id=second_org.id,
        role="admin",
    )
    test_db_session.add(other)
    await test_db_session.commit()
    await test_db_session.refresh(other)

    token = jwt.encode(
        {
            "sub": other.id,
            "org": other.org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=60),
        },
        "test-secret",
        algorithm="HS256",
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        resp = await client.get(f"/api/schedule/events/{event_id}")
        assert resp.status_code == 404, resp.text
        resp = await client.get(
            "/api/schedule/events?from=2030-06-01T00:00:00Z&to=2030-06-10T00:00:00Z"
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["events"] == []
