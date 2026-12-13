"""Secretary briefing/reminder tests.

``aios.core.schedule_service`` and its models are built concurrently, so
these tests inject a fake implementing the agreed contract (same shapes:
dict agenda, ``PersonalTask``-like rows, reminder pairs) into
``sys.modules``. They verify the briefing logic against that contract —
once the real service lands, only the fake world goes away.
"""

import sys
import types
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import aios.core as core_pkg
import aios.core.personal_briefing as pb

SP = ZoneInfo("America/Sao_Paulo")
DAY = date(2026, 12, 12)  # sábado


def utc(d, h, m=0):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc)


def _needs_reminder(obj, marked_ids):
    return getattr(obj, "id", None) not in marked_ids


class FakeScheduleService:
    """Contract-shaped fake: agenda_day/list_tasks/due_reminders/marks/expire."""

    def __init__(self):
        self.events = []
        self.tasks = []  # open PersonalTask-like rows
        self.completed_tasks = []
        self.requests = []
        self.reminder_pairs = []  # (EventReminder, CalendarEvent)
        self.due_tasks = []
        self.marked_events = []
        self.marked_tasks = []
        self.expired_calls = 0
        self.raise_on_due_before = False

    @staticmethod
    def _local_date(dt):
        return dt.astimezone(SP).date() if dt else None

    async def agenda_day(self, db, org_id, owner_user_id, day, tz_name="America/Sao_Paulo"):
        events = [e for e in self.events if self._local_date(e.start_at) == day]
        tasks_due = [t for t in self.tasks if self._local_date(t.due_at) == day]
        blocks = [t for t in self.tasks if getattr(t, "block_start", None)]
        return {
            "date": day.isoformat(),
            "events": events,
            "unavailable": [],
            "tasks_due": tasks_due,
            "task_blocks": blocks,
            "pending_requests": list(self.requests),
            "free_gaps": [(utc(day, 13), utc(day, 15))] if events else [],
        }

    async def list_tasks(self, db, org_id, *, owner_user_id=None, status="open", due_before=None, limit=100):
        pool = self.completed_tasks if status in ("done", "completed") else self.tasks
        rows = list(pool)
        if due_before is not None and self.raise_on_due_before:
            # Mimics schedule_service.py:588 TypeError (conds.append(a, b)).
            raise TypeError("list.append() takes exactly one argument (2 given)")
        if due_before is not None:
            cutoff = due_before
            if getattr(cutoff, "tzinfo", None) is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
            rows = [
                t for t in rows
                if t.due_at is not None and t.due_at.astimezone(timezone.utc) < cutoff.astimezone(timezone.utc)
            ]
        return rows[:limit]

    async def list_schedule_requests(self, db, org_id, *, owner_user_id=None, status=None, limit=50):
        return list(self.requests)[:limit]

    async def due_reminders(self, db, org_id, now):
        events = [
            p for p in self.reminder_pairs
            if _needs_reminder(p[0], set(self.marked_events))
        ]
        tasks = [t for t in self.due_tasks if t.id not in self.marked_tasks]
        return {"events": events, "tasks": tasks}

    async def mark_event_reminder_sent(self, db, reminder_id):
        self.marked_events.append(reminder_id)

    async def mark_task_reminded(self, db, task_id, now):
        self.marked_tasks.append(task_id)

    async def expire_schedule_requests(self, db, org_id=None, now=None):
        self.expired_calls += 1
        return 0


@pytest.fixture
def fake_svc(monkeypatch):
    svc = FakeScheduleService()
    mod = types.ModuleType("aios.core.schedule_service")
    for name in (
        "agenda_day", "list_tasks", "list_schedule_requests", "due_reminders",
        "mark_event_reminder_sent", "mark_task_reminded", "expire_schedule_requests",
    ):
        setattr(mod, name, getattr(svc, name))
    monkeypatch.setitem(sys.modules, "aios.core.schedule_service", mod)
    monkeypatch.setattr(core_pkg, "schedule_service", mod, raising=False)
    return svc


