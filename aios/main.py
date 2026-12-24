"""AIOS — main FastAPI application."""

import asyncio
import logging
import time
from contextlib import asynccontextmanager

from aios.core.log_config import setup_logging
setup_logging()

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from aios.api.errors import _problem, register_error_handlers
from aios.api.deps import get_current_user
from aios.api.router import api_router
from aios.config import (
    RUNTIME_ROLES,
    runs_channels,
    runs_telemetry_flush,
    runtime_role,
    settings,
)
from aios.core.storage import ensure_storage
try:
    from prometheus_fastapi_instrumentator import Instrumentator
except ImportError:  # pragma: no cover
    class Instrumentator:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            pass
        def instrument(self, app):
            return self
        def expose(self, app):
            return self

from aios.core.syscalls import dispatcher as syscall_dispatcher
from aios.core.scheduler import scheduler
from aios.core.context_manager import context_manager
from aios.db.backend import init_backends, registry
from aios.db.engine import init_db

logger = logging.getLogger(__name__)

_PROCESS_STARTED_AT = time.monotonic()

import threading
REQUEST_COUNT = 0
_request_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting AIOS...")

    # Validate config for production
    _validate_db_config()
    _validate_security_config()

    _role = runtime_role()
    if _role not in RUNTIME_ROLES:
        raise RuntimeError(
            f"AIOS_RUNTIME_ROLE={settings.runtime_role!r} is invalid; "
            f"expected one of {', '.join(RUNTIME_ROLES)}"
        )
    logger.info(
        "AIOS role=%s channels=%s cron=worker telemetry_flush=%s",
        _role, runs_channels(), runs_telemetry_flush(),
    )

    await init_backends()
    await init_db()
    try:
        from aios.db.engine import check_connection_budget

        await check_connection_budget()
    except Exception:
        logger.debug("connection budget check failed", exc_info=True)
    await ensure_storage()
    try:
        import aios.tools  # noqa: F401 ensure TOOL_REGISTRY populated
    except Exception:
        pass
    try:
        from aios.core.rag import ensure_vector_extension
        await ensure_vector_extension()
    except Exception as e:
        logger.warning("pgvector init failed: %s", e)

    # Restore opt-outs and cooldowns before serving traffic. Without this a
    # restart silently clears every "STOP" a contact ever sent, and the next
    # deploy starts messaging them again.
    if runs_channels():
        try:
            from aios.core.whatsapp_guard import restore_all_orgs

            total = await restore_all_orgs()
            if total["opted_out"] or total["cooldown"]:
                logger.info(
                    "WhatsApp guard restored %d opt-outs and %d cooldowns",
                    total["opted_out"], total["cooldown"],
                )
        except Exception as e:
            logger.warning("WhatsApp guard state restore failed: %s", e)

    # Sentry — only if DSN configured
    if settings.sentry_dsn:
        import sentry_sdk
        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment="production" if not settings.debug else "development",
            traces_sample_rate=0.1,
            send_default_pii=False,
        )
        logger.info("Sentry initialized (DSN configured)")

    # Unified error handlers mounted at module scope in __init__ below.

    
    # Register syscall handlers
    await _register_syscall_handlers()
    logger.info("Syscall handlers registered")

    # NOTE: the event bus used to be started here. It has zero publishers and
    # zero subscribers anywhere in the codebase -- real inbound traffic goes
    # through core/dispatch.py to ARQ -- so it spawned 10 asyncio tasks per
    # process (20 with --workers 2) that blocked on an always-empty queue, and its
    # QueueFull/no-subscriber paths silently discarded anything ever sent.
    # Removed rather than left running as dead weight.

    # Log scheduler stats periodically
    async def _log_scheduler():
        while True:
            await asyncio.sleep(300)
            summary = scheduler.summary()
            logger.info("Scheduler: %d queued, %d running, %d total processes",
                        summary["queued"], summary["running"], summary["total_processes"])
    asyncio.create_task(_log_scheduler())

    # Agent health lives in Redis, counters stay local. Each process mirrors the
    # shared status so a `stopped` agent on the worker is also stopped (and
    # visible) on the API replica. 5s is well under the 5-minute failure window.
    async def _health_sync():
        while True:
            await asyncio.sleep(5)
            try:
                from aios.core.agent_health import health_tracker

                await health_tracker.refresh()
            except Exception:
                logger.debug("agent health sync failed", exc_info=True)

    asyncio.create_task(_health_sync())

    # Periodic telemetry flush (every 5 minutes)
    if runs_telemetry_flush():
        async def _flush_telemetry():
            while True:
                await asyncio.sleep(300)
                try:
                    from aios.core.telemetry import telemetry
                    await telemetry.flush_to_db()
                except Exception:
                    logger.exception("Telemetry flush failed")
        asyncio.create_task(_flush_telemetry())

    # Periodic DB failover check
    async def _failover_watch():
        while True:
            await asyncio.sleep(15)
            try:
                changed = await registry.check_failover()
                if changed:
                    logger.info("Backend failover state changed: %s", registry.summary())
            except Exception:
                logger.exception("Failover check failed")
    asyncio.create_task(_failover_watch())

    # clear stale "running" instances — they don't survive restart
    from sqlalchemy import update as sql_update
    from aios.db.models import AgentInstance, Organization
    from aios.db.engine import async_session
    async with async_session() as sess:
        await sess.execute(
            sql_update(AgentInstance)
            .where(AgentInstance.status == "running")
            .values(status="stopped")
        )

        # seed default org for dashboard (bypasses auth)
        from sqlalchemy import select
        try:
            org = (await sess.execute(select(Organization).where(Organization.slug == "default"))).scalar_one_or_none()
            if org is None:
                org = Organization(name="Default", slug="default")
                sess.add(org)
                await sess.commit()
                logger.info("Seeded default organization: %s", org.id)
        except Exception:
            logger.debug("Default org already exists (concurrent seed)")

        # Pixor owner org — force Ilimitado (also backfills pre-existing row that
        # the before_flush hook never saw because it wasn't dirty).
        try:
            pixor = (await sess.execute(select(Organization).where(Organization.slug == "pixor"))).scalar_one_or_none()
            if pixor and (not isinstance(pixor.extra_data, dict) or pixor.extra_data.get("plan") != "unlimited"):
                data = pixor.extra_data if isinstance(pixor.extra_data, dict) else {}
                data["plan"] = "unlimited"
                data["unlimited"] = True
                pixor.extra_data = data
                await sess.commit()
                logger.info("Pixor org set to unlimited plan: %s", pixor.id)
        except Exception:
            logger.debug("Pixor org unlimited check failed (org may not exist)")

        await sess.commit()
    logger.info("Cleared stale AgentInstance statuses")

    # channel lifecycle — background workers
    _channel_tasks: list = []

    # dashboard already mounted at import time (below) — no re-mount here
    from aios.db.models import ChannelConnection  # noqa: E402
    logger.info("Dashboard mounted at /dashboard")

    # start active channel background workers
    if runs_channels():
        from aios.channels.manager import manager as channel_mgr
        async with async_session() as sess:
            active = (await sess.execute(
                select(ChannelConnection).where(ChannelConnection.is_active == True)
            )).scalars().all()
            for conn in active:
                try:
                    agent_or_team: object = None
                    if conn.agent_id:
                        from aios.db.models import Agent
                        agent_or_team = await sess.get(Agent, conn.agent_id)
                    elif conn.team_id:
                        from aios.db.models import Team
                        from sqlalchemy.orm import selectinload
                        agent_or_team = await sess.get(Team, conn.team_id, options=[selectinload(Team.agents)])

                    ch = channel_mgr.build(conn, agent_or_team, sess)
                    await channel_mgr.start(ch)
                    _channel_tasks.append(ch)
                    logger.info("Channel %s (%s) started", conn.label, conn.channel_type)
                except Exception:
                    logger.exception("Failed to start channel %s", conn.label)

    # Agent canvas event bridge: local pump + optional cross-process redis
    # subscriber. Never fatal — the canvas is a dashboard, and /health/ready
    # already gates on redis.
    try:
        import aios.core.agent_events as agent_events

        await agent_events.init()
    except Exception:
        logger.exception("agent_events init failed (canvas degraded)")

    yield

    if runs_channels():
        for ch in _channel_tasks:
            try:
                await ch.stop()
            except Exception:
                logger.exception("Channel stop failed")

    # Order matters: the canvas subscriber holds its own dedicated redis
    # connection, so it must be closed before the shared pool below. Closing
    # the pool first would tear the connection out from under it.
    try:
        import aios.core.agent_events as agent_events

        await agent_events.shutdown()
    except Exception:
        logger.exception("agent_events shutdown failed")

    # close Redis pool
    from aios.tasks.queue import close_pool
    try:
        await close_pool()
    except Exception:
        pass

    logger.info("shutdown cleanup complete")

    logger.info("Shutting down AIOS...")


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="AIOS — plataforma de orquestração de agentes de IA multi-tenant com cobrança, canais e observabilidade.",
    docs_url="/api/docs" if settings.debug else None,
    redoc_url="/api/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
    lifespan=lifespan,
)
app.include_router(api_router)
register_error_handlers(app)

