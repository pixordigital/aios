"""Schedule-request tools: agents ask, the secretary triages, the owner decides.

- ``request_owner_time`` (any agent, incl. orchestrator): creates a
  ``ScheduleRequest`` via ``aios.core.schedule_service``. A normal request is
  batched into the secretary's briefing; only ``urgency="blocker"`` also pings
  the owner directly (best-effort).
- ``schedule_list_requests`` / ``schedule_decide_request`` (secretary): list
  pending requests and apply the owner's decision after he instructs in chat.
  Accepting creates the calendar event inside the service; a taken slot comes
  back as ``{ok: False, alternatives: [...]}`` so the secretary can re-offer.

Service functions are imported lazily so this module (and its registry
entries) loads even before the service lands.
"""

import inspect
import json
import logging
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)

_KNOWN_FIELDS = (
    "reason", "decision_needed", "owner_user_id", "duration_min", "urgency",
    "deadline_at", "requesting_agent_id", "requesting_team_id", "materials",
    "proposed_start", "proposed_start_iso",
)


def _parse_iso(value: str) -> datetime | None:
    s = (value or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _missing_from_error(msg: str) -> list[str]:
    return [f for f in _KNOWN_FIELDS if f in (msg or "")]


def _serialize_request(req) -> dict:
    extra = getattr(req, "extra_data", None) or {}
    if not isinstance(extra, dict):
        extra = {}
    return {
        "id": getattr(req, "id", "") or "",
        "org_id": getattr(req, "org_id", "") or "",
        "owner_user_id": getattr(req, "owner_user_id", "") or "",
        "requesting_agent_id": getattr(req, "requesting_agent_id", "") or "",
        "requesting_team_id": getattr(req, "requesting_team_id", "") or "",
        "reason": getattr(req, "reason", "") or "",
        "decision_needed": getattr(req, "decision_needed", "") or "",
        "materials": getattr(req, "materials", "") or "",
        "duration_min": getattr(req, "duration_min", None),
        "urgency": getattr(req, "urgency", "") or "",
        "status": getattr(req, "status", "") or "",
        "proposed_start": _iso(getattr(req, "proposed_start", None)),
        "proposed_end": _iso(getattr(req, "proposed_end", None)),
        "counter_count": getattr(req, "counter_count", 0) or 0,
        "event_id": getattr(req, "event_id", None),
        "deadline_at": _iso(getattr(req, "deadline_at", None)),
        "expires_at": _iso(getattr(req, "expires_at", None)),
        "decided_at": _iso(getattr(req, "decided_at", None)),
        "decision_note": getattr(req, "decision_note", "") or "",
        "extra_data": extra,
        "meeting_url": extra.get("meeting_url", "") or "",
    }


async def _resolve_owner_id(db, org_id: str, explicit: str) -> str:
    """explicit → first owner/founder/admin membership → any membership → ""."""
    explicit = (explicit or "").strip()
    if explicit or not org_id:
        return explicit
    try:
        from sqlalchemy import select

        from aios.db.models import OrganizationMembership

        rows = (
            await db.execute(
                select(OrganizationMembership)
                .where(OrganizationMembership.org_id == org_id)
                .order_by(OrganizationMembership.created_at.asc())
            )
        ).scalars().all()
    except Exception:
        logger.debug("owner resolution lookup failed org=%s", org_id, exc_info=True)
        return ""
    for role in ("owner", "founder", "admin"):
        for row in rows:
            if (row.role or "").lower() == role:
                return row.user_id or ""
    return (rows[0].user_id or "") if rows else ""


class RequestOwnerTimeInput(BaseModel):
    reason: str = Field(description="Motivo do pedido de tempo do dono")
    decision_needed: str = Field(description="Que decisão do dono é necessária")
    materials: str = Field(default="", description="Material/contexto anexado (texto ou link)")
    duration_min: int = Field(default=30, description="Duração estimada em minutos")
    urgency: str = Field(default="normal", description="normal | blocker")
    deadline_iso: str = Field(default="", description="Prazo ISO-8601, se houver")
    owner_user_id: str = Field(default="", description="Dono alvo (vazio = dono da org)")
    proposed_start_iso: str = Field(
        default="",
        description="Horário pedido pelo cliente (ISO-8601). Se informado, a disponibilidade do DONO é checada antes de criar: ocupado → ok=False com alternatives, nenhum pedido criado.",
    )
    meeting: bool = Field(
        default=False,
        description="True = pedido de reunião por vídeo do cliente com o dono: no accept do dono, o evento nasce com link AIOS Meet e o cliente é confirmado no mesmo canal (best-effort).",
    )
    client_name: str = Field(default="", description="Nome do cliente (meeting=True), p/ card da secretária")


class RequestOwnerTimeTool(BaseTool):
    name = "request_owner_time"
    description = (
        "Pede tempo do dono: cria pedido na pauta da secretária "
        "(motivo + decisão necessária obrigatórios). Urgency blocker também "
        "avisa o dono na hora. Com proposed_start_iso (cliente pedindo "
        "reunião), checa a agenda do DONO antes: ocupado retorna alternativas "
        "sem criar pedido; livre cria o pedido já pinado nesse horário. "
        "meeting=True: accept do dono gera evento com link AIOS Meet."
    )
    input_model = RequestOwnerTimeInput

    async def run(
        self,
        reason: str = "",
        decision_needed: str = "",
        materials: str = "",
        duration_min: int = 30,
        urgency: str = "normal",
        deadline_iso: str = "",
        owner_user_id: str = "",
        proposed_start_iso: str = "",
        meeting: bool = False,
        client_name: str = "",
    ) -> dict:
        # Pre-validate before touching DB/service: same shape the service
        # returns, so a missing-field answer never costs a session.
        missing = [f for f, v in (("reason", reason), ("decision_needed", decision_needed)) if not (v or "").strip()]
        if missing:
            return {"ok": False, "error": f"missing required fields: {', '.join(missing)}", "missing": missing}
        try:
            duration_min = int(duration_min or 30)
        except (TypeError, ValueError):
            return {"ok": False, "error": "duration_min inválido", "missing": ["duration_min"]}
        deadline_at = None
        if (deadline_iso or "").strip():
            deadline_at = _parse_iso(deadline_iso)
            if deadline_at is None:
                return {"ok": False, "error": f"deadline_iso inválido: {deadline_iso}", "missing": ["deadline_at"]}
        pinned_start = None
        if (proposed_start_iso or "").strip():
            pinned_start = _parse_iso(proposed_start_iso)
            if pinned_start is None:
                return {"ok": False, "error": f"proposed_start_iso inválido: {proposed_start_iso}", "missing": ["proposed_start"]}
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "org não resolvida (tool fora de agente)", "missing": []}
        urgency = (urgency or "normal").strip().lower()

        from aios.core import schedule_service
        from aios.db.engine import async_session

        explicit = (owner_user_id or "").strip() or (getattr(self, "_owner_user_id", "") or "")
        req = None
        _duplicate = False
        busy: dict | None = None
        extra_data: dict = {}
        try:
            async with async_session() as db:
                owner_id = await _resolve_owner_id(db, org_id, explicit)
                if pinned_start is not None:
                    # Availability-first, against the OWNER's calendar (not the
                    # actor's — a web guest actor would always read "free").
                    # No conflict titles leak to the client agent: only times.
                    chk = await schedule_service.is_free(
                        db, org_id, pinned_start,
                        pinned_start + timedelta(minutes=duration_min),
                        owner_user_id=owner_id or None,
                    )
                    if not (chk or {}).get("free", True):
                        alts = await schedule_service.next_free_slots(
                            db, org_id, duration_min, pinned_start,
                            owner_user_id=owner_id or None, count=3,
                        )
                        busy = {
                            "ok": False,
                            "free": False,
                            "error": "horário ocupado na agenda do dono",
                            "proposed_start": _iso(pinned_start),
                            "alternatives": [
                                (_iso(s) + "+00:00") if getattr(s, "tzinfo", None) is None else _iso(s)
                                for s in (alts or [])
                            ],
                        }
                if meeting:
                    extra_data["meeting"] = True
                    actor = (getattr(self, "_actor_user_id", "") or "").strip()
                    if actor and actor != owner_id:
                        # Return address for the accept-side confirmation:
                        # conversation external_id (web guest id / WhatsApp no).
                        extra_data["client_external_id"] = actor
                    if (client_name or "").strip():
                        extra_data["client_name"] = (client_name or "").strip()[:120]
                if busy is None and meeting and pinned_start is not None and extra_data.get("client_external_id"):
                    # Anti-spam bounds for guest-originated meeting requests:
                    # same client + same slot already pending -> return it;
                    # >5 meeting requests from same client in 24h -> refuse.
                    from datetime import datetime as _dt

                    from sqlalchemy import select as _select

                    from aios.db.models import ScheduleRequest as _SR

                    _actor = extra_data["client_external_id"]
                    _pinned_naive = (
                        pinned_start.astimezone(timezone.utc).replace(tzinfo=None)
                        if pinned_start.tzinfo is not None
                        else pinned_start
                    )
                    _pend = (await db.execute(
                        _select(_SR).where(
                            _SR.org_id == org_id,
                            _SR.status.in_(["pending", "proposed"]),
                            _SR.proposed_start == _pinned_naive,
                        )
                    )).scalars().all()
                    for _old in _pend:
                        if ((_old.extra_data or {}).get("client_external_id") or "") == _actor:
                            req = _old
                            _duplicate = True
                            break
                    if req is None:
                        _since = _dt.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
                        _recent = (await db.execute(
                            _select(_SR).where(
                                _SR.org_id == org_id,
                                _SR.created_at >= _since,
                            )
                        )).scalars().all()
                        _mine = sum(
                            1 for _r in _recent
                            if ((_r.extra_data or {}).get("client_external_id") or "") == _actor
                            and (_r.extra_data or {}).get("meeting")
                        )
                        if _mine >= 5:
                            return {
                                "ok": False,
                                "error": "limite de pedidos de reunião por cliente atingido (tente amanhã)",
                                "proposed_start": _iso(pinned_start),
                            }
                if busy is None and req is None:
                    req = await schedule_service.create_schedule_request(
                        db, org_id,
                        owner_user_id=owner_id,
                        requesting_agent_id=getattr(self, "_agent_id", "") or "",
                        requesting_team_id="",
                        reason=(reason or "").strip(),
                        decision_needed=(decision_needed or "").strip(),
                        materials=materials or "",
                        duration_min=duration_min,
                        urgency=urgency,
                        deadline_at=deadline_at,
                        proposed_start=pinned_start,
                        extra_data=extra_data,
                    )
                    await db.commit()
        except ValueError as e:
            msg = str(e)
            return {"ok": False, "error": msg, "missing": _missing_from_error(msg)}
        except Exception as e:
            logger.exception("request_owner_time failed org=%s", org_id)
            return {"ok": False, "error": f"falha ao criar pedido: {e}", "missing": []}

        if busy is not None:
            return busy

        out = _serialize_request(req)
        result = {
            "ok": True,
            "request_id": out["id"],
            "status": out["status"],
            "proposed_start": out["proposed_start"],
            "proposed_end": out["proposed_end"],
            "expires_at": out["expires_at"],
            "notified": False,
            "meeting": bool((out.get("extra_data") or {}).get("meeting")),
            "free": True,
            "duplicate": _duplicate,
        }
        if urgency == "blocker":
            # Best-effort only: a failed ping must not lose the request.
            # Normal requests batch into the secretary's briefing instead.
            try:
                from aios.core.owner_notify import deliver_owner

                text = (
                    f"Pedido de tempo urgente: {(reason or '').strip()[:200]}"
                    f" — decisão necessária: {(decision_needed or '').strip()[:200]}"
                )
                sent = await deliver_owner(org_id, text, urgency="info")
                result["notified"] = bool(sent and sent.get("ok"))
            except Exception:
                logger.debug("blocker notify failed org=%s", org_id, exc_info=True)
        return result


