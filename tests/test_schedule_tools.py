"""Native scheduling tools (calendar / cal_booking / schedule_tasks).

Runs against the real aios.core.schedule_service on the shared test DB.
Dates are computed dynamically: slots honor min-notice + weekday work
hours (08-18 America/Sao_Paulo), so tests pick a future weekday.
"""

from datetime import datetime, timedelta

import pytest

from aios.tools.cal_booking import CalBookingTool
from aios.tools.calendar import (
    CalendarAvailabilityTool,
    CalendarCancelEventTool,
    CalendarListTool,
    CalendarTool,
    CalendarUpdateEventTool,
)
from aios.tools.schedule_tasks import (
    PersonalTaskCompleteTool,
    PersonalTaskCreateTool,
    PersonalTaskListTool,
    PersonalTaskSnoozeTool,
    PersonalTaskUpdateTool,
    ScheduleAgendaTool,
    ScheduleIsFreeTool,
    ScheduleNextFreeTool,
)

BRT = "-03:00"


def _future_weekday(days_ahead=3):
    d = (datetime.now().date() + timedelta(days=days_ahead))
    while d.weekday() >= 5 or d.weekday() == 6:
        d += timedelta(days=1)
    return d


def _iso(d, hm):
    return f"{d.isoformat()}T{hm}:00{BRT}"


def _tool(cls, org):
    t = cls()
    t._org_id = str(org.id)
    t._agent_id = "agent-test"
    return t


@pytest.mark.asyncio
async def test_create_list_availability_roundtrip(test_org):
    d = _future_weekday()
    create = _tool(CalendarTool, test_org)
    res = await create.run(title="Reunião cliente", datetime_iso=_iso(d, "10:00"), duration_min=30,
                           attendee_email="lead@x.com", attendee_name="Lead")
    assert res["ok"] is True, res
    assert res["provider"] == "aios_native"
    assert res["event_id"]
    assert res["end"].startswith(f"{d}T13:30")  # 10:30-03:00 em UTC

    lst = await _tool(CalendarListTool, test_org).run(
        time_min=_iso(d, "00:00"), time_max=_iso(d, "23:59"))
    assert lst["ok"] is True
    mine = [e for e in lst["events"] if e["event_id"] == res["event_id"]]
    assert len(mine) == 1 and mine[0]["title"] == "Reunião cliente"

    av = await _tool(CalendarAvailabilityTool, test_org).run(date=d.isoformat())
    assert av["ok"] is True
    # 10:00-03:00 == 13:00Z
    assert {"start": f"{d}T13:00:00Z", "end": f"{d}T13:30:00Z", "title": "Reunião cliente"} in av["busy"]
    assert len(av["free"]) == 2  # 08-10 and 10:30-18 BRT
    assert av["free"][0]["end"].startswith(f"{d}T13:00")
    assert av["free"][1]["start"].startswith(f"{d}T13:30")


@pytest.mark.asyncio
async def test_conflict_rejected_with_alternatives(test_org):
    d = _future_weekday()
    create = _tool(CalendarTool, test_org)
    first = await create.run(title="Call", datetime_iso=_iso(d, "11:00"), duration_min=60)
    assert first["ok"] is True, first

    clash = await create.run(title="Outra", datetime_iso=_iso(d, "11:30"), duration_min=30)
    assert clash["ok"] is False
    assert clash["error"] == "slot busy"
    assert clash["conflicts"] and clash["conflicts"][0]["title"] == "Call"
    assert clash["alternatives"]

    # unavailable/focus kinds may overlap
    focus = await create.run(title="Foco", datetime_iso=_iso(d, "11:30"), duration_min=30, kind="focus")
    assert focus["ok"] is True, focus


@pytest.mark.asyncio
async def test_update_reschedule_cancel(test_org):
    d = _future_weekday()
    create = _tool(CalendarTool, test_org)
    made = await create.run(title="Velho", datetime_iso=_iso(d, "09:00"), duration_min=30)
    assert made["ok"] is True, made
    eid = made["event_id"]

    upd = _tool(CalendarUpdateEventTool, test_org)
    res = await upd.run(event_id=eid, title="Novo título")
    assert res["ok"] is True and res["event"]["title"] == "Novo título", res

    res = await upd.run(event_id=eid, new_start_iso=_iso(d, "15:00"))
    assert res["ok"] is True, res
    assert res["event"]["start"].startswith(f"{d}T18:00")  # 15:00-03:00

    cancel = await _tool(CalendarCancelEventTool, test_org).run(event_id=eid)
    assert cancel == {"ok": True, "cancelled": eid}

    lst = await _tool(CalendarListTool, test_org).run(
        time_min=_iso(d, "00:00"), time_max=_iso(d, "23:59"))
    assert all(e["event_id"] != eid for e in lst["events"])


@pytest.mark.asyncio
async def test_bad_inputs_fail_closed(test_org):
    create = _tool(CalendarTool, test_org)
    assert (await create.run(title="X", datetime_iso="not-a-date"))["ok"] is False

    orphan = CalendarTool()  # no _org_id injected
    assert (await orphan.run(title="X", datetime_iso="2027-01-04T10:00:00-03:00"))["ok"] is False


