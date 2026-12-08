"""Owner digest: exception-only summary over operator inbox."""

from aios.api.operator_inbox import build_owner_digest


def test_digest_counts_and_highlights():
    inbox = {
        "counts": {},
        "pending_actions": [
            {"tool_name": "send_email", "context_summary": "send renewal", "risk": "high"},
            {"tool_name": "mcp_external", "context_summary": "", "risk": "medium"},
        ],
        "blocked_tasks": [{"title": "Pay invoice"}],
        "owner_notifications": [{"urgency": "blocker", "body": "needs key"}],
        "dead_letters": [{"job_name": "weekly_report"}],
        "decisions": [{"title": "Approve ads budget", "status": "proposed"}],
    }
    d = build_owner_digest(inbox, max_items=5)
    assert d["counts"]["pending_actions"] == 2
    assert d["counts"]["dead_letters"] == 1
    assert "2 approvals pending" in d["summary"]
    joined = "\n".join(d["highlights"])
    assert "APPROVAL [high] send_email" in joined
    assert "BLOCKED Pay invoice" in joined
    assert "DECISION Approve ads budget (proposed)" in joined
    assert "FAILED weekly_report" in joined


def test_digest_empty():
    d = build_owner_digest({})
    assert d["counts"]["pending_actions"] == 0
    assert d["highlights"] == []
    assert d["summary"].startswith("0 approvals pending")