class ScheduleListRequestsInput(BaseModel):
    status: str = Field(default="proposed", description="proposed|accepted|declined|countered|expired|cancelled (vazio = todos)")
    limit: int = Field(default=50, description="Máx. de pedidos")
    owner_user_id: str = Field(default="", description="Filtro por dono (vazio = dono do contexto/org)")


class ScheduleListRequestsTool(BaseTool):
    name = "schedule_list_requests"
    description = "Lista pedidos de tempo do dono (secretária tria os propostos)."
    input_model = ScheduleListRequestsInput

    async def run(self, status: str = "proposed", limit: int = 50, owner_user_id: str = "") -> dict:
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "org não resolvida (tool fora de agente)", "requests": []}
        owner = (
            (owner_user_id or "").strip()
            or (getattr(self, "_owner_user_id", "") or "")
            or (getattr(self, "_actor_user_id", "") or "")
            or None
        )
        try:
            limit = max(1, min(200, int(limit or 50)))
        except (TypeError, ValueError):
            limit = 50
        from aios.core import schedule_service
        from aios.db.engine import async_session

        try:
            async with async_session() as db:
                rows = await schedule_service.list_schedule_requests(
                    db, org_id,
                    owner_user_id=owner,
                    status=(status or "").strip() or None,
                    limit=limit,
                )
                requests = [_serialize_request(r) for r in (rows or [])]
        except Exception as e:
            logger.exception("schedule_list_requests failed org=%s", org_id)
            return {"ok": False, "error": f"falha ao listar pedidos: {e}", "requests": []}
        return {"ok": True, "requests": requests, "count": len(requests)}


