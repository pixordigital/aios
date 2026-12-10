#!/bin/sh
# Periodic disk hygiene for the Coolify host: every deploy builds a new
# ~1.25GB pixor-aios image tagged by commit SHA and nothing prunes the old
# ones (host hit 100% on 2026-12-10). Keep the newest KEEP images (rollback
# headroom), delete the rest (running image is newest, and docker refuses
# to rmi an in-use image anyway), then prune dangling images and builder
# cache older than a week. Installed via cron (see RUNBOOK).
set -eu
REPO=rvsqloxbiw1lhh9hkvsjktri
KEEP=3

docker images "$REPO" --format '{{.CreatedAt}} {{.Tag}}' \
  | sort -r \
  | tail -n +$((KEEP + 1)) \
  | awk '{print $NF}' \
  | while read -r tag; do
      [ -n "$tag" ] && docker rmi "$REPO:$tag" >/dev/null 2>&1 || true
    done

docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --until 168h >/dev/null 2>&1 || true
echo "$(date -Is) prune done; free: $(df -h / | awk 'NR==2 {print $4}')"
