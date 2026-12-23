"""Gmail tools — read inbox and draft replies via the Gmail API.

Uses the org's google_gmail_ OAuth token set (connected via
/api/auth/google/gmail/login). Read needs gmail.readonly, drafting needs
gmail.compose; the draft tool never sends — the owner reviews in Gmail.
"""

import base64
import logging
from email.utils import parseaddr

import httpx
from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailError(Exception):
    """Gmail call failed (no connection, HTTP error, bad message)."""


async def _gmail_access_token(org_id: str) -> str | None:
    """Org's Gmail access token, refreshed when expired. Commits the refresh."""
    from aios.core.meet_link import get_valid_access_token
    from aios.db.backend import db_session

    async with db_session(org_id=org_id) as db:
        token = await get_valid_access_token(db, org_id, prefix="google_gmail")
        try:
            await db.commit()  # persist a flushed refresh token
        except Exception:
            logger.debug("gmail token commit failed", exc_info=True)
    return token


async def _gmail_call(method: str, path: str, org_id: str, *, params: dict | None = None, json_body: dict | None = None) -> dict:
    """One authorized Gmail API call. Raises GmailError — never leaks tokens."""
    token = await _gmail_access_token(org_id)
    if not token:
        raise GmailError("Gmail não conectado — conecte em Configurações → Gmail")
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.request(
            method, GMAIL_API_BASE + path, params=params, json=json_body,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        if resp.status_code >= 400:
            raise GmailError(f"Gmail API {resp.status_code}: {resp.text[:200]}")
        return resp.json() if resp.content else {}


def _header(payload: dict, name: str) -> str:
    for h in (payload.get("payload") or {}).get("headers") or []:
        if str(h.get("name", "")).lower() == name.lower():
            return str(h.get("value", ""))
    return ""


def _decode_b64url(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _body_text(payload: dict) -> str:
    """Concatenated text/plain parts (Gmail `format=full` payload)."""
    parts: list[str] = []

    def _walk(part: dict) -> None:
        mime = str(part.get("mimeType", ""))
        body = part.get("body") or {}
        if mime == "text/plain" and body.get("data"):
            try:
                parts.append(_decode_b64url(body["data"]).decode("utf-8", errors="replace"))
            except Exception:
                pass
        for sub in part.get("parts") or []:
            _walk(sub)

    top = payload.get("payload") or {}
    _walk(top)
    if not parts and (top.get("body") or {}).get("data"):
        # non-multipart text/plain message: body lives at the top level
        try:
            parts.append(_decode_b64url(top["body"]["data"]).decode("utf-8", errors="replace"))
        except Exception:
            pass
    return "\n".join(parts)


def _summary(payload: dict) -> dict:
    return {
        "id": payload.get("id", ""),
        "thread_id": payload.get("threadId", ""),
        "from": _header(payload, "From"),
        "subject": _header(payload, "Subject"),
        "date": _header(payload, "Date"),
        "snippet": payload.get("snippet", ""),
        "labels": [label for label in payload.get("labelIds", []) if label != "UNREAD"],
    }


class ReadEmailsInput(BaseModel):
    query: str = Field(default="in:inbox", description="Gmail search query, e.g. 'is:unread' or 'from:client@x.com newer_than:7d'")
    max_results: int = Field(default=10, ge=1, le=50)
    message_id: str = Field(default="", description="Fetch one full email by id; omit to list matching emails")


class ReadEmailsTool(BaseTool):
    name = "read_emails"
    description = "List emails from the connected Gmail account, or fetch one full email by id"
    input_model = ReadEmailsInput

    async def run(self, query: str = "in:inbox", max_results: int = 10, message_id: str = "") -> dict:
        org_id = str(getattr(self, "_org_id", "") or "").strip()
        if not org_id:
            return {"ok": False, "error": "Sem org_id"}
        try:
            if message_id:
                payload = await _gmail_call(
                    "GET", f"/messages/{message_id}", org_id, params={"format": "full"}
                )
                return {"ok": True, "email": {**_summary(payload), "body": _body_text(payload)}}
            params: dict = {"maxResults": str(max_results)}
            if query:
                params["q"] = query
            listing = await _gmail_call("GET", "/messages", org_id, params=params)
            emails = []
            for m in listing.get("messages") or []:
                meta = await _gmail_call(
                    "GET", f"/messages/{m['id']}", org_id,
                    params={
                        "format": "metadata",
                        "metadataHeaders": ["From", "Subject", "Date"],
                    },
                )
                emails.append(_summary(meta))
            return {"ok": True, "query": query, "emails": emails}
        except GmailError as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            logger.exception("read_emails failed")
            return {"ok": False, "error": "read_emails failed"}


class DraftEmailReplyInput(BaseModel):
    message_id: str = Field(description="id of the email to reply to (from read_emails)")
    body: str = Field(description="Reply body text")


class DraftEmailReplyTool(BaseTool):
    name = "draft_email_reply"
    description = "Create a draft reply to a Gmail message (does NOT send — owner reviews in Gmail)"
    input_model = DraftEmailReplyInput

    async def run(self, message_id: str, body: str) -> dict:
        org_id = str(getattr(self, "_org_id", "") or "").strip()
        if not org_id:
            return {"ok": False, "error": "Sem org_id"}
        if not str(message_id).strip() or not str(body).strip():
            return {"ok": False, "error": "message_id e body são obrigatórios"}
        try:
            orig = await _gmail_call(
                "GET", f"/messages/{message_id}", org_id,
                params={
                    "format": "metadata",
                    "metadataHeaders": ["From", "Subject", "Message-ID", "Thread-Id"],
                },
            )
            to = parseaddr(_header(orig, "From"))[1]
            if not to:
                raise GmailError("Mensagem original sem remetente válido")
            subject = _header(orig, "Subject") or ""
            reply_subject = subject if subject.lower().startswith("re:") else f"Re: {subject}".strip()
            thread_id = _header(orig, "Thread-Id") or str(orig.get("threadId") or "")
            msg_id = _header(orig, "Message-ID")

            # EmailMessage (modern policy) keeps UTF-8 headers readable;
            # MIMEText would encode the subject as an RFC2047 encoded-word.
            from email.message import EmailMessage

            email_msg = EmailMessage()
            email_msg["To"] = to
            email_msg["Subject"] = reply_subject
            if msg_id:
                email_msg["In-Reply-To"] = msg_id
            email_msg.set_content(str(body))
            raw = base64.urlsafe_b64encode(email_msg.as_bytes()).decode().rstrip("=")
            draft = await _gmail_call(
                "POST", "/drafts", org_id,
                json_body={"message": {"raw": raw, "threadId": thread_id}},
            )
            return {
                "ok": True,
                "draft_id": draft.get("id", ""),
                "to": to,
                "subject": reply_subject,
                "thread_id": thread_id,
            }
        except GmailError as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            logger.exception("draft_email_reply failed")
            return {"ok": False, "error": "draft_email_reply failed"}


TOOL_REGISTRY["read_emails"] = {
    "code_reference": "aios.tools.gmail.ReadEmailsTool",
}
TOOL_REGISTRY["draft_email_reply"] = {
    "code_reference": "aios.tools.gmail.DraftEmailReplyTool",
}