class ScheduleDecideRequestInput(BaseModel):
    request_id: str = Field(description="ID do pedido (de schedule_list_requests)")
    decision: str = Field(description="accept | decline | counter")
    new_start_iso: str = Field(default="", description="Novo início ISO-8601 (counter ou accept em outro horário)")
    note: str = Field(default="", description="Nota da decisão")


_DECISIONS = {
    "accept": "accept", "accepted": "accept", "approve": "accept", "approved": "accept",
    "decline": "decline", "declined": "decline", "reject": "decline", "rejected": "decline",
    "counter": "counter", "countered": "counter", "counter_propose": "counter", "propose": "counter",
}


async def _alternatives(org_id: str, owner: str | None, duration_min: int = 30, request_id: str = "") -> list:
    """Best-effort free slots via next_free_slots; signature-filtered kwargs.

    The service contract fixes next_free_slots' existence but not every param
    name, so pass only what its signature accepts.
    """
    try:
        from aios.core import schedule_service
        from aios.db.engine import async_session

        fn = getattr(schedule_service, "next_free_slots", None)
        if fn is None:
            return []
        async with async_session() as db:
            if request_id:
                try:
                    rows = await schedule_service.list_schedule_requests(
                        db, org_id, owner_user_id=owner, status=None, limit=200
                    )
                    for r in rows or []:
                        if getattr(r, "id", "") == request_id and getattr(r, "duration_min", None):
                            duration_min = int(r.duration_min)
                            break
                except Exception:
                    pass
            params = inspect.signature(fn).parameters
            now = datetime.now(timezone.utc)
            candidates = {
                "owner_user_id": owner, "duration_min": duration_min,
                "duration_minutes": duration_min, "minutes": duration_min,
                "count": 3, "n": 3, "limit": 3, "max_slots": 3, "slots": 3,
                "from_dt": now, "from_datetime": now, "start_after": now,
                "after": now, "start_from": now, "start": now,
            }
            kwargs = {k: v for k, v in candidates.items() if k in params and v not in (None, "")}
            res = await fn(db, org_id, **kwargs)
    except Exception:
        logger.debug("alternatives lookup failed org=%s", org_id, exc_info=True)
        return []
    if isinstance(res, dict):
        for key in ("slots", "alternatives", "next_free", "free"):
            if isinstance(res.get(key), list):
                res = res[key]
                break
        else:
            return []
    out = []
    for item in res or []:
        if isinstance(item, dict):
            out.append({k: _iso(v) if isinstance(v, datetime) else v for k, v in item.items()})
        elif isinstance(item, (list, tuple)) and item:
            out.append(_iso(item[0]))
        else:
            out.append(_iso(item))
    return out


