"""Native scheduling core: events, free/busy, tasks, event types, agent requests."""

from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest

from aios.core import schedule_service as svc

UTC = timezone.utc


def _dt(y, m, d, hh=11, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=UTC)


def _next_monday(min_days=2):
    d = date.today() + timedelta(days=min_days)
    while d.weekday() != 0:
        d += timedelta(days=1)
    return d


async def test_create_and_list_window_and_org_isolation(test_session, test_org, test_user, second_org):
    ev = await svc.create_event(
        test_session, test_org.id, title="Reunião", start_at=_dt(2030, 1, 7, 11),
        end_at=_dt(2030, 1, 7, 12), owner_user_id=test_user.id,
        attendees=[{"name": "Ana", "email": "ana@x.com"}],
    )
    await test_session.commit()
    await test_session.refresh(ev)
    assert ev.start_at == datetime(2030, 1, 7, 11)  # aware in -> naive UTC stored

    rows = await svc.list_events(test_session, test_org.id, _dt(2030, 1, 7), _dt(2030, 1, 8),
                                 owner_user_id=test_user.id)
    assert len(rows) == 1
    assert rows[0]["title"] == "Reunião"
    assert rows[0]["start"] == datetime(2030, 1, 7, 11)
    assert rows[0]["event_id"] == ev.id

    assert await svc.list_events(test_session, second_org.id, _dt(2030, 1, 7), _dt(2030, 1, 8)) == []
    assert await svc.get_event(test_session, second_org.id, ev.id) is None

    with pytest.raises(ValueError):
        await svc.create_event(test_session, test_org.id, title="  ",
                               start_at=_dt(2030, 1, 7, 11), end_at=_dt(2030, 1, 7, 12))
    with pytest.raises(ValueError):
        await svc.create_event(test_session, test_org.id, title="x",
                               start_at=_dt(2030, 1, 7, 12), end_at=_dt(2030, 1, 7, 11))


async def test_reminders_materialized_and_cancel(test_session, test_org):
    now = datetime.now(UTC)
    ev = await svc.create_event(
        test_session, test_org.id, title="Future",
        start_at=now + timedelta(hours=3), end_at=now + timedelta(hours=4),
        reminder_offsets_min=(60, 10), channels=("slack", "email"),
    )
    ev_id = ev.id
    await test_session.commit()
    due = await svc.due_reminders(test_session, test_org.id, now + timedelta(hours=5))
    assert len(due["events"]) == 2
    reminder_ids = [r.id for r, _ in due["events"]]
    assert await svc.mark_event_reminder_sent(test_session, reminder_ids[0]) is True
    due2 = await svc.due_reminders(test_session, test_org.id, now + timedelta(hours=5))
    assert len(due2["events"]) == 1

    assert await svc.cancel_event(test_session, test_org.id, ev_id) is True
    assert (await svc.get_event(test_session, test_org.id, ev_id)).status == "cancelled"
    assert await svc.cancel_event(test_session, test_org.id, "missing") is False


async def test_recurrence_weekly_and_cap(test_session, test_org):
    ev = await svc.create_event(
        test_session, test_org.id, title="Semanal",
        start_at=_dt(2030, 1, 7, 11), end_at=_dt(2030, 1, 7, 12),
        recurrence={"freq": "weekly", "interval": 1, "count": 3, "until": None},
    )
    await test_session.commit()
    rows = await svc.list_events(test_session, test_org.id, _dt(2030, 1, 1), _dt(2030, 2, 1))
    assert [r["start"].day for r in rows] == [7, 14, 21]
    ev_id = ev.id
    await test_session.refresh(ev)
    assert ev_id

    fake = SimpleNamespace(start_at=datetime(2030, 1, 1, 11), end_at=datetime(2030, 1, 1, 12),
                           recurrence={"freq": "daily", "interval": 1, "count": None, "until": None})
    occ = svc.expand_recurrence(fake, datetime(2030, 1, 1), datetime(2033, 1, 1))
    assert len(occ) == 500


async def test_reschedule_preserves_duration(test_session, test_org):
    ev = await svc.create_event(test_session, test_org.id, title="Move",
                                start_at=_dt(2030, 1, 7, 11), end_at=_dt(2030, 1, 7, 12, 30))
    ev_id = ev.id
    moved = await svc.reschedule_event(test_session, test_org.id, ev_id, _dt(2030, 1, 8, 14))
    assert moved.start_at == datetime(2030, 1, 8, 14)
    assert moved.end_at == datetime(2030, 1, 8, 15, 30)


async def test_freebusy_task_block_and_open_for_agents_excluded(test_session, test_org, test_user):
    await svc.create_event(test_session, test_org.id, title="Busy", owner_user_id=test_user.id,
                           start_at=_dt(2030, 1, 7, 11), end_at=_dt(2030, 1, 7, 12))
    await svc.create_event(test_session, test_org.id, title="Open", owner_user_id=test_user.id,
                           kind="open_for_agents", start_at=_dt(2030, 1, 7, 12),
                           end_at=_dt(2030, 1, 7, 13))
    await svc.create_task(test_session, test_org.id, title="Block", owner_user_id=test_user.id,
                          block_start=_dt(2030, 1, 7, 14), block_end=_dt(2030, 1, 7, 15))
    await test_session.commit()
    busy = await svc.busy_ranges(test_session, test_org.id, _dt(2030, 1, 7), _dt(2030, 1, 8),
                                 owner_user_id=test_user.id)
    assert [b[2] for b in busy] == ["Busy", "Block"]


