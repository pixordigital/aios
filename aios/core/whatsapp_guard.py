import logging
import os
import time
import uuid
from collections import OrderedDict, defaultdict, deque

logger = logging.getLogger(__name__)

OPT_OUT_KEYWORDS = {"sair", "stop", "cancelar", "parar", "descadastrar", "unsubscribe", "opt out"}
OPT_IN_KEYWORDS = {"sim", "aceito", "quero", "opt in"}

# Shared guard state (Redis). The in-memory structures below are the fallback
# and the fast path for a single process; with more than one worker replica
# they each enforced their own copy of the per-contact/instance limits, so
# adding replicas silently multiplied the effective send rate and the ban
# protection. Redis is authoritative when configured; every helper degrades to
# the old in-memory behaviour if it is unreachable.
_GUARD_PREFIX = "aios:wa:"
_KEY_OPT_OUT = _GUARD_PREFIX + "optout"
_KEY_COOLDOWN = _GUARD_PREFIX + "cooldown:"
_KEY_SEND = _GUARD_PREFIX + "send:"
_KEY_GLOBAL = _GUARD_PREFIX + "global:"
_shared_pool_override = None

# Circuit breaker: get_redis_pool() retries with backoff, so a Redis outage made
# every send (and every test) stall through the retry ladder. One failed dial
# disables the shared path for a short window and the memory fallback takes over.
_SHARED_RETRY_AFTER_S = 30
_shared_fail_until = 0.0


def _shared_configured() -> bool:
    from aios.config import settings

    return bool(settings.redis_url or os.getenv("REDIS_URL") or os.getenv("REDIS_HOST"))


def _shared_down(exc: Exception | None = None) -> None:
    global _shared_fail_until
    now = time.time()
    first = now >= _shared_fail_until
    _shared_fail_until = now + _SHARED_RETRY_AFTER_S
    if exc is not None and first:
        logger.warning(
            "WhatsApp guard: Redis unavailable (%s) — using process-local state for %ss",
            type(exc).__name__,
            _SHARED_RETRY_AFTER_S,
        )


async def _shared_pool():
    if _shared_pool_override is not None:
        return _shared_pool_override
    if not _shared_configured():
        return None
    if time.time() < _shared_fail_until:
        return None
    try:
        from aios.tasks.queue import get_redis_pool

        return await get_redis_pool()
    except Exception as exc:
        _shared_down(exc)
        return None


_contact_queues: dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
_opt_out: set[str] = set()
_opt_in: set[str] = set()
# These were unbounded: one permanent entry per unique phone number, plus a
# plain list per number with no maxlen (unlike the sibling _contact_queues, which
# correctly caps at 100). At tens of thousands of leads that is a slow leak in a
# 1536MB container. Cap both.
_GUARD_MAX_CONTACTS = 20000
_last_text: "OrderedDict[str, tuple[str, float]]" = OrderedDict()
_last_numbers: dict[str, deque] = defaultdict(lambda: deque(maxlen=50))


def _remember_contact(key: str) -> None:
    """Track LRU access and evict the oldest contact past the cap."""
    _last_text[key] = _last_text.pop(key, ("", 0.0))
    while len(_last_text) > _GUARD_MAX_CONTACTS:
        _last_text.popitem(last=False)


def is_opt_out(text: str) -> bool:
    return text.strip().lower() in OPT_OUT_KEYWORDS


def is_opt_in(text: str) -> bool:
    return text.strip().lower() in OPT_IN_KEYWORDS


def check_opt_out(contact: str) -> bool:
    return contact in _opt_out


def record_opt_out(contact: str):
    _opt_out.add(contact)
    _opt_in.discard(contact)


def record_opt_in(contact: str):
    _opt_in.add(contact)
    _opt_out.discard(contact)


# --- durable state ---
# The in-memory sets above are the fast path. These mirror them into the
# database so a deploy does not resurrect contacts that already opted out.
# Everything degrades to no-op when there is no DB session (unit tests, CLI).

