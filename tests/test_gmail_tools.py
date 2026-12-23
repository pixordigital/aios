"""Gmail read/draft tools — API layer faked; OAuth path unverified here."""

import base64
import email as _email

import pytest

import aios.tools.gmail as gmail_mod
from aios.tools.gmail import DraftEmailReplyTool, ReadEmailsTool


def _meta(mid="m1", frm="Foo <foo@x.com>", subject="Orçamento"):
    return {
        "id": mid,
        "threadId": "t1",
        "snippet": "corpo curto",
        "payload": {"headers": [
            {"name": "From", "value": frm},
            {"name": "Subject", "value": subject},
            {"name": "Date", "value": "Mon, 21 Dec 2026 10:00:00 -0300"},
            {"name": "Message-ID", "value": "<abc@x.com>"},
            {"name": "Thread-Id", "value": "t1"},
        ]},
    }


def _install_fake(monkeypatch, responses):
    calls = []

    async def fake(method, path, org_id, *, params=None, json_body=None):
        calls.append((method, path, params, json_body))
        if not responses:
            raise gmail_mod.GmailError("unexpected call")
        return responses.pop(0)

    monkeypatch.setattr(gmail_mod, "_gmail_call", fake)
    return calls


def _read_tool():
    tool = ReadEmailsTool()
    tool._org_id = "org-1"
    return tool


@pytest.mark.asyncio
async def test_read_emails_without_org_fails_fast():
    tool = ReadEmailsTool()
    tool._org_id = ""
    out = await tool.run()
    assert out["ok"] is False and "org_id" in out["error"]


@pytest.mark.asyncio
async def test_read_emails_lists_matching(monkeypatch):
    meta1 = _meta("m1")
    meta2 = _meta("m2", frm="Bar <bar@x.com>", subject="Pedido")
    calls = _install_fake(monkeypatch, [
        {"messages": [{"id": "m1"}, {"id": "m2"}]},
        meta1,
        meta2,
    ])
    out = await _read_tool().run(query="is:unread", max_results=5)
    assert out["ok"] is True
    assert [e["id"] for e in out["emails"]] == ["m1", "m2"]
    assert out["emails"][0]["from"] == "Foo <foo@x.com>"
    assert calls[0][:2] == ("GET", "/messages")
    assert calls[0][2]["q"] == "is:unread"


@pytest.mark.asyncio
async def test_read_emails_single_by_id(monkeypatch):
    body = base64.urlsafe_b64encode("conteúdo do e-mail".encode()).decode().rstrip("=")
    full = _meta()
    full["payload"]["body"] = {"data": body}
    _install_fake(monkeypatch, [full])
    out = await _read_tool().run(message_id="m1")
    assert out["ok"] is True
    assert out["email"]["id"] == "m1"
    assert "conteúdo do e-mail" in out["email"]["body"]


@pytest.mark.asyncio
async def test_draft_email_reply(monkeypatch):
    calls = _install_fake(monkeypatch, [_meta(), {"id": "draft-9"}])
    tool = DraftEmailReplyTool()
    tool._org_id = "org-1"
    out = await tool.run(message_id="m1", body="Claro, amigo!")
    assert out["ok"] is True
    assert out["draft_id"] == "draft-9"
    assert out["to"] == "foo@x.com"
    assert out["subject"] == "Re: Orçamento"
    method, path, params, json_body = calls[-1]
    assert (method, path) == ("POST", "/drafts")
    raw = json_body["message"]["raw"]
    raw_padded = raw + "=" * (-len(raw) % 4)
    # default policy decodes encoded-words ("=?utf-8?q?...?=") for comparison
    msg = _email.message_from_bytes(
        base64.urlsafe_b64decode(raw_padded), policy=_email.policy.default
    )
    assert msg["To"] == "foo@x.com"
    assert msg["Subject"] == "Re: Orçamento"
    assert msg["In-Reply-To"] == "<abc@x.com>"
    assert "Claro" in msg.get_content()


@pytest.mark.asyncio
async def test_draft_email_reply_unknown_message(monkeypatch):
    _install_fake(monkeypatch, [{}])  # no headers → no sender
    tool = DraftEmailReplyTool()
    tool._org_id = "org-1"
    out = await tool.run(message_id="nope", body="x")
    assert out["ok"] is False and "remetente" in out["error"]


def test_gmail_oauth_routes_registered():
    from aios.api.auth import router

    paths = {getattr(r, "path", "") for r in router.routes}
    assert "/api/auth/google/gmail/login" in paths
    assert "/api/auth/google/gmail/callback" in paths
    assert "/api/auth/google/gmail/disconnect" in paths
