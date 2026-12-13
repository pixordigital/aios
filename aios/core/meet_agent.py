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
_coach_state: dict[str, dict] = {}
_speak_queues: dict[str, asyncio.Queue] = {}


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


async def _flush_segment(session_id: str, org_id: str, speaker_name: str, speaker_identity: str, pcm: bytes, room_name: str = "", is_prospect: bool = False) -> None:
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
        if is_prospect and room_name:
            st = _coach_state.setdefault(room_name, {"dirty_words": 0, "last_run": 0.0})
            st["dirty_words"] = int(st.get("dirty_words") or 0) + len(text.split())
    except Exception:
        logger.warning("meet_agent: flush falhou sala=%s speaker=%s", session_id, speaker_name, exc_info=True)


async def _consume_participant(room_name: str, session_id: str, org_id: str, participant, track) -> None:
    from livekit.rtc import AudioStream

    name = (getattr(participant, "name", "") or getattr(participant, "identity", "") or "Participante")[:255]
    identity = getattr(participant, "identity", "") or ""
    _role = ""
    try:
        import json as _json

        _role = str((_json.loads(getattr(participant, "metadata", "") or "{}") or {}).get("role") or "")
    except Exception:
        _role = ""
    is_prospect = _role != "member"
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
                    await _flush_segment(session_id, org_id, name, identity, bytes(buf), room_name=room_name, is_prospect=is_prospect)
                    buf.clear()
            elif buf and last_voice is not None and now - last_voice >= SILENCE_FLUSH_SECONDS:
                await _flush_segment(session_id, org_id, name, identity, bytes(buf), room_name=room_name, is_prospect=is_prospect)
                buf.clear()
    except Exception:
        logger.warning("meet_agent: consume falhou sala=%s speaker=%s", room_name, name, exc_info=True)
    finally:
        if buf:
            await _flush_segment(session_id, org_id, name, identity, bytes(buf), room_name=room_name, is_prospect=is_prospect)


async def _coach_loop(room_name: str, org_id: str, done: asyncio.Event) -> None:
    """Realtime coach: when prospect speech accumulates, analyze + push tip."""
    from aios.core.coach import coach_enabled_for, coach_tip

    state = _coach_state.setdefault(room_name, {"dirty_words": 0, "last_run": 0.0})
    loop = asyncio.get_running_loop()
    while not done.is_set():
        await asyncio.sleep(3)
        if int(state.get("dirty_words") or 0) < 20 or loop.time() - float(state.get("last_run") or 0) < 20:
            continue
        state["dirty_words"] = 0
        state["last_run"] = loop.time()
        try:
            from sqlalchemy import select

            from aios.core.meet import _utcnow_naive
            from aios.db.engine import async_session
            from aios.db.models import MeetingSession, MeetingTranscriptSegment, Organization

            async with async_session() as sess:
                org = await sess.get(Organization, org_id)
                if not coach_enabled_for(org):
                    continue
                session = (await sess.execute(
                    select(MeetingSession).where(MeetingSession.room_name == room_name)
                )).scalars().first()
                if session is None:
                    continue
                segs = (await sess.execute(
                    select(MeetingTranscriptSegment)
                    .where(MeetingTranscriptSegment.session_id == session.id)
                    .order_by(MeetingTranscriptSegment.seg_at.desc(), MeetingTranscriptSegment.id.desc())
                    .limit(14)
                )).scalars().all()
                dialogue = [{"speaker": s.speaker_name, "text": s.text} for s in reversed(segs)]
                tip = await coach_tip(dialogue)
                if not tip.get("argumentos") and not tip.get("objecao"):
                    continue
                tip["ts"] = _utcnow_naive().isoformat()
                extra = dict(session.extra_data or {})
                extra["coach_tips"] = ([tip] + list(extra.get("coach_tips") or []))[:5]
                session.extra_data = extra
                await sess.commit()
        except Exception:
            logger.warning("meet_agent: coach loop falhou sala=%s", room_name, exc_info=True)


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
    speak_task: asyncio.Task | None = None
    coach_task: asyncio.Task | None = None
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
        try:
            from livekit.rtc import AudioSource, LocalAudioTrack

            _voice_src = AudioSource(sample_rate=16000, num_channels=1)
            _voice_track = LocalAudioTrack.create_audio_track("aios-voice", _voice_src)
            _pub = room.localParticipant.publish_track(_voice_track)
            if asyncio.iscoroutine(_pub):
                await _pub
            _queue: asyncio.Queue = asyncio.Queue()
            _speak_queues[room_name] = _queue
            speak_task = asyncio.create_task(_speak_loop(_queue, _voice_src))
        except Exception:
            logger.warning("meet_agent: voice track falhou sala=%s", room_name, exc_info=True)
        coach_task = asyncio.create_task(_coach_loop(room_name, org_id, done))
        # Tracks published before we joined arrive via remote_participants snapshot.
        for participant in list(room.remote_participants.values()):
            for pub in participant.track_publications.values():
                if pub.track is not None and isinstance(pub.track, RemoteAudioTrack):
                    _on_track_subscribed(pub.track, pub, participant)

        async def _watch_empty():
            empty_since = None
            loop = asyncio.get_running_loop()
            wait_started = loop.time()
            while not done.is_set():
                await asyncio.sleep(2)
                humans = [p for p in room.remote_participants.values() if p.identity != "bot:aios-agent"]
                if humans:
                    saw_human["v"] = True
                    empty_since = None
                    continue
                if not saw_human["v"]:
                    # Minted but nobody ever joined: don't squat the room.
                    if loop.time() - wait_started >= 120:
                        done.set()
                        return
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
        if speak_task is not None:
            speak_task.cancel()
        if coach_task is not None:
            coach_task.cancel()
        _coach_state.pop(room_name, None)
        _speak_queues.pop(room_name, None)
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


