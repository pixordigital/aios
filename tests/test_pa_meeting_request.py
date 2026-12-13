"""Client meeting request via PA flow: availability-first, owner decides,
accept creates event with AIOS Meet link, client confirmed on same channel.
"""

from datetime import UTC, datetime, timedelta

import pytest

FAKE_LINK = "https://aios.test/meet/room-x?t=fake"
GUEST_ID = "guest-1234"


async def _owner(test_org, test_session, email="pa-owner@example.com"):
    from aios.db.models import OrganizationMembership, User

    owner = User(email=email, hashed_password="x", org_id=test_org.id, role="admin")
    test_session.add(owner)
    await test_session.commit()
    await test_session.refresh(owner)
    test_session.add(OrganizationMembership(user_id=owner.id, org_id=test_org.id, role="owner"))
    await test_session.commit()
    return owner


def _future_slot(days=3, hour=14):
    start = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=days)
    return start.replace(hour=hour, minute=0, second=0, microsecond=0)


def _client_agent_tool():
    from aios.tools.schedule_requests import RequestOwnerTimeTool

    tool = RequestOwnerTimeTool()
    tool._agent_id = "front-agent"
    tool._actor_user_id = GUEST_ID  # web guest / WhatsApp contact external_id
    return tool


@pytest.mark.asyncio
async def test_pinned_busy_slot_returns_alternatives_without_creating(test_org, test_session):
    from aios.core import schedule_service as svc
    from aios.tools.schedule_requests import ScheduleListRequestsTool

    owner = await _owner(test_org, test_session)
    busy_start = _future_slot()
    await svc.create_event(
        test_session, test_org.id, title="Blocker secreto",
        start_at=busy_start, end_at=busy_start + timedelta(minutes=30),
        owner_user_id=owner.id,
    )
    await test_session.commit()

    tool = _client_agent_tool()
    tool._org_id = test_org.id
    res = await tool.run(
        reason="cliente quer reunião com o dono",
        decision_needed="confirmar reunião",
        duration_min=30,
        proposed_start_iso=busy_start.isoformat(),
        meeting=True,
        client_name="Cliente X",
    )
    assert res["ok"] is False, res
    assert res["free"] is False
    assert res["alternatives"], res
    assert "Blocker" not in str(res)  # no owner-agenda titles leak to client agent

    secretary = ScheduleListRequestsTool()
    secretary._org_id = test_org.id
    listed = await secretary.run(status="proposed")
    assert listed["requests"] == []  # nothing created on busy


@pytest.mark.asyncio
async def test_meeting_request_accept_creates_event_with_meet_link_and_notifies(
    test_org, test_session, monkeypatch
):
    from aios.core import schedule_service as svc
    from aios.db.models import Conversation
    from aios.tools.schedule_requests import ScheduleDecideRequestTool

    owner = await _owner(test_org, test_session, email="pa-owner2@example.com")
    conv = Conversation(
        org_id=test_org.id, channel="web", channel_connection_id="conn-1",
        external_id=GUEST_ID,
    )
    test_session.add(conv)
    await test_session.commit()

    async def fake_meet(db, org_id, *, title="", event_id=None, end_at=None, provider=""):
        ev = await svc.get_event(db, org_id, event_id)
        assert ev is not None
        await svc.update_event(db, org_id, event_id, meeting_url=FAKE_LINK)
        return FAKE_LINK, "room-x", "aios_meet"

    monkeypatch.setattr("aios.core.meet.create_link_for_event", fake_meet)

    sent = []

    async def fake_deliver(ctx, conn_id, conv_id, text, extra_data="{}"):
        sent.append((conn_id, conv_id, text, extra_data))

    monkeypatch.setattr("aios.core.delivery.deliver_message", fake_deliver)

    tool = _client_agent_tool()
    tool._org_id = test_org.id
    start = _future_slot(days=4)
    created = await tool.run(
        reason="cliente quer reunião com o dono",
        decision_needed="confirmar reunião por vídeo",
        duration_min=30,
        proposed_start_iso=start.isoformat(),
        meeting=True,
        client_name="Cliente X",
    )
    assert created["ok"] is True, created
    assert created["meeting"] is True
    assert created["status"] == "proposed"  # pending owner, never auto-booked
    assert created["proposed_start"].startswith(start.isoformat()[:16])

    decider = ScheduleDecideRequestTool()
    decider._org_id = test_org.id
    decided = await decider.run(request_id=created["request_id"], decision="accept")
    assert decided["ok"] is True, decided
    assert decided["status"] == "accepted"
    assert decided["meeting_url"] == FAKE_LINK
    assert decided["client_notified"] is True
    assert sent and FAKE_LINK in sent[0][2]
    assert sent[0][1] == conv.id

    ev = await svc.get_event(test_session, test_org.id, decided["event_id"])
    assert ev is not None
    assert ev.meeting_url == FAKE_LINK
    assert ev.kind == "meeting"