# Dashboard + webhooks mounted at build time so they're reachable in tests
# and don't depend on lifespan startup order (ponytail: one place, no guard).
from aios.core.business_execution_service import get_business_idempotency_store  # noqa: E402
app.state.business_idempotency_store = get_business_idempotency_store()

from aios.dashboard.app import router as dash_router  # noqa: E402
app.include_router(dash_router)


# Tombstone: Agent Packs menu removed (single-agent reality); old links land on Agents.
@app.get("/dashboard/agent-packs")
@app.get("/dashboard/agent-packs/{rest:path}")
async def agent_packs_tombstone():
    return RedirectResponse("/dashboard/agents", status_code=302)

# ─── PWA assets (manifest, icons, service worker) ───
# Served outside the /dashboard auth gate: browsers fetch these pre-login.
from pathlib import Path as _Path  # noqa: E402
_STATIC_DIR = _Path(__file__).parent / "dashboard" / "static"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.api_route("/sw.js", methods=["GET", "HEAD"])
async def service_worker():
    """Service worker at root so it can control /dashboard/ scope."""
    return FileResponse(str(_STATIC_DIR / "sw.js"), media_type="application/javascript")
from aios.api.evolution_webhook import router as evo_router  # noqa: E402
app.include_router(evo_router)
from aios.api.voice_webhook import router as voice_router  # noqa: E402
app.include_router(voice_router)
from aios.api.slack_webhook import router as slack_router  # noqa: E402
app.include_router(slack_router)
from aios.api.email_webhook import router as email_router  # noqa: E402
app.include_router(email_router)
from aios.api.voice_recordings import router as voice_rec_router  # noqa: E402
app.include_router(voice_rec_router)
from aios.api.inbox import router as inbox_router  # noqa: E402
app.include_router(inbox_router)
from aios.api.telegram_webhook import router as telegram_router  # noqa: E402
app.include_router(telegram_router)
from aios.api.public_chat import router as public_chat_router  # noqa: E402
app.include_router(public_chat_router)
from aios.api.schedule import router as schedule_router  # noqa: E402
app.include_router(schedule_router)
from aios.api.schedule import public_booking_router  # noqa: E402