@pytest.fixture
def sent_messages(monkeypatch):
    messages = []

    async def fake_deliver(org_id, text, urgency="info", requires_ack=False, team_id=""):
        messages.append({"org_id": org_id, "text": text, "urgency": urgency})
        return {"ok": True}

    monkeypatch.setattr(pb, "deliver_owner", fake_deliver)
    return messages


def _populate(fake_svc):
    fake_svc.events.append(SimpleNamespace(
        id="ev1", title="Reunião com cliente",
        start_at=utc(DAY, 12), end_at=utc(DAY, 13), kind="meeting",
        meeting_url="", location="",
    ))
    fake_svc.tasks.append(SimpleNamespace(
        id="t-overdue", title="Enviar proposta atrasada", notes="",
        due_at=utc(date(2026, 12, 11), 15), remind_at=None, remind_sent_at=None,
        status="open", priority="high", block_start=None, block_end=None,
        source="manual", deal_id=None, event_id=None, updated_at=utc(date(2026, 12, 11), 15),
    ))
    fake_svc.tasks.append(SimpleNamespace(
        id="t-today", title="Ligar para fornecedor", notes="",
        due_at=utc(DAY, 12), remind_at=None, remind_sent_at=None,
        status="open", priority="normal",
        block_start=utc(DAY, 16), block_end=utc(DAY, 17),
        source="manual", deal_id=None, event_id=None, updated_at=utc(DAY, 12),
    ))
    fake_svc.requests.append(SimpleNamespace(
        id="r1", reason="Reunião com novo cliente", decision_needed="aprovar horário",
        materials="", duration_min=30, urgency="normal", status="proposed",
        proposed_start=utc(date(2026, 12, 13), 14), proposed_end=utc(date(2026, 12, 13), 14, 30),
        expires_at=None, requesting_agent_id="agent-1",
    ))


async def test_day_briefing_includes_event_overdue_gap_and_request(test_session, test_org, fake_svc):
    _populate(fake_svc)
    text = await pb.build_day_briefing(test_session, test_org.id, "owner-1", DAY)

    assert "12/12/2026" in text
    assert "Reunião com cliente" in text
    assert "09:00–10:00" in text  # 12:00–13:00 UTC rendered in São Paulo
    assert "Atrasadas" in text
    assert "Enviar proposta atrasada" in text
    # Overdue section comes before today's tasks.
    assert text.index("Atrasadas") < text.index("Ligar para fornecedor")
    assert "Livre: 10:00–12:00" in text
    assert "Pedidos de agenda pendentes (1)" in text
    assert "Reunião com novo cliente" in text
    assert "|---" not in text  # no markdown tables


async def test_day_briefing_overdue_survives_broken_due_before(test_session, test_org, fake_svc):
    _populate(fake_svc)
    fake_svc.raise_on_due_before = True
    text = await pb.build_day_briefing(test_session, test_org.id, "owner-1", DAY)
    assert "Enviar proposta atrasada" in text


async def test_day_briefing_empty_day(test_session, test_org, fake_svc):
    text = await pb.build_day_briefing(test_session, test_org.id, "owner-1", DAY)
    assert "sem compromissos" in text.lower()


async def test_evening_wrap_carry_over_and_completed(test_session, test_org, fake_svc):
    _populate(fake_svc)
    fake_svc.completed_tasks.append(SimpleNamespace(
        id="t-done", title="Fechar relatório", due_at=utc(DAY, 12),
        status="done", priority="normal", updated_at=utc(DAY, 18),
    ))
    fake_svc.events.append(SimpleNamespace(
        id="ev-tomorrow-1", title="Planejamento semanal",
        start_at=utc(date(2026, 12, 13), 13), end_at=utc(date(2026, 12, 13), 14),
        kind="meeting", meeting_url="", location="",
    ))
    fake_svc.events.append(SimpleNamespace(
        id="ev-tomorrow-2", title="Almoço com sócio",
        start_at=utc(date(2026, 12, 13), 16), end_at=utc(date(2026, 12, 13), 17),
        kind="meeting", meeting_url="", location="",
    ))

    text = await pb.build_evening_wrap(test_session, test_org.id, "owner-1", DAY)

    assert "Reunião com cliente" in text
    assert "Concluídas hoje: 1" in text
    assert "Ligar para fornecedor" in text  # carry-over (open, due today)
    assert "passam para amanhã" in text
    assert "Amanhã: 2 evento(s)" in text
    assert "Pedidos de agenda pendentes: 1" in text