async def _notify_client_email(org_id: str, extra: dict, text: str) -> bool:
    email = (extra.get("client_email") or "").strip()
    if not email:
        return False
    try:
        import asyncio

        from aios.tools.send_email import SendEmailTool

        tool = SendEmailTool()
        tool._org_id = org_id
        await asyncio.wait_for(
            tool.run(to=email, subject="Reunião confirmada — Pixor", body=text), timeout=10,
        )
        return True
    except Exception:
        logger.debug("client meeting email notify failed", exc_info=True)
        return False


async def _notify_client_meeting(org_id: str, out: dict) -> bool:
    """Best-effort confirmation to the client conversation on accept.

    Reuses the normal channel delivery (``deliver_message``): the client
    agent stored its conversation external_id on the request at creation.
    Web guests read it via the public-chat poll; WhatsApp goes through the
    channel adapter + guard. Any failure is silent — the accept already
    landed and the PA echoes the link to the owner meanwhile.
    """
    extra = out.get("extra_data") or {}
    link = out.get("meeting_url") or ""
    text = (
        f"✅ Reunião confirmada para {_iso(out.get('proposed_start'))}"
        f" (até {_iso(out.get('proposed_end'))})."
    )
    if link:
        text += f"\nEntre pelo link: {link}"
    else:
        text += "\nO link da videochamada chega aqui antes do horário."
    client_org = str(extra.get("client_org_id") or "")
    client_user = str(extra.get("client_user_id") or "")
    if client_org and client_org != org_id and client_user:
        # Requester is a member of another org: confirm inside THEIR
        # dashboard assistant thread (same bubble the PA answers in).
        try:
            from sqlalchemy import select

            from aios.db.engine import async_session
            from aios.db.models import Agent as _Agent, Conversation as _Conv, Message as _Msg

            async with async_session() as db:
                agent = (await db.execute(select(_Agent).where(
                    _Agent.org_id == client_org,
                    _Agent.agent_type == "personal_assistant",
                    _Agent.status == "active",
                ))).scalars().first()
                if agent is None:
                    return await _notify_client_email(org_id, extra, text)
                conv = (await db.execute(select(_Conv).where(
                    _Conv.org_id == client_org,
                    _Conv.agent_id == agent.id,
                    _Conv.external_id == f"user:{client_user}",
                ))).scalars().first()
                if conv is None:
                    conv = _Conv(
                        org_id=client_org, agent_id=agent.id, channel="dashboard",
                        external_id=f"user:{client_user}",
                        extra_data={"source": "assistant_bubble", "owner_user_id": client_user},
                    )
                    db.add(conv)
                    await db.flush()
                db.add(_Msg(conversation_id=conv.id, role="assistant", content=text, org_id=client_org))
                await db.commit()
                return True
        except Exception:
            logger.debug("client meeting notify (cross-org) failed org=%s", org_id, exc_info=True)
            return await _notify_client_email(org_id, extra, text)
    external_id = (extra.get("client_external_id") or "").strip()
    if not external_id or external_id == (out.get("owner_user_id") or ""):
        return await _notify_client_email(org_id, extra, text)
    try:
        from sqlalchemy import select

        from aios.db.engine import async_session
        from aios.db.models import Conversation

        async with async_session() as db:
            conv = (await db.execute(
                select(Conversation)
                .where(
                    Conversation.org_id == org_id,
                    Conversation.external_id == external_id,
                )
                .order_by(Conversation.created_at.desc())
            )).scalars().first()
        if conv is None:
            return await _notify_client_email(org_id, extra, text)
        from aios.core.delivery import deliver_message

        await deliver_message(
            None, conv.channel_connection_id or "", conv.id, text,
            json.dumps({"from_number": external_id}),
        )
        return True
    except Exception:
        logger.debug("client meeting notify failed org=%s", org_id, exc_info=True)
        return False


