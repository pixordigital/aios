import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from aios.core import platform_settings as ps
from aios.db.backend import db_session
from aios.tasks.worker import _saved_max_jobs_restart, _worker_restart_argv


def test_validate_knob_bounds():
    assert ps.validate_knob("worker_max_jobs", "10") == 10
    with pytest.raises(ValueError):
        ps.validate_knob("worker_max_jobs", "0")
    with pytest.raises(ValueError):
        ps.validate_knob("db_pool_size", "lots")
    with pytest.raises(ValueError):
        ps.validate_knob("nope", "1")


@pytest.mark.asyncio
async def test_save_and_reload_knobs():
    async with db_session() as db:
        await ps.save_knobs(
            db, {"worker_max_jobs": 12, "db_pool_size": 8, "db_max_overflow": 3}, "u1"
        )
    async with db_session() as db:
        saved = await ps.get_saved_knobs(db)
    assert saved == {"worker_max_jobs": 12, "db_pool_size": 8, "db_max_overflow": 3}
    assert ps.effective_knobs(saved)["worker_max_jobs"] == 12
    # Missing keys fall back to env defaults.
    assert ps.effective_knobs({})["worker_max_jobs"] == ps.settings.worker_max_jobs


async def test_connection_budget_skips_non_postgres(monkeypatch):
    from aios.db import engine as engine_mod

    monkeypatch.setattr(engine_mod, "_is_postgres", lambda: False)
    info = await engine_mod.check_connection_budget()
    assert info["server_max"] is None
    assert info["per_process"] == ps.settings.db_pool_size + ps.settings.db_max_overflow


async def test_connection_budget_flags_overcommit(monkeypatch, caplog):
    from aios.db import engine as engine_mod

    class _Conn:
        async def execute(self, stmt):
            class _Res:
                def scalar_one(self):
                    return 60

            return _Res()

    class _Ctx:
        async def __aenter__(self):
            return _Conn()

        async def __aexit__(self, *exc):
            return False

    class _Engine:
        def connect(self):
            return _Ctx()

    monkeypatch.setattr(engine_mod, "_is_postgres", lambda: True)
    monkeypatch.setattr(engine_mod, "engine", _Engine())
    monkeypatch.setattr(ps.settings, "db_pool_size", 50)
    monkeypatch.setattr(ps.settings, "db_max_overflow", 50)

    with caplog.at_level("ERROR"):
        info = await engine_mod.check_connection_budget()
    assert info == {"per_process": 100, "server_max": 60}
    assert "exceeds server" in caplog.text