async def persist_opt_out(org_id: str, contact: str, reason: str = "user request"):
    _opt_out.add(contact)
    _opt_in.discard(contact)
    await _store_contact(org_id, contact, "opted_out", reason, None)
    await _shared_opt_out(contact, True)


async def persist_opt_in(org_id: str, contact: str):
    _opt_in.add(contact)
    _opt_out.discard(contact)
    await _store_contact(org_id, contact, "active", "", None)
    await _shared_opt_out(contact, False)


async def persist_cooldown(org_id: str, contact: str, minutes: int, reason: str = "ban signal"):
    until = time.time() + minutes * 60
    _blocked_until[contact] = until
    import datetime

    await _store_contact(
        org_id, contact, "cooldown", reason,
        datetime.datetime.utcfromtimestamp(until),
    )
    await record_cooldown_shared(contact, minutes)


async def _store_contact(org_id: str, contact: str, state: str, reason: str, until):
    if not org_id:
        return
    try:
        from sqlalchemy import select as sql_select

        from aios.db.backend import db_session
        from aios.db.models import WhatsappContact

        async with db_session() as db:
            row = (await db.execute(
                sql_select(WhatsappContact).where(
                    WhatsappContact.org_id == org_id,
                    WhatsappContact.number == contact,
                )
            )).scalar_one_or_none()
            if row is None:
                row = WhatsappContact(org_id=org_id, number=contact)
                db.add(row)
            row.state = state
            row.reason = reason[:64]
            row.until = until
            await db.commit()
    except Exception:
        logger.debug("whatsapp guard: could not persist %s for %s", state, contact)


async def load_durable_state(org_id: str):
    """Rehydrate opt-outs and live cooldowns at startup.

    Called once per process boot. Without this every restart forgets who opted
    out, which is both a ban risk and an LGPD problem.
    """
    if not org_id:
        return {"opted_out": 0, "cooldown": 0}
    try:
        from sqlalchemy import select as sql_select

        from aios.db.backend import db_session
        from aios.db.models import WhatsappContact

        counts = {"opted_out": 0, "cooldown": 0}
        now = time.time()
        async with db_session() as db:
            rows = (await db.execute(
                sql_select(WhatsappContact).where(WhatsappContact.org_id == org_id)
            )).scalars().all()
        for r in rows:
            if r.state == "opted_out":
                _opt_out.add(r.number)
                counts["opted_out"] += 1
            elif r.state == "cooldown" and r.until is not None:
                # coerce naive/aware datetimes without dragging in a tz lib
                ts = r.until.replace(tzinfo=__import__("datetime").timezone.utc).timestamp()
                if ts > now:
                    _blocked_until[r.number] = ts
                    counts["cooldown"] += 1
        # Mirror durable state into Redis so a replica that boots later sees
        # opt-outs from before it existed, not only after the next 5-min resync.
        pool = await _shared_pool()
        if pool is not None and (counts["opted_out"] or counts["cooldown"]):
            try:
                pipe = pool.pipeline()
                for r in rows:
                    if r.state == "opted_out":
                        pipe.sadd(_KEY_OPT_OUT, r.number)
                    elif r.state == "cooldown" and r.until is not None:
                        ts = r.until.replace(tzinfo=__import__("datetime").timezone.utc).timestamp()
                        if ts > now:
                            pipe.set(_KEY_COOLDOWN + r.number, str(ts), ex=max(1, int(ts - now)))
                await pipe.execute()
            except Exception:
                logger.debug("whatsapp guard: could not mirror durable state to redis", exc_info=True)
        if counts["opted_out"] or counts["cooldown"]:
            logger.info(
                "whatsapp guard: rehydrated %d opt-outs, %d cooldowns",
                counts["opted_out"], counts["cooldown"],
            )
        return counts
    except Exception:
        logger.debug("whatsapp guard: could not load durable state")
        return {"opted_out": 0, "cooldown": 0}


_global_daily: dict[str, deque] = defaultdict(lambda: deque(maxlen=500))
_instance_created: dict[str, float] = {}
_blocked_until: dict[str, float] = {}

def set_instance_warmup(instance: str, created_at: float | None = None):
    if created_at:
        _instance_created[instance] = created_at