@pytest.mark.asyncio
async def test_cal_booking_roundtrip(test_org):
    d = _future_weekday()
    tool = _tool(CalBookingTool, test_org)

    types = await tool.run("event_types")
    assert types["ok"] is True, types
    assert types["event_types"][0]["slug"] == "padrao"
    assert types["event_types"][0]["length_minutes"] == 30

    av = await tool.run("availability", start=_iso(d, "00:00"), end=_iso(d, "23:59"))
    assert av["ok"] is True, av
    assert f"{d}T13:00:00Z" in av["slots"]  # 10:00 BRT

    booked = await tool.run("book", start=_iso(d, "10:00"), attendee_name="Lead",
                            attendee_email="lead@x.com")
    assert booked["ok"] is True, booked
    assert booked["provider"] == "aios_native" and booked["status"] == "confirmed"
    assert booked["uid"]

    again = await tool.run("book", start=_iso(d, "10:00"), attendee_name="Lead2",
                           attendee_email="l2@x.com")
    assert again["ok"] is False and again["error"] == "slot taken", again
    assert again["alternatives"]

    incomplete = await tool.run("book", start=_iso(d, "12:00"))
    assert incomplete["ok"] is False

    cancelled = await tool.run("cancel", booking_uid=booked["uid"])
    assert cancelled["ok"] is True and cancelled["cancelled"] == booked["uid"]

    rebooked = await tool.run("book", start=_iso(d, "10:00"), attendee_name="Lead",
                              attendee_email="lead@x.com")
    assert rebooked["ok"] is True, rebooked

    legacy = await tool.run("cancel", booking_uid="internal-deal-123")
    assert legacy["ok"] is True and legacy["provider"] == "aios_native"


@pytest.mark.asyncio
async def test_personal_tasks_crud_and_snooze(test_org):
    d = _future_weekday()
    create = _tool(PersonalTaskCreateTool, test_org)
    made = await create.run(
        title="Preparar proposta", due_iso=_iso(d, "17:00"), remind_iso=_iso(d, "09:00"),
        notes="levar números", priority=1,
        block_start_iso=_iso(d, "14:00"), block_end_iso=_iso(d, "15:00"))
    assert made["ok"] is True, made
    tid = made["task"]["id"]
    assert made["task"]["status"] == "open" and made["task"]["priority"] == 1

    lst = await _tool(PersonalTaskListTool, test_org).run()
    assert lst["ok"] is True
    assert any(t["id"] == tid for t in lst["tasks"])

    busy = await _tool(ScheduleIsFreeTool, test_org).run(start_iso=_iso(d, "14:30"), duration_min=30)
    assert busy["ok"] is True and busy["free"] is False, busy
    assert busy["alternatives"]

    free = await _tool(ScheduleIsFreeTool, test_org).run(start_iso=_iso(d, "16:00"), duration_min=30)
    assert free["free"] is True

    upd = await _tool(PersonalTaskUpdateTool, test_org).run(task_id=tid, title="Proposta final", priority=2)
    assert upd["ok"] is True and upd["task"]["title"] == "Proposta final" and upd["task"]["priority"] == 2

    snoozed = await _tool(PersonalTaskSnoozeTool, test_org).run(
        task_id=tid, remind_iso=_iso(d + timedelta(days=1), "09:00"))
    assert snoozed["ok"] is True, snoozed
    assert snoozed["task"]["remind_at"].startswith((d + timedelta(days=1)).isoformat())

    done = await _tool(PersonalTaskCompleteTool, test_org).run(task_id=tid)
    assert done["ok"] is True and done["task"]["status"] == "done"

    lst2 = await _tool(PersonalTaskListTool, test_org).run()
    assert all(t["id"] != tid for t in lst2["tasks"])


@pytest.mark.asyncio
async def test_agenda_and_next_free(test_org):
    d = _future_weekday()
    made = await _tool(CalendarTool, test_org).run(title="Daily", datetime_iso=_iso(d, "09:30"), duration_min=30)
    assert made["ok"] is True, made

    ag = await _tool(ScheduleAgendaTool, test_org).run(date=d.isoformat())
    assert ag["ok"] is True, ag
    assert any(e["title"] == "Daily" for e in ag["events"])
    assert ag["free_gaps"]

    nf = await _tool(ScheduleNextFreeTool, test_org).run(duration_min=30, from_iso=_iso(d, "17:00"))
    assert nf["ok"] is True and nf["slots"]


def test_all_native_tools_registered():
    from aios.tools.registry import TOOL_REGISTRY

    for name in (
        "calendar_create_event", "calendar_list_events", "calendar_check_availability",
        "calendar_update_event", "calendar_cancel_event", "cal_booking",
        "personal_task_create", "personal_task_list", "personal_task_complete",
        "personal_task_snooze", "personal_task_update",
        "schedule_is_free", "schedule_agenda", "schedule_next_free",
    ):
        assert name in TOOL_REGISTRY, name
