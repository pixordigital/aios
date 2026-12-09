# Production Configuration Guide

## Step 1: Required Environment Variables

Set these in your Coolify service or `.env` file:

### Database (Supabase PostgreSQL)
```bash
AIOS_DATABASE_URL="postgresql+asyncpg://aios:<password>@supabase-db:5432/aios"
AIOS_DB_BACKEND="sqlalchemy"
```

### Auth (Required)
```bash
AIOS_JWT_SECRET="<openssl rand -hex 32>"
AIOS_JWT_ALGORITHM="HS256"
AIOS_JWT_EXPIRE_MINUTES=60
AIOS_JWT_REFRESH_EXPIRE_DAYS=30
AIOS_ADMIN_MASTER_KEY="<openssl rand -hex 32>"
```

### Redis
```bash
AIOS_REDIS_URL="redis://redis:6379"
```

### LLM Provider (At least one)
```bash
# OpenRouter (recommended — supports all models)
AIOS_OPENROUTER_API_KEY="sk-or-..."

# Or direct OpenAI
AIOS_OPENAI_API_KEY="sk-..."

# Or direct Anthropic
AIOS_ANTHROPIC_API_KEY="sk-ant-..."
```

### Security
```bash
AIOS_DEBUG=false
AIOS_HTTPS_ONLY=true
AIOS_CORS_ORIGINS="https://aios.yourdomain.com"
AIOS_LOG_FORMAT="json"
AIOS_RATE_LIMIT_PER_MINUTE=60
```

### App URL
```bash
AIOS_APP_URL="https://aios.yourdomain.com"
AIOS_DASHBOARD_ENABLED=true
```

## Step 2: Optional Services

### Supabase Storage (S3)
```bash
AIOS_STORAGE_BACKEND="s3"
AIOS_S3_ENDPOINT="http://supabase-kong:8000/storage/v1/s3"
AIOS_S3_BUCKET="aios-artifacts"
AIOS_S3_REGION="auto"
AIOS_S3_ACCESS_KEY="<supabase storage key>"
AIOS_S3_SECRET_KEY="<supabase storage secret>"
```

### Stripe Billing
```bash
AIOS_STRIPE_SECRET_KEY="sk_live_..."
AIOS_STRIPE_WEBHOOK_SECRET="whsec_..."
AIOS_STRIPE_PRICE_STARTER="price_..."
AIOS_STRIPE_PRICE_PRO="price_..."
```

### Email (SMTP)
```bash
AIOS_SMTP_HOST="smtp.resend.com"
AIOS_SMTP_PORT=587
AIOS_SMTP_USER="resend"
AIOS_SMTP_PASSWORD="<api-key>"
AIOS_SMTP_FROM_EMAIL="noreply@yourdomain.com"
```

### OAuth (Google)
```bash
AIOS_GOOGLE_CLIENT_ID="xxx.apps.googleusercontent.com"
AIOS_GOOGLE_CLIENT_SECRET="xxx"
```

### OAuth (GitHub)
```bash
AIOS_GITHUB_CLIENT_ID="xxx"
AIOS_GITHUB_CLIENT_SECRET="xxx"
```

### Error Tracking (Sentry)
```bash
AIOS_SENTRY_DSN="https://xxx@sentry.io/xxx"
```

## Connection budget

Each process opens up to `AIOS_DB_POOL_SIZE + AIOS_DB_MAX_OVERFLOW` Postgres
connections (SQLAlchemy `pool_size` + `max_overflow`; defaults 5 + 5 = 10).
Multiply that by the number of database-facing processes — API replicas plus
worker replicas plus the gateway — and keep the total below Postgres
`max_connections`.

The compose file sets `max_connections=60`, so with the 5 + 5 per-process
default that is room for at most six such processes. Raising replicas, the pool
size, or the overflow without raising `max_connections` leaves the extra
processes failing to connect under load.

App and worker read `SHOW max_connections` at startup and log an error when the
per-process budget already exceeds the server cap (or a warning when it only
leaves room for one process). The Runtime page shows the same numbers, so the
misconfiguration is visible before it turns into random connection timeouts.
Behind a transaction pooler that refuses `SHOW`, the check is skipped.

