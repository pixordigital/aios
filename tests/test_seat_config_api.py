"""Seat config API/dashboard - admin-only, org-scoped, normalized allowlist."""

import pytest
from sqlalchemy import select

from aios.api.auth import _hash_password
from aios.db.models import OrganizationMembership, User


def _jwt(user, org_id):
    import jwt
    from datetime import datetime, timedelta, timezone

    return jwt.encode(
        {
            "sub": user.id,
            "org": org_id,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=60),
        },
        "test-secret",
        algorithm="HS256",
    )


async def _member_client(async_client, test_db_session, test_org, *, role="member", email="member@example.com"):
    user = User(
        email=email,
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role=role,
    )
    test_db_session.add(user)
    await test_db_session.commit()
    await test_db_session.refresh(user)
    token = _jwt(user, test_org.id)
    async_client.headers.update({"Authorization": f"Bearer {token}"})
    async_client.cookies.set("aios_token", token)
    return user


@pytest.mark.asyncio(loop_scope="function")
async def test_seat_config_admin_save_and_clear(auth_client, test_db_session, test_org, test_user):
    r = await auth_client.put(
        f"/api/capabilities/seats/{test_user.id}",
        json={"allowed_models": "openai/gpt-4o-mini, openai/gpt-4o-mini, anthropic/claude-sonnet-4"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_id"] == test_user.id
    assert body["allowed_models"] == ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4"]

    mem = (
        await test_db_session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.org_id == test_org.id,
                OrganizationMembership.user_id == test_user.id,
            )
        )
    ).scalar_one()
    assert mem.allowed_models == ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4"]

    r = await auth_client.put(f"/api/capabilities/seats/{test_user.id}", json={"allowed_models": " ,  "})
    assert r.status_code == 200, r.text
    assert r.json()["allowed_models"] == []
    await test_db_session.refresh(mem)
    assert mem.allowed_models is None


@pytest.mark.asyncio(loop_scope="function")
async def test_seat_config_non_admin_denied(async_client, test_db_session, test_org, test_user):
    await _member_client(async_client, test_db_session, test_org, role="member")
    r = await async_client.put(
        f"/api/capabilities/seats/{test_user.id}",
        json={"allowed_models": ["openai/gpt-4o-mini"]},
    )
    assert r.status_code == 403


@pytest.mark.asyncio(loop_scope="function")
async def test_seat_config_cross_org_denied(auth_client, test_db_session, second_org):
    other = User(
        email="other-org@example.com",
        hashed_password=_hash_password("testpass123"),
        org_id=second_org.id,
        role="member",
    )
    test_db_session.add(other)
    await test_db_session.commit()
    await test_db_session.refresh(other)

    r = await auth_client.put(
        f"/api/capabilities/seats/{other.id}",
        json={"allowed_models": ["openai/gpt-4o-mini"]},
    )
    assert r.status_code == 404


@pytest.mark.asyncio(loop_scope="function")
async def test_dashboard_seat_config_admin_and_member_remove(auth_client, async_client, test_db_session, test_org, test_user):
    # admin saves seat config via dashboard
    auth_client.cookies.set("aios_token", auth_client.headers["Authorization"].split(" ", 1)[1])
    r = await auth_client.post(
        f"/dashboard/members/{test_user.id}/seat-config",
        data={"allowed_models": "openai/gpt-4o-mini, openai/gpt-4o-mini"},
        headers={"Referer": "http://test/dashboard/members"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    mem = (
        await test_db_session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.org_id == test_org.id,
                OrganizationMembership.user_id == test_user.id,
            )
        )
    ).scalar_one()
    assert mem.allowed_models == ["openai/gpt-4o-mini"]

    # non-admin denied on save and remove
    member = await _member_client(async_client, test_db_session, test_org, role="member", email="m2@example.com")
    target = User(
        email="target@example.com",
        hashed_password=_hash_password("testpass123"),
        org_id=test_org.id,
        role="member",
    )
    test_db_session.add(target)
    await test_db_session.commit()
    await test_db_session.refresh(target)

    r = await async_client.post(
        f"/dashboard/members/{target.id}/seat-config",
        data={"allowed_models": "openai/gpt-4o"},
        headers={"Referer": "http://test/dashboard/members"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "error=forbidden" in r.headers.get("location", "")

    r = await async_client.get(
        f"/dashboard/members/{target.id}/remove",
        headers={"Referer": "http://test/dashboard/members"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "error=forbidden" in r.headers.get("location", "")
    still_there = await test_db_session.get(User, target.id)
    assert still_there is not None
    _ = member