app.include_router(public_booking_router)
from aios.api.meet import page_router as meet_page_router  # noqa: E402

app.include_router(meet_page_router)
from aios.api.meet import router as meet_router  # noqa: E402

app.include_router(meet_router)
from aios.api.coach import router as coach_router  # noqa: E402

app.include_router(coach_router)

# Prometheus route can expose runtime counters without authentication. Keep the
# instrumentation hooks in all environments, but publish /metrics only in dev;
# production metrics leave through the authenticated/privately-networked OTel path.
_instrumentator = Instrumentator().instrument(app)
if settings.debug:
    _instrumentator.expose(app)

# Rate limiter middleware (must be added at app creation, not in lifespan)
if not settings.debug:
    from aios.api.ratelimit import limiter
    from slowapi.middleware import SlowAPIMiddleware
    from slowapi.errors import RateLimitExceeded
    app.state.limiter = limiter
    app.add_middleware(SlowAPIMiddleware)

    @app.exception_handler(RateLimitExceeded)
    async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
        return JSONResponse(status_code=429, content={"type": "about:blank", "title": "Rate limit exceeded", "status": 429, "detail": "Try again later.", "instance": str(request.url.path)})

    # slowapi raises the raw storage error (e.g. ConnectionError when Redis is
    # down) through sync_check_limits, which bypasses the RateLimitExceeded
    # handler and would 500 every rate-limited route. Wrap it to fail open:
    # log and let the request through instead of taking the API down.
    class _SlowAPIFailOpenMiddleware:
        """Fail closed on residual rate-limit storage errors.

        slowapi's sync_check_limits lets the raw storage error (e.g.
        ConnectionError) escape. With in_memory_fallback_enabled on the
        Limiter, the normal path flips to in-memory storage instead of
        raising, so this only catches genuine slowapi bugs. On those, return
        429 rather than silently disabling rate limiting.
        """

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            try:
                await self.app(scope, receive, send)
            except Exception as exc:
                import traceback
                tb = traceback.extract_tb(exc.__traceback__)
                from_slowapi = any(
                    frame.filename.endswith(("slowapi/middleware.py", "slowapi/extension.py"))
                    for frame in tb
                )
                from_app = any("aios/" in frame.filename for frame in tb)
                is_storage_error = exc.__class__.__name__ in ("ConnectionError", "RedisError", "StorageError", "LimitsError") or "redis" in exc.__class__.__name__.lower() or "storage" in str(type(exc)).lower()
                if from_slowapi and not from_app and is_storage_error and not isinstance(exc, RateLimitExceeded):
                    logger.exception("Rate limiter failure (Redis down or slowapi bug) — failing closed")
                    response = JSONResponse(status_code=429, content={
                        "type": "about:blank", "title": "Rate limit exceeded",
                        "status": 429, "detail": "Try again later.", "instance": str(scope["path"]),
                    })
                    await response(scope, receive, send)
                    return
                raise

    app.add_middleware(_SlowAPIFailOpenMiddleware)



