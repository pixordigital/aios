"""One-off debug: why _wa_check returns {} — prints conn + raw Evolution response."""
import asyncio

import httpx
from sqlalchemy import select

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
        print(
            "CONN org=", str(conn.org_id)[:8],
            "instance=", cfg.get("instance"),
            "server_url=", cfg.get("server_url"),
            "api_key_present=", bool(cfg.get("api_key")),
            "provider=", cfg.get("provider"),
        )
        r = await httpx.AsyncClient(timeout=15).post(
            f"{cfg.get('server_url')}/chat/whatsappNumbers/{cfg.get('instance')}",
            headers={"apikey": cfg.get("api_key")},
            json={"numbers": ["551159087420"]},
        )
        print("EVOL status=", r.status_code)
        print("EVOL body=", r.text[:600])
        try:
            parsed = _parse_wa_response(r.json(), {"551159087420": "551159087420"})
        except Exception as e:
            parsed = f"parse-error {e}"
        print("PARSED=", parsed)


asyncio.run(m())
