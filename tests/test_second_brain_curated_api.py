"""Curated second brain API: curator RBAC, org scope, delete."""
import pytest
from httpx import ASGITransport, AsyncClient

from aios.api.auth import _hash_password
from aios.db.backend import db_session
from aios.db.models import Agent, AgentKnowledge, Organization, OrganizationMembership, User
from aios.main import app


async def _client_for(user, org):
    import jwt
    from datetime import datetime, timedelta, timezone

    token = jwt.encode(
        {"sub": user.id, "org": org.id, "type": "access", "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=60)},
        "test-secret",
        algorithm="HS256",
    )
    c = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    c.headers.update({"Authorization": f"Bearer {token}"})
    return c


@pytest.mark.asyncio
async def test_curator_can_create_org_doc(test_db_session, test_org, test_user):
    test_user.role = "admin"
    anchor = Agent(org_id=test_org.id, name="Anchor", agent_type="custom", status="active")
    test_db_session.add(anchor)
    await test_db_session.commit()
    await test_db_session.refresh(anchor)
    client = await _client_for(test_user, test_org)
    r = await client.post("/api/second-brain/documents", json={
        "title": "Runbook", "content": "Step 1", "scope": "org", "target_agent_id": None,
        "owner": "ops", "version": "1", "source": "manual", "allowed_agents": [],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hash"]
    assert body["scope"] == "org"
    async with db_session() as db:
        row = await db.get(AgentKnowledge, body["id"])
        agent = await db.get(Agent, row.agent_id)
        assert agent is not None and agent.org_id == test_org.id
        assert row.agent_id != test_user.id
        assert (row.extra_data or {}).get("curator_id") == test_user.id
    await client.aclose()


@pytest.mark.asyncio
async def test_non_curator_denied(test_db_session, test_org):
    anchor = Agent(org_id=test_org.id, name="Anchor", agent_type="custom", status="active")
    user = User(email="member@x.com", hashed_password=_hash_password("testpass123"), org_id=test_org.id, role="member")
    test_db_session.add_all([anchor, user])
    await test_db_session.commit()
    await test_db_session.refresh(user)
    client = await _client_for(user, test_org)
    r = await client.post("/api/second-brain/documents", json={
        "title": "X", "content": "Y", "scope": "org", "owner": "o", "version": "1", "source": "s"
    })
    assert r.status_code == 403
    r = await client.get("/api/second-brain/documents")
    assert r.status_code == 403
    await client.aclose()


@pytest.mark.asyncio
async def test_cross_org_delete_denied(test_db_session, test_org, test_user):
    test_user.role = "admin"
    org2 = Organization(name="O2", slug="o2-sb", extra_data={"plan": "pro"})
    test_db_session.add(org2)
    await test_db_session.commit()
    await test_db_session.refresh(org2)
    a1 = Agent(org_id=test_org.id, name="A1", agent_type="custom", status="active")
    a2 = Agent(org_id=org2.id, name="A2", agent_type="custom", status="active")
    admin2 = User(email="a2@x.com", hashed_password=_hash_password("testpass123"), org_id=org2.id, role="admin")
    test_db_session.add_all([a1, a2, admin2])
    await test_db_session.commit()
    await test_db_session.refresh(admin2)

    c1 = await _client_for(test_user, test_org)
    create = await c1.post("/api/second-brain/documents", json={
        "title": "Secret", "content": "S", "scope": "org", "owner": "o", "version": "1", "source": "s"
    })
    doc_id = create.json()["id"]

    c2 = await _client_for(admin2, org2)
    r = await c2.delete(f"/api/second-brain/documents/{doc_id}")
    assert r.status_code == 404
    await c1.aclose()
    await c2.aclose()


@pytest.mark.asyncio
async def test_delete_dsar_removes_internal_doc(test_db_session, test_org, test_user):
    test_user.role = "admin"
    anchor = Agent(org_id=test_org.id, name="Anchor", agent_type="custom", status="active")
    test_db_session.add(anchor)
    await test_db_session.commit()
    client = await _client_for(test_user, test_org)
    create = await client.post("/api/second-brain/documents", json={
        "title": "PII doc", "content": "delete me", "scope": "org", "owner": "o", "version": "1", "source": "s"
    })
    doc_id = create.json()["id"]
    d = await client.delete(f"/api/second-brain/documents/{doc_id}")
    assert d.status_code == 200, d.text
    assert d.json()["deleted"] is True
    lst = await client.get("/api/second-brain/documents")
    assert all(i["id"] != doc_id for i in lst.json()["items"])
    await client.aclose()


@pytest.mark.asyncio
async def test_cross_org_role_bypass_denied(test_db_session, test_org, test_user, second_org):
    # user is admin in test_org but only member in second_org via membership
    test_user.role = "admin"
    anchor2 = Agent(org_id=second_org.id, name="A2", agent_type="custom", status="active")
    test_db_session.add(anchor2)
    test_db_session.add(OrganizationMembership(user_id=test_user.id, org_id=second_org.id, role="member"))
    await test_db_session.commit()

    client = await _client_for(test_user, test_org)
    payload = {"title": "X", "content": "Y", "scope": "org", "owner": "o", "version": "1", "source": "s"}
    headers = {"x-org-id": second_org.id}
    r = await client.post("/api/second-brain/documents", json=payload, headers=headers)
    assert r.status_code == 403, r.text
    r = await client.get("/api/second-brain/documents", headers=headers)
    assert r.status_code == 403, r.text
    # create doc in second_org as real admin, then try delete as member
    admin2 = User(email="admin2@x.com", hashed_password=_hash_password("testpass123"), org_id=second_org.id, role="admin")
    test_db_session.add(admin2)
    await test_db_session.commit()
    await test_db_session.refresh(admin2)
    c2 = await _client_for(admin2, second_org)
    created = await c2.post("/api/second-brain/documents", json=payload)
    assert created.status_code == 200, created.text
    doc_id = created.json()["id"]
    r = await client.delete(f"/api/second-brain/documents/{doc_id}", headers=headers)
    assert r.status_code == 403, r.text
    await c2.aclose()
    await client.aclose()


@pytest.mark.asyncio
async def test_global_superadmin_cross_org_denied(test_db_session, test_org, second_org):
    superadmin = User(
        email="ops@x.com",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="superadmin",
    )
    anchor2 = Agent(org_id=second_org.id, name="A2", agent_type="custom", status="active")
    admin2 = User(
        email="admin2-sa@x.com",
        hashed_password=_hash_password("testpass123"),
        org_id=second_org.id,
        role="admin",
    )
    test_db_session.add_all([superadmin, anchor2, admin2])
    await test_db_session.commit()
    await test_db_session.refresh(superadmin)
    await test_db_session.refresh(admin2)

    c_admin = await _client_for(admin2, second_org)
    created = await c_admin.post("/api/second-brain/documents", json={
        "title": "Secret", "content": "S", "scope": "org", "owner": "o", "version": "1", "source": "s"
    })
    doc_id = created.json()["id"]

    headers = {"x-org-id": second_org.id}
    client = await _client_for(superadmin, test_org)
    payload = {"title": "X", "content": "Y", "scope": "org", "owner": "o", "version": "1", "source": "s"}
    assert (await client.post("/api/second-brain/documents", json=payload, headers=headers)).status_code == 403
    assert (await client.get("/api/second-brain/documents", headers=headers)).status_code == 403
    assert (await client.delete(f"/api/second-brain/documents/{doc_id}", headers=headers)).status_code == 403
    await client.aclose()
    await c_admin.aclose()


@pytest.mark.asyncio
async def test_org_scope_no_agent_returns_422_and_writes_nothing(test_db_session, test_org, test_user):
    test_user.role = "admin"
    await test_db_session.commit()
    client = await _client_for(test_user, test_org)
    r = await client.post("/api/second-brain/documents", json={
        "title": "X", "content": "Y", "scope": "org", "owner": "o", "version": "1", "source": "s"
    })
    assert r.status_code == 422, r.text
    async with db_session() as db:
        rows = (await db.execute(AgentKnowledge.__table__.select().where(AgentKnowledge.org_id == test_org.id))).all()
    assert all(r2.knowledge_type != "internal_document" for r2 in rows)
    await client.aclose()