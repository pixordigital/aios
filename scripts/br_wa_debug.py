"""One-off debug: probe Evolution whatsappNumbers via both config and env URLs."""
import asyncio

import httpx
from sqlalchemy import select

from aios.config import settings
from aios.db.engine import async_session
from aios.db.models import ChannelConnection
from aios.tools.br_enrich import _parse_wa_response


async def m():
    async with async_session() as db:
        conn = (
            await db.execute(
                select(ChannelConnection).where(
                    ChannelConnection.channel_type == "evolution",
                    ChannelConnection.is_active.is_(True),
                )
            )
        ).scalars().first()
        if conn is None:
            print("CONN none")
            return
        cfg = conn.config or {}
        urls = []
        for u in [cfg.get("server_url"), getattr(settings, "evolution_server_url", "")]:
            u = str(u or "").rstrip("/")
            if u and u not in urls:
                urls.append(u)
        print("URLS", urls, "instance", cfg.get("instance"))
        for u in urls:
            try:
                r = await httpx.AsyncClient(timeout=12).post(
                    f"{u}/chat/whatsappNumbers/{cfg.get('instance')}",
                    headers={"apikey": cfg.get("api_key")},
                    json={"numbers": ["551159087420", "551159087444"]},
                )
                print("EVOL", u, "status=", r.status_code, "body=", r.text[:500])
                if r.status_code in (200, 201):
                    print("PARSED", _parse_wa_response(r.json(), {"551159087420": "x", "551159087444": "y"}))
            except Exception as e:
                print("EVOL", u, "EXC", type(e).__name__, str(e)[:200])
        try:
            r = await httpx.AsyncClient(timeout=12).get(
                f"{urls[-1]}/instance/connectionState/{cfg.get('instance')}",
                headers={"apikey": cfg.get("api_key")},
            )
            print("STATE", r.status_code, r.text[:300])
        except Exception as e:
            print("STATE EXC", type(e).__name__, str(e)[:200])


asyncio.run(m())