# --- agent voice replies (best-effort; text reply always lands in panel) ------

async def _speak_loop(queue: asyncio.Queue, source) -> None:
    from array import array as _array

    while True:
        text = await queue.get()
        try:
            import base64 as _b64

            import miniaudio

            from aios.core.voice import synthesize

            res = await synthesize(text[:800])
            if not res.get("ok") or not res.get("audio_base64"):
                logger.warning("meet_agent: tts falhou err=%s", str(res.get("error"))[:160])
                continue
            raw = _b64.b64decode(res["audio_base64"])
            decoded = miniaudio.decode(
                raw, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=16000
            )
            pcm = decoded.samples.tobytes()
            from livekit.rtc import AudioFrame

            frame_bytes = 1600 * 2
            for off in range(0, len(pcm) - frame_bytes + 1, frame_bytes):
                fr = AudioFrame.create(16000, 1, 1600)
                fr.data[:] = _array("h", pcm[off:off + frame_bytes])
                await source.capture_frame(fr)
                await asyncio.sleep(0.095)
        except Exception:
            logger.warning("meet_agent: speak falhou", exc_info=True)


async def speak_when_ready(room_name: str, conversation_id: str, after_msg_id: str) -> None:
    """Poll the meet conversation for the assistant reply, then queue TTS."""
    queue = _speak_queues.get(room_name)
    if queue is None:
        return
    try:
        from aios.db.engine import async_session
        from aios.db.models import Message
        from sqlalchemy import select

        async with async_session() as sess:
            user_msg = await sess.get(Message, after_msg_id)
            if user_msg is None:
                return
            after_ts = user_msg.created_at
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 120
        while loop.time() < deadline:
            async with async_session() as sess:
                reply = (await sess.execute(
                    select(Message).where(
                        Message.conversation_id == conversation_id,
                        Message.role == "assistant",
                        Message.created_at > after_ts,
                    ).order_by(Message.created_at.asc()).limit(1)
                )).scalars().first()
                if reply is not None and (reply.content or "").strip():
                    await queue.put(reply.content.strip())
                    return
            await asyncio.sleep(2)
    except Exception:
        logger.warning("meet_agent: speak_when_ready falhou sala=%s", room_name, exc_info=True)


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
                from aios.core.coach import analyze_transcript, coach_enabled_for
                from aios.db.models import CoachReport, Organization as _Org

                org_row = await sess.get(_Org, org_id)
                if coach_enabled_for(org_row):
                    analysis = await analyze_transcript(transcript, title)
                    sess.add(CoachReport(
                        org_id=org_id, title=title[:255], source_type="meet_session",
                        source_ref=room_name, score=analysis.get("score_geral"),
                        analysis=analysis, created_by="meet-bot",
                        extra_data={"auto": True, "session_id": session_id},
                    ))
                    await sess.commit()
            except Exception:
                logger.warning("meet_agent: coach auto-analysis falhou sala=%s", room_name, exc_info=True)

        try:
            from aios.core.owner_notify import deliver_owner

            await deliver_owner(org_id, f"📋 Reunião \"{title}\" — resumo do Agente AIOS:\n{summary[:1500]}")
        except Exception:
            logger.warning("meet_agent: deliver_owner falhou sala=%s", room_name, exc_info=True)
    except Exception:
        logger.exception("meet_agent: post_meeting falhou session=%s", session_id)
