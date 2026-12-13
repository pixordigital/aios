"""cal_booking is native since the Cal.com retirement: same tool name and
schema (SDR/Closer templates unchanged), backed by schedule_service.
Behavior roundtrips live in tests/test_schedule_tools.py; these pins
guard the retirement itself.
"""

import inspect

import aios.tools.cal_booking as cb


def test_cal_booking_registered():
    from aios.tools.registry import TOOL_REGISTRY

    assert "cal_booking" in TOOL_REGISTRY
    assert TOOL_REGISTRY["cal_booking"]["code_reference"] == "aios.tools.cal_booking.CalBookingTool"


def test_no_calcom_http_dependency():
    src = inspect.getsource(cb)
    assert "calcom-api" not in src
    assert "/v2/bookings" not in src
    assert "AIOS_CALCOM_API_KEY" not in src
    assert "internal_schedule_on_deal" not in src


async def test_book_validation_fails_closed():
    tool = cb.CalBookingTool()
    res = await tool.run(action="book", start="", attendee_name="", attendee_email="")
    assert res["ok"] is False


async def test_legacy_internal_cancel_noop():
    tool = cb.CalBookingTool()
    tool._org_id = "org-x"
    res = await tool.run(action="cancel", booking_uid="internal-deadbeef")
    assert res["ok"] is True
    assert res["provider"] == "aios_native"
