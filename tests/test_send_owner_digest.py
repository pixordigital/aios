"""send_owner_digest: build + deliver exception digest; skip when nothing pending."""

from aios.api.operator_inbox import send_owner_digest
from aios.db.models import PendingAction as DBAction


async def test_sends_digest_when_items_pending(test_db_session, test_org, monkeypatch):
    row = DBAction(
        org_id=test_org.id, tool_name="send_email",
        tool_args={"to": ["a@example.com"]}, status="pending",
        context_summary="renewal", risk="high",
    )
    test_db_session.add(row)
    await test_db_session.commit()

    sent = []

    async def fake_deliver(org_id, text, urgency="info", requires_ack=False, team_id=""):
        sent.append((org_id, text, urgency))
        return {"ok": True, "delivered": 1}

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", fake_deliver)

    # Org default_locale en -> English digest (historical format).
    test_org.extra_data = {"default_locale": "en"}
    await test_db_session.commit()
    out = await send_owner_digest(test_org.id)
    assert out["sent"] is True
    org_id, text, _urgency = sent[0]
    assert org_id == test_org.id
    assert "1 approvals pending" in text
    assert "APPROVAL [high] send_email" in text

    # Org default_locale pt -> Portuguese digest.
    sent.clear()
    test_org.extra_data = {"default_locale": "pt"}
    await test_db_session.commit()
    out = await send_owner_digest(test_org.id)
    assert out["sent"] is True
    assert "1 aprovações pendentes" in sent[0][1]
    assert "APROVAÇÃO [high] send_email" in sent[0][1]


async def test_skips_when_nothing_pending(test_db_session, test_org, monkeypatch):
    called = []

    async def fake_deliver(*a, **kw):
        called.append(1)
        return {"ok": True}

    monkeypatch.setattr("aios.core.owner_notify.deliver_owner", fake_deliver)
    out = await send_owner_digest(test_org.id)
    assert out["sent"] is False
    assert out["reason"] == "nothing pending"
    assert called == []


async def test_escalation_digest_tick_calls_send_owner_digest(test_db_session, test_org, monkeypatch):
    import aios.api.operator_inbox as oi
    import aios.core.cron_scheduler as cs

    called = []

    async def fake_send(org_id, **kw):
        called.append(org_id)
        return {"sent": True}

    monkeypatch.setattr(oi, "send_owner_digest", fake_send)

    real_dt = cs.datetime

    class FakeDateTime:
        @classmethod
        def now(cls, tz=None):
            return real_dt.now(tz).replace(hour=21)

    monkeypatch.setattr(cs, "datetime", FakeDateTime)
    monkeypatch.setattr(cs, "_last_escalation_digest_day", None)

    await test_db_session.commit()
    await cs._escalation_digest_tick()
    assert test_org.id in called
