#!/usr/bin/env bash
# Canonical Pages deploy for project `abos` (domain abos-e8i.pages.dev).
#
# Traps this avoids (both hit live on 2026-12-11):
# 1. Deploying from the repo root (`wrangler pages deploy website`)
#    uploads static files only — wrangler finds no Functions and the
#    /dashboard + /api proxies silently vanish. Must run inside website/.
# 2. Project NAME is `abos`; `abos-e8i` is only the pages.dev subdomain.
#    `--project-name abos-e8i` fails: project does not exist.
#
# Auth: CLOUDFLARE_API_TOKEN env, or a prior `wrangler login` in your own
# terminal (OAuth callback is unreachable from agent shells).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/website"

# whoami exits 0 even when unauthenticated — check its output instead.
if ! npx wrangler whoami 2>&1 | grep -q "You are logged in"; then
  echo "Not authenticated. Run 'wrangler login' in your own terminal or set CLOUDFLARE_API_TOKEN (token file: ~/.config/cf-api-token, chmod 600)." >&2
  exit 1
fi

exec npx wrangler pages deploy . \
  --project-name abos \
  --branch main \
  --commit-dirty \
  --commit-hash="$(git -C "$ROOT" rev-parse HEAD)" \
  "$@"