### Concurrency budget

Inbound messages are enqueued in Redis and processed by ARQ workers. Live
concurrency is:

```
worker replicas × worker_max_jobs   (agent turns in flight)
processes × (pool + overflow)       (Postgres connections)
```

Each inbound turn holds one DB connection from the first LLM call to the end of
the turn, so the connection budget is the real ceiling, not CPU. Two code
paths that used to serialize or multiply load are fixed as of this change:

- `check_org_limits` reads and locks `usage_records` on a **short separate
  transaction**, not on the caller's turn session. Before, every concurrent
  turn of one org queued behind another turn's first model response.
- The WhatsApp guard rate windows, opt-outs and cooldowns live in Redis when
  `AIOS_REDIS_URL` is configured. Before, each replica enforced its own copy,
  so N replicas multiplied the effective send rate and weakened ban protection.
  The recording path is a single `EVAL` (check + count atomically), so two
  replicas cannot both take the last slot of a window; a Redis outage trips a
  30s breaker and falls back to process-local counters instead of making every
  send wait through the reconnect retries.

Adjust the knobs from **Dashboard → Admin → Runtime** (superadmin). Values are
stored in `platform_settings`, read by `deploy/entrypoint.sh` before app/worker
start. The same env vars remain valid as defaults: `AIOS_WORKER_MAX_JOBS`,
`AIOS_DB_POOL_SIZE`, `AIOS_DB_MAX_OVERFLOW`.

There is still no live resize — ARQ builds its concurrency semaphore in
`Worker.main`, and SQLAlchemy 2.1's async pool has no `resize` (only
`dispose`, which kills in-flight sessions). What changed: the **worker**
watcher (`aios/tasks/worker.py::_runtime_knob_watcher`) polls
`platform_settings` every 15s and, when saved `worker_max_jobs` differs from
the running process, exports all three knobs and exec-restarts itself (same
PID/container, no redeploy). In-flight jobs are killed and retried by ARQ
after `job_timeout`; `process_inbound` resumes incomplete attempts. Opt out
with `AIOS_WORKER_AUTORESTART=0`. The API process does not watch, so
`db_pool_size`/`db_max_overflow` still need a restart/redeploy of app +
worker (saved pool values ride along on the worker's auto-restart, but the
app keeps its boot pool until restarted). The Runtime page shows the running
process value next to the saved one so it is clear when they differ.

### Quota overshoot

`check_org_limits` is an admission check, not a reservation. It reads the
counter and blocks once it has reached the plan limit; N turns of one org that
start together can all read below the limit and overshoot by at most N. Making
it exact would mean incrementing at admission, which double-counts against
`track_usage` (the authoritative, post-turn increment) unless every caller is
changed to skip its own count — a billing-data risk not worth a few extra
messages on a soft cap. Token and spend limits are inherently post-hoc: the
tokens are only known after the model answers.


## Step 3: Post-Deploy Checklist

```bash
# 1. Run migrations
docker compose exec app alembic upgrade head

# 2. Create admin account
curl -X POST https://your-domain/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@yourdomain.com","password":"<secure>","org_name":"Admin"}'

# 3. Make admin superadmin
docker compose exec app python -c "
import asyncio
from aios.db.engine import async_session
from aios.db.models import User
from sqlalchemy import select
async def make_superadmin():
    async with async_session() as db:
        user = (await db.execute(select(User).where(User.email == 'admin@yourdomain.com'))).scalar_one_or_none()
        if user:
            user.role = 'superadmin'
            await db.commit()
            print(f'Set {user.email} as superadmin')
asyncio.run(make_superadmin())
"

# 4. Test health
curl https://your-domain/health

# 5. Open dashboard
open https://your-domain/dashboard
```

## Step 4: Verify Everything

```bash
# Health check
curl https://your-domain/health

# Landing page
curl https://your-domain/

# Dashboard
curl https://your-domain/dashboard/login

# API docs
curl https://your-domain/docs
```