# CSP middleware
@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Only advertise HSTS when the request actually arrived over HTTPS.
    # Sending HSTS on plain HTTP bricks the site: the browser force-upgrades
    # to HTTPS, which may not be served, and remembers it via preload.
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if not settings.debug:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; "
            "media-src 'self' blob: data:; "
            "connect-src 'self' blob:; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "frame-ancestors 'none';"
        )
    # Authenticated dashboard HTML (and its errors/redirects) must never be
    # heuristically cached: a 404 served during a deploy swap otherwise sticks
    # in mobile browsers long after the new container is up.
    if request.url.path.startswith("/dashboard"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def enforce_https(request: Request, call_next):
    """Keep public credentials and session traffic off cleartext HTTP.

    Only health probes and the Evolution webhook on the private Docker network
    are allowed to use HTTP. Uvicorn's forwarded headers are trusted only from
    private proxy addresses (see Dockerfile), so a public client cannot claim
    that its cleartext request arrived through HTTPS.
    """
    if settings.debug or not settings.https_only or request.url.scheme == "https":
        return await call_next(request)

    path = request.url.path
    if path in {"/health", "/health/live", "/health/ready"}:
        return await call_next(request)

    peer = request.client.host if request.client else ""
    try:
        import ipaddress

        address = ipaddress.ip_address(peer)
        private_peer = address.is_private or address.is_loopback
    except ValueError:
        private_peer = False
    if private_peer and path.startswith("/api/evolution/webhook/"):
        return await call_next(request)

    from urllib.parse import urlsplit

    canonical = urlsplit(settings.app_url)
    if canonical.scheme != "https" or not canonical.netloc:
        # No TLS entry point configured (operator decision 2026-11-20): serve
        # cleartext instead of 503. Enforcement resumes once app_url is https.
        return await call_next(request)
    location = settings.app_url.rstrip("/") + request.url.path
    if request.url.query:
        location += "?" + request.url.query
    from fastapi.responses import RedirectResponse

    return RedirectResponse(location, status_code=308)

# CORS — locked to configured origins in production
_cors_origins = ["*"]
if settings.cors_origins:
    _cors_origins = [o.strip() for o in settings.cors_origins.split(",")]
elif not settings.debug:
    _cors_origins = [settings.app_url.rstrip("/")]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-API-Key"],
)
# Note: uvicorn applies x-forwarded-* proxy headers by default (--proxy-headers),
# so request.url.scheme / base_url reflect the real client origin behind a
# reverse proxy. The CSRF referer check and HSTS rely on that.


# dashboard auth middleware
# NOTE: do NOT exempt "/dashboard/" here. The dashboard router serves both
# "" and "/", so the trailing-slash form matched this set, skipped auth entirely,
# and _org_filter() then fell back to _default_org_id() -- which returns the
# "pixor" operator org. An anonymous internet request to /dashboard/ rendered
# that tenant's agent roster, team names and monthly spend. Exempt only the
# genuine unauthenticated endpoints.
#
# Verified live against production: an unauthenticated GET /dashboard/ returned
# 200 and ~165KB of that tenant's data. Every other /dashboard/* path redirects
# to login.
AUTH_EXEMPT = {
    "/dashboard/login",
    "/dashboard/register",
    "/dashboard/logout",
    "/dashboard/toggle-mode",
}

# ponytail: referer check for dashboard state-changes — CSRF defense without token state
# Covers POST (all) + GET mutations (delete/clone/toggle/revoke/remove/suspend/deploy).
# GET mutations are a legacy design; prefer POST for new mutations.
# NOTE: registered AFTER dashboard_auth in source so CSRF runs BEFORE auth in the
# Starlette LIFO chain — cross-origin mutations are rejected even for anonymous
# requests (prevents login CSRF on the /dashboard/login POST too).
_DASHBOARD_REFERER_OK = True  # CSRF referer check enabled
# Login/register POSTs are exempt: they're triggered by the user's own form
# submit (no Referer on direct nav/bookmark after expiry), and the state they
# change is consented by the submit itself.
_DASHBOARD_CSRF_EXEMPT = {"/dashboard/login", "/dashboard/register"}
_DASHBOARD_MUTATING_GET_PREFIXES = (
    "/dashboard/agents/",   # clone/deploy/delete
    "/dashboard/teams/",    # delete
    "/dashboard/conversations/",  # delete
    "/dashboard/channels/",  # toggle/delete
    "/dashboard/crm/",  # approve/reject
    "/dashboard/automations/",  # duplicate/delete/trigger-delete (GET mutations)
    "/dashboard/members/",  # invite revoke / remove
    "/dashboard/admin/orgs/",  # suspend/unsuspend/remove
    "/dashboard/admin/fleet/",  # remove
    "/dashboard/switch-org/",  # impersonate
)
# Último segmento das ações mutantes. Páginas leitura no mesmo prefixo
# (edit/new/warmup/detalhe) ficam fora — refresh/bookmark não quebra.
_DASHBOARD_MUTATING_GET_ACTIONS = frozenset({
    "clone", "deploy", "delete", "toggle", "approve", "reject",
    "revoke", "remove", "suspend", "unsuspend",
})


async def _impersonation_allowed(user, org_id: str) -> bool:
    """Superadmin, owner of an active org (pixordigital), or org member."""
    if user.role == "superadmin":
        return True
    if (user.email or "").lower() == "pixordigital@gmail.com":
        from aios.db.backend import db_session
        from aios.db.models import Organization
        async with db_session() as db:
            org = await db.get(Organization, org_id)
            return bool(org and org.is_active)
    from aios.db.backend import db_session
    from aios.db.models import OrganizationMembership
    from sqlalchemy import select
    async with db_session() as db:
        row = (await db.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.user_id == user.id,
                OrganizationMembership.org_id == org_id,
            )
        )).scalars().first()
        return bool(row)


