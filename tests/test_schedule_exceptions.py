"""Per-occurrence exceptions for recurring calendar events."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from aios.core import schedule_service as svc
from aios.db.models import CalendarEvent

UTC = timezone.utc
OCC = [datetime(2030, 1, d, 11) for d in (7, 14, 21, 28)]  # naive UTC starts
WIN_S = datetime(2030, 1, 1)
WIN_E = datetime(2030, 2, 15)


async def _series(test_session, test_org, test_user=None):
    ev = await svc.create_event(
        test_session, test_org.id, title="Semanal",
        start_at=datetime(2030, 1, 7, 11, tzinfo=UTC),
        end_at=datetime(2030, 1, 7, 12, tzinfo=UTC),
        owner_user_id=(test_user.id if test_user else ""),
        attendees=[{"name": "Ana", "email": "ana@x.com"}],
        recurrence={"freq": "weekly", "interval": 1, "count": 4, "until": None},
    )
    await test_session.commit()
    return ev


async def _list(test_session, test_org):
    return await svc.list_events(test_session, test_org.id, WIN_S, WIN_E)


def test_expand_recurrence_skip_starts():
    fake = SimpleNamespace(
        start_at=datetime(2030, 1, 7, 11), end_at=datetime(2030, 1, 7, 12),
        recurrence={"freq": "weekly", "interval": 1, "count": 4, "until": None})
    assert [s.day for s, _ in svc.expand_recurrence(fake, WIN_S, WIN_E)] == [7, 14, 21, 28]
    skipped = svc.expand_recurrence(fake, WIN_S, WIN_E, skip_starts={OCC[1]})
    assert [s.day for s, _ in skipped] == [7, 21, 28]
    # aware skip values normalize to naive UTC too
    aware = {o.replace(tzinfo=UTC) for o in OCC[:2]}
    assert [s.day for s, _ in svc.expand_recurrence(fake, WIN_S, WIN_E, skip_starts=aware)] == [21, 28]


async def test_baseline_and_edit_occurrence(test_session, test_org, test_user):
    ev = await _series(test_session, test_org, test_user)
    rows = await _list(test_session, test_org)
    assert [r["start"] for r in rows] == OCC

    exc = await svc.update_event(
        test_session, test_org.id, ev.id,
        occurrence_start=OCC[1].replace(tzinfo=UTC), title="Especial")
    await test_session.commit()
    assert exc.id != ev.id
    assert exc.exception_of_id == ev.id
    assert exc.occurrence_start == OCC[1]
    assert exc.recurrence is None
    assert exc.source == "occurrence_override"

    rows = await _list(test_session, test_org)
    assert len(rows) == 4
    assert [r["title"] for r in rows] == ["Semanal", "Especial", "Semanal", "Semanal"]
    assert rows[1]["start"] == OCC[1]
    assert rows[1]["event_id"] == exc.id
    assert rows[1]["exception_of_id"] == ev.id
    assert rows[1]["occurrence_start"] == OCC[1]
    assert rows[1]["attendees"][0]["email"] == "ana@x.com"  # attendees copied
    assert rows[1]["reminder_offsets_min"] == [60]  # inferred from series
    assert rows[0]["exception_of_id"] is None


async def test_reschedule_occurrence_moves_only_it(test_session, test_org):
    ev = await _series(test_session, test_org)
    moved = await svc.reschedule_event(
        test_session, test_org.id, ev.id, OCC[2] + timedelta(days=1),
        occurrence_start=OCC[2])
    await test_session.commit()
    assert moved.exception_of_id == ev.id
    assert moved.occurrence_start == OCC[2]
    assert moved.start_at == OCC[2] + timedelta(days=1)

    rows = await _list(test_session, test_org)
    starts = [r["start"] for r in rows]
    assert len(rows) == 4
    assert OCC[2] not in starts
    assert OCC[2] + timedelta(days=1) in starts

    busy = await svc.busy_ranges(test_session, test_org.id, WIN_S, WIN_E)
    busy_starts = [b[0] for b in busy]
    assert busy_starts.count(OCC[2] + timedelta(days=1)) == 1
    assert OCC[2] not in busy_starts
    assert len(busy) == 4  # no double-count of the moved occurrence


async def test_cancel_occurrence_skips_series(test_session, test_org):
    ev = await _series(test_session, test_org)
    assert await svc.cancel_event(test_session, test_org.id, ev.id,
                                   occurrence_start=OCC[0]) is True
    await test_session.commit()
    exc = await svc.get_exception(test_session, test_org.id, ev.id, OCC[0])
    assert exc is not None and exc.status == "cancelled"

    # default list excludes cancelled rows, but the skip must still apply
    rows = await _list(test_session, test_org)
    assert [r["start"] for r in rows] == OCC[1:]
    busy = await svc.busy_ranges(test_session, test_org.id, WIN_S, WIN_E)
    assert OCC[0] not in [b[0] for b in busy]


async def test_reedit_same_occurrence_single_row(test_session, test_org):
    ev = await _series(test_session, test_org)
    first = await svc.update_event(test_session, test_org.id, ev.id,
                                   occurrence_start=OCC[1], title="Versão 1")
    await test_session.commit()
    second = await svc.update_event(test_session, test_org.id, ev.id,
                                    occurrence_start=OCC[1], title="Versão 2")
    await test_session.commit()
    assert second.id == first.id
    count = (await test_session.execute(select(func.count()).select_from(CalendarEvent).where(
        CalendarEvent.exception_of_id == ev.id))).scalar()
    assert count == 1
    got = await svc.get_exception(test_session, test_org.id, ev.id, OCC[1])
    assert got.title == "Versão 2"


async def test_series_update_keeps_exception_titles(test_session, test_org):
    ev = await _series(test_session, test_org)
    await svc.update_event(test_session, test_org.id, ev.id,
                           occurrence_start=OCC[1], title="Especial")
    await svc.update_event(test_session, test_org.id, ev.id, title="Novo nome")
    await test_session.commit()
    rows = await _list(test_session, test_org)
    assert [r["title"] for r in rows] == ["Novo nome", "Especial", "Novo nome", "Novo nome"]


async def test_occurrence_on_non_recurring_raises(test_session, test_org):
    ev = await svc.create_event(test_session, test_org.id, title="Único",
                                start_at=datetime(2030, 1, 7, 11, tzinfo=UTC),
                                end_at=datetime(2030, 1, 7, 12, tzinfo=UTC))
    await test_session.commit()
    with pytest.raises(ValueError):
        await svc.update_event(test_session, test_org.id, ev.id,
                               occurrence_start=OCC[0], title="x")
    with pytest.raises(ValueError):
        await svc.reschedule_event(test_session, test_org.id, ev.id, OCC[0],
                                   occurrence_start=OCC[0])
    with pytest.raises(ValueError):
        await svc.cancel_event(test_session, test_org.id, ev.id, occurrence_start=OCC[0])


@pytest.mark.asyncio
async def test_api_occurrence_patch_reschedule_delete(auth_client):
    r = await auth_client.post("/api/schedule/events", json={
        "title": "Semanal API", "start": "2030-01-07T11:00:00Z", "end": "2030-01-07T12:00:00Z",
        "recurrence": {"freq": "weekly", "interval": 1, "count": 4, "until": None},
    })
    assert r.status_code == 200, r.text
    series_id = r.json()["event_id"]

    r = await auth_client.patch(f"/api/schedule/events/{series_id}", json={
        "title": "Especial API", "apply_to": "occurrence",
        "occurrence_start": "2030-01-14T11:00:00Z",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["exception_of_id"] == series_id
    assert body["occurrence_start"] == "2030-01-14T11:00:00Z"
    assert body["event_id"] != series_id

    occ3 = OCC[2] + timedelta(days=1)
    r = await auth_client.post(f"/api/schedule/events/{series_id}/reschedule", json={
        "start": occ3.isoformat() + "Z", "occurrence_start": "2030-01-21T11:00:00Z",
    })
    assert r.status_code == 200, r.text
    assert r.json()["exception_of_id"] == series_id

    r = await auth_client.delete(
        f"/api/schedule/events/{series_id}?occurrence_start=2030-01-07T11:00:00Z")
    assert r.status_code == 200, r.text

    r = await auth_client.get(
        "/api/schedule/events?from=2030-01-01T00:00:00Z&to=2030-02-15T00:00:00Z")
    assert r.status_code == 200, r.text
    events = r.json()["events"]
    starts = [e["start"] for e in events]
    titles = {e["start"]: e["title"] for e in events}
    assert len(events) == 3  # occ1 deleted, occ2 edited, occ3 moved, occ4 series
    assert "2030-01-07T11:00:00Z" not in starts
    assert titles["2030-01-14T11:00:00Z"] == "Especial API"
    assert "2030-01-21T11:00:00Z" not in starts
    assert titles["2030-01-22T11:00:00Z"] == "Semanal API"
    assert titles["2030-01-28T11:00:00Z"] == "Semanal API"


async def test_event_type_slug_globally_unique(test_session, test_org, second_org):
    await svc.create_event_type(test_session, test_org.id, slug="call-30", title="Call")
    await test_session.commit()
    with pytest.raises(ValueError, match="globally"):
        await svc.create_event_type(test_session, second_org.id, slug="call-30", title="Other Org Call")
    await test_session.rollback()


async def test_exception_reminder_fallback_to_sent_series_offsets(test_session, test_org, test_user):
    from aios.db.models import EventReminder

    ev = await svc.create_event(
        test_session, test_org.id, title="Semanal",
        start_at=datetime(2030, 1, 7, 11, tzinfo=UTC),
        end_at=datetime(2030, 1, 7, 12, tzinfo=UTC),
        owner_user_id=test_user.id,
        recurrence={"freq": "weekly", "interval": 1, "count": 4, "until": None},
        reminder_offsets_min=(1440,), channels=("slack",),
    )
    # Simulate series reminder already fired (sent) — _infer sees no future rows.
    rows = (await test_session.execute(
        select(EventReminder).where(EventReminder.event_id == ev.id))).scalars().all()
    assert rows, "series reminder expected"
    for r in rows:
        r.sent_at = datetime(2030, 1, 6, 11)
    await test_session.commit()

    exc = await svc.update_event(
        test_session, test_org.id, ev.id,
        occurrence_start=OCC[1].replace(tzinfo=UTC), title="Especial")
    await test_session.commit()
    exc_rows = (await test_session.execute(
        select(EventReminder).where(EventReminder.event_id == exc.id))).scalars().all()
    offsets = sorted({int((exc.start_at - r.remind_at).total_seconds() // 60) for r in exc_rows})
    assert offsets == [1440]