def _warmup_limits(instance: str, now: float) -> tuple[int, int, int]:
    created = _instance_created.get(instance, 0)
    age_days = (now - created) / 86400 if created else 999
    if age_days < 7:
        return 1, 3, 15
    if age_days < 14:
        return 1, 5, 30
    if age_days < 30:
        return 2, 8, 40
    return 2, 10, 60

def _global_quota(instance: str, now: float) -> tuple[bool, str]:
    if not instance:
        return True, ""
    dq = _global_daily[instance]
    dq = deque([t for t in dq if now - t < 86400], maxlen=500)
    _global_daily[instance] = dq
    _, _, daily = _warmup_limits(instance, now)
    if len(dq) >= daily:
        return False, f"global {daily}/d warmup"
    return True, ""

def can_send(contact: str, now: float | None = None, provider: str = "meta", instance: str = "") -> tuple[bool, str]:
    if check_opt_out(contact):
        return False, "opt-out"
    now = now or time.time()
    if _blocked_until.get(contact, 0) > now:
        return False, "cooldown"
    q = _contact_queues[contact]
    q = deque([t for t in q if now - t < 3600], maxlen=100)
    _contact_queues[contact] = q
    if provider == "evolution":
        per_min, per_hour, per_day = _warmup_limits(instance, now)
        if len([t for t in q if now - t < 60]) >= per_min:
            return False, f"evolution {per_min}/min"
        if len(q) >= per_hour:
            return False, f"evolution {per_hour}/h"
        if len([t for t in q if now - t < 86400]) >= per_day:
            return False, f"evolution {per_day}/d warmup"
        ok, reason = _global_quota(instance, now)
        if not ok:
            return False, reason
    else:
        if len([t for t in q if now - t < 60]) >= 3:
            return False, "rate 3/min"
        if len(q) >= 10:
            return False, "rate 10/h"
        if len([t for t in q if now - t < 86400]) >= 50:
            return False, "rate 50/d"
    return True, ""


def _limit_reason(counts: dict[str, int], provider: str, instance: str, now: float) -> str | None:
    """Same rule table as can_send(), fed by whichever counter backend."""
    if provider == "evolution":
        per_min, per_hour, per_day = _warmup_limits(instance, now)
        if counts["min"] >= per_min:
            return f"evolution {per_min}/min"
        if counts["hour"] >= per_hour:
            return f"evolution {per_hour}/h"
        if counts["day"] >= per_day:
            return f"evolution {per_day}/d warmup"
    else:
        if counts["min"] >= 3:
            return "rate 3/min"
        if counts["hour"] >= 10:
            return "rate 10/h"
        if counts["day"] >= 50:
            return "rate 50/d"
    return None


async def can_send_shared(
    contact: str, now: float | None = None, provider: str = "meta", instance: str = ""
) -> tuple[bool, str] | None:
    """Redis-backed decision shared by all replicas.

    Returns None when Redis is not configured or fails, so guard_send falls back
    to the process-local can_send(). Redis is authoritative otherwise.
    """
    pool = await _shared_pool()
    if pool is None:
        return None
    now = now or time.time()
    try:
        # Local state is still authoritative for this process if a Redis write
        # failed after the memory update (or Redis was down at record time).
        if check_opt_out(contact):
            return False, "opt-out"
        if _blocked_until.get(contact, 0) > now:
            return False, "cooldown"
        if await pool.sismember(_KEY_OPT_OUT, contact):
            return False, "opt-out"
        until = await pool.get(_KEY_COOLDOWN + contact)
        if until and float(until) > now:
            return False, "cooldown"

        key = _KEY_SEND + contact
        await pool.zremrangebyscore(key, 0, now - 86400)
        counts = {
            "min": int(await pool.zcount(key, now - 60, "+inf")),
            "hour": int(await pool.zcount(key, now - 3600, "+inf")),
            "day": int(await pool.zcount(key, now - 86400, "+inf")),
        }
        reason = _limit_reason(counts, provider, instance, now)
        if reason:
            return False, reason
        if provider == "evolution" and instance:
            gkey = _KEY_GLOBAL + instance
            await pool.zremrangebyscore(gkey, 0, now - 86400)
            _, _, daily = _warmup_limits(instance, now)
            if int(await pool.zcount(gkey, now - 86400, "+inf")) >= daily:
                return False, f"global {daily}/d warmup"
        return True, ""
    except Exception as exc:
        _shared_down(exc)
        return None