async def test_fire_due_reminders_sends_once(test_org, fake_svc, sent_messages):
    event = SimpleNamespace(
        id="ev1", title="Reunião com cliente", start_at=utc(DAY, 12), end_at=utc(DAY, 13),
        kind="meeting", meeting_url="", location="",
    )
    reminder = SimpleNamespace(id="rem1", event_id="ev1", remind_at=utc(DAY, 11), channels=["slack"], sent_at=None)
    task = SimpleNamespace(
        id="t1", title="Pagar boleto", due_at=utc(DAY, 13), remind_at=utc(DAY, 13),
        status="open", priority="normal",
    )
    fake_svc.reminder_pairs.append((reminder, event))
    fake_svc.due_tasks.append(task)

    now = datetime(2026, 12, 12, 10, 0, tzinfo=SP)
    first = await pb.fire_due_reminders(test_org.id, now=now)
    assert first["events_sent"] == 1
    assert first["tasks_sent"] == 1
    assert first["skipped_quiet"] == 0
    assert len(sent_messages) == 1  # one combined message
    assert "Reunião com cliente" in sent_messages[0]["text"]
    assert "Pagar boleto" in sent_messages[0]["text"]
    assert fake_svc.marked_events == ["rem1"]
    assert fake_svc.marked_tasks == ["t1"]
    assert fake_svc.expired_calls >= 1

    second = await pb.fire_due_reminders(test_org.id, now=now)
    assert second["events_sent"] == 0
    assert second["tasks_sent"] == 0
    assert len(sent_messages) == 1  # claimed reminders never re-send


async def test_fire_due_reminders_quiet_hours_skip_without_claiming(test_org, fake_svc, sent_messages):
    event = SimpleNamespace(
        id="ev1", title="Reunião com cliente", start_at=utc(DAY, 12), end_at=utc(DAY, 13),
        kind="meeting", meeting_url="", location="",
    )
    reminder = SimpleNamespace(id="rem1", event_id="ev1", remind_at=utc(DAY, 11), channels=["slack"], sent_at=None)
    fake_svc.reminder_pairs.append((reminder, event))

    quiet_now = datetime(2026, 12, 12, 3, 0, tzinfo=SP)  # 03:00 São Paulo
    result = await pb.fire_due_reminders(test_org.id, now=quiet_now)
    assert result["events_sent"] == 0
    assert result["skipped_quiet"] == 1
    assert sent_messages == []
    assert fake_svc.marked_events == []  # not claimed: fires after quiet window

    after = await pb.fire_due_reminders(test_org.id, now=datetime(2026, 12, 12, 8, 0, tzinfo=SP))
    assert after["events_sent"] == 1
    assert len(sent_messages) == 1


async def test_morning_briefing_dedupes_same_day(test_org, fake_svc, sent_messages):
    _populate(fake_svc)
    now = datetime(2026, 12, 12, 8, 30, tzinfo=SP)

    first = await pb.send_morning_briefing(test_org.id, "owner-1", now=now)
    assert first["sent"] is True
    assert len(sent_messages) == 1
    assert "Reunião com cliente" in sent_messages[0]["text"]

    second = await pb.send_morning_briefing(test_org.id, "owner-1", now=now)
    assert second == {"sent": False, "reason": "already sent"}
    assert len(sent_messages) == 1
