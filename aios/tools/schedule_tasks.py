"""Personal tasks + scheduling queries on the native core.

Tasks (create/list/complete/snooze/update) and read-only scheduling
helpers (is-free, agenda, next free) via aios.core.schedule_service.
Owner = asking user (_owner_user_id/_actor_user_id when injected);
"" means org-wide.
"""

import logging
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from aios.tools.base import BaseTool
from aios.tools.calendar import (
    _agent_of,
    _db_session,
    _generic,
    _iso,
    _naive_utc,
    _org_of,
    _owner_of,
    _parse_iso,
    _serialize_event,
    _serialize_task,
    _svc,
)
from aios.tools.registry import TOOL_REGISTRY

logger = logging.getLogger(__name__)


def _maybe_dt(raw) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    return _naive_utc(_parse_iso(str(raw)))


def _task_result(task) -> dict:
    if task is False or task is None:
        return {"ok": False, "error": "task não encontrada"}
    return {"ok": True, "task": _serialize_task(task), "task_id": _serialize_task(task)["id"]}


class PersonalTaskCreateInput(BaseModel):
    title: str = Field(description="Título da tarefa")
    due_iso: str = Field(default="", description="Prazo ISO-8601")
    remind_iso: str = Field(default="", description="Lembrete ISO-8601")
    notes: str = Field(default="", description="Notas")
    priority: int = Field(default=3, description="Prioridade (1=alta .. 5=baixa)")
    block_start_iso: str = Field(default="", description="Bloqueio de agenda: início ISO-8601")
    block_end_iso: str = Field(default="", description="Bloqueio de agenda: fim ISO-8601")
    deal_id: str = Field(default="", description="Deal CRM vinculado (opcional)")