# One EVAL for "check the shared windows and, if allowed, count this send".
# The old can_send_shared + record_shared_send pair was two commands, so two
# replicas could both read 2/3 and both send — the per-minute cap silently
# multiplied by the replica count. The script only compares against limits and
# reason strings computed in Python (`_limit_reason`), so the rule table lives
# in one place.
_SHARED_SEND_LUA = """
local optout, cooldown, send, global_ = KEYS[1], KEYS[2], KEYS[3], KEYS[4]
local contact = ARGV[1]
local now = tonumber(ARGV[2])
local min_limit, hour_limit, day_limit =
    tonumber(ARGV[3]), tonumber(ARGV[4]), tonumber(ARGV[5])
local min_reason, hour_reason, day_reason = ARGV[6], ARGV[7], ARGV[8]
local global_daily = tonumber(ARGV[9])
local global_reason = ARGV[10]
local member = ARGV[11]

if redis.call('SISMEMBER', optout, contact) == 1 then return 'opt-out' end
local until_ = redis.call('GET', cooldown)
if until_ and tonumber(until_) > now then return 'cooldown' end

redis.call('ZREMRANGEBYSCORE', send, '-inf', now - 86400)
if redis.call('ZCOUNT', send, now - 60, '+inf') >= min_limit then return min_reason end
if redis.call('ZCOUNT', send, now - 3600, '+inf') >= hour_limit then return hour_reason end
if redis.call('ZCOUNT', send, now - 86400, '+inf') >= day_limit then return day_reason end

if global_daily > 0 then
    redis.call('ZREMRANGEBYSCORE', global_, '-inf', now - 86400)
    if redis.call('ZCOUNT', global_, now - 86400, '+inf') >= global_daily then
        return global_reason
    end
end

redis.call('ZADD', send, now, member)
redis.call('EXPIRE', send, 90000)
if global_daily > 0 then
    redis.call('ZADD', global_, now, member)
    redis.call('EXPIRE', global_, 90000)
end
return ''
"""


async def try_record_shared_send(
    contact: str, provider: str = "meta", instance: str = "", now: float | None = None
) -> tuple[bool, str] | None:
    """Atomically check the shared windows and count the send.

    Returns None when Redis is unavailable, so guard_send keeps using the
    process-local can_send()/record path. Empty reason means allowed.
    """
    pool = await _shared_pool()
    if pool is None:
        return None
    now = now or time.time()
    if provider == "evolution":
        per_min, per_hour, per_day = _warmup_limits(instance, now)
        min_reason = f"evolution {per_min}/min"
        hour_reason = f"evolution {per_hour}/h"
        day_reason = f"evolution {per_day}/d warmup"
        global_daily = per_day if instance else 0
    else:
        per_min, per_hour, per_day = 3, 10, 50
        min_reason, hour_reason, day_reason = "rate 3/min", "rate 10/h", "rate 50/d"
        global_daily = 0
    try:
        result = await pool.eval(
            _SHARED_SEND_LUA,
            4,
            _KEY_OPT_OUT,
            _KEY_COOLDOWN + contact,
            _KEY_SEND + contact,
            _KEY_GLOBAL + (instance or contact),
            contact,
            str(now),
            str(per_min),
            str(per_hour),
            str(per_day),
            min_reason,
            hour_reason,
            day_reason,
            str(global_daily),
            f"global {global_daily}/d warmup",
            f"{now}:{uuid.uuid4().hex}",
        )
    except Exception as exc:
        _shared_down(exc)
        return None
    reason = result.decode() if isinstance(result, bytes) else str(result)
    return (reason == ""), reason