@app.middleware("http")
async def dashboard_auth(request: Request, call_next):
    path = request.url.path
    if path.startswith("/dashboard") and path not in AUTH_EXEMPT and not path.startswith("/dashboard/view-mode/"):
        from aios.api.deps import get_dashboard_user
        user = await get_dashboard_user(request)
        if not user:
            if path.startswith("/dashboard/assistant/"):
                # Bubble fetch API: JSON 401 instead of login redirect HTML.
                from fastapi.responses import JSONResponse

                return JSONResponse({"ok": False, "error": "unauthenticated"}, status_code=401)
            from fastapi.responses import RedirectResponse
            resp = RedirectResponse("/dashboard/login", status_code=303)
            # Remember the intended page (deep links from Slack buttons
            # land here unauthenticated); login validates before redirecting.
            nxt = path + (f"?{request.url.query}" if request.url.query else "")
            resp.set_cookie("aios_login_next", nxt, max_age=600, httponly=True, samesite="lax", path="/dashboard")
            return resp
        request.state.user_id = user.id
        request.state.user_email = user.email
        request.state.is_superadmin = user.role == "superadmin"
        imp_org = request.cookies.get("aios_impersonate_org")
        if imp_org and await _impersonation_allowed(user, imp_org):
            request.state.org_id = imp_org
            request.state.is_impersonating = True
        else:
            request.state.org_id = user.org_id
            request.state.is_impersonating = False
    return await call_next(request)


@app.middleware("http")
async def dashboard_csrf(request: Request, call_next):
    """Reject dashboard state-changing requests from external origins."""
    path = request.url.path
    if not path.startswith("/dashboard") or path in _DASHBOARD_CSRF_EXEMPT:
        return await call_next(request)
    mutates = request.method == "POST" or (
        request.method == "GET"
        and path.rstrip("/") != "/dashboard"
        and any(path.startswith(p) for p in _DASHBOARD_MUTATING_GET_PREFIXES)
        and (
            path.rstrip("/").split("/")[-1] in _DASHBOARD_MUTATING_GET_ACTIONS
            or path.startswith("/dashboard/switch-org/")
        )
    )
    if mutates:
        referer = request.headers.get("referer", "")
        base = str(request.base_url)
        public = settings.app_url.rstrip("/")
        # Reconstruí a origem pública pelos headers do proxy reverso
        # (Cloudflare Pages/Coolify Traefik enviam X-Forwarded-Host/Proto).
        # Se o proxy não envia esses headers, settings.app_url (AIOS_APP_URL)
        # deve ser exatamente a origem pública (ex.: abos-e8i.pages.dev).
        fhost = request.headers.get("x-forwarded-host", "")
        fproto = request.headers.get("x-forwarded-proto", "")
        forwarded = f"{fproto}://{fhost}".rstrip("/") if fhost and fproto else ""
        origins = {o for o in (base, public, forwarded) if o}
        origin = request.headers.get("origin", "")
        candidate = referer or origin
        origin_ok = any(candidate.startswith(o) for o in origins)
        # shortcut: any *.pages.dev host passes (proxy previews rotate subdomains);
        # hostname-suffix check, not substring — "pages.dev.evil.com" must not pass.
        # shortcut: pages.dev previews accepted only via x-public-host attestation
        # (below); referer host alone is not enough — CSRF.
        # Pages Function proxy attests the public host via x-public-host:
        # Workers fetch drops Referer/Origin (forbidden headers) and
        # cloudflared/Traefik overwrite X-Forwarded-Host, so the candidate
        # never carries it. A cross-site browser request cannot set custom
        # headers without a CORS preflight, so this does not weaken CSRF.
        public_host = (request.headers.get("x-public-host") or "").strip().lower()
        if not origin_ok and (public_host == "pages.dev" or public_host.endswith(".pages.dev")):
            origin_ok = True
        if not origin_ok:
            if _DASHBOARD_REFERER_OK:
                return JSONResponse(status_code=403, content=_problem(403, detail="CSRF: invalid origin", instance=str(request.url.path)))
    return await call_next(request)


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > 10 * 1024 * 1024:
        return JSONResponse(status_code=413, content=_problem(413, detail="Request too large", instance=str(request.url.path)))
    response = await call_next(request)
    return response


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    from aios.core.tracing import new_trace_id
    tid = new_trace_id()
    response = await call_next(request)
    response.headers["X-Trace-ID"] = tid
    return response


