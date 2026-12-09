#!/usr/bin/env python3
"""Read-only inventory for inactive/missing workflow references before deploy."""

from __future__ import annotations

import argparse
import asyncio
import json


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org-id", default=None)
    parser.add_argument("--fail-on-issues", action="store_true")
    args = parser.parse_args()

    from aios.core.workflow_audit import audit_workflow_references
    from aios.db.engine import async_session

    async with async_session() as db:
        issues = await audit_workflow_references(db, org_id=args.org_id)

    print(json.dumps({"issue_count": len(issues), "issues": issues}, ensure_ascii=False, indent=2, default=str))
    return 1 if args.fail_on_issues and issues else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
