# Production configuration (Supabase main DB)

AIOS app + worker use Supabase as the main database. The standalone `postgres`
container in `docker-compose.coolify.yml` remains only for Evolution's own
schema; it is not the AIOS DB.

## DSN

Set `AIOS_SUPABASE_DATABASE_URL` in Coolify as a secret. Shape:

```bash
AIOS_SUPABASE_DATABASE_URL=postgresql+asyncpg://postgres:<secret>@aios-supabase-db-8778:5432/aios
```

- Host `aios-supabase-db-8778` is the existing socat bridge on the Coolify
  network. If recreated, reattach it with
  `sudo -n docker network connect coolify aios-supabase-db-8778`.
- Bridge recovery is codified in `deploy/supabase_bridge_watchdog.sh`
  (exact live spec: `alpine/socat@sha256:c5a091e1…`,
  `--restart unless-stopped`, `-p 8778:5432`,
  `TCP-LISTEN:5432,fork,reuseaddr TCP:supabase-db:5432`, dual-homed on
  `coolify` + the Supabase service network, no default `bridge` network).
  A systemd timer (`deploy/aios-supabase-bridge-watchdog.{service,timer}`,
  installed on this host, every 1 min, `User=pixor`) runs it: missing →
  recreate, exited → start, detached network → reconnect, dead listener /
  dead PG banner with healthy `supabase-db` → bridge listener kept, no
  restart (upstream restart does not touch the bridge; new connections
  retry once supabase-db is back). Healthy bridge → no-op. Manual check: `deploy/supabase_bridge_watchdog.sh [--dry-run]`.
  It never recreates a running bridge and never changes the socat arguments.
- The installed watchdog copy lives outside the repo at
  `/opt/aios-supabase-bridge/supabase_bridge_watchdog.sh` (systemd
  `ExecStart` points there, so watchdog survives worktree cleanup). Repo
  file is the source; sync after edits with
  `sudo install -m 0755 deploy/supabase_bridge_watchdog.sh /opt/aios-supabase-bridge/supabase_bridge_watchdog.sh`
  (verify `sha256sum` matches). Bridge containers created by the watchdog
  carry a docker healthcheck (30 s interval; SSLRequest through own
  listener expecting `N`/`S` byte — visible as `(healthy)` in
  `docker ps`). Prod bridge was recreated once under this spec
  (2026-12-24, ~5 s gap, app `db:down` only inside the window).
- Direct attach rejected (tested 2026-12-24): connecting `supabase-db`
  itself to the `coolify` network does let the app reach
  `supabase-db-<service-uuid>:5432` (banner OK), but Coolify recreates
  that container on service redeploys (attach lost each time, name embeds
  the service uuid), adoption needs a Coolify env change + app redeploy,
  and the watchdog would have to mutate a Coolify-owned container's
  networks forever. Socat + watchdog + healthcheck is the retained path;
  do not re-litigate without a Coolify-level persistent network design.
- DB is `aios`; AIOS tables live in schema `aios`.
- Do **not** append `?schema=` or a `search_path` query param. `aios/db/engine.py`
  sets `search_path = aios, public, extensions` on every connection; Alembic
  writes `aios.alembic_version_aios`.
- `postgres` is the bridge DB user already in use. Keep the password in the
  secret manager only. Do not print it, paste it in chat, or commit it.

`docker-compose.coolify.yml` maps that secret into app/worker as
`AIOS_DATABASE_URL`. Both processes must resolve to the same DSN.

## Required environment

| Variable | Notes |
|----------|-------|
| `AIOS_SUPABASE_DATABASE_URL` | Supabase DSN above; secret |
| `AIOS_JWT_SECRET` | `openssl rand -hex 32`; stable across deploys |
| `AIOS_REDIS_URL` | Compose builds from `REDIS_PASSWORD` |
| `AIOS_APP_URL` | Canonical public origin |
| `POSTGRES_PASSWORD` | Standalone DB for Evolution only |
| `REDIS_PASSWORD`, `EVOLUTION_API_KEY` | Compose-required secrets |

LLM keys are intentionally empty in `.env.coolify.example`; set the chosen
provider key in Coolify only. No live model calls are needed for DB cutover.

## Connection budget

Each process opens up to `AIOS_DB_POOL_SIZE + AIOS_DB_MAX_OVERFLOW` connections
(default 5 + 5 = 10). Count app replicas + worker replicas + any gateway before
raising pools. Supabase connection limits apply, not the old compose
`max_connections=60`.

## Version truth

Expected single code Alembic head: whatever `code_head()` resolves to
(`mb6a7b8c9d0e1` at 2026-12-24; the guard default tracks it — do not
hardcode a head again, that is how the stale `e1f2a3b4c5d6` pin broke it).
Supabase `aios` schema pre-cutover revision: `e7f8a9b0c1d2` (historical).
Verify with `scripts/cutover_supabase_main_db.py`; the guard refuses
multiple heads, `alembic stamp head` on a failed migration, and any
revision not actually present in the database. Pin `--expected-head` /
`AIOS_CUTOVER_EXPECTED_HEAD` only to reproduce a historical cutover.

Cutover steps: `docs/DEPLOY.md`.