@app.middleware("http")
async def rls_middleware(request: Request, call_next):
    """Resolve org for API requests and bind optional RLS DB context.

    RLS DB context is fail-safe no-op unless AIOS_RLS_CONTEXT_ENABLED=true
    and backend is Postgres. Context is task-scoped via contextvar.
    """
    from aios.db.rls import reset_rls_org_id, set_rls_org_id

    token = None
    try:
        if request.url.path.startswith("/api/") and request.url.path not in ("/api/docs", "/api/redoc", "/openapi.json"):
            auth = request.headers.get("authorization", "") or request.headers.get("Authorization", "")
            if not auth and not request.cookies.get("aios_token"):
                pass
            elif not getattr(request.state, "org_id", None):
                try:
                    from aios.api.deps import get_dashboard_user

                    user = await get_dashboard_user(request)
                    if user:
                        request.state.org_id = user.org_id
                except Exception:
                    pass
        org_id = getattr(request.state, "org_id", None)
        if org_id:
            token = set_rls_org_id(str(org_id))
        return await call_next(request)
    finally:
        if token is not None:
            reset_rls_org_id(token)


@app.middleware("http")
async def request_logging(request: Request, call_next):
    """Log every request with request id, method, path, status and duration."""
    import time
    from aios.core.log_config import request_id_var

    global REQUEST_COUNT
    with _request_lock:
        REQUEST_COUNT += 1
        req_id = request.headers.get("X-Request-ID") or str(REQUEST_COUNT)
    token = request_id_var.set(req_id)
    start = time.time()
    try:
        response = await call_next(request)
    finally:
        duration_ms = round((time.time() - start) * 1000, 1)
        request_id_var.reset(token)
    path = request.url.path
    response.headers["X-Request-ID"] = req_id
    if not path.startswith("/health") and not path.endswith((".css", ".js", ".ico")):
        logger.info(
            "%s %s %d %dms",
            request.method, path, response.status_code, duration_ms,
            extra={
                "http_method": request.method,
                "http_path": path,
                "http_status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
    return response


# Disabled commercial surfaces must answer 404 before HTTPS/CSRF/auth middlewares.
# Registered last so Starlette's LIFO chain runs it first; enabled routes fall
# through to the unchanged gates.
_DISABLED_BILLING_PATHS = {
    "/dashboard/billing",
    "/dashboard/billing/trial",
    "/dashboard/proposal",
}


@app.middleware("http")
async def disabled_billing_404(request: Request, call_next):
    if not settings.billing_enabled and request.url.path in _DISABLED_BILLING_PATHS:
        return JSONResponse(
            status_code=404,
            content=_problem(404, detail="Not found", instance=request.url.path),
        )
    return await call_next(request)


# ─── Landing page + legal pages ───

from pathlib import Path

_WEBSITE_DIR = Path(__file__).parent.parent / "website"


@app.get("/", response_class=HTMLResponse)
async def landing_page():
    """Serve landing page."""
    index = _WEBSITE_DIR / "index.html"
    if index.exists():
        return HTMLResponse(content=index.read_text())
    return HTMLResponse(content="<h1>AIOS</h1><p><a href='/dashboard'>Dashboard</a></p>", status_code=200)


@app.get("/api/cost-models")
async def public_cost_models():
    """Public model price list for the landing-page calculator (read-only).

    Live OpenRouter catalog (6h cached); static table only on outage.
    """
    from fastapi.responses import JSONResponse

    from aios.core.model_select import live_price_map

    prices = await live_price_map()
    return JSONResponse({
        "models": [
            {"id": mid, "input_per_million": v[0], "output_per_million": v[1]}
            for mid, v in sorted(prices.items())
        ]
    })


@app.get("/api/cost-estimate")
async def public_cost_estimate(request: Request):
    """Public scenario estimate for the landing-page calculator (pure math)."""
    from fastapi.responses import JSONResponse

    from aios.core.cost_estimator import estimate_from_query
    from aios.core.model_select import live_price_map

    try:
        return JSONResponse(
            estimate_from_query(request.query_params, prices=await live_price_map()))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/docs", response_class=HTMLResponse)
async def docs_page():
    """Serve custom PT-BR documentation page."""
    index = _WEBSITE_DIR / "docs.html"
    if index.exists():
        return HTMLResponse(content=index.read_text())
    return HTMLResponse(content="<h1>Documentação</h1><p><a href='/api/docs'>Swagger UI</a></p>", status_code=200)


@app.get("/legal/terms", response_class=HTMLResponse)
async def terms_of_service():
    """Serve Terms of Service."""
    terms = _WEBSITE_DIR / "terms.html"
    if terms.exists():
        return HTMLResponse(content=terms.read_text())
    return HTMLResponse(content="<h1>Terms of Service</h1><p>Coming soon.</p>", status_code=200)


@app.get("/legal/privacy", response_class=HTMLResponse)
async def privacy_policy():
    """Serve Privacy Policy."""
    privacy = _WEBSITE_DIR / "privacy.html"
    if privacy.exists():
        return HTMLResponse(content=privacy.read_text())
    return HTMLResponse(content="<h1>Privacy Policy</h1><p>Coming soon.</p>", status_code=200)


# ─── Scheduler status endpoint ───


@app.get("/system/scheduler")
async def scheduler_status(_user=Depends(get_current_user)):
    return scheduler.summary()


@app.get("/system/context")
async def context_status():
    return context_manager.stats()


# ─── Syscall handlers ───

def _validate_db_config():
    """Warn or refuse on production-unready DB configurations."""
    from aios.db.engine import _is_sqlite
    if _is_sqlite():
        if settings.debug:
            logger.warning("SQLite in use — not recommended for production. Set AIOS_DATABASE_URL to PostgreSQL.")
        else:
            raise RuntimeError(
                "Refusing to start: SQLite is not supported in production mode. "
                "Set AIOS_DATABASE_URL to a PostgreSQL connection string "
                "(e.g. postgresql+asyncpg://...). Supabase connection strings work directly."
            )


def _validate_security_config():
    """Refuse startup if JWT secret is the default or empty."""
    if not settings.jwt_secret or settings.jwt_secret == "":
        raise RuntimeError(
            "AIOS_JWT_SECRET is not set. Generate a secure random string and set it "
            "in your environment (e.g. openssl rand -hex 32)."
        )
    if settings.jwt_secret == "change-me-in-production":
        raise RuntimeError(
            "AIOS_JWT_SECRET is still the default value 'change-me-in-production'. "
            "Generate a new secret with: openssl rand -hex 32"
        )
    # No TLS endpoint exists on this server yet (no domain, host Caddy
    # inactive); enforcing https at boot crash-looped production since
    # ebcc8eb. Warn until a real TLS entry point is configured.
    if not settings.https_only and not settings.debug:
        logger.warning("HTTPS is not enforced. Set AIOS_HTTPS_ONLY=true in production.")
    # Fail-open when unset is a footgun: any registered user can log in until
    # the operator sets it. Loud at every boot so the gap cannot go unnoticed.
    if not (settings.login_allowlist or "").strip():
        logger.warning(
            "AIOS_LOGIN_ALLOWLIST is empty — any registered user can authenticate. "
            "Set it to the operator's email (e.g. AIOS_LOGIN_ALLOWLIST=pixordigital@gmail.com) "
            "to restrict login to a single account."
        )


async def _register_syscall_handlers():
    """Register handlers for each syscall type."""
    from aios.core.syscalls import SyscallType
    from aios.core.providers import get_provider
    from aios.core.storage import save_artifact, get_artifact_content, list_artifacts
    from aios.db.backend import db_session

    async def handle_llm_chat(req, **extra):
        from aios.core.org_settings import get_org_secret, model_to_secret_key
        params = req.params
        model = params.get("model", "openai/gpt-4o")
        api_key = None
        try:
            from aios.db.models import Agent
            async with db_session() as db:
                ag = await db.get(Agent, req.agent_id) if req.agent_id else None
                if ag:
                    from aios.db.models import Organization
                    org = await db.get(Organization, ag.org_id)
                    if org:
                        skey = model_to_secret_key(model)
                        if skey:
                            api_key = get_org_secret(org.extra_data, skey)
        except Exception:
            pass
        llm = get_provider(model, api_key=api_key)
        return await llm.chat_retry(
            messages=params["messages"],
            model=model,
            temperature=params.get("temperature", 0.7),
            max_tokens=params.get("max_tokens", 4096),
            tools=params.get("tools"),
            tool_choice=params.get("tool_choice"),
        )

    async def handle_llm_chat_stream(req, **extra):
        from aios.core.org_settings import get_org_secret, model_to_secret_key
        params = req.params
        model = params.get("model", "openai/gpt-4o")
        api_key = None
        try:
            from aios.db.models import Agent
            async with db_session() as db:
                ag = await db.get(Agent, req.agent_id) if req.agent_id else None
                if ag:
                    from aios.db.models import Organization
                    org = await db.get(Organization, ag.org_id)
                    if org:
                        skey = model_to_secret_key(model)
                        if skey:
                            api_key = get_org_secret(org.extra_data, skey)
        except Exception:
            pass
        llm = get_provider(model, api_key=api_key)
        return llm.chat_stream_retry(
            messages=params["messages"],
            model=model,
            temperature=params.get("temperature", 0.7),
            max_tokens=params.get("max_tokens", 4096),
            tools=params.get("tools"),
        )

    async def handle_memory_read(req, **extra):
        """Read recent memory for a conversation."""
        # In-memory reads are handled directly by MemoryManager
        return {"ok": True, "note": "memory reads route through MemoryManager"}

    async def handle_memory_write(req, **extra):
        return {"ok": True, "note": "memory writes route through MemoryManager"}

    async def handle_storage_save(req, **extra):
        params = req.params
        async with db_session() as db:
            result = await save_artifact(
                db=db,
                org_id=params.get("org_id", ""),
                filename=params.get("filename", "file"),
                content=params.get("content", b""),
                content_type=params.get("content_type", "application/octet-stream"),
                conversation_id=params.get("conversation_id"),
                agent_id=req.agent_id,
                description=params.get("description", ""),
            )
            return result

    async def handle_storage_read(req, **extra):
        params = req.params
        async with db_session() as db:
            return await get_artifact_content(
                params["artifact_id"], db, org_id=params.get("org_id")
            )

    async def handle_storage_list(req, **extra):
        params = req.params
        async with db_session() as db:
            return await list_artifacts(
                db=db,
                org_id=params.get("org_id", ""),
                conversation_id=params.get("conversation_id"),
            )

    syscall_dispatcher.register(SyscallType.LLM_CHAT, handle_llm_chat)
    syscall_dispatcher.register(SyscallType.LLM_CHAT_STREAM, handle_llm_chat_stream)
    syscall_dispatcher.register(SyscallType.MEMORY_READ, handle_memory_read)
    syscall_dispatcher.register(SyscallType.MEMORY_WRITE, handle_memory_write)
    syscall_dispatcher.register(SyscallType.STORAGE_SAVE, handle_storage_save)
    syscall_dispatcher.register(SyscallType.STORAGE_READ, handle_storage_read)
    syscall_dispatcher.register(SyscallType.STORAGE_LIST, handle_storage_list)


@app.api_route("/health/live", methods=["GET", "HEAD"])
async def health_live():
    """Lightweight liveness — process is alive and responding."""
    return {"status": "live"}


def _channels_health() -> str:
    """Telegram poll liveness for readiness: ok | starting | down | unknown.

    A dead poll loop (token undecryptable after a secret rotation, lease
    loss, crashed task) previously looked healthy everywhere except to
    customers waiting for replies. No telegram instance = nothing to poll.

    Down conditions (deploy-swap lease handover can legitimately take
    ~3min: old poller holds the Redis lease until removal + 60s TTL):
    - no_token past 30s of process age (the recurring silent-death case)
    - never polled successfully past 360s of process age
    - last successful poll >180s ago
    """
    try:
        from aios.channels.manager import manager as _cm

        insts = [ch for ch in _cm._instances.values() if getattr(ch, "channel_type", "") == "telegram"]
        if not insts:
            return "ok"
        age = time.monotonic() - _PROCESS_STARTED_AT
        for ch in insts:
            state = getattr(ch, "_poll_state", "down")
            if state == "webhook":
                continue
            if state == "no_token" and age > 30:
                return "down"
            last_ok = getattr(ch, "_last_poll_ok", 0.0)
            if last_ok and time.monotonic() - last_ok <= 180:
                continue
            if not last_ok and age <= 360:
                continue
            return "down"
        return "ok"
    except Exception:
        return "unknown"


@app.api_route("/health/ready", methods=["GET", "HEAD"])
async def health_ready():
    """Readiness — DB, migrations and Redis are checked honestly.

    Redis falls back to in-process state, which is usable, so it does not fail
    readiness. A migration that is *behind* head does: the app would answer 200
    while the first query on a missing column explodes (the failure mode the
    entrypoint comment describes).
    """
    from fastapi.responses import JSONResponse

    from aios.core.deployment import migration_state, redis_state

    checks = {}
    ok = True
    checks["role"] = runtime_role()
    try:
        checks["db"] = "ok" if await registry.active.health() else "down"
    except Exception as e:
        checks["db"] = f"error: {e}"
    if checks["db"] != "ok":
        ok = False
    checks["migrations"] = await migration_state()
    if checks["migrations"].startswith("behind"):
        ok = False
    checks["redis"] = await redis_state()
    try:
        from aios.core.rag import RAG_STATUS
        checks["rag"] = "ok" if RAG_STATUS.get("hnsw") else "fallback"
    except Exception:
        checks["rag"] = "unknown"
    checks["channels"] = _channels_health()
    if checks["channels"] == "down":
        ok = False
    # fallback is degraded but the app still runs; only down would be fatal
    return JSONResponse(
        status_code=200 if ok else 503,
        content={"status": "ready" if ok else "not_ready", "checks": checks},
    )


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    """Overall status. `ready` reflects DB + migrations, not a hardcoded True."""
    db_status = "unknown"
    try:
        db_status = "ok" if await registry.active.health() else "down"
    except Exception:
        logger.exception("Health endpoint DB check failed")
        db_status = "error"
    rag_status = {"vector": False, "hnsw": False, "fallback": True}
    try:
        from aios.core.rag import RAG_STATUS
        rag_status = dict(RAG_STATUS)
    except Exception:
        pass
    from aios.core.deployment import migration_state

    migrations = await migration_state()
    ready = db_status == "ok" and not migrations.startswith("behind")
    return {
        "live": True,
        "ready": ready,
        "status": "ok" if ready else "degraded",
        "version": "0.1.0",
        "requests": REQUEST_COUNT,
        "db": db_status,
        "migrations": migrations,
        "rag": rag_status,
        "backend": registry.summary(),
        "scheduler": scheduler.summary(),
        "context": context_manager.stats(),
    }



def run():
    import uvicorn
    uvicorn.run("aios.main:app", host="0.0.0.0", port=8777, reload=False)


if __name__ == "__main__":
    run()
