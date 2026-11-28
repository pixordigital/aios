"""OAuth must only log in operator-provisioned users, never create accounts."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from aios.api import auth
from aios.config import settings


class FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class FakeStmt:
    def __init__(self, kind):
        self.kind = kind

    def where(self, *args, **kwargs):
        return self


class FakeDB:
    def __init__(self, oauth_account=None, user=None):
        self.oauth_account = oauth_account
        self.user = user
        self.added = []
        self.commits = 0

    async def execute(self, stmt):
        return FakeResult(self.oauth_account if stmt.kind == "oauth" else self.user)

    async def get(self, model, user_id):
        return self.user if self.user and self.user.id == user_id else None

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        self.commits += 1


@pytest.fixture(autouse=True)
def _oauth_fakes(monkeypatch):
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(settings, "login_allowlist", "")
    monkeypatch.setattr(
        auth,
        "select",
        lambda model, *args, **kwargs: FakeStmt(
            "oauth" if model.__name__ == "OAuthAccount" else "user"
        ),
    )
    monkeypatch.setattr(auth, "_create_access_token", lambda user_id, org_id: f"access:{user_id}")

    async def _refresh(db, user_id):
        return f"refresh:{user_id}"

    monkeypatch.setattr(auth, "_issue_refresh", _refresh)


@pytest.mark.asyncio
async def test_unknown_oauth_identity_denied_without_signup():
    db = FakeDB()

    with pytest.raises(HTTPException) as exc:
        await auth._oauth_login_or_register(db, "google", "gid-1", "novo@exemplo.com", "Novo")

    assert exc.value.status_code == 403
    assert exc.value.detail == "Acesso restrito — entre em contato com o administrador"
    assert db.added == []
    assert db.commits == 0


@pytest.mark.asyncio
async def test_linked_provisioned_user_still_logs_in():
    db = FakeDB(
        oauth_account=SimpleNamespace(user_id="user-1"),
        user=SimpleNamespace(id="user-1", org_id="org-1"),
    )

    token = await auth._oauth_login_or_register(db, "google", "gid-1", "known@exemplo.com", "Known")

    assert (token.access_token, token.refresh_token, token.user_id, token.org_id) == (
        "access:user-1", "refresh:user-1", "user-1", "org-1",
    )
    assert db.added == []


@pytest.mark.asyncio
async def test_unlinked_provisioned_user_gets_identity_link_without_new_account():
    db = FakeDB(user=SimpleNamespace(id="user-1", org_id="org-1"))

    token = await auth._oauth_login_or_register(db, "google", "gid-1", "known@exemplo.com", "Known")

    assert (token.access_token, token.user_id, token.org_id) == ("access:user-1", "user-1", "org-1")
    assert [type(obj).__name__ for obj in db.added] == ["OAuthAccount"]
    assert db.added[0].provider == "google"
    assert db.added[0].provider_user_id == "gid-1"
    assert db.commits == 1