def test_pa_template_wires_meeting_flow():
    from aios.templates import TEMPLATES

    tpl = TEMPLATES["personal_assistant"]
    assert "request_owner_time" in tpl["tools"]
    prompt = tpl["system_prompt"]
    assert "meeting=True" in prompt
    assert "proposed_start_iso" in prompt
    assert "AIOS Meet" in prompt


@pytest.mark.asyncio
async def test_duplicate_meeting_request_returns_existing(test_org, test_session):
    from aios.db.models import ScheduleRequest
    from sqlalchemy import func, select

    owner = await _owner(test_org, test_session, email="pa-dup@example.com")
    slot = _future_slot(days=4, hour=10)
    tool = _client_agent_tool()
    tool._org_id = test_org.id

    async def _ask():
        return await tool.run(
            reason="cliente quer reunião", decision_needed="confirmar",
            duration_min=30, proposed_start_iso=slot.isoformat(),
            meeting=True, client_name="Cliente X",
        )

    first = await _ask()
    assert first["ok"] is True and not first.get("duplicate"), first
    second = await _ask()
    assert second["ok"] is True and second.get("duplicate") is True, second
    assert second["request_id"] == first["request_id"]
    n = (await test_session.execute(
        select(func.count()).select_from(ScheduleRequest).where(ScheduleRequest.org_id == test_org.id)
    )).scalar_one()
    assert n == 1


@pytest.mark.asyncio
async def test_meeting_request_daily_cap_per_client(test_org, test_session):
    from aios.core import schedule_service as svc

    owner = await _owner(test_org, test_session, email="pa-cap@example.com")
    base = _future_slot(days=5, hour=9)
    for i in range(5):
        await svc.create_schedule_request(
            test_session, test_org.id, owner_user_id=owner.id,
            reason="spam", decision_needed="confirmar", duration_min=30,
            proposed_start=base + timedelta(hours=i),
            extra_data={"meeting": True, "client_external_id": GUEST_ID},
        )
    await test_session.commit()

    tool = _client_agent_tool()
    tool._org_id = test_org.id
    res = await tool.run(
        reason="cliente quer reunião", decision_needed="confirmar",
        duration_min=30, proposed_start_iso=(base + timedelta(hours=9)).isoformat(),
        meeting=True, client_name="Cliente X",
    )
    assert res["ok"] is False and "limite" in res["error"], res


@pytest.mark.asyncio
async def test_duplicate_meeting_request_tz_aware_slot(test_org, test_session):
    """Agent may send ISO with offset (-03:00); stored rows are UTC-naive.
    Dedupe must still match (prod asyncpg rejects aware==naive compares)."""
    from aios.db.models import ScheduleRequest
    from sqlalchemy import func, select

    owner = await _owner(test_org, test_session, email="pa-tz@example.com")
    slot = _future_slot(days=6, hour=15)  # naive UTC
    tool = _client_agent_tool()
    tool._org_id = test_org.id

    first = await tool.run(
        reason="cliente quer reunião", decision_needed="confirmar",
        duration_min=30, proposed_start_iso=slot.isoformat(),
        meeting=True, client_name="Cliente X",
    )
    assert first["ok"] is True, first
    from datetime import timezone as _tz

    aware_iso = slot.replace(tzinfo=UTC).astimezone(_tz(timedelta(hours=-3))).isoformat()
    assert aware_iso.endswith("-03:00")
    second = await tool.run(
        reason="cliente quer reunião", decision_needed="confirmar",
        duration_min=30, proposed_start_iso=aware_iso,
        meeting=True, client_name="Cliente X",
    )
    assert second["ok"] is True and second.get("duplicate") is True, second
    assert second["request_id"] == first["request_id"]
    n = (await test_session.execute(
        select(func.count()).select_from(ScheduleRequest).where(ScheduleRequest.org_id == test_org.id)
    )).scalar_one()
    assert n == 1