async def test_is_free_buffer_soft_vs_hard(test_session, test_org, test_user):
    await svc.create_event(test_session, test_org.id, title="Busy", owner_user_id=test_user.id,
                           start_at=_dt(2030, 1, 7, 12), end_at=_dt(2030, 1, 7, 13))
    await test_session.commit()
    soft = await svc.is_free(test_session, test_org.id, _dt(2030, 1, 7, 10, 30),
                             _dt(2030, 1, 7, 11, 30), owner_user_id=test_user.id,
                             buffer_after_min=60)
    assert soft["free"] is True
    assert soft["soft_buffer_conflict"] is True
    assert soft["conflicts"] == []

    hard = await svc.is_free(test_session, test_org.id, _dt(2030, 1, 7, 11, 30),
                             _dt(2030, 1, 7, 12, 30), owner_user_id=test_user.id,
                             buffer_after_min=60)
    assert hard["free"] is False
    assert hard["conflicts"][0]["title"] == "Busy"
    assert hard["conflicts"][0]["source"] == "event"


async def test_next_free_slots_skips_busy_and_work_hours(test_session, test_org, test_user):
    from_dt = datetime.combine(date.today() + timedelta(days=1), time(11, 0))  # 08:00 São Paulo
    await svc.create_event(test_session, test_org.id, title="Morning", owner_user_id=test_user.id,
                           start_at=from_dt, end_at=from_dt + timedelta(hours=1))
    await test_session.commit()
    slots = await svc.next_free_slots(test_session, test_org.id, 30, from_dt,
                                      owner_user_id=test_user.id, count=2)
    assert slots[0] == from_dt + timedelta(hours=1)
    assert slots[1] == from_dt + timedelta(hours=1, minutes=15)
    # 08:00 local grid only: all slots between 11:00 and 20:00 UTC (08-18 local end)
    assert all(11 <= s.hour or (s.hour == 20 and s.minute == 0) for s in slots)


async def test_event_type_slots_buffer_and_min_notice(test_session, test_org, test_user):
    monday = _next_monday()
    et = await svc.create_event_type(
        test_session, test_org.id, slug="call", title="Call", owner_user_id=test_user.id,
        duration_min=30, slot_interval_min=15, buffer_after_min=30, min_notice_min=60,
        max_advance_days=30,
    )
    with pytest.raises(ValueError, match="slug taken"):
        await svc.create_event_type(test_session, test_org.id, slug="call", title="Dup")
    # busy 08:30-09:00 local = 11:30-12:00 UTC
    await svc.create_event(test_session, test_org.id, title="Busy", owner_user_id=test_user.id,
                           start_at=datetime.combine(monday, time(11, 30)),
                           end_at=datetime.combine(monday, time(12, 0)))
    await test_session.commit()
    got = await svc.get_event_type(test_session, test_org.id, "call")
    assert got is not None and got.id == et.id
    assert (await svc.get_event_type(test_session, test_org.id, et.id)).slug == "call"

    slots = await svc.slots_for_event_type(test_session, got, monday)
    assert slots, "expected slots on a future Monday"
    # 08:00 local slot (11:00 UTC) +30m +30m buffer hits the 11:30 busy block.
    assert datetime.combine(monday, time(11, 0)) not in slots
    assert slots[0] == datetime.combine(monday, time(12, 0))


async def test_task_crud_snooze_complete_remind(test_session, test_org, test_user):
    past = datetime.now(UTC) - timedelta(hours=1)
    task = await svc.create_task(test_session, test_org.id, title="Ligar",
                                 owner_user_id=test_user.id, remind_at=past)
    task_id = task.id
    await test_session.commit()

    listed = await svc.list_tasks(test_session, test_org.id, owner_user_id=test_user.id)
    assert [t.id for t in listed] == [task_id]

    due = await svc.due_reminders(test_session, test_org.id, datetime.now(UTC))
    assert [t.id for t in due["tasks"]] == [task_id]
    assert await svc.mark_task_reminded(test_session, task_id, datetime.now(UTC)) is True
    due2 = await svc.due_reminders(test_session, test_org.id, datetime.now(UTC))
    assert due2["tasks"] == []

    snoozed = await svc.snooze_task(test_session, test_org.id, task_id,
                                    datetime.now(UTC) + timedelta(hours=2))
    assert snoozed.remind_sent_at is None
    done = await svc.complete_task(test_session, test_org.id, task_id)
    assert done.status == "done"
    assert await svc.get_task(test_session, test_org.id, task_id) is not None


