#!/usr/bin/env bash
# Migration gate: serialize fetch->check->push->deploy across cooperating
# agent sessions on this host, then prove prod DB head vs candidate head.
#
# Usage:
#   scripts/migration_gate.sh            # flock held for whole invocation;
#                                        # caller wraps push/deploy INSIDE by
#                                        # re-invoking itself via --exec
#   scripts/migration_gate.sh check      # loader + prod preflight (read-only)
#   scripts/migration_gate.sh expect <revision>
#                                        # like check, but pending == [revision]
#                                        # is also OK (pre-deploy state)
set -euo pipefail

MODE="${1:-check}"
EXP="${2:-}"
LOCK=/tmp/opencode/aios-migration.lock
mkdir -p /tmp/opencode
if [ -z "${MIGRATION_GATE_HELD:-}" ]; then
  exec 9>"$LOCK"
  if ! flock -w 120 9; then
    echo "migration_gate: lock timeout (another session holds the gate)" >&2
    exit 1
  fi
  # Keep the flock fd open in this process; release on exit.
  trap 'flock -u 9; exec 9>&-' EXIT
fi
# Else: caller already holds the flock around fetch->push->deploy
# (flock "$LOCK" bash -c 'MIGRATION_GATE_HELD=1 scripts/migration_gate.sh ...').

git fetch origin --quiet

python3 - "$MODE" "$EXP" <<'PY'
import subprocess, sys
sys.path.insert(0, "scripts")
from pathlib import Path
import check_migration_head as cmh

mode, exp = sys.argv[1], sys.argv[2]
scripts, head = cmh.load_scripts(Path("alembic/versions"))
print(f"script head: {head}")

container = subprocess.run(
    ["docker", "ps", "--format", "{{.Names}}"],
    capture_output=True, text=True, check=True,
).stdout.splitlines()
container = next((c for c in container if c.startswith("rvsqlox")), "")
if not container:
    print("FAIL: no running app container found", file=sys.stderr); sys.exit(1)
out = subprocess.run(
    ["docker", "exec", container, "python", "scripts/check_migration_head.py"],
    capture_output=True, text=True,
)
db_head = None
for line in out.stdout.splitlines():
    if line.startswith("DB head:"):
        db_head = line.split(":", 1)[1].strip()
print(f"prod container: {container}")
print(f"prod DB head: {db_head}")
if not db_head:
    print("FAIL: could not read prod DB head", file=sys.stderr); sys.exit(1)
if db_head not in scripts:
    print(f"FAIL: prod revision {db_head} not in candidate scripts (stale tree?)", file=sys.stderr)
    sys.exit(1)
pending = sorted(cmh.ancestors(scripts, head) - cmh.ancestors(scripts, db_head))
print(f"pending ({len(pending)}): {pending}")
if not pending:
    print("GATE OK: prod at candidate head"); sys.exit(0)
if exp and pending == [exp]:
    print(f"GATE OK: pending is exactly expected revision {exp} (pre-deploy state)"); sys.exit(0)
print("FAIL: unexpected pending set", file=sys.stderr); sys.exit(1)
PY