async def record_shared_send(contact: str, instance: str = "") -> None:
    """A send that passed can_send_shared; must be called once per send."""
    pool = await _shared_pool()
    if pool is None:
        return
    now = time.time()
    member = f"{now}:{uuid.uuid4().hex}"
    try:
        pipe = pool.pipeline()
        pipe.zadd(_KEY_SEND + contact, {member: now})
        pipe.expire(_KEY_SEND + contact, 90_000)
        if instance:
            pipe.zadd(_KEY_GLOBAL + instance, {member: now})
            pipe.expire(_KEY_GLOBAL + instance, 90_000)
        await pipe.execute()
    except Exception:
        logger.debug("whatsapp guard: could not record shared send", exc_info=True)


async def record_cooldown_shared(contact: str, minutes: int) -> None:
    """Share a ban cooldown with every replica (memory stays the fallback)."""
    until = time.time() + minutes * 60
    _blocked_until[contact] = until
    pool = await _shared_pool()
    if pool is None:
        return
    try:
        await pool.set(_KEY_COOLDOWN + contact, str(until), ex=minutes * 60)
    except Exception:
        logger.debug("whatsapp guard: could not record shared cooldown", exc_info=True)


async def _shared_opt_out(contact: str, opted_out: bool) -> None:
    pool = await _shared_pool()
    if pool is None:
        return
    try:
        if opted_out:
            await pool.sadd(_KEY_OPT_OUT, contact)
        else:
            await pool.srem(_KEY_OPT_OUT, contact)
    except Exception:
        logger.debug("whatsapp guard: could not mirror opt-out to redis", exc_info=True)


def is_duplicate(contact: str, text: str, window: int = 300) -> bool:
    last, ts = _last_text.get(contact, ("", 0))
    if text.strip() == last and time.time() - ts < window:
        return True
    return False


def is_allowed_hour(now: float | None = None, tz: str = "America/Sao_Paulo") -> bool:
    try:
        import datetime, zoneinfo
        dt = datetime.datetime.fromtimestamp(now or time.time(), tz=zoneinfo.ZoneInfo(tz))
        return 8 <= dt.hour < 20
    except Exception:
        import datetime
        return 8 <= datetime.datetime.now().hour < 20

def vary_text(text: str) -> str:
    import random
    variants = {
        "Olá": ["Olá", "Oi", "Olá!"],
        "obrigado": ["obrigado", "obrigado!", "muito obrigado"],
    }
    for k, vals in variants.items():
        if k.lower() in text.lower():
            text = text.replace(k, random.choice(vals), 1)
            break
    if random.random() < 0.15:
        text = text.rstrip() + random.choice([" 🙂", " 👍", ""])
    return text

def humanize_delay(text: str) -> float:
    import random
    base = min(len(text) * 0.045, 4.0)
    jitter = random.uniform(0.8, 2.2)
    return round(random.uniform(1.8 + base + jitter, 3.5 + base + jitter), 2)

def record_ban_signal(contact: str, minutes: int = 60):
    import time
    _blocked_until[contact] = time.time() + minutes * 60


async def record_ban_signal_shared(contact: str, minutes: int = 60):
    """Ban cooldown for every replica: memory immediately, Redis for the rest."""
    record_ban_signal(contact, minutes)
    await record_cooldown_shared(contact, minutes)

def record_global_send(instance: str):
    if instance:
        _global_daily[instance].append(time.time())


def has_spam_signals(text: str) -> str | None:
    if text.count("http") > 2:
        return "many links"
    if len(text) > 1000 and text.count("\n") < 2:
        return "long block"
    if text.upper() == text and len(text) > 20:
        return "caps"
    return None


def record_send(contact: str):
    _contact_queues[contact].append(time.time())


async def restore_all_orgs() -> dict:
    """Rehydrate every org. Called at API and worker boot."""
    from sqlalchemy import select as sql_select

    from aios.db.backend import db_session
    from aios.db.models import Organization

    total = {"opted_out": 0, "cooldown": 0}
    async with db_session() as db:
        org_ids = [r[0] for r in (await db.execute(sql_select(Organization.id))).all()]
    for oid in org_ids:
        c = await load_durable_state(oid)
        total["opted_out"] += c["opted_out"]
        total["cooldown"] += c["cooldown"]
    return total


