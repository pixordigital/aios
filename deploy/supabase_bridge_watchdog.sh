#!/usr/bin/env bash
# Watchdog + codified definition for the AIOS -> Supabase DB socat bridge.
#
# Live topology (verified 2026-12-24): app/worker reach the main DB only via
# container `aios-supabase-db-8778` (socat, TCP-LISTEN:5432,fork,reuseaddr ->
# TCP:supabase-db:5432), dual-homed on the `coolify` network (app side) and
# the Supabase service network (DB side). The bridge was created by hand and
# defined nowhere in the repo; if the container were removed, recovery was
# tribal knowledge. This script is now the definition:
#
#   missing          -> recreate with the exact spec below, attach networks
#   exited           -> docker start (config/networks preserved)
#   network detached -> docker network connect (coolify + Supabase network)
#   listener dead    -> docker restart (once per run)
#   PG banner dead but supabase-db healthy -> do NOT restart (upstream
#   down; listener kept; new conns retry when supabase-db back)
#   healthy          -> no-op (container id/restart count untouched)
#
# A healthy bridge is never recreated. Socat args are unchanged from live
# (prior harness proved options like nodelay/keepalive add nothing).
# Created bridges carry a docker healthcheck (SSLRequest probe, see
# HEALTH_CMD). Installed copy lives at
# /opt/aios-supabase-bridge/supabase_bridge_watchdog.sh (systemd ExecStart
# there, so the watchdog survives repo/worktree cleanup); this repo file is
# the source. After editing, re-install with:
#   sudo install -m 0755 deploy/supabase_bridge_watchdog.sh /opt/aios-supabase-bridge/supabase_bridge_watchdog.sh
#
# Usage: supabase_bridge_watchdog.sh [--dry-run]
# Env overrides (tests): BRIDGE_NAME BRIDGE_HOST_PORT BRIDGE_TARGET
#                        SUPABASE_DB_CONTAINER APP_NETWORK
set -u

BRIDGE_NAME="${BRIDGE_NAME:-aios-supabase-db-8778}"
BRIDGE_IMAGE="alpine/socat@sha256:c5a091e1e735a90aa941a5828529dbe6c6157407a8047a9aa473faa133361b82"
BRIDGE_HOST_PORT="${BRIDGE_HOST_PORT:-8778}"
BRIDGE_TARGET="${BRIDGE_TARGET:-TCP:supabase-db:5432}"
# Docker healthcheck (visibility in docker ps / Coolify): SSLRequest through
# own listener, expect single-byte 'N'/'S' PG reply. Output-checked, not rc
# (socat pipeline rc is the last command's). Proven good/bad upstream.
HEALTH_CMD='out=$(printf '\''\x00\x00\x00\x08\x04\xd2\x16\x2f'\'' | socat -T 3 - TCP:127.0.0.1:5432,connect-timeout=2 2>/dev/null); [ "$out" = N ] || [ "$out" = S ]'
APP_NETWORK="${APP_NETWORK:-coolify}"
DRY_RUN=0
[ "${1:-}" = "--dry-run" ] && DRY_RUN=1

log() { printf '%s [supabase-bridge-watchdog] %s\n' "$(date -u +%FT%TZ)" "$*"; }
# run <cmd...>: execute, or only print in dry-run (returns 0, no side effect)
run() {
  if [ "$DRY_RUN" = 1 ]; then log "dry-run: would run: $*"; return 0; fi
  log "run: $*"
  "$@"
}

if command -v flock >/dev/null 2>&1; then
  LOCK_FILE="${BRIDGE_LOCK_FILE:-/tmp/aios-supabase-bridge-watchdog.lock}"
  if { exec 200>>"$LOCK_FILE"; } 2>/dev/null; then
    flock -n 200 || { log "another instance holds the lock; skipping"; exit 0; }
  else
    log "WARN: cannot open lock file $LOCK_FILE; continuing without lock"
  fi
fi

supa_container() {
  if [ -n "${SUPABASE_DB_CONTAINER:-}" ]; then echo "$SUPABASE_DB_CONTAINER"; return; fi
  docker ps --filter "label=com.docker.compose.service=supabase-db" \
    --filter "label=coolify.serviceName=supabase-db" --format '{{.Names}}' | head -n 1
}

supa_network() {
  local c; c="$(supa_container)"
  [ -n "$c" ] || return 1
  docker inspect "$c" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' | head -n 1
}

bridge_networks() {
  docker inspect "$BRIDGE_NAME" --format '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{"\n"}}{{end}}' 2>/dev/null
}