def test_platform_env_prints_only_valid_rows(tmp_path: Path):
    db = tmp_path / "runtime.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE platform_settings (key TEXT PRIMARY KEY, value TEXT, updated_by TEXT)"
    )
    conn.executemany(
        "INSERT INTO platform_settings (key, value, updated_by) VALUES (?, ?, '')",
        [
            ("worker_max_jobs", "9"),
            ("db_pool_size", "999"),  # out of range -> ignored
            ("db_max_overflow", "not-a-number"),  # ignored
        ],
    )
    conn.commit()
    conn.close()

    env = dict(os.environ, AIOS_DATABASE_URL=f"sqlite+aiosqlite:///{db}")
    proc = subprocess.run(
        [sys.executable, "-m", "aios.core.platform_env"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "export AIOS_WORKER_MAX_JOBS=9" in proc.stdout
    assert "AIOS_DB_POOL_SIZE" not in proc.stdout
    assert "AIOS_DB_MAX_OVERFLOW" not in proc.stdout


def test_worker_watcher_restart_decision():
    # No saved knob / saved == live process: keep running.
    assert _saved_max_jobs_restart({}, 5) is None
    assert _saved_max_jobs_restart({"worker_max_jobs": 5}, 5) is None
    assert _saved_max_jobs_restart({"db_pool_size": 9}, 5) is None
    # Saved differs: watcher exports env and exec-restarts with the new value.
    assert _saved_max_jobs_restart({"worker_max_jobs": 20}, 5) == 20
    assert _worker_restart_argv() == [sys.executable, "-m", "aios.tasks.worker"]


@pytest.mark.asyncio
async def test_runtime_page_save_chain(monkeypatch):
    """UI POST -> platform_settings row -> entrypoint export (full apply chain)."""
    from types import SimpleNamespace

    from aios.dashboard import app as app_mod

    async def _superadmin(_req):
        return SimpleNamespace(id="root-1")

    monkeypatch.setattr(app_mod, "_require_runtime_operator", _superadmin)

    class _Req:
        async def form(self):
            return {"worker_max_jobs": "20", "db_pool_size": "5", "db_max_overflow": "5"}

    resp = await app_mod.admin_runtime_save(_Req())
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/dashboard/admin/runtime?saved=1")

    async with db_session() as db:
        saved = await ps.get_saved_knobs(db)
    assert saved["worker_max_jobs"] == 20

    # GET renders the saved value back into the form (process value differs).
    req = SimpleNamespace(
        state=SimpleNamespace(user_id=None, user_email=None, is_superadmin=False, org_id=None),
        cookies={}, url=SimpleNamespace(scheme="http", path="/dashboard/admin/runtime"), headers={},
    )
    html = await app_mod.admin_runtime(req)
    assert 'name="worker_max_jobs"' in html and 'value="20"' in html

    env = dict(os.environ, AIOS_DATABASE_URL=ps.settings.database_url)
    proc = subprocess.run(
        [sys.executable, "-m", "aios.core.platform_env"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert "export AIOS_WORKER_MAX_JOBS=20" in proc.stdout


def _dashboard_cookie(client, user):
    import contextlib
    from datetime import datetime, timedelta, timezone

    import jwt

    from aios.api.deps import COOKIE_NAME

    @contextlib.asynccontextmanager
    async def _ctx():
        now = datetime.now(timezone.utc)
        token = jwt.encode(
            {"sub": user.id, "org": user.org_id, "type": "access", "iat": now,
             "exp": now + timedelta(minutes=60)},
            "test-secret", algorithm="HS256",
        )
        client.cookies.set(COOKIE_NAME, token)
        try:
            yield
        finally:
            client.cookies.clear()

    return _ctx()


@pytest.mark.asyncio
async def test_agents_page_jobs_control_owner_only(auth_client, test_db_session, test_org, test_user):
    """Agents page stepper shows for org owners; plain members are denied."""
    from aios.db.models import OrganizationMembership

    async with _dashboard_cookie(auth_client, test_user):
        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        assert 'id="jobs-value"' not in page.text
        denied = await auth_client.post(
            "/dashboard/admin/runtime", data={"worker_max_jobs": "7"}, follow_redirects=False,
            headers={"referer": "http://test/dashboard/agents"},
        )
        assert denied.status_code == 403

        test_db_session.add(OrganizationMembership(user_id=test_user.id, org_id=test_org.id, role="owner"))
        await test_db_session.commit()

        page = await auth_client.get("/dashboard/agents")
        assert page.status_code == 200
        assert 'id="jobs-value"' in page.text
        assert 'id="jobs-up"' in page.text and 'id="jobs-down"' in page.text

        saved = await auth_client.post(
            "/dashboard/admin/runtime", data={"worker_max_jobs": "7"}, follow_redirects=False,
            headers={"referer": "http://test/dashboard/agents"},
        )
        assert saved.status_code == 303

    async with db_session() as db:
        assert (await ps.get_saved_knobs(db))["worker_max_jobs"] == 7


@pytest.mark.asyncio
async def test_runtime_operator_superadmin_without_membership(auth_client, test_session, test_user):
    test_user.role = "superadmin"
    await test_session.commit()
    async with _dashboard_cookie(auth_client, test_user):
        saved = await auth_client.post(
            "/dashboard/admin/runtime", data={"worker_max_jobs": "3"}, follow_redirects=False,
            headers={"referer": "http://test/dashboard/agents"},
        )
        assert saved.status_code == 303
