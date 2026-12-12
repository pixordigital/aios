"""One-off: fold legacy board stages into the canonical six on crm_deals.

qualification -> mql, proposal/negotiation -> opportunity.
Dry-run by default; pass --apply to write. Board reads normalize in
display anyway — this only cleans stored rows so canonical stats/filters
see every deal.
"""
import asyncio
import sys

from sqlalchemy import select, update

from aios.core.crm_service import STAGE_ALIASES
from aios.db.engine import async_session
from aios.db.models import CrmDeal


async def main(apply: bool) -> None:
    async with async_session() as db:
        total = 0
        for old, new in STAGE_ALIASES.items():
            n = len((await db.execute(select(CrmDeal.id).where(CrmDeal.stage == old))).scalars().all())
            print(f"{old} -> {new}: {n}")
            total += n
            if apply and n:
                await db.execute(update(CrmDeal).where(CrmDeal.stage == old).values(stage=new))
        if apply:
            await db.commit()
        print(f"total legacy: {total} ({'APPLIED' if apply else 'dry-run'})")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv))