class PersonalTaskCreateTool(BaseTool):
    name = "personal_task_create"
    description = "Cria tarefa pessoal (com prazo, lembrete e/ou bloqueio de agenda opcional)."
    input_model = PersonalTaskCreateInput

    async def run(
        self,
        title: str,
        due_iso: str = "",
        remind_iso: str = "",
        notes: str = "",
        priority: int = 3,
        block_start_iso: str = "",
        block_end_iso: str = "",
        deal_id: str = "",
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (title or "").strip():
            return {"ok": False, "error": "title obrigatório"}
        try:
            due_at, remind_at = _maybe_dt(due_iso), _maybe_dt(remind_iso)
            block_start, block_end = _maybe_dt(block_start_iso), _maybe_dt(block_end_iso)
        except Exception:
            return {"ok": False, "error": "data ISO inválida"}
        try:
            async with _db_session() as db:
                svc = _svc()
                task = await svc.create_task(
                    db, org_id,
                    title=title.strip(),
                    owner_user_id=_owner_of(self),
                    due_at=due_at,
                    remind_at=remind_at,
                    notes=(notes or "")[:4000],
                    priority=int(priority or 3),
                    block_start=block_start,
                    block_end=block_end,
                    source="assistant",
                    deal_id=(deal_id or "").strip() or None,
                    requested_by_agent_id=_agent_of(self),
                )
                return _task_result(task)
        except Exception as e:
            logger.warning("personal_task_create falhou: %s", e)
            return {"ok": False, "error": f"falha ao criar tarefa: {e}"}


class PersonalTaskListInput(BaseModel):
    status: str = Field(default="open", description="open|done|dropped")
    due_before_iso: str = Field(default="", description="Somente tarefas com prazo até (ISO-8601)")


class PersonalTaskListTool(BaseTool):
    name = "personal_task_list"
    description = "Lista tarefas pessoais abertas (ou por status), com prazo e bloqueio de agenda."
    input_model = PersonalTaskListInput

    async def run(self, status: str = "open", due_before_iso: str = "") -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            due_before = _maybe_dt(due_before_iso)
        except Exception:
            return {"ok": False, "error": "due_before_iso inválido"}
        try:
            async with _db_session() as db:
                svc = _svc()
                rows = await svc.list_tasks(
                    db, org_id,
                    owner_user_id=_owner_of(self) or None,
                    status=status or "open",
                    due_before=due_before,
                    limit=100,
                )
                tasks = [_serialize_task(t) for t in (rows or [])]
                return {"ok": True, "tasks": tasks, "count": len(tasks)}
        except Exception as e:
            logger.warning("personal_task_list falhou: %s", e)
            return {"ok": False, "error": f"falha ao listar tarefas: {e}"}


class PersonalTaskCompleteInput(BaseModel):
    task_id: str = Field(description="ID da tarefa")


class PersonalTaskCompleteTool(BaseTool):
    name = "personal_task_complete"
    description = "Marca uma tarefa pessoal como concluída."
    input_model = PersonalTaskCompleteInput

    async def run(self, task_id: str) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (task_id or "").strip():
            return {"ok": False, "error": "task_id obrigatório"}
        try:
            async with _db_session() as db:
                svc = _svc()
                task = await svc.complete_task(db, org_id, task_id)
                return _task_result(task)
        except Exception as e:
            logger.warning("personal_task_complete falhou: %s", e)
            return {"ok": False, "error": f"falha ao concluir tarefa: {e}"}


class PersonalTaskSnoozeInput(BaseModel):
    task_id: str = Field(description="ID da tarefa")
    remind_iso: str = Field(description="Novo lembrete ISO-8601")
    due_iso: str = Field(default="", description="Novo prazo ISO-8601 (opcional)")


class PersonalTaskSnoozeTool(BaseTool):
    name = "personal_task_snooze"
    description = "Adia lembrete (e opcionalmente prazo) de uma tarefa pessoal."
    input_model = PersonalTaskSnoozeInput

    async def run(self, task_id: str, remind_iso: str, due_iso: str = "") -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (task_id or "").strip():
            return {"ok": False, "error": "task_id obrigatório"}
        try:
            remind_at = _maybe_dt(remind_iso)
            due_at = _maybe_dt(due_iso)
        except Exception:
            return {"ok": False, "error": "data ISO inválida"}
        if remind_at is None:
            return {"ok": False, "error": "remind_iso obrigatório"}
        try:
            async with _db_session() as db:
                svc = _svc()
                task = await svc.snooze_task(db, org_id, task_id, remind_at, due_at)
                return _task_result(task)
        except Exception as e:
            logger.warning("personal_task_snooze falhou: %s", e)
            return {"ok": False, "error": f"falha ao adiar tarefa: {e}"}


class PersonalTaskUpdateInput(BaseModel):
    task_id: str = Field(description="ID da tarefa")
    title: str = Field(default="", description="Novo título")
    notes: str = Field(default="", description="Novas notas")
    due_iso: str = Field(default="", description="Novo prazo ISO-8601")
    block_start_iso: str = Field(default="", description="Novo bloqueio: início ISO-8601")
    block_end_iso: str = Field(default="", description="Novo bloqueio: fim ISO-8601")
    priority: int = Field(default=0, description="Nova prioridade (0 = manter)")


class PersonalTaskUpdateTool(BaseTool):
    name = "personal_task_update"
    description = "Atualiza campos de uma tarefa pessoal (título, notas, prazo, bloqueio, prioridade)."
    input_model = PersonalTaskUpdateInput

    async def run(
        self,
        task_id: str,
        title: str = "",
        notes: str = "",
        due_iso: str = "",
        block_start_iso: str = "",
        block_end_iso: str = "",
        priority: int = 0,
    ) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        if not (task_id or "").strip():
            return {"ok": False, "error": "task_id obrigatório"}
        fields: dict = {}
        if (title or "").strip():
            fields["title"] = title.strip()
        if notes:
            fields["notes"] = notes[:4000]
        try:
            if (due_iso or "").strip():
                fields["due_at"] = _maybe_dt(due_iso)
            if (block_start_iso or "").strip():
                fields["block_start"] = _maybe_dt(block_start_iso)
            if (block_end_iso or "").strip():
                fields["block_end"] = _maybe_dt(block_end_iso)
        except Exception:
            return {"ok": False, "error": "data ISO inválida"}
        if priority and int(priority) > 0:
            fields["priority"] = int(priority)
        if not fields:
            return {"ok": False, "error": "nada para atualizar"}
        try:
            async with _db_session() as db:
                svc = _svc()
                task = await svc.update_task(db, org_id, task_id, **fields)
                return _task_result(task)
        except Exception as e:
            logger.warning("personal_task_update falhou: %s", e)
            return {"ok": False, "error": f"falha ao atualizar tarefa: {e}"}


class ScheduleIsFreeInput(BaseModel):
    start_iso: str = Field(description="Início ISO-8601")
    duration_min: int = Field(default=30, description="Duração em minutos")


class ScheduleIsFreeTool(BaseTool):
    name = "schedule_is_free"
    description = "Verifica se um horário está livre; se ocupado, retorna conflitos e próximas alternativas."
    input_model = ScheduleIsFreeInput

    async def run(self, start_iso: str, duration_min: int = 30) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            start_naive = _naive_utc(_parse_iso(start_iso))
        except Exception:
            return {"ok": False, "error": f"start_iso inválido: {start_iso}"}
        duration_min = max(5, min(480, int(duration_min or 30)))
        end_naive = start_naive + timedelta(minutes=duration_min)
        owner = _owner_of(self)
        try:
            async with _db_session() as db:
                svc = _svc()
                chk = await svc.is_free(db, org_id, start_naive, end_naive, owner_user_id=owner or None)
                free = bool(chk.get("free", True)) if isinstance(chk, dict) else False
                out: dict = {
                    "ok": True,
                    "free": free,
                    "conflicts": _generic((chk or {}).get("conflicts") or []) if isinstance(chk, dict) else [],
                    "start": _iso(start_naive),
                    "end": _iso(end_naive),
                }
                if not free:
                    try:
                        slots = await svc.next_free_slots(
                            db, org_id, duration_min, start_naive,
                            owner_user_id=owner or None, count=3,
                        )
                        out["alternatives"] = [_iso(s) for s in (slots or [])]
                    except Exception:
                        out["alternatives"] = []
                return out
        except Exception as e:
            logger.warning("schedule_is_free falhou: %s", e)
            return {"ok": False, "error": f"falha ao verificar disponibilidade: {e}"}


class ScheduleAgendaInput(BaseModel):
    date: str = Field(description="Dia YYYY-MM-DD")
    timezone: str = Field(default="America/Sao_Paulo", description="IANA timezone")


class ScheduleAgendaTool(BaseTool):
    name = "schedule_agenda"
    description = "Agenda do dia: eventos, tarefas do dia, bloqueios, pedidos pendentes e lacunas livres."
    input_model = ScheduleAgendaInput

    async def run(self, date: str, timezone: str = "America/Sao_Paulo") -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            day = datetime.strptime((date or "").strip(), "%Y-%m-%d").date()
        except Exception:
            return {"ok": False, "error": f"data inválida: {date} (use YYYY-MM-DD)"}
        try:
            async with _db_session() as db:
                svc = _svc()
                # owner None = org-wide (service filters literally on ""; verified agenda_day)
                ag = await svc.agenda_day(
                    db, org_id, _owner_of(self) or None, day, tz_name=timezone or "America/Sao_Paulo"
                )
                if not isinstance(ag, dict):
                    ag = _generic(ag) or {}
                return {
                    "ok": True,
                    "date": ag.get("date") or day.isoformat(),
                    "events": [_serialize_event(e) for e in ag.get("events") or []],
                    "unavailable": [_serialize_event(e) for e in ag.get("unavailable") or []],
                    "tasks_due": [_serialize_task(t) for t in ag.get("tasks_due") or []],
                    "task_blocks": [_generic(t) for t in ag.get("task_blocks") or []],
                    "pending_requests": [_generic(r) for r in ag.get("pending_requests") or []],
                    "free_gaps": [_generic(g) for g in ag.get("free_gaps") or []],
                }
        except Exception as e:
            logger.warning("schedule_agenda falhou: %s", e)
            return {"ok": False, "error": f"falha ao montar agenda: {e}"}


class ScheduleNextFreeInput(BaseModel):
    duration_min: int = Field(default=30, description="Duração desejada em minutos")
    from_iso: str = Field(default="", description="Buscar a partir de (ISO-8601, default agora)")
    count: int = Field(default=3, description="Quantidade de horários")


class ScheduleNextFreeTool(BaseTool):
    name = "schedule_next_free"
    description = "Próximos horários livres de uma duração a partir de um instante."
    input_model = ScheduleNextFreeInput

    async def run(self, duration_min: int = 30, from_iso: str = "", count: int = 3) -> dict:
        org_id = _org_of(self)
        if not org_id:
            return {"ok": False, "error": "org_id não disponível no contexto da ferramenta"}
        try:
            from_naive = (
                _naive_utc(_parse_iso(from_iso))
                if (from_iso or "").strip()
                else datetime.now(timezone.utc).replace(tzinfo=None)
            )
        except Exception:
            return {"ok": False, "error": f"from_iso inválido: {from_iso}"}
        duration_min = max(5, min(480, int(duration_min or 30)))
        count = max(1, min(20, int(count or 3)))
        try:
            async with _db_session() as db:
                svc = _svc()
                slots = await svc.next_free_slots(
                    db, org_id, duration_min, from_naive,
                    owner_user_id=_owner_of(self) or None, count=count,
                )
                return {"ok": True, "slots": [_iso(s) for s in (slots or [])]}
        except Exception as e:
            logger.warning("schedule_next_free falhou: %s", e)
            return {"ok": False, "error": f"falha ao buscar horários livres: {e}"}


TOOL_REGISTRY["personal_task_create"] = {
    "code_reference": "aios.tools.schedule_tasks.PersonalTaskCreateTool"
}
TOOL_REGISTRY["personal_task_list"] = {
    "code_reference": "aios.tools.schedule_tasks.PersonalTaskListTool"
}
TOOL_REGISTRY["personal_task_complete"] = {
    "code_reference": "aios.tools.schedule_tasks.PersonalTaskCompleteTool"
}
TOOL_REGISTRY["personal_task_snooze"] = {
    "code_reference": "aios.tools.schedule_tasks.PersonalTaskSnoozeTool"
}
TOOL_REGISTRY["personal_task_update"] = {
    "code_reference": "aios.tools.schedule_tasks.PersonalTaskUpdateTool"
}
TOOL_REGISTRY["schedule_is_free"] = {
    "code_reference": "aios.tools.schedule_tasks.ScheduleIsFreeTool"
}
TOOL_REGISTRY["schedule_agenda"] = {
    "code_reference": "aios.tools.schedule_tasks.ScheduleAgendaTool"
}
TOOL_REGISTRY["schedule_next_free"] = {
    "code_reference": "aios.tools.schedule_tasks.ScheduleNextFreeTool"
}
