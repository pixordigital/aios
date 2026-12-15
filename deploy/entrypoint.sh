#!/bin/sh
set -e

wait_for_postgres() {
  # If AIOS_DATABASE_URL uses supabase, check that host instead (Ruflo: supabase migration)
  PG_CHECK_HOST="${PGHOST:-postgres}"
  if echo "${AIOS_DATABASE_URL:-}" | grep -q "supabase-db"; then
    PG_CHECK_HOST="supabase-db"
  fi
  # External-DB deploys (Supabase via bridge hostname) may not resolve the
  # compose service name from the app network at all; waiting 15 retries
  # there only burns ~75s of the healthcheck start-period every boot.
  if ! python3 -c "import socket,sys; socket.getaddrinfo(sys.argv[1], int(sys.argv[2]))" "$PG_CHECK_HOST" "${PGPORT:-5432}" 2>/dev/null; then
    echo "[entrypoint] postgres host $PG_CHECK_HOST unresolvable — skipping wait (external DB)"
    return 0
  fi
  echo "[entrypoint] waiting for postgres at $PG_CHECK_HOST..."
  i=0
  until pg_isready -h "$PG_CHECK_HOST" -p "${PGPORT:-5432}" -U "${POSTGRES_USER:-aios}" -d "${POSTGRES_DB:-aios}" 2>/dev/null; do
    i=$((i+1))
    if [ "$i" -ge 15 ]; then
      echo "[entrypoint] postgres $PG_CHECK_HOST not ready after 15 tries, continuing anyway (AIOS_DATABASE_URL may use different host)"
      break
    fi
    echo "[entrypoint] postgres not ready, retry $i/15..."
    sleep 2
  done
  echo "[entrypoint] postgres check done"
}

wait_for_redis() {
  if [ -n "${AIOS_REDIS_URL:-}" ] || [ -n "${REDIS_PASSWORD:-}" ] || [ -n "${AIOS_REDIS_PASSWORD:-}" ]; then
    echo "[entrypoint] waiting for redis..."
    i=0
    until python3 -c "import os,redis;from urllib.parse import urlparse;u=os.environ.get('AIOS_REDIS_URL','') or 'redis://:'+os.environ.get('REDIS_PASSWORD',os.environ.get('AIOS_REDIS_PASSWORD',''))+'@'+os.environ.get('REDIS_HOST','redis')+':'+os.environ.get('REDIS_PORT','6379')+'/0';p=urlparse(u);r=redis.Redis(host=p.hostname or os.environ.get('REDIS_HOST','redis'),port=p.port or 6379,password=p.password or os.environ.get('REDIS_PASSWORD') or os.environ.get('AIOS_REDIS_PASSWORD'));r.ping()" 2>/dev/null; do
      i=$((i+1))
      if [ "$i" -ge 15 ]; then
        echo "[entrypoint] redis not ready after 15 tries, continuing anyway"
        break
      fi
      echo "[entrypoint] redis not ready, retry $i/15..."
      sleep 2
    done
    echo "[entrypoint] redis check done"
  fi
}

if [ -z "${AIOS_JWT_SECRET:-}" ]; then
  echo "[entrypoint] FATAL: AIOS_JWT_SECRET not set — generate with: openssl rand -hex 32" >&2
  sleep 5
  exit 1
fi

wait_for_postgres
wait_for_redis

# app and worker share this entrypoint, so both would otherwise run alembic at
# the same time. The wrapper serializes them with a Postgres advisory lock and
# passes through unchanged on SQLite.
alembic_locked() {
  # rc=75 = migration lock held by the sibling container past the wrapper's
  # own 60s poll deadline. Retry a few times (sibling migrations take
  # seconds; rc=75 after retries means a genuinely orphaned holder, whose
  # pid the wrapper prints) instead of falling into the failure paths below.
  _rc=0
  _try=0
  while true; do
    _rc=0
    python3 -m aios.db.migration_lock "$@" || _rc=$?
    if [ "$_rc" != "75" ] || [ "$_try" -ge 2 ]; then
      break
    fi
    _try=$((_try+1))
    echo "[entrypoint] migration lock held by another container (rc=75), retry $_try/2 in 10s..."
    sleep 10
  done
  return "$_rc"
}

