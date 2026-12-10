"""Founder weekly/monthly report: rendering, targets, blocks, metrics, digest cap."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from aios.api.operator_inbox import _digest_due
from aios.core.meetings import (
    _delta,
    _section_blocks,
    decided_message_blocks,
    founder_report_blocks,
    founder_report_text,
    founder_targets,
    org_window_metrics,
    post_to_slack,
    summary_targets,
    update_slack_message,
)
from aios.db.models import CrmDeal, PendingAction


def _metrics(**over):
    base = {
        "won_count": 0, "won_brl": 0.0, "lost_count": 0,
        "created_count": 0, "created_brl": 0.0,
        "conversations": 0, "messages": 0,
        "hitl_approved": 0, "hitl_rejected": 0, "hitl_expired": 0,
        "pending_total": 0, "pending": [],
        "pipeline_open_count": 0, "pipeline_open_brl": 0.0,
        "stalled_open": 0, "unattributed_open": 0, "stages": {},
    }
    base.update(over)
    return base


def _team(name="Vendas", narrative="foi bem"):
    return {"name": name,
            "stats": {"conversations": 3, "messages": 40, "won_brl": 100.0},
            "goal": None, "narrative": narrative}


# ── delta formatting ──────────────────────────────────────────────────────

def test_delta_honest_zero_and_growth():
    assert _delta(0, 0) == "(antes 0)"
    assert _delta(2, 0) == "(antes 0, +2)"
    assert _delta(5, 4) == "(antes 4, +25%)"
    assert _delta(3, 4) == "(antes 4, -25%)"
    # absurd percentages collapse to absolute delta
    assert _delta(850, 2) == "(antes 2, +848)"


# ── rendering ─────────────────────────────────────────────────────────────

def test_weekly_report_sections_and_good_attention():
    cur = _metrics(won_count=2, won_brl=300.0, conversations=5, messages=80,
                   created_count=1, created_brl=50.0, hitl_expired=3,
                   stalled_open=1, unattributed_open=2, pipeline_open_count=1,
                   pipeline_open_brl=50.0, stages={"prospection": 1},
                   pending_total=1,
                   pending=[{"id": "p1", "tool": "sql_query", "risk": "low",
                             "summary": "destructive call", "age_days": 0.2}])
    prev = _metrics(won_count=1, conversations=3)
    goal = {"year_month": "2026-12", "target_brl": 1000.0, "won_brl": 200.0,
            "pct": 20.0, "expected_brl": 500.0, "status": "behind"}
    text = founder_report_text("weekly", "Pixor", "semana de 2026-12-07 a 2026-12-13",
                               cur, prev, [_team()], goal)
    assert "*Resumo Semanal — Pixor*" in text
    assert "*Resultado (vs semana anterior)*" in text
    assert "Negocios ganhos: 2" in text and "+100%" in text
    assert "*O que foi bem*" in text and "Negocios ganhos subiram" in text
    assert "*Precisa de atencao*" in text
    assert "3 HITL expiraram sem decisao" in text
    assert "2 negocio(s) aberto(s) sem responsavel" in text
    assert "Meta do mes atras do ritmo" in text
    assert "*Decidir — HITL pendentes (1)*" in text
    assert "[low] sql_query — destructive call (ha menos de 1 dia)" in text
    assert "*Times*" in text and "Vendas" in text


def test_monthly_report_has_ytd_and_no_decidir_when_queue_empty():
    cur = _metrics(won_count=1, won_brl=100.0)
    ytd = _metrics(won_count=4, won_brl=900.0, conversations=40, messages=300)
    prev_ytd = _metrics(won_count=2, won_brl=400.0, conversations=20, messages=100)
    no_goal = {"year_month": "2026-11", "target_brl": 0.0, "won_brl": 100.0,
               "pct": 0.0, "expected_brl": 0.0, "status": "no_goal"}
    text = founder_report_text("monthly", "Pixor", "mes de 2026-11", cur, _metrics(),
                               [], no_goal, ytd=ytd, prev_ytd=prev_ytd)
    assert "*Resumo Mensal — Pixor*" in text
    assert "*Ano ate agora (YTD vs mesmo periodo do ano anterior)*" in text
    assert "Ganho YTD: R$900.00 em 4 negocio(s)" in text
    assert "*Decidir" not in text
    assert "Sem meta mensal cadastrada" in text
    assert "Nenhum time com leitura neste periodo." in text


# ── targets / blocks ──────────────────────────────────────────────────────

def _conn(label, channel, one_on_one=False, team_id=None):
    return SimpleNamespace(
        id=f"conn-{label}", label=label, team_id=team_id,
        config={"slack_channel_id": channel, "bot_token": "xoxb-t",
                "slack_1on1": one_on_one})


def test_founder_targets_prefers_office_then_1on1():
    room = _conn("dept-sales", "C_ROOM", team_id="t1")
    office = _conn("founder-office", "C_OFFICE", one_on_one=True)
    dm = _conn("dm-owner", "D_OWNER", one_on_one=True)
    assert [t["channel"] for t in founder_targets([room, office])] == ["C_OFFICE"]
    assert [t["channel"] for t in founder_targets([room, dm])] == ["D_OWNER"]
    assert founder_targets([room]) == []


def test_summary_targets_only_company_performance():
    room = _conn("dept-sales", "C_ROOM", team_id="t1")
    perf = _conn("company-performance", "C_PERF")
    office = _conn("founder-office", "C_OFFICE", one_on_one=True)
    assert [t["channel"] for t in summary_targets([room, perf])] == ["C_PERF"]
    assert summary_targets([room, office]) == []  # no fallback dumping


def test_summary_render_hides_hitl_detail_and_narrative():
    cur = _metrics(won_count=1, won_brl=100.0, conversations=5,
                   pending_total=2, hitl_expired=1,
                   pending=[{"id": "p1", "tool": "sql_query", "risk": "low",
                             "summary": "destructive call secret", "age_days": 0.2}])
    goal = {"year_month": "2026-12", "target_brl": 1000.0, "won_brl": 900.0,
            "pct": 90.0, "expected_brl": 500.0, "status": "ahead"}
    team = _team(narrative="segredo-do-gerente-xyz")
    text = founder_report_text("weekly", "Pixor", "semana de 2026-12-07 a 2026-12-13",
                               cur, _metrics(), [team], goal, detail=False)
    # numbers stay
    assert "*Resultado (vs semana anterior)*" in text
    assert "*Meta 2026-12*" in text
    assert "2 HITL aguardando decisao do founder." in text
    assert "1 HITL expiraram sem decisao" in text
    assert "• Vendas — Conversas: 3" in text
    # sensitive detail gone
    assert "sql_query" not in text
    assert "destructive call secret" not in text
    assert "*Decidir" not in text
    assert "segredo-do-gerente-xyz" not in text
    assert "Leitura:" not in text


def test_section_blocks_chunk_at_slack_limit():
    text = "\n".join(f"line {i} " + "x" * 100 for i in range(60))
    blocks = _section_blocks(text)
    assert len(blocks) > 1
    assert all(len(b["text"]["text"]) <= 2900 for b in blocks)
    assert "".join(b["text"]["text"] for b in blocks).count("line 59") == 1


def test_founder_blocks_text_native_buttons_and_url_fallback():
    pending = [{"id": "p1", "tool": "sql_query"}, {"id": "p2", "tool": "send_email"}]
    blocks = founder_report_blocks("REPORT BODY", "https://aios.example/", pending)
    # body must be in section blocks (Slack renders blocks, not text)
    assert blocks[0]["type"] == "section" and blocks[0]["text"]["text"] == "REPORT BODY"
    action_blocks = [b for b in blocks if b["type"] == "actions"]
    values = [e.get("value") for b in action_blocks for e in b["elements"]]
    assert "approve:p1" in values and "reject:p2" in values
    urls = [e["url"] for b in action_blocks for e in b["elements"] if e.get("url")]
    assert urls[0] == "https://aios.example/dashboard/approvals?status=pending"
    assert urls[1].endswith("/dashboard/crm")

    no_pending = founder_report_blocks("REPORT", "https://aios.example", [])
    vals = [e.get("value") for b in no_pending if b["type"] == "actions" for e in b["elements"]]
    assert vals == [None, None]  # only CRM + Painel URL buttons
    assert founder_report_blocks("", "https://aios.example", pending) is None


def test_decided_message_blocks_removes_only_that_items_buttons():
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": "report"}},
        {"type": "actions", "elements": [{"type": "button", "value": "approve:p1"},
                                          {"type": "button", "value": "reject:p1"}]},
        {"type": "actions", "elements": [{"type": "button", "value": "approve:p2"}]},
    ]
    out = decided_message_blocks(blocks, "p1", "✅ Aprovado no Slack")
    values = [e.get("value") for b in out if b["type"] == "actions" for e in b["elements"]]
    assert values == ["approve:p2"]
    assert out[-1]["text"]["text"] == "*✅ Aprovado no Slack*"


def test_post_to_slack_includes_blocks_when_given(monkeypatch):
    captured = {}

    class _Resp:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, timeout=None):
        captured["payload"] = json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setattr("aios.core.meetings.urllib.request.urlopen", _fake_urlopen)
    blocks = [{"type": "actions", "elements": []}]
    assert post_to_slack("xoxb-t", "C1", "fallback", blocks) is True
    assert captured["payload"]["blocks"] == blocks
    assert captured["payload"]["text"] == "fallback"

    assert post_to_slack("xoxb-t", "C1", "plain") is True
    assert "blocks" not in captured["payload"]


def test_update_slack_message_payload(monkeypatch):
    captured = {}

    class _Resp:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["payload"] = json.loads(req.data.decode())
        return _Resp()

    monkeypatch.setattr("aios.core.meetings.urllib.request.urlopen", _fake_urlopen)
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": "done"}}]
    assert update_slack_message("xoxb-t", "C1", "123.4", blocks, "done") is True
    assert captured["url"].endswith("/chat.update")
    assert captured["payload"] == {"channel": "C1", "ts": "123.4", "text": "done", "blocks": blocks}
    assert update_slack_message("xoxb-t", "C1", "", blocks, "done") is False


# ── digest once-per-day guard ─────────────────────────────────────────────

def test_digest_due_stamp():
    assert _digest_due({}, "2026-12-10") is True
    assert _digest_due(None, "2026-12-10") is True
    assert _digest_due({"owner_digest_day": "2026-12-10"}, "2026-12-10") is False
    assert _digest_due({"owner_digest_day": "2026-12-09"}, "2026-12-10") is True


# ── window metrics against the real schema ────────────────────────────────

@pytest.mark.asyncio
async def test_org_window_metrics_counts_won_created_and_pending(test_session, test_org):
    start = datetime(2026, 12, 7)
    end = datetime(2026, 12, 14)
    inside = start + timedelta(days=1)
    test_session.add_all([
        CrmDeal(org_id=test_org.id, lead_name="Win", stage="closed_won",
                value=200.0, created_at=inside, close_date=inside,
                updated_at=inside),
        CrmDeal(org_id=test_org.id, lead_name="Open", stage="prospection",
                value=50.0, created_at=inside, updated_at=start - timedelta(days=30)),
        PendingAction(org_id=test_org.id, tool_name="sql_query", risk="low",
                      status="pending", context_summary="needs approval",
                      created_at=inside),
        PendingAction(org_id=test_org.id, tool_name="send_email", risk="low",
                      status="approved", decided_at=inside, created_at=inside),
    ])
    await test_session.commit()

    m = await org_window_metrics(test_session, test_org.id, start, end)
    assert m["won_count"] == 1 and m["won_brl"] == 200.0
    assert m["created_count"] == 2 and m["created_brl"] == 250.0
    assert m["hitl_approved"] == 1
    assert m["pending_total"] == 1
    assert m["pending"][0]["tool"] == "sql_query"
    assert m["pipeline_open_count"] == 1 and m["pipeline_open_brl"] == 50.0
    assert m["stalled_open"] == 1  # updated 30d before window start
    assert m["unattributed_open"] == 1
    assert m["stages"] == {"closed_won": 1, "prospection": 1}
