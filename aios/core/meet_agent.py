"""AIOS Meet agent bot: silent LiveKit participant that transcribes + summarizes.

Joined lazily on first token mint (``aios/api/meet.py: ensure_bot``). Each
participant's audio track is consumed at 16 kHz, buffered per speaker, and
flushed as a WAV chunk (8 s of speech, or 1.5 s silence gap) through the
existing ``transcribe_audio`` (self-hosted Whisper or OpenAI fallback) into
``meeting_transcript_segments``. On room finish (LiveKit webhook) the
transcript becomes an LLM summary + per-person action items → owner Slack
notify + PersonalTasks.

shortcut: bot runs in the app process guarded by an in-process registry;
move to the worker role when the app scales horizontally.
"""

import asyncio
import io
import logging
import wave
from array import array

logger = logging.getLogger(__name__)

CHUNK_SECONDS = 8.0
SILENCE_FLUSH_SECONDS = 1.5
PEAK_THRESHOLD = 300  # int16 amplitude; below = silence/backup-noise only

_running: dict[str, asyncio.Task] = {}


async def ensure_bot(room: str, org_id: str) -> None:
    task = _running.get(room)
    if task is not None and not task.done():
        return
    new_task = asyncio.create_task(_run_bot(room, org_id))
    _running[room] = new_task
    new_task.add_done_callback(lambda _t, r=room: _running.pop(r, None))


