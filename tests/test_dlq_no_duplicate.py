"""Regression: DLQ retry must reuse stable id to avoid duplicate rows."""

from contextlib import asynccontextmanager

import pytest
from sqlalchemy import func, select

import aios.core.dead_letter as dlq_mod
from aios.db.backend import db_session
from aios.db.models import DeadLetter


@pytest.mark.asyncio
async def test_write_dlq_retry_reuses_same_id(monkeypatch):
    seen_org_ids = []
    added_ids = []

    class FakeBackend:
        def __init__(self, fail_commit):
            self.fail_commit = fail_commit

        def add(self, obj):
            added_ids.append(obj.id)

        async def commit(self):
            if self.fail_commit:
                raise RuntimeError("simulated commit failure")

        async def rollback(self):
            pass

    @asynccontextmanager
    async def fake_db_session(org_id=None):
        seen_org_ids.append(org_id)
        yield FakeBackend(fail_commit=len(seen_org_ids) == 1)

    monkeypatch.setattr(dlq_mod, "db_session", fake_db_session)

    eid = await dlq_mod.write_dlq(
        direction="outbound",
        channel_type="whatsapp",
        job_name="aios.core.delivery.deliver_message",
        payload={"args": ["ch1"]},
        error="boom",
        org_id="org-1",
        channel_connection_id="ch1",
        conversation_id="conv1",
    )

    assert seen_org_ids == ["org-1", "org-1"]
    assert len(added_ids) == 2
    assert added_ids[0] == added_ids[1]
    assert eid == added_ids[0]


@pytest.mark.asyncio
async def test_write_dlq_retry_does_not_create_duplicate_rows(monkeypatch):
    """Ambiguous commit: first commit raises after persisting, retry must not duplicate."""
    real_db_session = db_session
    calls = {"n": 0}

    @asynccontextmanager
    async def flaky_db_session(org_id=None):
        calls["n"] += 1
        async with real_db_session(org_id=org_id) as db:
            if calls["n"] == 1:
                orig_commit = db.commit

                async def commit_then_raise():
                    await orig_commit()
                    raise RuntimeError("ambiguous commit failure")

                db.commit = commit_then_raise  # type: ignore[method-assign]
            yield db

    monkeypatch.setattr(dlq_mod, "db_session", flaky_db_session)

    eid = await dlq_mod.write_dlq(
        direction="inbound",
        channel_type="telegram",
        job_name="aios.tasks.jobs.process_inbound",
        payload={"args": ["telegram", "ch2", "conv2", "hi"]},
        error="ambiguous",
        org_id=None,
        channel_connection_id="ch2",
        conversation_id=None,
    )

    assert eid is not None
    async with real_db_session() as db:
        rows = (await db.execute(select(DeadLetter).where(DeadLetter.id == eid))).scalars().all()
        count = (await db.execute(select(func.count()).select_from(DeadLetter).where(DeadLetter.id == eid))).scalar_one()
    assert len(rows) == 1
    assert count == 1
    assert rows[0].channel_type == "telegram"
    assert rows[0].error == "ambiguous"