ensure_network() { # <network>
  local net="$1"
  [ -n "$net" ] || { log "WARN: no network to attach (empty)"; return 0; }
  if bridge_networks | grep -qx "$net"; then return 0; fi
  log "bridge not attached to network $net"
  run docker network connect "$net" "$BRIDGE_NAME" || log "WARN: connect $net failed"
}

create_bridge() {
  log "bridge $BRIDGE_NAME missing; creating with codified spec"
  run docker run -d --name "$BRIDGE_NAME" --restart unless-stopped \
    --log-opt max-size=10m --log-opt max-file=3 \
    --health-cmd "$HEALTH_CMD" --health-interval=30s --health-timeout=5s \
    --health-retries=3 --health-start-period=5s \
    -p "${BRIDGE_HOST_PORT}:5432" "$BRIDGE_IMAGE" \
    TCP-LISTEN:5432,fork,reuseaddr "$BRIDGE_TARGET" || return 1
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  ensure_network "$(supa_network || true)"
  ensure_network "$APP_NETWORK"
  # Live container sits on exactly those two networks (created on the
  # default bridge, then disconnected from it). Match that topology.
  if bridge_networks | grep -qx bridge; then
    run docker network disconnect bridge "$BRIDGE_NAME" || true
  fi
}

listener_ok() {
  timeout 3 bash -c ": >/dev/tcp/127.0.0.1/$BRIDGE_HOST_PORT" 2>/dev/null
}

pg_banner_ok() { # Postgres SSLRequest -> 'S'/'N' single-byte reply
  python3 - "$BRIDGE_HOST_PORT" <<'PY' 2>/dev/null
import socket, struct, sys
try:
    with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=3) as s:
        s.sendall(struct.pack(">II", 8, 80877103))
        sys.exit(0 if s.recv(1) in (b"S", b"N") else 1)
except OSError:
    sys.exit(1)
PY
}

supa_pg_ready() {
  local c; c="$(supa_container)"
  [ -n "$c" ] || return 1
  docker exec "$c" pg_isready -U postgres -d aios >/dev/null 2>&1
}

if docker inspect "$BRIDGE_NAME" >/dev/null 2>&1; then
  status="$(docker inspect -f '{{.State.Status}}' "$BRIDGE_NAME")"
else
  status="missing"
fi
case "$status" in
  missing)
    create_bridge || { log "ERROR: create failed"; exit 1; }
    [ "$DRY_RUN" = 1 ] && { log "dry-run: skipping probes after would-create"; exit 0; }
    ;;
  exited|created|paused)
    log "bridge $BRIDGE_NAME status=$status; starting"
    run docker start "$BRIDGE_NAME" || { log "ERROR: start failed"; exit 1; }
    ;;
esac

if [ "$DRY_RUN" != 1 ]; then
  ensure_network "$(supa_network || true)"
  ensure_network "$APP_NETWORK"
fi

if listener_ok && pg_banner_ok; then
  log "ok: $BRIDGE_NAME listening on :$BRIDGE_HOST_PORT, PG banner via $BRIDGE_TARGET"
  exit 0
fi

# Broken path: listener dead is a bridge fault -> one restart.
# Banner dead with supabase-db healthy: the socat bridge is fine; the
# Postgres server is down/restarting. socat has no persistent upstream
# connection (TCP-LISTEN + fork mode), so new connections fail while the
# upstream is down, but the listener must NOT be restarted (that would
# drop in-flight connections for no benefit). Wait; supabase-db health
# restores banner on next probe.
restarted=0
if ! listener_ok; then
  log "listener on :$BRIDGE_HOST_PORT dead; restarting bridge"
  run docker restart "$BRIDGE_NAME" && restarted=1
elif ! pg_banner_ok; then
  if supa_pg_ready; then
    log "PG banner dead while supabase-db pg_isready ok; bridge listener kept (upstream down; new conns retry when supabase-db back)"
    sleep 5
    if listener_ok && pg_banner_ok; then
      log "ok: $BRIDGE_NAME listening on :$BRIDGE_HOST_PORT, PG banner via $BRIDGE_TARGET"
      exit 0
    fi
    exit 0
  else
    log "WARN: PG banner dead but supabase-db not ready (restarting?); not touching bridge"
    exit 0
  fi
fi

sleep 2
if [ "$restarted" = 1 ] && listener_ok && pg_banner_ok; then
  log "ok after restart: $BRIDGE_NAME"
  exit 0
fi
log "ERROR: bridge still broken after repair attempt (status=$(docker inspect -f '{{.State.Status}}' "$BRIDGE_NAME" 2>/dev/null || echo missing))"
exit 1