async def test_schedule_request_validation_and_expire(test_session, test_org, test_user):
    with pytest.raises(ValueError, match="missing: reason"):
        await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                          reason="", decision_needed="x")
    with pytest.raises(ValueError, match="missing: reason, decision_needed"):
        await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                          reason=" ", decision_needed="")
    with pytest.raises(ValueError):
        await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                          reason="r", decision_needed="d", duration_min=999)

    req = await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                            requesting_agent_id="agent-1", reason="Cobrança",
                                            decision_needed="Aprovar desconto", duration_min=30)
    assert req.status == "proposed"
    assert req.proposed_start is not None and req.proposed_end is not None
    assert req.expires_at is not None
    req_id = req.id
    await test_session.commit()
    await test_session.refresh(req)
    req.expires_at = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
    await test_session.flush()
    assert await svc.expire_schedule_requests(test_session, test_org.id) == 1
    assert (await svc.list_schedule_requests(test_session, test_org.id))[0].id == req_id


async def test_schedule_request_accept_creates_event(test_session, test_org, test_user):
    req = await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                            requesting_agent_id="agent-1", reason="Cobrança",
                                            decision_needed="Aprovar desconto",
                                            materials="Planilha anexa", duration_min=30)
    req_id = req.id
    await test_session.commit()
    decided = await svc.decide_schedule_request(test_session, test_org.id, req_id, decision="accept")
    assert decided.status == "accepted"
    assert decided.event_id
    ev = await svc.get_event(test_session, test_org.id, decided.event_id)
    assert ev is not None
    assert ev.title == "Aprovar desconto"
    assert "Planilha anexa" in ev.description
    assert ev.source == "agent_request"


async def test_schedule_request_slot_taken_and_counter_once(test_session, test_org, test_user):
    req = await svc.create_schedule_request(test_session, test_org.id, owner_user_id=test_user.id,
                                            reason="r", decision_needed="d", duration_min=30)
    req_id, proposed = req.id, req.proposed_start
    await svc.create_event(test_session, test_org.id, title="Blocker", owner_user_id=test_user.id,
                           start_at=proposed, end_at=proposed + timedelta(minutes=30))
    await test_session.commit()
    with pytest.raises(ValueError, match="slot taken"):
        await svc.decide_schedule_request(test_session, test_org.id, req_id, decision="accept")

    free_start = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=3)
    free_start = free_start.replace(hour=14, minute=0, second=0, microsecond=0)
    countered = await svc.decide_schedule_request(test_session, test_org.id, req_id,
                                                  decision="counter", new_start=free_start)
    assert countered.status == "countered" and countered.counter_count == 1
    with pytest.raises(ValueError):
        await svc.decide_schedule_request(test_session, test_org.id, req_id,
                                          decision="counter", new_start=free_start + timedelta(days=1))


async def test_agenda_day(test_session, test_org, test_user):
    monday = _next_monday()
    start_utc = datetime.combine(monday, time(14, 0))  # 11:00 São Paulo
    await svc.create_event(test_session, test_org.id, title="Agenda", owner_user_id=test_user.id,
                           start_at=start_utc, end_at=start_utc + timedelta(hours=1))
    await svc.create_task(test_session, test_org.id, title="Due hoje", owner_user_id=test_user.id,
                          due_at=start_utc)
    await test_session.commit()
    agenda = await svc.agenda_day(test_session, test_org.id, test_user.id, monday)
    assert agenda["date"] == monday.isoformat()
    assert [e["title"] for e in agenda["events"]] == ["Agenda"]
    assert [t["title"] for t in agenda["tasks_due"]] == ["Due hoje"]
    assert agenda["free_gaps"]


def test_free_gaps_pure():
    busy = [(datetime(2030, 1, 7, 11), datetime(2030, 1, 7, 12), "x")]
    gaps = svc.free_gaps(datetime(2030, 1, 7, 0), datetime(2030, 1, 8, 0), busy,
                         tz_name="America/Sao_Paulo")
    # work window 08-18 local == 11-21 UTC; busy 11-12 leaves 12-21
    assert gaps == [(datetime(2030, 1, 7, 12), datetime(2030, 1, 7, 21))]


async def test_list_events_roundtrip_reminders_and_attendees(test_session, test_org, test_user):
    """REA gapfix: list_events must round-trip reminder offsets (edit UI
    showed 'no reminder' before) and serialize attendees."""
    ev = await svc.create_event(
        test_session, test_org.id, title="Roundtrip", start_at=_dt(2030, 2, 4, 11),
        end_at=_dt(2030, 2, 4, 12), owner_user_id=test_user.id,
        attendees=[{"name": "Ana", "email": "ana@x.com", "phone": "11999"}],
        reminder_offsets_min=(1440, 60), channels=("slack", "email"),
    )
    await test_session.commit()
    rows = await svc.list_events(test_session, test_org.id, _dt(2030, 2, 4), _dt(2030, 2, 5),
                                 owner_user_id=test_user.id)
    assert len(rows) == 1
    assert rows[0]["reminder_offsets_min"] == [60, 1440]
    assert rows[0]["channels"] == ["slack", "email"]
    assert rows[0]["attendees"] == [
        {"name": "Ana", "email": "ana@x.com", "phone": "11999", "response_status": "unknown"}
    ]
    assert rows[0]["all_day"] is False
