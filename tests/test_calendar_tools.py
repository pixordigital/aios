"""Calendar tools are native (aios.core.schedule_service) since the
Google Calendar retirement. Behavior roundtrips live in
tests/test_schedule_tools.py; these pins guard the retirement itself:
no google client anywhere in the tool module, bad input fails closed.
"""

import inspect

import aios.tools.calendar as cal


def test_no_google_dependency_in_calendar_tool():
    src = inspect.getsource(cal)
    assert "googleapiclient" not in src
    assert "service_account" not in src
    assert "_resolve_google" not in src
    assert "internal_schedule_on_deal" not in src
    assert not hasattr(cal, "NOT_CONFIGURED")


def test_native_tools_registered():
    from aios.tools.registry import TOOL_REGISTRY

    for name in (
        "calendar_create_event",
        "calendar_list_events",
        "calendar_check_availability",
        "calendar_update_event",
        "calendar_cancel_event",
    ):
        assert name in TOOL_REGISTRY, name


async def test_bad_datetime_rejected():
    tool = cal.CalendarTool()
    tool._org_id = "org-x"
    res = await tool.run(title="X", datetime_iso="not-a-date")
    assert res["ok"] is False
    assert "datetime_iso inválido" in res["error"]