def _wav_bytes(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _peak(data: bytes) -> int:
    a = array("h")
    usable = len(data) - (len(data) % 2)
    if usable <= 0:
        return 0
    a.frombytes(data[:usable])
    return max((abs(x) for x in a), default=0)


async def _flush_segment(session_id: str, org_id: str, speaker_name: str, speaker_identity: str, pcm: bytes) -> None:
    if not pcm:
        return
    try:
        from aios.core.meet import _utcnow_naive
        from aios.core.voice import transcribe_audio

        res = await transcribe_audio(_wav_bytes(pcm), language="pt", filename="audio.wav")
        text = (res.get("text") or "").strip() if res.get("ok") else ""
        if not text:
            if not res.get("ok"):
                logger.warning("meet_agent: transcribe falhou speaker=%s err=%s", speaker_name, str(res.get("error"))[:200])
            return
        from aios.db.engine import async_session
        from aios.db.models import MeetingTranscriptSegment

        async with async_session() as sess:
            sess.add(MeetingTranscriptSegment(
                org_id=org_id, session_id=session_id,
                speaker_name=speaker_name[:255], speaker_identity=speaker_identity[:255],
                text=text[:4000], seg_at=_utcnow_naive(),
            ))
            await sess.commit()
    except Exception:
        logger.warning("meet_agent: flush falhou sala=%s speaker=%s", session_id, speaker_name, exc_info=True)


async def _consume_participant(room_name: str, session_id: str, org_id: str, participant, track) -> None:
    from livekit.rtc import AudioStream

    name = (getattr(participant, "name", "") or getattr(participant, "identity", "") or "Participante")[:255]
    identity = getattr(participant, "identity", "") or ""
    buf = bytearray()
    last_voice: float | None = None
    loop = asyncio.get_running_loop()
    try:
        stream = AudioStream.from_track(track=track, sample_rate=16000, num_channels=1)
        async for event in stream:
            frame = getattr(event, "frame", event)
            data = bytes(frame.data)
            now = loop.time()
            if _peak(data) > PEAK_THRESHOLD:
                buf.extend(data)
                last_voice = now
                if len(buf) >= int(CHUNK_SECONDS * 16000 * 2):
                    await _flush_segment(session_id, org_id, name, identity, bytes(buf))
                    buf.clear()
            elif buf and last_voice is not None and now - last_voice >= SILENCE_FLUSH_SECONDS:
                await _flush_segment(session_id, org_id, name, identity, bytes(buf))
                buf.clear()
    except Exception:
        logger.warning("meet_agent: consume falhou sala=%s speaker=%s", room_name, name, exc_info=True)
    finally:
        if buf:
            await _flush_segment(session_id, org_id, name, identity, bytes(buf))


async def _run_bot(room_name: str, org_id: str) -> None:
    from livekit.rtc import RemoteAudioTrack, Room

    from aios.core.meet import _lk_cfg, get_or_create_session, mint_token
    from aios.db.engine import async_session

    ws_url, _, _ = _lk_cfg()
    if not ws_url:
        return
    from aios.config import settings as _settings

    internal_url = (_settings.livekit_internal_url or "").rstrip("/") or ws_url
    consumers: set[asyncio.Task] = set()
    done = asyncio.Event()
    room = Room()
    saw_human = {"v": False}

    def _mark_human(participant=None):
        if participant is None or (getattr(participant, "identity", "") or "") != "bot:aios-agent":
            saw_human["v"] = True

    def _on_track_subscribed(track, publication, participant):
        logger.info("meet_agent: track %s kind=%s participant=%s", type(track).__name__, getattr(track, "kind", None), getattr(participant, "identity", ""))
        _mark_human(participant)
        if not isinstance(track, RemoteAudioTrack):
            return

        async def _spawn():
            async with async_session() as sess:
                session = await get_or_create_session(sess, org_id, room_name)
                await sess.commit()
                sid = session.id
            t = asyncio.create_task(_consume_participant(room_name, sid, org_id, participant, track))
            consumers.add(t)
            t.add_done_callback(consumers.discard)

        asyncio.create_task(_spawn())

    room.on("track_subscribed", _on_track_subscribed)
    room.on("participant_connected", lambda p: _mark_human(p))
    room.on("disconnected", lambda *a: done.set())
    watcher: asyncio.Task | None = None
    try:
        token = mint_token(room_name, "bot:aios-agent", "Agente AIOS", "agent", org_id)
        await room.connect(internal_url, token)
        try:
            from aios.core.meet import _utcnow_naive

            async with async_session() as sess:
                session = await get_or_create_session(sess, org_id, room_name)
                if not session.started_at:
                    session.started_at = _utcnow_naive()
                    session.status = "live"
                    await sess.commit()
        except Exception:
            logger.warning("meet_agent: stamp started_at falhou sala=%s", room_name, exc_info=True)
        # Tracks published before we joined arrive via remote_participants snapshot.
        for participant in list(room.remote_participants.values()):
            for pub in participant.track_publications.values():
                if pub.track is not None and isinstance(pub.track, RemoteAudioTrack):
                    _on_track_subscribed(pub.track, pub, participant)

        async def _watch_empty():
            empty_since = None
            loop = asyncio.get_running_loop()
            while not done.is_set():
                await asyncio.sleep(2)
                humans = [p for p in room.remote_participants.values() if p.identity != "bot:aios-agent"]
                if humans:
                    saw_human["v"] = True
                    empty_since = None
                    continue
                if saw_human["v"]:
                    if empty_since is None:
                        empty_since = loop.time()
                    elif loop.time() - empty_since >= 5:
                        done.set()
                        return

        watcher = asyncio.create_task(_watch_empty())
        await asyncio.wait_for(done.wait(), timeout=4 * 3600)
    except asyncio.TimeoutError:
        logger.info("meet_agent: sala %s timeout 4h, desconectando bot", room_name)
    except Exception:
        logger.warning("meet_agent: bot falhou sala=%s", room_name, exc_info=True)
    finally:
        if watcher is not None:
            watcher.cancel()
        try:
            await room.disconnect()
        except Exception:
            pass
        if consumers:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*list(consumers), return_exceptions=True), timeout=20
                )
            except asyncio.TimeoutError:
                for t in list(consumers):
                    t.cancel()
        # Webhook delivery to the app is best-effort (IP/self-signed topology);
        # the bot is always present, so it finalizes the session itself.
        # post_meeting is idempotent (summary guard), safe if webhook also fires.
        try:
            from aios.core.meet import _utcnow_naive, get_or_create_session

            async with async_session() as sess:
                session = await get_or_create_session(sess, org_id, room_name)
                if session.status != "ended":
                    now = _utcnow_naive()
                    session.status = "ended"
                    session.ended_at = now
                    start = session.started_at or now
                    session.duration_seconds = max(0, int((now - start).total_seconds()))
                    await sess.commit()
                sid = session.id
            asyncio.create_task(post_meeting(sid))
        except Exception:
            logger.warning("meet_agent: finalize falhou sala=%s", room_name, exc_info=True)