async def guard_send(
    contact: str,
    text: str,
    is_template: bool = False,
    window_open: bool = True,
    provider: str = "meta",
    instance: str = "",
    record: bool = True,
) -> tuple[bool, str]:
    """Decide whether a send may proceed.

    Exactly one caller per outbound message must pass `record=True` — the
    layer that owns the send. Every other layer on the path (the delivery
    retry wrapper) passes `record=False` for a pure pre-check.

    The distinction is load-bearing: this function writes `_last_text`,
    `record_send` and `record_global_send`, and the very next line reads
    `_last_text` back through `is_duplicate`. Two recording calls for one
    message meant the second one always saw its own write and returned
    "duplicate 5min", so the send was refused *after* it had been approved —
    every agent reply was dropped and retried into the DLQ.
    """
    if is_opt_out(text):
        record_opt_out(contact)
        return False, "user opt-out recorded"
    if not window_open and not is_template and provider == "meta":
        return False, "fora da janela 24h exige template"
    # AIOS diferencial: responde 24/7 independente do horário — sem bloqueio por horário
    # is_allowed_hour() mantido apenas para métrica/SLA, não para bloquear envio
    # if not is_allowed_hour() and provider == "evolution":
    #     return False, "fora do horário 8-20"
    if is_duplicate(contact, text):
        return False, "duplicate 5min"
    spam = has_spam_signals(text)
    if spam:
        logger.warning("Spam signal %s for %s", spam, contact)
        if provider == "evolution":
            return False, f"spam {spam}"
    if not record:
        decision = await can_send_shared(contact, provider=provider, instance=instance)
        if decision is None:
            ok, reason = can_send(contact, provider=provider, instance=instance)
        else:
            ok, reason = decision
        if not ok:
            logger.warning("WhatsApp guard block %s [%s]: %s", contact, provider, reason)
            return False, reason
        return True, ""

    # Recording call: one atomic Redis check-and-count where available, so two
    # replicas cannot both pass the last slot of a window.
    if check_opt_out(contact):
        return False, "opt-out"
    if _blocked_until.get(contact, 0) > time.time():
        return False, "cooldown"
    decision = await try_record_shared_send(contact, provider=provider, instance=instance)
    if decision is None:
        ok, reason = can_send(contact, provider=provider, instance=instance)
    else:
        ok, reason = decision
    if not ok:
        logger.warning("WhatsApp guard block %s [%s]: %s", contact, provider, reason)
        return False, reason
    record_send(contact)
    record_global_send(instance)
    _last_text[contact] = (text.strip(), time.time())
    _remember_contact(contact)  # LRU touch + eviction past the cap
    return True, ""


def human_handover_needed(text: str) -> bool:
    return any(k in text.lower() for k in ["humano", "pessoa", "atendente", "falar com alguém"])


# Own-number lookup for a ChannelConnection (config carries the instance's
# number under these keys depending on provider: baileys uses "number",
# meta uses "meta_phone_id").
_OWN_NUMBER_KEYS = ("number", "meta_phone_id", "phone", "from_number")


def get_own_number(conn) -> str:
    cfg = getattr(conn, "config", None) or {}
    if not isinstance(cfg, dict):
        return ""
    for key in _OWN_NUMBER_KEYS:
        value = cfg.get(key)
        if value:
            return str(value)
    return ""


# Phrases the human sends on the WhatsApp to hand the conversation back to
# the agent ("volta pro bot", "deixa com o agente", ...).
_HANDOVER_RETURN_TRIGGERS = (
    "volta pro bot",
    "volta ao bot",
    "volta pro agente",
    "volta ao agente",
    "deixa com o agente",
    "deixa com o bot",
    "voltar pro bot",
    "voltar ao bot",
)


def is_handover_return(text: str) -> bool:
    low = (text or "").lower()
    return any(k in low for k in _HANDOVER_RETURN_TRIGGERS)