# NOTE: do NOT pipe alembic through `tee` here. In POSIX sh a pipeline's exit
# status is that of its LAST command, and tee always succeeds, so the `if !`
# guards below were unreachable: a failed migration was logged and then ignored,
# gunicorn started against a half-migrated schema, and the deploy was reported
# green. Capture the output to a file and check alembic's own status instead.
#
# set +e for this block: with `set -e` a failing bare `alembic ...` kills the
# shell instantly and the rc guards below never run -- the migration failure
# is silent and the container restart-loops with no error in its logs.
set +e
echo "[entrypoint] alembic upgrade head..."
alembic_locked upgrade head > /tmp/alembic.log 2>&1
alembic_rc=$?
if [ "$alembic_rc" -ne 0 ]; then
  echo "[entrypoint] alembic upgrade head FAILED (rc=$alembic_rc), trying heads..."
  cat /tmp/alembic.log
  alembic_locked upgrade heads > /tmp/alembic.log 2>&1
  alembic_rc=$?
  if [ "$alembic_rc" -ne 0 ]; then
    echo "[entrypoint] alembic upgrade heads FAILED (rc=$alembic_rc), retrying once after 5s..."
    cat /tmp/alembic.log
    sleep 5
    alembic_locked upgrade heads > /tmp/alembic.log 2>&1
    alembic_rc=$?
    if [ "$alembic_rc" -ne 0 ]; then
      # Reconcile, but ONLY for a genuinely un-stamped database.
      #
      # init_db() -> Base.metadata.create_all runs on every container start, so
      # a database created that way has no alembic_version row and replaying the
      # chain fails on the first already-existing table. That is the one case
      # where stamping head is correct.
      #
      # It is NOT correct when a version row exists and a revision genuinely
      # failed: stamping head there marks every pending revision as applied
      # without running it, and create_all never ALTERs an existing table, so
      # the release ships missing columns with a 200 from /health/ready and an
      # UndefinedColumnError on first use.
      # `alembic current` prints the applied revision, or nothing when the
      # database has no alembic_version row (schema came from create_all).
      # No inline python here: a heredoc inside $( ) inside `set +e` is a
      # silent-failure shape, and this only has to distinguish empty from not.
      _current=$(alembic_locked current 2>/dev/null | tr -d '[:space:]')
      # "a0deb8aa39f7(head)" -> "a0deb8aa39f7"; "(head)" -> ""
      _current=${_current%%(*}
      if [ -z "$_current" ]; then
        _has_version=0
      else
        _has_version=1
      fi

      if [ "$_has_version" = "0" ]; then
        echo "[entrypoint] no alembic_version row (schema came from create_all); stamping head."
        alembic_locked stamp head > /tmp/alembic_stamp.log 2>&1 || {
          echo "[entrypoint] FATAL: alembic stamp head failed."
          cat /tmp/alembic_stamp.log
          exit 1
        }
      else
        echo "[entrypoint] FATAL: migration failed on a stamped database (revision $_current)."
        echo "[entrypoint]        Refusing to stamp head — that would mark the failed revision"
        echo "[entrypoint]        applied without running it, leaving the schema incomplete."
        cat /tmp/alembic.log
        exit 1
      fi
      alembic_locked upgrade head > /tmp/alembic.log 2>&1
      alembic_rc=$?
      if [ "$alembic_rc" -ne 0 ]; then
        echo "[entrypoint] FATAL: schema migration failed after stamp. Refusing to start."
        cat /tmp/alembic.log
        exit 1
      fi
    fi
  fi
fi
cat /tmp/alembic.log
set -e

# Operator knobs from the dashboard (platform_settings). They are constructor
# arguments for the ARQ worker and the SQLAlchemy pool, so they can only apply
# to the process that is about to start — never to a live one. The helper reads
# the DB with asyncpg directly, before any app import builds the engine.
if [ -n "${AIOS_DATABASE_URL:-}" ]; then
  _runtime_env=$(python3 -m aios.core.platform_env 2>/dev/null || true)
  if [ -n "$_runtime_env" ]; then
    # Values are validated ints printed by the helper; eval is the only way a
    # child process can export into this shell.
    eval "$_runtime_env"
    echo "[entrypoint] runtime knobs loaded from platform_settings"
  fi
fi

# Embedded ARQ worker for single-container (Dockerfile) deployments: the
# web process enqueues jobs (process_inbound etc.) to Redis, but only
# `python -m aios.tasks.worker` consumes them. The compose topology runs
# that as its own service; a bare Dockerfile deploy has no worker at all
# and every dispatched job sat in the queue forever (prod 2026-12-10:
# recreated single-container app, Telegram replies stopped). Start it
# alongside the web server only — the compose worker service already runs
# it as its main command. Opt out with AIOS_EMBEDDED_WORKER=0.
case "$*" in
  *gunicorn*)
    if [ "${AIOS_EMBEDDED_WORKER:-1}" != "0" ]; then
      echo "[entrypoint] starting embedded ARQ worker (supervised)..."
      (while true; do python3 -m aios.tasks.worker; echo "[entrypoint] worker exited $? — restarting in 5s"; sleep 5; done) &
    fi
    ;;
esac

exec "$@"
