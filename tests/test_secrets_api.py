"""Authorization tests for /api/org/secrets.

Only owner/admin/founder may write or delete secrets; any authenticated member
may read the masked key list.
"""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from aios.api.deps import get_current_user, get_org_id
from aios.api.secrets import router as secrets_router
from aios.db.backend import get_db_backend
from aios.db.models import Organization


def _app(db, *, org_id: str, role: str):
    app = FastAPI()
    app.include_router(secrets_router)
    user = SimpleNamespace(id=f"user-{role}", role=role, org_id=org_id)
    app.dependency_overrides[get_db_backend] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_org_id] = lambda: org_id
    return app


async def _request(db, *, org_id: str, role: str, method: str, path: str, **kwargs):
    app = _app(db, org_id=org_id, role=role)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        return await ac.request(method, path, **kwargs)


async def test_non_admin_cannot_put_secret(test_db_session, test_org):
    resp = await _request(
        test_db_session,
        org_id=test_org.id,
        role="member",
        method="PUT",
        path="/api/org/secrets/openai_api_key",
        json={"value": "sk-test-1234"},
    )
    assert resp.status_code == 403

    org = await test_db_session.get(Organization, test_org.id)
    assert "openai_api_key" not in (org.extra_data or {}).get("_secrets_enc", {})


async def test_non_admin_cannot_delete_secret(test_db_session, test_org):
    resp = await _request(
        test_db_session,
        org_id=test_org.id,
        role="member",
        method="DELETE",
        path="/api/org/secrets/openai_api_key",
    )
    assert resp.status_code == 403


async def test_admin_and_owner_can_put_secret(test_db_session, test_org):
    for role in ("admin", "org_admin", "owner", "founder"):
        resp = await _request(
            test_db_session,
            org_id=test_org.id,
            role=role,
            method="PUT",
            path="/api/org/secrets/openai_api_key",
            json={"value": "sk-test-1234"},
        )
        assert resp.status_code == 200, (role, resp.text)
        assert resp.json() == {"ok": True, "key": "openai_api_key"}

        org = await test_db_session.get(Organization, test_org.id)
        assert "openai_api_key" in (org.extra_data or {}).get("_secrets_enc", {})


async def test_admin_delete_removes_secret(test_db_session, test_org):
    put = await _request(
        test_db_session,
        org_id=test_org.id,
        role="admin",
        method="PUT",
        path="/api/org/secrets/smtp_password",
        json={"value": "hunter2!"},
    )
    assert put.status_code == 200

    deleted = await _request(
        test_db_session,
        org_id=test_org.id,
        role="admin",
        method="DELETE",
        path="/api/org/secrets/smtp_password",
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}

    org = await test_db_session.get(Organization, test_org.id)
    assert "smtp_password" not in (org.extra_data or {}).get("_secrets_enc", {})


async def test_put_validation_unchanged_for_admin(test_db_session, test_org):
    bad_key = await _request(
        test_db_session,
        org_id=test_org.id,
        role="admin",
        method="PUT",
        path="/api/org/secrets/not_a_real_key",
        json={"value": "whatever"},
    )
    assert bad_key.status_code == 400

    short_value = await _request(
        test_db_session,
        org_id=test_org.id,
        role="admin",
        method="PUT",
        path="/api/org/secrets/openai_api_key",
        json={"value": "ab"},
    )
    assert short_value.status_code == 400

    org = await test_db_session.get(Organization, test_org.id)
    assert "openai_api_key" not in (org.extra_data or {}).get("_secrets_enc", {})


async def test_member_can_still_list_secrets(test_db_session, test_org):
    resp = await _request(
        test_db_session,
        org_id=test_org.id,
        role="member",
        method="GET",
        path="/api/org/secrets",
    )
    assert resp.status_code == 200
    assert resp.json()["masked"] == {}
