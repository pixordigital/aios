"""Public booking page (/book/{slug}) — unauthenticated native replacement
for the Cal.com hosted page. Router is mounted on a throwaway app here;
aios/main.py registration is owned by the integration step."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from aios.db.models import CalendarEvent, EventAttendee, ScheduleEventType

SLUG = "intro-call"


@pytest_asyncio.fixture(loop_scope="function")
async def seeded_event_type(test_db_session, test_org, test_user):
    et = ScheduleEventType(
        org_id=test_org.id,
        owner_user_id=test_user.id,
        slug=SLUG,
        title="Intro Call",
        description="Quick intro",
        duration_min=30,
        slot_interval_min=30,
        min_notice_min=0,
        timezone="America/Sao_Paulo",
        working_hours={},
        enabled=True,
    )
    test_db_session.add(et)
    await test_db_session.commit()
    await test_db_session.refresh(et)
    return et


@pytest_asyncio.fixture(loop_scope="function")
async def book_client(test_db_session):
    from fastapi import FastAPI

    from aios.api.ratelimit import limiter
    from aios.api.schedule import public_booking_router
    from aios.db.backend import get_db_backend
    from aios.db.backends.sqlalchemy_backend import SQLAlchemyBackend

    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(public_booking_router)
    backend = SQLAlchemyBackend(test_db_session)

    async def _get_db_backend():
        yield backend

    app.dependency_overrides[get_db_backend] = _get_db_backend
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _first_slots(client, count=2):
    """First `count` (date_iso, slot_utc_iso) pairs on upcoming weekdays (SP tz)."""
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    found = []
    for offset in range(1, 12):
        day = today + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        resp = await client.get(f"/book/{SLUG}/slots?date={day.isoformat()}&tz=UTC")
        assert resp.status_code == 200, resp.text
        for slot in resp.json()["slots"]:
            found.append((day.isoformat(), slot["start_iso_utc"]))
        if len(found) >= count:
            return found
    return found


async def _book(client, slot_utc, email="ana@example.com"):
    return await client.post(f"/book/{SLUG}", json={
        "name": "Ana Silva", "email": email, "start_iso": slot_utc,
        "timezone": "America/Sao_Paulo", "phone": "+5511999999999",
        "notes": "primeira conversa",
    })


@pytest.mark.asyncio
async def test_page_slots_booking_and_double_book_409(
    book_client, seeded_event_type, test_db_session, test_org
):
    resp = await book_client.get(f"/book/{SLUG}")
    assert resp.status_code == 200, resp.text
    assert "Intro Call" in resp.text
    assert "noindex" in resp.text
    assert 'id="days"' in resp.text

    slots = await _first_slots(book_client, count=2)
    assert len(slots) >= 2
    _, slot_utc = slots[0]

    bad = await _book(book_client, slot_utc, email="not-an-email")
    assert bad.status_code == 422, bad.text

    booked = await _book(book_client, slot_utc)
    assert booked.status_code == 200, booked.text
    body = booked.json()
    assert body["ok"] is True
    assert body["manage_url"].startswith(f"/book/{SLUG}/manage/")

    ev = (await test_db_session.execute(
        select(CalendarEvent).where(CalendarEvent.org_id == test_org.id)
    )).scalars().first()
    assert ev is not None
    assert ev.source == "booking_link"
    assert ev.title.startswith("Intro Call")
    att = (await test_db_session.execute(
        select(EventAttendee).where(EventAttendee.event_id == ev.id)
    )).scalars().first()
    assert att is not None and att.email == "ana@example.com"

    # booked slot disappears from the public slot list
    remaining = await _first_slots(book_client, count=1)
    assert all(s != slot_utc for _, s in remaining)

    # double-booking the same slot is a hard conflict
    dupe = await _book(book_client, slot_utc, email="bob@example.com")
    assert dupe.status_code == 409, dupe.text


@pytest.mark.asyncio
async def test_manage_reschedule_cancel_and_tampered_token(
    book_client, seeded_event_type, test_db_session, test_org
):
    slots = await _first_slots(book_client, count=2)
    assert len(slots) >= 2
    _, slot_a = slots[0]
    _, slot_b = slots[1]

    booked = await _book(book_client, slot_a)
    assert booked.status_code == 200, booked.text
    manage_url = booked.json()["manage_url"]
    token = booked.json()["manage_token"]

    page = await book_client.get(manage_url)
    assert page.status_code == 200, page.text
    assert "Intro Call" in page.text

    # tampered token rejected on both page and action
    tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
    resp = await book_client.get(f"/book/{SLUG}/manage/{tampered}")
    assert resp.status_code == 403, resp.text
    resp = await book_client.post(
        f"/book/{SLUG}/manage/{tampered}", json={"action": "cancel"})
    assert resp.status_code == 403, resp.text

    # reschedule to the second slot
    resp = await book_client.post(manage_url, json={
        "action": "reschedule", "start_iso": slot_b})
    assert resp.status_code == 200, resp.text
    ev = (await test_db_session.execute(
        select(CalendarEvent).where(CalendarEvent.org_id == test_org.id)
    )).scalars().first()
    expected = datetime.fromisoformat(slot_b.replace("Z", "+00:00")).replace(tzinfo=None)
    assert ev.start_at.replace(tzinfo=None) == expected

    # cancel via manage token
    resp = await book_client.post(manage_url, json={"action": "cancel"})
    assert resp.status_code == 200, resp.text
    await test_db_session.refresh(ev)
    assert ev.status == "cancelled"


@pytest.mark.asyncio
async def test_unknown_slug_generic_404(book_client, seeded_event_type):
    assert (await book_client.get("/book/does-not-exist")).status_code == 404
    assert (await book_client.get(
        "/book/does-not-exist/slots?date=2030-06-03&tz=UTC")).status_code == 404
    resp = await book_client.post("/book/does-not-exist", json={
        "name": "Ana", "email": "ana@example.com",
        "start_iso": "2030-06-03T14:00:00Z", "timezone": "UTC",
    })
    assert resp.status_code == 404, resp.text


@pytest.mark.asyncio
async def test_booked_slot_naive_utc_roundtrip(book_client, seeded_event_type):
    slots = await _first_slots(book_client, count=1)
    assert slots
    slot_utc = slots[0][1]
    assert slot_utc.endswith("Z")
    booked = await _book(book_client, slot_utc)
    assert booked.status_code == 200, booked.text
    assert booked.json()["start_iso"] == slot_utc


async def _pixor_org(test_db_session):
    from aios.db.models import Organization, OrganizationMembership, User

    org = Organization(name="Pixor", slug="pixor")
    test_db_session.add(org)
    await test_db_session.commit()
    await test_db_session.refresh(org)
    owner = User(email="owner@pixor.test", hashed_password="x", org_id=org.id, role="admin")
    test_db_session.add(owner)
    await test_db_session.commit()
    await test_db_session.refresh(owner)
    test_db_session.add(OrganizationMembership(user_id=owner.id, org_id=org.id, role="owner"))
    await test_db_session.commit()
    return org, owner


def _next_weekday(days_ahead=2):
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date()
    d = today + timedelta(days=days_ahead)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


@pytest.mark.asyncio
async def test_pixor_booking_page_seeds_type_and_pending_flow(book_client, test_db_session, monkeypatch):
    from aios.core import meet as meet_core
    from aios.core import schedule_service as svc
    from aios.db.models import ScheduleRequest
    from sqlalchemy import select

    pixor, owner = await _pixor_org(test_db_session)
    client = book_client

    # Cal-style page auto-seeds the pixor event type on first visit
    resp = await client.get("/book/pixor-videochamada")
    assert resp.status_code == 200, resp.text
    assert "Enviar pedido" in resp.text

    day = _next_weekday()
    resp = await client.get(f"/book/pixor-videochamada/slots?date={day.isoformat()}&tz=UTC")
    assert resp.status_code == 200, resp.text
    slots = resp.json()["slots"]
    assert slots, resp.text
    slot_iso = slots[0]["start_iso_utc"]

    # Submit -> pending request through PA (no direct event)
    resp = await client.post("/book/pixor-videochamada", json={
        "name": "Cliente Teste", "email": "cliente@teste.com",
        "start_iso": slot_iso, "timezone": "UTC",
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True and body["pending"] is True, body
    req = (await test_db_session.execute(
        select(ScheduleRequest).where(ScheduleRequest.id == body["request_id"])
    )).scalars().first()
    assert req is not None and str(req.org_id) == str(pixor.id)
    assert (req.extra_data or {}).get("meeting") is True
    assert (req.extra_data or {}).get("client_email") == "cliente@teste.com"
    n_events = (await test_db_session.execute(
        select(CalendarEvent).where(CalendarEvent.org_id == str(pixor.id))
    )).scalars().all()
    assert n_events == []

    # Pending request reserves the slot: no longer offered, direct re-submit busy
    resp = await client.get(f"/book/pixor-videochamada/slots?date={day.isoformat()}&tz=UTC")
    offered = [s["start_iso_utc"] for s in resp.json()["slots"]]
    assert slot_iso not in offered
    resp = await client.post("/book/pixor-videochamada", json={
        "name": "Outro Cliente", "email": "outro@teste.com",
        "start_iso": slot_iso, "timezone": "UTC",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is False and resp.json()["free"] is False, resp.json()
    assert resp.json()["alternatives"]

    # Status token: proposed before accept
    resp = await client.get(body["status_url"])
    assert resp.json()["status"] == "proposed", resp.text

    # Owner accepts via PA decide path -> event + AIOS link, status flips
    async def _fake_link(db, org_id, **kw):
        return ("https://aios.test/meet/room-1?t=fake", "room-1", "aios_meet")

    monkeypatch.setattr(meet_core, "create_link_for_event", _fake_link)
    decided = await svc.decide_schedule_request(
        test_db_session, str(pixor.id), body["request_id"], decision="accept",
        owner_user_id=str(owner.id),
    )
    await test_db_session.commit()
    assert decided.status == "accepted"

    resp = await client.get(body["status_url"])
    data = resp.json()
    assert data["status"] == "accepted" and data["meeting_url"] == "https://aios.test/meet/room-1?t=fake", data
