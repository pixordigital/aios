"""OpenBot P0 round 2 (2026-12-21): inbox groups, usage rings, pinned rail,
proactive follow-up gate. Patterns only — see ANALISE_OPENBOT_2026_12_21.md."""

import jwt
import pytest

from aios.config import settings
from aios.core.home_inbox import (
    followups_from_work_queue,
    mission_items,
    proactivity_paused,
    usage_rings,
)


def _cookie_for(user):
    return jwt.encode(
        {
            "sub": user.id,
            "org": user.org_id,
            "type": "access",
            "iat": 0,
            "exp": 4102444800,
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


# ─── pure helpers ────────────────────────────────────────────────────────────


def test_usage_rings_pct_math_and_today_messages():
    usage = {
        "total_tokens": 25_000_000,
        "total_cost_all": 100.0,  # USD -> R$550 at the dashboard FX
        "daily_series": [
            {"date": "2026-12-21", "messages": 40, "tokens": 1, "cost": 0},
            {"date": "2026-12-20", "messages": 999, "tokens": 1, "cost": 0},
        ],
    }
    limits = {"max_messages_per_day": 500, "max_tokens_per_month": 50_000_000, "max_cost_brl": 800}
    rings = {r["key"]: r for r in usage_rings(usage, today_iso="2026-12-21", plan_limits=limits)}
    assert rings["messages"]["used"] == 40
    assert rings["messages"]["pct"] == 8.0
    assert rings["tokens"]["pct"] == 50.0
    assert rings["cost"]["pct"] == 68.8  # 550/800
    assert rings["cost"]["used_display"].startswith("R$")


def test_usage_rings_omit_unlimited_and_cap_pct():
    usage = {"total_tokens": 10**9, "total_cost_all": 0.0, "daily_series": []}
    limits = {"max_messages_per_day": 999999, "max_tokens_per_month": 50_000_000, "max_cost_brl": None}
    rings = usage_rings(usage, today_iso="2026-12-21", plan_limits=limits)
    keys = {r["key"] for r in rings}
    assert "messages" not in keys  # sentinel unlimited omitted, not fake 0%
    assert "cost" not in keys
    assert {r["key"]: r for r in rings}["tokens"]["pct"] == 100.0  # capped


def test_followups_sorted_worst_first_with_count():
    rows = [
        {"deal_id": "a", "lead_name": "A", "follow_up_due": "2026-12-19", "days_overdue": 2},
        {"deal_id": "b", "lead_name": "B", "follow_up_due": "2026-12-10", "days_overdue": 11},
        {"deal_id": "c", "lead_name": "C", "follow_up_due": "", "days_overdue": None},
    ]
    items, total = followups_from_work_queue(rows, limit=1)
    assert total == 2
    assert items[0]["lead_name"] == "B"


def test_mission_items_title_fallback():
    m = type("M", (), {"id": "m1", "title": "", "objective": "Objetivo X", "state": "running"})()
    assert mission_items([m]) == [{"id": "m1", "title": "Objetivo X", "state": "running"}]


def test_proactivity_paused_helper():
    assert proactivity_paused({"proactivity_paused": True}) is True
    assert proactivity_paused({}) is False
    assert proactivity_paused(None) is False


def test_deal_stalled_instruction_keeps_human_gate():
    from aios.tasks.jobs import render_event_instruction

    ev = type(
        "Ev",
        (),
        {"event_type": "crm.deal_stalled", "ts": "2026-12-21", "event_id": "e1", "payload": {}},
    )()
    text = render_event_instruction(ev)
    assert "Never send anything to the lead without" in text
    assert "[[no-update]]" in text

    other = type(
        "Ev",
        (),
        {"event_type": "crm.deal_created", "ts": "2026-12-21", "event_id": "e2", "payload": {}},
    )()
    assert "Never send anything to the lead" not in render_event_instruction(other)


def test_stall_publisher_honours_pause_gate():
    from pathlib import Path

    src = Path(__file__).parent.parent.joinpath("aios/core/cron_scheduler.py").read_text()
    assert "from aios.core.home_inbox import proactivity_paused" in src
    assert "proactivity_paused(extra)" in src


# ─── dashboard integration ───────────────────────────────────────────────────


@pytest.mark.asyncio(loop_scope="function")
async def test_home_followups_group_and_usage_rings(async_client, test_session, test_org, test_user):
    from datetime import datetime, timedelta, timezone

    from aios.db.models import CrmDeal

    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    test_session.add(
        CrmDeal(
            org_id=test_org.id,
            lead_name="Lead Atrasado",
            stage="prospection",
            extra_data={"next_follow_up": past, "follow_up_note": "Ligar hoje"},
        )
    )
    await test_session.commit()
    async_client.cookies.set("aios_token", _cookie_for(test_user))
    async_client.cookies.set("aios_view_mode", "pro")

    resp = await async_client.get("/dashboard/")
    assert resp.status_code == 200, resp.text
    assert "Follow-ups vencidos" in resp.text
    assert "Lead Atrasado" in resp.text
    # rings render from real PLANS limits even with zero usage
    assert "Uso do plano" in resp.text
    assert "Tokens no mês" in resp.text

    simple = await async_client.get("/dashboard/")
    assert simple.status_code == 200
    async_client.cookies.set("aios_view_mode", "simple")
    simple = await async_client.get("/dashboard/")
    assert simple.status_code == 200, simple.text
    assert "follow-up(s) vencido(s)" in simple.text


@pytest.mark.asyncio(loop_scope="function")
async def test_settings_proactivity_toggle_roundtrip(async_client, test_session, test_org, test_user):
    async_client.cookies.set("aios_token", _cookie_for(test_user))

    page = await async_client.get("/dashboard/settings")
    assert page.status_code == 200, page.text
    assert 'id="proactivity-toggle"' in page.text
    assert "aios_pinned_nav" in page.text  # pinned rail JS ships in base.html

    resp = await async_client.post(
        "/dashboard/settings/proactivity",
        data={"enabled": "0"},
        headers={"Referer": "http://test/dashboard/settings"},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("proactivity_paused") is True

    resp = await async_client.post(
        "/dashboard/settings/proactivity",
        data={"enabled": "1"},
        headers={"Referer": "http://test/dashboard/settings"},
        follow_redirects=False,
    )
    assert resp.status_code == 303, resp.text
    await test_session.refresh(test_org)
    assert (test_org.extra_data or {}).get("proactivity_paused") is False
