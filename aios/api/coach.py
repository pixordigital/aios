"""Sales Coach API: call-transcript analysis + objection simulation drills.

Org-member surface (/api/coach). Analysis/drill turns are gated by
check_org_limits (LLM spend). Transcripts come from pasted text or ended
Meet sessions (segments joined; honest error when STT produced none).
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from aios.core import coach as coach_core
from aios.core.limits import check_org_limits
from aios.db.backend import DatabaseBackend, get_db_backend
from aios.db.models import CoachDrill, CoachReport, MeetingSession, MeetingTranscriptSegment, PersonalTask, User

from .deps import get_current_user, get_org_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/coach", tags=["coach"])


class AnalyzeRequest(BaseModel):
    title: str = Field(default="", max_length=255)
    transcript: str = Field(default="", max_length=60000)
    session_room: str = Field(default="", max_length=120)


class DrillCreateRequest(BaseModel):
    objection_type: str = Field(default="preco", max_length=30)
    persona_name: str = Field(default="", max_length=120)


class DrillMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


async def _gate(db, org_id: str) -> None:
    allowed, reason = await check_org_limits(org_id, db)
    if not allowed:
        raise HTTPException(403, reason)


def _report_out(r: CoachReport) -> dict:
    return {
        "id": r.id, "title": r.title, "source_type": r.source_type, "source_ref": r.source_ref,
        "score": r.score, "analysis": r.analysis or {},
        "created_at": r.created_at.isoformat() if r.created_at else "",
    }


def _drill_out(d: CoachDrill) -> dict:
    return {
        "id": d.id, "objection_type": d.objection_type, "persona_name": d.persona_name,
        "status": d.status, "messages": d.messages or [], "score": d.score,
        "feedback": d.feedback or {},
        "created_at": d.created_at.isoformat() if d.created_at else "",
    }


async def _session_transcript(db, org_id: str, room: str) -> tuple[str, str]:
    session = (await db.execute(
        select(MeetingSession).where(MeetingSession.org_id == org_id, MeetingSession.room_name == room)
    )).scalars().first()
    if session is None:
        raise HTTPException(404, "Reunião não encontrada")
    segs = (await db.execute(
        select(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.session_id == session.id)
        .order_by(MeetingTranscriptSegment.seg_at.asc(), MeetingTranscriptSegment.id.asc())
    )).scalars().all()
    text = "\n".join(f"[{s.speaker_name}] {s.text}" for s in segs).strip()
    if not text:
        raise HTTPException(400, "Esta reunião não tem transcrição (STT desligado?). Cole o texto da call.")
    return text, session.title or ""


async def _require_enabled(db, org_id: str) -> None:
    from aios.db.models import Organization

    org = await db.get(Organization, org_id)
    if not coach_core.coach_enabled_for(org):
        raise HTTPException(403, "Coach de Vendas desligado nas configurações da organização")


async def _run_analysis(db, org_id: str, created_by: str, title: str, transcript: str,
                          source_type: str, source_ref: str) -> CoachReport:
    try:
        analysis = await coach_core.analyze_transcript(transcript, title)
    except Exception:
        logger.warning("coach: analyze falhou org=%s", org_id, exc_info=True)
        raise HTTPException(502, "Falha ao analisar a call (provedor de IA). Tente de novo.")
    report = CoachReport(
        org_id=org_id, title=title[:255], source_type=source_type, source_ref=source_ref,
        score=analysis.get("score_geral"), analysis=analysis, created_by=created_by,
    )
    db.add(report)
    await db.flush()
    for step in (analysis.get("proximos_passos") or [])[:10]:
        try:
            db.add(PersonalTask(
                org_id=org_id, owner_user_id="", title=f"[Coach] {step}"[:255],
                notes=f"Próximo passo da análise '{title}' (nota {analysis.get('score_geral')}).",
                source="sales_coach", extra_data={"report_id": report.id},
            ))
        except Exception:
            logger.warning("coach: task falhou", exc_info=True)
    await db.commit()
    await db.refresh(report)
    return report


@router.post("/analyze")
async def analyze(
    body: AnalyzeRequest,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    await _gate(db, org_id)
    source_type, source_ref = "text", ""
    if body.session_room:
        transcript, sess_title = await _session_transcript(db, org_id, body.session_room)
        source_type, source_ref = "meet_session", body.session_room
        title = body.title or sess_title or body.session_room
    else:
        transcript = (body.transcript or "").strip()
        if len(transcript) < 200:
            raise HTTPException(400, "Transcrição muito curta (mínimo ~200 caracteres).")
        title = body.title or "Call comercial"
    report = await _run_analysis(db, org_id, str(user.id), title, transcript, source_type, source_ref)
    return _report_out(report)


class AnalyzeLiveRequest(BaseModel):
    session_room: str = Field(..., max_length=120)


@router.post("/analyze-live")
async def analyze_live(
    body: AnalyzeLiveRequest,
    request: Request,
    db: DatabaseBackend = Depends(get_db_backend),
):
    """In-call analysis from the Meet 'Agente AIOS' tab (member lk-token only)."""
    from .meet import _lk_auth

    meta = _lk_auth(request)
    if str(meta.get("role") or "") != "member":
        raise HTTPException(403, "Análise ao vivo disponível apenas para membros logados")
    org_id = str(meta.get("org_id") or "")
    if not org_id:
        raise HTTPException(401, "Token de reunião inválido")
    await _require_enabled(db, org_id)
    await _gate(db, org_id)
    transcript, sess_title = await _session_transcript(db, org_id, body.session_room)
    report = await _run_analysis(
        db, org_id, "meet-live", sess_title or body.session_room, transcript,
        "meet_session", body.session_room,
    )
    return _report_out(report)


@router.get("/reports")
async def list_reports(
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    rows = (await db.execute(
        select(CoachReport).where(CoachReport.org_id == org_id)
        .order_by(CoachReport.created_at.desc()).limit(20)
    )).scalars().all()
    return {"reports": [_report_out(r) for r in rows]}


@router.get("/sessions")
async def list_sessions(
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    """Ended Meet sessions with transcript segment counts (coach picker)."""
    await _require_enabled(db, org_id)
    rows = (await db.execute(
        select(MeetingSession).where(
            MeetingSession.org_id == org_id, MeetingSession.status == "ended",
        ).order_by(MeetingSession.ended_at.desc()).limit(20)
    )).scalars().all()
    out = []
    for sess in rows:
        res = await db.execute(
            select(MeetingTranscriptSegment.id).where(MeetingTranscriptSegment.session_id == sess.id).limit(500)
        )
        count = len(res.scalars().all())
        out.append({
            "room": sess.room_name, "title": sess.title or sess.room_name,
            "ended_at": sess.ended_at.isoformat() if sess.ended_at else "",
            "segments": count,
        })
    return {"sessions": out}


@router.post("/drills")
async def create_drill(
    body: DrillCreateRequest,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    await _gate(db, org_id)
    otype, pname, _desc = coach_core.drill_persona(body.objection_type)
    persona_name = (body.persona_name or "").strip()[:120] or pname
    drill = CoachDrill(
        org_id=org_id, objection_type=otype, persona_name=persona_name,
        status="active",
        messages=[{"role": "assistant", "content": coach_core.drill_opener(otype, persona_name)}],
        created_by=str(user.id),
    )
    db.add(drill)
    await db.commit()
    await db.refresh(drill)
    return _drill_out(drill)


async def _get_drill(db, org_id: str, drill_id: str) -> CoachDrill:
    drill = (await db.execute(
        select(CoachDrill).where(CoachDrill.org_id == org_id, CoachDrill.id == drill_id)
    )).scalars().first()
    if drill is None:
        raise HTTPException(404, "Treino não encontrado")
    return drill


@router.get("/drills/{drill_id}")
async def get_drill(
    drill_id: str,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    return _drill_out(await _get_drill(db, org_id, drill_id))


@router.post("/drills/{drill_id}/message")
async def drill_message(
    drill_id: str,
    body: DrillMessageRequest,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    await _gate(db, org_id)
    drill = await _get_drill(db, org_id, drill_id)
    if drill.status != "active":
        raise HTTPException(409, "Treino já encerrado — inicie um novo.")
    messages = list(drill.messages or [])
    messages.append({"role": "user", "content": body.content.strip()[:4000]})
    try:
        reply = await coach_core.drill_reply(messages, drill.objection_type, drill.persona_name)
    except Exception:
        logger.warning("coach: drill_reply falhou drill=%s", drill_id, exc_info=True)
        raise HTTPException(502, "Falha no agente do prospect. Tente de novo.")
    messages.append({"role": "assistant", "content": reply.strip()[:2000]})
    drill.messages = messages
    await db.commit()
    await db.refresh(drill)
    return _drill_out(drill)


@router.post("/drills/{drill_id}/finish")
async def drill_finish(
    drill_id: str,
    user: User = Depends(get_current_user),
    org_id: str = Depends(get_org_id),
    db: DatabaseBackend = Depends(get_db_backend),
):
    await _require_enabled(db, org_id)
    await _gate(db, org_id)
    drill = await _get_drill(db, org_id, drill_id)
    if drill.status == "done":
        return _drill_out(drill)
    messages = list(drill.messages or [])
    if len(messages) < 2:
        raise HTTPException(400, "Treino sem troca de mensagens ainda.")
    try:
        feedback = await coach_core.score_drill(messages, drill.objection_type)
    except Exception:
        logger.warning("coach: score_drill falhou drill=%s", drill_id, exc_info=True)
        raise HTTPException(502, "Falha ao avaliar o treino. Tente de novo.")
    drill.status = "done"
    drill.score = feedback.get("nota")
    drill.feedback = feedback
    await db.commit()
    await db.refresh(drill)
    return _drill_out(drill)