class ScheduleDecideRequestTool(BaseTool):
    name = "schedule_decide_request"
    description = (
        "Aplica a decisão do dono num pedido de tempo (secretária, após o dono "
        "instruir no chat). Accept cria o evento; slot ocupado retorna alternativas."
    )
    input_model = ScheduleDecideRequestInput

    async def run(
        self,
        request_id: str = "",
        decision: str = "",
        new_start_iso: str = "",
        note: str = "",
    ) -> dict:
        decision = _DECISIONS.get((decision or "").strip().lower(), "")
        if not (request_id or "").strip():
            return {"ok": False, "error": "missing required fields: request_id", "missing": ["request_id"]}
        if not decision:
            return {"ok": False, "error": "decision inválida (use accept|decline|counter)", "missing": ["decision"]}
        new_start = None
        if (new_start_iso or "").strip():
            new_start = _parse_iso(new_start_iso)
            if new_start is None:
                return {"ok": False, "error": f"new_start_iso inválido: {new_start_iso}", "missing": ["new_start"]}
        org_id = getattr(self, "_org_id", "") or ""
        if not org_id:
            return {"ok": False, "error": "org não resolvida (tool fora de agente)", "missing": []}
        owner = (
            (getattr(self, "_owner_user_id", "") or "")
            or (getattr(self, "_actor_user_id", "") or "")
            or None
        )

        from aios.core import schedule_service
        from aios.db.engine import async_session

        try:
            async with async_session() as db:
                req = await schedule_service.decide_schedule_request(
                    db, org_id, (request_id or "").strip(),
                    decision=decision,
                    note=note or "",
                    new_start=new_start,
                    owner_user_id=owner,
                )
                await db.commit()
        except ValueError as e:
            msg = str(e)
            result: dict = {"ok": False, "error": msg, "request_id": (request_id or "").strip()}
            low = msg.lower()
            if decision in ("accept", "counter") or any(
                w in low for w in ("slot", "taken", "occup", "conflit", "unavailable", "indispon")
            ):
                result["alternatives"] = await _alternatives(
                    org_id, owner, request_id=(request_id or "").strip()
                )
            return result
        except Exception as e:
            logger.exception("schedule_decide_request failed org=%s", org_id)
            return {"ok": False, "error": f"falha ao decidir pedido: {e}", "request_id": (request_id or "").strip()}

        out = _serialize_request(req)
        result = {"ok": True, "request_id": out["id"], "status": out["status"]}
        if decision == "accept":
            result["event_id"] = out["event_id"]
            result["proposed_start"] = out["proposed_start"]
            result["proposed_end"] = out["proposed_end"]
            if out.get("meeting_url"):
                result["meeting_url"] = out["meeting_url"]
            if (out.get("extra_data") or {}).get("meeting"):
                result["meeting"] = True
                result["client_notified"] = await _notify_client_meeting(org_id, out)
        return result


TOOL_REGISTRY["request_owner_time"] = {
    "code_reference": "aios.tools.schedule_requests.RequestOwnerTimeTool",
}
TOOL_REGISTRY["schedule_list_requests"] = {
    "code_reference": "aios.tools.schedule_requests.ScheduleListRequestsTool",
}
TOOL_REGISTRY["schedule_decide_request"] = {
    "code_reference": "aios.tools.schedule_requests.ScheduleDecideRequestTool",
}
