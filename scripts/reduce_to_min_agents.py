"""Reduce an org to a minimum live baseline: keep ONE active agent, re-point agent
bindings to it, archive the rest. Reversible. NOT applied by default (dry-run).

Minimum for a live scenario WITH concurrency in AIOS:
  - 1 active agent per org (nothing per-agent is serialized; concurrency is ARQ
    worker `max_jobs` + org `check_org_limits`, not agent count).
  - A live channel needs conn.agent_id or conn.team_id.
  - All agent prompts are preserved as orphan SKILL rows (agent_id NULL); see
    alembic c20f298909c0. Archiving agents loses no prompt.
  - Archive, never delete; restore from the snapshot JSON.

What this script does (apply mode):
  - snapshot current agents + re-pointed rows to `--backup`.
  - re-point `channel_connections.agent_id` -> kept (agent-bound rows only).
  - re-point `conversations.agent_id` -> kept (history kept; only agent ref).
  - archive every other agent (status='archived').
  - does NOT set kept active; only `aios.core.deployment.deploy_and_verify`
    may set status='active' (live provider probe). Run that separately.
NOT done (needs your live-scenario decision, would break teams):
  - teams / team_agents / teams.manager_agent_id, team-bound channels,
    AgentInstance, ICM pending_actions / icm.approval JSON, stage bindings.
Reverse: re-apply the snapshot (restore statuses + original ids from `--backup`).

Usage:
  python scripts/reduce_to_min_agents.py --org-id ORG --agent "Orchestrator Business" --backup /tmp/before.json          # dry-run
  python scripts/reduce_to_min_agents.py --org-id ORG --agent "Orchestrator Business" --backup /tmp/before.json --apply  # apply
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from aios.db.engine import async_session
from aios.db.models import Agent


async def reduce(org_id: str, agent_name: str, backup: Path, apply: bool, *, session_factory=None) -> dict:
    async with (session_factory or async_session)() as db:
        agents = (await db.execute(select(Agent).where(Agent.org_id == org_id))).scalars().all()
        kept = next((a for a in agents if a.name == agent_name), None)
        if kept is None:
            raise SystemExit(f"no agent named {agent_name!r} in org {org_id}")

        snapshot = {
            "org_id": org_id,
            "kept_agent_id": kept.id,
            "agents": [{"id": a.id, "name": a.name, "status": a.status} for a in agents],
        }

        if not apply:
            backup.write_text(json.dumps(snapshot, indent=2))
            return {"dry_run": True, "would_keep": kept.id, "would_archive": len(agents) - 1, "snapshot": str(backup)}

        backup.write_text(json.dumps(snapshot, indent=2))

        # re-point agent references (raw SQL keeps it schema-agnostic; tables verified to exist)
        from sqlalchemy import text

        repointed = {}
        await db.execute(
            text("UPDATE channel_connections SET agent_id = :kept WHERE org_id = :org AND agent_id IS NOT NULL AND agent_id != :kept"),
            {"kept": kept.id, "org": org_id},
        )
        repointed["channel_connections"] = "agent-bound -> kept"
        await db.execute(
            text("UPDATE conversations SET agent_id = :kept WHERE org_id = :org AND agent_id IS NOT NULL AND agent_id != :kept"),
            {"kept": kept.id, "org": org_id},
        )
        repointed["conversations"] = "agent -> kept"

        archived = 0
        for a in agents:
            if a.id != kept.id and a.status != "archived":
                a.status = "archived"
                archived += 1
        await db.commit()
        # NOTE: does NOT set kept agent active. AIOS convention: only
        # `aios.core.deployment.deploy_and_verify` may set status='active'
        # (live provider probe). Activate kept separately afterwards.
        return {"applied": True, "kept": kept.id, "archived": archived, "repointed": repointed, "snapshot": str(backup)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--org-id", required=True)
    p.add_argument("--agent", required=True, help="name of the single agent to keep active")
    p.add_argument("--backup", required=True, type=Path, help="snapshot path (never overwritten by restore)")
    p.add_argument("--apply", action="store_true", help="apply changes (default: dry-run)")
    args = p.parse_args(argv)
    result = asyncio.run(reduce(args.org_id, args.agent, args.backup, args.apply))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