# --- post-meeting summary ------------------------------------------------------

SUMMARY_SYSTEM = (
    "Você é o secretário da reunião. A partir da transcrição, escreva em português: "
    "uma seção 'Resumo' com os pontos principais (bullets curtos) e uma seção 'Ações' "
    "com uma linha por ação no formato '- [Nome] descrição da ação'. Só inclua o que "
    "a transcrição sustenta; se não houver ações claras, escreva '- [Equipe] nenhuma ação definida'."
)


async def post_meeting(session_id: str) -> None:
    try:
        from aios.db.engine import async_session
        from aios.db.models import MeetingSession, MeetingTranscriptSegment, PersonalTask
        from sqlalchemy import select

        async with async_session() as sess:
            session = await sess.get(MeetingSession, session_id)
            if session is None or session.summary:
                return
            segs = (await sess.execute(
                select(MeetingTranscriptSegment)
                .where(MeetingTranscriptSegment.session_id == session_id)
                .order_by(MeetingTranscriptSegment.seg_at.asc(), MeetingTranscriptSegment.id.asc())
            )).scalars().all()
            if not segs:
                return
            org_id = str(session.org_id)
            room_name = session.room_name
            title = session.title or room_name
            event_id = session.calendar_event_id
            lines = []
            for s in segs:
                ts = s.seg_at.strftime("%H:%M") if s.seg_at else ""
                lines.append(f"[{s.speaker_name} {ts}] {s.text}")
            transcript = "\n".join(lines)[-12000:]

            from aios.core.providers import OpenRouterProvider

            msg = await OpenRouterProvider().chat(
                [
                    {"role": "system", "content": SUMMARY_SYSTEM},
                    {"role": "user", "content": f"Reunião: {title}\n\n{transcript}"},
                ],
                model="openai/gpt-4o-mini",
                temperature=0.2,
                max_tokens=1200,
            )
            summary = (msg.get("content") or "").strip()
            if not summary:
                return
            session.summary = summary[:8000]

            created = 0
            for line in summary.splitlines():
                line = line.strip().lstrip("-• ").strip()
                if not line.startswith("[") or "]" not in line:
                    continue
                who, action = line[1:].split("]", 1)
                action = action.strip()
                if not action or created >= 20:
                    continue
                sess.add(PersonalTask(
                    org_id=org_id, owner_user_id="", title=action[:255],
                    notes=f"Ação da reunião '{title}' ({who.strip()}): {summary[:1000]}",
                    source="meet_agent", event_id=event_id,
                    extra_data={"session_id": session_id, "assignee_name": who.strip()[:120]},
                ))
                created += 1
            await sess.commit()
            logger.info("meet_agent: resumo sala=%s tarefas=%d", room_name, created)

        try:
            from aios.core.owner_notify import deliver_owner

            await deliver_owner(org_id, f"📋 Reunião \"{title}\" — resumo do Agente AIOS:\n{summary[:1500]}")
        except Exception:
            logger.warning("meet_agent: deliver_owner falhou sala=%s", room_name, exc_info=True)
    except Exception:
        logger.exception("meet_agent: post_meeting falhou session=%s", session_id)
