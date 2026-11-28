#!/usr/bin/env python3
"""Apply an org pack config: agents, departments, grants, shared context.

Dry-run by default. No secrets, no network, no external side effects.

    python3 scripts/apply_org_pack.py --file examples/org_pack.example.json
    python3 scripts/apply_org_pack.py --file my_org.json --apply
"""

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aios.core.org_pack import OrgPackSpec, apply_org_pack
from aios.db.backend import db_session


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True, help="path to org pack JSON")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    with open(args.file, encoding="utf-8") as fh:
        spec = OrgPackSpec.model_validate(json.load(fh))

    async with db_session() as db:
        report = await apply_org_pack(db, spec)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        if not args.apply:
            await db.rollback()
            print("DRY RUN — no changes persisted. Re-run with --apply")
            return 0
        await db.commit()
        print("OK")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
