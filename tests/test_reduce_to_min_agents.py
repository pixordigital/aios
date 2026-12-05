"""Scratch-SQLite test for scripts/reduce_to_min_agents.py (no prod)."""

import importlib
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
cli = importlib.import_module("reduce_to_min_agents")

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine  # noqa: E402

from aios.db.models import Agent, Base, ChannelConnection, Conversation, Organization  # noqa: E402


@pytest.mark.asyncio
async def test_reduce_keeps_one_active_repoints_and_archives_reversible(tmp_path):
    db_path = tmp_path / "scratch.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with factory() as s:
        s.add(Organization(id="org1", name="T", slug="t"))
        s.add(Agent(id="k", org_id="org1", name="Orchestrator Business", agent_type="custom", system_prompt="x", status="draft"))
        s.add(Agent(id="a", org_id="org1", name="Other", agent_type="custom", system_prompt="y", status="active"))
        s.add(ChannelConnection(id="c1", org_id="org1", channel_type="web", agent_id="a"))
        s.add(Conversation(id="cv", org_id="org1", channel="web", agent_id="a"))
        await s.commit()

    @asynccontextmanager
    async def sf():
        async with factory() as sess:
            yield sess

    backup = tmp_path / "before.json"

    # dry-run: no changes, snapshot written
    res = await cli.reduce("org1", "Orchestrator Business", backup, False, session_factory=sf)
    assert res["dry_run"] is True and res["would_keep"] == "k" and res["would_archive"] == 1

    async with factory() as s:
        assert (await s.get(Agent, "a")).status == "active"
        assert (await s.get(ChannelConnection, "c1")).agent_id == "a"

    # apply
    res = await cli.reduce("org1", "Orchestrator Business", backup, True, session_factory=sf)
    assert res["applied"] is True and res["kept"] == "k" and res["archived"] == 1

    async with factory() as s:
        # kept NOT force-activated; only deploy_and_verify may set active
        assert (await s.get(Agent, "k")).status == "draft"
        assert (await s.get(Agent, "a")).status == "archived"
        assert (await s.get(ChannelConnection, "c1")).agent_id == "k"
        conv = (await s.execute(select(Conversation).where(Conversation.id == "cv"))).scalar_one()
        assert conv.agent_id == "k"

    # snapshot records ORIGINAL statuses + ids for reversal (nothing deleted)
    snap = backup.read_text()
    assert '"id": "a"' in snap and '"status": "active"' in snap and '"name": "Other"' in snap

    await engine.dispose()
